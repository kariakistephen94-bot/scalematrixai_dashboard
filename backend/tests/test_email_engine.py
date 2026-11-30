import asyncio
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.services import email_engine as ee
from app.services.mailboxes import MailError

PROFILE = {'sender_name': 'Stephen', 'company_name': 'ScaleMatrix AI', 'postal_address': '1 Main St, Lagos, Nigeria', 'website': 'https://scalematrixai.com'}


class FakeStore:
    def __init__(self):
        self.rows = {}

    async def list(self, table, *, limit=100, filters=None, order='', offset=0):
        f = (filters or {}).get('id', '')
        keys = sorted(k for k in self.rows if (k.startswith(f[5:-1]) if f.startswith('like.') else k == f[3:]))
        return [{'id': k, 'value': self.rows[k]} for k in keys[offset:offset + limit]]

    async def insert(self, table, rows, conflict=None, ignore=False):
        for r in rows if isinstance(rows, list) else [rows]:
            self.rows[r['id']] = r['value']


class FakeBoxes:
    def __init__(self, fail=None):
        self.sent, self.fail, self.replies = [], fail, {}

    def list(self):
        return [{'id': 'a', 'email': 'me@gmail.com', 'enabled': True, 'status': 'connected', 'daily_cap': 20, 'sent_today': len(self.sent), 'reply_tracking': True}]

    async def send(self, to, subject, body, box_id=None, reply_to='', html='', in_reply_to='', references='', thread_id=''):
        if self.fail:
            raise self.fail
        self.sent.append((to, subject, body))
        self.html = html
        self.threads = getattr(self, 'threads', []) + [{'to': to, 'in_reply_to': in_reply_to, 'references': references, 'thread_id': thread_id, 'box_id': box_id}]
        return {'mailbox': self.list()[0], 'message_id': f'<{len(self.sent)}>', 'thread_id': 't1', 'mailbox_id': 'a'}

    async def find_replies(self, box_id, pending):
        return {p['id']: self.replies[p['id']] for p in pending if p['id'] in self.replies}

    async def probe_imap(self):
        return None


def settings(**kw):
    return SimpleNamespace(**{**dict(timezone='UTC', email_engine_daily_target=60, email_engine_max_pairs_per_day=150, email_engine_lead_goal=1000, email_send_gap_min=1, email_send_gap_max=2,
                                     google_maps_api_key='', tracking_base_url='', dashboard_api_token='tok'), **kw})


async def no_sleep(_):
    return None


def engine(boxes=None, **kw):
    return ee.EmailEngine(FakeStore(), settings(**kw), boxes or FakeBoxes(), sleep=no_sleep)


US_NOON = datetime(2026, 11, 9, 17, 0, tzinfo=ZoneInfo('UTC'))  # Monday 11:00 Central: inside the US window, whatever the real date


def run(coro):
    return asyncio.run(coro)


def test_rotation_covers_all_countries_and_many_combinations():
    pairs = [ee.pair_for(i) for i in range(300)]
    assert {p[0] for p in pairs} == {'us', 'uk', 'ca', 'ae', 'qa', 'it'}
    assert len(set(pairs)) > 250 and {p[2] for p in pairs} == set(ee.NICHE) - ee.EXCLUDED_NICHES
    assert all(p[1] in ee.CITIES[p[0]] for p in pairs)


def test_search_hits_skip_directories_and_listicles_and_keep_social_only_with_email():
    hit = lambda url, title, snippet='': {'url': url, 'title': title, 'snippet': snippet}
    assert ee.candidate_from_hit(hit('https://www.yelp.com/biz/x', 'Best Plumbers'), 'us', 'Bend, Oregon', 'plumbing') is None
    assert ee.candidate_from_hit(hit('https://acmeplumbing.com/contact', '10 Best plumbers in Bend'), 'us', 'Bend', 'plumbing') is None
    c = ee.candidate_from_hit(hit('https://acmeplumbing.com/about', 'Acme Plumbing | Bend OR'), 'us', 'Bend', 'plumbing')
    assert c['name'] == 'Acme Plumbing' and c['website'] == 'https://acmeplumbing.com'
    assert ee.candidate_from_hit(hit('https://www.facebook.com/acme', 'Acme Roofing - Home | Facebook', 'Call us!'), 'us', 'Bend', 'roofing') is None
    s = ee.candidate_from_hit(hit('https://www.facebook.com/acme', 'Acme Roofing - Home | Facebook', 'Email: Hello@AcmeRoofing.com Phone'), 'us', 'Bend', 'roofing')
    assert s['email'] == 'hello@acmeroofing.com' and s['source'] == 'facebook' and s['website'] is None


def test_business_hours_per_country():
    lead = lambda c: {'country': c}
    mon_noon_utc = datetime(2026, 11, 9, 12, 0, tzinfo=ZoneInfo('UTC'))  # Monday
    assert ee.in_window(lead('uk'), mon_noon_utc) and not ee.in_window(lead('us'), mon_noon_utc)  # 06:00 Central
    assert ee.in_window(lead('us'), mon_noon_utc.replace(hour=17)) and not ee.in_window(lead('us'), mon_noon_utc.replace(day=14, hour=17))  # Saturday


def test_compose_is_signed_has_optout_and_no_header_tricks():
    lead = {'id': 'x', 'name': 'Acme Plumbing', 'city': 'Bend, Oregon', 'niche': 'plumbing', 'owner': 'Jo Smith', 'linkedin_profile': 'https://linkedin.com/in/jo'}
    subject, body = ee.compose(lead, PROFILE)
    assert 'Acme Plumbing' in subject and body.startswith('Hi Jo,')
    assert 'reply "no thanks"' in body and '- Stephen' in body and 'Lagos' not in body and 'ScaleMatrix' not in body
    assert ee.compose({**lead, 'owner': 'Info Desk'}, PROFILE)[1].startswith('Hi there,')
    assert ee.compose({**lead, 'linkedin_profile': None}, PROFILE)[1].startswith('Hi there,')  # unverified name is never used
    assert len(ee.compose({**lead, 'niche': 'medspa'}, PROFILE)[1].split('P.S.')[0].split()) < 110  # short: outcome + one question


def test_founder_comes_only_from_a_linkedin_profile_that_names_the_business_and_a_founder_role():
    hit = lambda url, title: {'url': url, 'title': title, 'snippet': ''}
    ok = ee.founder_from_hit(hit('https://www.linkedin.com/in/jane-doe-1?x=1', 'Jane Doe - Owner - Glow Med Spa | LinkedIn'), 'Glow Med Spa')
    assert ok == ('Jane Doe', 'https://www.linkedin.com/in/jane-doe-1')
    assert ee.founder_from_hit(hit('https://www.linkedin.com/in/x', 'Jane Doe - Nurse - Other Clinic | LinkedIn'), 'Glow Med Spa') is None
    assert ee.founder_from_hit(hit('https://www.linkedin.com/in/x', 'Bob Lee - Marketing Manager - Glow Med Spa'), 'Glow Med Spa') is None
    assert ee.founder_from_hit(hit('https://glowmedspa.com', 'Jane Doe - Owner - Glow Med Spa'), 'Glow Med Spa') is None


def test_discovery_stores_unique_emails_and_dedupes(monkeypatch):
    async def fake_enrich(lead):
        lead['email'] = lead.get('email') or {'acme.com': 'info@acme.com', 'dup.com': 'info@acme.com'}.get(ee.host_of(lead['website']))
        return lead
    monkeypatch.setattr(ee, 'enrich', fake_enrich)
    monkeypatch.setattr(ee, 'resolves', lambda d: True)

    def handler(request):
        url = str(request.url)
        if 'nominatim' in url:
            return httpx.Response(200, json=[{'boundingbox': ['1', '2', '3', '4']}])
        if 'overpass' in url:
            return httpx.Response(200, json={'elements': [{'type': 'node', 'id': 1, 'tags': {'name': 'Acme HVAC', 'website': 'https://acme.com', 'craft': 'hvac'}},
                                                          {'type': 'node', 'id': 2, 'tags': {'name': 'No Contact HVAC'}}]})
        return httpx.Response(200, text='')  # search engine: nothing

    e = ee.EmailEngine(FakeStore(), settings(), FakeBoxes(), http=httpx.AsyncClient(transport=httpx.MockTransport(handler)), sleep=no_sleep)

    async def go():
        client = e._client()
        await e.load()
        assert await e.discover_pair(client, 'us', 'Bend, Oregon', 'hvac', {}) == (1, 1)
        assert await e.discover_pair(client, 'us', 'Bend, Oregon', 'hvac', {}) == (0, 0)  # already known
        state = await e.state()
        assert state['found_today'] == 1 and state['queued'] == 1 and state['by_country']['us'] == 1
    run(go())
    assert any(k.startswith('email_lead:') for k in e.store.rows)


def test_auto_send_needs_profile_and_mailbox_then_sends_once_within_hours():
    boxes = FakeBoxes()
    e = engine(boxes)
    lead = {'id': 'l1', 'name': 'Acme', 'city': 'Bend', 'country': 'uk', 'niche': 'hvac', 'email': 'info@acme.com', 'status': 'new', 'score': 5}
    e.store.rows['email_lead:l1'] = lead
    mon_noon = datetime(2026, 11, 9, 12, 0, tzinfo=ZoneInfo('UTC'))

    async def go():
        with pytest.raises(MailError):
            await e.update_settings(auto_send=True)  # no profile yet
        assert await e.send_tick(mon_noon) == 'off'
        cfg = await e.update_settings(auto_send=True, profile=PROFILE)
        assert cfg['auto_send'] and cfg['auto_find']
        assert await e.send_tick(mon_noon) == 'sent'
        assert boxes.sent[0][0] == 'info@acme.com' and (await e.load())['l1']['status'] == 'emailed'
        assert await e.send_tick(mon_noon) == 'idle'  # never emailed twice
    run(go())


def test_suppressed_addresses_are_never_emailed_and_refusals_are_handled():
    boxes = FakeBoxes()
    e = engine(boxes)
    for i, mail in enumerate(('a@x.com', 'b@x.com')):
        e.store.rows[f'email_lead:{i}'] = {'id': str(i), 'name': f'N{i}', 'country': 'uk', 'niche': 'hvac', 'email': mail, 'status': 'new', 'score': 5}
    e.store.rows['email_engine_config'] = {'auto_send': True, 'profile': PROFILE}
    mon_noon = datetime(2026, 11, 9, 12, 0, tzinfo=ZoneInfo('UTC'))

    async def go():
        assert await e.suppress(['A@x.com', 'bad']) == 1
        assert await e.send_tick(mon_noon) == 'sent' and boxes.sent[0][0] == 'b@x.com'
        assert await e.send_tick(mon_noon) == 'idle'
        boxes.fail = MailError('refused', 422)
        e._leads['0']['status'] = 'new'; e._suppress.clear()
        assert await e.send_tick(mon_noon) == 'error' and e._leads['0']['status'] == 'bad'
        e._leads['0']['status'] = 'new'
        boxes.fail = MailError('cap', 429)
        assert await e.send_tick(mon_noon) == 'full' and e._leads['0']['status'] == 'new'
    run(go())


def test_public_bodies_and_junk_names_are_rejected():
    assert not ee.good_email('castlefields.surgery@nhs.net') and not ee.good_email('x@council.gov.uk') and not ee.good_email('a@uni.edu') and ee.good_email('info@acme.com')
    assert ee.clean_name('Homepage', 'roguedental.net') == 'Roguedental' and ee.clean_name('Home', 'victorious-beauty.ca') == 'Victorious Beauty'


def test_open_pixel_is_signed_counted_and_ignores_instant_scans():
    boxes = FakeBoxes()
    e = engine(boxes, tracking_base_url='https://track.example.com')
    lead = {'id': 'l1', 'name': 'Acme', 'city': 'Bend', 'country': 'us', 'niche': 'hvac', 'email': 'info@acme.com', 'status': 'new', 'score': 5}
    e.store.rows['email_lead:l1'] = lead

    async def go():
        await e.update_settings(auto_send=True, profile=PROFILE)
        assert await e.send_tick(US_NOON) == 'sent'
        assert '<img src="https://track.example.com/t/o/l1.' in boxes.html and 'Acme' not in boxes.html.split('<img')[1]
        token = boxes.html.split('/t/o/')[1].split('.gif')[0]
        (await e.load())['l1']['emailed_at'] = datetime.now(ZoneInfo('UTC')).isoformat()  # just sent, by the real clock
        assert not await e.record_open(token)  # arrived within seconds of sending: a mail scanner, not a reader
        assert not await e.record_open('l1.0000000000000000')  # forged token
        (await e.load())['l1']['emailed_at'] = '2026-01-01T00:00:00+00:00'
        assert await e.record_open(token) and (await e.load())['l1']['opens'] == 1
        assert (await e.state())['tracking']['opened'] == 1
    run(go())


def test_html_twin_is_skipped_without_a_public_address():
    e = engine()
    assert e.html_for({'id': 'x'}, 'Hi') == ''


def test_replies_are_recorded_suppress_the_address_and_bounces_are_flagged():
    boxes = FakeBoxes()
    e = engine(boxes)
    lead = {'id': 'l1', 'name': 'Acme', 'city': 'Bend', 'country': 'us', 'niche': 'hvac', 'email': 'info@acme.com', 'status': 'new', 'score': 5}
    e.store.rows['email_lead:l1'] = lead

    async def go():
        await e.update_settings(auto_send=True, profile=PROFILE)
        assert await e.send_tick(US_NOON) == 'sent'
        boxes.replies['l1'] = {'kind': 'reply', 'from': 'Jo <info@acme.com>', 'at': '2026-11-10T10:00:00+00:00', 'snippet': 'Yes please'}
        assert await e.check_replies() == 1
        row = (await e.load())['l1']
        assert row['replied_at'] and row['reply_snippet'] == 'Yes please' and 'info@acme.com' in e._suppress
        state = await e.state()
        assert state['tracking']['replied'] == 1 and state['next_send_at'] is None
        assert (await e.tracker())['sent'][0]['replied_at']
    run(go())


def test_sent_today_uses_the_local_day_not_the_utc_date():
    e = engine()  # settings timezone is UTC in tests; check the conversion directly
    e.settings.timezone = 'America/Los_Angeles'
    assert e._local_day('2026-11-10T03:00:00+00:00') == '2026-11-09'  # 7pm in Los Angeles is still the 9th
    assert e._local_day(None) == ''


def test_solar_is_never_searched_for_email():
    from app.services import email_engine as ee
    assert 'solar' in ee.NICHE  # saved leads under it still resolve
    assert all(ee.pair_for(step)[2] != 'solar' for step in range(2000))


def test_email_is_the_pitch_then_dash_name_then_ps_and_nothing_else():
    lead = {'id': 'x', 'name': 'Smith & Co Law', 'city': 'Dayton, Ohio', 'niche': 'legal'}
    _, body = ee.compose(lead, PROFILE)
    assert body.endswith('\n\n- Stephen\n\nP.S. If this isn\'t relevant, just reply "no thanks" and I won\'t follow up.')
    assert 'ScaleMatrix' not in body and 'Lagos' not in body and 'scalematrixai' not in body and '·' not in body
