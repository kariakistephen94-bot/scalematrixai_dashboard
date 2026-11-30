"""Campaigns: choose a niche and a place; the system finds the businesses, then messages them on WhatsApp and by email.

One campaign = niche + location + channels + message copy. While a campaign is running:
  * Discovery looks for businesses in that niche and place (Google Places when GOOGLE_MAPS_API_KEY is set, plus OpenStreetMap and public
    web search, always free). Each business website is read for a published email, phone and WhatsApp link. Nothing is logged into.
  * WhatsApp leads are handed to the outreach service (outreach/), which owns the WhatsApp accounts, warm-up, pacing, follow-ups,
    opt-outs and replies. Every message is pre-rendered here so the outreach service stays copy-agnostic.
  * Email leads are sent through the connected mailboxes during local business hours, with random gaps, per-campaign daily limits,
    a suppression list and an identification + opt-out footer.
Copy can be drafted with OpenAI (if configured) or from a plain, honest template. No claims about the recipient are invented.
"""
import asyncio
import hashlib
import html as html_lib
import json
import random
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import phonenumbers
from phonenumbers import PhoneNumberType as PT

from . import events
from .email_engine import NAME_BAD, NO_SEND, NOT_COMPANY, candidate_from_hit, good_email, resolves
from .lead_helpers import EMAIL, canonical_website, host_of, pick_email, web_search, website_page
from .mailboxes import MailError, valid_email
from .niches import PITCHES, WA_FOLLOWUPS, catalog, default_offer, default_pitch, find_niche, pitch_offer

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DB = ROOT / 'backend' / '.campaigns' / 'campaigns.db'
UA = 'LeadFinder/1.0'
NOMINATIM = 'https://nominatim.openstreetmap.org/search'
OVERPASS = ('https://overpass-api.de/api/interpreter', 'https://overpass.kumi.systems/api/interpreter')
PLACES = 'https://places.googleapis.com/v1/places:searchText'

# ISO code -> (name, default timezone). Numbers are parsed against this country when they are written nationally.
COUNTRIES = {
    'NG': ('Nigeria', 'Africa/Lagos'), 'GH': ('Ghana', 'Africa/Accra'), 'KE': ('Kenya', 'Africa/Nairobi'), 'ZA': ('South Africa', 'Africa/Johannesburg'),
    'EG': ('Egypt', 'Africa/Cairo'), 'US': ('United States', 'America/Chicago'), 'CA': ('Canada', 'America/Toronto'), 'MX': ('Mexico', 'America/Mexico_City'),
    'BR': ('Brazil', 'America/Sao_Paulo'), 'GB': ('United Kingdom', 'Europe/London'), 'IE': ('Ireland', 'Europe/Dublin'),
    'FR': ('France', 'Europe/Paris'), 'ES': ('Spain', 'Europe/Madrid'), 'IT': ('Italy', 'Europe/Rome'), 'NL': ('Netherlands', 'Europe/Amsterdam'),
    'PT': ('Portugal', 'Europe/Lisbon'), 'TR': ('Turkey', 'Europe/Istanbul'), 'AE': ('United Arab Emirates', 'Asia/Dubai'), 'SA': ('Saudi Arabia', 'Asia/Riyadh'),
    'IN': ('India', 'Asia/Kolkata'), 'PK': ('Pakistan', 'Asia/Karachi'), 'PH': ('Philippines', 'Asia/Manila'), 'ID': ('Indonesia', 'Asia/Jakarta'),
    'SG': ('Singapore', 'Asia/Singapore'), 'AU': ('Australia', 'Australia/Sydney'), 'NZ': ('New Zealand', 'Pacific/Auckland'),
}
# +1 numbers are mostly "fixed line or mobile": only trust them for WhatsApp when the business publishes a WhatsApp link.
AMBIGUOUS_MOBILE = {'US', 'CA'}
CHANNELS = ('whatsapp', 'email')
STATUSES = ('draft', 'running', 'paused', 'archived')
WINDOW = (9.0, 17.0)  # local business hours for email, weekdays

STOP_WORDS = {'and', 'the', 'for', 'in', 'of', 'companies', 'company', 'services', 'service', 'business', 'businesses', 'shops', 'shop', 'agencies', 'agency',
              'firms', 'firm', 'near', 'me', 'best', 'top', 'local', 'providers', 'stores', 'store'}
OSM_TAGS = {
    'restaurant': ['["amenity"="restaurant"]'], 'cafe': ['["amenity"="cafe"]'], 'hotel': ['["tourism"="hotel"]'], 'dentist': ['["amenity"="dentist"]'],
    'dental': ['["amenity"="dentist"]'], 'pharmacy': ['["amenity"="pharmacy"]'], 'gym': ['["leisure"="fitness_centre"]'], 'fitness': ['["leisure"="fitness_centre"]'],
    'salon': ['["shop"="hairdresser"]', '["shop"="beauty"]'], 'barber': ['["shop"="hairdresser"]'], 'bakery': ['["shop"="bakery"]'], 'clinic': ['["amenity"="clinic"]', '["amenity"="doctors"]'],
    'lawyer': ['["office"="lawyer"]'], 'law firm': ['["office"="lawyer"]'], 'accountant': ['["office"="accountant"]'], 'accounting': ['["office"="accountant"]'],
    'real estate': ['["office"="estate_agent"]'], 'estate agent': ['["office"="estate_agent"]'], 'car repair': ['["shop"="car_repair"]'], 'mechanic': ['["shop"="car_repair"]'],
    'plumber': ['["craft"="plumber"]'], 'electrician': ['["craft"="electrician"]'], 'roofing': ['["craft"="roofer"]'], 'veterinar': ['["amenity"="veterinary"]'],
    'school': ['["amenity"="school"]'], 'supermarket': ['["shop"="supermarket"]'], 'boutique': ['["shop"="boutique"]', '["shop"="clothes"]'], 'spa': ['["leisure"="spa"]', '["shop"="beauty"]'],
}
LEGAL_SUFFIX = re.compile(r'(?:,?\s+)(?:limited|ltd\.?|plc\.?|llc\.?|inc\.?|incorporated|corporation|corp\.?|nigeria|gmbh)\s*$', re.I)
WA_LINK = re.compile(r'(?:wa\.me/|api\.whatsapp\.com/send/?\?(?:[^"\s]*&)?phone=|whatsapp://send\?(?:[^"\s]*&)?phone=)\+?(\d{7,15})', re.I)


def now():
    return datetime.now(ZoneInfo('UTC')).isoformat()


# ---------- pure helpers ----------
def normalize_phone(raw, country, strict=True):
    """('2348031234567', 'mobile') | (digits, 'landline') | (None, 'none'). Digits include the country code, no '+'.
    With `strict`, a number from another country is refused: a campaign for Lagos must not message a Togo number found on a directory page."""
    try:
        number = phonenumbers.parse(str(raw), country)
    except phonenumbers.NumberParseException:
        return None, 'none'
    if not phonenumbers.is_valid_number(number):
        return None, 'none'
    if strict:
        allowed = {'US', 'CA'} if country in AMBIGUOUS_MOBILE else {country}
        if phonenumbers.region_code_for_number(number) not in allowed:
            return None, 'none'
    digits = phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164).lstrip('+')
    kind = phonenumbers.number_type(number)
    if kind == PT.MOBILE or (kind == PT.FIXED_LINE_OR_MOBILE and country not in AMBIGUOUS_MOBILE):
        return digits, 'mobile'
    if kind in (PT.FIXED_LINE, PT.FIXED_LINE_OR_MOBILE, PT.VOIP):
        return digits, 'landline'
    return None, 'none'


DIRECTORY_HOST = re.compile(r'directory|yellow|listing|businesslist|finelib|vconnect|goafrica|jiji|yalwa|cylex|hotfrog|brabys|galleria|ngex|kompass|findlocal|tupalo|'
                            r'foursquare|trustpilot|wikipedia|medium\.|blog|pressreader|scribd|slideshare|eventbrite|booking\.|tripadvisor|expat|clutch|sortlist', re.I)
LISTICLE_NAME = re.compile(r'\b(top|best)\s+\d+|\blist of\b|\bdirectory\b|\bnear me\b|\bcompanies in\b|\bclinics in\b|\bservices in\b', re.I)


def directory_like(name, host, campaign):
    """True for listing sites and article titles ("Dentists & Dental Clinics in Nigeria"), which are not businesses to contact."""
    if DIRECTORY_HOST.search(host or '') or LISTICLE_NAME.search(name or ''):
        return True
    places = [COUNTRIES[campaign['country']][0], campaign['location']]
    return any(re.search(rf'\b(in|near|around)\s+{re.escape(p.lower())}\b', (name or '').lower()) for p in places if p)


def short_name(name):
    """'Sunrise Hotels Ltd - Wuse Branch' -> 'Sunrise Hotels'; '' when it cannot be shortened safely."""
    text = re.sub(r'\s+', ' ', re.sub(r'[\x00-\x1f\x7f]', ' ', str(name or ''))).strip()
    text = re.sub(r'\s+(?:\||[–—]|-)\s+[^|]*(?:branch|outlet|location)\s*$', '', text, flags=re.I).strip()
    while True:
        nxt = LEGAL_SUFFIX.sub('', text).strip().strip(',')
        if nxt == text:
            break
        text = nxt
    return text if 0 < len(text) <= 40 else ''


def niche_words(niche):
    return [w for w in re.findall(r'[a-z0-9]+', niche.lower()) if len(w) > 2 and w not in STOP_WORDS][:3]


def osm_selectors(niche):
    entry = find_niche(niche)
    if entry:
        return entry['osm']
    lowered = niche.lower()
    for key, selectors in OSM_TAGS.items():
        if key in lowered:
            return selectors
    words = [w[:-1] if len(w) > 4 and w.endswith('s') else w for w in niche_words(niche)]
    return [f'["name"~"{"|".join(words)}",i]'] if words else []


def search_term(niche):
    entry = find_niche(niche)
    return entry['query'] if entry else niche


def query_variants(niche, location, country_name):
    niche = search_term(niche)
    place = f'{location}, {country_name}'
    return [f'{niche} in {place}', f'best {niche} in {place}', f'{niche} companies near {place}', f'{niche} services {place}', f'{niche} contact {place}',
            f'top rated {niche} {place}']


def places_problem(status):
    """Plain-language reason a Google Places request failed (it used to be swallowed, so a spent quota looked like 'no businesses')."""
    if status == 429:
        return 'Google Maps daily search limit reached, so no new leads can be found from Google until it resets (midnight Pacific time, about 09:00 in Lagos). Raise the "Text Search" quota in Google Cloud to find more.'
    if status in (401, 403):
        return 'Google Maps rejected the API key (check GOOGLE_MAPS_API_KEY, that Places API (New) is enabled, and billing).'
    return f'Google Maps search failed (HTTP {status}); it will retry.'


class Placeholders(dict):
    def __missing__(self, key):
        return ''


def render(template, lead, campaign):
    business = lead.get('short_name') or short_name(lead.get('name')) or 'your business'
    niche = find_niche(campaign['niche'])
    plural = niche['plural'] if niche else campaign['niche'].lower()
    singular = niche['label'].lower() if niche else campaign['niche'].lower()
    values = Placeholders(business_niche=plural, business_nitche=singular, business=business, name=lead.get('name') or business, city=lead.get('city') or campaign['location'], niche=campaign['niche'],
                          sender=campaign['sender_name'], company=campaign['company'], offer=campaign['offer'])
    return re.sub(r'\{(\w+)\}', lambda m: values[m.group(1)], str(template or '')).strip()


def default_copy(niche, offer='', sender='', company='', pitch=None):
    pitch = pitch if pitch in PITCHES else default_pitch(niche)
    spec = PITCHES[pitch]
    text = offer.strip() or pitch_offer(niche, pitch)
    return {
        'wa_template': spec['wa_first'],
        'wa_followups': list(spec['wa_followups']),
        'email_followups': list(spec['email_followups']),
        'email_subject': spec['email_subject'],
        'email_body': spec['email_body'],
        'offer': text,
        'pitch': pitch,
    }


def email_footer(campaign):
    lines = ['', 'P.S. If this isn\'t relevant, just reply "no thanks" and I won\'t follow up.']
    if (campaign.get('postal_address') or '').strip():
        address = campaign['postal_address'].strip()
        lines += ['', f"{campaign['company']}, {address}" if campaign['company'] else address]
    return '\n'.join(lines)


def in_email_window(campaign, at):
    local = at.astimezone(ZoneInfo(campaign['tz']))
    return local.weekday() < 5 and WINDOW[0] <= local.hour + local.minute / 60 < WINDOW[1]


def local_day_start_utc(tz, at):
    local = at.astimezone(ZoneInfo(tz))
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(ZoneInfo('UTC')).isoformat()


class CampaignError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# ---------- link to the WhatsApp outreach service ----------
class OutreachLink:
    """Server-to-server client for outreach/ (WhatsApp accounts, pacing, follow-ups, replies)."""

    def __init__(self, settings, http=None):
        self.settings, self.http = settings, http

    @property
    def configured(self):
        return bool(self.settings.outreach_token)

    async def call(self, method, path, body=None):
        if not self.configured:
            raise CampaignError('WhatsApp sending is not linked yet. Set OUTREACH_TOKEN in backend/.env (the outreach service DASHBOARD_TOKEN).', 503)
        headers = {'Authorization': f'Bearer {self.settings.outreach_token}', 'Content-Type': 'application/json'}
        url = self.settings.outreach_url.rstrip('/') + path
        try:
            if self.http is not None:
                response = await self.http.request(method, url, headers=headers, json=body, timeout=30)
            else:
                async with httpx.AsyncClient(timeout=30) as client:
                    response = await client.request(method, url, headers=headers, json=body)
        except httpx.HTTPError as exc:
            raise CampaignError('The WhatsApp outreach service is not running. Start it with `npm start` in outreach/.', 503) from exc
        if response.status_code == 401:
            raise CampaignError('OUTREACH_TOKEN does not match the outreach service DASHBOARD_TOKEN.', 503)
        if response.is_error:
            try:
                detail = response.json().get('error') or ''
            except ValueError:
                detail = ''
            raise CampaignError(f'The outreach service refused the request ({detail or response.status_code}).', 502)
        return response.json()


SCHEMA = """
CREATE TABLE IF NOT EXISTS campaigns (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, niche TEXT NOT NULL, country TEXT NOT NULL, location TEXT NOT NULL,
  channels TEXT NOT NULL, status TEXT NOT NULL, daily_limit INTEGER NOT NULL, lead_goal INTEGER NOT NULL, tz TEXT NOT NULL,
  sender_name TEXT NOT NULL DEFAULT '', company TEXT NOT NULL DEFAULT '', offer TEXT NOT NULL DEFAULT '', postal_address TEXT NOT NULL DEFAULT '',
  wa_template TEXT NOT NULL DEFAULT '', wa_followups TEXT NOT NULL DEFAULT '[]', followup_days TEXT NOT NULL DEFAULT '[2,5,9]',
  email_subject TEXT NOT NULL DEFAULT '', email_body TEXT NOT NULL DEFAULT '',
  step INTEGER NOT NULL DEFAULT 0, last_search_at TEXT, runs_day TEXT, runs_today INTEGER NOT NULL DEFAULT 0, error TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS leads (
  campaign_id TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, short_name TEXT, city TEXT, address TEXT, website TEXT, host TEXT,
  email TEXT, phone TEXT, phone_type TEXT, wa_number TEXT, wa_source TEXT, rating REAL, reviews INTEGER,
  source TEXT, source_url TEXT, found_at TEXT NOT NULL, reachable INTEGER NOT NULL DEFAULT 0,
  wa_status TEXT NOT NULL DEFAULT 'none', email_status TEXT NOT NULL DEFAULT 'none',
  emailed_at TEXT, mailbox TEXT, mailbox_id TEXT, subject TEXT, message_id TEXT, thread_id TEXT,
  replied_at TEXT, reply_snippet TEXT, bounced_at TEXT, reply_checked_at TEXT, error TEXT,
  PRIMARY KEY (campaign_id, id)
);
CREATE INDEX IF NOT EXISTS leads_status ON leads(campaign_id, reachable, email_status, wa_status);
CREATE TABLE IF NOT EXISTS suppress (email TEXT PRIMARY KEY);
"""
CAMPAIGN_FIELDS = ('name', 'niche', 'country', 'location', 'channels', 'daily_limit', 'lead_goal', 'tz', 'sender_name', 'company', 'offer', 'postal_address',
                   'wa_template', 'wa_followups', 'followup_days', 'email_subject', 'email_body', 'email_followups', 'sources', 'pitch', 'account')
JSON_FIELDS = ('wa_followups', 'followup_days', 'email_followups')
LIST_FIELDS = ('channels', 'sources')
SOCIAL = ('facebook', 'tiktok')
MIGRATIONS = {
    'campaigns': [('email_followups', "TEXT NOT NULL DEFAULT '[]'"), ('sources', "TEXT NOT NULL DEFAULT 'facebook,tiktok'"),
                  ('pitch', "TEXT NOT NULL DEFAULT ''"), ('account', "TEXT NOT NULL DEFAULT ''")],
    'leads': [('email_followups_sent', 'INTEGER NOT NULL DEFAULT 0'), ('email_next_followup_at', 'TEXT'), ('email_last_at', 'TEXT'), ('email_auto_at', 'TEXT'),
              ('email_auto_count', 'INTEGER NOT NULL DEFAULT 0')],
}


class Campaigns:
    def __init__(self, settings, mailboxes, ai=None, http=None, sleep=asyncio.sleep, rng=random, path=None, link=None):
        self.settings, self.mailboxes, self.ai, self.http, self.sleep, self.rng = settings, mailboxes, ai, http, sleep, rng
        self.link = link or OutreachLink(settings, http)
        path = Path(path) if path else DEFAULT_DB
        if str(path) != ':memory:':
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        for table, columns in MIGRATIONS.items():  # databases created by earlier versions gain the new columns
            have = {r['name'] for r in self.db.execute(f'PRAGMA table_info({table})')}
            for name, ddl in columns:
                if name not in have:
                    self.db.execute(f'ALTER TABLE {table} ADD COLUMN {name} {ddl}')
        self.db.commit()
        self.mu = threading.Lock()
        self.busy = set()
        self.places_errors = {}
        self.cache = {}  # campaign id -> {'at', 'counts', 'sent_today', 'by_phone', 'error'} from the outreach service
        self.bboxes = {}
        self.next_email_at = None
        self.email_state = 'starting'

    # ---------- storage ----------
    def q(self, sql, *args):
        with self.mu:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def x(self, sql, *args):
        with self.mu:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur.rowcount

    @staticmethod
    def _out(row):
        if not row:
            return None
        row = dict(row)
        for key in LIST_FIELDS:
            row[key] = [c for c in (row.get(key) or '').split(',') if c]
        for key in JSON_FIELDS:
            row[key] = json.loads(row.get(key) or '[]')
        return row

    @staticmethod
    def _store(key, value):
        return ','.join(value) if key in LIST_FIELDS else json.dumps(value) if key in JSON_FIELDS else value

    def get(self, campaign_id):
        rows = self.q('SELECT * FROM campaigns WHERE id = ?', campaign_id)
        return self._out(rows[0]) if rows else None

    def need(self, campaign_id):
        campaign = self.get(campaign_id)
        if not campaign:
            raise CampaignError('Campaign not found.', 404)
        return campaign

    # ---------- validation ----------
    def clean(self, data, base=None):
        """Merge user input onto `base` (or defaults) and validate. Returns the full set of editable fields."""
        merged = {**(base or {}), **{k: v for k, v in data.items() if k in CAMPAIGN_FIELDS and v is not None}}
        for key in ('name', 'niche', 'location', 'sender_name', 'company', 'offer', 'postal_address', 'email_subject', 'email_body', 'wa_template'):
            merged[key] = str(merged.get(key) or '').strip()
        merged['niche'], merged['location'] = merged['niche'][:80], merged['location'][:80]
        if len(merged['niche']) < 2:
            raise CampaignError('Tell us which niche to target, for example "dentists" or "solar installers".', 422)
        if len(merged['location']) < 2:
            raise CampaignError('Tell us where to look, for example "Lagos" or "Austin, Texas".', 422)
        country = str(merged.get('country') or '').upper()
        if country not in COUNTRIES:
            raise CampaignError('Choose a country from the list.', 422)
        merged['country'] = country
        channels = merged.get('channels') or []
        if isinstance(channels, str):
            channels = channels.split(',')
        channels = [c for c in CHANNELS if c in channels]
        if not channels:
            raise CampaignError('Choose WhatsApp, email, or both.', 422)
        merged['channels'] = channels
        tz = merged.get('tz') or COUNTRIES[country][1]
        try:
            ZoneInfo(tz)
        except Exception as exc:
            raise CampaignError('That timezone is not recognised.', 422) from exc
        merged['tz'] = tz
        merged['daily_limit'] = max(1, min(int(merged.get('daily_limit') or 40), 300))
        merged['lead_goal'] = max(10, min(int(merged.get('lead_goal') or 300), 5000))
        merged['name'] = merged['name'][:80] or f"{merged['niche'].title()} in {merged['location']}"
        pitch = str(merged.get('pitch') or '').lower()
        merged['pitch'] = pitch if pitch in PITCHES else default_pitch(merged['niche'])
        account = str(merged.get('account') or '').lower()
        if account and not re.fullmatch(r'[a-f]', account):
            raise CampaignError('Choose one of your WhatsApp numbers, or leave it on any.', 422)
        merged['account'] = account
        copy = default_copy(merged['niche'], merged['offer'], merged['sender_name'], merged['company'], merged['pitch'])
        merged['offer'] = merged['offer'] or copy['offer']
        for key in ('wa_template', 'email_subject', 'email_body'):
            merged[key] = merged[key] or copy[key]
        def texts(key):
            value = merged.get(key)
            value = copy[key] if value is None or value == '' else value
            return [str(t).strip()[:1500] for t in value if str(t).strip()][:3]
        wa, mail = texts('wa_followups'), texts('email_followups')
        days = merged.get('followup_days') or [2, 5, 9]
        days = sorted({int(d) for d in days if 1 <= int(d) <= 30})[:3]
        merged['followup_days'] = days
        merged['wa_followups'], merged['email_followups'] = wa[:len(days)], mail[:len(days)]
        sources = merged.get('sources')
        sources = list(SOCIAL) if sources is None else sources
        if isinstance(sources, str):
            sources = sources.split(',')
        merged['sources'] = [x for x in SOCIAL if x in sources]
        for key, limit in (('wa_template', 1200), ('email_body', 4000), ('email_subject', 200), ('offer', 600), ('postal_address', 300)):
            merged[key] = merged[key][:limit]
        return merged

    # ---------- CRUD ----------
    async def create(self, data, start=True):
        fields = self.clean(data)
        campaign_id = uuid.uuid4().hex[:12]
        stamp = now()
        columns = ['id', 'status', 'created_at', 'updated_at', *CAMPAIGN_FIELDS]
        values = [campaign_id, 'draft', stamp, stamp, *(self._store(k, fields[k]) for k in CAMPAIGN_FIELDS)]
        self.x(f"INSERT INTO campaigns({', '.join(columns)}) VALUES({', '.join('?' * len(columns))})", *values)
        events.log('Campaigns', f"Created campaign \"{fields['name']}\".")
        if start:
            return await self.set_status(campaign_id, 'running')
        return self.get(campaign_id)

    async def update(self, campaign_id, data):
        current = self.need(campaign_id)
        fields = self.clean(data, base={k: current[k] for k in CAMPAIGN_FIELDS})
        sets = ', '.join(f'{k} = ?' for k in CAMPAIGN_FIELDS)
        values = [self._store(k, fields[k]) for k in CAMPAIGN_FIELDS]
        self.x(f'UPDATE campaigns SET {sets}, updated_at = ? WHERE id = ?', *values, now(), campaign_id)
        campaign = self.get(campaign_id)
        if campaign['status'] == 'running':
            await self.sync_whatsapp(campaign)
            await self.resync_scripts(campaign_id)  # new wording reaches businesses already queued, for the messages not sent yet
        return campaign

    def problems(self, campaign):
        """What must be fixed before this campaign can send. Empty list = ready."""
        out = []
        if 'email' in campaign['channels']:
            if not campaign['sender_name']:
                out.append('Add your name so emails say who they are from.')
            if not any(b['enabled'] and b['status'] == 'connected' for b in self.mailboxes.list()):
                out.append('Connect a mailbox on the Mailboxes page to send email.')
        if 'whatsapp' in campaign['channels'] and not campaign['sender_name']:
            out.append('Add your name so WhatsApp messages say who they are from.')
        return out

    async def set_status(self, campaign_id, status):
        if status not in ('running', 'paused', 'archived'):
            raise CampaignError('Status must be running, paused or archived.', 422)
        campaign = self.need(campaign_id)
        if status == 'running':
            issues = self.problems(campaign)
            if issues:
                raise CampaignError(issues[0], 422)
        self.x('UPDATE campaigns SET status = ?, error = NULL, updated_at = ? WHERE id = ?', status, now(), campaign_id)
        campaign = self.get(campaign_id)
        events.log('Campaigns', f"\"{campaign['name']}\" is now {status}.")
        if 'whatsapp' in campaign['channels'] or status != 'running':
            try:
                await self.sync_whatsapp(campaign)
            except CampaignError as exc:
                self.x('UPDATE campaigns SET error = ? WHERE id = ?', f'WhatsApp: {exc}', campaign_id)
                campaign = self.get(campaign_id)
        return campaign

    async def delete(self, campaign_id):
        campaign = self.need(campaign_id)
        try:
            await self.link.call('PUT', f'/api/campaigns/{campaign_id}', {'status': 'archived'})
        except CampaignError:
            pass
        self.x('DELETE FROM leads WHERE campaign_id = ?', campaign_id)
        self.x('DELETE FROM campaigns WHERE id = ?', campaign_id)
        events.log('Campaigns', f"Deleted campaign \"{campaign['name']}\".")

    # ---------- WhatsApp link ----------
    async def sync_whatsapp(self, campaign):
        if not self.link.configured:
            if campaign['status'] == 'running' and 'whatsapp' in campaign['channels']:
                raise CampaignError('WhatsApp sending is not linked yet. Set OUTREACH_TOKEN in backend/.env.', 503)
            return
        live = campaign['status'] == 'running' and 'whatsapp' in campaign['channels']
        await self.link.call('PUT', f"/api/campaigns/{campaign['id']}", {
            'name': campaign['name'], 'niche': campaign['niche'], 'status': 'running' if live else 'paused' if campaign['status'] != 'archived' else 'archived',
            'tz': campaign['tz'], 'account': campaign.get('account') or None, 'dailyLimit': campaign['daily_limit'], 'followupDays': campaign['followup_days'][:len(campaign['wa_followups'])]})

    async def resync_scripts(self, campaign_id):
        """Re-render the saved messages of every business already handed to WhatsApp. Messages already sent are never touched (the sender keeps those)."""
        campaign = self.need(campaign_id)
        if 'whatsapp' not in campaign['channels'] or not self.link.configured:
            return 0
        rows = self.q("SELECT * FROM leads WHERE campaign_id = ? AND wa_status = 'pushed'", campaign_id)
        updated = 0
        for i in range(0, len(rows), 200):
            payload = [{'ref': r['id'], 'script': self.script_for(r, campaign)} for r in rows[i:i + 200]]
            try:
                updated += (await self.link.call('PUT', f'/api/campaigns/{campaign_id}/scripts', {'leads': payload})).get('updated', 0)
            except CampaignError:
                break
        return updated

    def sequence(self):
        """The follow-up sequence the campaigns use (the same on every campaign): when, and what it says, plus how it reads for a sample business."""
        rows = self.q("SELECT * FROM campaigns WHERE status != 'archived' ORDER BY (status = 'running') DESC, created_at")  # sample from a live campaign
        if not rows:
            return {'days': [2, 5, 9], 'messages': list(WA_FOLLOWUPS), 'first': '', 'examples': [], 'campaigns': 0}
        campaign = self._out(rows[0])
        sample = {'name': 'Glow Aesthetics', 'city': campaign['location']}
        days = campaign['followup_days'] or [2, 5, 9]
        return {'days': days, 'messages': campaign['wa_followups'], 'first': campaign['wa_template'], 'campaigns': len(rows),
                'examples': [render(t, sample, campaign) for t in [campaign['wa_template'], *campaign['wa_followups']]]}

    async def apply_sequence(self, messages, days):
        """Use this follow-up sequence on every campaign, and on every business that has not had those messages yet."""
        if len(messages) != 3 or any(not str(m).strip() or len(str(m)) > 1200 for m in messages):
            raise CampaignError('Write all three follow-up messages (up to 1,200 characters each).', 422)
        if len(days) != 3 or any(not isinstance(d, int) or d < 1 or d > 30 for d in days) or not (days[0] < days[1] < days[2]):
            raise CampaignError('Follow-up days must be three increasing numbers, for example 2, 5 and 9.', 422)
        updated = 0
        rows = self.q("SELECT id FROM campaigns WHERE status != 'archived'")
        for r in rows:
            self.x('UPDATE campaigns SET wa_followups = ?, followup_days = ?, updated_at = ? WHERE id = ?', json.dumps([str(m).strip() for m in messages]), json.dumps(days), now(), r['id'])
            campaign = self.get(r['id'])
            if 'whatsapp' in campaign['channels']:
                await self.sync_whatsapp(campaign)
                updated += await self.resync_scripts(r['id'])
        return {'campaigns': len(rows), 'businesses_updated': updated}

    def script_for(self, lead, campaign):
        steps = [campaign['wa_template'], *campaign['wa_followups']]
        return [render(t, lead, campaign) for t in steps]

    async def push_whatsapp(self, campaign_id, limit=200):
        campaign = self.need(campaign_id)
        if 'whatsapp' not in campaign['channels'] or campaign['status'] != 'running' or not self.link.configured:
            return 0
        rows = self.q("SELECT * FROM leads WHERE campaign_id = ? AND wa_status = 'queued' ORDER BY found_at LIMIT ?", campaign_id, limit)
        if not rows:
            return 0
        await self.sync_whatsapp(campaign)
        payload = [{'ref': r['id'], 'name': r['name'], 'shortName': r['short_name'] or None, 'phone': r['wa_number'], 'city': r['city'] or campaign['location'],
                    'address': r['address'], 'website': r['website'], 'script': self.script_for(r, campaign)} for r in rows]
        result = await self.link.call('POST', f'/api/campaigns/{campaign_id}/leads', {'leads': payload})
        rejected = {item.get('ref') for item in result.get('rejected', [])}
        for r in rows:
            self.x('UPDATE leads SET wa_status = ? WHERE campaign_id = ? AND id = ?', 'skip' if r['id'] in rejected else 'pushed', campaign_id, r['id'])
        return len(rows) - len(rejected)

    async def refresh_whatsapp(self, campaign_id):
        """Pulls delivery progress for one campaign from the outreach service into the cache."""
        try:
            data = await self.link.call('GET', f'/api/campaigns/{campaign_id}')
        except CampaignError as exc:
            self.cache[campaign_id] = {**self.cache.get(campaign_id, {}), 'error': str(exc), 'at': now()}
            return None
        self.cache[campaign_id] = {'at': now(), 'error': None, 'counts': data.get('counts', {}), 'sent_today': data.get('sentToday', 0),
                                   'auto_replies': data.get('autoReplies', 0), 'follow_up_day': bool(data.get('followUpDay')), 'followups_sent': data.get('followUpsSent', 0),
                                   'by_phone': {l['phone']: l for l in data.get('leads', [])}}
        for l in data.get('leads', []):  # a person who answered (or opted out) on WhatsApp is not emailed again
            if l.get('stage') in ('replied', 'opted_out'):
                self.x("UPDATE leads SET email_status = 'skip', email_next_followup_at = NULL WHERE campaign_id = ? AND wa_number = ? AND email_status IN ('new', 'emailed')", campaign_id, l['phone'])
        return self.cache[campaign_id]

    # ---------- discovery ----------
    def _client(self):
        return self.http or httpx.AsyncClient(timeout=30, headers={'User-Agent': UA})

    async def _retry(self, client, method, url, attempts=3, **kwargs):
        """The free public services rate-limit politely: back off and try again instead of treating it as "no results"."""
        response = None
        for attempt in range(attempts):
            try:
                response = await client.request(method, url, **kwargs)
                if response.status_code not in (429, 502, 503, 504):
                    return response
            except httpx.HTTPError:
                response = None
            if attempt < attempts - 1:
                await self.sleep(4 * (attempt + 1))
        return response

    async def _bbox(self, client, campaign):
        key = (campaign['country'], campaign['location'])
        if key not in self.bboxes:
            response = await self._retry(client, 'GET', NOMINATIM, params={'q': f"{campaign['location']}, {COUNTRIES[campaign['country']][0]}", 'format': 'jsonv2',
                                                                          'limit': 1, 'countrycodes': campaign['country'].lower()})
            await self.sleep(1.2)
            try:
                hits = response.json() if response is not None and response.status_code == 200 else None
            except ValueError:
                hits = None
            if hits is None:
                return None  # a failed lookup is retried next run; only a real "not found" is remembered
            self.bboxes[key] = None if not hits else [float(hits[0]['boundingbox'][i]) for i in (0, 2, 1, 3)]  # s, w, n, e
        return self.bboxes[key]

    async def _osm(self, client, campaign):
        selectors = osm_selectors(campaign['niche'])
        box = await self._bbox(client, campaign)
        if not selectors or not box:
            return []
        s, w, n, e = box
        parts = ''.join(f'nwr{sel}({s},{w},{n},{e});' for sel in selectors)
        elements = None
        for mirror in OVERPASS:
            response = await self._retry(client, 'POST', mirror, attempts=2, data={'data': f'[out:json][timeout:40];({parts});out tags center 200;'})
            try:
                if response is not None and response.status_code == 200:
                    elements = response.json().get('elements', [])
                    break
            except ValueError:
                continue
        out = []
        for el in elements or []:
            tags = el.get('tags') or {}
            name = (tags.get('name') or '').strip()
            if not name or NAME_BAD.search(name):
                continue
            street = ' '.join(x for x in (tags.get('addr:housenumber'), tags.get('addr:street')) if x)
            out.append({'name': name, 'phone': tags.get('phone') or tags.get('contact:phone') or tags.get('contact:mobile') or tags.get('mobile'),
                        'website': canonical_website(tags.get('website') or tags.get('contact:website')),
                        'email': (tags.get('email') or tags.get('contact:email') or '').split(';')[0].strip().lower() or None,
                        'address': ', '.join(x for x in (street, tags.get('addr:city')) if x) or None, 'source': 'openstreetmap',
                        'source_url': f"https://www.openstreetmap.org/{el.get('type')}/{el.get('id')}"})
        return out

    async def _places(self, client, campaign, queries):
        if not self.settings.google_maps_api_key:
            return []
        out = []
        for query in queries:
            token = None
            for _ in range(self.settings.google_maps_max_pages):
                body = {'textQuery': query, 'pageSize': 20, 'languageCode': 'en', 'regionCode': campaign['country']}
                if token:
                    body['pageToken'] = token
                response = await client.post(PLACES, json=body, headers={
                    'X-Goog-Api-Key': self.settings.google_maps_api_key,
                    'X-Goog-FieldMask': 'places.id,places.displayName,places.formattedAddress,places.nationalPhoneNumber,places.internationalPhoneNumber,'
                                        'places.websiteUri,places.businessStatus,places.rating,places.userRatingCount,nextPageToken'})
                if response.status_code != 200:
                    self.places_errors[campaign['id']] = places_problem(response.status_code)
                    break
                payload = response.json()
                for place in payload.get('places', []):
                    name = ((place.get('displayName') or {}).get('text') or '').strip()
                    if not name or place.get('businessStatus', 'OPERATIONAL') != 'OPERATIONAL' or NAME_BAD.search(name):
                        continue
                    out.append({'name': name, 'phone': place.get('internationalPhoneNumber') or place.get('nationalPhoneNumber'),
                                'website': canonical_website(place.get('websiteUri')), 'address': place.get('formattedAddress'), 'rating': place.get('rating'),
                                'reviews': place.get('userRatingCount'), 'source': 'google maps', 'source_url': f"https://www.google.com/maps/place/?q=place_id:{place.get('id')}"})
                token = payload.get('nextPageToken')
                if not token:
                    break
        return out

    async def _web(self, client, campaign, queries):
        out = []
        for query in queries:
            for hit in await web_search(client, query):
                candidate = candidate_from_hit(hit, campaign['country'].lower(), campaign['location'], campaign['niche'])
                if candidate:
                    out.append({'name': candidate['name'], 'website': candidate.get('website'), 'email': candidate.get('email'), 'source': candidate['source'],
                                'source_url': candidate['source_url']})
            await self.sleep(2 + self.rng.random() * 2)
        return out

    SOCIAL_HOST = {'facebook': 'facebook.com', 'tiktok': 'tiktok.com'}
    URL_IN_TEXT = re.compile(r'https?://[^\s)\]>"]+', re.I)

    def social_candidate(self, hit, platform, campaign):
        """One public search result for a Facebook page / TikTok profile -> a lead, only when its public text shows a way to contact it."""
        url, title, snippet = hit.get('url') or '', html_lib.unescape(hit.get('title') or ''), html_lib.unescape(hit.get('snippet') or '')
        if self.SOCIAL_HOST[platform] not in host_of(url):
            return None
        name = re.split(r'\s[|\-–—•·:]\s', title)[0]
        name = re.sub(r'\s*\(@[^)]*\)|\s*@\w+|\s*(facebook|tiktok|instagram)\s*$', '', name, flags=re.I).strip(' -|·')[:80]
        if len(name) < 3 or NAME_BAD.search(name) or directory_like(name, '', campaign):
            return None
        text = f'{title} {snippet} {url}'
        emails = [e.lower() for e in EMAIL.findall(text) if good_email(e)]
        wa = [m.group(1) for m in WA_LINK.finditer(text)]
        phones = [m.raw_string for m in phonenumbers.PhoneNumberMatcher(f'{title} {snippet}', campaign['country'])][:3]
        site = next((canonical_website(u.rstrip('.,;')) for u in self.URL_IN_TEXT.findall(snippet) if canonical_website(u.rstrip('.,;'))), None)
        if not (emails or wa or phones or site):
            return None
        return {'name': name, 'email': emails[0] if emails else None, 'phone': phones[0] if phones else None, 'website': site, 'wa_links': wa,
                'site_phones': phones, 'source': platform, 'source_url': url.split('?')[0]}

    async def _social(self, client, campaign, step):
        out = []
        place = f"{campaign['location']} {COUNTRIES[campaign['country']][0]}"
        for platform in campaign['sources']:
            if platform not in self.SOCIAL_HOST:
                continue
            tiktok = getattr(self, 'tiktok', None)
            if platform == 'tiktok' and tiktok and tiktok.ready():  # the TikTok engine searches through an official search API and keeps what it finds
                try:
                    if tiktok.budget_left() > 0 and not tiktok.busy:
                        await tiktok.search(campaign['niche'], campaign['location'], campaign['country'], queries=1, campaign_id=campaign['id'])
                except Exception:
                    pass  # a failed TikTok search must not stop the other sources
                out += tiktok.candidates(campaign)
                continue
            facebook = getattr(self, 'facebook', None)
            if platform == 'facebook' and facebook and facebook.ready():
                try:
                    if facebook.budget_left() > 0 and not facebook.busy:
                        await facebook.search(campaign['niche'], campaign['location'], campaign['country'], queries=1, campaign_id=campaign['id'])
                except Exception:
                    pass  # a failed Facebook search must not stop the other sources
                out += facebook.candidates(campaign)
                continue
            domain = 'tiktok.com/@' if platform == 'tiktok' else 'facebook.com'
            term = search_term(campaign['niche'])
            variants = [f"site:{domain} {term} {place}", f"site:{domain} {term} {campaign['location']} whatsapp contact",
                        f"site:{domain} {term} {campaign['location']} email phone"]
            for hit in await web_search(client, variants[step % len(variants)]):
                candidate = self.social_candidate(hit, platform, campaign)
                if candidate:
                    out.append(candidate)
            await self.sleep(2 + self.rng.random() * 2)
        return out

    async def enrich(self, lead, campaign):
        """Reads the homepage and up to two contact/about pages for emails, phone numbers and WhatsApp links."""
        site = lead.get('website')
        if not site:
            return
        page = await website_page(site)
        if not page:
            return
        pages = [page]
        host = host_of(page['url'])
        wanted = [l for l in page['links'] if host_of(l) == host and re.search(r'contact|about|reach|whatsapp', l.split('//', 1)[-1].split('/', 1)[-1], re.I)]
        for link in list(dict.fromkeys(wanted))[:2]:
            extra = await website_page(link)
            if extra:
                pages.append(extra)
        emails, phones, wa = [lead['email']] if lead.get('email') else [], [], []
        for p in pages:
            for link in p['links']:
                if link.lower().startswith('mailto:'):
                    emails.append(link[7:].split('?')[0])
                elif m := WA_LINK.search(link):
                    wa.append(m.group(1))
                elif link.lower().startswith('tel:'):
                    phones.append(link[4:])
            emails += EMAIL.findall(p['text'])
            phones += [m.raw_string for m in phonenumbers.PhoneNumberMatcher(p['text'], campaign['country'])][:6]
        lead['email'] = pick_email(emails, site) or lead.get('email')
        lead['site_phones'] = [*lead.get('site_phones', []), *phones]
        lead['wa_links'] = [*lead.get('wa_links', []), *wa]

    def finalize(self, lead, campaign, suppressed):
        """Decide which channels this business can be reached on."""
        cc = campaign['country']
        phone, kind = normalize_phone(lead['phone'], cc) if lead.get('phone') else (None, 'none')
        wa_number, wa_source = (phone, 'listing') if kind == 'mobile' else (None, None)
        for raw in lead.get('wa_links', []):  # a published WhatsApp link is the strongest signal that the number is on WhatsApp
            digits, kind2 = normalize_phone('+' + raw, cc)
            if digits:
                wa_number, wa_source = digits, 'website link'
                if not phone:
                    phone, kind = digits, 'mobile'
                break
        if not wa_number:
            for raw in lead.get('site_phones', []):
                digits, kind2 = normalize_phone(raw, cc)
                if digits and not phone:
                    phone, kind = digits, kind2
                if kind2 == 'mobile':
                    wa_number, wa_source = digits, 'website'
                    break
        email = (lead.get('email') or '').strip().lower()
        if email and (not good_email(email) or email in suppressed):
            email = ''
        lead.update(phone=phone, phone_type=kind, wa_number=wa_number, wa_source=wa_source, email=email or None)
        wants_wa, wants_email = 'whatsapp' in campaign['channels'], 'email' in campaign['channels']
        lead['wa_status'] = 'queued' if wants_wa and wa_number else 'none'
        lead['email_status'] = 'new' if wants_email and email else 'none'
        lead['reachable'] = int(lead['wa_status'] == 'queued' or lead['email_status'] == 'new')
        return lead

    async def discover(self, campaign_id, force=False):
        """One discovery batch for a campaign. Returns a summary; one batch per campaign at a time."""
        campaign = self.need(campaign_id)
        if campaign_id in self.busy:
            return {'busy': True}
        self.busy.add(campaign_id)
        summary = {'searched': [], 'found': 0, 'reachable': 0, 'error': None}
        self.places_errors.pop(campaign_id, None)
        try:
            today = datetime.now(ZoneInfo(campaign['tz'])).date().isoformat()
            runs = campaign['runs_today'] if campaign['runs_day'] == today else 0
            if runs >= self.settings.campaign_max_runs_per_day and not force:
                summary['error'] = 'Daily search budget reached for this campaign.'
                return summary
            country_name = COUNTRIES[campaign['country']][0]
            variants = query_variants(campaign['niche'], campaign['location'], country_name)
            step = campaign['step']
            queries = [variants[(step * 2 + i) % len(variants)] for i in range(2)]
            async with self._client() as client:
                candidates = []
                for source in (self._places(client, campaign, queries), self._osm(client, campaign), self._web(client, campaign, queries[:1]), self._social(client, campaign, step)):
                    try:
                        candidates += await source
                    except (httpx.HTTPError, ValueError, KeyError):
                        continue  # one source being down must not stop the others
            summary['searched'] = queries
            known = self.q('SELECT id, host, email, phone, wa_number, name FROM leads WHERE campaign_id = ?', campaign_id)
            ids = {r['id'] for r in known}
            hosts = {r['host'] for r in known if r['host']}
            emails = {r['email'] for r in known if r['email']}
            numbers = {r['wa_number'] for r in known if r['wa_number']} | {r['phone'] for r in known if r['phone']}
            names = {re.sub(r'\W+', '', r['name'].lower()) for r in known}
            suppressed = {r['email'] for r in self.q('SELECT email FROM suppress')}
            fresh = []
            for c in candidates:
                key = re.sub(r'\W+', '', c['name'].lower())
                host = host_of(c.get('website') or '')
                if (host and NOT_COMPANY.search(host)) or directory_like(c['name'], host, campaign):
                    continue
                lead_id = hashlib.sha1((host or f"{key}|{campaign['location'].lower()}").encode()).hexdigest()[:16]
                if lead_id in ids or (host and host in hosts) or key in names:
                    continue
                ids.add(lead_id), names.add(key)
                if host:
                    hosts.add(host)
                fresh.append({**c, 'id': lead_id, 'host': host or None, 'city': campaign['location'], 'short_name': short_name(c['name'])})
            gate = asyncio.Semaphore(5)

            async def finish(lead):
                async with gate:
                    try:
                        await asyncio.wait_for(self.enrich(lead, campaign), 60)
                    except Exception:
                        pass

            await asyncio.gather(*(finish(l) for l in fresh))
            for lead in fresh:
                self.finalize(lead, campaign, suppressed)
                if lead['phone'] and (lead['phone'] in numbers or lead.get('wa_number') in numbers):
                    lead['wa_status'] = 'none'
                    lead['reachable'] = int(lead['email_status'] == 'new')
                if lead['email'] and lead['email'] in emails:
                    lead['email_status'] = 'none'
                    lead['reachable'] = int(lead['wa_status'] == 'queued')
                if lead['email_status'] == 'new':
                    domain = lead['email'].split('@')[1]
                    if not await asyncio.to_thread(resolves, domain):
                        lead['email'], lead['email_status'] = None, 'none'
                        lead['reachable'] = int(lead['wa_status'] == 'queued')
                if lead['email']:
                    emails.add(lead['email'])
                for n in (lead['phone'], lead.get('wa_number')):
                    if n:
                        numbers.add(n)
                self.x('INSERT OR IGNORE INTO leads(campaign_id, id, name, short_name, city, address, website, host, email, phone, phone_type, wa_number, wa_source,'
                       ' rating, reviews, source, source_url, found_at, reachable, wa_status, email_status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       campaign_id, lead['id'], lead['name'][:200], lead['short_name'], lead['city'], lead.get('address'), lead.get('website'), lead['host'], lead['email'],
                       lead['phone'], lead['phone_type'], lead['wa_number'], lead['wa_source'], lead.get('rating'), lead.get('reviews'), lead.get('source'),
                       lead.get('source_url'), now(), lead['reachable'], lead['wa_status'], lead['email_status'])
            summary['found'] = len(fresh)
            summary['reachable'] = sum(l['reachable'] for l in fresh)
            hint = None
            problem = self.places_errors.pop(campaign_id, None)
            if problem and not summary['found']:
                hint = problem
                events.log('Campaigns', f"\"{campaign['name']}\": {problem}")
            elif not candidates:
                hint = ('Nothing came back from the search sources this time. Free sources are rate-limited, so it will retry shortly.'
                        if self.settings.google_maps_api_key else
                        'Nothing came back from the free sources (OpenStreetMap and web search). It will retry. A Google Maps key (GOOGLE_MAPS_API_KEY) gives far better coverage.')
            self.x('UPDATE campaigns SET step = step + 1, last_search_at = ?, runs_day = ?, runs_today = ?, error = ? WHERE id = ?', now(), today, runs + 1, hint, campaign_id)
            events.log('Campaigns', f"\"{campaign['name']}\": searched {len(queries)} queries, {summary['found']} new businesses, {summary['reachable']} reachable.")
            if summary['reachable']:
                try:
                    await self.push_whatsapp(campaign_id)
                except CampaignError as exc:
                    summary['error'] = str(exc)
        except Exception as exc:
            summary['error'] = f'{type(exc).__name__}: search failed, will retry.'
            self.x('UPDATE campaigns SET error = ? WHERE id = ?', summary['error'], campaign_id)
        finally:
            self.busy.discard(campaign_id)
        return summary

    # ---------- reading ----------
    def counts(self, campaign_id):
        rows = self.q('SELECT COUNT(*) total, SUM(reachable) reachable, SUM(wa_number IS NOT NULL) wa, SUM(email IS NOT NULL) mail,'
                      " SUM(email_status = 'emailed') emailed, SUM(email_status = 'replied') replied, SUM(email_status = 'bounced') bounced,"
                      " SUM(email_status = 'new') email_queue, COALESCE(SUM(email_followups_sent), 0) followups_sent, COALESCE(SUM(email_auto_count), 0) auto_replies,"
                      " SUM(email_status = 'emailed' AND email_next_followup_at IS NOT NULL) followups_due FROM leads WHERE campaign_id = ?", campaign_id)[0]
        return {k: int(v or 0) for k, v in rows.items()}

    def stats(self, campaign):
        c = self.counts(campaign['id'])
        wa = self.cache.get(campaign['id']) or {}
        counts = wa.get('counts', {})
        contacted = sum(counts.get(k, 0) for k in ('contacted', 'replied', 'opted_out'))
        start = local_day_start_utc(campaign['tz'], datetime.now(ZoneInfo('UTC')))
        emailed_today = self.q('SELECT COUNT(*) n FROM leads WHERE campaign_id = ? AND (emailed_at >= ? OR email_last_at >= ?)', campaign['id'], start, start)[0]['n']
        return {
            'found': c['total'], 'reachable': c['reachable'], 'with_whatsapp': c['wa'], 'with_email': c['mail'],
            'whatsapp': {'queued': counts.get('new', 0), 'contacted': contacted, 'replied': counts.get('replied', 0), 'opted_out': counts.get('opted_out', 0),
                         'failed': counts.get('send_failed', 0), 'sent_today': wa.get('sent_today', 0), 'error': wa.get('error'),
                         'followups_sent': wa.get('followups_sent', 0), 'auto_replies': wa.get('auto_replies', 0), 'follow_up_day': wa.get('follow_up_day', False)},
            'email': {'queued': c['email_queue'], 'sent': c['emailed'] + c['replied'] + c['bounced'], 'replied': c['replied'], 'bounced': c['bounced'], 'sent_today': emailed_today,
                      'followups_sent': c['followups_sent'], 'followups_due': c['followups_due'], 'auto_replies': c['auto_replies'], 'follow_up_day': self.follow_up_day(campaign)},
            'replies': counts.get('replied', 0) + c['replied'],
            'messaged': contacted + c['emailed'] + c['replied'] + c['bounced'],
        }

    def summary(self, campaign):
        return {**campaign, 'stats': self.stats(campaign), 'searching': campaign['id'] in self.busy, 'problems': self.problems(campaign)}

    def list(self):
        return [self.summary(c) for c in map(self._out, self.q("SELECT * FROM campaigns WHERE status != 'archived' ORDER BY created_at DESC"))]

    def list_leads(self, campaign_id, q='', channel='', status='', offset=0, limit=50):
        campaign = self.need(campaign_id)
        clauses, args = ['campaign_id = ?', 'reachable = 1'], [campaign_id]
        if q:
            clauses.append("(name LIKE ? OR email LIKE ? OR phone LIKE ? OR website LIKE ?)")
            args += [f'%{q}%'] * 4
        if channel == 'whatsapp':
            clauses.append('wa_number IS NOT NULL')
        elif channel == 'email':
            clauses.append('email IS NOT NULL')
        rows = self.q(f"SELECT * FROM leads WHERE {' AND '.join(clauses)} ORDER BY found_at DESC, name", *args)
        by_phone = (self.cache.get(campaign_id) or {}).get('by_phone', {})
        out = []
        for r in rows:
            wa = by_phone.get(r['wa_number']) if r['wa_number'] else None
            wa_state = 'none' if not r['wa_number'] else ('queued' if not wa else wa['stage'])
            if r['wa_number'] and r['wa_status'] == 'queued':
                wa_state = 'syncing'
            row = {k: r[k] for k in ('id', 'name', 'city', 'address', 'website', 'email', 'phone', 'wa_number', 'wa_source', 'source', 'source_url', 'rating', 'reviews',
                                     'email_status', 'emailed_at', 'mailbox', 'subject', 'replied_at', 'reply_snippet', 'bounced_at', 'found_at')}
            row['whatsapp'] = wa_state
            row['whatsapp_replied_at'] = wa.get('repliedAt') if wa else None
            row['whatsapp_followups'] = wa.get('followupsSent', 0) if wa else 0
            row['whatsapp_auto_at'] = wa.get('autoReplyAt') if wa else None
            row['email_followups_sent'] = r['email_followups_sent']
            row['email_next_followup_at'] = r['email_next_followup_at']
            row['email_auto_at'] = r['email_auto_at']
            out.append(row)
        if status:
            out = [r for r in out if status in (r['whatsapp'], r['email_status'])]
        return {'total': len(out), 'leads': out[offset:offset + limit], 'campaign': campaign['id']}

    def preview(self, campaign_id):
        campaign = self.need(campaign_id)
        rows = self.q('SELECT * FROM leads WHERE campaign_id = ? AND reachable = 1 ORDER BY found_at LIMIT 1', campaign_id)
        lead = rows[0] if rows else {'name': 'Sunrise Dental Ltd', 'city': campaign['location']}
        return self.render_preview(campaign, lead)

    def render_preview(self, campaign, lead):
        return {'business': lead.get('short_name') or short_name(lead.get('name')), 'whatsapp': self.script_for(lead, campaign),
                'email': {'subject': render(campaign['email_subject'], lead, campaign), 'body': render(campaign['email_body'], lead, campaign) + email_footer(campaign),
                          'followups': [render(t, lead, campaign) + email_footer(campaign) for t in campaign['email_followups']]}}

    # ---------- copy ----------
    async def draft(self, niche, offer='', sender_name='', company='', location='', pitch=''):
        """Rewrites the message copy for this niche. OpenAI when configured; otherwise a plain template."""
        base = default_copy(niche, offer, sender_name, company, pitch)
        base['source'] = 'template'
        if not (self.ai and self.settings.openai_api_key):
            return base
        prompt = (
            f'Write first-contact outreach for a business that sells to "{niche}" businesses in {location or "their area"}.\n'
            f'Sender: {sender_name or "the sender"} at {company or "their company"}. What they offer: {offer or base["offer"]}.\n'
            'Write like a real person texting a stranger they want to help, not like marketing. The goal is that the owner never suspects it came from a tool or a template. '
            'Style: short sentences, everyday words, contractions (I\'m, don\'t, it\'s). Open with one concrete, relatable situation the owner will recognise (for example a client enquiry that goes unanswered while they are busy), phrased as a question. '
            'Then one plain sentence on what you do, then a low-pressure offer to show a short example. Vary sentence length. '
            'Never use: "I hope this finds you well", "I wanted to reach out", "I came across your profile", "revolutionise", "streamline", "leverage", "seamless", "cutting-edge", "game-changer", "unlock", "elevate", "around the clock", "solution", "AI-powered", exclamation marks, or three-item lists. '
            'No "Dear", no "team" after the business name, no sign-off phrases like "Wishing you a great week". Do not repeat the offer sentence word for word; say it in your own plain words. Follow-ups should each add a different angle or a simple question, never just "checking in" or "bumping this". '
            'Return ONLY JSON with keys: wa_template (WhatsApp first message, max 70 words), wa_followups (array of 3 shorter follow-ups, the last a polite closing note), email_subject (max 8 words), '
            'email_body (max 110 words, plain text, ends with a sign-off using {sender} and {company}), email_followups (array of 3 short plain-text follow-up emails, the last a polite closing note).\n'
            'Rules: use only these placeholders: {business} {city} {niche} {sender} {company} {offer}. Do not invent facts, results, statistics, clients or familiarity with the '
            'recipient. No links, no emojis in email, no pressure tactics. Ask one simple question. WhatsApp first messages must end with a short, casual line saying they can just say stop and you will not message again; follow-ups can mention it briefly.')
        try:
            response = await self.ai.client.responses.create(model=self.settings.openai_model, input=prompt, max_output_tokens=900, store=False)
            text = re.sub(r'^```(?:json)?|```$', '', response.output_text.strip(), flags=re.M).strip()
            data = json.loads(text)
            copy = {'wa_template': str(data['wa_template']), 'wa_followups': [str(t) for t in data['wa_followups']][:3], 'email_subject': str(data['email_subject']),
                    'email_body': str(data['email_body']), 'email_followups': [str(t) for t in data.get('email_followups', [])][:3], 'offer': base['offer'], 'pitch': base['pitch'], 'source': 'ai'}
            if not all(copy[k].strip() for k in ('wa_template', 'email_subject', 'email_body')) or len(copy['wa_followups']) < 1:
                return base
            if len(copy['email_followups']) < 1:
                copy['email_followups'] = base['email_followups']
            return copy
        except Exception:
            return base

    # ---------- email sending ----------
    def local_day_end_utc(self, tz, at):
        return (datetime.fromisoformat(local_day_start_utc(tz, at)) + timedelta(days=1)).isoformat()

    def email_followups_due(self, campaign, upto):
        return self.q("SELECT * FROM leads WHERE campaign_id = ? AND email_status = 'emailed' AND email_next_followup_at IS NOT NULL AND email_next_followup_at <= ?"
                      ' AND email IS NOT NULL AND email NOT IN (SELECT email FROM suppress) ORDER BY email_next_followup_at', campaign['id'], upto)

    def follow_up_day(self, campaign, at=None):
        """True while follow-ups are due today: only follow-ups go out, no new first messages."""
        at = at or datetime.now(ZoneInfo('UTC'))
        return bool('email' in campaign['channels'] and campaign['email_followups'] and self.email_followups_due(campaign, self.local_day_end_utc(campaign['tz'], at)))

    def due_email_job(self, at):
        """(campaign, lead, step) to send next. Follow-ups always come first; on a day with follow-ups due, no new first emails are started.
        Among campaigns, the one that has sent the least today goes first."""
        best = None
        for c in map(self._out, self.q("SELECT * FROM campaigns WHERE status = 'running' AND channels LIKE '%email%'")):
            if self.problems(c) or not in_email_window(c, at):
                continue
            sent = self.q('SELECT COUNT(*) n FROM leads WHERE campaign_id = ? AND (emailed_at >= ? OR email_last_at >= ?)', c['id'], *(local_day_start_utc(c['tz'], at),) * 2)[0]['n']
            if sent >= c['daily_limit']:
                continue
            due = self.email_followups_due(c, self.local_day_end_utc(c['tz'], at)) if c['email_followups'] else []
            if due:
                job = (c, due[0], due[0]['email_followups_sent'] + 1)
            else:
                rows = self.q("SELECT * FROM leads WHERE campaign_id = ? AND email_status = 'new' AND email IS NOT NULL"
                              " AND email NOT IN (SELECT email FROM suppress)"
                              " AND email NOT IN (SELECT email FROM leads WHERE email_status IN ('emailed','replied','bounced') AND email IS NOT NULL)"
                              ' ORDER BY (website IS NOT NULL) DESC, found_at LIMIT 20', c['id'])
                rows = [r for r in rows if not NO_SEND.search(r['email'])]
                if not rows:
                    continue
                job = (c, self.rng.choice(rows), 0)
            if best is None or sent < best[1]:
                best = (job, sent)
        return best[0] if best else None

    def due_email_lead(self, at):  # kept for callers that only need the next lead
        job = self.due_email_job(at)
        return (job[0], job[1]) if job else None

    async def email_tick(self, at=None):
        """Sends at most one email (a follow-up if any is due, else a new one). 'sent' | 'idle' | 'full' | 'error'."""
        at = at or datetime.now(ZoneInfo('UTC'))
        job = self.due_email_job(at)
        if not job:
            return 'idle'
        campaign, lead, step = job
        if step:
            body = render(campaign['email_followups'][step - 1], lead, campaign) + email_footer(campaign)
            base = (lead['subject'] or render(campaign['email_subject'], lead, campaign)).strip()
            subject = base if base.lower().startswith('re:') else f'Re: {base}'
            extra = dict(box_id=lead['mailbox_id'], in_reply_to=lead['message_id'] or '', references=lead['message_id'] or '', thread_id=lead['thread_id'] or '')
        else:
            subject = render(campaign['email_subject'], lead, campaign)
            body = render(campaign['email_body'], lead, campaign) + email_footer(campaign)
            extra = {}
        try:
            result = await self.mailboxes.send(lead['email'], subject, body, **extra)
        except MailError as exc:
            if exc.status == 422:  # the address itself was refused
                self.x("UPDATE leads SET email_status = 'bad', email_next_followup_at = NULL, error = ? WHERE campaign_id = ? AND id = ?", str(exc)[:200], campaign['id'], lead['id'])
                return 'error'
            events.log('Campaigns', f'Could not send: {exc}', 'warn')
            return 'full' if exc.status == 429 else 'error'
        stamp = at.astimezone(ZoneInfo('UTC')).isoformat()
        days = campaign['followup_days']
        if step:
            nxt = None
            if step < len(campaign['email_followups']) and step < len(days):
                nxt = (datetime.fromisoformat(lead['emailed_at']) + timedelta(days=days[step])).isoformat()
            self.x('UPDATE leads SET email_followups_sent = ?, email_next_followup_at = ?, email_last_at = ? WHERE campaign_id = ? AND id = ?', step, nxt, stamp, campaign['id'], lead['id'])
            events.log('Campaigns', f"\"{campaign['name']}\": follow-up {step} emailed to {lead['name']}.")
            return 'sent'
        nxt = (datetime.fromisoformat(stamp) + timedelta(days=days[0])).isoformat() if campaign['email_followups'] and days else None
        self.x("UPDATE leads SET email_status = 'emailed', emailed_at = ?, email_last_at = ?, email_next_followup_at = ?, mailbox = ?, mailbox_id = ?, subject = ?, message_id = ?, thread_id = ?"
               ' WHERE campaign_id = ? AND id = ?', stamp, stamp, nxt, result['mailbox']['email'], result.get('mailbox_id'), subject, result.get('message_id'), result.get('thread_id'),
               campaign['id'], lead['id'])
        events.log('Campaigns', f"\"{campaign['name']}\": emailed {lead['name']} from {result['mailbox']['email']}.")
        return 'sent'

    async def check_replies(self):
        """A person's reply ends the sequence on both channels. An automated answer (out-of-office, auto-acknowledgement, bot) is noted and ignored."""
        stamp = datetime.now(ZoneInfo('UTC'))
        groups = {}
        for lead in self.q("SELECT * FROM leads WHERE email_status = 'emailed' AND mailbox_id IS NOT NULL AND emailed_at IS NOT NULL"):
            age = (stamp - datetime.fromisoformat(lead['email_last_at'] or lead['emailed_at'])).total_seconds()
            checked = lead['reply_checked_at']
            if age > 14 * 86400 or (checked and (stamp - datetime.fromisoformat(checked)).total_seconds() < (600 if age < 86400 else 7200)):
                continue
            groups.setdefault(lead['mailbox_id'], []).append(lead)
        replies = 0
        for box_id, items in groups.items():
            try:
                found = await self.mailboxes.find_replies(box_id, [{'id': f"{l['campaign_id']}:{l['id']}", 'message_id': l['message_id'], 'thread_id': l['thread_id']} for l in items])
            except MailError:
                continue
            for lead in items:
                hit = found.get(f"{lead['campaign_id']}:{lead['id']}")
                where = (stamp.isoformat(), lead['campaign_id'], lead['id'])
                if hit and hit['kind'] == 'bounce':
                    self.x("UPDATE leads SET email_status = 'bounced', email_next_followup_at = NULL, bounced_at = ?, reply_checked_at = ? WHERE campaign_id = ? AND id = ?", hit['at'], *where)
                elif hit and hit['kind'] == 'reply':
                    self.x("UPDATE leads SET email_status = 'replied', email_next_followup_at = NULL, replied_at = ?, reply_snippet = ?, reply_checked_at = ? WHERE campaign_id = ? AND id = ?",
                           hit['at'], hit['snippet'], *where)
                    self.x('INSERT OR IGNORE INTO suppress(email) VALUES(?)', lead['email'])
                    replies += 1
                    events.log('Campaigns', f"{lead['name']} replied: {hit['snippet'] or hit['from']}")
                    await self.stop_whatsapp(lead)
                elif hit:  # automated: follow-ups carry on
                    newer = not lead['email_auto_at'] or hit['at'] > lead['email_auto_at']
                    self.x('UPDATE leads SET email_auto_at = ?, email_auto_count = email_auto_count + ?, reply_checked_at = ? WHERE campaign_id = ? AND id = ?',
                           hit['at'], 1 if newer else 0, *where)
                else:
                    self.x('UPDATE leads SET reply_checked_at = ? WHERE campaign_id = ? AND id = ?', *where)
        return replies

    async def stop_whatsapp(self, lead):
        """Someone who answered by email should not also get WhatsApp follow-ups."""
        if lead.get('wa_number') and self.link.configured:
            try:
                await self.link.call('POST', f"/api/campaigns/{lead['campaign_id']}/replied", {'phones': [lead['wa_number']]})
            except CampaignError:
                pass

    def suppress(self, emails):
        added = [e.strip().lower() for e in emails if valid_email(e)]
        for e in added:
            self.x('INSERT OR IGNORE INTO suppress(email) VALUES(?)', e)
            self.x("UPDATE leads SET email_status = 'skip' WHERE email = ? AND email_status = 'new'", e)
        return len(added)

    # ---------- background loops ----------
    def unsent(self, campaign):
        c = self.counts(campaign['id'])
        wa = (self.cache.get(campaign['id']) or {}).get('counts', {})
        return c['email_queue'] + wa.get('new', 0) + len(self.q("SELECT 1 FROM leads WHERE campaign_id = ? AND wa_status = 'queued'", campaign['id']))

    async def discovery_loop(self):
        """Keeps every running campaign supplied with leads: searches when its unsent queue runs low, never more than the daily budget."""
        while True:
            try:
                await self.sleep(45)
                for c in map(self._out, self.q("SELECT * FROM campaigns WHERE status = 'running'")):
                    if c['id'] in self.busy:
                        continue
                    last = datetime.fromisoformat(c['last_search_at']) if c['last_search_at'] else None
                    if last and (datetime.now(ZoneInfo('UTC')) - last).total_seconds() < 600:
                        continue
                    if self.counts(c['id'])['reachable'] >= c['lead_goal'] or self.unsent(c) >= c['daily_limit'] * 3:
                        continue
                    await self.discover(c['id'])
            except asyncio.CancelledError:
                raise
            except Exception:
                await self.sleep(120)

    async def whatsapp_loop(self):
        """Pushes queued WhatsApp leads and refreshes delivery progress."""
        while True:
            try:
                await self.sleep(45)
                if not self.link.configured:
                    continue
                for c in map(self._out, self.q("SELECT * FROM campaigns WHERE status != 'archived' AND channels LIKE '%whatsapp%'")):
                    try:
                        await self.push_whatsapp(c['id'])
                    except CampaignError:
                        pass
                    await self.refresh_whatsapp(c['id'])
            except asyncio.CancelledError:
                raise
            except Exception:
                await self.sleep(120)

    async def email_loop(self):
        while True:
            try:
                result = await self.email_tick()
                pause = {'sent': self.rng.uniform(self.settings.email_send_gap_min, self.settings.email_send_gap_max), 'idle': 120, 'full': 900, 'error': 420}[result]
                self.email_state = result
                self.next_email_at = (datetime.now(ZoneInfo('UTC')) + timedelta(seconds=pause)).isoformat() if result in ('sent', 'error') else None
                await self.sleep(pause)
            except asyncio.CancelledError:
                raise
            except Exception:
                self.email_state = 'error'
                await self.sleep(300)

    async def reply_loop(self):
        while True:
            try:
                await self.sleep(150)
                await self.check_replies()
            except asyncio.CancelledError:
                raise
            except Exception:
                await self.sleep(300)

    # ---------- readiness ----------
    async def readiness(self):
        boxes = [b for b in self.mailboxes.list() if b['enabled'] and b['status'] == 'connected']
        whatsapp = {'linked': self.link.configured, 'reachable': False, 'accounts': [], 'connected': 0, 'error': None}
        if self.link.configured:
            try:
                overview = await self.link.call('GET', '/api/overview?range=today')
                whatsapp['reachable'] = True
                whatsapp['accounts'] = [{'id': a['id'], 'label': a['label'], 'connected': a['connected'], 'number': a.get('number')} for a in overview.get('accounts', [])]
                whatsapp['connected'] = sum(1 for a in whatsapp['accounts'] if a['connected'])
            except CampaignError as exc:
                whatsapp['error'] = str(exc)
        return {'niches': catalog(), 'pitches': [{'key': k, 'label': v['label']} for k, v in PITCHES.items()], 'countries': [{'code': k, 'name': v[0], 'tz': v[1]} for k, v in COUNTRIES.items()], 'whatsapp': whatsapp,
                'email': {'mailboxes': len(boxes), 'daily_room': sum(max(0, b['daily_cap'] - b['sent_today']) for b in boxes)},
                'sources': {'google_maps': bool(self.settings.google_maps_api_key), 'openstreetmap': True, 'web_search': True}, 'ai': bool(self.settings.openai_api_key)}
