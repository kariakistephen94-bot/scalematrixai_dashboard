"""Niche catalog for campaigns: how to search for each kind of business, and a plain starter pitch.

A user can still type any niche; the catalog only makes common ones search better (right Google phrase, right OpenStreetMap tags)
and gives them a sensible default offer. `outcome` completes "I help <plural> ..." and is only a starting point the user edits.
"""
import re

REPLY = 'reply to every new enquiry within a minute and book them straight into the calendar'
REBOOK = 'fill empty appointments by replying to enquiries instantly and rebooking past clients'
QUOTE = 'win more jobs by answering every enquiry instantly and following up on each quote'
RETAIL = 'turn more browsers into buyers with instant replies, abandoned-order follow-up and repeat-purchase reminders'
BOOK = 'take more bookings by replying instantly and reminding guests so fewer slots go empty'
PRO = 'convert more enquiries by replying instantly, handling intake and booking consultations automatically'

# key, label, group, plural, search phrase, OSM selectors, outcome, extra aliases
RAW = [
    # Beauty & wellness
    ('medspa', 'Med spa', 'Beauty & wellness', 'med spas', 'med spa aesthetics clinic', ['["name"~"med ?spa|medspa|aesthetic|botox|laser|skin clinic",i]'], REBOOK, ['medspa', 'med spas', 'aesthetic clinic', 'botox clinic']),
    ('hair_salon', 'Hair salon', 'Beauty & wellness', 'hair salons', 'hair salon', ['["shop"="hairdresser"]'], REBOOK, ['hairdresser', 'hair salons', 'hair stylist', 'salon', 'hair studio', 'hair braiding', 'braids', 'wig', 'locs']),
    ('barber', 'Barber shop', 'Beauty & wellness', 'barber shops', 'barber shop', ['["shop"="hairdresser"]["male"="yes"]', '["name"~"barber",i]'], REBOOK, ['barbers', 'barbershop']),
    ('beauty_salon', 'Beauty salon', 'Beauty & wellness', 'beauty salons', 'beauty salon', ['["shop"="beauty"]'], REBOOK, ['beauty parlour', 'beauty salons']),
    ('nail_salon', 'Nail salon', 'Beauty & wellness', 'nail salons', 'nail salon', ['["shop"="beauty"]["beauty"="nails"]', '["name"~"nail",i]'], REBOOK, ['nails', 'nail bar']),
    ('cosmetic_store', 'Cosmetic & beauty store', 'Beauty & wellness', 'cosmetic and beauty stores', 'cosmetics makeup store', ['["shop"="cosmetics"]', '["shop"="perfumery"]'], RETAIL, ['cosmetics', 'makeup store', 'beauty supply', 'beauty store', 'perfume shop']),
    ('spa', 'Day spa & massage', 'Beauty & wellness', 'spas', 'day spa massage', ['["leisure"="spa"]', '["shop"="massage"]', '["name"~"spa|massage",i]'], BOOK, ['spa', 'massage', 'wellness centre']),
    ('lash_brow', 'Lash & brow studio', 'Beauty & wellness', 'lash and brow studios', 'lash brow studio', ['["name"~"lash|brow",i]'], REBOOK, ['lashes', 'eyelash', 'brow bar']),
    ('tattoo', 'Tattoo studio', 'Beauty & wellness', 'tattoo studios', 'tattoo studio', ['["shop"="tattoo"]'], REBOOK, ['tattoo', 'piercing']),
    # Health
    ('clinic', 'Clinic', 'Health', 'clinics', 'medical clinic', ['["amenity"="clinic"]', '["amenity"="doctors"]'], 'cut no-shows and front-desk phone time with reminders, rebooking and instant answers to routine questions', ['clinics', 'medical clinic', 'private clinic', 'doctor', 'gp surgery', 'health centre']),
    ('dental', 'Dental practice', 'Health', 'dental practices', 'dental clinic dentist', ['["amenity"="dentist"]'], 'fill more chairs with instant new-patient replies, reminders and recall of overdue patients', ['dentist', 'dentists', 'dental', 'dental clinic', 'dental practices']),
    ('orthodontist', 'Orthodontist', 'Health', 'orthodontists', 'orthodontist braces', ['["healthcare"="dentist"]["healthcare:speciality"="orthodontics"]', '["name"~"orthodont",i]'], 'book more consultations by replying to enquiries instantly and following up on every quote', ['orthodontics', 'braces']),
    ('dermatology', 'Dermatology clinic', 'Health', 'dermatology clinics', 'dermatologist skin clinic', ['["healthcare:speciality"="dermatology"]', '["name"~"dermat|skin",i]'], REBOOK, ['dermatologist', 'skin clinic']),
    ('physio', 'Physiotherapy', 'Health', 'physiotherapy practices', 'physiotherapy clinic', ['["healthcare"="physiotherapist"]', '["name"~"physio",i]'], REBOOK, ['physiotherapist', 'physio']),
    ('chiropractor', 'Chiropractor', 'Health', 'chiropractors', 'chiropractor', ['["name"~"chiropract",i]'], REBOOK, ['chiropractic']),
    ('optician', 'Optician', 'Health', 'opticians', 'optician eye clinic', ['["shop"="optician"]', '["healthcare"="optometrist"]'], REBOOK, ['optometrist', 'eye clinic', 'eyewear']),
    ('pharmacy', 'Pharmacy', 'Health', 'pharmacies', 'pharmacy', ['["amenity"="pharmacy"]'], 'answer routine customer questions instantly and send refill reminders', ['pharmacies', 'chemist', 'drugstore']),
    ('veterinary', 'Veterinary clinic', 'Health', 'veterinary clinics', 'veterinary clinic', ['["amenity"="veterinary"]'], 'cut phone time and missed visits with automatic reminders and recalls', ['vet', 'vets', 'animal clinic', 'veterinarian']),
    ('diagnostic', 'Diagnostic lab', 'Health', 'diagnostic labs', 'diagnostic laboratory', ['["healthcare"="laboratory"]', '["name"~"diagnostic|laborator",i]'], 'book more tests by replying instantly and sending reminders and result-ready notices', ['laboratory', 'medical lab']),
    ('therapy', 'Therapist / counsellor', 'Health', 'therapy practices', 'counselling therapy practice', ['["healthcare"="psychotherapist"]', '["name"~"counsel|therap",i]'], REBOOK, ['counsellor', 'psychologist', 'counselling']),
    ('hospital', 'Private hospital', 'Health', 'private hospitals', 'private hospital', ['["amenity"="hospital"]["operator:type"="private"]', '["amenity"="hospital"]'], 'handle enquiries and appointment reminders around the clock', ['hospital']),
    # Fitness
    ('gym', 'Gym', 'Fitness', 'gyms', 'gym fitness centre', ['["leisure"="fitness_centre"]'], 'keep more members with instant trial follow-up and win-back messages', ['gyms', 'fitness centre', 'health club']),
    ('yoga', 'Yoga / pilates studio', 'Fitness', 'yoga and pilates studios', 'yoga pilates studio', ['["sport"="yoga"]', '["sport"="pilates"]', '["name"~"yoga|pilates",i]'], 'fill classes with instant replies and automatic rebooking nudges', ['pilates', 'yoga studio']),
    ('martial_arts', 'Martial arts / dance school', 'Fitness', 'martial arts and dance schools', 'martial arts dance school', ['["sport"="martial_arts"]', '["leisure"="dance"]'], 'turn more trial enquiries into members with fast replies and follow-up', ['dance studio', 'karate', 'boxing gym']),
    # Home services
    ('plumber', 'Plumber', 'Home services', 'plumbers', 'plumber', ['["craft"="plumber"]', '["shop"="plumber"]'], 'stop losing emergency jobs to missed calls by answering and booking every enquiry instantly', ['plumbing', 'plumbers']),
    ('electrician', 'Electrician', 'Home services', 'electricians', 'electrician', ['["craft"="electrician"]'], QUOTE, ['electrical contractor', 'electricians']),
    ('hvac', 'HVAC / air conditioning', 'Home services', 'HVAC companies', 'HVAC air conditioning contractor', ['["craft"="hvac"]', '["name"~"hvac|air condition",i]'], QUOTE, ['air conditioning', 'ac repair', 'heating', 'hvac']),
    ('roofing', 'Roofing', 'Home services', 'roofing companies', 'roofing contractor', ['["craft"="roofer"]'], QUOTE, ['roofer', 'roofers']),
    ('solar', 'Solar installer', 'Home services', 'solar installers', 'solar installation company', ['["craft"="solar"]', '["name"~"solar",i]'], 'book more consultations by replying to new leads within a minute and qualifying them automatically', ['solar', 'solar installers', 'solar panels', 'solar businesses']),
    ('cleaning', 'Cleaning company', 'Home services', 'cleaning companies', 'commercial cleaning company', ['["name"~"clean|janitor|maid",i]'], 'win more contracts by sending same-day quotes and following up on each one automatically', ['cleaning', 'janitorial', 'maid service', 'commercial cleaning']),
    ('pest', 'Pest control', 'Home services', 'pest control companies', 'pest control', ['["name"~"pest|fumigat",i]'], QUOTE, ['fumigation', 'exterminator']),
    ('landscaping', 'Landscaping', 'Home services', 'landscaping companies', 'landscaping company', ['["craft"="gardener"]', '["name"~"landscap|garden",i]'], 'book recurring work with quick quotes and seasonal reminders', ['landscaper', 'gardening', 'lawn care']),
    ('painting', 'Painter / decorator', 'Home services', 'painters and decorators', 'painter decorator', ['["craft"="painter"]'], QUOTE, ['painter', 'painting', 'decorator']),
    ('locksmith', 'Locksmith', 'Home services', 'locksmiths', 'locksmith', ['["craft"="locksmith"]', '["shop"="locksmith"]'], 'capture every urgent call and enquiry instantly, day or night', ['locksmiths']),
    ('moving', 'Moving company', 'Home services', 'moving companies', 'moving company removals', ['["office"="moving_company"]', '["name"~"moving|removal",i]'], QUOTE, ['removals', 'movers']),
    ('construction', 'Builder / contractor', 'Home services', 'builders and contractors', 'building contractor construction', ['["craft"="builder"]', '["office"="construction_company"]'], QUOTE, ['builder', 'contractor', 'construction company']),
    ('interior', 'Interior design', 'Home services', 'interior designers', 'interior design studio', ['["craft"="interior_decorator"]', '["name"~"interior",i]'], PRO, ['interior designer', 'interiors']),
    # Automotive
    ('car_repair', 'Auto repair shop', 'Automotive', 'auto repair shops', 'auto repair garage', ['["shop"="car_repair"]'], 'fill more bays with automatic bookings, status updates and service reminders', ['mechanic', 'garage', 'car repair', 'auto repair']),
    ('car_dealer', 'Car dealership', 'Automotive', 'car dealerships', 'car dealership', ['["shop"="car"]'], 'respond to every vehicle enquiry within a minute and book test drives automatically', ['car dealer', 'car showroom', 'used cars']),
    ('car_wash', 'Car wash / detailing', 'Automotive', 'car washes and detailers', 'car wash detailing', ['["amenity"="car_wash"]', '["name"~"detail",i]'], REBOOK, ['car detailing', 'detailing']),
    ('tyres', 'Tyre shop', 'Automotive', 'tyre shops', 'tyre shop', ['["shop"="tyres"]'], 'book fittings by replying instantly and reminding customers when tyres are due', ['tires', 'tire shop']),
    # Professional services
    ('legal', 'Law firm', 'Professional services', 'law firms', 'law firm', ['["office"="lawyer"]'], PRO, ['lawyer', 'lawyers', 'solicitor', 'attorney', 'law firms']),
    ('accounting', 'Accounting firm', 'Professional services', 'accounting firms', 'accounting firm', ['["office"="accountant"]'], 'save hours each week by chasing documents and answering routine client questions automatically', ['accountant', 'accountants', 'bookkeeper', 'tax advisor']),
    ('real_estate', 'Real estate agency', 'Professional services', 'real estate agencies', 'real estate agency', ['["office"="estate_agent"]'], 'keep more leads warm with instant replies and automatic follow-up', ['real estate', 'estate agent', 'property agent', 'realtor']),
    ('property_mgmt', 'Property manager', 'Professional services', 'property managers', 'property management company', ['["name"~"property manage",i]'], 'handle tenant requests and rent reminders automatically', ['property management']),
    ('insurance', 'Insurance agency', 'Professional services', 'insurance agencies', 'insurance agency', ['["office"="insurance"]'], 'retain more clients with automatic renewal reminders and quote follow-up', ['insurance broker', 'insurance']),
    ('architect', 'Architect', 'Professional services', 'architecture firms', 'architecture firm', ['["office"="architect"]'], PRO, ['architects', 'architecture']),
    ('recruitment', 'Recruitment agency', 'Professional services', 'recruitment agencies', 'recruitment agency', ['["office"="employment_agency"]'], 'respond to candidates and clients instantly and keep pipelines warm', ['staffing agency', 'recruiters', 'employment agency']),
    ('marketing', 'Marketing agency', 'Professional services', 'marketing agencies', 'marketing agency', ['["office"="advertising_agency"]', '["name"~"marketing|digital agency",i]'], PRO, ['digital agency', 'advertising agency']),
    ('it_services', 'IT services', 'Professional services', 'IT services companies', 'IT services company', ['["office"="it"]'], PRO, ['it support', 'software company', 'tech company']),
    ('consulting', 'Consultancy', 'Professional services', 'consultancies', 'business consultancy', ['["office"="consulting"]'], PRO, ['consultant', 'consulting']),
    # Food & hospitality
    ('restaurant', 'Restaurant', 'Food & hospitality', 'restaurants', 'restaurant', ['["amenity"="restaurant"]'], BOOK, ['restaurants', 'eatery']),
    ('cafe', 'Café / coffee shop', 'Food & hospitality', 'cafés', 'cafe coffee shop', ['["amenity"="cafe"]'], 'bring regulars back with instant replies and simple loyalty reminders', ['cafe', 'coffee shop', 'coffee']),
    ('bakery', 'Bakery', 'Food & hospitality', 'bakeries', 'bakery', ['["shop"="bakery"]', '["shop"="pastry"]'], 'take more custom orders by replying instantly and confirming them automatically', ['bakeries', 'cake shop', 'pastry']),
    ('hotel', 'Hotel / guest house', 'Food & hospitality', 'hotels and guest houses', 'hotel guest house', ['["tourism"="hotel"]', '["tourism"="guest_house"]'], 'win more direct bookings by answering every enquiry instantly, day or night', ['hotels', 'guesthouse', 'lodge', 'bed and breakfast', 'airbnb host']),
    ('catering', 'Catering', 'Food & hospitality', 'caterers', 'catering company', ['["craft"="caterer"]'], QUOTE, ['caterer', 'caterers', 'event catering']),
    ('event_venue', 'Event venue / planner', 'Food & hospitality', 'event venues and planners', 'event venue planner', ['["amenity"="events_venue"]', '["name"~"event",i]'], QUOTE, ['wedding planner', 'event planner', 'wedding venue', 'events']),
    ('bar', 'Bar / lounge', 'Food & hospitality', 'bars and lounges', 'bar lounge', ['["amenity"="bar"]', '["amenity"="pub"]', '["amenity"="nightclub"]'], BOOK, ['lounge', 'nightclub', 'pub']),
    # Retail
    ('boutique', 'Fashion boutique', 'Retail', 'fashion boutiques', 'fashion boutique', ['["shop"="boutique"]', '["shop"="clothes"]'], RETAIL, ['boutiques', 'clothing store', 'fashion store', 'clothes shop']),
    ('jewelry', 'Jewellery store', 'Retail', 'jewellery stores', 'jewellery store', ['["shop"="jewelry"]'], RETAIL, ['jeweller', 'jewelry', 'jewelry store']),
    ('furniture', 'Furniture store', 'Retail', 'furniture stores', 'furniture store', ['["shop"="furniture"]'], RETAIL, ['furniture']),
    ('electronics', 'Electronics store', 'Retail', 'electronics stores', 'electronics store', ['["shop"="electronics"]', '["shop"="mobile_phone"]'], RETAIL, ['phone shop', 'gadget store']),
    ('florist', 'Florist', 'Retail', 'florists', 'florist', ['["shop"="florist"]'], 'take more orders by replying instantly and reminding customers of birthdays and occasions', ['flower shop', 'florists']),
    ('pet_store', 'Pet store', 'Retail', 'pet stores', 'pet store', ['["shop"="pet"]'], RETAIL, ['pet shop']),
    ('supermarket', 'Supermarket / grocery', 'Retail', 'supermarkets', 'supermarket grocery store', ['["shop"="supermarket"]', '["shop"="convenience"]'], RETAIL, ['grocery', 'grocery store']),
    ('ecommerce', 'Online store', 'Retail', 'online stores', 'online store ecommerce', ['["name"~"shop online|online store",i]'], RETAIL, ['ecommerce', 'e-commerce', 'online shop', 'dropshipping']),
    ('hardware', 'Hardware / building materials', 'Retail', 'hardware stores', 'hardware store building materials', ['["shop"="hardware"]', '["shop"="doityourself"]'], RETAIL, ['building materials']),
    # Education & childcare
    ('school', 'Private school', 'Education', 'private schools', 'private school', ['["amenity"="school"]'], 'answer admissions enquiries instantly and book school tours automatically', ['school', 'schools', 'academy']),
    ('daycare', 'Daycare / nursery', 'Education', 'daycares and nurseries', 'daycare nursery', ['["amenity"="kindergarten"]', '["amenity"="childcare"]'], 'answer enquiries instantly and book visits automatically', ['nursery', 'childcare', 'kindergarten', 'creche']),
    ('tutoring', 'Tutoring / training centre', 'Education', 'tutoring and training centres', 'tutoring training centre', ['["amenity"="prep_school"]', '["office"="educational_institution"]', '["name"~"tutor|training",i]'], 'fill more classes with instant replies and follow-up on every enquiry', ['tutor', 'training centre', 'coaching centre', 'language school']),
    ('driving_school', 'Driving school', 'Education', 'driving schools', 'driving school', ['["amenity"="driving_school"]'], 'book more lessons by replying instantly and reminding learners automatically', ['driving instructor']),
    # Other
    ('travel', 'Travel agency', 'Other', 'travel agencies', 'travel agency', ['["shop"="travel_agency"]'], QUOTE, ['travel agent', 'tour operator', 'tours']),
    ('photographer', 'Photographer / videographer', 'Other', 'photographers', 'photographer studio', ['["craft"="photographer"]', '["shop"="photo"]'], QUOTE, ['photography', 'videographer', 'photo studio']),
    ('printing', 'Printing / signage', 'Other', 'printing companies', 'printing signage company', ['["craft"="printer"]', '["shop"="copyshop"]'], QUOTE, ['print shop', 'signage']),
    ('logistics', 'Logistics / courier', 'Other', 'logistics companies', 'logistics courier delivery company', ['["office"="logistics"]', '["amenity"="post_office"]'], 'answer tracking and quote requests instantly', ['courier', 'delivery company', 'freight']),
    ('security', 'Security company', 'Other', 'security companies', 'security company', ['["office"="security"]', '["name"~"security",i]'], QUOTE, ['security guards', 'cctv']),
    ('church_ngo', 'NGO / non-profit', 'Other', 'non-profits', 'non profit organisation ngo', ['["office"="ngo"]', '["office"="association"]'], 'respond to supporters instantly and keep donors engaged', ['ngo', 'charity', 'non-profit']),
]

NICHES = [dict(key=k, label=l, group=g, plural=p, query=q, osm=o, outcome=out, aliases=sorted({l.lower(), k.replace('_', ' '), p.lower(), *[a.lower() for a in al]})) for k, l, g, p, q, o, out, al in RAW]
_PATTERNS = sorted(((re.compile(rf'(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])'), n) for n in NICHES for a in n['aliases']), key=lambda x: -len(x[0].pattern))


def find_niche(text):
    """The catalog entry for what the user typed ("Dentists", "med spas", "solar panels"), or None for a custom niche."""
    low = re.sub(r'\s+', ' ', (text or '').lower()).strip()
    for pattern, niche in _PATTERNS:
        if pattern.search(low):
            return niche
    return None


def catalog():
    return [{'key': n['key'], 'label': n['label'], 'group': n['group']} for n in NICHES]


def default_offer(text):
    n = find_niche(text)
    return f"I help {n['plural']} {n['outcome']}." if n else ''


# ---------- what is being sold ----------
# Two offers. "support": an AI assistant that answers customers instantly and remembers each one. "booking": the same memory, plus
# appointment booking. Wording is about outcomes; it never states numbers, clients or results the sender cannot back up.
# The sender's own first WhatsApp message, word for word. {business_niche} = plural ("med spas"), {business_nitche} = singular ("med spa").
WA_FIRST = 'Hello, good morning!\n\nI came across your business in {city} and thought this might interest you.\n\nI help {business_niche} handle customer enquiries 24/7 using AI that communicates in your brand\'s voice, answers customer questions, and attends to enquiries even when your team is unavailable.\n\nWould you be open to seeing a quick demo of how it works for your {business_nitche}?'

# The three follow-ups (days 2, 5 and 9), written to sound like the first message above: polite, plain, the same ask. {business_nitche} = singular niche.
WA_FOLLOWUPS = [
    'Hello, good morning!\n\nI\'m following up on my previous message about helping your {business_nitche} handle customer enquiries with AI.\n\nWould you be open to seeing a quick demo of how it works?',
    'Hello, good morning!\n\nI wanted to check in once more. The demo is short, and it shows how customers get an instant reply in your brand\'s voice, even when your team is unavailable.\n\nWould you like me to send it over?',
    'Hello, good morning!\n\nThis will be my last message, so I won\'t disturb you again. If you\'d like to see how it works for your {business_nitche}, just reply "demo" and I\'ll send it over.\n\nThank you for your time.',
]

PITCHES = {
    'support': {
        'label': 'AI customer support that remembers every customer',
        'outcome': 'give every customer an instant, personal reply on WhatsApp, day or night, while remembering who each one is and what they asked, bought and like, so nobody is left waiting and more of them come back',
        # Written the way a person types on WhatsApp: short, plain, one question, no pitch-deck words.
        'wa_first': WA_FIRST,
        'wa_followups': WA_FOLLOWUPS,
        'email_subject': 'quick question, {business}',
        'email_body': 'Hi there,\n\n{sender} here, from {company}. I came across {business} while looking at businesses in {city}.\n\nWhen a customer messages and nobody can reply for a few hours, they often go and buy somewhere else. I set up a WhatsApp assistant that replies within seconds and remembers each customer, so that doesn\'t happen.\n\nWould it help if I sent a short example for {business}?\n\nThanks,\n{sender}\n{company}',
        'email_followups': [
            'Hi again,\n\nJust moving my last email back up in case it got buried. I can send a one-minute video showing how the assistant would answer customers for {business}. Want me to?\n\nThanks,\n{sender}\n{company}',
            'Hi,\n\nOne question. When your team is busy and a new message comes in, does it usually wait until later? That is the gap I help with, and I can show you what it would look like for {business}.\n\n{sender}\n{company}',
            'Hi,\n\nI won\'t keep emailing after this one. If answering customers faster ever becomes a priority for {business}, reply and I\'ll send the details. All the best.\n\n{sender}\n{company}',
        ],
    },
    'booking': {
        'label': 'Appointment booking that tracks every client',
        'outcome': 'fill the diary by answering every enquiry instantly on WhatsApp, booking appointments straight into the calendar and remembering each client\'s history, so fewer slots sit empty and regulars rebook without a chase',
        'wa_first': WA_FIRST,
        'wa_followups': WA_FOLLOWUPS,
        'email_subject': 'quick question, {business}',
        'email_body': 'Hi there,\n\n{sender} here, from {company}. I came across {business} while looking at businesses in {city}.\n\nWhen someone asks to book and you\'re busy with a client, that enquiry often ends up going elsewhere. I set up a WhatsApp assistant that replies within seconds and books people into your calendar, so that doesn\'t happen.\n\nWould it help if I sent a short example for {business}?\n\nThanks,\n{sender}\n{company}',
        'email_followups': [
            'Hi again,\n\nJust moving my last email back up in case it got buried. I can send a one-minute video showing how the assistant would book appointments for {business}. Want me to?\n\nThanks,\n{sender}\n{company}',
            'Hi,\n\nOne question. When you\'re with a client and a new enquiry comes in, does it usually wait until later? That is the gap I help with, and I can show you what it would look like for {business}.\n\n{sender}\n{company}',
            'Hi,\n\nI won\'t keep emailing after this one. If getting more bookings without chasing people ever becomes a priority for {business}, reply and I\'ll send the details. All the best.\n\n{sender}\n{company}',
        ],
    },
}


def default_pitch(text):
    """Stores sell on customer support; appointment businesses sell on booking. The user can always switch it."""
    n = find_niche(text)
    return 'support' if n and (n['group'] == 'Retail' or n['key'] == 'cosmetic_store') else 'booking'


def pitch_offer(niche, pitch):
    n = find_niche(niche)
    plural = n['plural'] if n else f'{niche.lower()} businesses'
    return f"I help {plural} {PITCHES[pitch]['outcome']}."
