"""Facebook page search: finds Facebook business pages, pulls any contact details out of what is publicly shown about them, scores them, and keeps a list.

Like TikTok, Facebook only serves its pages to logged-in browsers, so this never reads facebook.com itself. It asks the same search API (Serper.dev or Brave Search)
for Facebook results. A result carries the page name and a snippet of its About text, which is where small businesses put their phone, WhatsApp, email and website.
Searches cost API credit, so there is a daily budget (FACEBOOK_QUERIES_PER_DAY).
"""
import asyncio
import contextlib
import re
from urllib.parse import parse_qs, urlparse

import httpx

from .campaigns import COUNTRIES, search_term
from .lead_helpers import host_of
from .niches import find_niche
from .tiktok import (BUSINESS, NOT_BUSINESS, TikTokError, brave_search, clean, contacts_in, now, serper_search, today)

FacebookError = TikTokError
STATUSES = ('new', 'pushed', 'contacted', 'skip')
# First path segments that are not a business page.
NOT_PAGES = {'groups', 'watch', 'marketplace', 'events', 'public', 'sharer', 'sharer.php', 'login', 'login.php', 'hashtag', 'photo', 'photo.php', 'photos', 'video', 'videos',
             'reel', 'reels', 'story.php', 'permalink.php', 'share', 'help', 'policies', 'privacy', 'gaming', 'stories', 'pages', 'search', 'l.php', 'tr', 'dialog', 'plugins'}
LIKES = re.compile(r'([\d.,]+\s?[KMB]?)\s+(?:likes|followers)', re.I)

SCHEMA = '''
CREATE TABLE IF NOT EXISTS facebook_pages (
  slug TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', bio TEXT NOT NULL DEFAULT '', url TEXT NOT NULL, likes INTEGER,
  email TEXT, phone TEXT, wa_number TEXT, website TEXT, niche TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '', country TEXT NOT NULL DEFAULT '',
  score INTEGER NOT NULL DEFAULT 0, contact TEXT NOT NULL DEFAULT 'manual', status TEXT NOT NULL DEFAULT 'new', note TEXT NOT NULL DEFAULT '',
  campaign_id TEXT, source_query TEXT NOT NULL DEFAULT '', found_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS facebook_pages_status ON facebook_pages(status, contact, score);
CREATE TABLE IF NOT EXISTS facebook_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, at TEXT NOT NULL, niche TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '',
  query TEXT NOT NULL, results INTEGER NOT NULL DEFAULT 0, pages INTEGER NOT NULL DEFAULT 0, new_pages INTEGER NOT NULL DEFAULT 0, error TEXT
);
'''

QUERY_VARIANTS = (
    'site:facebook.com {term} {place}',
    'site:facebook.com {term} {place} whatsapp',
    'site:facebook.com {term} {place} book appointment',
    'site:facebook.com {term} {place} contact email phone',
    'site:facebook.com {term} {place} call us',
    'site:facebook.com {term} {place} business page',
)


# ---------------- reading one search result ----------------
def slug_of(url):
    """The page's id from its address: 'facebook.com/GlowAesthetics/posts/1' -> 'glowaesthetics', 'profile.php?id=123' -> 'id:123'. None when it is not a page."""
    parsed = urlparse(url or '')
    host = host_of(url or '')
    if host.split('.')[-2:] != ['facebook', 'com']:
        return None
    parts = [p for p in parsed.path.split('/') if p]
    if not parts:
        return None
    first = parts[0].lower()
    if first == 'profile.php':
        ident = (parse_qs(parsed.query).get('id') or [''])[0]
        return f'id:{ident}' if ident.isdigit() else None
    if first == 'p' and len(parts) >= 2 and re.search(r'(\d{8,})$', parts[1]):
        return 'id:' + re.search(r'(\d{8,})$', parts[1]).group(1)  # /p/Name-123456789
    if first == 'people' and len(parts) >= 3 and parts[-1].isdigit():
        return f'id:{parts[-1]}'  # /people/Name/123456789
    if first == 'pages' and len(parts) >= 3 and parts[-1].isdigit():
        return f'id:{parts[-1]}'  # /pages/Name/123456
    if first in NOT_PAGES or not re.fullmatch(r'[A-Za-z0-9.\-]{5,80}', parts[0]):
        return None
    return first


def page_url(slug):
    return f'https://www.facebook.com/profile.php?id={slug[3:]}' if slug.startswith('id:') else f'https://www.facebook.com/{slug}'


def name_of(title, slug):
    """'Glow Aesthetics - Home | Facebook' -> 'Glow Aesthetics'."""
    name = re.split(r'\s[|\-–—•·]\s', clean(title))[0]
    name = re.sub(r'\s*(on\s+)?facebook\s*$', '', name, flags=re.I).strip(' -|·')
    return name[:80] if len(name) >= 2 and name.lower() != 'facebook' else slug.lstrip('id:')


def likes_of(text):
    match = LIKES.search(text or '')
    if not match:
        return None
    raw = match.group(1).replace(',', '').replace(' ', '').upper()
    scale = {'K': 1e3, 'M': 1e6, 'B': 1e9}.get(raw[-1], 1)
    try:
        return int(float(raw.rstrip('KMB')) * scale)
    except ValueError:
        return None


def bio_of(snippet):
    """The About part of a snippet, without Facebook's '1,234 likes · 5 talking about this' boilerplate."""
    text = clean(snippet)
    text = re.sub(r'[\d.,KMB]+\s+(likes|followers|talking about this|were here)[^.]*?[.·]\s*', '', text, flags=re.I)
    return text.strip(' -–·.')[:400]


def score_of(name, bio, niche, location, contacts):
    """0-100: how much this looks like a real local business in the niche, and how reachable it is."""
    text = f'{name} {bio}'.lower()
    compact = re.sub(r'[^a-z0-9]', '', text)
    found = find_niche(niche)
    aliases = [niche.lower(), *(found['aliases'] if found else [])]
    phrases = {re.sub(r'[^a-z0-9]', '', p) for p in aliases}
    words = set(re.findall(r'[a-z]{4,}', ' '.join(aliases)))
    points = 25 if any(len(p) >= 4 and p in compact for p in phrases) or any(w in text for w in words) else 0
    points += 20 if location and any(part.strip().lower() in text for part in location.split(',') if len(part.strip()) > 2) else 0
    points += 15 if BUSINESS.search(text) else 0
    points += 20 if contacts['wa_number'] else 10 if (contacts['phone'] or contacts['email']) else 0
    points += 5 if contacts['website'] else 0
    points -= 40 if NOT_BUSINESS.search(text) else 0
    return max(0, min(100, points))


def page_from_hit(hit, niche='', location='', country='NG'):
    """One search result -> a page dict, or None when it is not a Facebook business page."""
    slug = slug_of(hit.get('url'))
    if not slug:
        return None
    name = name_of(hit.get('title'), slug)
    snippet = hit.get('snippet') or hit.get('description') or ''
    bio = bio_of(snippet)
    contacts = contacts_in(f'{clean(hit.get("title"))} {snippet}', country)
    contacts['website'] = None if contacts['website'] and 'facebook.com' in host_of(contacts['website']) else contacts['website']
    return {'slug': slug, 'name': name, 'bio': bio, 'url': page_url(slug), 'likes': likes_of(snippet), **contacts, 'niche': niche, 'location': location, 'country': country,
            'score': score_of(name, bio, niche, location, contacts), 'contact': 'contact' if (contacts['wa_number'] or contacts['email'] or contacts['phone']) else 'manual'}


class FacebookEngine:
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
        if getattr(self.settings, 'serper_api_key', ''):
            return 'serper', self.settings.serper_api_key
        if getattr(self.settings, 'brave_search_api_key', ''):
            return 'brave', self.settings.brave_search_api_key
        return None

    def ready(self):
        return self.provider() is not None

    def queries_today(self):
        return self.q('SELECT COUNT(*) n FROM facebook_runs WHERE day = ?', today())[0]['n']

    def budget_left(self):
        return max(0, self.settings.facebook_queries_per_day - self.queries_today())

    def counts(self):
        row = self.q("SELECT COUNT(*) total, SUM(contact = 'contact') with_contact, SUM(contact = 'manual') manual, SUM(status = 'pushed') pushed,"
                     " SUM(status = 'contacted') contacted, SUM(status = 'skip') skipped FROM facebook_pages")[0]
        return {k: int(v or 0) for k, v in row.items()}

    def state(self):
        found = self.provider()
        return {'ready': self.ready(), 'provider': found[0] if found else None, 'busy': self.busy, 'queries_today': self.queries_today(), 'queries_per_day': self.settings.facebook_queries_per_day,
                'budget_left': self.budget_left(), 'counts': self.counts(), 'last': self.last,
                'runs': self.q('SELECT at, niche, location, query, results, new_pages, error FROM facebook_runs ORDER BY id DESC LIMIT 12')}

    @contextlib.asynccontextmanager
    async def _client(self):
        if self.http:
            yield self.http
        else:
            async with httpx.AsyncClient(timeout=30) as client:
                yield client

    def _save(self, page, query, campaign_id=None):
        """Insert a new page, or refresh one already known without losing what you did with it. Returns True when it is new."""
        stamp = now()
        known = self.q('SELECT slug, contact FROM facebook_pages WHERE slug = ?', page['slug'])
        if known:
            if page['contact'] == 'contact' or known[0]['contact'] == 'manual':
                self.x('UPDATE facebook_pages SET name = ?, bio = ?, likes = COALESCE(?, likes), email = COALESCE(?, email), phone = COALESCE(?, phone),'
                       ' wa_number = COALESCE(?, wa_number), website = COALESCE(?, website), score = MAX(score, ?), contact = ?, updated_at = ? WHERE slug = ?',
                       page['name'], page['bio'], page['likes'], page['email'], page['phone'], page['wa_number'], page['website'], page['score'],
                       'contact' if page['contact'] == 'contact' else known[0]['contact'], stamp, page['slug'])
            return False
        self.x('INSERT INTO facebook_pages(slug, name, bio, url, likes, email, phone, wa_number, website, niche, location, country, score, contact, campaign_id,'
               ' source_query, found_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
               page['slug'], page['name'], page['bio'], page['url'], page['likes'], page['email'], page['phone'], page['wa_number'], page['website'],
               page['niche'], page['location'], page['country'], page['score'], page['contact'], campaign_id, query, stamp, stamp)
        return True

    async def search(self, niche, location, country='NG', queries=3, campaign_id=None):
        """Runs up to `queries` searches for this niche in this place. Every page found is saved; returns what happened."""
        niche, location = (niche or '').strip(), (location or '').strip()
        if len(niche) < 2 or len(location) < 2:
            raise FacebookError('Say what kind of business and where, for example "med spa" in "Lagos".', 422)
        if country not in COUNTRIES:
            raise FacebookError('Choose a country from the list.', 422)
        if not self.ready():
            raise FacebookError('Add a search API key (SERPER_API_KEY, or BRAVE_SEARCH_API_KEY, in backend/.env) to search Facebook.', 503)
        if self.busy:
            raise FacebookError('A Facebook search is already running.', 409)
        self.busy = True
        summary = {'at': now(), 'niche': niche, 'location': location, 'queries': 0, 'results': 0, 'found': 0, 'new': 0, 'with_contact': 0, 'error': None}
        try:
            term = search_term(niche)
            place = f'{location} {COUNTRIES[country][0]}'
            used = self.q('SELECT COUNT(*) n FROM facebook_runs WHERE niche = ? AND location = ?', niche.lower(), location.lower())[0]['n']
            provider, key = self.provider()
            run_search = serper_search if provider == 'serper' else brave_search
            async with self._client() as client:
                for i in range(max(1, int(queries))):
                    if self.budget_left() <= 0:
                        summary['error'] = f"Today's search budget ({self.settings.facebook_queries_per_day} queries) is used up. It resets tomorrow."
                        break
                    query = QUERY_VARIANTS[(used + i) % len(QUERY_VARIANTS)].format(term=term, place=place)
                    try:
                        hits = await run_search(client, key, query, country=country)
                    except FacebookError as exc:
                        self.x('INSERT INTO facebook_runs(day, at, niche, location, query, error) VALUES(?,?,?,?,?,?)', today(), now(), niche.lower(), location.lower(), query, str(exc))
                        summary['error'] = str(exc)
                        break
                    pages = [p for p in (page_from_hit(h, niche, location, country) for h in hits) if p]
                    new = sum(self._save(p, query, campaign_id) for p in {p['slug']: p for p in pages}.values())
                    self.x('INSERT INTO facebook_runs(day, at, niche, location, query, results, pages, new_pages) VALUES(?,?,?,?,?,?,?,?)',
                           today(), now(), niche.lower(), location.lower(), query, len(hits), len(pages), new)
                    summary['queries'] += 1
                    summary['results'] += len(hits)
                    summary['found'] += len(pages)
                    summary['new'] += new
                    summary['with_contact'] += sum(1 for p in pages if p['contact'] == 'contact')
                    await self.sleep(1.1)
        finally:
            self.busy = False
            self.last = summary
        return summary

    # ---------------- the list ----------------
    def list_pages(self, status='', contact='', q='', offset=0, limit=25):
        where, args = [], []
        if status and status != 'all':
            where.append('status = ?')
            args.append(status)
        if contact in ('contact', 'manual'):
            where.append('contact = ?')
            args.append(contact)
        if q:
            where.append("(name || ' ' || slug || ' ' || bio || ' ' || location) LIKE ?")
            args.append(f'%{q}%')
        clause = ('WHERE ' + ' AND '.join(where)) if where else ''
        total = self.q(f'SELECT COUNT(*) n FROM facebook_pages {clause}', *args)[0]['n']
        rows = self.q(f"SELECT * FROM facebook_pages {clause} ORDER BY (status = 'new') DESC, score DESC, found_at DESC LIMIT ? OFFSET ?", *args, limit, offset)
        return {'total': total, 'pages': rows}

    def set_status(self, slug, status=None, note=None):
        if status is not None and status not in STATUSES:
            raise FacebookError('Status must be new, pushed, contacted or skip.', 422)
        if not self.q('SELECT 1 FROM facebook_pages WHERE slug = ?', slug.lower()):
            raise FacebookError('That Facebook page is not in the list.', 404)
        if status is not None:
            self.x('UPDATE facebook_pages SET status = ?, updated_at = ? WHERE slug = ?', status, now(), slug.lower())
        if note is not None:
            self.x('UPDATE facebook_pages SET note = ?, updated_at = ? WHERE slug = ?', note[:500], now(), slug.lower())
        return self.q('SELECT * FROM facebook_pages WHERE slug = ?', slug.lower())[0]

    # ---------------- feeding campaigns ----------------
    def candidates(self, campaign, limit=15):
        """Pages with a way to reach them that this campaign has not used yet, shaped like the campaign's other lead candidates. They are marked as handed over."""
        found = self.q("SELECT * FROM facebook_pages WHERE status = 'new' AND contact = 'contact' AND score >= 35 AND lower(location) = lower(?) AND country = ?"
                       ' ORDER BY score DESC LIMIT ?', campaign['location'], campaign['country'], limit)
        want = find_niche(campaign['niche'])
        out = []
        for p in found:
            have = find_niche(p['niche'])
            if want and have and want['key'] != have['key']:
                continue
            out.append({'name': p['name'], 'email': p['email'], 'phone': p['phone'], 'website': p['website'], 'wa_links': [p['wa_number']] if p['wa_number'] else [],
                        'site_phones': [p['phone']] if p['phone'] else [], 'source': 'facebook', 'source_url': p['url']})
            self.x("UPDATE facebook_pages SET status = 'pushed', campaign_id = ?, updated_at = ? WHERE slug = ?", campaign['id'], now(), p['slug'])
        return out
