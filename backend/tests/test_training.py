import asyncio
import base64
import json
from datetime import datetime, timezone

import httpx
import pytest

from app.services import students as st
from app.services import training as tr
from test_campaigns import make
from test_students import site

ADA = '11111111-1111-1111-1111-111111111111'
BEN = '22222222-2222-2222-2222-222222222222'
PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 20
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)


def submission(number, student, week=1, reviewed=None, body='My answer', links=()):
    name = 'Ada Obi' if student == ADA else 'Ben Smit'
    return {'id': f'00000000-0000-0000-0000-{number:012d}', 'week': week, 'body': body, 'links': list(links), 'reviewed_at': reviewed, 'answers': [],
            'linkedin_url': 'https://www.linkedin.com/posts/x', 'score': None, 'feedback': '', 'score_sent_at': None,
            'created_at': f'2026-12-02T10:{number:02d}:00+00:00', 'registration_id': student,
            'student': {'name': name, 'email': f'{name.split()[0].lower()}@example.com', 'phone': '+2348000000000', 'country': 'Nigeria'}}


def build(tmp_path, weeks=(), submissions=(), respond=None):
    calls = []

    def handler(request):
        calls.append(request)
        if respond and (answer := respond(request)):
            return answer
        if request.url.host == 'api.resend.com':
            return httpx.Response(200, json={'id': 'email_1'})
        if '/storage/' in request.url.path:
            return httpx.Response(200, json={'Key': 'ok'})
        if request.method == 'POST':
            return httpx.Response(201, json=[json.loads(request.content)])
        if request.method == 'GET' and request.url.path.endswith(tr.SUBMISSIONS) and 'id' in request.url.params:
            return httpx.Response(200, json=[dict(s) for s in submissions if s['id'] == request.url.params['id'][3:]])
        if request.method == 'PATCH':
            wanted = request.url.params['id'][3:]
            return httpx.Response(200, json=[{'id': s['id'], **json.loads(request.content)} for s in submissions if s['id'] == wanted])
        return httpx.Response(200, json=[dict(r) for r in (weeks if request.url.path.endswith(tr.WEEKS) else submissions)])

    campaigns, _, _ = make()
    students = st.Students(campaigns, site(tmp_path), http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return tr.Training(students, clock=lambda: NOW), calls


def test_youtube_links_and_image_types():
    for link in ('https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10s', 'https://youtu.be/dQw4w9WgXcQ?si=x', 'https://youtube.com/live/dQw4w9WgXcQ',
                 'https://m.youtube.com/shorts/dQw4w9WgXcQ', 'https://www.youtube.com/embed/dQw4w9WgXcQ'):
        assert tr.youtube_id(link) == 'dQw4w9WgXcQ'
    for link in ('https://vimeo.com/123', 'https://notyoutube.com/watch?v=dQw4w9WgXcQ', 'javascript:alert(1)', ''):
        assert tr.youtube_id(link) is None
    assert tr.image_kind(PNG) == ('png', 'image/png') and tr.image_kind(b'RIFF0000WEBPVP8 ') == ('webp', 'image/webp')
    assert tr.image_kind(b'<svg onload=alert(1)>') is None


def test_weeks_carry_their_link_and_submission_counts(tmp_path):
    weeks = [{'week': 1, 'title': 'AI Fundamentals', 'videos': [], 'notes': '', 'assignment': '', 'published': True, 'updated_at': None}]
    training, _ = build(tmp_path, weeks, [submission(1, ADA), submission(2, ADA, reviewed='2026-12-02T12:00:00+00:00'), submission(3, BEN)])
    out = asyncio.run(training.weeks())
    assert out['site_url'] == 'https://www.scalematrixai.com'
    week = out['weeks'][0]
    assert (week['submissions'], week['unreviewed'], week['students'], week['url']) == (3, 2, 2, 'https://www.scalematrixai.com/training/week-1')


def test_saving_a_week_keeps_only_youtube_videos(tmp_path):
    training, calls = build(tmp_path)
    videos = [{'url': ' https://youtu.be/dQw4w9WgXcQ ', 'title': ' Part 1 '}, {'url': '', 'title': 'left empty'}]
    saved = asyncio.run(training.save_week(2, ' Prompting ', videos, 'Notes ', '', True))
    request = calls[-1]
    assert request.url.params['on_conflict'] == 'week' and 'merge-duplicates' in request.headers['Prefer']
    assert request.headers['apikey'] == 'sb_secret_x' and 'Authorization' not in request.headers
    assert json.loads(request.content) == {'week': 2, 'title': 'Prompting', 'videos': [{'url': 'https://youtu.be/dQw4w9WgXcQ', 'title': 'Part 1'}],
                                           'notes': 'Notes', 'assignment': '', 'questions': [], 'max_score': 100, 'published': True, 'updated_at': NOW.isoformat(),
                                           'extra_assignments': []}
    assert saved['url'].endswith('/training/week-2')
    with pytest.raises(st.StudentError, match='Video 1 is not a YouTube link'):
        asyncio.run(training.save_week(2, 'Prompting', [{'url': 'https://vimeo.com/1'}], '', '', False))
    with pytest.raises(st.StudentError, match='title'):
        asyncio.run(training.save_week(2, '  ', [], '', '', False))
    assert len(calls) == 1


def test_screenshots_are_checked_then_stored(tmp_path):
    training, calls = build(tmp_path)
    out = asyncio.run(training.upload_image(3, 'data:image/png;base64,' + base64.b64encode(PNG).decode()))
    request = calls[-1]
    assert request.url.path.startswith('/storage/v1/object/training-notes/week-3/') and request.url.path.endswith('.png')
    assert request.headers['Content-Type'] == 'image/png' and request.content == PNG
    assert out['url'] == f'https://db.test/storage/v1/object/public/training-notes/{request.url.path.split("training-notes/")[1]}'
    for bad, reason in ((base64.b64encode(b'<svg/>').decode(), 'PNG, JPEG'), ('not base64!', 'could not be read'),
                        (base64.b64encode(PNG + b'0' * tr.MAX_IMAGE_BYTES).decode(), '5 MB')):
        with pytest.raises(st.StudentError, match=reason):
            asyncio.run(training.upload_image(3, bad))
    assert len(calls) == 1


def test_submissions_are_newest_first_with_attempts_filters_and_search(tmp_path):
    rows = [submission(1, ADA), submission(2, BEN, reviewed='2026-12-02T12:00:00+00:00', links=['https://loom.com/share/x']), submission(3, ADA, body='Second try'),
            submission(4, ADA, week=2)]
    training, _ = build(tmp_path, submissions=rows)
    out = asyncio.run(training.submissions())
    assert [(s['week'], s['student']['name'], s['attempt'], s['latest']) for s in out['submissions']] == [
        (2, 'Ada Obi', 1, True), (1, 'Ada Obi', 2, True), (1, 'Ben Smit', 1, True), (1, 'Ada Obi', 1, False)]
    assert out['counts'] == {'all': 4, 'unreviewed': 3, 'reviewed': 1} and out['weeks'] == [1, 2]
    week_one = asyncio.run(training.submissions(week=1, view='unreviewed'))
    assert week_one['counts'] == {'all': 3, 'unreviewed': 2, 'reviewed': 1} and week_one['total'] == 2
    assert asyncio.run(training.submissions(q='LOOM'))['total'] == 1
    assert asyncio.run(training.submissions(q='ben@'))['total'] == 1
    assert len(asyncio.run(training.submissions(offset=1, limit=2))['submissions']) == 2


def test_marking_reviewed_and_undoing_it(tmp_path):
    rows = [submission(1, ADA)]
    training, calls = build(tmp_path, submissions=rows)
    assert asyncio.run(training.review(rows[0]['id'], True))['reviewed_at'] == NOW.isoformat()
    assert asyncio.run(training.review(rows[0]['id'], False))['reviewed_at'] is None
    with pytest.raises(st.StudentError) as error:
        asyncio.run(training.review(BEN, True))
    assert error.value.status == 404


def test_questions_are_cleaned_and_keep_their_ids(tmp_path):
    training, calls = build(tmp_path)
    picture = 'https://db.test/storage/v1/object/public/training-notes/week-1/a.png'
    questions = [{'id': 'abcd1234', 'type': 'choice', 'label': ' Which model? ', 'options': ['Claude', ' Gemini ', 'Claude', ''], 'required': True, 'image': picture},
                 {'type': 'link', 'label': 'Screen recording', 'options': ['ignored']}]
    asyncio.run(training.save_week(1, 'AI', [], '', '', True, questions, 10))
    saved = json.loads(calls[-1].content)
    assert saved['max_score'] == 10
    first, second = saved['questions']
    assert first == {'id': 'abcd1234', 'type': 'choice', 'label': 'Which model?', 'help': '', 'image': picture, 'required': True, 'options': ['Claude', 'Gemini']}
    assert second['type'] == 'link' and second['options'] == [] and second['required'] is False and len(second['id']) == 8
    for bad, reason in (({'type': 'choice', 'label': 'Pick', 'options': ['Only one']}, 'at least two options'), ({'type': 'short', 'label': ' '}, 'no wording'),
                        ({'type': 'file', 'label': 'Upload'}, 'unknown answer type'), ({'type': 'short', 'label': 'Q', 'image': 'https://evil.example/x.png'}, 'not uploaded from here')):
        with pytest.raises(st.StudentError, match=reason):
            asyncio.run(training.save_week(1, 'AI', [], '', '', True, [bad]))
    assert len(calls) == 1


def test_marking_saves_the_score_and_emails_it_once_asked(tmp_path):
    rows = [submission(1, ADA)]
    weeks = [{'week': 1, 'title': 'AI <Fundamentals>', 'max_score': 10}]
    training, calls = build(tmp_path, weeks, rows)
    emails = lambda: [c for c in calls if c.url.host == 'api.resend.com']
    assert asyncio.run(training.mark(rows[0]['id'], 7.5, ' Good work ', False)) == {'saved': True, 'emailed': False, 'score': 7.5, 'max_score': 10}
    patch = [c for c in calls if c.method == 'PATCH'][-1]
    assert json.loads(patch.content) == {'score': 7.5, 'feedback': 'Good work', 'reviewed_at': NOW.isoformat()} and not emails()
    out = asyncio.run(training.mark(rows[0]['id'], 8, 'Clear <prompt>\nNice demo', True))
    assert out['emailed'] and out['email'] == 'ada@example.com'
    body = json.loads(emails()[0].content)
    assert body['to'] == ['ada@example.com'] and body['subject'] == 'Your Week 1 score: 8 out of 10' and body['from'] == 'Class <class@example.com>'
    assert 'Clear <prompt>' in body['text'] and 'Clear &lt;prompt&gt;<br>Nice demo' in body['html'] and 'AI &lt;Fundamentals&gt;' in body['html']
    assert '/training/week-1' in body['text'] and emails()[0].headers['Idempotency-Key'].startswith('training-score-')
    assert json.loads(calls[-1].content) == {'score_sent_at': NOW.isoformat()}
    with pytest.raises(st.StudentError, match='marked out of 10'):
        asyncio.run(training.mark(rows[0]['id'], 11, '', True))
    assert len(emails()) == 1


def test_a_refused_score_email_keeps_the_score(tmp_path):
    rows = [submission(1, ADA)]
    refuse = lambda request: httpx.Response(429, json={'message': 'Daily quota exceeded'}) if request.url.host == 'api.resend.com' else None
    training, calls = build(tmp_path, [{'week': 1, 'title': 'AI', 'max_score': 100}], rows, respond=refuse)
    with pytest.raises(st.StudentError, match='score was saved.*Daily quota exceeded'):
        asyncio.run(training.mark(rows[0]['id'], 80, '', True))
    patches = [json.loads(c.content) for c in calls if c.method == 'PATCH']
    assert patches == [{'score': 80, 'feedback': '', 'reviewed_at': NOW.isoformat()}]


def test_a_week_can_carry_more_assignments(tmp_path):
    training, calls = build(tmp_path)
    extras = [{'title': ' Build a bot ', 'assignment': ' Brief ', 'max_score': 20,
               'questions': [{'id': 'abcd1234', 'type': 'short', 'label': 'What did you build?', 'required': True}]}]
    saved = asyncio.run(training.save_week(1, 'AI Fundamentals', [], '', 'First brief', True, extras=extras))
    stored = json.loads(calls[-1].content)['extra_assignments']
    assert stored == saved['extra_assignments'] and len(stored) == 1
    assert (stored[0]['title'], stored[0]['assignment'], stored[0]['max_score'], stored[0]['questions'][0]['id']) == ('Build a bot', 'Brief', 20, 'abcd1234')
    with pytest.raises(st.StudentError, match='Question 1 of Assignment 2 has no wording'):
        asyncio.run(training.save_week(1, 'AI Fundamentals', [], '', '', True, extras=[{'questions': [{'type': 'short', 'label': ' '}]}]))
    with pytest.raises(st.StudentError, match='at most 6 assignments'):
        asyncio.run(training.save_week(1, 'AI Fundamentals', [], '', '', True, extras=[{}] * 6))


def test_each_assignment_has_its_own_attempts_score_and_email(tmp_path):
    weeks = [{'week': 1, 'title': 'AI Fundamentals', 'max_score': 100, 'extra_assignments': [{'title': 'Build a bot', 'max_score': 20, 'questions': []}]}]
    rows = [{**submission(1, ADA), 'assignment_no': 1}, {**submission(2, ADA), 'assignment_no': 2}, {**submission(3, ADA), 'assignment_no': 2}]
    training, calls = build(tmp_path, weeks, rows)
    out = asyncio.run(training.submissions())['submissions']
    assert [(s['assignment_no'], s['attempt'], s['latest'], s['max_score'], s['assignment_title'], s['assignments']) for s in out] == [
        (2, 2, True, 20, 'Build a bot', 2), (2, 1, False, 20, 'Build a bot', 2), (1, 1, True, 100, '', 2)]
    with pytest.raises(st.StudentError, match='Week 1 Assignment 2 is marked out of 20'):
        asyncio.run(training.mark(rows[2]['id'], 50, '', False))
    assert asyncio.run(training.mark(rows[2]['id'], 18, '', True))['emailed'] is True
    email = json.loads(next(c for c in calls if c.url.host == 'api.resend.com').content)
    assert email['subject'] == 'Your Week 1 Assignment 2 score: 18 out of 20'
    assert 'Your Week 1 Assignment 2: Build a bot (AI Fundamentals) has been marked.' in email['text']


def test_everything_still_works_before_the_assignments_migration(tmp_path):
    missing = lambda request: httpx.Response(400, json={'code': '42703', 'message': 'column sm_training_weeks.extra_assignments does not exist'})
    weeks = [{'week': 1, 'title': 'AI Fundamentals', 'videos': [], 'notes': '', 'assignment': '', 'max_score': 100, 'published': True, 'updated_at': None}]

    def respond(request):
        if 'extra_assignments' in request.url.params.get('select', '') or 'assignment_no' in request.url.params.get('select', ''):
            return missing(request)
        if request.method == 'POST' and 'extra_assignments' in json.loads(request.content):
            return missing(request)

    training, calls = build(tmp_path, weeks, [submission(1, ADA)], respond)
    out = asyncio.run(training.weeks())
    assert out['more_assignments'] is False and out['weeks'][0]['extra_assignments'] == []
    listed = asyncio.run(training.submissions())['submissions'][0]
    assert (listed['assignment_no'], listed['assignments'], listed['max_score']) == (1, 1, 100)
    saved = asyncio.run(training.save_week(1, 'AI Fundamentals', [], '', '', True))
    assert saved['extra_assignments'] == [] and 'extra_assignments' not in json.loads(calls[-1].content)
    with pytest.raises(st.StudentError, match='005_training_week_assignments.sql'):
        asyncio.run(training.save_week(1, 'AI Fundamentals', [], '', '', True, extras=[{'title': 'Two'}]))


def test_missing_tables_point_to_the_migration(tmp_path):
    missing = lambda request: httpx.Response(404, json={'code': 'PGRST205', 'message': "Could not find the table 'public.sm_training_weeks'"})
    training, _ = build(tmp_path, respond=missing)
    with pytest.raises(st.StudentError, match='002_training_weeks.sql') as error:
        asyncio.run(training.weeks())
    assert error.value.status == 503
    column = lambda request: httpx.Response(400, json={'code': '42703', 'message': 'column sm_training_weeks.questions does not exist'})
    (tmp_path / 'b').mkdir()
    training, _ = build(tmp_path / 'b', respond=column)
    with pytest.raises(st.StudentError, match='003_training_questions_scores.sql'):
        asyncio.run(training.weeks())


def test_routes_need_the_dashboard_token():
    from starlette.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    assert client.get('/training').status_code == 401
    assert client.get('/training/submissions').status_code == 401
    assert client.put('/training/weeks/1', json={'title': 'x'}).status_code == 401
    assert client.post('/training/images', json={'week': 1, 'data': 'x'}).status_code == 401
    assert client.put(f'/training/submissions/{ADA}', json={'reviewed': True}).status_code == 401
    assert client.post(f'/training/submissions/{ADA}/mark', json={'score': 5}).status_code == 401
