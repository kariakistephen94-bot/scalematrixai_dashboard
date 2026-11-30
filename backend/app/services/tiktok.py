"""TikTok client search: finds TikTok business accounts, pulls any contact details out of what is publicly shown about them, scores them, and keeps a list.

TikTok only serves its own pages to real browsers (a plain request gets an anti-bot check), so this never reads tiktok.com itself. It asks a search API
(Serper.dev, or Brave Search) for TikTok results. Each result carries the account's name, handle and a snippet of its bio, and bios are where small businesses put their
WhatsApp number, phone, email and website. An account with a way to contact it can feed a campaign; the rest are kept as a list to message by hand.

Search queries cost API credit, so there is a daily budget (TIKTOK_QUERIES_PER_DAY).
"""
import asyncio
import contextlib
import html as html_lib
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx
import phonenumbers

from .campaigns import COUNTRIES, normalize_phone, search_term
from .lead_helpers import EMAIL, canonical_website, host_of
from .niches import find_niche

BRAVE = 'https://api.search.brave.com/res/v1/web/search'
SERPER = 'https://google.serper.dev/search'
HANDLE = re.compile(r'tiktok\.com/@([A-Za-z0-9_.]{2,24})', re.I)
WA_LINK = re.compile(r'(?:wa\.me/|api\.whatsapp\.com/send\?phone=|whatsapp\.com/send\?phone=)\+?(\d{8,15})', re.I)
URL_IN_TEXT = re.compile(r'(?:https?://|www\.)[^\s<>"\')]+', re.I)
FOLLOWERS = re.compile(r'([\d.,]+\s?[KMB]?)\s+Followers', re.I)
# What a small business account tends to say about itself.
BUSINESS = re.compile(r'\b(book(ing|ings)?|appointments?|dm (to|for|us)|orders?|whatsapp|call|contact|enquir|inquir|studio|clinic|spa|salon|boutique|store|shop|located|open|📍|📞|✉️)\b', re.I)
NOT_BUSINESS = re.compile(r'\b(fan ?page|fans?|memes?|quotes?|parody|not affiliated|edits?|clips?|reposts?|official fan)\b', re.I)
STATUSES = ('new', 'pushed', 'contacted', 'skip')

SCHEMA = '''
CREATE TABLE IF NOT EXISTS tiktok_profiles (
  handle TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', bio TEXT NOT NULL DEFAULT '', url TEXT NOT NULL, followers INTEGER,
  email TEXT, phone TEXT, wa_number TEXT, website TEXT, niche TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '', country TEXT NOT NULL DEFAULT '',
  score INTEGER NOT NULL DEFAULT 0, contact TEXT NOT NULL DEFAULT 'manual', status TEXT NOT NULL DEFAULT 'new', note TEXT NOT NULL DEFAULT '',
  campaign_id TEXT, source_query TEXT NOT NULL DEFAULT '', found_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tiktok_profiles_status ON tiktok_profiles(status, contact, score);
CREATE TABLE IF NOT EXISTS tiktok_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, at TEXT NOT NULL, niche TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '',
  query TEXT NOT NULL, results INTEGER NOT NULL DEFAULT 0, profiles INTEGER NOT NULL DEFAULT 0, new_profiles INTEGER NOT NULL DEFAULT 0, error TEXT
);
'''


class TikTokError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def now():
    return datetime.now(timezone.utc).isoformat()


def today():
    return datetime.now(timezone.utc).date().isoformat()


def profile_url(handle):
    return f'https://www.tiktok.com/@{handle}'


# ---------------- reading one search result ----------------
def clean(text):
    return re.sub(r'\s+', ' ', html_lib.unescape(re.sub(r'<[^>]+>', ' ', text or ''))).strip()


def handle_of(url):
    match = HANDLE.search(url or '')
    return match.group(1).lower() if match else None


def name_of(title, handle):
    """'Glow Aesthetics (@glowaesthetics) | TikTok' -> 'Glow Aesthetics'. Falls back to the handle."""
    title = clean(title)
    match = re.match(r'^(.*?)\s*\(@[\w.]+\)', title)
    name = match.group(1) if match else re.split(r'\s[|\-–—•·]\s', title)[0]
    name = re.sub(r'\s*(on\s+)?tiktok\s*$', '', name, flags=re.I).strip(' -|·@')
    return name[:80] if len(name) >= 2 and name.lower() != 'tiktok' else handle


def followers_of(text):
    match = FOLLOWERS.search(text or '')
    if not match:
        return None
    raw = match.group(1).replace(',', '').replace(' ', '').upper()
    scale = {'K': 1e3, 'M': 1e6, 'B': 1e9}.get(raw[-1], 1)
    try:
        return int(float(raw.rstrip('KMB')) * scale)
    except ValueError:
        return None


def bio_of(snippet):
    """The bio part of a result snippet, without TikTok's own 'N Followers, N Likes - Watch videos from...' boilerplate."""
    text = clean(snippet)
    text = re.sub(r'^[\d.,KMB\s]+Followers[^-–]*?[-–]\s*', '', text, flags=re.I)
    text = re.sub(r'\bWatch (the )?(latest )?videos? from [^.]*\.?', '', text, flags=re.I)
    return text.strip(' -–')[:400]


def contacts_in(text, country='NG'):
    """Emails, a phone number, a WhatsApp number and a website found in text. WhatsApp links are the strongest signal: they name a number that is on WhatsApp."""
    text = clean(text)
    emails = [e.lower() for e in EMAIL.findall(text) if not e.lower().endswith(('.png', '.jpg', '.gif'))]
    wa = next((m.group(1) for m in WA_LINK.finditer(text)), None)
    region = COUNTRIES.get(country, ('', ''))[0] and country
    phone = None
    if region:
        for found in phonenumbers.PhoneNumberMatcher(text, region):
            phone = found.raw_string
            break
    wa_number = wa
    if not wa_number and phone:
        number, kind = normalize_phone(phone, country)
        wa_number = number if kind == 'mobile' else None  # only a mobile number can be on WhatsApp
    site = None
    for raw in URL_IN_TEXT.findall(text):
        candidate = canonical_website(raw.rstrip('.,;'))
        if candidate and 'tiktok.com' not in host_of(candidate):
            site = candidate
            break
    return {'email': emails[0] if emails else None, 'phone': phone, 'wa_number': wa_number, 'website': site}


def score_of(name, bio, niche, location, contacts):
    """0-100: how much this looks like a real local business in the niche, and how reachable it is."""
    text = f'{name} {bio}'.lower()
    compact = re.sub(r'[^a-z0-9]', '', text)
    found = find_niche(niche)
    phrases = {re.sub(r'[^a-z0-9]', '', p) for p in [niche.lower(), *(found['aliases'] if found else [])]}  # "med spa" also matches "medspa" and "Med-Spa"
    words = set(re.findall(r'[a-z]{4,}', ' '.join([niche.lower(), *(found['aliases'] if found else [])])))
    points = 0
    points += 25 if any(len(p) >= 4 and p in compact for p in phrases) or any(w in text for w in words) else 0
    points += 20 if location and any(part.strip().lower() in text for part in location.split(',') if len(part.strip()) > 2) else 0
    points += 15 if BUSINESS.search(text) else 0
    points += 20 if contacts['wa_number'] else 10 if (contacts['phone'] or contacts['email']) else 0
    points += 5 if contacts['website'] else 0
    points -= 40 if NOT_BUSINESS.search(text) else 0
    return max(0, min(100, points))


def profile_from_hit(hit, niche='', location='', country='NG'):
    """One search result -> a profile dict, or None when it is not a TikTok account (or video) page."""
    url = hit.get('url') or ''
    handle = handle_of(url)
    if not handle or host_of(url).split('.')[-2:] != ['tiktok', 'com']:
        return None
    name = name_of(hit.get('title'), handle)
    snippet = hit.get('snippet') or hit.get('description') or ''
    bio = bio_of(snippet)
    contacts = contacts_in(f'{clean(hit.get("title"))} {snippet}', country)
    return {'handle': handle, 'name': name, 'bio': bio, 'url': profile_url(handle), 'followers': followers_of(snippet), **contacts,
            'niche': niche, 'location': location, 'country': country, 'score': score_of(name, bio, niche, location, contacts),
            'contact': 'contact' if (contacts['wa_number'] or contacts['email'] or contacts['phone']) else 'manual'}


# ---------------- the search provider ----------------
async def brave_search(client, key, query, count=20, country=''):
    """Results of one query as [{'url', 'title', 'snippet'}]. Raises TikTokError with a plain reason when the API refuses."""
    params = {'q': query, 'count': count}
    if country:
        params['country'] = country.lower()
    try:
        response = await client.get(BRAVE, params=params, headers={'X-Subscription-Token': key, 'Accept': 'application/json'})
    except httpx.HTTPError as exc:
        raise TikTokError(f'Could not reach the search service ({type(exc).__name__}).', 502)
    if response.status_code in (401, 403):
        raise TikTokError('The Brave Search key was refused. Check BRAVE_SEARCH_API_KEY.', 401)
    if response.status_code == 429:
        raise TikTokError('The search service says the monthly free credit or the rate limit is used up.', 429)
    if response.status_code != 200:
        raise TikTokError(f'The search service answered HTTP {response.status_code}.', 502)
    return [{'url': r.get('url', ''), 'title': r.get('title', ''), 'snippet': r.get('description', '')} for r in ((response.json() or {}).get('web') or {}).get('results', [])]


async def serper_search(client, key, query, count=20, country=''):
    """Serper.dev: Google results for one query as [{'url', 'title', 'snippet'}]. Raises TikTokError with a plain reason when the API refuses."""
    body = {'q': query, 'num': count}
    if country:
        body['gl'] = country.lower()
    try:
        response = await client.post(SERPER, json=body, headers={'X-API-KEY': key, 'Content-Type': 'application/json'})
    except httpx.HTTPError as exc:
        raise TikTokError(f'Could not reach the search service ({type(exc).__name__}).', 502)
    text = response.text.lower() if response.content else ''
    if response.status_code in (401, 403):
        raise TikTokError('The Serper key was refused. Check SERPER_API_KEY.', 401)
    if response.status_code == 429 or (response.status_code in (400, 402) and 'credit' in text):
        raise TikTokError('Serper says the credits or the rate limit are used up.', 429)
    if response.status_code != 200:
        raise TikTokError(f'The search service answered HTTP {response.status_code}.', 502)
    return [{'url': r.get('link', ''), 'title': r.get('title', ''), 'snippet': r.get('snippet', '')} for r in (response.json() or {}).get('organic', [])]


QUERY_VARIANTS = (
    'site:tiktok.com/@ {term} {place}',
    'site:tiktok.com/@ {term} {place} whatsapp',
    'site:tiktok.com/@ {term} {place} book appointment',
    'site:tiktok.com/@ {term} {place} dm to book',
    'site:tiktok.com/@ {term} {place} contact email',
    'site:tiktok.com {term} {place} business',
)


class TikTokEngine:
    def __init__(self, campaigns, settings, http=None, sleep=asyncio.sleep):
        self.campaigns, self.settings, self.http, self.sleep = campaigns, settings, http, sleep
        with campaigns.mu:
            campaigns.db.executescript(SCHEMA)
            campaigns.db.commit()
        self.busy = False
        self.last = None

    @property
    def q(self):
        return self.campaigns.q

    @property
    def x(self):
        return self.campaigns.x

    def provider(self):
        """('serper' | 'brave', key) for the search service to use, or None. Serper is used whenever its key is set."""
        if getattr(self.settings, 'serper_api_key', ''):
            return 'serper', self.settings.serper_api_key
        if getattr(self.settings, 'brave_search_api_key', ''):
            return 'brave', self.settings.brave_search_api_key
        return None

    def ready(self):
        return self.provider() is not None

    def queries_today(self):
        return self.q('SELECT COUNT(*) n FROM tiktok_runs WHERE day = ?', today())[0]['n']

    def budget_left(self):
        return max(0, self.settings.tiktok_queries_per_day - self.queries_today())

    def counts(self):
        row = self.q("SELECT COUNT(*) total, SUM(contact = 'contact') with_contact, SUM(contact = 'manual') manual, SUM(status = 'pushed') pushed,"
                     " SUM(status = 'contacted') contacted, SUM(status = 'skip') skipped FROM tiktok_profiles")[0]
        return {k: int(v or 0) for k, v in row.items()}

    def state(self):
        found = self.provider()
        return {'ready': self.ready(), 'provider': found[0] if found else None, 'busy': self.busy, 'queries_today': self.queries_today(), 'queries_per_day': self.settings.tiktok_queries_per_day,
                'budget_left': self.budget_left(), 'counts': self.counts(), 'last': self.last,
                'runs': self.q('SELECT at, niche, location, query, results, new_profiles, error FROM tiktok_runs ORDER BY id DESC LIMIT 12')}

    @contextlib.asynccontextmanager
    async def _client(self):
        if self.http:  # one that was handed in is shared, so it is not closed here
            yield self.http
        else:
            async with httpx.AsyncClient(timeout=30) as client:
                yield client

    def _save(self, profile, query, campaign_id=None):
        """Insert a new account, or refresh one already known without losing what you did with it. Returns True when it is new."""
        stamp = now()
        known = self.q('SELECT handle, contact FROM tiktok_profiles WHERE handle = ?', profile['handle'])
        if known:
            if profile['contact'] == 'contact' or known[0]['contact'] == 'manual':
                self.x('UPDATE tiktok_profiles SET name = ?, bio = ?, followers = COALESCE(?, followers), email = COALESCE(?, email), phone = COALESCE(?, phone),'
                       ' wa_number = COALESCE(?, wa_number), website = COALESCE(?, website), score = MAX(score, ?), contact = ?, updated_at = ? WHERE handle = ?',
                       profile['name'], profile['bio'], profile['followers'], profile['email'], profile['phone'], profile['wa_number'], profile['website'],
                       profile['score'], 'contact' if profile['contact'] == 'contact' else known[0]['contact'], stamp, profile['handle'])
            return False
        self.x('INSERT INTO tiktok_profiles(handle, name, bio, url, followers, email, phone, wa_number, website, niche, location, country, score, contact, campaign_id,'
               ' source_query, found_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
               profile['handle'], profile['name'], profile['bio'], profile['url'], profile['followers'], profile['email'], profile['phone'], profile['wa_number'],
               profile['website'], profile['niche'], profile['location'], profile['country'], profile['score'], profile['contact'], campaign_id, query, stamp, stamp)
        return True

    async def search(self, niche, location, country='NG', queries=3, campaign_id=None):
        """Runs up to `queries` searches for this niche in this place. Every account found is saved; returns what happened."""
        niche, location = (niche or '').strip(), (location or '').strip()
        if len(niche) < 2 or len(location) < 2:
            raise TikTokError('Say what kind of business and where, for example "med spa" in "Lagos".', 422)
        if country not in COUNTRIES:
            raise TikTokError('Choose a country from the list.', 422)
        if not self.ready():
            raise TikTokError('Add a search API key (SERPER_API_KEY, or BRAVE_SEARCH_API_KEY, in backend/.env) to search TikTok.', 503)
        if self.busy:
            raise TikTokError('A TikTok search is already running.', 409)
        self.busy = True
        summary = {'at': now(), 'niche': niche, 'location': location, 'queries': 0, 'results': 0, 'found': 0, 'new': 0, 'with_contact': 0, 'error': None}
        try:
            term = search_term(niche)
            place = f'{location} {COUNTRIES[country][0]}'
            used = self.q('SELECT COUNT(*) n FROM tiktok_runs WHERE niche = ? AND location = ?', niche.lower(), location.lower())[0]['n']
            provider, key = self.provider()
            run_search = serper_search if provider == 'serper' else brave_search
            async with self._client() as client:
                for i in range(max(1, int(queries))):
                    if self.budget_left() <= 0:
                        summary['error'] = f"Today's search budget ({self.settings.tiktok_queries_per_day} queries) is used up. It resets tomorrow."
                        break
                    query = QUERY_VARIANTS[(used + i) % len(QUERY_VARIANTS)].format(term=term, place=place)
                    try:
                        hits = await run_search(client, key, query, country=country)
                    except TikTokError as exc:
                        self.x('INSERT INTO tiktok_runs(day, at, niche, location, query, error) VALUES(?,?,?,?,?,?)', today(), now(), niche.lower(), location.lower(), query, str(exc))
                        summary['error'] = str(exc)
                        break
                    profiles = [p for p in (profile_from_hit(h, niche, location, country) for h in hits) if p]
                    new = sum(self._save(p, query, campaign_id) for p in {p['handle']: p for p in profiles}.values())
                    self.x('INSERT INTO tiktok_runs(day, at, niche, location, query, results, profiles, new_profiles) VALUES(?,?,?,?,?,?,?,?)',
                           today(), now(), niche.lower(), location.lower(), query, len(hits), len(profiles), new)
                    summary['queries'] += 1
                    summary['results'] += len(hits)
                    summary['found'] += len(profiles)
                    summary['new'] += new
                    summary['with_contact'] += sum(1 for p in profiles if p['contact'] == 'contact')
                    await self.sleep(1.1)  # stay well inside the search API's rate limit
        finally:
            self.busy = False
            self.last = summary
        return summary

    # ---------------- the list ----------------
    def list_profiles(self, status='', contact='', q='', offset=0, limit=25):
        where, args = [], []
        if status and status != 'all':
            where.append('status = ?')
            args.append(status)
        if contact in ('contact', 'manual'):
            where.append('contact = ?')
            args.append(contact)
        if q:
            where.append("(name || ' ' || handle || ' ' || bio || ' ' || location) LIKE ?")
            args.append(f'%{q}%')
        clause = ('WHERE ' + ' AND '.join(where)) if where else ''
        total = self.q(f'SELECT COUNT(*) n FROM tiktok_profiles {clause}', *args)[0]['n']
        rows = self.q(f'SELECT * FROM tiktok_profiles {clause} ORDER BY (status = \'new\') DESC, score DESC, found_at DESC LIMIT ? OFFSET ?', *args, limit, offset)
        return {'total': total, 'profiles': rows}

    def set_status(self, handle, status=None, note=None):
        if status is not None and status not in STATUSES:
            raise TikTokError('Status must be new, pushed, contacted or skip.', 422)
        if not self.q('SELECT 1 FROM tiktok_profiles WHERE handle = ?', handle.lower()):
            raise TikTokError('That TikTok account is not in the list.', 404)
        if status is not None:
            self.x('UPDATE tiktok_profiles SET status = ?, updated_at = ? WHERE handle = ?', status, now(), handle.lower())
        if note is not None:
            self.x('UPDATE tiktok_profiles SET note = ?, updated_at = ? WHERE handle = ?', note[:500], now(), handle.lower())
        return self.q('SELECT * FROM tiktok_profiles WHERE handle = ?', handle.lower())[0]

    # ---------------- feeding campaigns ----------------
    def candidates(self, campaign, limit=15):
        """Accounts with a way to reach them that this campaign has not used yet, shaped like the campaign's other lead candidates. They are marked as handed over."""
        found = self.q("SELECT * FROM tiktok_profiles WHERE status = 'new' AND contact = 'contact' AND score >= 35 AND lower(location) = lower(?) AND country = ?"
                       ' ORDER BY score DESC LIMIT ?', campaign['location'], campaign['country'], limit)
        out = []
        for p in found:
            if find_niche(campaign['niche']) and find_niche(p['niche']) and find_niche(campaign['niche'])['key'] != find_niche(p['niche'])['key']:
                continue
            out.append({'name': p['name'] or p['handle'], 'email': p['email'], 'phone': p['phone'], 'website': p['website'], 'wa_links': [p['wa_number']] if p['wa_number'] else [],
                        'site_phones': [p['phone']] if p['phone'] else [], 'source': 'tiktok', 'source_url': p['url']})
            self.x("UPDATE tiktok_profiles SET status = 'pushed', campaign_id = ?, updated_at = ? WHERE handle = ?", campaign['id'], now(), p['handle'])
        return out
