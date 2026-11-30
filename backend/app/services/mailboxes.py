"""Connected sending mailboxes: any number of Gmail accounts (Google OAuth) and Zoho Mail accounts (SMTP + app password).

Secrets (Google refresh tokens, Zoho app passwords) live only in backend/.mail/mailboxes.json, created with mode 0600 and
git-ignored. They are never returned by the API; the dashboard only sees the address, provider, status and send counts.

Gmail uses the narrow `gmail.send` scope, so the app can send but never read the inbox.
"""
import asyncio
import email as email_lib
import email.utils
import imaplib
import json
import os
import re
import secrets
import smtplib
import ssl
import time
from datetime import date, datetime, timezone
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from urllib.parse import urlencode

import httpx

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_FILE = ROOT / 'backend/.mail/mailboxes.json'
GOOGLE_AUTH = 'https://accounts.google.com/o/oauth2/v2/auth'
GOOGLE_TOKEN = 'https://oauth2.googleapis.com/token'
GMAIL_SEND = 'https://gmail.googleapis.com/gmail/v1/users/me/messages/send'
# gmail.metadata lets the app see who wrote in a thread we started (headers only, never message bodies) so replies can be tracked.
SCOPES = 'openid email https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/gmail.metadata'
GMAIL_THREAD = 'https://gmail.googleapis.com/gmail/v1/users/me/threads/'
READ_SCOPES = ('gmail.metadata', 'gmail.readonly', 'gmail.modify')
# Zoho accounts live in one data centre; the SMTP host must match where the account was created.
ZOHO_HOSTS = {'com': 'smtp.zoho.com', 'eu': 'smtp.zoho.eu', 'in': 'smtp.zoho.in', 'au': 'smtp.zoho.com.au', 'jp': 'smtp.zoho.jp'}
ZOHO_DC = {'com': 'com', 'eu': 'eu', 'in': 'in', 'au': 'com.au', 'jp': 'jp'}
ZOHO_SCOPES = 'ZohoMail.messages.CREATE,ZohoMail.accounts.READ'
# New mailboxes start at 20 sends per account per day; change a mailbox's cap on the Mailboxes page.
DEFAULT_CAP = 20
EMAIL = re.compile(r'^[^@\s<>",;]+@[^@\s<>",;]+\.[^@\s<>",;]+$')

from .reply_kind import classify_reply


class MailError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def valid_email(value):
    return bool(value and EMAIL.match(value.strip()) and '\n' not in value and '\r' not in value)


def build_message(sender, to, subject, body, from_name='', reply_to='', html='', in_reply_to='', references=''):
    for label, value in (('sender', sender), ('recipient', to)):
        if not valid_email(value):
            raise MailError(f'Invalid {label} address.', 422)
    if reply_to and not valid_email(reply_to):
        raise MailError('Invalid reply-to address.', 422)
    msg = EmailMessage()
    # EmailMessage rejects header injection (newlines) itself; strip them from free text so it fails softly instead.
    msg['From'] = f'{from_name.replace(chr(10), " ").replace(chr(13), " ").replace(chr(34), "")} <{sender}>' if from_name else sender
    msg['To'] = to.strip()
    msg['Subject'] = ' '.join(subject.split())
    msg['Date'] = formatdate(localtime=True)
    msg['Message-ID'] = make_msgid(domain=sender.split('@')[1])
    if reply_to:
        msg['Reply-To'] = reply_to
    for header, value in (('In-Reply-To', in_reply_to), ('References', references)):
        if value:
            msg[header] = ' '.join(str(value).split())
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype='html')
    return msg


class Mailboxes:
    def __init__(self, settings, path=DEFAULT_FILE, http=None):
        self.settings = settings
        self.path = Path(path)
        self.http = http  # injectable httpx.AsyncClient for tests
        self._lock = asyncio.Lock()
        self._pending = {}  # oauth state -> (expiry, provider, zoho region)

    # ---- storage ----
    def _read(self):
        try:
            return json.loads(self.path.read_text())
        except (FileNotFoundError, ValueError):
            return {}

    def _write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix('.tmp')
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as handle:
            json.dump(data, handle, indent=2)
        os.replace(tmp, self.path)

    @staticmethod
    def public(box):
        today = date.today().isoformat()
        return {
            'id': box['id'], 'provider': box['provider'], 'email': box['email'], 'label': box.get('label', ''), 'from_name': box.get('from_name', ''),
            'daily_cap': box.get('daily_cap', DEFAULT_CAP), 'sent_today': box.get('sent_today', 0) if box.get('sent_date') == today else 0,
            'sent_total': box.get('sent_total', 0), 'enabled': box.get('enabled', True), 'status': box.get('status', 'connected'),
            'last_error': box.get('last_error', ''), 'last_sent_at': box.get('last_sent_at'), 'connected_at': box.get('connected_at'),
            'reply_tracking': Mailboxes.can_read(box), 'reply_tracking_error': box.get('imap_error', ''),
        }

    @staticmethod
    def can_read(box):
        """Whether replies to our emails can be seen: Gmail needs the metadata permission, Zoho SMTP accounts use IMAP with the same app password."""
        if box['provider'] == 'gmail':
            return bool(box.get('can_read'))
        return box.get('auth') != 'oauth' and bool(box.get('password')) and box.get('imap_ok', True)

    def list(self):
        return sorted((self.public(b) for b in self._read().values()), key=lambda b: b['connected_at'] or '')

    def get(self, box_id):
        box = self._read().get(box_id)
        if not box:
            raise MailError('Mailbox not found.', 404)
        return box

    def _save(self, box):
        data = self._read()
        data[box['id']] = box
        self._write(data)

    def update(self, box_id, changes):
        box = self.get(box_id)
        for key in ('label', 'from_name', 'daily_cap', 'enabled'):
            if key in changes and changes[key] is not None:
                box[key] = changes[key]
        self._save(box)
        return self.public(box)

    def remove(self, box_id):
        data = self._read()
        if box_id not in data:
            raise MailError('Mailbox not found.', 404)
        del data[box_id]
        self._write(data)

    # ---- Google OAuth ----
    @property
    def google_ready(self):
        return bool(self.settings.google_oauth_client_id and self.settings.google_oauth_client_secret)

    @property
    def redirect_uri(self):
        return self.settings.google_oauth_redirect_uri or 'http://localhost:8001/mail/google/callback'

    def google_auth_url(self):
        if not self.google_ready:
            raise MailError('Set GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET in backend/.env first (see the setup steps on the Mailboxes page).', 503)
        now = time.time()
        self._pending = {s: v for s, v in self._pending.items() if v[0] > now}
        state = secrets.token_urlsafe(24)
        self._pending[state] = (now + 600, 'gmail', '')
        query = urlencode({
            'client_id': self.settings.google_oauth_client_id, 'redirect_uri': self.redirect_uri, 'response_type': 'code', 'scope': SCOPES,
            # offline + consent guarantees a refresh token even when this Google account was connected before.
            'access_type': 'offline', 'prompt': 'consent select_account', 'state': state, 'include_granted_scopes': 'true',
        })
        return f'{GOOGLE_AUTH}?{query}'

    async def _post(self, url, **kwargs):
        if self.http:
            return await self.http.post(url, **kwargs)
        async with httpx.AsyncClient(timeout=30) as client:
            return await client.post(url, **kwargs)

    async def google_callback(self, code, state):
        pending = self._pending.pop(state, None) if state else None
        if not pending or pending[0] < time.time() or pending[1] != 'gmail':
            raise MailError('This connection link expired or was not started here. Press "Connect Gmail" again.', 400)
        response = await self._post(GOOGLE_TOKEN, data={
            'code': code, 'client_id': self.settings.google_oauth_client_id, 'client_secret': self.settings.google_oauth_client_secret,
            'redirect_uri': self.redirect_uri, 'grant_type': 'authorization_code'})
        tokens = response.json() if response.content else {}
        if response.is_error or 'access_token' not in tokens:
            raise MailError(f"Google refused the sign-in: {tokens.get('error_description') or tokens.get('error') or response.status_code}")
        if 'https://www.googleapis.com/auth/gmail.send' not in tokens.get('scope', ''):
            raise MailError('Gmail send permission was not granted. Connect again and tick the "Send email" box.')
        email = self._id_token_email(tokens.get('id_token', ''))
        if not email:
            raise MailError('Could not read the Google account email.')
        existing = next((b for b in self._read().values() if b['provider'] == 'gmail' and b['email'] == email), None)
        refresh = tokens.get('refresh_token') or (existing or {}).get('refresh_token')
        if not refresh:
            raise MailError('Google did not return a refresh token. Remove this app at myaccount.google.com/permissions and connect again.')
        box = existing or {'id': secrets.token_hex(6), 'provider': 'gmail', 'email': email, 'daily_cap': DEFAULT_CAP, 'enabled': True, 'sent_total': 0}
        box.update(refresh_token=refresh, status='connected', last_error='', connected_at=box.get('connected_at') or _now(),
                   can_read=any(scope in tokens.get('scope', '') for scope in READ_SCOPES))
        self._save(box)
        return self.public(box)

    @staticmethod
    def _id_token_email(id_token):
        # Received directly from Google's token endpoint over TLS in exchange for our own client secret, so decoding without a
        # signature check is safe here; it is never used for anything but reading the address being connected.
        try:
            import base64
            payload = id_token.split('.')[1]
            claims = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
            return claims['email'] if claims.get('email_verified', True) else ''
        except (IndexError, ValueError, KeyError):
            return ''

    async def _access_token(self, box):
        response = await self._post(GOOGLE_TOKEN, data={
            'client_id': self.settings.google_oauth_client_id, 'client_secret': self.settings.google_oauth_client_secret,
            'refresh_token': box['refresh_token'], 'grant_type': 'refresh_token'})
        data = response.json() if response.content else {}
        if response.is_error or 'access_token' not in data:
            if data.get('error') == 'invalid_grant':
                raise MailError('Google access was revoked or expired. Reconnect this Gmail account.', 401)
            raise MailError(f"Could not get a Google access token: {data.get('error_description') or response.status_code}", 502)
        return data['access_token']

    # ---- Zoho OAuth (Zoho Mail API; works when SMTP is blocked, e.g. on the free plan) ----
    @property
    def zoho_ready(self):
        return bool(self.settings.zoho_client_id and self.settings.zoho_client_secret)

    @property
    def zoho_redirect_uri(self):
        return self.settings.zoho_redirect_uri or 'http://localhost:8001/mail/zoho/callback'

    def zoho_auth_url(self, region='com'):
        if not self.zoho_ready:
            raise MailError('Set ZOHO_CLIENT_ID and ZOHO_CLIENT_SECRET in backend/.env first (see the setup steps on the Mailboxes page).', 503)
        if region not in ZOHO_DC:
            raise MailError('Unknown Zoho region.', 422)
        now = time.time()
        self._pending = {s: v for s, v in self._pending.items() if v[0] > now}
        state = secrets.token_urlsafe(24)
        self._pending[state] = (now + 600, 'zoho', region)
        query = urlencode({'scope': ZOHO_SCOPES, 'client_id': self.settings.zoho_client_id, 'response_type': 'code', 'access_type': 'offline',
                           'redirect_uri': self.zoho_redirect_uri, 'prompt': 'consent', 'state': state})
        return f'https://accounts.zoho.{ZOHO_DC[region]}/oauth/v2/auth?{query}'

    async def zoho_callback(self, code, state):
        pending = self._pending.pop(state, None) if state else None
        if not pending or pending[0] < time.time() or pending[1] != 'zoho':
            raise MailError('This connection link expired or was not started here. Press "Connect Zoho" again.', 400)
        region = pending[2]
        dc = ZOHO_DC[region]
        response = await self._post(f'https://accounts.zoho.{dc}/oauth/v2/token', data={
            'code': code, 'client_id': self.settings.zoho_client_id, 'client_secret': self.settings.zoho_client_secret,
            'redirect_uri': self.zoho_redirect_uri, 'grant_type': 'authorization_code'})
        tokens = response.json() if response.content else {}
        if response.is_error or 'access_token' not in tokens:
            raise MailError(f"Zoho refused the sign-in: {tokens.get('error_description') or tokens.get('error') or response.status_code}")
        info = await self._get(f'https://mail.zoho.{dc}/api/accounts', headers={'Authorization': f"Zoho-oauthtoken {tokens['access_token']}"})
        accounts = (info.json().get('data') if info.content and not info.is_error else None) or []
        if not accounts:
            raise MailError('Zoho Mail did not list a mailbox for this login. Check the region and that the account has Zoho Mail.')
        account = accounts[0]
        email = (account.get('primaryEmailAddress') or account.get('mailboxAddress') or '').lower()
        if not valid_email(email) or not account.get('accountId'):
            raise MailError('Could not read the Zoho mailbox address.')
        existing = next((b for b in self._read().values() if b['provider'] == 'zoho' and b['email'] == email), None)
        refresh = tokens.get('refresh_token') or (existing or {}).get('refresh_token')
        if not refresh:
            raise MailError('Zoho did not return a refresh token. Revoke the app in Zoho Accounts > Security > Connected Apps and connect again.')
        box = existing or {'id': secrets.token_hex(6), 'provider': 'zoho', 'email': email, 'daily_cap': DEFAULT_CAP, 'enabled': True, 'sent_total': 0}
        box.pop('password', None)
        box.update(auth='oauth', region=region, account_id=str(account['accountId']), refresh_token=refresh, status='connected', last_error='',
                   connected_at=box.get('connected_at') or _now())
        self._save(box)
        return self.public(box)

    async def _zoho_access_token(self, box):
        response = await self._post(f"https://accounts.zoho.{ZOHO_DC[box['region']]}/oauth/v2/token", data={
            'refresh_token': box['refresh_token'], 'client_id': self.settings.zoho_client_id, 'client_secret': self.settings.zoho_client_secret,
            'grant_type': 'refresh_token'})
        data = response.json() if response.content else {}
        if response.is_error or 'access_token' not in data:
            if data.get('error') in ('invalid_code', 'invalid_client', 'invalid_grant'):
                raise MailError('Zoho access was revoked or expired. Reconnect this Zoho account.', 401)
            raise MailError(f"Could not get a Zoho access token: {data.get('error') or response.status_code}", 502)
        return data['access_token']

    async def _get(self, url, **kwargs):
        if self.http:
            return await self.http.get(url, **kwargs)
        async with httpx.AsyncClient(timeout=30) as client:
            return await client.get(url, **kwargs)

    # ---- Zoho (SMTP + app-specific password) ----
    async def add_zoho(self, email, app_password, region='com', label='', from_name=''):
        if not valid_email(email):
            raise MailError('Enter the full Zoho email address, e.g. hello@yourdomain.com.', 422)
        if region not in ZOHO_HOSTS:
            raise MailError('Unknown Zoho region.', 422)
        box = {'id': secrets.token_hex(6), 'provider': 'zoho', 'email': email.strip().lower(), 'smtp_host': ZOHO_HOSTS[region], 'region': region,
               'auth': 'smtp', 'password': app_password, 'label': label, 'from_name': from_name, 'daily_cap': DEFAULT_CAP, 'enabled': True, 'sent_total': 0,
               'status': 'connected', 'last_error': '', 'connected_at': _now()}
        await asyncio.to_thread(self._smtp_login, box)  # proves the credentials before saving anything
        existing = next((b for b in self._read().values() if b['provider'] == 'zoho' and b['email'] == box['email']), None)
        if existing:
            box['id'], box['sent_total'], box['sent_date'], box['sent_today'] = existing['id'], existing.get('sent_total', 0), existing.get('sent_date'), existing.get('sent_today', 0)
        self._save(box)
        return self.public(box)

    @staticmethod
    def _smtp_login(box):
        try:
            with smtplib.SMTP_SSL(box['smtp_host'], 465, timeout=20, context=ssl.create_default_context()) as smtp:
                smtp.login(box['email'], box['password'])
        except smtplib.SMTPAuthenticationError as exc:
            raise MailError('Zoho rejected the login. Use an app-specific password (Zoho Accounts > Security > App Passwords) and check that SMTP/IMAP access is enabled for this account and that the region is right.', 401) from exc
        except (smtplib.SMTPException, OSError) as exc:
            raise MailError(f'Could not reach {box["smtp_host"]}: {exc}', 502) from exc

    @staticmethod
    def _smtp_send(box, msg):
        try:
            with smtplib.SMTP_SSL(box['smtp_host'], 465, timeout=30, context=ssl.create_default_context()) as smtp:
                smtp.login(box['email'], box['password'])
                smtp.send_message(msg)
        except smtplib.SMTPAuthenticationError as exc:
            raise MailError('Zoho rejected the saved login. Reconnect this mailbox with a fresh app password.', 401) from exc
        except smtplib.SMTPRecipientsRefused as exc:
            raise MailError('The recipient address was refused by the mail server.', 422) from exc
        except (smtplib.SMTPException, OSError) as exc:
            raise MailError(f'Zoho could not send the email: {exc}', 502) from exc

    # ---- sending ----
    def pick(self, box_id=None):
        """A specific mailbox, or the enabled one with the most room left today (spreads load across accounts)."""
        if box_id:
            return self.get(box_id)
        today = date.today().isoformat()
        room = [(b.get('daily_cap', DEFAULT_CAP) - (b.get('sent_today', 0) if b.get('sent_date') == today else 0), b)
                for b in self._read().values() if b.get('enabled', True) and b.get('status') == 'connected']
        room = [r for r in room if r[0] > 0]
        if not room:
            raise MailError('No connected mailbox has sending room left today.', 429)
        return max(room, key=lambda r: r[0])[1]

    async def send(self, to, subject, body, box_id=None, reply_to='', html='', in_reply_to='', references='', thread_id=''):
        async with self._lock:  # one send at a time keeps the daily counters accurate
            box = self.pick(box_id)
            today = date.today().isoformat()
            used = box.get('sent_today', 0) if box.get('sent_date') == today else 0
            if not box.get('enabled', True):
                raise MailError('That mailbox is switched off.', 409)
            if used >= box.get('daily_cap', DEFAULT_CAP):
                raise MailError(f'{box["email"]} reached its daily cap of {box.get("daily_cap", DEFAULT_CAP)}.', 429)
            msg = build_message(box['email'], to, subject, body, box.get('from_name', ''), reply_to, html, in_reply_to, references)
            wanted_thread = thread_id if box['provider'] == 'gmail' else ''
            thread_id = ''
            try:
                if box['provider'] == 'gmail':
                    token = await self._access_token(box)
                    import base64
                    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
                    response = await self._post(GMAIL_SEND, headers={'Authorization': f'Bearer {token}'}, json={'raw': raw, **({'threadId': wanted_thread} if wanted_thread else {})})
                    if response.is_error:
                        detail = (response.json().get('error', {}) if response.content else {}).get('message', response.status_code)
                        raise MailError(f'Gmail could not send the email: {detail}', 502 if response.status_code >= 500 else 400)
                    thread_id = (response.json() or {}).get('threadId', '')
                elif box.get('auth') == 'oauth':
                    token = await self._zoho_access_token(box)
                    response = await self._post(
                        f"https://mail.zoho.{ZOHO_DC[box['region']]}/api/accounts/{box['account_id']}/messages",
                        headers={'Authorization': f'Zoho-oauthtoken {token}'},
                        json={'fromAddress': box['email'], 'toAddress': to.strip(), 'subject': msg['Subject'], 'content': body, 'mailFormat': 'plaintext'})
                    if response.is_error:
                        detail = ((response.json().get('data') or {}).get('errorCode') or (response.json().get('status') or {}).get('description')) if response.content else response.status_code
                        raise MailError(f'Zoho could not send the email: {detail}', 502 if response.status_code >= 500 else 400)
                else:
                    await asyncio.to_thread(self._smtp_send, box, msg)
            except MailError as exc:
                box['last_error'] = str(exc)
                if exc.status == 401:
                    box['status'] = 'needs_reconnect'
                self._save(box)
                raise
            box.update(sent_date=today, sent_today=used + 1, sent_total=box.get('sent_total', 0) + 1, last_sent_at=_now(), last_error='', status='connected')
            self._save(box)
            return {'mailbox': self.public(box), 'message_id': msg['Message-ID'], 'thread_id': thread_id, 'mailbox_id': box['id']}

    # ---- replies (headers only; nothing in an inbox is ever stored except who replied, when, and a short snippet) ----
    async def find_replies(self, box_id, pending):
        """pending: [{'id', 'message_id', 'thread_id', 'to'}]. Returns {id: {'kind': 'reply'|'auto'|'bounce', 'from', 'at', 'snippet'}} for those that got an answer."""
        box = self.get(box_id)
        if not box or not self.can_read(box) or not pending or box.get('status') != 'connected':
            return {}
        if box['provider'] == 'gmail':
            return await self._gmail_replies(box, pending)
        try:
            found = await asyncio.to_thread(self._imap_replies, box, pending)
        except MailError as exc:
            box.update(imap_ok=False, imap_error=str(exc))
            self._save(box)
            return {}
        if not box.get('imap_ok', True):
            box.update(imap_ok=True, imap_error='')
            self._save(box)
        return found

    async def probe_imap(self):
        """Checks that each Zoho app-password mailbox lets us read its inbox over IMAP, so the dashboard never claims reply tracking that does not work."""
        for box in list(self._read().values()):
            if box['provider'] != 'zoho' or box.get('auth') == 'oauth' or not box.get('password'):
                continue
            try:
                await asyncio.to_thread(self._imap_replies, box, [])
                ok, error = True, ''
            except MailError as exc:
                ok, error = False, str(exc)
            if box.get('imap_ok', True) != ok or box.get('imap_error', '') != error:
                box.update(imap_ok=ok, imap_error=error)
                self._save(box)

    AUTO_SUBJECT = re.compile(r'^\s*(automatic reply|auto(matic)?[- ]?reply|auto:|out of office|autosvar|abwesenheit)', re.I)

    @staticmethod
    def _classify(sender, auto, extra=None):
        """bounce | auto | reply from headers. `extra` carries Precedence / X-Autoreply / Subject when the caller fetched them."""
        low = sender.lower()
        if 'mailer-daemon' in low or 'postmaster' in low:
            return 'bounce'
        extra = {k.lower(): str(v) for k, v in (extra or {}).items()}
        if auto and auto.lower() != 'no':
            return 'auto'
        if extra.get('precedence', '').lower() in ('bulk', 'auto_reply', 'junk', 'list') or any(k in extra for k in ('x-autoreply', 'x-autorespond', 'x-auto-response-suppress')):
            return 'auto'
        if Mailboxes.AUTO_SUBJECT.search(extra.get('subject', '')):
            return 'auto'
        return 'reply'

    @staticmethod
    def _refine(kind, text):
        """A message with ordinary headers can still be a canned or bot answer: judge the wording too."""
        if kind == 'reply' and classify_reply(text)[0] == 'auto':
            return 'auto'
        return kind

    async def _gmail_replies(self, box, pending):
        token = await self._access_token(box)
        found = {}
        for item in pending:
            if not item.get('thread_id'):
                continue
            response = await self._get(GMAIL_THREAD + item['thread_id'], headers={'Authorization': f'Bearer {token}'},
                                       params={'format': 'metadata', 'metadataHeaders': ['From', 'Auto-Submitted', 'Date', 'Precedence', 'X-Autoreply', 'X-Autorespond', 'X-Auto-Response-Suppress', 'Subject']})
            if response.status_code in (401, 403):
                box['can_read'] = False
                self._save(box)
                raise MailError('Reconnect this Gmail account to allow reply tracking.', 403)
            if response.is_error:
                continue
            for message in (response.json() or {}).get('messages', []):
                headers = {h['name'].lower(): h['value'] for h in message.get('payload', {}).get('headers', [])}
                sender = headers.get('from', '')
                if box['email'].lower() in sender.lower():
                    continue
                snippet = (message.get('snippet') or '')[:200]
                kind = self._refine(self._classify(sender, headers.get('auto-submitted', ''), headers), snippet)
                hit = {'kind': kind, 'from': sender[:120], 'at': datetime.fromtimestamp(int(message.get('internalDate', 0)) / 1000, timezone.utc).isoformat(), 'snippet': snippet}
                # A person's answer beats an out-of-office that arrived first; a bounce beats nothing.
                if item['id'] not in found or (kind == 'reply' and found[item['id']]['kind'] != 'reply'):
                    found[item['id']] = hit
        return found

    @staticmethod
    def _imap_replies(box, pending):
        host = box['smtp_host'].replace('smtp.', 'imap.', 1)
        found = {}
        try:
            with imaplib.IMAP4_SSL(host, 993, timeout=30) as imap:
                imap.login(box['email'], box['password'])
                imap.select('INBOX', readonly=True)
                for item in pending:
                    ref = (item.get('message_id') or '').strip()
                    if not ref:
                        continue
                    for field in ('In-Reply-To', 'References'):
                        status, data = imap.search(None, 'HEADER', field, f'"{ref}"')
                        ids = data[0].split() if status == 'OK' and data and data[0] else []
                        for mid in reversed(ids):
                            status, parts = imap.fetch(mid, '(BODY.PEEK[HEADER.FIELDS (FROM DATE AUTO-SUBMITTED PRECEDENCE X-AUTOREPLY X-AUTORESPOND SUBJECT)])')
                            head = email_lib.message_from_bytes(parts[0][1]) if status == 'OK' and parts and parts[0] else {}
                            sender = head.get('From', '')
                            try:
                                at = email_lib.utils.parsedate_to_datetime(head.get('Date', '')).astimezone(timezone.utc).isoformat()
                            except (TypeError, ValueError):
                                at = _now()
                            kind = Mailboxes._classify(sender, head.get('Auto-Submitted', ''), dict(head.items()))
                            if item['id'] not in found or (kind == 'reply' and found[item['id']]['kind'] != 'reply'):
                                found[item['id']] = {'kind': kind, 'from': sender[:120], 'at': at, 'snippet': ''}
                        if item['id'] in found:
                            break
        except imaplib.IMAP4.error as exc:
            reason = str(exc).replace("b'", '').strip("'\" ")[:160]
            raise MailError(f'Zoho would not let the app read replies over IMAP: {reason}. Turn on IMAP access in Zoho Mail (Settings > Mail Accounts > IMAP Access).', 403) from exc
        except OSError:
            return found
        return found


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()
