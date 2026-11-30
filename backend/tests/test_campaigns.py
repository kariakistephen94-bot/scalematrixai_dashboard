import asyncio
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.services import campaigns as cm
from app.services.campaigns import Campaigns, CampaignError, default_copy, directory_like, normalize_phone, osm_selectors, render, short_name
from app.services.mailboxes import MailError


def run(coro):
    return asyncio.run(coro)


def settings(**kw):
    base = dict(google_maps_api_key='key', google_maps_max_pages=1, openai_api_key='', openai_model='x', outreach_url='http://o.test', outreach_token='tok',
                campaign_max_runs_per_day=24, email_send_gap_min=60, email_send_gap_max=120)
    return SimpleNamespace(**{**base, **kw})


class FakeBoxes:
    def __init__(self, connected=True):
        self.connected, self.sent, self.fail = connected, [], None

    def list(self):
        return [{'id': 'm1', 'email': 'me@x.com', 'enabled': True, 'status': 'connected' if self.connected else 'error', 'daily_cap': 50, 'sent_today': 0}]

    async def send(self, to, subject, body, **kw):
        if self.fail:
            raise self.fail
        self.sent.append((to, subject, body))
        return {'mailbox': {'email': 'me@x.com'}, 'mailbox_id': 'm1', 'message_id': f'<{len(self.sent)}@x>', 'thread_id': 't'}

    async def find_replies(self, box_id, pending):
        return {}


class FakeLink:
    configured = True

    def __init__(self):
        self.calls, self.reject = [], set()

    async def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path.endswith('/leads'):
            return {'added': len(body['leads']), 'known': 0, 'rejected': [{'ref': r, 'reason': 'invalid'} for r in self.reject]}
        if path.endswith('/scripts'):
            return {'updated': len(body['leads'])}
        if path.startswith('/api/overview'):
            return {'accounts': [{'id': 'a', 'label': 'A', 'connected': True, 'number': '234'}]}
        if method == 'GET':
            return {'counts': {'new': 1, 'contacted': 2, 'replied': 1}, 'sentToday': 3, 'leads': [{'phone': '2348031234567', 'stage': 'replied', 'repliedAt': 5}]}
        return {'ok': True}


def make(**kw):
    boxes = kw.pop('boxes', FakeBoxes())
    link = kw.pop('link', FakeLink())
    return Campaigns(settings(**kw), boxes, path=':memory:', link=link, sleep=lambda s: asyncio.sleep(0)), boxes, link


INPUT = dict(niche='dentists', country='NG', location='Lagos', channels=['whatsapp', 'email'], sender_name='Ada', company='Acme AI')


# ---------- pure helpers ----------
def test_phone_normalisation_by_country_and_type():
    assert normalize_phone('0803 123 4567', 'NG') == ('2348031234567', 'mobile')
    assert normalize_phone('+44 20 7946 0958', 'GB') == ('442079460958', 'landline')
    assert normalize_phone('+44 7400 123456', 'GB')[1] == 'mobile'
    assert normalize_phone('+1 512-555-0123', 'US')[1] != 'mobile'  # +1 mobiles are indistinguishable: only trusted via a WhatsApp link
    assert normalize_phone('12345', 'NG') == (None, 'none')
    assert normalize_phone('', 'NG') == (None, 'none')


def test_numbers_from_other_countries_are_refused_for_a_campaign():
    assert normalize_phone('+228 22 22 23 51', 'NG') == (None, 'none')  # Togo number on a Nigerian campaign
    assert normalize_phone('+224 655 51 00 02', 'NG') == (None, 'none')
    assert normalize_phone('+44 7400 123456', 'NG') == (None, 'none')
    assert normalize_phone('+44 7400 123456', 'NG', strict=False)[1] == 'mobile'


def test_directories_and_listicles_are_not_businesses():
    campaign = {'country': 'NG', 'location': 'Lagos'}
    assert directory_like('Dentists & Dental Clinics in Nigeria', 'goafricaonline.com', campaign)
    assert directory_like('Top 10 dentists', 'example.com', campaign)
    assert directory_like('Smile Dental', 'nigeriayellowdirectory.com', campaign)
    assert directory_like('Best Dentists in Lagos', 'x.com', campaign)
    assert not directory_like('Luxedental', 'luxedental.com.ng', campaign)
    assert not directory_like('Lagos Island Dental Care', 'lidc.ng', campaign)


def test_short_name_and_render_are_safe():
    assert short_name('Sunrise Dental Ltd - Wuse Branch') == 'Sunrise Dental'
    assert short_name('x' * 60) == ''
    campaign = {'niche': 'dentists', 'location': 'Lagos', 'sender_name': 'Ada', 'company': 'Acme', 'offer': 'We help.'}
    text = render('Hi {business} in {city}, {sender}/{company}. {unknown}{offer}', {'name': 'Sunrise Dental Ltd', 'city': 'Ikeja'}, campaign)
    assert text == 'Hi Sunrise Dental in Ikeja, Ada/Acme. We help.'
    assert render('Hi {business}', {'name': 'x' * 80}, campaign) == 'Hi your business'


def test_osm_selectors_for_known_and_unknown_niches():
    assert '["amenity"="dentist"]' in osm_selectors('Dentists')
    assert osm_selectors('solar installers') == ['["craft"="solar"]', '["name"~"solar",i]']
    assert '["shop"="cosmetics"]' in osm_selectors('Cosmetic store') and '["shop"="hairdresser"]' in osm_selectors('hair salon')
    assert osm_selectors('astrologers') == ['["name"~"astrologer",i]']  # custom niches still work
    assert osm_selectors('a') == []


def test_default_copy_has_optout_and_placeholders():
    copy = default_copy('dentists', 'We fill chairs.')
    assert copy['wa_template'].startswith('Hello, good morning!') and '{business_niche}' in copy['wa_template'] and '{business_nitche}' in copy['wa_template']
    assert len(copy['wa_followups']) == 3 and len(copy['email_followups']) == 3 and copy['offer'] == 'We fill chairs.'


# ---------- lifecycle ----------
def test_create_validates_and_fills_defaults():
    c, _, link = make()
    with pytest.raises(CampaignError):
        run(c.create({**INPUT, 'niche': ''}, start=False))
    with pytest.raises(CampaignError):
        run(c.create({**INPUT, 'country': 'ZZ'}, start=False))
    with pytest.raises(CampaignError):
        run(c.create({**INPUT, 'channels': []}, start=False))
    camp = run(c.create(INPUT, start=False))
    assert camp['status'] == 'draft' and camp['tz'] == 'Africa/Lagos' and camp['name'] == 'Dentists in Lagos'
    assert camp['wa_template'] and camp['email_body'] and camp['followup_days'] == [2, 5, 9]


def test_start_requires_sender_details_and_a_mailbox_for_email():
    c, boxes, link = make(boxes=FakeBoxes(connected=False))
    camp = run(c.create({**INPUT, 'sender_name': ''}, start=False))
    with pytest.raises(CampaignError, match='your name'):
        run(c.set_status(camp['id'], 'running'))
    camp = run(c.create(INPUT, start=False))
    with pytest.raises(CampaignError, match='mailbox'):
        run(c.set_status(camp['id'], 'running'))
    wa_only = run(c.create({**INPUT, 'channels': ['whatsapp']}, start=False))
    assert run(c.set_status(wa_only['id'], 'running'))['status'] == 'running'
    put = [x for x in link.calls if x[0] == 'PUT'][-1]
    assert put[2]['status'] == 'running' and put[2]['tz'] == 'Africa/Lagos' and put[2]['dailyLimit'] == 40


def test_update_keeps_valid_state_and_resyncs():
    c, _, link = make()
    camp = run(c.create(INPUT))
    out = run(c.update(camp['id'], {'daily_limit': 25, 'wa_template': 'Hello {business}'}))
    assert out['daily_limit'] == 25 and out['wa_template'] == 'Hello {business}'
    assert link.calls[-1][2]['dailyLimit'] == 25
    with pytest.raises(CampaignError):
        run(c.update(camp['id'], {'location': ''}))


# ---------- discovery ----------
PLACES = {'places': [
    {'id': 'p1', 'displayName': {'text': 'Bright Smile Dental Ltd'}, 'internationalPhoneNumber': '+234 803 123 4567', 'websiteUri': 'https://brightsmile.ng',
     'formattedAddress': 'Ikeja', 'businessStatus': 'OPERATIONAL', 'rating': 4.6, 'userRatingCount': 40},
    {'id': 'p2', 'displayName': {'text': 'Landline Clinic'}, 'internationalPhoneNumber': '+234 1 234 5678', 'businessStatus': 'OPERATIONAL'},
    {'id': 'p3', 'displayName': {'text': 'Closed Dental'}, 'internationalPhoneNumber': '+234 803 999 0000', 'businessStatus': 'CLOSED_PERMANENTLY'},
    {'id': 'p4', 'displayName': {'text': 'Mail Only Dental'}, 'websiteUri': 'https://mailonly.ng', 'businessStatus': 'OPERATIONAL'},
]}


def fake_http():
    def handler(request):
        host = request.url.host
        if host == 'places.googleapis.com':
            return httpx.Response(200, json=PLACES)
        if host == 'nominatim.openstreetmap.org':
            return httpx.Response(200, json=[])
        if host == 'overpass-api.de':
            return httpx.Response(200, json={'elements': []})
        return httpx.Response(200, text='<html></html>')
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def patch_site(monkeypatch):
    async def page(url):
        if 'brightsmile' in url:
            return {'url': url, 'text': 'Contact us hello@brightsmile.ng', 'links': ['mailto:hello@brightsmile.ng', 'https://wa.me/2348031234567']}
        if 'mailonly' in url:
            return {'url': url, 'text': 'Email info@mailonly.ng', 'links': []}
        return None
    monkeypatch.setattr(cm, 'website_page', page)
    monkeypatch.setattr(cm, 'resolves', lambda domain: True)


def test_discovery_routes_each_lead_to_the_channels_it_can_receive(monkeypatch):
    patch_site(monkeypatch)
    c, _, link = make()
    c.http = fake_http()
    camp = run(c.create(INPUT, start=False))
    run(c.set_status(camp['id'], 'running'))
    summary = run(c.discover(camp['id']))
    assert summary['found'] == 3 and summary['error'] is None  # closed business dropped
    rows = {r['name']: r for r in c.q('SELECT * FROM leads')}
    bright = rows['Bright Smile Dental Ltd']
    assert bright['wa_number'] == '2348031234567' and bright['email'] == 'hello@brightsmile.ng' and bright['short_name'] == 'Bright Smile Dental'
    assert rows['Landline Clinic']['reachable'] == 0  # landline, no email: nothing to send on
    assert rows['Mail Only Dental']['wa_status'] == 'none' and rows['Mail Only Dental']['email_status'] == 'new'
    # WhatsApp lead pushed with a fully rendered script
    push = [x for x in link.calls if x[1].endswith('/leads')][0][2]['leads']
    assert len(push) == 1 and push[0]['phone'] == '2348031234567'
    assert 'dental' in push[0]['script'][0] and '{' not in push[0]['script'][0] and len(push[0]['script']) == 4
    assert c.q("SELECT wa_status FROM leads WHERE name LIKE 'Bright%'")[0]['wa_status'] == 'pushed'


def test_discovery_does_not_duplicate_and_advances_the_search(monkeypatch):
    patch_site(monkeypatch)
    c, _, _ = make()
    c.http = fake_http()
    camp = run(c.create({**INPUT, 'channels': ['email']}, start=False))
    run(c.set_status(camp['id'], 'running'))
    run(c.discover(camp['id']))
    c.http = fake_http()
    again = run(c.discover(camp['id']))
    assert again['found'] == 0
    assert c.get(camp['id'])['step'] == 2
    assert c.counts(camp['id'])['reachable'] == 2  # Bright Smile (email) + Mail Only; the WhatsApp-only landline is not reachable on email


def test_whatsapp_only_campaign_ignores_email_only_businesses(monkeypatch):
    patch_site(monkeypatch)
    c, _, _ = make()
    c.http = fake_http()
    camp = run(c.create({**INPUT, 'channels': ['whatsapp']}, start=False))
    run(c.set_status(camp['id'], 'running'))
    run(c.discover(camp['id']))
    assert [r['name'] for r in c.q('SELECT name FROM leads WHERE reachable = 1')] == ['Bright Smile Dental Ltd']


def test_push_rejections_are_not_retried(monkeypatch):
    patch_site(monkeypatch)
    c, _, link = make()
    link.reject = {'x'}
    camp = run(c.create({**INPUT, 'channels': ['whatsapp']}, start=False))
    run(c.set_status(camp['id'], 'running'))
    for ref in ('x', 'y'):
        c.x("INSERT INTO leads(campaign_id, id, name, wa_number, found_at, reachable, wa_status) VALUES(?,?,?,?,?,1,'queued')", camp['id'], ref, ref, '234803' + ref.encode().hex().zfill(7)[:7], cm.now())
    assert run(c.push_whatsapp(camp['id'])) == 1
    assert {r['id']: r['wa_status'] for r in c.q('SELECT id, wa_status FROM leads')} == {'x': 'skip', 'y': 'pushed'}


# ---------- email ----------
def seed_email_lead(c, camp_id, lid='l1', email='boss@shop.ng'):
    c.x("INSERT INTO leads(campaign_id, id, name, short_name, email, found_at, reachable, email_status) VALUES(?,?,?,?,?,?,1,'new')", camp_id, lid, 'Shop One Ltd', 'Shop One', email, cm.now())


def test_email_goes_out_in_local_business_hours_with_footer():
    c, boxes, _ = make()
    camp = run(c.create({**INPUT, 'postal_address': '1 Marina, Lagos'}, start=False))
    run(c.set_status(camp['id'], 'running'))
    seed_email_lead(c, camp['id'])
    sat = datetime(2026, 11, 7, 10, 0, tzinfo=ZoneInfo('Africa/Lagos'))
    night = datetime(2026, 11, 2, 22, 0, tzinfo=ZoneInfo('Africa/Lagos'))
    assert run(c.email_tick(sat)) == 'idle' and run(c.email_tick(night)) == 'idle'
    mon = datetime(2026, 11, 2, 10, 30, tzinfo=ZoneInfo('Africa/Lagos'))
    assert run(c.email_tick(mon)) == 'sent'
    to, subject, body = boxes.sent[0]
    assert to == 'boss@shop.ng' and subject == 'quick question, Shop One' and 'Shop One' in body and '{' not in body
    assert 'no thanks' in body and '1 Marina, Lagos' in body
    assert c.q('SELECT email_status FROM leads')[0]['email_status'] == 'emailed'
    assert run(c.email_tick(mon)) == 'idle'  # nothing left


def test_email_respects_daily_limit_suppression_and_refusals():
    c, boxes, _ = make()
    camp = run(c.create({**INPUT, 'daily_limit': 1}, start=False))
    run(c.set_status(camp['id'], 'running'))
    for i, e in enumerate(['a@x.ng', 'b@x.ng', 'c@x.ng']):
        seed_email_lead(c, camp['id'], f'l{i}', e)
    c.suppress(['a@x.ng'])
    mon = datetime(2026, 11, 2, 11, 0, tzinfo=ZoneInfo('Africa/Lagos'))
    assert run(c.email_tick(mon)) == 'sent'
    assert boxes.sent[0][0] != 'a@x.ng'
    assert run(c.email_tick(mon)) == 'idle'  # daily limit of 1 reached
    c.x('UPDATE campaigns SET daily_limit = 50')
    boxes.fail = MailError('Address refused', 422)
    assert run(c.email_tick(mon)) == 'error'
    assert 'bad' in {r['email_status'] for r in c.q('SELECT email_status FROM leads')}
    seed_email_lead(c, camp['id'], 'l9', 'd@x.ng')
    boxes.fail = MailError('Mailbox is at its daily limit', 429)
    assert run(c.email_tick(mon)) == 'full'


def test_the_same_address_is_never_emailed_twice_across_campaigns():
    c, boxes, _ = make()
    one = run(c.create(INPUT, start=False)); two = run(c.create({**INPUT, 'niche': 'clinics'}, start=False))
    run(c.set_status(one['id'], 'running')); run(c.set_status(two['id'], 'running'))
    seed_email_lead(c, one['id']); seed_email_lead(c, two['id'])
    mon = datetime(2026, 11, 2, 11, 0, tzinfo=ZoneInfo('Africa/Lagos'))
    assert run(c.email_tick(mon)) == 'sent' and run(c.email_tick(mon)) == 'idle'
    assert len(boxes.sent) == 1


# ---------- reading ----------
def test_stats_and_leads_merge_whatsapp_progress():
    c, _, link = make()
    camp = run(c.create({**INPUT, 'channels': ['whatsapp']}, start=False))
    run(c.set_status(camp['id'], 'running'))
    c.x("INSERT INTO leads(campaign_id, id, name, wa_number, found_at, reachable, wa_status) VALUES(?,?,?,?,?,1,'pushed')", camp['id'], 'z', 'Zed Dental', '2348031234567', cm.now())
    run(c.refresh_whatsapp(camp['id']))
    stats = c.stats(c.get(camp['id']))
    assert stats['whatsapp']['contacted'] == 3 and stats['whatsapp']['replied'] == 1 and stats['whatsapp']['sent_today'] == 3 and stats['replies'] == 1
    leads = c.list_leads(camp['id'])['leads']
    assert leads[0]['whatsapp'] == 'replied'
    assert c.list_leads(camp['id'], status='replied')['total'] == 1 and c.list_leads(camp['id'], status='queued')['total'] == 0


def test_draft_falls_back_to_template_without_ai_or_on_bad_output():
    c, _, _ = make()
    assert run(c.draft('plumbers', 'We answer calls.'))['source'] == 'template'

    class Bad:
        client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kw: (_ for _ in ()).throw(RuntimeError('down'))))

    c.ai, c.settings = Bad(), settings(openai_api_key='k')
    assert run(c.draft('plumbers'))['source'] == 'template'

    async def good(**kw):
        return SimpleNamespace(output_text='```json\n{"wa_template":"Hi {business}","wa_followups":["Again"],"email_subject":"S","email_body":"B {sender}"}\n```')
    c.ai = SimpleNamespace(client=SimpleNamespace(responses=SimpleNamespace(create=good)))
    out = run(c.draft('plumbers'))
    assert out['source'] == 'ai' and out['wa_template'] == 'Hi {business}'


def test_readiness_reports_channels():
    c, _, _ = make()
    r = run(c.readiness())
    assert r['whatsapp']['connected'] == 1 and r['email']['mailboxes'] == 1 and r['sources']['google_maps'] and any(x['code'] == 'NG' for x in r['countries'])


# ---------- follow-ups, automated vs human replies, social sources ----------
from datetime import timedelta
from app.services.reply_kind import classify_reply


def mon(hour=10.5, days=0):
    base = datetime(2026, 11, 2, int(hour), int((hour % 1) * 60), tzinfo=ZoneInfo('Africa/Lagos'))
    return base + timedelta(days=days)


def email_campaign(c, **kw):
    camp = run(c.create({**INPUT, 'channels': ['email'], 'daily_limit': 50, **kw}, start=False))
    run(c.set_status(camp['id'], 'running'))
    return camp


def test_three_email_follow_ups_in_the_same_thread_then_stop():
    c, boxes, _ = make()
    camp = email_campaign(c, followup_days=[1, 2, 3])
    seed_email_lead(c, camp['id'])
    c.x("UPDATE leads SET website = 'x'")
    boxes_sent = boxes.sent
    kwargs = []
    orig = boxes.send

    async def spy(to, subject, body, **kw):
        kwargs.append(kw)
        return await orig(to, subject, body, **kw)
    boxes.send = spy
    assert run(c.email_tick(mon())) == 'sent'
    for day in (1, 2, 3):
        assert run(c.email_tick(mon(days=day))) == 'sent', day
    assert run(c.email_tick(mon(days=10))) == 'idle'
    assert len(boxes_sent) == 4
    assert [s[1] for s in boxes_sent[1:]] == ['Re: quick question, Shop One'] * 3
    assert "won't keep emailing" in boxes_sent[3][2] and 'no thanks' in boxes_sent[1][2]
    assert kwargs[1]['in_reply_to'] == '<1@x>' and kwargs[1]['thread_id'] == 't' and kwargs[1]['box_id'] == 'm1'
    row = c.q('SELECT * FROM leads')[0]
    assert row['email_followups_sent'] == 3 and row['email_next_followup_at'] is None


def test_follow_up_day_sends_only_follow_ups_no_new_emails():
    c, boxes, _ = make()
    camp = email_campaign(c)
    seed_email_lead(c, camp['id'], 'a', 'a@x.ng')
    assert run(c.email_tick(mon())) == 'sent'
    seed_email_lead(c, camp['id'], 'b', 'b@x.ng')  # a new lead is waiting
    day2 = mon(days=2)  # first follow-up due
    assert c.follow_up_day(c.get(camp['id']), day2)
    assert run(c.email_tick(day2)) == 'sent' and boxes.sent[-1][1].startswith('Re:')
    assert not c.follow_up_day(c.get(camp['id']), day2)
    assert run(c.email_tick(day2)) == 'sent' and boxes.sent[-1][0] == 'b@x.ng'  # now new emails resume


def test_a_follow_up_due_blocks_new_emails_even_after_hours():
    c, boxes, _ = make()
    camp = email_campaign(c)
    seed_email_lead(c, camp['id'], 'a', 'a@x.ng')
    run(c.email_tick(mon()))
    seed_email_lead(c, camp['id'], 'b', 'b@x.ng')
    day2 = mon(hour=10.5, days=2)
    # daily limit reached: nothing sends, and the new lead must not jump the queue
    c.x('UPDATE campaigns SET daily_limit = 1')
    assert run(c.email_tick(day2)) == 'sent'  # the follow-up (limit counts per day)
    assert run(c.email_tick(day2)) == 'idle'
    assert len(boxes.sent) == 2


class ReplyBoxes(FakeBoxes):
    def __init__(self, kind, snippet=''):
        super().__init__()
        self.kind, self.snippet = kind, snippet

    async def find_replies(self, box_id, pending):
        return {p['id']: {'kind': self.kind, 'at': '2026-11-03T10:00:00+00:00', 'from': 'x@y', 'snippet': self.snippet} for p in pending}


def reply_case(kind, snippet=''):
    c, _, link = make(boxes=ReplyBoxes(kind, snippet))
    camp = email_campaign(c)
    seed_email_lead(c, camp['id'], 'a', 'a@x.ng')
    c.x("UPDATE leads SET email_status = 'emailed', emailed_at = ?, email_last_at = ?, mailbox_id = 'm1', message_id = '<1@x>', email_next_followup_at = ?, wa_number = '2348031234567'",
        cm.now(), cm.now(), cm.now())
    run(c.check_replies())
    return c, link, c.q('SELECT * FROM leads')[0]


def test_automated_email_reply_is_noted_and_follow_ups_continue():
    c, link, row = reply_case('auto', 'I am out of office')
    assert row['email_status'] == 'emailed' and row['email_next_followup_at'] and row['email_auto_count'] == 1
    assert c.q('SELECT COUNT(*) n FROM suppress')[0]['n'] == 0
    assert not [x for x in link.calls if x[1].endswith('/replied')]


def test_human_email_reply_ends_email_and_whatsapp_follow_ups():
    c, link, row = reply_case('reply', 'Yes, interested. Please send details')
    assert row['email_status'] == 'replied' and row['email_next_followup_at'] is None
    assert c.q('SELECT email FROM suppress')[0]['email'] == 'a@x.ng'
    assert [x for x in link.calls if x[1].endswith('/replied')][0][2] == {'phones': ['2348031234567']}


def test_whatsapp_reply_stops_email_follow_ups():
    c, _, link = make()
    camp = run(c.create(INPUT, start=False))
    run(c.set_status(camp['id'], 'running'))
    seed_email_lead(c, camp['id'], 'a', 'a@x.ng')
    c.x("UPDATE leads SET email_status = 'emailed', email_next_followup_at = ?, wa_number = '2348031234567'", cm.now())
    run(c.refresh_whatsapp(camp['id']))  # FakeLink reports that number as replied
    assert c.q('SELECT email_status, email_next_followup_at FROM leads')[0] == {'email_status': 'skip', 'email_next_followup_at': None}


def test_reply_classifier_separates_people_from_machines():
    for text in ('Thank you for contacting us, we will get back to you shortly.', 'Automatic reply: I am out of the office', 'Hi, I am an AI assistant. Reply 1 for sales',
                 'Please select an option: 1. Sales 2. Support', 'This is an automated message'):
        assert classify_reply(text)[0] == 'auto', text
    for text in ('Yes please, send the demo', 'Not interested', 'Who is this?', 'Thanks for reaching out. I am interested, how much?', ''):
        assert classify_reply(text)[0] == 'human', text
    assert classify_reply('ok', seconds_after_send=2)[0] == 'auto'
    assert classify_reply('anything', header_auto=True)[0] == 'auto'


def test_social_search_results_become_leads_only_with_a_contact_route():
    c, _, _ = make()
    camp = {**INPUT, 'country': 'NG', 'location': 'Lagos', 'niche': 'dentists'}
    ok = c.social_candidate({'url': 'https://www.facebook.com/brightsmile.ng', 'title': 'Bright Smile Dental Clinic | Facebook',
                             'snippet': 'Dental clinic in Lagos. Call 0803 123 4567 or WhatsApp https://wa.me/2348031234567. info@brightsmile.ng'}, 'facebook', camp)
    assert ok['name'] == 'Bright Smile Dental Clinic' and ok['email'] == 'info@brightsmile.ng' and ok['wa_links'] == ['2348031234567'] and ok['source'] == 'facebook'
    tiktok = c.social_candidate({'url': 'https://www.tiktok.com/@smilelagos', 'title': 'Smile Lagos (@smilelagos) | TikTok', 'snippet': 'Book now: https://smilelagos.com'}, 'tiktok', camp)
    assert tiktok['name'] == 'Smile Lagos' and tiktok['website'] == 'https://smilelagos.com'
    assert c.social_candidate({'url': 'https://www.facebook.com/x', 'title': 'No Contact Dental | Facebook', 'snippet': 'We love teeth'}, 'facebook', camp) is None
    assert c.social_candidate({'url': 'https://www.facebook.com/x', 'title': 'Best Dentists in Lagos | Facebook', 'snippet': 'call 0803 123 4567'}, 'facebook', camp) is None
    assert c.social_candidate({'url': 'https://example.com/x', 'title': 'Dental | Facebook', 'snippet': '0803 123 4567'}, 'facebook', camp) is None


def test_social_sources_are_used_in_discovery(monkeypatch):
    patch_site(monkeypatch)
    from app.services import campaigns as mod

    async def fake_search(client, query):
        if 'facebook.com' in query:
            return [{'url': 'https://www.facebook.com/zeddental', 'title': 'Zed Dental | Facebook', 'snippet': 'WhatsApp https://wa.me/2348039990000'}]
        return []
    monkeypatch.setattr(mod, 'web_search', fake_search)
    c, _, link = make()
    c.http = fake_http()
    camp = run(c.create({**INPUT, 'channels': ['whatsapp'], 'sources': ['facebook']}, start=False))
    run(c.set_status(camp['id'], 'running'))
    run(c.discover(camp['id']))
    rows = c.q("SELECT name, source, wa_number FROM leads WHERE source = 'facebook'")
    assert rows == [{'name': 'Zed Dental', 'source': 'facebook', 'wa_number': '2348039990000'}]


def test_niche_catalog_is_broad_and_matches_natural_wording():
    from app.services.niches import NICHES, find_niche, default_offer
    assert len(NICHES) >= 70 and len({n['key'] for n in NICHES}) == len(NICHES)
    for text, key in [('med spa', 'medspa'), ('Dental practice', 'dental'), ('dentists', 'dental'), ('Hair Salon', 'hair_salon'), ('cosmetic store', 'cosmetic_store'),
                      ('clinic', 'clinic'), ('solar panels', 'solar'), ('beauty supply', 'cosmetic_store'), ('hotels', 'hotel')]:
        assert find_niche(text)['key'] == key, text
    assert find_niche('astrologers') is None and default_offer('astrologers') == ''
    assert all(n['osm'] and n['query'] and n['outcome'] for n in NICHES)
    assert default_copy('med spa')['offer'].startswith('I help med spas ')
    assert cm.query_variants('med spa', 'Lagos', 'Nigeria')[0] == 'med spa aesthetics clinic in Lagos, Nigeria'
    assert run(make()[0].readiness())['niches'][0]['group']


def test_pitch_defaults_by_niche_and_copy_is_outcome_focused():
    from app.services.campaigns import default_copy
    from app.services.niches import default_pitch
    assert default_pitch('Cosmetic store') == 'support'
    assert default_pitch('beauty supply store') == 'support'
    assert default_pitch('Med spa') == 'booking'
    assert default_pitch('Hair salon') == 'booking'
    support, booking = default_copy('Cosmetic store'), default_copy('Hair salon')
    assert support['pitch'] == 'support' and 'remember' in support['offer'] and 'customer' in support['offer']
    assert booking['pitch'] == 'booking' and 'appointment' in booking['offer']
    assert default_copy('Hair salon', pitch='support')['pitch'] == 'support'
    for copy in (support, booking):
        assert len(copy['wa_followups']) == 3 and len(copy['email_followups']) == 3
        assert 'solar' not in (copy['wa_template'] + copy['offer']).lower()
        assert not any(ch.isdigit() for ch in copy['offer'])  # no invented statistics


def test_campaign_account_and_pitch_are_validated_and_saved():
    import pytest
    from app.services.campaigns import CampaignError
    c = make()[0]
    fields = c.clean({'niche': 'Med spa', 'location': 'Lagos', 'country': 'NG', 'channels': ['whatsapp'], 'account': 'B'})
    assert fields['account'] == 'b' and fields['pitch'] == 'booking'
    assert c.clean({'niche': 'Cosmetic store', 'location': 'Lagos', 'country': 'NG', 'channels': ['whatsapp']})['pitch'] == 'support'
    with pytest.raises(CampaignError):
        c.clean({'niche': 'Med spa', 'location': 'Lagos', 'country': 'NG', 'channels': ['whatsapp'], 'account': 'z'})


def test_google_quota_exhausted_is_reported_not_hidden(monkeypatch):
    patch_site(monkeypatch)
    c, _, _ = make()

    def handler(request):
        if request.url.host == 'places.googleapis.com':
            return httpx.Response(429, json={'error': {'status': 'RESOURCE_EXHAUSTED'}})
        if request.url.host == 'nominatim.openstreetmap.org':
            return httpx.Response(200, json=[])
        if request.url.host == 'overpass-api.de':
            return httpx.Response(200, json={'elements': []})
        return httpx.Response(200, text='<html></html>')
    c.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    camp = run(c.create(INPUT, start=False))
    run(c.set_status(camp['id'], 'running'))
    summary = run(c.discover(camp['id']))
    assert summary['found'] == 0
    assert 'daily search limit' in c.need(camp['id'])['error']
    assert cm.places_problem(403).startswith('Google Maps rejected')


def test_default_follow_ups_are_three_and_sound_like_the_first_message():
    for niche in ('Med spa', 'Cosmetic store', 'dentists'):
        copy = default_copy(niche)
        assert len(copy['wa_followups']) == 3
        for text in copy['wa_followups']:
            assert text.startswith('Hello, good morning!')  # greeting is swapped for the time of day when it goes out
            assert 'Checking in once more' not in text and 'Last note from me' not in text and '{offer}' not in text and 'team,' not in text
        assert 'quick demo of how it works' in copy['wa_followups'][0] and '"demo"' in copy['wa_followups'][2]


def test_sequence_is_applied_to_every_campaign_and_resent_for_queued_businesses(monkeypatch):
    patch_site(monkeypatch)
    c, _, link = make()
    c.http = fake_http()
    camp = run(c.create({**INPUT, 'channels': ['whatsapp']}, start=False))
    run(c.set_status(camp['id'], 'running'))
    run(c.discover(camp['id']))
    link.calls.clear()
    messages = ['Hello, good morning!\n\nOne.', 'Hello, good morning!\n\nTwo.', 'Hello, good morning!\n\nThree, for your {business_nitche}.']
    out = run(c.apply_sequence(messages, [3, 6, 10]))
    assert out['campaigns'] == 1 and out['businesses_updated'] >= 1
    saved = c.get(camp['id'])
    assert saved['wa_followups'] == messages and saved['followup_days'] == [3, 6, 10]
    sent = [x for x in link.calls if x[0] == 'PUT' and x[1].endswith('/scripts')]
    assert sent and sent[0][2]['leads'][0]['script'][1:] == ['Hello, good morning!\n\nOne.', 'Hello, good morning!\n\nTwo.', 'Hello, good morning!\n\nThree, for your dental practice.']
    seq = c.sequence()
    assert seq['days'] == [3, 6, 10] and seq['messages'] == messages and len(seq['examples']) == 4
    with pytest.raises(CampaignError, match='three increasing'):
        run(c.apply_sequence(messages, [5, 5, 9]))
    with pytest.raises(CampaignError, match='all three'):
        run(c.apply_sequence(['only one', '', 'x'], [2, 5, 9]))
