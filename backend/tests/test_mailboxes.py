import asyncio
import base64
import json
import os
import stat
from types import SimpleNamespace

import httpx
import pytest

from app.services.mailboxes import MailError, Mailboxes, build_message


def settings(**kw):
    base = dict(google_oauth_client_id='cid', google_oauth_client_secret='sec', google_oauth_redirect_uri='http://localhost:8001/mail/google/callback')
    return SimpleNamespace(**{**base, **kw})


def id_token(email):
    body = base64.urlsafe_b64encode(json.dumps({'email': email, 'email_verified': True}).encode()).decode().rstrip('=')
    return f'x.{body}.y'


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def run(coro):
    return asyncio.run(coro)


def test_build_message_rejects_bad_and_injected_addresses():
    with pytest.raises(MailError):
        build_message('me@x.com', 'a@b.com\nBcc: evil@x.com', 's', 'b')
    msg = build_message('me@x.com', 'a@b.com', 'Hi\r\nBcc: evil@x.com', 'body', 'Steve "S"\n')
    assert 'Bcc' not in msg and msg['Subject'] == 'Hi Bcc: evil@x.com'


def test_google_url_needs_config_and_callback_state_is_single_use(tmp_path):
    with pytest.raises(MailError):
        Mailboxes(settings(google_oauth_client_id=''), tmp_path / 'm.json').google_auth_url()

    def handler(request):
        return httpx.Response(200, json={'access_token': 'a', 'refresh_token': 'r1', 'scope': 'openid email https://www.googleapis.com/auth/gmail.send', 'id_token': id_token('one@gmail.com')})

    async def go():
        m = Mailboxes(settings(), tmp_path / 'm.json', client(handler))
        url = m.google_auth_url()
        assert 'access_type=offline' in url and 'gmail.send' in url
        state = next(iter(m._pending))
        box = await m.google_callback('code', state)
        assert box['email'] == 'one@gmail.com' and 'refresh_token' not in box
        with pytest.raises(MailError):
            await m.google_callback('code', state)  # replayed state
        with pytest.raises(MailError):
            await m.google_callback('code', 'forged')
    run(go())
    mode = stat.S_IMODE(os.stat(tmp_path / 'm.json').st_mode)
    assert mode == 0o600


def test_denied_send_scope_is_rejected(tmp_path):
    def handler(request):
        return httpx.Response(200, json={'access_token': 'a', 'refresh_token': 'r', 'scope': 'openid email', 'id_token': id_token('a@gmail.com')})

    async def go():
        m = Mailboxes(settings(), tmp_path / 'm.json', client(handler))
        m.google_auth_url()
        with pytest.raises(MailError):
            await m.google_callback('c', next(iter(m._pending)))
    run(go())


def test_gmail_send_rotates_and_enforces_cap(tmp_path):
    sent = []

    def handler(request):
        if 'oauth2' in str(request.url):
            return httpx.Response(200, json={'access_token': 'tok'})
        sent.append(json.loads(request.content)['raw'])
        return httpx.Response(200, json={'id': 'm1'})

    async def go():
        m = Mailboxes(settings(), tmp_path / 'm.json', client(handler))
        for email, token in (('a@gmail.com', 'ra'), ('b@gmail.com', 'rb')):
            m._save({'id': email[0], 'provider': 'gmail', 'email': email, 'refresh_token': token, 'daily_cap': 2, 'enabled': True, 'status': 'connected', 'connected_at': email})
        used = [(await m.send('x@y.com', 'Hello', 'Body'))['mailbox']['email'] for _ in range(4)]
        assert sorted(used) == ['a@gmail.com', 'a@gmail.com', 'b@gmail.com', 'b@gmail.com']
        with pytest.raises(MailError) as e:
            await m.send('x@y.com', 'Hello', 'Body')
        assert e.value.status == 429
        with pytest.raises(MailError):
            await m.send('x@y.com', 'Hello', 'Body', box_id='a')  # a specific mailbox over its cap
        raw = base64.urlsafe_b64decode(sent[0]).decode()
        assert 'Subject: Hello' in raw and 'To: x@y.com' in raw
        m.update('a', {'enabled': False})
        assert [b['enabled'] for b in m.list()] == [False, True]
    run(go())


def test_revoked_gmail_marks_needs_reconnect(tmp_path):
    def handler(request):
        return httpx.Response(400, json={'error': 'invalid_grant'})

    async def go():
        m = Mailboxes(settings(), tmp_path / 'm.json', client(handler))
        m._save({'id': 'a', 'provider': 'gmail', 'email': 'a@gmail.com', 'refresh_token': 'r', 'status': 'connected'})
        with pytest.raises(MailError):
            await m.send('x@y.com', 's', 'b', 'a')
        assert m.list()[0]['status'] == 'needs_reconnect'
        with pytest.raises(MailError):
            await m.send('x@y.com', 's', 'b')  # nothing usable left
    run(go())


def test_zoho_login_is_verified_before_saving(tmp_path, monkeypatch):
    m = Mailboxes(settings(), tmp_path / 'm.json')
    monkeypatch.setattr(Mailboxes, '_smtp_login', staticmethod(lambda box: (_ for _ in ()).throw(MailError('bad', 401))))
    with pytest.raises(MailError):
        run(m.add_zoho('hi@scalematrixai.com', 'pw', 'com'))
    assert m.list() == []
    monkeypatch.setattr(Mailboxes, '_smtp_login', staticmethod(lambda box: None))
    box = run(m.add_zoho('Hi@ScaleMatrixAI.com', 'pw', 'eu'))
    assert box['email'] == 'hi@scalematrixai.com' and 'password' not in box
    assert json.loads((tmp_path / 'm.json').read_text())[box['id']]['smtp_host'] == 'smtp.zoho.eu'
    with pytest.raises(MailError):
        run(m.add_zoho('not-an-email', 'pw'))


def test_zoho_oauth_connect_and_send(tmp_path):
    calls = []

    def handler(request):
        url = str(request.url)
        calls.append(url)
        if url.endswith('/oauth/v2/token') and b'authorization_code' in request.content:
            return httpx.Response(200, json={'access_token': 'a', 'refresh_token': 'zr'})
        if url.endswith('/oauth/v2/token'):
            return httpx.Response(200, json={'access_token': 'fresh'})
        if url.endswith('/api/accounts'):
            assert request.headers['authorization'] == 'Zoho-oauthtoken a'
            return httpx.Response(200, json={'data': [{'accountId': 42, 'primaryEmailAddress': 'Hi@ScaleMatrixAI.com'}]})
        assert url == 'https://mail.zoho.eu/api/accounts/42/messages' and request.headers['authorization'] == 'Zoho-oauthtoken fresh'
        body = json.loads(request.content)
        assert body['fromAddress'] == 'hi@scalematrixai.com' and body['toAddress'] == 'x@y.com' and body['content'] == 'Body'
        return httpx.Response(200, json={'data': {'messageId': '1'}})

    async def go():
        m = Mailboxes(settings(zoho_client_id='zc', zoho_client_secret='zs', zoho_redirect_uri=''), tmp_path / 'm.json', client(handler))
        url = m.zoho_auth_url('eu')
        assert url.startswith('https://accounts.zoho.eu/oauth/v2/auth?') and 'access_type=offline' in url
        state = next(iter(m._pending))
        with pytest.raises(MailError):
            m.google_auth_url(); await m.google_callback('c', state)  # a Zoho state can't complete a Gmail flow
        state = m.zoho_auth_url('eu') and list(m._pending)[-1]
        box = await m.zoho_callback('code', state)
        assert box['email'] == 'hi@scalematrixai.com' and 'refresh_token' not in box
        assert (await m.send('x@y.com', 'Hello', 'Body'))['mailbox']['sent_today'] == 1
        with pytest.raises(MailError):
            await m.zoho_callback('code', state)
    run(go())
    with pytest.raises(MailError):
        Mailboxes(settings(zoho_client_id='', zoho_client_secret=''), tmp_path / 'n.json').zoho_auth_url()
