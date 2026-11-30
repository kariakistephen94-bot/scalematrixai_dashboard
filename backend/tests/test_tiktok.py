import asyncio
import json
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.services import tiktok as tt
from app.services.tiktok_account import AccountError, TikTokAccount
from test_campaigns import INPUT, make, run

PROFILE_HIT = {
    'url': 'https://www.tiktok.com/@glowaesthetics',
    'title': 'Glow Aesthetics (@glowaesthetics) | TikTok',
    'snippet': '12.5K Followers, 120 Following, 300K Likes - Glow Aesthetics (@glowaesthetics) on TikTok | Med spa in Lagos 📍 Book on WhatsApp wa.me/2348031234567 '
               'or glow@example.com  www.glowaesthetics.com',
}
MANUAL_HIT = {'url': 'https://www.tiktok.com/@lagos_skin_studio', 'title': 'Lagos Skin Studio (@lagos_skin_studio) | TikTok',
              'snippet': '3,400 Followers, 10 Following - Lagos Skin Studio (@lagos_skin_studio) on TikTok | Facials and med spa treatments in Lagos. DM to book.'}


def brave_response(*hits):
    return httpx.Response(200, json={'web': {'results': [{'url': h['url'], 'title': h['title'], 'description': h['snippet']} for h in hits]}})


def settings(**kw):
    return SimpleNamespace(**{**dict(brave_search_api_key='key', tiktok_queries_per_day=25, tiktok_client_key='ck', tiktok_client_secret='cs',
                                     tiktok_redirect_uri='http://localhost:8001/tiktok/callback'), **kw})


async def no_sleep(_):
    return None


def engine(handler=None, **kw):
    campaigns, _, _ = make()
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler or (lambda r: brave_response(PROFILE_HIT, MANUAL_HIT))))
    return tt.TikTokEngine(campaigns, settings(**kw), http=http, sleep=no_sleep), campaigns


# ---------------- reading a search result ----------------
def test_a_result_becomes_a_profile_with_the_contacts_in_its_bio():
    p = tt.profile_from_hit(PROFILE_HIT, 'med spa', 'Lagos', 'NG')
    assert p['handle'] == 'glowaesthetics' and p['name'] == 'Glow Aesthetics' and p['url'] == 'https://www.tiktok.com/@glowaesthetics'
    assert p['followers'] == 12500 and p['wa_number'] == '2348031234567' and p['email'] == 'glow@example.com'
    assert p['website'] and 'glowaesthetics.com' in p['website'] and p['contact'] == 'contact' and p['score'] >= 70
    assert 'Followers' not in p['bio'] and 'Med spa in Lagos' in p['bio']


def test_account_without_contact_details_is_kept_for_manual_messaging():
    p = tt.profile_from_hit(MANUAL_HIT, 'med spa', 'Lagos', 'NG')
    assert p['contact'] == 'manual' and p['wa_number'] is None and p['email'] is None and p['score'] >= 40


def test_video_links_and_odd_urls():
    video = {**PROFILE_HIT, 'url': 'https://www.tiktok.com/@Glow.Aesthetics/video/7301234567890'}
    assert tt.profile_from_hit(video)['handle'] == 'glow.aesthetics'
    assert tt.profile_from_hit({'url': 'https://www.instagram.com/glow', 'title': 'x', 'snippet': ''}) is None
    assert tt.profile_from_hit({'url': 'https://notiktok.com/@glow', 'title': 'x', 'snippet': ''}) is None
    assert tt.profile_from_hit({'url': 'https://www.tiktok.com/discover/med-spa-lagos', 'title': 'x', 'snippet': ''}) is None


def test_phone_numbers_only_count_for_whatsapp_when_they_are_mobiles():
    mobile = tt.contacts_in('Book: 0803 123 4567', 'NG')
    assert mobile['phone'] and mobile['wa_number'] == '2348031234567'
    import phonenumbers
    fixed = phonenumbers.format_number(phonenumbers.example_number_for_type('NG', phonenumbers.PhoneNumberType.FIXED_LINE), phonenumbers.PhoneNumberFormat.NATIONAL)
    landline = tt.contacts_in(f'Call {fixed}', 'NG')
    assert landline['phone'] and landline['wa_number'] is None, 'a landline is kept as a phone number but is never treated as WhatsApp'


def test_fan_pages_score_low():
    fan = tt.profile_from_hit({'url': 'https://www.tiktok.com/@medspafans', 'title': 'Med Spa Fan Page (@medspafans) | TikTok', 'snippet': 'Fan page, memes and clips'}, 'med spa', 'Lagos', 'NG')
    assert fan['score'] < 30


# ---------------- the search provider ----------------
def test_brave_search_returns_results_and_explains_refusals():
    async def go(status):
        client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(status, json={'web': {'results': [{'url': 'https://x.com', 'title': 't', 'description': 'd'}]}})))
        return await tt.brave_search(client, 'key', 'q')
    assert run(go(200)) == [{'url': 'https://x.com', 'title': 't', 'snippet': 'd'}]
    for status, text in ((401, 'refused'), (429, 'credit')):
        with pytest.raises(tt.TikTokError, match=text):
            run(go(status))


def test_the_search_sends_the_key_and_a_tiktok_scoped_query():
    seen = {}

    def handler(request):
        seen['key'] = request.headers['x-subscription-token']
        seen['q'] = parse_qs(urlparse(str(request.url)).query)['q'][0]
        return brave_response()
    e, _ = engine(handler)
    run(e.search('med spa', 'Lagos', 'NG', queries=1))
    assert seen['key'] == 'key' and seen['q'].startswith('site:tiktok.com/@ ') and 'Lagos Nigeria' in seen['q']


# ---------------- the engine ----------------
def test_search_saves_accounts_dedupes_and_separates_contactable_from_manual():
    e, _ = engine()
    first = run(e.search('med spa', 'Lagos', 'NG', queries=1))
    assert first['found'] == 2 and first['new'] == 2 and first['with_contact'] == 1 and first['error'] is None
    again = run(e.search('med spa', 'Lagos', 'NG', queries=1))
    assert again['found'] == 2 and again['new'] == 0, 'the same accounts are not saved twice'
    assert e.counts() == {'total': 2, 'with_contact': 1, 'manual': 1, 'pushed': 0, 'contacted': 0, 'skipped': 0}
    assert e.list_profiles(contact='manual')['profiles'][0]['handle'] == 'lagos_skin_studio'
    assert e.list_profiles(q='glow')['total'] == 1 and e.list_profiles()['profiles'][0]['handle'] == 'glowaesthetics', 'best first'


def test_the_daily_query_budget_is_respected_and_explained():
    e, _ = engine(tiktok_queries_per_day=2)
    out = run(e.search('med spa', 'Lagos', 'NG', queries=4))
    assert out['queries'] == 2 and 'budget' in out['error'] and e.budget_left() == 0
    again = run(e.search('med spa', 'Lagos', 'NG', queries=1))
    assert again['queries'] == 0 and 'budget' in again['error']
    variants = [r['query'] for r in e.state()['runs']]
    assert len(set(variants)) == 2, 'each query tries a different angle'


def test_it_explains_what_is_missing_instead_of_failing_quietly():
    e, _ = engine(brave_search_api_key='')
    with pytest.raises(tt.TikTokError, match='BRAVE_SEARCH_API_KEY'):
        run(e.search('med spa', 'Lagos'))
    e2, _ = engine()
    with pytest.raises(tt.TikTokError, match='what kind of business'):
        run(e2.search('', 'Lagos'))
    with pytest.raises(tt.TikTokError, match='country'):
        run(e2.search('med spa', 'Lagos', 'ZZ'))
    e3, _ = engine(lambda r: httpx.Response(429))
    out = run(e3.search('med spa', 'Lagos', 'NG', queries=1))
    assert 'credit' in out['error'] and out['found'] == 0


def test_status_and_notes_survive_a_new_search():
    e, _ = engine()
    run(e.search('med spa', 'Lagos', 'NG', queries=1))
    e.set_status('lagos_skin_studio', 'contacted', 'Sent a DM on Friday')
    run(e.search('med spa', 'Lagos', 'NG', queries=1))
    row = e.list_profiles(status='contacted')['profiles'][0]
    assert row['handle'] == 'lagos_skin_studio' and row['note'] == 'Sent a DM on Friday'
    with pytest.raises(tt.TikTokError):
        e.set_status('nobody', 'skip')
    with pytest.raises(tt.TikTokError):
        e.set_status('glowaesthetics', 'bogus')


# ---------------- feeding campaigns ----------------
def test_only_contactable_matching_accounts_go_to_a_campaign_and_only_once():
    e, campaigns = engine()
    run(e.search('med spa', 'Lagos', 'NG', queries=1))
    camp = {'id': 'abc123def456', 'niche': 'Med spa', 'location': 'Lagos', 'country': 'NG'}
    out = e.candidates(camp)
    assert [c['name'] for c in out] == ['Glow Aesthetics'] and out[0]['wa_links'] == ['2348031234567'] and out[0]['source'] == 'tiktok' and out[0]['email'] == 'glow@example.com'
    assert e.candidates(camp) == [], 'handed over once'
    assert e.list_profiles(status='pushed')['profiles'][0]['campaign_id'] == 'abc123def456'
    assert e.candidates({**camp, 'location': 'Abuja'}) == []
    run(e.search('dentists', 'Abuja', 'NG', queries=1))
    assert e.candidates({**camp, 'location': 'Abuja'}) == [], 'a different niche is not mixed in'


def test_a_campaign_with_tiktok_as_a_source_uses_the_engine():
    e, campaigns = engine()
    campaigns.tiktok = e
    camp = run(campaigns.create({**INPUT, 'niche': 'med spa', 'location': 'Lagos', 'sources': ['tiktok']}, start=False))
    found = run(campaigns._social(httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=''))), campaigns.need(camp['id']), 0))
    assert [c['source'] for c in found] == ['tiktok'] and found[0]['name'] == 'Glow Aesthetics'
    assert e.queries_today() == 1


# ---------------- connecting your own account ----------------
def account_with(tmp_path, handler):
    return TikTokAccount(settings(), http=httpx.AsyncClient(transport=httpx.MockTransport(handler)), path=tmp_path / '.tiktok' / 'account.json')


def tiktok_api(request):
    url = str(request.url)
    if 'oauth/token' in url:
        form = parse_qs(request.content.decode())
        if form['grant_type'] == ['authorization_code']:
            assert form['code'] == ['abc'] and form['client_key'] == ['ck'] and form['client_secret'] == ['cs'] and form['redirect_uri'] == ['http://localhost:8001/tiktok/callback']
            return httpx.Response(200, json={'access_token': 'AT1', 'refresh_token': 'RT1', 'expires_in': 86400, 'refresh_expires_in': 31536000, 'scope': 'user.info.basic', 'open_id': 'o1'})
        assert form['refresh_token'] == ['RT1']
        return httpx.Response(200, json={'access_token': 'AT2', 'refresh_token': 'RT2', 'expires_in': 86400, 'refresh_expires_in': 31536000})
    if 'user/info' in url:
        assert request.headers['authorization'] == 'Bearer AT1'
        return httpx.Response(200, json={'data': {'user': {'open_id': 'o1', 'display_name': 'ScaleMatrix', 'avatar_url': 'https://p16.example/a.jpg'}}})
    return httpx.Response(200, json={})


def test_connecting_needs_the_app_keys_and_builds_the_official_login_address():
    keyless = TikTokAccount(settings(tiktok_client_key='', tiktok_client_secret=''), path='/nonexistent/x.json')
    assert keyless.setup()['needs'] == ['TIKTOK_CLIENT_KEY', 'TIKTOK_CLIENT_SECRET']
    assert keyless.setup()['redirect_is_https'] is False, 'the default local address is http: TikTok web login will refuse it'
    tunnelled = TikTokAccount(settings(tiktok_redirect_uri='https://my-app.ngrok-free.app/tiktok/callback'), path='/nonexistent/x.json')
    assert tunnelled.setup()['redirect_is_https'] is True
    assert parse_qs(urlparse(tunnelled.auth_url()).query)['redirect_uri'] == ['https://my-app.ngrok-free.app/tiktok/callback']
    with pytest.raises(AccountError, match='TIKTOK_CLIENT_KEY'):
        keyless.auth_url()
    url = TikTokAccount(settings(), path='/nonexistent/x.json').auth_url()
    q = parse_qs(urlparse(url).query)
    assert url.startswith('https://www.tiktok.com/v2/auth/authorize/?') and q['client_key'] == ['ck'] and q['scope'] == ['user.info.basic'] and q['response_type'] == ['code']
    assert q['redirect_uri'] == ['http://localhost:8001/tiktok/callback'] and len(q['state'][0]) > 20


def test_the_login_is_finished_stored_privately_and_never_shown(tmp_path):
    account = account_with(tmp_path, tiktok_api)
    state = parse_qs(urlparse(account.auth_url()).query)['state'][0]
    status = run(account.callback('abc', state))
    assert status['connected'] and status['display_name'] == 'ScaleMatrix' and 'access_token' not in json.dumps(status) and 'RT1' not in json.dumps(status)
    stored = tmp_path / '.tiktok' / 'account.json'
    assert oct(stored.stat().st_mode)[-3:] == '600' and json.loads(stored.read_text())['access_token'] == 'AT1'
    with pytest.raises(AccountError, match='expired'):
        run(account.callback('abc', state))  # the one-time state cannot be reused
    with pytest.raises(AccountError, match='expired'):
        run(account.callback('abc', 'forged'))


def test_the_access_token_is_refreshed_before_it_expires_and_the_login_can_be_removed(tmp_path):
    account = account_with(tmp_path, tiktok_api)
    run(account.callback('abc', parse_qs(urlparse(account.auth_url()).query)['state'][0]))
    assert run(account.access_token()) == 'AT1'
    data = json.loads((tmp_path / '.tiktok' / 'account.json').read_text())
    data['expires_at'] = time.time() + 60  # about to lapse
    (tmp_path / '.tiktok' / 'account.json').write_text(json.dumps(data))
    assert run(account.access_token()) == 'AT2'
    assert json.loads((tmp_path / '.tiktok' / 'account.json').read_text())['refresh_token'] == 'RT2'
    assert run(account.disconnect()) == {'connected': False} and account.status() == {'connected': False}
    with pytest.raises(AccountError, match='not connected'):
        run(account.access_token())


def test_a_refused_login_says_why(tmp_path):
    account = account_with(tmp_path, lambda r: httpx.Response(400, json={'error': 'invalid_grant', 'error_description': 'Authorization code expired'}))
    with pytest.raises(AccountError, match='Authorization code expired'):
        run(account.callback('abc', parse_qs(urlparse(account.auth_url()).query)['state'][0]))


# ---------------- the API ----------------
def test_routes_need_the_dashboard_token_and_the_callback_hands_errors_to_the_dashboard(monkeypatch):
    from fastapi.testclient import TestClient

    from app import main
    monkeypatch.setattr(main.settings, 'dashboard_api_token', 'tok')
    client = TestClient(main.app, follow_redirects=False)
    for method, path in (('get', '/tiktok'), ('post', '/tiktok/search'), ('get', '/tiktok/profiles'), ('put', '/tiktok/profiles/x'), ('post', '/tiktok/connect/start'), ('post', '/tiktok/disconnect')):
        assert getattr(client, method)(path).status_code == 401, path
    headers = {'X-Dashboard-Token': 'tok'}
    assert client.put('/tiktok/profiles/nobody-here', json={'status': 'skip'}, headers=headers).status_code == 404
    denied = client.get('/tiktok/callback?error=access_denied&error_description=You%20cancelled')
    assert denied.status_code in (302, 307) and '?tiktok=error&reason=You%20cancelled' in denied.headers['location']
    assert client.get('/tiktok/callback?code=abc&state=forged').headers['location'].startswith(main.settings.dashboard_url.rstrip('/') + '/?tiktok=error')


# ---------------- Serper.dev ----------------
def serper_response(*hits):
    return httpx.Response(200, json={'organic': [{'title': h['title'], 'link': h['url'], 'snippet': h['snippet'], 'position': i + 1} for i, h in enumerate(hits)]})


def test_serper_search_sends_the_documented_request_and_reads_organic_results():
    seen = {}

    def handler(request):
        seen.update(method=request.method, url=str(request.url), key=request.headers['x-api-key'], body=json.loads(request.content))
        return serper_response(PROFILE_HIT)

    async def go():
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return await tt.serper_search(client, 'sk-1', 'site:tiktok.com/@ med spa Lagos', country='NG')
    out = run(go())
    assert out == [{'url': PROFILE_HIT['url'], 'title': PROFILE_HIT['title'], 'snippet': PROFILE_HIT['snippet']}]
    assert seen['method'] == 'POST' and seen['url'] == 'https://google.serper.dev/search' and seen['key'] == 'sk-1'
    assert seen['body'] == {'q': 'site:tiktok.com/@ med spa Lagos', 'num': 20, 'gl': 'ng'}


def test_serper_refusals_are_explained():
    async def go(response):
        client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: response))
        return await tt.serper_search(client, 'k', 'q')
    for response, text in ((httpx.Response(401, json={}), 'refused'), (httpx.Response(429, json={}), 'used up'),
                           (httpx.Response(400, json={'message': 'Not enough credits'}), 'used up'), (httpx.Response(500, json={}), 'HTTP 500')):
        with pytest.raises(tt.TikTokError, match=text):
            run(go(response))
    assert run(go(httpx.Response(200, json={}))) == []


def test_the_engine_uses_serper_when_its_key_is_set_and_prefers_it_to_brave():
    calls = []

    def handler(request):
        calls.append(request.url.host)
        return serper_response(PROFILE_HIT, MANUAL_HIT) if request.url.host == 'google.serper.dev' else brave_response(PROFILE_HIT)
    e, _ = engine(handler, serper_api_key='sk-1')
    assert e.provider() == ('serper', 'sk-1') and e.state()['provider'] == 'serper'
    out = run(e.search('med spa', 'Lagos', 'NG', queries=1))
    assert out['found'] == 2 and calls == ['google.serper.dev'], 'Serper was used, Brave was not'
    only_brave, _ = engine(handler)
    assert only_brave.provider() == ('brave', 'key') and only_brave.state()['provider'] == 'brave'
    none, _ = engine(handler, brave_search_api_key='')
    assert none.provider() is None and none.ready() is False and none.state()['provider'] is None
