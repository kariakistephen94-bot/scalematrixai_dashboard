"""One view of every lead, grouped by the niche it belongs to.

Leads come from three places (campaigns, the email engine, saved Google Maps listings); each stores its niche in
its own way. `classify` maps any of them onto the niche catalog so they can be browsed together. The three niches being sold to
right now are flagged `target`.
"""
from .niches import NICHES, find_niche

TARGETS = ('medspa', 'cosmetic_store', 'hair_salon')
LABELS = {n['key']: n for n in NICHES}
# Extra niches the older lead sources use that the catalog words differently.
EXTRA = {'facility management': ('facility', 'Facility management', 'Other'), 'beauty': ('hair_salon', None, None)}


def classify(*texts):
    """(key, label, group) for the first text that names a known niche, else ('other', 'Other', 'Other')."""
    for text in texts:
        low = (text or '').strip().lower()
        if not low:
            continue
        n = find_niche(low)
        if n:
            return n['key'], n['label'], n['group']
        for word, (key, label, group) in EXTRA.items():
            if word in low:
                if label:
                    return key, label, group
                n = LABELS[key]
                return n['key'], n['label'], n['group']
    return 'other', 'Other', 'Other'


def item(source, category, **fields):
    key, label, group = category
    return dict(fields, source=source, category=key, category_label=label, group=group)


async def collect(campaigns, engine, store):
    """Every lead as a flat list of dicts: name, city, country, email, phone, website, source, category."""
    out = []
    for c in map(campaigns._out, campaigns.q('SELECT * FROM campaigns')):
        for r in campaigns.q('SELECT * FROM leads WHERE campaign_id = ? AND reachable = 1', c['id']):
            cat = classify(c['niche'], r['name'])
            out.append(item('campaign', cat, id=r['id'], name=r['name'], city=r['city'] or c['location'], country=c['country'], email=r['email'], phone=r['wa_number'] or r['phone'],
                            website=r['website'], campaign=c['name'], found_at=r['found_at']))
    for lead in (await engine.load()).values():
        cat = classify(lead.get('name'), lead.get('niche'))
        out.append(item('email', cat, id=lead.get('id'), name=lead.get('name'), city=lead.get('city'), country=(lead.get('country') or '').upper(), email=lead.get('email'),
                        phone=lead.get('phone'), website=lead.get('website'), found_at=lead.get('found_at')))
    rows, offset = [], 0
    while True:
        page = await store.list('sm_maps_leads', limit=1000, offset=offset, filters={'stage': 'neq.archived'})
        rows += page
        if len(page) < 1000:
            break
        offset += 1000
    for r in rows:
        out.append(item('maps', classify(r.get('niche')), id=r.get('place_id'), name=None, city=r.get('search_city'), country=r.get('country'), email=None, phone=None,
                        website=None, found_at=r.get('created_at')))
    return out


def summarize(leads):
    cats = {}
    for l in leads:
        c = cats.setdefault(l['category'], {'key': l['category'], 'label': l['category_label'], 'group': l['group'], 'target': l['category'] in TARGETS, 'total': 0, 'by_source': {}})
        c['total'] += 1
        c['by_source'][l['source']] = c['by_source'].get(l['source'], 0) + 1
    for key in TARGETS:  # always show the niches being sold to, even with no leads yet
        n = LABELS[key]
        cats.setdefault(key, {'key': key, 'label': n['label'], 'group': n['group'], 'target': True, 'total': 0, 'by_source': {}})
    ordered = sorted(cats.values(), key=lambda c: (not c['target'], c['key'] == 'other', -c['total'], c['label']))
    return {'total': len(leads), 'categories': ordered}
