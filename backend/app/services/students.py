"""Students registered for the free class on scalematrixai.com, and a button to send one of them the confirmation email again.

The ScaleMatrix AI website project stays the source of truth: its .env.local holds the database and Resend keys, lib/training.js the
class title, start date and community link, and assets/training the schedule PDF. All of it is read when needed, so no key is copied
into the dashboard. The email wording mirrors confirmationEmail() in the site's app/api/training/registrations/route.js: change both together.

"Sent" means Resend accepted the email. It does not prove it reached the inbox.
"""
import base64
import hashlib
import html as html_lib
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import httpx

TABLE = 'sm_training_registrations'
RESEND = 'https://api.resend.com/emails'
SCHEDULE_FILE = 'ScaleMatrix_AI_Student_Schedule.pdf'
COOLDOWN_SECONDS = 120  # a second click on the same student inside this window is refused
FIELDS = 'id,email,name,phone,country,automation_experience,confirmation_sent_at,created_at,updated_at'

SCHEMA = '''
CREATE TABLE IF NOT EXISTS student_resends (
  id INTEGER PRIMARY KEY AUTOINCREMENT, student_id TEXT NOT NULL, email TEXT NOT NULL, at TEXT NOT NULL, ok INTEGER NOT NULL, detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS student_resends_student ON student_resends(student_id, id);
'''


class StudentError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def read_env(path):
    """NAME=value lines of an env file. Quotes typed around a value are dropped, as the website does."""
    out = {}
    try:
        lines = Path(path).read_text(encoding='utf-8').splitlines()
    except OSError:
        return out
    for line in lines:
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            name, value = line.split('=', 1)
            value = value.strip()
            if len(value) > 1 and value[0] == value[-1] and value[0] in '"\'':
                value = value[1:-1].strip()
            out[name.strip()] = value
    return out


def parse_time(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def email_state(row):
    """'missing': no confirmation on record. 'outdated': the student registered again and no email is on record since. 'sent': accepted by Resend."""
    sent = parse_time(row.get('confirmation_sent_at'))
    if not sent:
        return 'missing'
    updated = parse_time(row.get('updated_at'))
    # updated_at comes from the website's clock and is written just before the email goes out; a minute covers clock differences.
    return 'outdated' if updated and sent < updated - timedelta(minutes=1) else 'sent'


def confirmation_email(name, title, start_date, community_url, has_schedule):
    """Subject, text and HTML of the registration confirmation."""
    first = (name.split() or ['there'])[0]
    schedule = 'Your class schedule is attached to this email as a PDF.' if has_schedule else 'We will email your class schedule before then.'
    join = f'{schedule} Joining details will be sent to this address, so keep an eye on your inbox (and your spam folder, just in case).'
    text = '\n'.join([
        f'Hi {first},',
        '',
        f'You have successfully registered for the {title}.',
        '',
        f'Classes start on {start_date}. {join}',
        '',
        'What to do next:',
        f'1. If you have not already done so, join the WhatsApp community: {community_url}',
        '2. Set aside 4–6 hours a day for lessons, live sessions and your weekly project.',
        '3. Reply to this email if you have any questions.',
        '',
        'See you in class,',
        'ScaleMatrix AI',
    ])
    e = lambda value: html_lib.escape(value, quote=True).replace('&#x27;', '&#39;')
    html = f'''<div style="font-family:Arial,Helvetica,sans-serif;font-size:16px;line-height:1.6;color:#15123a;max-width:560px">
<p>Hi {e(first)},</p>
<p><strong>You have successfully registered for the {e(title)}.</strong></p>
<p>Classes start on <strong>{e(start_date)}</strong>. {join}</p>
<p>What to do next:</p>
<ol>
<li>If you have not already done so, <a href="{e(community_url)}" style="color:#5b4be6">join the WhatsApp community</a>.</li>
<li>Set aside 4–6 hours a day for lessons, live sessions and your weekly project.</li>
<li>Reply to this email if you have any questions.</li>
</ol>
<p>See you in class,<br>ScaleMatrix AI</p>
</div>'''
    return {'subject': f'You’re registered: {title}', 'text': text, 'html': html}


class Students:
    def __init__(self, database, site_dir, http=None, clock=time.time):
        """`database` is anything with q/x/mu/db (the campaigns database): it keeps the log of what was resent from here."""
        self.database, self.site, self.http, self.clock = database, Path(site_dir), http, clock
        self.sending = set()
        with database.mu:
            database.db.executescript(SCHEMA)
            database.db.commit()

    # ---------- the website project ----------
    def env(self):
        return {**read_env(self.site / '.env'), **read_env(self.site / '.env.local')}

    def training(self):
        """Title, start date and community link as the website has them now."""
        try:
            source = (self.site / 'lib/training.js').read_text(encoding='utf-8')
        except OSError:
            raise StudentError(f'Could not read lib/training.js in {self.site}. Set SCALEMATRIX_SITE_DIR in backend/.env.', 503)
        out = {}
        for key, constant in (('title', 'TRAINING_TITLE'), ('start_date', 'START_DATE'), ('community_url', 'COMMUNITY_URL')):
            match = re.search(rf'export const {constant}\s*=\s*"([^"\\]*)"', source)
            if not match:
                raise StudentError(f'{constant} was not found in the website\'s lib/training.js, so the email was not built.', 503)
            out[key] = match.group(1)
        return out

    def schedule(self):
        try:
            content = (self.site / 'assets/training' / SCHEDULE_FILE).read_bytes()
        except OSError:
            return []
        return [{'filename': SCHEDULE_FILE, 'content': base64.b64encode(content).decode('ascii')}]

    def sender(self, env):
        return env.get('TRAINING_FROM_EMAIL') or env.get('RESEND_FROM_EMAIL') or 'ScaleMatrix AI <applications@scalematrixai.com>'

    async def _request(self, method, url, **kwargs):
        if self.http:
            return await self.http.request(method, url, **kwargs)
        async with httpx.AsyncClient(timeout=30) as client:
            return await client.request(method, url, **kwargs)

    async def _database(self, method, params, body=None):
        env = self.env()
        url, key = env.get('SUPABASE_URL', '').rstrip('/'), env.get('SUPABASE_SECRET_KEY', '')
        if not url or not key:
            raise StudentError(f'SUPABASE_URL and SUPABASE_SECRET_KEY were not found in {self.site}/.env.local.', 503)
        headers = {'apikey': key}
        if not key.startswith('sb_secret_'):  # legacy JWT keys also use Bearer
            headers['Authorization'] = f'Bearer {key}'
        if method != 'GET':
            headers['Prefer'] = 'return=minimal'
        try:
            response = await self._request(method, f'{url}/rest/v1/{TABLE}', params=params, headers=headers, json=body)
        except httpx.HTTPError as exc:
            raise StudentError(f'Could not reach the ScaleMatrix AI database ({type(exc).__name__}).', 502)
        if response.status_code >= 300:
            raise StudentError(f'The ScaleMatrix AI database answered HTTP {response.status_code}.', 502)
        return response.json() if method == 'GET' else None

    async def _all(self):
        rows, page = [], 1000
        while True:
            batch = await self._database('GET', {'select': FIELDS, 'order': 'created_at.desc,id.asc', 'limit': str(page), 'offset': str(len(rows))})
            rows += batch
            if len(batch) < page:
                return rows

    # ---------- the page ----------
    def _log(self):
        """student id -> how often it was resent from here, and how the latest try went."""
        out = {}
        for row in self.database.q('SELECT student_id, at, ok, detail FROM student_resends ORDER BY id'):
            entry = out.setdefault(row['student_id'], {'count': 0})
            entry.update(last_at=row['at'], last_ok=bool(row['ok']), last_detail=row['detail'])
            entry['count'] += row['ok']
        return out

    async def list(self, view='all', q='', offset=0, limit=25):
        rows, log = await self._all(), self._log()
        for row in rows:
            row['email_state'] = email_state(row)
            row['resend'] = log.get(row['id'])
        needs = lambda r: r['email_state'] != 'sent' or bool(r['resend'] and not r['resend']['last_ok'])
        resent = lambda r: bool(r['resend'] and r['resend']['count'])
        counts = {'all': len(rows), 'needs': sum(map(needs, rows)), 'resent': sum(map(resent, rows))}
        shown = [r for r in rows if view == 'all' or (needs(r) if view == 'needs' else resent(r))]
        term = q.strip().lower()
        if term:
            shown = [r for r in shown if term in ' '.join(str(r.get(k) or '') for k in ('name', 'email', 'phone', 'country')).lower()]
        env = self.env()
        return {'counts': counts, 'total': len(shown), 'students': shown[offset:offset + limit], 'sender': self.sender(env),
                'can_send': bool(env.get('RESEND_API_KEY')), 'schedule_attached': bool(self.schedule())}

    # ---------- sending again ----------
    def _record(self, student, ok, detail=''):
        self.database.x('INSERT INTO student_resends(student_id, email, at, ok, detail) VALUES(?,?,?,?,?)', student['id'], student['email'],
                        datetime.fromtimestamp(self.clock(), timezone.utc).isoformat(), int(ok), detail[:300])

    async def resend(self, student_id):
        student_id = str(UUID(str(student_id)))
        if student_id in self.sending:
            raise StudentError('This email is already being sent.', 409)
        self.sending.add(student_id)
        try:
            return await self._resend(student_id)
        finally:
            self.sending.discard(student_id)

    async def _resend(self, student_id):
        env = self.env()
        key = env.get('RESEND_API_KEY')
        if not key:
            raise StudentError(f'RESEND_API_KEY was not found in {self.site}/.env.local.', 503)
        found = await self._database('GET', {'select': FIELDS, 'id': f'eq.{student_id}'})
        if not found:
            raise StudentError('That student is no longer in the database.', 404)
        student = found[0]
        last = self.database.q('SELECT at FROM student_resends WHERE student_id = ? AND ok = 1 ORDER BY id DESC LIMIT 1', student_id)
        if last and self.clock() - parse_time(last[0]['at']).timestamp() < COOLDOWN_SECONDS:
            raise StudentError('This student was sent the email less than two minutes ago. Wait before sending it again.', 429)
        attachments = self.schedule()
        message = {'from': self.sender(env), 'to': [student['email']], 'reply_to': env.get('APPLICATION_TO_EMAIL') or 'stephen@scalematrixai.com',
                   **confirmation_email(student['name'], has_schedule=bool(attachments), **self.training())}
        if attachments:
            message['attachments'] = attachments
        # Resend drops a repeat of the same idempotency key, so a retry needs its own: one per student per cooldown window.
        digest = hashlib.sha256(f'{student_id}|{student["email"]}'.encode()).hexdigest()
        headers = {'Authorization': f'Bearer {key}', 'Idempotency-Key': f'training-retry-{digest}-{int(self.clock() // COOLDOWN_SECONDS)}'}
        try:
            response = await self._request('POST', RESEND, headers=headers, json=message)
        except httpx.HTTPError as exc:
            self._record(student, False, f'Could not reach Resend ({type(exc).__name__}).')
            raise StudentError('Could not reach Resend, so it is not known whether the email went out. Check Resend before trying again.', 502)
        try:
            answer = response.json()
        except ValueError:
            answer = {}
        if response.status_code >= 300 or not answer.get('id'):
            reason = f'Resend refused the email (HTTP {response.status_code}): {answer.get("message") or "no reason given"}'
            self._record(student, False, reason)
            raise StudentError(reason, 429 if response.status_code == 429 else 502)
        self._record(student, True, answer['id'])
        saved = True
        try:
            await self._database('PATCH', {'id': f'eq.{student_id}'}, {'confirmation_sent_at': datetime.fromtimestamp(self.clock(), timezone.utc).isoformat()})
        except StudentError:
            saved = False  # the email went out; only the timestamp in the database is missing
        return {'sent': True, 'email': student['email'], 'database_updated': saved}
