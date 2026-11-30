"""Email engine: finds small businesses that could use AI automation, reads their published email, and (when switched on)
sends a short, honest first email through the connected mailboxes.

Discovery rotates through small cities in the US, UK and Canada and through business niches, using only free public sources:
OpenStreetMap listings, Google Maps (if GOOGLE_MAPS_API_KEY is set), web-search results (including what search engines show for
public Facebook / Instagram / LinkedIn pages) and each business's own website. No site is logged into and no login wall is
bypassed. Discovery keeps going until at least the daily target of emails has been found (or the polite daily budget runs out).

Sending: business hours in the recipient's country, weekdays only, random gaps, every mailbox's own daily cap, a suppression list,
and a short opt-out line. Sending refuses to start until the sender name is filled in.
"""
import asyncio
import hashlib
import hmac
import html as html_lib
import html
import random
import re
import socket
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx

from . import email_regions as regions
from . import events
from .email_followups import DAY_TZ, DEFAULT_DAYS, MIN_GAP_DAYS, STATES, day_end, local_day, parse, state_of, steps_of, validate_days
from .lead_helpers import EMAIL, JUNK_EMAIL, canonical_website, clean_phone, enrich, host_of, pick_email, web_search
from .mailboxes import MailError, valid_email

NOMINATIM = 'https://nominatim.openstreetmap.org/search'
OVERPASS = 'https://overpass-api.de/api/interpreter'
PLACES = 'https://places.googleapis.com/v1/places:searchText'
UA = 'LeadFinder/1.0'

CITIES = {
    'us': ('Bend, Oregon;Medford, Oregon;Eugene, Oregon;Yakima, Washington;Bellingham, Washington;Missoula, Montana;Billings, Montana;Boise, Idaho;Twin Falls, Idaho;'
           'Casper, Wyoming;Fort Collins, Colorado;Grand Junction, Colorado;Santa Fe, New Mexico;Las Cruces, New Mexico;Flagstaff, Arizona;Yuma, Arizona;St. George, Utah;'
           'Provo, Utah;Reno, Nevada;Redding, California;Chico, California;Santa Maria, California;Lubbock, Texas;Abilene, Texas;Tyler, Texas;Waco, Texas;Lawton, Oklahoma;'
           'Joplin, Missouri;Springfield, Missouri;Fayetteville, Arkansas;Lafayette, Louisiana;Tupelo, Mississippi;Dothan, Alabama;Macon, Georgia;Savannah, Georgia;'
           'Gainesville, Florida;Pensacola, Florida;Asheville, North Carolina;Greenville, South Carolina;Roanoke, Virginia;Johnson City, Tennessee;Bowling Green, Kentucky;'
           'Evansville, Indiana;Fort Wayne, Indiana;Kalamazoo, Michigan;Duluth, Minnesota;Sioux Falls, South Dakota;Fargo, North Dakota;Cedar Rapids, Iowa;Lincoln, Nebraska;'
           'Green Bay, Wisconsin;Rockford, Illinois;Dayton, Ohio;Erie, Pennsylvania;Scranton, Pennsylvania;Binghamton, New York;Burlington, Vermont;Manchester, New Hampshire;'
           'Portland, Maine;Worcester, Massachusetts;Hartford, Connecticut;Dover, Delaware;Charleston, West Virginia').split(';'),
    'uk': ('Stafford, England;Shrewsbury, England;Worcester, England;Hereford, England;Lincoln, England;Carlisle, England;Lancaster, England;Harrogate, England;'
           'York, England;Durham, England;Chester, England;Gloucester, England;Cheltenham, England;Bath, England;Salisbury, England;Taunton, England;Exeter, England;'
           'Truro, England;Colchester, England;Chelmsford, England;Ipswich, England;Norwich, England;Peterborough, England;Northampton, England;Leamington Spa, England;'
           'Swindon, England;Basingstoke, England;Guildford, England;Maidstone, England;Canterbury, England;Stirling, Scotland;Perth, Scotland;Inverness, Scotland;'
           'Dundee, Scotland;Ayr, Scotland;Swansea, Wales;Newport, Wales;Wrexham, Wales;Bangor, Wales;Lisburn, Northern Ireland;Armagh, Northern Ireland').split(';'),
    'ca': ('Red Deer, Alberta;Lethbridge, Alberta;Medicine Hat, Alberta;Grande Prairie, Alberta;Kamloops, British Columbia;Kelowna, British Columbia;Nanaimo, British Columbia;'
           'Prince George, British Columbia;Chilliwack, British Columbia;Saskatoon, Saskatchewan;Moose Jaw, Saskatchewan;Brandon, Manitoba;Thunder Bay, Ontario;Sudbury, Ontario;'
           'Barrie, Ontario;Peterborough, Ontario;Kingston, Ontario;Brantford, Ontario;Guelph, Ontario;Cambridge, Ontario;Sarnia, Ontario;Belleville, Ontario;'
           'Cornwall, Ontario;Trois-Rivieres, Quebec;Sherbrooke, Quebec;Saguenay, Quebec;Drummondville, Quebec;Moncton, New Brunswick;Fredericton, New Brunswick;'
           'Saint John, New Brunswick;Charlottetown, Prince Edward Island;Truro, Nova Scotia;Kentville, Nova Scotia;Corner Brook, Newfoundland and Labrador').split(';'),
    'ae': ('Dubai, United Arab Emirates;Abu Dhabi, United Arab Emirates;Sharjah, United Arab Emirates;Ajman, United Arab Emirates;Al Ain, United Arab Emirates;'
           'Ras Al Khaimah, United Arab Emirates;Fujairah, United Arab Emirates;Umm Al Quwain, United Arab Emirates;Jumeirah, Dubai;Deira, Dubai;Business Bay, Dubai;'
           'Al Barsha, Dubai;Dubai Marina;Downtown Dubai;Khalifa City, Abu Dhabi;Al Reem Island, Abu Dhabi;Mussafah, Abu Dhabi;Al Nahda, Sharjah;Al Khan, Sharjah;'
           'Khor Fakkan, Sharjah;Dibba Al-Fujairah;Madinat Zayed, Abu Dhabi').split(';'),
    'qa': ('Doha;Al Rayyan;Al Wakrah;Al Khor;Umm Salal;Lusail;Al Daayen;Mesaieed;Dukhan;Madinat ash Shamal;West Bay, Doha;The Pearl, Doha;Al Sadd, Doha;'
           'Old Airport, Doha;Msheireb, Doha;Al Gharafa;Muaither;Al Sailiya;Industrial Area, Doha;Najma, Doha').split(';'),
    'it': ('Bergamo;Brescia;Verona;Vicenza;Padua;Treviso;Trieste;Udine;Bolzano;Trento;Modena;Parma;Reggio Emilia;Ravenna;Rimini;Forli;Ferrara;Pisa;Lucca;Arezzo;Siena;'
           'Perugia;Ancona;Pescara;Bari;Lecce;Salerno;Caserta;Cagliari;Sassari;Catania;Messina;Syracuse;Bologna;Florence;Turin;Genoa;Naples;Palermo;Como;Varese;Monza').split(';'),
}
COUNTRY_NAME = {code: info['name'] for code, info in regions.REGIONS.items()}
COUNTRY_TZ = {code: info['tz'] for code, info in regions.REGIONS.items()}
# Local send window per country (start hour, end hour). Working days and the Nigerian day/night session are in email_regions.py.
WINDOW = {code: info['window'] for code, info in regions.REGIONS.items()}
COUNTRY_ORDER = ('ae', 'uk', 'us', 'qa', 'ca', 'it')  # discovery rotates through these, one country per step

# key, plural label, search phrase, OSM selectors, business-outcome line (one short sentence), what we automate
NICHES = [
    ('medspa', 'med spas', 'med spa aesthetics clinic', ['["name"~"med ?spa|medspa|aesthetic|botox|laser",i]'], 'Med spas fill more empty appointment slots when every new enquiry gets a reply within 60 seconds and lapsed clients are rebooked automatically.', 'instant enquiry replies and rebooking'),
    ('clinic', 'clinics', 'medical clinic', ['["amenity"="clinic"]', '["amenity"="doctors"]'], 'Clinics cut no-shows and front-desk phone time when reminders, rebooking and routine questions run on autopilot.', 'reminders, rebooking and FAQ replies'),
    ('beauty', 'salons and spas', 'hair salon beauty spa', ['["shop"="hairdresser"]', '["shop"="beauty"]'], 'Salons keep chairs full when no-shows are chased and past clients are nudged to rebook automatically.', 'rebooking nudges and reminders'),
    ('ecommerce', 'online store founders', 'online boutique store owner', ['["shop"="boutique"]', '["shop"="gift"]'], 'Online stores earn more from the customers they already have when abandoned carts, repeat purchases and reviews are handled automatically.', 'cart recovery, repeat-purchase and review flows'),
    ('dental', 'dental practices', 'dental clinic', ['["amenity"="dentist"]'], 'Dental practices fill more chairs when recall, reminders and new-patient enquiries are handled automatically.', 'recall, reminders and enquiry replies'),
    ('hvac', 'HVAC contractors', 'HVAC contractor', ['["craft"="hvac"]'], 'HVAC firms win more jobs when every enquiry gets an instant reply and every quote is followed up automatically.', 'instant replies and quote follow-up'),
    ('plumbing', 'plumbers', 'plumber', ['["craft"="plumber"]'], 'Plumbers stop losing emergency jobs to missed calls when enquiries are answered and booked instantly, day or night.', 'after-hours enquiry capture and booking'),
    ('electrical', 'electricians', 'electrician', ['["craft"="electrician"]'], 'Electricians win more quotes when follow-up is automatic instead of squeezed into evenings.', 'quote follow-up and booking'),
    ('roofing', 'roofing companies', 'roofing contractor', ['["craft"="roofer"]'], 'Roofers close more estimates when every lead is answered in minutes and followed up until they decide.', 'instant lead replies and estimate follow-up'),
    ('solar', 'solar installers', 'solar installer', ['["craft"="solar"]', '["name"~"solar",i]'], 'Solar installers book more consultations when new leads are qualified and scheduled within minutes.', 'lead qualification and booking'),
    ('cleaning', 'cleaning companies', 'commercial cleaning company', ['["name"~"clean|janitor|maid",i]'], 'Cleaning companies win more contracts when quotes go out the same day and are chased automatically.', 'same-day quotes and follow-up'),
    ('legal', 'law firms', 'law firm', ['["office"="lawyer"]'], 'Law firms convert more enquiries when intake and first replies happen immediately, not the next morning.', 'intake and instant first replies'),
    ('realestate', 'real estate agencies', 'real estate agency', ['["office"="estate_agent"]'], 'Agents keep more leads warm when every enquiry gets an instant personal reply and automatic follow-up.', 'instant replies and follow-up'),
    ('auto', 'auto repair shops', 'auto repair shop', ['["shop"="car_repair"]'], 'Repair shops fill more bays when bookings, status updates and service reminders run automatically.', 'bookings and service reminders'),
    ('accounting', 'accounting firms', 'accounting firm', ['["office"="accountant"]'], 'Accounting firms save hours each week when document chasing and client questions are automated.', 'document chasing and client Q&A'),
    ('insurance', 'insurance agencies', 'insurance agency', ['["office"="insurance"]'], 'Insurance agencies retain more clients when renewals and quote follow-ups happen automatically.', 'renewal and quote follow-up'),
    ('fitness', 'gyms and studios', 'gym fitness studio', ['["leisure"="fitness_centre"]'], 'Gyms keep more members when trial follow-ups and win-back messages go out automatically.', 'trial follow-up and win-back'),
    ('property', 'property managers', 'property management company', ['["name"~"property manage",i]'], 'Property managers save hours when tenant requests and rent reminders are handled automatically.', 'tenant requests and reminders'),
    ('veterinary', 'veterinary clinics', 'veterinary clinic', ['["amenity"="veterinary"]'], 'Vet clinics cut phone time and missed visits when reminders and recalls run automatically.', 'reminders and recalls'),
    ('landscaping', 'landscaping companies', 'landscaping company', ['["craft"="gardener"]'], 'Landscapers book more recurring work when quotes and seasonal reminders are automatic.', 'quotes and recurring-service reminders'),
    ('chiropractic', 'chiropractors and physios', 'chiropractor physiotherapy clinic', ['["name"~"chiropract|physio",i]'], 'Practices keep schedules full when reminders and rebooking prompts go out automatically.', 'reminders and rebooking'),
]
NICHE = {n[0]: n for n in NICHES}
# Niches no longer searched or emailed. They stay in NICHES so leads already saved under them still display and match replies.
EXCLUDED_NICHES = {'solar'}
ROTATION = [n for n in NICHES if n[0] not in EXCLUDED_NICHES]

# niche -> (singular, problem sentence, what the automation does). Same shape as the med spa email: problem, fix, live in a week, one question.
COPY = {
    'medspa': ('med spa', 'Med spas lose bookings when new enquiries go unanswered and previous clients never get followed up with.', 'automatically responding to new enquiries within 60 seconds, following up with interested clients, and bringing lapsed clients back for another appointment'),
    'clinic': ('clinic', 'Clinics lose revenue to no-shows and slow replies, and front-desk staff lose hours to routine calls.', 'sending automatic reminders, answering common questions instantly, and rebooking patients who missed or lapsed'),
    'beauty': ('salon', 'Salons lose income when appointments are missed and past clients drift away without a nudge.', 'chasing no-shows, replying to new enquiries within 60 seconds, and bringing past clients back to rebook'),
    'ecommerce': ('store', 'Online stores lose sales to abandoned carts and customers who buy once and never come back.', 'recovering abandoned carts, prompting repeat purchases, and collecting reviews automatically'),
    'dental': ('practice', 'Dental practices lose chair time when new-patient enquiries wait and recall visits are never booked.', 'replying to new patients within 60 seconds, sending reminders, and bringing overdue patients back for their next visit'),
    'hvac': ('company', 'HVAC firms lose jobs when enquiries sit unanswered and quotes are never followed up.', 'replying to every enquiry within 60 seconds and following up on each quote until the customer decides'),
    'plumbing': ('business', 'Plumbers lose emergency jobs to missed calls and slow replies, especially after hours.', 'answering every enquiry within 60 seconds, day or night, and booking the job straight into your calendar'),
    'electrical': ('business', 'Electricians lose quotes to slow follow-up, because evenings are the only time to chase them.', 'following up on every quote automatically and booking accepted jobs for you'),
    'roofing': ('company', 'Roofers lose estimates to whoever replies first, and many leads go cold before anyone follows up.', 'replying to every lead within 60 seconds and following up on each estimate until they decide'),
    'solar': ('company', 'Solar installers lose consultations when new leads are slow to be qualified and booked.', 'replying to new leads within 60 seconds, qualifying them, and booking consultations automatically'),
    'cleaning': ('company', 'Cleaning companies lose contracts when quotes go out late and are never chased.', 'sending same-day quotes and following up on each one automatically'),
    'legal': ('firm', 'Law firms lose clients when enquiries wait until the next morning for a first reply.', 'replying to every enquiry within 60 seconds, handling intake, and booking consultations automatically'),
    'realestate': ('agency', 'Agencies lose buyers and sellers when enquiries go unanswered and warm leads are never followed up.', 'replying to every enquiry within 60 seconds and following up with warm leads until they are ready'),
    'auto': ('shop', 'Repair shops lose bay time when bookings are missed and customers forget their next service.', 'taking bookings automatically, sending status updates, and reminding customers when service is due'),
    'accounting': ('firm', 'Accounting firms lose hours every week chasing documents and answering the same client questions.', 'chasing documents automatically and answering routine client questions instantly'),
    'insurance': ('agency', 'Insurance agencies lose clients when renewals slip and quotes are never followed up.', 'following up on every quote and reminding clients ahead of each renewal automatically'),
    'fitness': ('gym', 'Gyms lose members when trial visitors are never followed up and lapsed members are forgotten.', 'following up with every trial visitor and winning back lapsed members automatically'),
    'property': ('company', 'Property managers lose hours to tenant requests and rent reminders handled by hand.', 'handling tenant requests and rent reminders automatically'),
    'veterinary': ('clinic', 'Vet clinics lose visits and phone time when reminders and recalls are done by hand.', 'sending reminders and recalls automatically and answering routine owner questions instantly'),
    'landscaping': ('company', 'Landscapers lose recurring work when quotes go out late and seasonal customers are never reminded.', 'sending quotes quickly and reminding customers about seasonal services automatically'),
    'chiropractic': ('practice', 'Practices lose appointments when reminders are missed and patients drift away mid-treatment.', 'sending reminders, rebooking patients who lapse, and replying to new enquiries within 60 seconds'),
}

NOT_COMPANY = re.compile(
    r'(^|\.)(yelp|yellowpages|yell|bbb|angi|angieslist|thumbtack|homeadvisor|nextdoor|mapquest|foursquare|tripadvisor|superpages|manta|chamberofcommerce|cylex|thomsonlocal|'
    r'checkatrade|trustatrader|bark|houzz|porch|expertise|clutch|linkedin|facebook|instagram|twitter|x|youtube|tiktok|pinterest|wikipedia|reddit|indeed|glassdoor|'
    r'ziprecruiter|forbes|zocdoc|healthgrades|vitals|webmd|avvo|justia|findlaw|lawyers|martindale|realtor|zillow|trulia|redfin|rightmove|zoopla|onthemarket|192|'
    r'google|goo|apple|amazon|ebay|bing|duckduckgo|yahoo|medium|quora|blogspot|wordpress|wixsite|weebly|godaddysites|business|nhs|gov|bestprosintown|expertise|'
    r'buildzoom|networx|fixr|trustpilot|sitejabber|dnb|zoominfo|rocketreach|apollo|crunchbase|bizapedia|opencorporates|companieshouse|find-and-update|canada411|411|'
    r'yellowpages|pagesjaunes|n49|goldbook|whitepages|local|cylex-uk|scoot|hotfrog|brownbook|tupalo|infobel|nicelocal)\.|\.(gov|edu|mil)(\.[a-z]{2})?$', re.I)
SOCIAL = re.compile(r'(^|\.)(facebook|instagram|twitter|x|linkedin|tiktok)\.com$', re.I)
LISTICLE = re.compile(r'\bbest\b|top \d|\d+ best|reviews?\b|near me|directory|list of|how to|cost of|guide|vs\.?\b|\bjobs?\b|salary|careers|find a|compare', re.I)
NAME_BAD = re.compile(r'dry ?clean|laundr|car ?wash|pool|school|church|university|college|hospital|council|library|municipal', re.I)

GENERIC_FIRST = {'info', 'contact', 'admin', 'office', 'hello', 'sales', 'support', 'team', 'enquiries', 'inquiries', 'service', 'mail'}


def now():
    return datetime.now(ZoneInfo('UTC')).isoformat()


def lead_id(name, website, city):
    key = host_of(website) or f'{(name or "").lower()}|{(city or "").lower()}'
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def clean_name(title, host=''):
    """Business name from a page title; taglines and keyword-stuffed titles fall back to the site's domain name."""
    name = _clean_title(html.unescape(title or ''))
    if host and (len(name) > 45 or len(name.split()) > 7 or GENERIC_NAME.match(name) or len(name) < 3):
        return re.sub(r'[-_]+', ' ', host.split('.')[0]).title()
    return name


def _clean_title(title):
    name = re.split(r'\s[|\-–—•:·]\s|\s\|\s', title or '')[0].strip()
    name = re.sub(r'\s*(facebook|instagram|linkedin|twitter)\s*$', '', name, flags=re.I).strip(' -|')
    return name[:80]


def pair_for(step, enabled=None):
    """The step-th (country, city, niche): countries take turns, cities and niches advance so combinations keep changing. `enabled` limits it to countries that are switched on."""
    order = [c for c in COUNTRY_ORDER if enabled is None or c in enabled] or list(COUNTRY_ORDER)
    country = order[step % len(order)]
    j = step // len(order)
    cities = CITIES[country]
    return country, cities[j % len(cities)], ROTATION[(j + j // len(cities) + step % 5) % len(ROTATION)][0]


def resolves(domain):
    try:
        socket.getaddrinfo(domain, None)
        return True
    except OSError:
        return False


# Public bodies are never cold-emailed (NHS surgeries, councils, schools, government).
NO_SEND = re.compile(r'@([a-z0-9-]+\.)*(nhs\.(net|uk)|gov|gov\.[a-z]{2}|gc\.ca|edu|ac\.uk|mil|sch\.uk)$', re.I)
GENERIC_NAME = re.compile(r'^(home|homepage|welcome|index|main|contact|about|untitled|website)\b', re.I)


def good_email(email):
    return bool(email and valid_email(email) and not JUNK_EMAIL.search(email) and not NO_SEND.search(email) and len(email) < 80)


def candidate_from_hit(hit, country, city, niche):
    """One web-search result -> a lead candidate, or None. Social pages count only when their public snippet shows an email."""
    url, title, snippet = hit.get('url') or '', hit.get('title') or '', hit.get('snippet') or ''
    host = host_of(url)
    if not host or LISTICLE.search(title) and not SOCIAL.search(host):
        return None
    if SOCIAL.search(host):
        emails = [e for e in EMAIL.findall(f'{title} {snippet}') if good_email(e)]
        name = clean_name(title)
        if not emails or not name or NAME_BAD.search(name):
            return None
        platform = host.split('.')[-2]
        return {'name': name, 'website': None, 'email': emails[0].lower(), 'email_source': f'{platform} page (public snippet)', 'source': platform, 'source_url': url,
                'country': country, 'city': city, 'niche': niche}
    if NOT_COMPANY.search(host) or NAME_BAD.search(title):
        return None
    site = canonical_website(url)
    if not site:
        return None
    return {'name': clean_name(title, host) or host, 'website': f'{urlparse(site).scheme}://{host_of(site)}', 'email': None, 'source': 'web search', 'source_url': url,
            'country': country, 'city': city, 'niche': niche}


def candidate_from_osm(element, country, city, niche):
    tags = element.get('tags') or {}
    name = (tags.get('name') or '').strip()
    if not name or NAME_BAD.search(name):
        return None
    website = canonical_website(tags.get('website') or tags.get('contact:website'))
    email = (tags.get('email') or tags.get('contact:email') or '').split(';')[0].strip().lower() or None
    phone = clean_phone(tags.get('phone') or tags.get('contact:phone'))
    if not (website or email):
        return None
    return {'name': name, 'website': website, 'email': email if good_email(email) else None, 'email_source': 'OpenStreetMap listing' if good_email(email) else None, 'phone': phone,
            'source': 'openstreetmap', 'source_url': f"https://www.openstreetmap.org/{element.get('type')}/{element.get('id')}", 'country': country, 'city': city, 'niche': niche}


def candidate_from_place(place, country, city, niche):
    name = ((place.get('displayName') or {}).get('text') or '').strip()
    site = canonical_website(place.get('websiteUri'))
    if not name or not site or NOT_COMPANY.search(host_of(site)) or NAME_BAD.search(name):
        return None
    return {'name': name, 'website': f'{urlparse(site).scheme}://{host_of(site)}', 'email': None, 'phone': clean_phone(place.get('nationalPhoneNumber')),
            'address': place.get('formattedAddress'), 'source': 'google maps', 'source_url': f"https://www.google.com/maps/place/?q=place_id:{place.get('id')}",
            'country': country, 'city': city, 'niche': niche}


def score(lead):
    return (4 if lead.get('email') else 0) + (2 if lead.get('owner') else 0) + (1 if lead.get('website') else 0) + (1 if lead.get('phone') else 0)


def in_window(lead, at, window=None):
    """True when it is a working day inside business hours where the lead is (Qatar works Sunday to Thursday)."""
    return regions.is_open(lead.get('country', 'us'), at)


def first_name(owner):
    word = (owner or '').split(' ')[0].strip().title()
    return word if word and word.lower() not in GENERIC_FIRST and word.isalpha() and len(word) > 1 else ''


def compose(lead, profile, rng=random):
    """Short plain-text first email: one business outcome, one question. Signed with the sender's name and ends with an opt-out line."""
    key = lead.get('niche') if lead.get('niche') in COPY else 'medspa'
    label = NICHE[key][1]
    singular, problem, fix = COPY[key]
    name = lead.get('name') or 'your business'
    city = lead.get('city') or 'your area'
    person = first_name(lead.get('owner')) if lead.get('linkedin_profile') else ''  # names guessed from page text are too unreliable to greet
    greeting = f'Hi {person},' if person else 'Hi there,'
    subject = rng.choice([f'Quick idea for {name}', f'More bookings for {name}?', f'{name}: a faster way to follow up'])
    sender = profile['sender_name']
    lines = [
        greeting, '',
        problem, '',
        f'I help {label} fix that by {fix}.', '',
        'The system is usually live within a week.', '',
        f'Would you be open to seeing a quick example of how this could work for your {singular} in {city}?', '',
        f'- {sender}', '',
        'P.S. If this isn\'t relevant, just reply "no thanks" and I won\'t follow up.',
    ]
    body = '\n'.join(lines)
    return subject, body


# The three follow-ups, in the same voice as the first email: plain, polite, the same ask. Only the message is here: the signature and the opt-out line are
# always added by compose_followup, so they cannot be edited away. Placeholders: {greeting} {name} {city} {singular} {label} {problem} {fix} {sender}.
DEFAULT_FOLLOWUPS = [
    "{greeting}\n\nI'm following up on my previous email.\n\n{problem}\n\nI help {label} fix that by {fix}.\n\nWould you be open to seeing a quick example of how this could work for your {singular} in {city}?",
    "{greeting}\n\nI wanted to check in once more. The example is short, and it shows how this would work for your {singular}.\n\nWould you like me to send it over?",
    "{greeting}\n\nThis will be my last email, so I won't clutter your inbox. If you'd like to see how this could work for your {singular}, just reply \"yes\" and I'll send it over.\n\nThank you for your time.",
]
OPT_OUT = 'P.S. If this isn\'t relevant, just reply "no thanks" and I won\'t follow up.'


def compose_followup(lead, n, template, profile):
    """(subject, body) of follow-up number n for one business. It is a reply in the first email's thread, so the subject is "Re: <first subject>"."""
    key = lead.get('niche') if lead.get('niche') in COPY else 'medspa'
    singular, problem, fix = COPY[key]
    name = lead.get('name') or 'your business'
    person = first_name(lead.get('owner')) if lead.get('linkedin_profile') else ''
    values = {'greeting': f'Hi {person},' if person else 'Hi there,', 'name': name, 'city': lead.get('city') or 'your area', 'singular': singular,
              'label': NICHE[key][1], 'problem': problem, 'fix': fix, 'sender': profile['sender_name']}
    text = re.sub(r'\{(\w+)\}', lambda m: values.get(m.group(1), ''), template).strip()
    base = re.sub(r'^(re:\s*)+', '', (lead.get('subject') or f'Quick idea for {name}').strip(), flags=re.I)
    return f'Re: {base}', f"{text}\n\n- {profile['sender_name']}\n\n{OPT_OUT}"


# ---- founder lookup (LinkedIn profiles as they appear in public search results; nothing is logged into) ----
ROLE = re.compile(r'\b(owner|founder|co-?founder|ceo|president|principal|managing director|proprietor)\b', re.I)
FILLER = {'services', 'service', 'company', 'inc', 'llc', 'ltd', 'group', 'the', 'and', 'solutions', 'clinic', 'studio', 'shop', 'store'}


def founder_from_hit(hit, business):
    """('Jane Doe', profile_url) from a LinkedIn search result, only if the title names the business and a founder-type role."""
    url, title = hit.get('url') or '', html.unescape(hit.get('title') or '')
    if 'linkedin.com/in/' not in url.lower() or not ROLE.search(title):
        return None
    words = [w for w in re.findall(r'[a-z0-9]+', (business or '').lower()) if len(w) > 3 and w not in FILLER]
    if not words or not any(w in title.lower() for w in words):
        return None
    person = re.split(r'\s[-–|]\s', title)[0].strip()
    person = re.sub(r',.*$', '', person)
    if not re.fullmatch(r"[A-Z][a-z'’-]+(?: [A-Z][a-z'’.-]+){1,2}", person):
        return None
    return person, url.split('?')[0]


class EmailEngine:
    def __init__(self, store, settings, mailboxes, http=None, sleep=asyncio.sleep, rng=random):
        self.store, self.settings, self.mailboxes = store, settings, mailboxes
        self.http, self.sleep, self.rng = http, sleep, rng
        self._leads = None
        self._suppress = None
        self._seen = None
        self._lock = asyncio.Lock()
        self.discovering = False
        self.last = None
        self.last_send = None
        self.next_send_at = None  # when the send loop will try the next email
        self.gap_hint = None  # seconds the send loop waits after a send: set per session so day and night each have their own pace
        self.send_state = 'starting'

    # ---- persistence (leads are cached in memory and written through to sm_settings) ----
    async def _get(self, key, default):
        rows = await self.store.list('sm_settings', filters={'id': f'eq.{key}'}, limit=1)
        return rows[0]['value'] if rows else default

    async def _put(self, key, value):
        await self.store.insert('sm_settings', {'id': key, 'value': value}, conflict='id')

    async def load(self):
        if self._leads is None:
            leads, offset = {}, 0
            while True:  # Supabase returns at most 1000 rows per request
                rows = await self.store.list('sm_settings', filters={'id': 'like.email_lead:*'}, limit=1000, offset=offset, order='id.asc')
                leads.update({r['value']['id']: r['value'] for r in rows})
                if len(rows) < 1000:
                    break
                offset += 1000
            self._leads = leads
            self._suppress = set(await self._get('email_suppress', []))
            self._seen = set(await self._get('email_seen_ids', []))  # leads without an email: forgotten, but not searched again
            await self._save_leads([l for l in leads.values() if self._tidy(l)])  # one-off cleanup of leads saved by earlier versions
        return self._leads

    @staticmethod
    def _tidy(lead):
        changed = False
        if GENERIC_NAME.match(lead.get('name') or '') and lead.get('website'):
            lead['name'], changed = re.sub(r'[-_]+', ' ', host_of(lead['website']).split('.')[0]).title(), True
        if lead.get('email') and NO_SEND.search(lead['email']) and lead.get('status') == 'new':
            lead['status'], changed = 'skip', True
        if lead.get('owner') and not lead.get('linkedin_profile'):
            lead['owner_guess'], lead['owner'], changed = lead['owner'], None, True
        return changed

    async def _save_leads(self, leads):
        leads = list(leads)
        for i in range(0, len(leads), 100):
            await self.store.insert('sm_settings', [{'id': f"email_lead:{l['id']}", 'value': l} for l in leads[i:i + 100]], conflict='id')

    async def config(self):
        base = {'auto_find': False, 'auto_send': False, 'step': 0, 'day': None, 'pairs_today': 0,
                'profile': {'sender_name': '', 'company_name': '', 'postal_address': '', 'website': ''},
                'plan': {'daily_limit': regions.DEFAULT_DAILY_LIMIT, 'day_limit': regions.DEFAULT_DAY_LIMIT, 'countries': {c: True for c in regions.REGIONS}},
                'followups': {'on': False, 'days': list(DEFAULT_DAYS), 'messages': list(DEFAULT_FOLLOWUPS)}}
        saved = await self._get('email_engine_config', {})
        plan = {**base['plan'], **saved.get('plan', {})}
        saved_countries = saved.get('plan', {}).get('countries') or {}
        plan['countries'] = {**base['plan']['countries'], **{c: on for c, on in saved_countries.items() if c in base['plan']['countries']}}  # a country that no longer exists is dropped
        return {**base, **saved, 'profile': {**base['profile'], **saved.get('profile', {})}, 'plan': plan, 'followups': {**base['followups'], **saved.get('followups', {})}}

    async def save_config(self, config):
        await self._put('email_engine_config', config)

    def _local_day(self, iso):
        """The calendar day of a UTC timestamp in the configured timezone, the same clock the daily counters and mailbox caps use."""
        try:
            return datetime.fromisoformat(iso).astimezone(ZoneInfo(self.settings.timezone)).date().isoformat()
        except (TypeError, ValueError):
            return ''

    def today(self):
        return datetime.now(ZoneInfo(self.settings.timezone)).date().isoformat()

    @staticmethod
    def profile_problem(profile):
        if not profile['sender_name'].strip():
            return 'Fill in your sender name first.'
        return None

    async def update_settings(self, auto_find=None, auto_send=None, profile=None):
        async with self._lock:
            config = await self.config()
            if profile is not None:
                config['profile'] = {k: str(profile.get(k, config['profile'].get(k, ''))).strip() for k in config['profile']}
            if auto_send:
                problem = self.profile_problem(config['profile'])
                if problem:
                    raise MailError(problem, 422)
                if not any(m['enabled'] and m['status'] == 'connected' for m in self.mailboxes.list()):
                    raise MailError('Connect at least one mailbox on the Mailboxes page first.', 422)
                config['auto_find'] = True  # sending needs a steady supply of leads
            if auto_find is not None:
                config['auto_find'] = bool(auto_find)
            if auto_send is not None:
                config['auto_send'] = bool(auto_send)
            await self.save_config(config)
            events.log('Email engine', f"Auto-find {'on' if config['auto_find'] else 'off'}, auto-send {'on' if config['auto_send'] else 'off'}.")
            return config

    async def update_plan(self, daily_limit=None, day_limit=None, countries=None):
        """How many emails go out each day, how many of them may go in the Nigerian-day session, and which countries are switched on."""
        async with self._lock:
            config = await self.config()
            plan = config['plan']
            if daily_limit is not None:
                plan['daily_limit'] = int(daily_limit)
                if day_limit is None:
                    plan['day_limit'] = min(plan['day_limit'], plan['daily_limit'])  # lowering the total never leaves the day session above it
            if day_limit is not None:
                plan['day_limit'] = int(day_limit)
            if not 1 <= plan['daily_limit'] <= 500:
                raise MailError('Emails per day must be between 1 and 500.', 422)
            if not 0 <= plan['day_limit'] <= plan['daily_limit']:
                raise MailError('The day session cannot be more than the daily total.', 422)
            for code, on in (countries or {}).items():
                if code not in regions.REGIONS:
                    raise MailError(f'Unknown country: {code}.', 422)
                plan['countries'][code] = bool(on)
            await self.save_config(config)
            events.log('Email engine', f"Plan: {plan['daily_limit']} a day ({plan['day_limit']} at most in the day session); countries on: {', '.join(c.upper() for c, on in plan['countries'].items() if on)}.")
            return config

    async def update_followups(self, on=None, days=None, messages=None):
        async with self._lock:
            config = await self.config()
            fu = config['followups']
            if days is not None:
                try:
                    fu['days'] = validate_days([int(d) for d in days])
                except (ValueError, TypeError) as exc:
                    raise MailError(str(exc), 422)
            if messages is not None:
                if len(messages) != 3 or any(not str(m).strip() or len(str(m)) > 1500 for m in messages):
                    raise MailError('Write all three follow-up emails (up to 1,500 characters each).', 422)
                fu['messages'] = [str(m).strip() for m in messages]
            if on:
                problem = self.profile_problem(config['profile'])
                if problem:
                    raise MailError(problem, 422)
                if not any(m['enabled'] and m['status'] == 'connected' and m.get('reply_tracking') for m in self.mailboxes.list()):
                    raise MailError('Follow-ups need a connected mailbox with reply tracking, so nobody who replied is emailed again.', 422)
            if on is not None:
                fu['on'] = bool(on)
            await self.save_config(config)
            events.log('Email engine', f"Follow-ups {'on' if fu['on'] else 'off'} (days {', '.join(str(d) for d in fu['days'])}).")
            return config

    # ---- the daily plan: what has gone out today, and what is still allowed ----
    @staticmethod
    def _sent_stamps(leads):
        """(country, moment) of every email that has gone out: first emails and follow-ups."""
        for lead in leads.values():
            if lead.get('test'):
                continue
            country = lead.get('country', 'us')
            first = parse(lead.get('emailed_at'))
            if first:
                yield country, first
            for entry in lead.get('fu_log') or []:
                moment = parse(entry.get('at'))
                if moment:
                    yield country, moment

    def _used_today(self, leads, at):
        """{'total', 'day', 'night', 'by_country'}: emails sent on today's Nigerian calendar day."""
        today = local_day(at)
        used = {'total': 0, 'day': 0, 'night': 0, 'by_country': {}}
        for country, moment in self._sent_stamps(leads):
            if local_day(moment) != today:
                continue
            used['total'] += 1
            used[regions.session_of(country)] += 1
            used['by_country'][country] = used['by_country'].get(country, 0) + 1
        return used

    def _gap(self, plan, leads, at, country):
        """Seconds to wait after a send: what is left of this session's window, spread over what is left of its budget, so the day session and the night session each
        run at their own pace instead of using a fixed gap."""
        session = regions.session_of(country)
        used = self._used_today(leads, at)
        budget = (plan['day_limit'] - used['day']) if session == 'day' else (plan['daily_limit'] - used['total'])
        enabled = [c for c, on in plan['countries'].items() if on]
        end = regions.session_end(enabled, session, at)
        if end is None or budget <= 0:
            return None
        return min(1800.0, max(45.0, (end - at).total_seconds() / budget)) * self.rng.uniform(0.7, 1.3)

    def plan_view(self, config, leads, at, boxes=None):
        """Per country: its business hours there, the same hours in Nigerian time, day or night session, what is queued and what went out today."""
        plan = config['plan']
        used = self._used_today(leads, at)
        queued = {}
        for lead in leads.values():
            if lead.get('status') == 'new' and lead.get('email') and lead['email'] not in self._suppress:
                queued[lead.get('country', 'us')] = queued.get(lead.get('country', 'us'), 0) + 1
        rows = []
        for code, info in regions.REGIONS.items():
            opens, closes = regions.nigeria_hours(code, at)
            lo, lc = regions.local_hours(code)
            rows.append({'code': code, 'name': info['name'], 'session': info['session'], 'enabled': plan['countries'].get(code, True), 'open_now': regions.is_open(code, at),
                         'local_hours': f'{lo}-{lc}', 'nigeria_hours': f'{opens}-{closes}', 'days': regions.workdays_label(code),
                         'queued': queued.get(code, 0), 'sent_today': used['by_country'].get(code, 0)})
        return {'daily_limit': plan['daily_limit'], 'day_limit': plan['day_limit'], 'used': {k: used[k] for k in ('total', 'day', 'night')}, 'countries': rows}

    # ---- state / queries ----
    async def state(self):
        leads, config = await self.load(), await self.config()
        today = self.today()
        rows = list(leads.values())
        boxes = self.mailboxes.list()
        usable = [b for b in boxes if b['enabled'] and b['status'] == 'connected']
        return {
            'auto_find': config['auto_find'], 'auto_send': config['auto_send'], 'profile': config['profile'], 'profile_problem': self.profile_problem(config['profile']),
            'goal': self.settings.email_engine_lead_goal, 'discovering': self.discovering, 'target': self.settings.email_engine_daily_target, 'found_today': sum(1 for l in rows if l.get('email') and l.get('email_found_day') == today),
            'pairs_today': config['pairs_today'] if config['day'] == today else 0, 'max_pairs': self.settings.email_engine_max_pairs_per_day,
            'total': len(rows), 'with_email': sum(1 for l in rows if l.get('email')), 'queued': sum(1 for l in rows if l.get('status') == 'new'),
            'emailed': sum(1 for l in rows if l.get('status') == 'emailed'), 'emailed_today': sum(1 for l in rows if self._local_day(l.get('emailed_at')) == today),
            'suppressed': len(self._suppress), 'mailboxes': len(usable), 'send_room_today': sum(max(0, b['daily_cap'] - b['sent_today']) for b in usable),
            'by_country': {c: sum(1 for l in rows if l.get('country') == c and l.get('email')) for c in COUNTRY_NAME},
            'next_send_at': self.next_send_at, 'send_state': self.send_state, 'mailbox_schedule': self._schedule(boxes, rows), 'mailbox_list': boxes, 'tracking': self._tracking(rows, boxes),
            'plan': self.plan_view(config, leads, datetime.now(ZoneInfo('UTC')), boxes), 'followups_on': config['followups']['on'],
            'last_discovery': self.last, 'last_send': self.last_send, 'events': [e for e in events.recent(200) if e['source'] == 'Email engine'][:40],
        }

    def _schedule(self, boxes, rows):
        """When each mailbox is expected to send next. Sends are one at a time (the mailbox with most room goes first), so this replays that rotation."""
        gap = self.gap_hint or (self.settings.email_send_gap_min + self.settings.email_send_gap_max) / 2
        room = {b['id']: b['daily_cap'] - b['sent_today'] for b in boxes if b['enabled'] and b['status'] == 'connected'}
        queued = sum(1 for l in rows if l.get('status') == 'new' and l.get('email'))
        first = {}
        for step in range(min(queued, 400)):
            live = {k: v for k, v in room.items() if v > 0}
            if not live or len(first) == len(room):
                break
            pick = max(live, key=live.get)
            first.setdefault(pick, step)
            room[pick] -= 1
        out = {}
        for b in boxes:
            if b['status'] != 'connected':
                out[b['id']] = {'state': 'reconnect'}
            elif not b['enabled']:
                out[b['id']] = {'state': 'paused'}
            elif b['sent_today'] >= b['daily_cap']:
                out[b['id']] = {'state': 'capped'}
            elif b['id'] in first and self.next_send_at:
                out[b['id']] = {'state': 'scheduled', 'rank': first[b['id']], 'at': (datetime.fromisoformat(self.next_send_at) + timedelta(seconds=first[b['id']] * gap)).isoformat()}
            else:
                out[b['id']] = {'state': 'waiting'}
        return out

    def _tracking(self, rows, boxes):
        sent = [l for l in rows if l.get('emailed_at')]
        usable = [b for b in boxes if b['enabled'] and b['status'] == 'connected']
        return {'sent': len(sent), 'opened': sum(1 for l in sent if l.get('opens')), 'replied': sum(1 for l in sent if l.get('replied_at')),
                'bounced': sum(1 for l in sent if l.get('bounced_at')), 'opens_enabled': (self.settings.tracking_base_url or '').startswith('https://'),
                'no_reply_tracking': [b['email'] for b in usable if not b.get('reply_tracking')]}

    async def list_leads(self, q='', status='', country='', has_email=False, offset=0, limit=50):
        rows = [l for l in (await self.load()).values()
                if (not has_email or l.get('email')) and (not status or l.get('status') == status) and (not country or l.get('country') == country)
                and (not q or q.lower() in ' '.join(str(l.get(k) or '') for k in ('name', 'city', 'email', 'niche', 'owner', 'website')).lower())]
        rows.sort(key=lambda l: (l.get('found_at') or ''), reverse=True)
        return {'total': len(rows), 'leads': rows[offset:offset + limit]}

    async def set_status(self, lead_id, status):
        lead = (await self.load()).get(lead_id)
        if not lead or lead.get('status') == 'emailed':
            return None
        lead['status'] = status if status == 'skip' or not lead.get('email') else 'new'
        await self._save_leads([lead])
        return lead

    async def suppress(self, emails):
        await self.load()
        added = {e.strip().lower() for e in emails if valid_email(e)}
        self._suppress |= added
        for lead in self._leads.values():
            if lead.get('email') in self._suppress and lead.get('status') == 'new':
                lead['status'] = 'skip'
        await self._put('email_suppress', sorted(self._suppress))
        await self._save_leads([l for l in self._leads.values() if l.get('email') in added])
        return len(added)

    def preview(self, lead, profile):
        return compose(lead, profile, random.Random(lead['id']))

    # ---- discovery ----
    def _client(self):
        return self.http or httpx.AsyncClient(timeout=30, headers={'User-Agent': UA})

    async def _osm(self, client, country, city, niche, bboxes):
        key = f'{country}:{city}'
        if key not in bboxes:
            response = await client.get(NOMINATIM, params={'q': f'{city}, {COUNTRY_NAME[country]}', 'format': 'jsonv2', 'limit': 1})
            await self.sleep(1.2)
            hits = response.json() if response.status_code == 200 else []
            if not hits:
                return []
            south, north, west, east = hits[0]['boundingbox']
            bboxes[key] = [float(south), float(west), float(north), float(east)]
        s, w, n, e = bboxes[key]
        parts = ''.join(f'nwr{sel}({s},{w},{n},{e});' for sel in NICHE[niche][3])
        response = await client.post(OVERPASS, data={'data': f'[out:json][timeout:40];({parts});out tags center 150;'})
        if response.status_code != 200:
            return []
        return [c for c in (candidate_from_osm(el, country, city, niche) for el in response.json().get('elements', [])) if c]

    async def _maps(self, client, country, city, niche):
        if not self.settings.google_maps_api_key:
            return []
        response = await client.post(PLACES, json={'textQuery': f'{NICHE[niche][2]} in {city}, {COUNTRY_NAME[country]}', 'pageSize': 20},
                                     headers={'X-Goog-Api-Key': self.settings.google_maps_api_key,
                                              'X-Goog-FieldMask': 'places.id,places.displayName,places.websiteUri,places.nationalPhoneNumber,places.formattedAddress'})
        if response.status_code != 200:
            return []
        return [c for c in (candidate_from_place(p, country, city, niche) for p in response.json().get('places', [])) if c]

    async def _search(self, client, country, city, niche):
        phrase = NICHE[niche][2]
        queries = [f'{phrase} {city}', f'{phrase} {city} contact email', f'site:facebook.com {phrase} {city} email',
                   f'site:tiktok.com {phrase} {city} business email']
        out = []
        for query in queries:
            for hit in await web_search(client, query):
                candidate = candidate_from_hit(hit, country, city, niche)
                if candidate:
                    out.append(candidate)
            await self.sleep(2.5 + self.rng.random() * 2)
        return out

    async def discover_pair(self, client, country, city, niche, bboxes):
        """Collects candidates from every source for one city+niche, reads their sites, stores the new ones. Returns (new leads, new emails)."""
        leads = await self.load()
        candidates = []
        for source in (self._osm(client, country, city, niche, bboxes), self._maps(client, country, city, niche), self._search(client, country, city, niche)):
            try:
                candidates += await source
            except (httpx.HTTPError, ValueError, KeyError):
                continue  # one source being down must not stop the others
        fresh, seen_emails = {}, {l['email'] for l in leads.values() if l.get('email')}
        for c in candidates:
            lid = lead_id(c['name'], c.get('website'), city)
            if lid in leads or lid in fresh or lid in self._seen:
                continue
            fresh[lid] = {**c, 'id': lid, 'found_at': now(), 'status': 'pending', 'enriched': False}
        gate = asyncio.Semaphore(5)

        async def finish(lead):
            async with gate:
                given = lead.get('email')
                try:
                    if lead.get('website'):
                        await asyncio.wait_for(enrich(lead), 60)
                except Exception:
                    pass
                email = (lead.get('email') or '').lower()
                if email and not good_email(email):
                    email = ''
                if email and given == email and not lead.get('email_source'):
                    lead['email_source'] = 'listing'
                elif email and email != given:
                    lead['email_source'] = 'business website'
                lead['email'] = email or None
                if lead.get('owner'):  # scraped from page text: keep as a hint only, never used to greet
                    lead['owner_guess'], lead['owner'] = lead.pop('owner'), None
                lead['enriched'] = True
                lead['score'] = score(lead)

        await asyncio.gather(*(finish(l) for l in fresh.values()))
        for lead in fresh.values():  # a named founder makes the email far more personal; one polite search per lead that has an email
            if lead.get('email') and not lead.get('linkedin_profile'):
                for hit in (await web_search(client, f'site:linkedin.com/in "{lead["name"]}" {city} owner OR founder OR CEO'))[:6]:
                    found = founder_from_hit(hit, lead['name'])
                    if found:
                        lead['owner'], lead['linkedin_profile'] = found
                        break
                await self.sleep(2 + self.rng.random() * 2)
        new_emails = 0
        for lead in fresh.values():
            email = lead.get('email')
            domain = email.split('@')[1] if email else ''
            if email and (email in seen_emails or email in self._suppress or not await asyncio.to_thread(resolves, domain)):
                lead['email'] = None
                email = None
            if email:
                seen_emails.add(email)
                lead['email_found_day'] = self.today()
                lead['status'] = 'new'
                new_emails += 1
            else:
                lead['status'] = 'no_email'
        empty = [i for i, l in fresh.items() if not l.get('email')]
        if empty:
            self._seen.update(empty)
            await self._put('email_seen_ids', sorted(self._seen))
        kept = {i: l for i, l in fresh.items() if l.get('email')}
        leads.update(kept)
        await self._save_leads(kept.values())
        return len(fresh), new_emails

    async def purge_no_email(self):
        """Deletes every saved lead that has no email address (they can never be sent to)."""
        leads = await self.load()
        ids = [i for i, l in leads.items() if not l.get('email')]
        for i in range(0, len(ids), 50):
            chunk = ids[i:i + 50]
            keys = ','.join(f'"email_lead:{x}"' for x in chunk)
            await self.store.request('DELETE', 'sm_settings', params={'id': f'in.({keys})'})
        for i in ids:
            leads.pop(i, None)
        self._seen.update(ids)
        await self._put('email_seen_ids', sorted(self._seen))
        return len(ids)

    async def run_discovery(self, pairs=2):
        """Searches the next `pairs` city+niche combinations. Safe to call repeatedly; one run at a time."""
        if self.discovering:
            return self.last
        self.discovering = True
        summary = {'at': now(), 'searched': [], 'leads': 0, 'emails': 0, 'error': None}
        try:
            config = await self.config()
            if config['day'] != self.today():
                config['day'], config['pairs_today'] = self.today(), 0
            bboxes = await self._get('email_engine_bboxes', {})
            async with self._client() as client:
                for _ in range(pairs):
                    if config['pairs_today'] >= self.settings.email_engine_max_pairs_per_day:
                        summary['error'] = 'Daily search budget reached.'
                        break
                    country, city, niche = pair_for(config['step'], {c for c, on in config['plan']['countries'].items() if on})
                    try:
                        leads, emails = await self.discover_pair(client, country, city, niche, bboxes)
                    except Exception as exc:
                        summary['error'] = f'{city}: {type(exc).__name__}'
                        events.log('Email engine', f'Search failed for {NICHE[niche][1]} in {city}: {type(exc).__name__}', 'warn')
                        break
                    config['step'] += 1
                    config['pairs_today'] += 1
                    summary['searched'].append(f'{NICHE[niche][1]} in {city}, {country.upper()}')
                    summary['leads'] += leads
                    summary['emails'] += emails
                    events.log('Email engine', f'{NICHE[niche][1]} in {city} ({country.upper()}): {leads} businesses, {emails} new emails.')
            await self._put('email_engine_bboxes', bboxes)
            await self.save_config({**(await self.config()), 'step': config['step'], 'day': config['day'], 'pairs_today': config['pairs_today']})
        except Exception as exc:
            summary['error'] = type(exc).__name__
        finally:
            self.discovering = False
            self.last = summary
        return summary

    async def discovery_loop(self):
        """While auto-find is on: keep searching until today's email target is met, pausing between batches."""
        while True:
            try:
                await self.sleep(30)
                config = await self.config()
                if not config['auto_find'] or self.discovering:
                    continue
                state = await self.state()
                if state['with_email'] >= state['goal']:
                    await self.sleep(3600)
                    continue
                if state['found_today'] >= state['target']:
                    await self.sleep(900)
                    continue
                if state['pairs_today'] >= state['max_pairs']:
                    await self.sleep(1800)
                    continue
                await self.run_discovery(3)
            except asyncio.CancelledError:
                raise
            except Exception:
                await self.sleep(300)

    # ---- sending ----
    async def send_tick(self, at=None):
        """Sends at most one email. Returns 'sent' | 'off' | 'idle' | 'full' | 'error'.

        Order: a follow-up that is due goes first; on a follow-up day nothing new is started; otherwise the next new business. Every email respects the country's
        own business hours and working days, the daily total, and the cap on the day session."""
        config = await self.config()
        if not config['auto_send'] or self.profile_problem(config['profile']):
            return 'off'
        leads = await self.load()
        at = at or datetime.now(ZoneInfo('UTC'))
        plan = config['plan']
        used = self._used_today(leads, at)
        if used['total'] >= plan['daily_limit']:
            return 'full'
        enabled = {c for c, on in plan['countries'].items() if on}
        day_room = used['day'] < plan['day_limit']

        def allowed(lead):
            country = lead.get('country', 'us')
            return country in enabled and regions.is_open(country, at) and (regions.session_of(country) != 'day' or day_room)

        if config['followups']['on']:
            outcome = await self._followup_tick(config, leads, at, allowed, enabled)
            if outcome:
                return outcome
            if self.followup_day(config, leads, at, enabled):
                return 'idle'  # a follow-up day: only follow-ups go out, no new business is started
        queue = [l for l in leads.values() if l.get('status') == 'new' and l.get('email') and l['email'] not in self._suppress and not NO_SEND.search(l['email']) and allowed(l)]
        if not queue:
            return 'idle'
        best = max(l['score'] if 'score' in l else 0 for l in queue)
        lead = self.rng.choice([l for l in queue if l.get('score', 0) == best])
        subject, body = compose(lead, config['profile'], self.rng)
        try:
            result = await self.mailboxes.send(lead['email'], subject, body, html=self.html_for(lead, body))
        except MailError as exc:
            self.last_send = {'at': now(), 'ok': False, 'error': str(exc), 'to': lead['email']}
            if exc.status == 422:  # the address itself was refused
                lead.update(status='bad', error=str(exc))
                await self._save_leads([lead])
                return 'error'
            events.log('Email engine', f'Could not send: {exc}', 'warn')
            return 'full' if exc.status == 429 else 'error'
        stamp = at.astimezone(timezone.utc).isoformat()
        lead.update(status='emailed', emailed_at=stamp, last_email_at=stamp, mailbox=result['mailbox']['email'], mailbox_id=result.get('mailbox_id'), subject=subject,
                    message_id=result.get('message_id'), message_ids=[result.get('message_id')] if result.get('message_id') else [], thread_id=result.get('thread_id'), opens=0, fu_sent=0, fu_log=[])
        await self._save_leads([lead])
        self.last_send = {'at': stamp, 'ok': True, 'to': lead['email'], 'from': result['mailbox']['email'], 'name': lead['name']}
        events.log('Email engine', f"Sent to {lead['name']} ({lead['email']}, {regions.region(lead.get('country', 'us'))['name']}) from {result['mailbox']['email']}.")
        self.gap_hint = self._gap(plan, leads, at, lead.get('country', 'us'))
        return 'sent'

    def _boxes(self):
        """Every mailbox, findable by id and by address. Reconnecting a Gmail account gives it a new id, so emails sent before are matched by the address they came from."""
        out = {}
        for box in self.mailboxes.list():
            out[box['id']] = box
            out.setdefault((box.get('email') or '').lower(), box)
        return out

    @staticmethod
    def _box_of(lead, boxes):
        return boxes.get(lead.get('mailbox_id')) or boxes.get((lead.get('mailbox') or '').lower())

    def _fu_state(self, lead, days, at, boxes, enabled):
        st = state_of(lead, days, at, self._suppress, self._box_of(lead, boxes))
        if st['state'] in ('scheduled', 'due') and lead.get('country', 'us') not in enabled:
            return {**st, 'state': 'blocked', 'reason': 'its country is switched off'}
        return st

    def followup_day(self, config, leads, at, enabled=None):
        """True on a day with follow-ups to send (due today, overdue, or already sent today). On such a day no new business is emailed."""
        fu = config['followups']
        if not fu['on']:
            return False
        if enabled is None:
            enabled = {c for c, on in config['plan']['countries'].items() if on}
        boxes = self._boxes()
        today, end = local_day(at), day_end(at)
        for lead in leads.values():
            for entry in lead.get('fu_log') or []:
                moment = parse(entry.get('at'))
                if moment and local_day(moment) == today:
                    return True
            st = self._fu_state(lead, fu['days'], at, boxes, enabled)
            if st['state'] in ('due', 'scheduled') and st['due_at'] < end:
                return True
        return False

    def _record_hit(self, lead, hit):
        """Remember what a thread check found. A person's reply or a bounce ends the follow-ups; an automatic reply does not."""
        if hit['kind'] == 'bounce':
            lead.update(bounced_at=hit['at'])
            events.log('Email engine', f"Email to {lead['name']} bounced ({lead['email']}).", 'warn')
        elif hit['kind'] == 'reply':
            lead.update(replied_at=hit['at'], reply_from=hit['from'], reply_snippet=hit['snippet'])
            self._suppress.add(lead['email'])
            events.log('Email engine', f"{lead['name']} replied: {hit['snippet'] or hit['from']}")
        else:
            lead.update(auto_reply_at=hit['at'])

    async def _answered(self, lead):
        """One last look at the thread before writing again. True when the business replied or bounced, or when that could not be checked."""
        try:
            found = await self.mailboxes.find_replies(lead['mailbox_id'], [{'id': lead['id'], 'message_id': lead.get('message_id'), 'thread_id': lead.get('thread_id')}])
        except MailError:
            return True
        hit = found.get(lead['id'])
        if not hit:
            return False
        self._record_hit(lead, hit)
        lead['reply_checked_at'] = datetime.now(ZoneInfo('UTC')).isoformat()
        await self._save_leads([lead])
        if hit['kind'] == 'reply':
            await self._put('email_suppress', sorted(self._suppress))
        return hit['kind'] in ('reply', 'bounce')

    async def _followup_tick(self, config, leads, at, allowed, enabled):
        """Sends the most overdue follow-up that can go out right now, from the mailbox that sent the first email so it stays in the same thread."""
        fu = config['followups']
        boxes = self._boxes()
        due = []
        for lead in leads.values():
            st = self._fu_state(lead, fu['days'], at, boxes, enabled)
            if st['state'] != 'due' or not allowed(lead):
                continue
            box = self._box_of(lead, boxes)
            if box['sent_today'] >= box['daily_cap']:
                continue
            due.append((st['due_at'], lead['id'], lead, box))
        for _, _, lead, box in sorted(due, key=lambda x: (x[0], x[1]))[:5]:
            lead['mailbox_id'] = box['id']  # follow the account to its current id after a reconnect
            if await self._answered(lead):
                continue
            n = int(lead.get('fu_sent') or 0) + 1
            subject, body = compose_followup(lead, n, fu['messages'][n - 1], config['profile'])
            ids = [i for i in (lead.get('message_ids') or [lead.get('message_id')]) if i]
            try:
                result = await self.mailboxes.send(lead['email'], subject, body, box_id=box['id'], html=self.html_for(lead, body),
                                                   in_reply_to=ids[-1] if ids else '', references=' '.join(ids), thread_id=lead.get('thread_id') or '')
            except MailError as exc:
                self.last_send = {'at': now(), 'ok': False, 'error': str(exc), 'to': lead['email'], 'followup': n}
                if exc.status == 422:
                    lead.update(status='bad', error=str(exc))
                    await self._save_leads([lead])
                    return 'error'
                events.log('Email engine', f'Could not send follow-up {n}: {exc}', 'warn')
                return 'full' if exc.status == 429 else 'error'
            stamp = at.astimezone(timezone.utc).isoformat()
            lead['fu_sent'] = n
            lead.setdefault('fu_log', []).append({'n': n, 'at': stamp, 'subject': subject, 'body': body, 'message_id': result.get('message_id')})
            lead['message_ids'] = [*ids, *([result['message_id']] if result.get('message_id') else [])]
            lead['last_email_at'] = stamp
            await self._save_leads([lead])
            self.last_send = {'at': stamp, 'ok': True, 'to': lead['email'], 'from': result['mailbox']['email'], 'name': lead['name'], 'followup': n}
            events.log('Email engine', f"Follow-up {n} sent to {lead['name']} ({lead['email']}) from {result['mailbox']['email']}.")
            self.gap_hint = self._gap(config['plan'], leads, at, lead.get('country', 'us'))
            return 'sent'
        return None

    async def send_loop(self):
        while True:
            try:
                result = await self.send_tick()
                pause = {'sent': self.gap_hint or self.rng.uniform(self.settings.email_send_gap_min, self.settings.email_send_gap_max), 'off': 30, 'idle': 180, 'full': 900, 'error': 420}[result]
                self.send_state = result
                self.next_send_at = (datetime.now(ZoneInfo('UTC')) + timedelta(seconds=pause)).isoformat() if result in ('sent', 'error') else None
                await self.sleep(pause)
            except asyncio.CancelledError:
                raise
            except Exception:
                self.send_state = 'error'
                await self.sleep(300)

    # ---- open + reply tracking ----
    def _sign(self, lead_id):
        secret = (self.settings.dashboard_api_token or 'scalematrix').encode()
        return hmac.new(secret, lead_id.encode(), hashlib.sha256).hexdigest()[:16]

    def html_for(self, lead, body):
        """HTML twin of the plain-text email carrying a 1x1 image, only when a public tracking address is configured."""
        base = (self.settings.tracking_base_url or '').strip().rstrip('/')
        if not base.startswith('https://'):
            return ''
        paragraphs = ''.join(f'<p style="margin:0 0 14px">{html_lib.escape(block).replace(chr(10), "<br>")}</p>' for block in body.split('\n\n'))
        pixel = f'<img src="{base}/t/o/{lead["id"]}.{self._sign(lead["id"])}.gif" width="1" height="1" alt="" style="display:block;border:0">'
        return f'<div style="font-family:Arial,sans-serif;font-size:14px;line-height:1.5;color:#222">{paragraphs}{pixel}</div>'

    async def send_test(self, to, mailbox_id=None, niche='medspa'):
        """Sends one real engine email right now to an address you own, tracked like any lead, so opens and replies can be tried out."""
        if not valid_email(to):
            raise MailError('Enter a valid email address.', 422)
        config = await self.config()
        if not config['profile']['sender_name'].strip() or not config['profile']['company_name'].strip():
            raise MailError('Fill in your sender name and company first.', 422)
        lead_id_ = 'test' + hashlib.sha1(f'{to}{now()}'.encode()).hexdigest()[:12]
        lead = {'id': lead_id_, 'name': f'Test: {to}', 'email': to.strip().lower(), 'city': 'Bend, Oregon', 'country': 'us', 'niche': niche, 'status': 'new',
                'found_at': now(), 'test': True, 'score': 0}
        subject, body = compose(lead, config['profile'], self.rng)
        result = await self.mailboxes.send(lead['email'], subject, body, box_id=mailbox_id, html=self.html_for(lead, body))
        lead.update(status='emailed', emailed_at=now(), mailbox=result['mailbox']['email'], mailbox_id=result.get('mailbox_id'), subject=subject,
                    message_id=result.get('message_id'), thread_id=result.get('thread_id'), opens=0)
        (await self.load())[lead['id']] = lead
        await self._save_leads([lead])
        events.log('Email engine', f"Test email sent to {to} from {result['mailbox']['email']}.")
        return {'to': lead['email'], 'from': result['mailbox']['email'], 'tracked': bool(self.html_for(lead, body)), 'lead_id': lead['id']}

    async def record_open(self, token):
        lead_id, _, sig = token.rpartition('.')
        if not lead_id or not hmac.compare_digest(sig, self._sign(lead_id)):
            return False
        lead = (await self.load()).get(lead_id)
        if not lead or not lead.get('emailed_at'):
            return False
        stamp = datetime.now(ZoneInfo('UTC'))
        if (stamp - datetime.fromisoformat(lead['emailed_at'])).total_seconds() < 20:
            return False  # mail servers that scan a message the moment it arrives are not a person reading it
        lead['opens'] = lead.get('opens', 0) + 1
        lead.setdefault('first_open_at', stamp.isoformat())
        lead['last_open_at'] = stamp.isoformat()
        await self._save_leads([lead])
        if lead['opens'] == 1:
            events.log('Email engine', f"{lead['name']} opened the email.")
        return True

    async def check_replies(self):
        """Looks for answers to emails sent in the last 14 days (counted from the latest email, so a thread stays watched while follow-ups run). Fresh sends are checked often, older ones less so."""
        leads = await self.load()
        stamp = datetime.now(ZoneInfo('UTC'))
        groups, boxes = {}, self._boxes()
        for lead in leads.values():
            if lead.get('status') != 'emailed' or lead.get('replied_at') or lead.get('bounced_at') or not lead.get('emailed_at'):
                continue
            box = self._box_of(lead, boxes)
            if not box:
                continue
            lead['mailbox_id'] = box['id']
            age = (stamp - datetime.fromisoformat(lead.get('last_email_at') or lead['emailed_at'])).total_seconds()
            checked = lead.get('reply_checked_at')
            wait = 600 if age < 86400 else 7200
            if age > 14 * 86400 or (checked and (stamp - datetime.fromisoformat(checked)).total_seconds() < wait):
                continue
            groups.setdefault(lead['mailbox_id'], []).append(lead)
        changed, replies = [], 0
        for box_id, items in groups.items():
            try:
                found = await self.mailboxes.find_replies(box_id, [{'id': l['id'], 'message_id': l.get('message_id'), 'thread_id': l.get('thread_id')} for l in items])
            except MailError:
                continue
            for lead in items:
                lead['reply_checked_at'] = stamp.isoformat()
                hit = found.get(lead['id'])
                if hit:
                    self._record_hit(lead, hit)
                    replies += hit['kind'] == 'reply'
                changed.append(lead)
        if changed:
            await self._save_leads(changed)
        if replies:
            await self._put('email_suppress', sorted(self._suppress))
        return replies

    async def reply_loop(self):
        while True:
            try:
                await self.mailboxes.probe_imap()
                await self.sleep(120)
                await self.check_replies()
            except asyncio.CancelledError:
                raise
            except Exception:
                await self.sleep(300)

    # ---- follow-ups: what the page shows ----
    @staticmethod
    def _next_open(lead, moment):
        return regions.next_open(lead.get('country', 'us'), moment)

    def _calendar(self, per_day, hold_today, enabled, at):
        """The next two weeks: a follow-up day (only follow-ups go out), a new-business day, or a day nobody works."""
        out = []
        for k in range(14):
            moment = at + timedelta(days=k)
            noon = moment.astimezone(DAY_TZ).replace(hour=12, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
            works = any(regions.window_today(c, noon) for c in enabled)
            day = local_day(moment)
            count = per_day.get(day, 0)
            out.append({'day': day, 'today': k == 0, 'kind': 'closed' if not works else 'followup' if count or (k == 0 and hold_today) else 'new', 'count': count})
        return out

    async def followup_overview(self, status='', q='', country='', offset=0, limit=25, at=None):
        config, leads = await self.config(), await self.load()
        fu, at = config['followups'], at or datetime.now(ZoneInfo('UTC'))
        boxes = self._boxes()
        enabled = {c for c, on in config['plan']['countries'].items() if on}
        counts, per_day, rows = {k: 0 for k in STATES}, {}, []
        for lead in leads.values():
            st = self._fu_state(lead, fu['days'], at, boxes, enabled)
            counts[st['state']] += 1
            listed = st['state'] not in ('excluded', 'not_started') or (status == 'not_started' and st['state'] == 'not_started')
            if not listed and st['state'] not in ('scheduled', 'due'):
                continue
            steps = steps_of(lead, fu['days'], at, st['state'], self._next_open)
            if st['state'] in ('scheduled', 'due'):
                for step in steps:
                    if step['status'] != 'sent' and step['send_from']:
                        day = local_day(parse(step['send_from']))
                        per_day[day] = per_day.get(day, 0) + 1
            if listed:
                rows.append({'lead': lead, 'st': st, 'steps': steps})
        wanted = {'active': ('scheduled', 'due', 'blocked'), 'stopped': ('replied', 'bounced', 'opted_out', 'expired')}.get(status, (status,) if status and status != 'all' else None)
        needle = (q or '').strip().lower()
        picked = [r for r in rows if (wanted is None or r['st']['state'] in wanted) and (not country or r['lead'].get('country') == country)
                  and (not needle or needle in ' '.join(str(r['lead'].get(k) or '') for k in ('name', 'city', 'email', 'niche')).lower())]
        far = datetime(9999, 1, 1, tzinfo=timezone.utc)
        picked.sort(key=lambda r: (r['st']['due_at'] or far, r['lead'].get('emailed_at') or '') if r['st']['state'] in ('scheduled', 'due', 'blocked') else (far, r['lead'].get('emailed_at') or ''))
        hold = self.followup_day(config, leads, at, enabled)
        sample = {'id': 'sample', 'name': 'Smith & Co Law', 'city': 'Dayton, Ohio', 'niche': 'legal', 'country': 'us'}
        profile = {**config['profile'], 'sender_name': config['profile']['sender_name'] or 'Your name'}
        first_subject, first_body = compose(sample, profile, random.Random(1))
        sample['subject'] = first_subject
        return {
            'on': fu['on'], 'auto_send': config['auto_send'], 'days': fu['days'], 'messages': fu['messages'], 'min_gap': MIN_GAP_DAYS,
            'examples': [{'subject': first_subject, 'body': first_body}, *[dict(zip(('subject', 'body'), compose_followup(sample, i + 1, t, profile))) for i, t in enumerate(fu['messages'])]],
            'followUpDayToday': hold, 'calendar': self._calendar(per_day, hold, enabled, at), 'counts': counts,
            'sent_total': sum(int(l.get('fu_sent') or 0) for l in leads.values() if not l.get('test')), 'plan': self.plan_view(config, leads, at)['used'],
            'total': len(picked),
            'items': [{'id': r['lead']['id'], 'name': r['lead'].get('name'), 'email': r['lead'].get('email'), 'city': r['lead'].get('city'), 'country': r['lead'].get('country'),
                       'niche': r['lead'].get('niche'), 'mailbox': r['lead'].get('mailbox'), 'first_email_at': r['lead'].get('emailed_at'), 'subject': r['lead'].get('subject'),
                       'state': r['st']['state'], 'reason': r['st']['reason'], 'fu_sent': int(r['lead'].get('fu_sent') or 0), 'steps': r['steps']} for r in picked[offset:offset + limit]],
        }

    async def followup_detail(self, lead_id, at=None):
        """Each email of one business's sequence as it was sent, or exactly as it will read when it goes out."""
        config, leads = await self.config(), await self.load()
        lead = leads.get(lead_id)
        if not lead or lead.get('test'):
            return None
        fu, at = config['followups'], at or datetime.now(ZoneInfo('UTC'))
        boxes = self._boxes()
        enabled = {c for c, on in config['plan']['countries'].items() if on}
        st = self._fu_state(lead, fu['days'], at, boxes, enabled)
        log = {e['n']: e for e in (lead.get('fu_log') or [])}
        steps = []
        for step in steps_of(lead, fu['days'], at, st['state'], self._next_open):
            if step['n'] in log:
                steps.append({**step, 'subject': log[step['n']].get('subject'), 'body': log[step['n']].get('body')})
            else:
                profile = {**config['profile'], 'sender_name': config['profile']['sender_name'] or 'Your name'}
                subject, body = compose_followup(lead, step['n'], fu['messages'][step['n'] - 1], profile)
                steps.append({**step, 'subject': subject, 'body': body})
        return {'id': lead['id'], 'name': lead.get('name'), 'email': lead.get('email'), 'country': lead.get('country'), 'mailbox': lead.get('mailbox'), 'state': st['state'], 'reason': st['reason'],
                'first': {'subject': lead.get('subject'), 'at': lead.get('emailed_at')}, 'steps': steps}

    async def tracker(self, limit=150):
        rows = sorted((l for l in (await self.load()).values() if l.get('emailed_at')), key=lambda l: l['emailed_at'], reverse=True)
        keys = ('id', 'name', 'email', 'city', 'country', 'niche', 'owner', 'mailbox', 'subject', 'emailed_at', 'opens', 'first_open_at', 'last_open_at',
                'replied_at', 'reply_from', 'reply_snippet', 'bounced_at', 'auto_reply_at', 'reply_checked_at')
        return {'total': len(rows), 'sent': [{k: l.get(k) for k in keys} for l in rows[:limit]]}
