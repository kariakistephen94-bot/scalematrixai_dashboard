"""Class weeks and what students handed in.

Each week is a page on the website (/training/week-N) with the recording, lecture notes and an assignment form. This service writes
those weeks, uploads the screenshots used in the notes, and lists the submissions students sent from the page.

Like the Students page, it uses the website project's own database keys (read from its .env.local when needed), so nothing is copied
into the dashboard. The tables come from supabase/migrations/002_training_weeks.sql in the website project.
"""
import base64
import binascii
import hashlib
import html as html_lib
import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse
from uuid import UUID, uuid4

import httpx

from .students import StudentError, read_env

WEEKS = 'sm_training_weeks'
SUBMISSIONS = 'sm_training_submissions'
BUCKET = 'training-notes'
MAX_WEEK = 24
MAX_VIDEOS = 6
MAX_IMAGE_BYTES = 5 * 1024 * 1024
# What a screenshot file starts with -> (file ending, content type). The type the browser claims is not trusted.
IMAGE_SIGNATURES = ((b'\x89PNG\r\n\x1a\n', 'png', 'image/png'), (b'\xff\xd8\xff', 'jpg', 'image/jpeg'), (b'GIF8', 'gif', 'image/gif'))
MIGRATION = 'supabase/migrations/002_training_weeks.sql'
MIGRATION_3 = 'supabase/migrations/003_training_questions_scores.sql'
RESEND = 'https://api.resend.com/emails'
MAX_QUESTIONS = 30
MAX_OPTIONS = 20
# Kinds of answer a question can ask for. The website's form and its checks use the same names.
QUESTION_TYPES = ('short', 'long', 'choice', 'checkboxes', 'dropdown', 'link')
WITH_OPTIONS = ('choice', 'checkboxes', 'dropdown')
WEEK_FIELDS = 'week,title,videos,notes,assignment,questions,max_score,published,updated_at'
SUBMISSION_FIELDS = ('id,week,body,links,answers,linkedin_url,score,feedback,score_sent_at,reviewed_at,created_at,registration_id,'
                     'student:sm_training_registrations(name,email,phone,country)')


def youtube_id(value):
    """The 11-character video id of a YouTube watch, share, live, shorts or embed link, or None. Mirrors youtubeId() on the website."""
    try:
        url = urlparse(str(value).strip())
    except ValueError:
        return None
    if url.scheme not in ('http', 'https'):
        return None
    host = re.sub(r'^(www|m|music)\.', '', (url.hostname or '').lower())
    found = ''
    if host == 'youtu.be':
        found = url.path[1:].split('/')[0]
    elif host in ('youtube.com', 'youtube-nocookie.com'):
        if url.path == '/watch':
            found = (parse_qs(url.query).get('v') or [''])[0]
        else:
            match = re.match(r'^/(?:embed|live|shorts|v)/([^/]+)', url.path)
            found = match.group(1) if match else ''
    return found if re.fullmatch(r'[\w-]{11}', found) else None


def image_kind(content):
    """(file ending, content type) of a PNG, JPEG, GIF or WebP file, or None."""
    for start, ending, kind in IMAGE_SIGNATURES:
        if content.startswith(start):
            return ending, kind
    if content[:4] == b'RIFF' and content[8:12] == b'WEBP':
        return 'webp', 'image/webp'
    return None


def number(value):
    """85.0 -> '85', 7.5 -> '7.5'."""
    return f'{float(value):g}'


def score_email(name, week, title, score, max_score, feedback, url):
    """Subject, text and HTML of the email that tells a student their score."""
    first = (name.split() or ['there'])[0]
    result = f'{number(score)} out of {number(max_score)}'
    text = [f'Hi {first},', '', f'Your Week {week} assignment ({title}) has been marked.', '', f'Your score: {result}']
    if feedback:
        text += ['', 'Feedback:', feedback]
    text += ['', f'Recording, notes and assignment for the week: {url}', '', 'Reply to this email if you have any questions.', '', 'Keep building,', 'ScaleMatrix AI']
    e = lambda value: html_lib.escape(str(value), quote=True).replace('&#x27;', '&#39;')
    note = f'<p><strong>Feedback</strong><br>{e(feedback).replace(chr(10), "<br>")}</p>' if feedback else ''
    html = f'''<div style="font-family:Arial,Helvetica,sans-serif;font-size:16px;line-height:1.6;color:#15123a;max-width:560px">
<p>Hi {e(first)},</p>
<p>Your <strong>Week {week}</strong> assignment ({e(title)}) has been marked.</p>
<p style="font-size:22px;margin:20px 0"><strong>Your score: {e(result)}</strong></p>
{note}
<p><a href="{e(url)}" style="color:#5b4be6">Open the Week {week} page</a> for the recording, notes and assignment.</p>
<p>Reply to this email if you have any questions.</p>
<p>Keep building,<br>ScaleMatrix AI</p>
</div>'''
    return {'subject': f'Your Week {week} score: {result}', 'text': '\n'.join(text), 'html': html}


class Training:
    def __init__(self, students, clock=None):
        """`students` is the Students service: it knows where the website project is and how to make requests."""
        self.students = students
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    # ---------- the website's database ----------
    def _keys(self):
        env = self.students.env()
        url, key = env.get('SUPABASE_URL', '').rstrip('/'), env.get('SUPABASE_SECRET_KEY', '')
        if not url or not key:
            raise StudentError(f'SUPABASE_URL and SUPABASE_SECRET_KEY were not found in {self.students.site}/.env.local.', 503)
        return url, key

    def site_url(self):
        """Where the website is published, as its lib/seo.js has it."""
        configured = self.students.env().get('NEXT_PUBLIC_SITE_URL', '').rstrip('/')
        if configured:
            return configured
        try:
            source = (self.students.site / 'lib/seo.js').read_text(encoding='utf-8')
        except OSError:
            source = ''
        match = re.search(r'NEXT_PUBLIC_SITE_URL\s*\|\|\s*"(https?://[^"\\]+)"', source)
        return (match.group(1) if match else 'https://www.scalematrixai.com').rstrip('/')

    async def _rest(self, method, table, params=None, body=None, prefer=''):
        url, key = self._keys()
        headers = {'apikey': key}
        if not key.startswith('sb_secret_'):  # legacy JWT keys also use Bearer
            headers['Authorization'] = f'Bearer {key}'
        if prefer or method != 'GET':
            headers['Prefer'] = prefer or 'return=minimal'
        try:
            response = await self.students._request(method, f'{url}/rest/v1/{table}', params=params, headers=headers, json=body)
        except httpx.HTTPError as exc:
            raise StudentError(f'Could not reach the ScaleMatrix AI database ({type(exc).__name__}).', 502)
        if response.status_code >= 300:
            if '42703' in response.text or 'PGRST204' in response.text:
                raise StudentError(f'The database is missing the columns for questions and scores. Open {MIGRATION_3} in the website project and run it once in the Supabase SQL Editor.', 503)
            if 'PGRST205' in response.text or '42P01' in response.text:
                raise StudentError(f'The class tables are not in the database yet. Open {MIGRATION} in the website project and run it once in the Supabase SQL Editor.', 503)
            raise StudentError(f'The ScaleMatrix AI database answered HTTP {response.status_code}.', 502)
        return response.json() if method == 'GET' or 'representation' in prefer else None

    async def _all(self, table, params):
        rows, page = [], 1000
        while True:
            batch = await self._rest('GET', table, {**params, 'limit': str(page), 'offset': str(len(rows))})
            rows += batch
            if len(batch) < page:
                return rows

    # ---------- weeks ----------
    async def weeks(self):
        """Every week written so far, with how many submissions it has."""
        weeks = await self._rest('GET', WEEKS, {'select': WEEK_FIELDS, 'order': 'week.asc'})
        counts = {}
        for row in await self._all(SUBMISSIONS, {'select': 'week,reviewed_at,registration_id', 'order': 'created_at.asc,id.asc'}):
            entry = counts.setdefault(row['week'], {'submissions': 0, 'unreviewed': 0, 'students': set()})
            entry['submissions'] += 1
            entry['unreviewed'] += not row['reviewed_at']
            entry['students'].add(row['registration_id'])
        site = self.site_url()
        for week in weeks:
            entry = counts.get(week['week'], {'submissions': 0, 'unreviewed': 0, 'students': ()})
            week.update(submissions=entry['submissions'], unreviewed=entry['unreviewed'], students=len(entry['students']), url=f'{site}/training/week-{week["week"]}')
        return {'weeks': weeks, 'site_url': site, 'max_week': MAX_WEEK}

    def _questions(self, questions):
        """The assignment's questions, cleaned. Each keeps its id so answers already given stay attached to it."""
        if len(questions) > MAX_QUESTIONS:
            raise StudentError(f'Add at most {MAX_QUESTIONS} questions to a week.')
        pictures = f'{self._keys()[0]}/storage/v1/object/public/{BUCKET}/'
        cleaned, used = [], set()
        for index, question in enumerate(questions, 1):
            label = (question.get('label') or '').strip()
            if not label:
                raise StudentError(f'Question {index} has no wording. Write the question or delete it.')
            kind = question.get('type')
            if kind not in QUESTION_TYPES:
                raise StudentError(f'Question {index} has an unknown answer type.')
            options = []
            if kind in WITH_OPTIONS:
                for option in question.get('options') or []:
                    option = str(option).strip()[:200]
                    if option and option not in options:
                        options.append(option)
                if len(options) < 2:
                    raise StudentError(f'Question {index} needs at least two options to choose from.')
                if len(options) > MAX_OPTIONS:
                    raise StudentError(f'Question {index} has more than {MAX_OPTIONS} options.')
            image = (question.get('image') or '').strip()
            if image and not image.startswith(pictures):
                raise StudentError(f'The picture on question {index} was not uploaded from here. Remove it and add it again.')
            ident = str(question.get('id') or '')
            if not re.fullmatch(r'[a-z0-9]{4,16}', ident) or ident in used:
                ident = uuid4().hex[:8]
            used.add(ident)
            cleaned.append({'id': ident, 'type': kind, 'label': label[:300], 'help': (question.get('help') or '').strip()[:500], 'image': image,
                            'required': bool(question.get('required')), 'options': options})
        return cleaned

    async def save_week(self, week, title, videos, notes, assignment, published, questions=(), max_score=100):
        """Create or replace a week. Videos must be YouTube links; anything else is refused with the reason."""
        title = title.strip()
        if not title:
            raise StudentError('Give the week a title.')
        cleaned = []
        for index, video in enumerate(videos, 1):
            link = (video.get('url') or '').strip()
            if not link:
                continue
            if not youtube_id(link):
                raise StudentError(f'Video {index} is not a YouTube link: {link[:80]}')
            cleaned.append({'url': link, 'title': (video.get('title') or '').strip()[:120]})
        if len(cleaned) > MAX_VIDEOS:
            raise StudentError(f'Add at most {MAX_VIDEOS} videos to a week.')
        row = {'week': week, 'title': title, 'videos': cleaned, 'notes': notes.strip(), 'assignment': assignment.strip(), 'questions': self._questions(list(questions)),
               'max_score': max_score, 'published': bool(published),
               'updated_at': self.clock().isoformat()}
        saved = await self._rest('POST', WEEKS, {'on_conflict': 'week', 'select': WEEK_FIELDS}, row, prefer='resolution=merge-duplicates,return=representation')
        return {**saved[0], 'url': f'{self.site_url()}/training/week-{week}'}

    async def upload_image(self, week, data):
        """Store one screenshot for a week's notes and return the address to put in the notes."""
        try:
            content = base64.b64decode(data.split(',', 1)[-1], validate=True)
        except (binascii.Error, ValueError):
            raise StudentError('That file could not be read as an image.')
        if len(content) > MAX_IMAGE_BYTES:
            raise StudentError('That image is larger than 5 MB. Crop or compress it, then add it again.', 413)
        kind = image_kind(content)
        if not kind:
            raise StudentError('Screenshots must be PNG, JPEG, WebP or GIF images.')
        ending, content_type = kind
        url, key = self._keys()
        path = f'week-{week}/{uuid4().hex}.{ending}'
        # Storage accepts the secret key as a Bearer token for both new and legacy keys.
        headers = {'apikey': key, 'Authorization': f'Bearer {key}', 'Content-Type': content_type, 'Cache-Control': 'max-age=31536000'}
        try:
            response = await self.students._request('POST', f'{url}/storage/v1/object/{BUCKET}/{path}', headers=headers, content=content)
        except httpx.HTTPError as exc:
            raise StudentError(f'Could not reach the ScaleMatrix AI storage ({type(exc).__name__}).', 502)
        if response.status_code >= 300:
            if 'Bucket not found' in response.text:
                raise StudentError(f'The screenshots folder is not set up yet. Open {MIGRATION} in the website project and run it once in the Supabase SQL Editor.', 503)
            raise StudentError(f'The screenshot was not saved (storage answered HTTP {response.status_code}).', 502)
        return {'url': f'{url}/storage/v1/object/public/{BUCKET}/{path}'}

    # ---------- submissions ----------
    async def submissions(self, week=None, view='all', q='', offset=0, limit=25):
        """Submissions, newest first. `attempt` counts a student's submissions for that week; `latest` marks the one to review."""
        rows = await self._all(SUBMISSIONS, {'select': SUBMISSION_FIELDS, 'order': 'created_at.asc,id.asc'})
        seen = {}
        for row in rows:
            row['student'] = row.get('student') or {}
            key = (row['week'], row['registration_id'])
            row['attempt'] = seen.get(key, {'attempt': 0})['attempt'] + 1
            row['latest'] = True
            if key in seen:
                seen[key]['latest'] = False
            seen[key] = row
        marks = {week['week']: week for week in await self._rest('GET', WEEKS, {'select': 'week,title,max_score'})}
        for row in rows:
            week_row = marks.get(row['week'], {})
            row.update(max_score=week_row.get('max_score', 100), week_title=week_row.get('title', ''))
        rows.reverse()
        weeks = sorted({row['week'] for row in rows})
        if week:
            rows = [row for row in rows if row['week'] == week]
        counts = {'all': len(rows), 'unreviewed': sum(not row['reviewed_at'] for row in rows), 'reviewed': sum(bool(row['reviewed_at']) for row in rows)}
        shown = [row for row in rows if view == 'all' or bool(row['reviewed_at']) == (view == 'reviewed')]
        term = q.strip().lower()
        if term:
            shown = [row for row in shown if term in ' '.join([*(str(row['student'].get(k) or '') for k in ('name', 'email', 'phone')), row['body'], *row['links'], row.get('linkedin_url') or '',
                                                           *(str(answer.get('value')) for answer in row.get('answers') or [])]).lower()]
        return {'counts': counts, 'total': len(shown), 'weeks': weeks, 'submissions': shown[offset:offset + limit]}

    async def review(self, submission_id, reviewed):
        submission_id = str(UUID(str(submission_id)))
        stamp = self.clock().isoformat() if reviewed else None
        saved = await self._rest('PATCH', SUBMISSIONS, {'id': f'eq.{submission_id}', 'select': 'id,reviewed_at'}, {'reviewed_at': stamp}, prefer='return=representation')
        if not saved:
            raise StudentError('That submission is no longer in the database.', 404)
        return saved[0]

    async def mark(self, submission_id, score, feedback, send):
        """Save a score and feedback, and email them to the student when `send` is set. The score is saved even if the email fails."""
        submission_id = str(UUID(str(submission_id)))
        found = await self._rest('GET', SUBMISSIONS, {'select': SUBMISSION_FIELDS, 'id': f'eq.{submission_id}'})
        if not found:
            raise StudentError('That submission is no longer in the database.', 404)
        submission = found[0]
        weeks = await self._rest('GET', WEEKS, {'select': 'week,title,max_score', 'week': f'eq.{submission["week"]}'})
        week = weeks[0] if weeks else {'week': submission['week'], 'title': f'Week {submission["week"]}', 'max_score': 100}
        if score < 0 or score > week['max_score']:
            raise StudentError(f'Week {week["week"]} is marked out of {week["max_score"]}. Enter a score from 0 to {week["max_score"]}.')
        feedback = feedback.strip()
        now = self.clock().isoformat()
        await self._rest('PATCH', SUBMISSIONS, {'id': f'eq.{submission_id}'}, {'score': score, 'feedback': feedback, 'reviewed_at': submission.get('reviewed_at') or now})
        out = {'saved': True, 'emailed': False, 'score': score, 'max_score': week['max_score']}
        if not send:
            return out
        student = submission.get('student') or {}
        if not student.get('email'):
            raise StudentError('The score was saved, but this student has no email address on record, so nothing was sent.', 409)
        env = self.students.env()
        key = env.get('RESEND_API_KEY')
        if not key:
            raise StudentError(f'The score was saved, but RESEND_API_KEY was not found in {self.students.site}/.env.local, so the email was not sent.', 503)
        message = {'from': self.students.sender(env), 'to': [student['email']], 'reply_to': env.get('APPLICATION_TO_EMAIL') or 'stephen@scalematrixai.com',
                   **score_email(student.get('name') or '', week['week'], week['title'], score, week['max_score'], feedback, f'{self.site_url()}/training/week-{week["week"]}')}
        # The same score and feedback sent twice for one submission is one email; a corrected score is a new one.
        digest = hashlib.sha256(f'{submission_id}|{number(score)}|{feedback}'.encode()).hexdigest()
        try:
            response = await self.students._request('POST', RESEND, headers={'Authorization': f'Bearer {key}', 'Idempotency-Key': f'training-score-{digest}'}, json=message)
        except httpx.HTTPError as exc:
            raise StudentError(f'The score was saved, but Resend could not be reached ({type(exc).__name__}), so it is not known whether the email went out.', 502)
        try:
            answer = response.json()
        except ValueError:
            answer = {}
        if response.status_code >= 300 or not answer.get('id'):
            raise StudentError(f'The score was saved, but Resend refused the email (HTTP {response.status_code}): {answer.get("message") or "no reason given"}', 502)
        try:
            await self._rest('PATCH', SUBMISSIONS, {'id': f'eq.{submission_id}'}, {'score_sent_at': now})
        except StudentError:
            pass  # the email went out; only its timestamp is missing
        return {**out, 'emailed': True, 'email': student['email']}
