"""Connect your own TikTok account with TikTok's official Login Kit (OAuth for web apps).

This shows the connected account in the dashboard and keeps a refreshable login, so the app can later work with your account (for example posting your demo
videos). It does not search TikTok for clients: TikTok does not offer that to ordinary apps. See tiktok.py for how businesses are found.

You need a Login Kit app on developers.tiktok.com: its client key and secret go in backend/.env, and the redirect address below must be registered on the app.
Tokens are kept in backend/.tiktok/account.json (mode 0600, git-ignored) and are never returned by the API.
"""
import contextlib
import json
import os
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import httpx

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_FILE = ROOT / 'backend/.tiktok/account.json'
AUTHORIZE = 'https://www.tiktok.com/v2/auth/authorize/'
TOKEN = 'https://open.tiktokapis.com/v2/oauth/token/'
REVOKE = 'https://open.tiktokapis.com/v2/oauth/revoke/'
USER_INFO = 'https://open.tiktokapis.com/v2/user/info/'
SCOPE = 'user.info.basic'  # the least that shows who is connected: name and picture


class AccountError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class TikTokAccount:
    def __init__(self, settings, http=None, path=None):
        self.settings, self.http = settings, http
        self.path = Path(path) if path else DEFAULT_FILE
        self._pending = {}  # oauth state -> expiry

    # ---------- setup ----------
    def ready(self):
        return bool(self.settings.tiktok_client_key and self.settings.tiktok_client_secret)

    @property
    def redirect_uri(self):
        return self.settings.tiktok_redirect_uri or 'http://localhost:8001/tiktok/callback'

    def setup(self):
        """What the dashboard shows when the app is not set up yet."""
        return {'redirect_uri': self.redirect_uri, 'redirect_is_https': self.redirect_uri.startswith('https://'), 'scope': SCOPE, 'console': 'https://developers.tiktok.com/apps',
                'needs': [k for k, v in (('TIKTOK_CLIENT_KEY', self.settings.tiktok_client_key), ('TIKTOK_CLIENT_SECRET', self.settings.tiktok_client_secret)) if not v]}

    # ---------- storage ----------
    def _read(self):
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return None

    def _write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.path.with_suffix('.tmp')
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as handle:
            json.dump(data, handle)
        os.replace(tmp, self.path)

    @contextlib.asynccontextmanager
    async def _client(self):
        if self.http:  # one that was handed in is shared, so it is not closed here
            yield self.http
        else:
            async with httpx.AsyncClient(timeout=30) as client:
                yield client

    # ---------- connecting ----------
    def auth_url(self):
        if not self.ready():
            raise AccountError('Add your TikTok app key and secret to backend/.env first (TIKTOK_CLIENT_KEY and TIKTOK_CLIENT_SECRET).', 503)
        now = time.time()
        self._pending = {k: v for k, v in self._pending.items() if v > now}
        state = secrets.token_urlsafe(24)
        self._pending[state] = now + 600
        return AUTHORIZE + '?' + urlencode({'client_key': self.settings.tiktok_client_key, 'scope': SCOPE, 'response_type': 'code', 'redirect_uri': self.redirect_uri, 'state': state})

    async def _token(self, client, data):
        response = await client.post(TOKEN, data={'client_key': self.settings.tiktok_client_key, 'client_secret': self.settings.tiktok_client_secret, **data},
                                     headers={'Content-Type': 'application/x-www-form-urlencoded', 'Cache-Control': 'no-cache'})
        body = response.json() if response.content else {}
        if response.status_code != 200 or body.get('error') or not body.get('access_token'):
            raise AccountError(f"TikTok did not accept the login: {body.get('error_description') or body.get('error') or response.status_code}.", 502)
        return body

    async def _profile(self, client, access_token):
        response = await client.get(USER_INFO, params={'fields': 'open_id,display_name,avatar_url'}, headers={'Authorization': f'Bearer {access_token}'})
        user = ((response.json() or {}).get('data') or {}).get('user') or {} if response.status_code == 200 else {}
        return {'open_id': user.get('open_id', ''), 'display_name': user.get('display_name', ''), 'avatar_url': user.get('avatar_url', '')}

    @staticmethod
    def _store(token, profile):
        now = time.time()
        return {**profile, 'access_token': token['access_token'], 'refresh_token': token.get('refresh_token', ''), 'scope': token.get('scope', SCOPE),
                'expires_at': now + int(token.get('expires_in', 86400)), 'refresh_expires_at': now + int(token.get('refresh_expires_in', 365 * 86400)),
                'connected_at': datetime.now(timezone.utc).isoformat()}

    async def callback(self, code, state):
        """Finishes the login TikTok sent the browser back from. The one-time `state` stands in for the dashboard token, which a browser redirect cannot carry."""
        if not state or self._pending.pop(state, 0) < time.time():
            raise AccountError('That sign-in link expired. Start the connection again.', 400)
        async with self._client() as client:
            token = await self._token(client, {'code': code, 'grant_type': 'authorization_code', 'redirect_uri': self.redirect_uri})
            profile = await self._profile(client, token['access_token'])
        self._write(self._store(token, profile))
        return self.status()

    # ---------- using it ----------
    def status(self):
        """What the dashboard may see: who is connected and when it expires. Never the tokens."""
        data = self._read()
        if not data:
            return {'connected': False}
        return {'connected': True, 'display_name': data.get('display_name', ''), 'avatar_url': data.get('avatar_url', ''), 'open_id': data.get('open_id', ''),
                'connected_at': data.get('connected_at'), 'login_expires_at': data.get('refresh_expires_at'), 'scope': data.get('scope', SCOPE)}

    async def access_token(self):
        """A working access token, refreshed first when it is about to expire (they last a day; the refresh token lasts a year)."""
        data = self._read()
        if not data:
            raise AccountError('TikTok is not connected.', 409)
        if data['expires_at'] - time.time() > 300:
            return data['access_token']
        if not data.get('refresh_token') or data.get('refresh_expires_at', 0) < time.time():
            raise AccountError('The TikTok login expired. Connect it again.', 401)
        async with self._client() as client:
            token = await self._token(client, {'grant_type': 'refresh_token', 'refresh_token': data['refresh_token']})
        self._write({**data, **self._store(token, {k: data.get(k, '') for k in ('open_id', 'display_name', 'avatar_url')}), 'connected_at': data.get('connected_at')})
        return token['access_token']

    async def refresh_profile(self):
        token = await self.access_token()
        async with self._client() as client:
            profile = await self._profile(client, token)
        data = self._read() or {}
        if profile['open_id']:
            self._write({**data, **profile})
        return self.status()

    async def disconnect(self):
        data = self._read()
        if data:
            try:
                async with self._client() as client:
                    await client.post(REVOKE, data={'client_key': self.settings.tiktok_client_key, 'client_secret': self.settings.tiktok_client_secret, 'token': data.get('access_token', '')},
                                      headers={'Content-Type': 'application/x-www-form-urlencoded'})
            except httpx.HTTPError:
                pass  # forgetting it here is what matters; TikTok will also let the token lapse
        try:
            self.path.unlink()
        except OSError:
            pass
        return {'connected': False}
