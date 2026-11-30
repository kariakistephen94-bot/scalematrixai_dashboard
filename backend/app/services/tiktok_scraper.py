"""TikTok lead scraper: the same steps every run, with written rules instead of judgement calls.

  1. Discover  Fixed query templates x a fixed list of cities go to the search API the TikTok page already uses (Serper or Brave).
               TikTok's own search and the free search engines refuse automated requests, so this step needs that key.
               `--handles FILE` skips it and starts from a list of @handles you already have.
  2. Read      Each account's public profile page is opened in a normal Chrome window for its name, bio, link, followers and video count.
               Nothing is logged into. If TikTok stops serving profiles, the run stops; it does not try to get around a check.
  3. Decide    decide() accepts or rejects each account by fixed rules and says why.
  4. Save      Accepted accounts go into the TikTok list (tiktok_profiles), scored the same way as the dashboard's own search.

Run from backend/:
    .venv/bin/python -m app.services.tiktok_scraper --niche "dental clinic" --country NG --target 100
    .venv/bin/python -m app.services.tiktok_scraper --niche "dental clinic" --country NG --handles handles.txt --dry-run
"""
import argparse
import asyncio
import json
import re
import sqlite3
import threading
from pathlib import Path

import httpx
import phonenumbers

from . import tiktok as tt
from .campaigns import COUNTRIES, DEFAULT_DB, search_term
from .lead_helpers import host_of
from .niches import find_niche

# City -> other names that mean the same place (districts, common spellings). The first city found in an account's text becomes its location.
CITIES = {
    'NG': {
        'Lagos': ['ikeja', 'lekki', 'yaba', 'surulere', 'ajah', 'festac', 'ogba', 'egbeda', 'ikorodu', 'badagry', 'ikoyi', 'victoria island', 'agege', 'ikotun', 'iyana ipaja', 'amuwo'],
        'Abuja': ['wuse', 'kubwa', 'utako', 'garki', 'gwarinpa', 'maitama', 'wuye', 'mpape', 'fct'],
        'Port Harcourt': ['portharcourt', 'phc'], 'Ibadan': [], 'Benin City': ['benin'], 'Enugu': [], 'Kano': [], 'Kaduna': [], 'Owerri': [], 'Uyo': [],
        'Abeokuta': [], 'Ilorin': [], 'Warri': [], 'Asaba': [], 'Calabar': [], 'Akure': [], 'Jos': [], 'Osogbo': [], 'Ado Ekiti': ['ekiti'], 'Ogbomoso': [],
        'Oyo': [], 'Maiduguri': [], 'Aba': [], 'Onitsha': [], 'Awka': [], 'Sokoto': [], 'Minna': [], 'Makurdi': [], 'Yola': [], 'Ile-Ife': ['ile ife'],
    },
}
QUERIES = ('site:tiktok.com/@ {term} {city} {country}', 'site:tiktok.com/@ {term} {city} whatsapp')
GENERIC = {'clinic', 'clinics', 'practice', 'practices', 'company', 'companies', 'service', 'services', 'centre', 'center', 'business', 'shop', 'store', 'studio'}
NOT_A_SITE = ('wa.me', 'wa.link', 'whatsapp.com', 'instagram.com', 'facebook.com', 'google.com', 'linktr.ee', 'tiktok.com')
GLUED_NUMBER = re.compile(r'(?<=[A-Za-z:.])(?=\+?\d{9})')  # "Whatsap07045779764" -> "Whatsap 07045779764", so the number is found
BUSINESS_NOUNS = ('clinic', 'centre', 'center', 'hospital', 'practice', 'studio', 'services', 'care')  # in the account's name or handle
MIN_VIDEOS = 3
PROFILE_JS = '''() => { const e = document.getElementById('__UNIVERSAL_DATA_FOR_REHYDRATION__'); return e ? e.textContent : null }'''


def niche_words(niche):
    """The words that must appear for an account to count as this niche: 'dental clinic' -> {'dental', 'dentist', 'dentists'}."""
    found = find_niche(niche)
    source = ' '.join([niche, *(found['aliases'] if found else [])]).lower()
    return {w for w in re.findall(r'[a-z]{4,}', source) if w not in GENERIC}


def place_in(text, cities, handle=''):
    """The city whose name (or one of its other names) comes first in the text, or None. A handle counts too when it contains a city name of
    five letters or more: "dentalclinicbenincity"."""
    low = f' {re.sub(r"[^a-z0-9]+", " ", text.lower())} '
    best = None
    for city, aliases in cities.items():
        for name in [city.lower(), *aliases]:
            at = low.find(f' {re.sub(r"[^a-z0-9]+", " ", name)} ')
            if at >= 0 and (best is None or at < best[0]):
                best = (at, city)
    if best:
        return best[1]
    compact = re.sub(r'[^a-z0-9]', '', handle.lower())
    for city in cities:
        name = re.sub(r'[^a-z0-9]', '', city.lower())
        if len(name) >= 5 and name in compact:
            return city
    return None


def phones_in(text, country):
    """(numbers of this country as digits with country code, True when a number of another country is written out with its + code)."""
    own, foreign = [], False
    code = phonenumbers.country_code_for_region(country)
    for match in phonenumbers.PhoneNumberMatcher(GLUED_NUMBER.sub(' ', text), country, leniency=phonenumbers.Leniency.VALID):
        if match.number.country_code == code:
            own.append(f'{code}{match.number.national_number}')
        else:
            foreign = True
    return own, foreign


def decide(profile, niche, country, cities=None, seen_phones=None, found_in=None):
    """(accepted, reason, location). `profile` is what read_profiles() returns for one account. Every rule is listed here, in order.
    `found_in` is the city of the search that found the account: it becomes the location when the account names no city itself."""
    cities = cities if cities is not None else CITIES.get(country, {})
    if profile.get('status') != 0 or not profile.get('name'):
        return False, 'profile could not be read', None
    if profile.get('private'):
        return False, 'private account', None
    if (profile.get('videos') or 0) < MIN_VIDEOS:
        return False, f'fewer than {MIN_VIDEOS} videos', None
    text = f"{profile['name']} {profile.get('bio') or ''}"
    everything = f"{text} {profile['handle']}".lower()
    compact = re.sub(r'[^a-z0-9]', '', everything)
    if not any(word in compact for word in niche_words(niche)):
        return False, 'niche word not in name, handle or bio', None
    link = profile.get('link') or ''
    own, foreign = phones_in(text, country)
    code = str(phonenumbers.country_code_for_region(country))
    own += [m.group(1) for m in tt.WA_LINK.finditer(f'{text} {link}') if m.group(1).startswith(code) and m.group(1) not in own]  # wa.me/234...
    if foreign:
        return False, 'phone number of another country', None
    country_name = COUNTRIES[country][0].lower()
    city = place_in(f"{text} {profile['handle'].replace('_', ' ').replace('.', ' ')}", cities, profile['handle'])
    local_site = host_of(link if link.startswith('http') else f'https://{link}').endswith(f'.{country.lower()}') if link else False
    if not (own or city or local_site or country_name in everything):
        return False, f'nothing ties it to {COUNTRIES[country][0]} (no local number, city, country name or local website)', None
    named_like_a_business = any(noun in re.sub(r'[^a-z0-9]', '', f"{profile['name']} {profile['handle']}".lower()) for noun in BUSINESS_NOUNS)
    if not (own or named_like_a_business or tt.BUSINESS.search(text) or (link and not any(x in host_of(link) for x in NOT_A_SITE))):
        return False, 'reads like a personal account (no number, business name, booking words or website)', None
    if tt.NOT_BUSINESS.search(text):
        return False, 'fan or repost account', None
    if seen_phones is not None:
        for number in own:
            if number in seen_phones:
                return False, f'same phone number as @{seen_phones[number]}', None
        for number in own:
            seen_phones[number] = profile['handle']
    return True, 'accepted', city or found_in or COUNTRIES[country][0]


def to_row(profile, niche, country, location):
    """The read profile as a tiktok_profiles row, with contacts and score worked out by the dashboard's own functions."""
    link = profile.get('link') or ''
    if link and not link.startswith('http'):
        link = 'https://' + link
    bio = tt.clean((profile.get('bio') or '').replace('\n', ' · '))[:400]
    contacts = tt.contacts_in(GLUED_NUMBER.sub(' ', f"{profile['name']} {(profile.get('bio') or '').replace(chr(10), ' ')} {link}"), country)
    if contacts['website'] and any(x in host_of(contacts['website']) for x in NOT_A_SITE):
        contacts['website'] = None
    if not contacts['website'] and link and not any(x in host_of(link) for x in NOT_A_SITE):
        contacts['website'] = link.split('?')[0]
    name = tt.clean(profile['name']).strip(' |·-')[:80] or profile['handle']
    return {'handle': profile['handle'], 'name': name, 'bio': bio, 'url': tt.profile_url(profile['handle']), 'followers': profile.get('followers'), **contacts,
            'niche': niche, 'location': location, 'country': country, 'score': tt.score_of(name, bio, niche, location, contacts),
            'contact': 'contact' if (contacts['wa_number'] or contacts['email'] or contacts['phone']) else 'manual'}


def parse_profile(handle, raw):
    """TikTok's own page data for one account -> the few fields the rules use."""
    try:
        detail = json.loads(raw)['__DEFAULT_SCOPE__']['webapp.user-detail']
        info = detail.get('userInfo') or {}
        user, stats = info.get('user') or {}, info.get('statsV2') or info.get('stats') or {}
        return {'handle': handle, 'status': detail.get('statusCode'), 'name': user.get('nickname'), 'bio': user.get('signature') or '', 'link': (user.get('bioLink') or {}).get('link'),
                'followers': int(stats.get('followerCount') or 0), 'videos': int(stats.get('videoCount') or 0), 'private': bool(user.get('privateAccount'))}
    except (TypeError, ValueError, KeyError):
        return {'handle': handle, 'status': None}


async def read_profiles(handles, pause=2.0, log=print):
    """Opens each public profile page in a normal Chrome window and returns {handle: profile}. Stops when TikTok stops serving profiles."""
    from playwright.async_api import async_playwright  # imported here so the dashboard backend runs without it
    out, misses = {}, 0
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, channel='chrome')  # TikTok serves an empty page to a headless browser
        page = await (await browser.new_context(locale='en-US', viewport={'width': 1280, 'height': 900})).new_page()
        try:
            for handle in handles:
                raw = None
                try:
                    await page.goto(tt.profile_url(handle), wait_until='domcontentloaded', timeout=30000)
                    await page.wait_for_selector('#__UNIVERSAL_DATA_FOR_REHYDRATION__', state='attached', timeout=15000)
                    raw = await page.evaluate(PROFILE_JS)
                except Exception as exc:  # a timeout or a closed page: recorded as unread, the run goes on
                    log(f'  @{handle}: {type(exc).__name__}')
                out[handle] = parse_profile(handle, raw)
                misses = 0 if out[handle].get('status') == 0 else misses + 1
                if misses >= 5:
                    log('TikTok has stopped serving profile pages (5 in a row unread). Stopping here; try again later.')
                    break
                await asyncio.sleep(pause)
        finally:
            await browser.close()
    return out


class Store:
    """The few database calls TikTokEngine needs, over the dashboard's own campaigns.db."""
    def __init__(self, path=DEFAULT_DB):
        self.db = sqlite3.connect(str(path), timeout=30, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.mu = threading.Lock()

    def q(self, sql, *args):
        with self.mu:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def x(self, sql, *args):
        with self.mu:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur.rowcount


async def discover(engine, niche, country, cities, log=print):
    """Yields (query, city, [handles]) one search at a time, in a fixed order, until the day's search budget is used up."""
    provider = engine.provider()
    if not provider:
        raise tt.TikTokError('Discovery needs a search API key: set SERPER_API_KEY (or BRAVE_SEARCH_API_KEY) in backend/.env, or pass --handles.', 503)
    run_search = tt.serper_search if provider[0] == 'serper' else tt.brave_search
    async with httpx.AsyncClient(timeout=30) as client:
        for template in QUERIES:
            for city in cities:
                if engine.budget_left() <= 0:
                    log(f"Today's search budget ({engine.settings.tiktok_queries_per_day} queries) is used up.")
                    return
                query = template.format(term=search_term(niche), city=city, country=COUNTRIES[country][0])
                try:
                    hits = await run_search(client, provider[1], query, country=country)
                except tt.TikTokError as exc:
                    engine.x('INSERT INTO tiktok_runs(day, at, niche, location, query, error) VALUES(?,?,?,?,?,?)', tt.today(), tt.now(), niche.lower(), city.lower(), query, str(exc))
                    log(f'Search stopped: {exc}')
                    return
                handles = list(dict.fromkeys(h for h in (tt.handle_of(hit.get('url')) for hit in hits) if h))
                engine.x('INSERT INTO tiktok_runs(day, at, niche, location, query, results, profiles) VALUES(?,?,?,?,?,?,?)',
                         tt.today(), tt.now(), niche.lower(), city.lower(), query, len(hits), len(handles))
                yield query, city, handles
                await asyncio.sleep(1.1)


async def run(niche, country, target=100, cities=None, handles=None, dry_run=False, settings=None, store=None, reader=read_profiles, log=print):
    """The whole pipeline. Returns {'accepted': [rows], 'rejected': [(handle, reason)], 'saved': n, 'already': [handles already in the list]}."""
    from ..config import get_settings
    country = country.upper()
    city_map = {c: CITIES.get(country, {}).get(c, []) for c in cities} if cities else CITIES.get(country, {})
    if not city_map:
        raise tt.TikTokError(f'No city list for {country}. Pass --cities "City One,City Two".', 422)
    engine = tt.TikTokEngine(store or Store(), settings or get_settings())
    known = {r['handle'] for r in engine.q('SELECT handle FROM tiktok_profiles')}
    seen_phones = {r['wa_number']: r['handle'] for r in engine.q('SELECT handle, wa_number FROM tiktok_profiles WHERE wa_number IS NOT NULL')}
    accepted, rejected, checked, saved, already = [], [], set(), 0, set()

    async def handle_batch(batch, query, found_in=None):
        nonlocal saved
        batch = list(dict.fromkeys(h.lower().lstrip('@') for h in batch if h.strip('@ ')))
        already.update(h for h in batch if h in known)
        fresh = [h for h in batch if h not in checked and h not in known]
        checked.update(fresh)
        if not fresh:
            return
        profiles = await reader(fresh, log=log)
        for handle in fresh:  # the order found, so the same input always gives the same list
            if len(accepted) >= target:
                return
            profile = profiles.get(handle) or {'handle': handle, 'status': None}
            ok, reason, location = decide(profile, niche, country, city_map, seen_phones, found_in)
            if not ok:
                rejected.append((handle, reason))
                continue
            row = to_row(profile, niche, country, location)
            accepted.append(row)
            if not dry_run and engine._save(row, query):
                engine.x('UPDATE tiktok_profiles SET note = ? WHERE handle = ?', f"Profile read {tt.today()}. {profile['videos']} videos.", handle)
                saved += 1

    if handles:
        await handle_batch(handles, 'handle list')
    else:
        async for query, city, found in discover(engine, niche, country, list(city_map), log):
            await handle_batch(found, query, city)
            log(f'{query}: {len(found)} accounts, {len(accepted)}/{target} accepted so far')
            if len(accepted) >= target:
                break
    return {'accepted': accepted, 'rejected': rejected, 'saved': saved, 'already': sorted(already)}


def main():
    parser = argparse.ArgumentParser(description='Find TikTok business accounts by fixed rules and add them to the dashboard TikTok list.')
    parser.add_argument('--niche', required=True, help='for example "dental clinic"')
    parser.add_argument('--country', default='NG', help='two-letter country code')
    parser.add_argument('--target', type=int, default=100, help='stop after this many accepted accounts')
    parser.add_argument('--cities', help='comma-separated cities to search, in order (default: the built-in list for the country)')
    parser.add_argument('--handles', help='a file of @handles (one per line) to check instead of searching')
    parser.add_argument('--dry-run', action='store_true', help='show what would be saved without saving')
    args = parser.parse_args()
    handles = [line.strip() for line in Path(args.handles).read_text().splitlines() if line.strip()] if args.handles else None
    cities = [c.strip() for c in args.cities.split(',') if c.strip()] if args.cities else None
    try:
        result = asyncio.run(run(args.niche, args.country, args.target, cities, handles, args.dry_run))
    except tt.TikTokError as exc:
        raise SystemExit(str(exc))
    for row in result['accepted']:
        print(f"+ @{row['handle']:<28} {row['location']:<14} score {row['score']:<3} {row['wa_number'] or row['email'] or 'no contact shown'}")
    for handle, reason in result['rejected']:
        print(f'- @{handle:<28} {reason}')
    print(f"{len(result['accepted'])} accepted, {len(result['rejected'])} rejected, {len(result['already'])} already in your list, {result['saved']} new saved" + (' (dry run: nothing saved)' if args.dry_run else ''))


if __name__ == '__main__':
    main()
