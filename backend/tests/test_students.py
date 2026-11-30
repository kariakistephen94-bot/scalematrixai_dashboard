import asyncio
import json

import httpx
import pytest

from app.services import students as st
from test_campaigns import make

ADA = '11111111-1111-1111-1111-111111111111'
BEN = '22222222-2222-2222-2222-222222222222'


def row(student_id, name, sent='2026-11-27T10:00:05+00:00', updated='2026-11-27T10:00:00+00:00'):
    return {'id': student_id, 'email': f'{name.split()[0].lower()}@example.com', 'name': name, 'phone': '+2348000000000', 'country': 'Nigeria',
            'automation_experience': 'none', 'confirmation_sent_at': sent, 'created_at': updated, 'updated_at': updated}


def site(tmp_path, env='SUPABASE_URL=https://db.test\nSUPABASE_SECRET_KEY=sb_secret_x\nRESEND_API_KEY="re_x"\nRESEND_FROM_EMAIL=Class <class@example.com>\n'):
    (tmp_path / 'lib').mkdir()
    (tmp_path / 'assets/training').mkdir(parents=True)
    (tmp_path / '.env.local').write_text(env)
    (tmp_path / 'lib/training.js').write_text('export const COMMUNITY_URL =\n  "https://chat.example/x";\nexport const START_DATE = "December 1";\nexport const TRAINING_TITLE = "Free Class";\n')
    (tmp_path / 'assets/training' / st.SCHEDULE_FILE).write_bytes(b'%PDF-1')
    return tmp_path


def build(tmp_path, rows, resend=lambda request: httpx.Response(200, json={'id': 'email_1'}), clock=None):
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.host == 'api.resend.com':
            return resend(request)
        if request.method == 'PATCH':
            return httpx.Response(204)
        wanted = request.url.params.get('id', '')[3:]
        return httpx.Response(200, json=[dict(r) for r in rows if not wanted or r['id'] == wanted])

    campaigns, _, _ = make()
    now = clock or [1_800_000_000.0]
    return st.Students(campaigns, site(tmp_path), http=httpx.AsyncClient(transport=httpx.MockTransport(handler)), clock=lambda: now[0]), calls, now


def sends(calls):
    return [c for c in calls if c.url.host == 'api.resend.com']


def test_states_and_views(tmp_path):
    rows = [row(ADA, 'Ada Obi'), row(BEN, 'Ben Smit', sent=None)]
    students, _, _ = build(tmp_path, rows)
    out = asyncio.run(students.list())
    assert [s['email_state'] for s in out['students']] == ['sent', 'missing']
    assert out['counts'] == {'all': 2, 'needs': 1, 'resent': 0} and out['can_send']
    assert [s['name'] for s in asyncio.run(students.list('needs'))['students']] == ['Ben Smit']
    assert asyncio.run(students.list(q='ADA@'))['total'] == 1
    assert st.email_state(row(ADA, 'Ada', sent='2026-11-27T09:00:00+00:00')) == 'outdated'


def test_resend_sends_the_confirmation_once_and_records_it(tmp_path):
    students, calls, now = build(tmp_path, [row(ADA, 'Ada <Obi>')])
    assert asyncio.run(students.resend(ADA)) == {'sent': True, 'email': 'ada@example.com', 'database_updated': True}
    request = sends(calls)[0]
    body = json.loads(request.content)
    assert body['to'] == ['ada@example.com'] and body['from'] == 'Class <class@example.com>' and body['subject'] == 'You’re registered: Free Class'
    assert 'https://chat.example/x' in body['text'] and 'December 1' in body['html'] and body['attachments'][0]['filename'] == st.SCHEDULE_FILE
    assert request.headers['Authorization'] == 'Bearer re_x' and request.headers['Idempotency-Key'].startswith('training-retry-')
    assert [c.method for c in calls][-1] == 'PATCH'
    with pytest.raises(st.StudentError) as error:
        asyncio.run(students.resend(ADA))
    assert error.value.status == 429 and len(sends(calls)) == 1
    now[0] += st.COOLDOWN_SECONDS + 1
    asyncio.run(students.resend(ADA))
    keys = [c.headers['Idempotency-Key'] for c in sends(calls)]
    assert len(keys) == 2 and keys[0] != keys[1]
    assert asyncio.run(students.list('resent'))['students'][0]['resend']['count'] == 2


def test_a_refused_send_is_reported_and_not_marked_sent(tmp_path):
    students, calls, _ = build(tmp_path, [row(ADA, 'Ada Obi')], resend=lambda r: httpx.Response(429, json={'message': 'Daily quota exceeded'}))
    with pytest.raises(st.StudentError, match='Daily quota exceeded'):
        asyncio.run(students.resend(ADA))
    assert not [c for c in calls if c.method == 'PATCH']
    out = asyncio.run(students.list('needs'))
    assert out['total'] == 1 and out['students'][0]['resend']['last_ok'] is False


def test_unknown_student_and_missing_keys(tmp_path):
    students, calls, _ = build(tmp_path, [])
    with pytest.raises(st.StudentError) as error:
        asyncio.run(students.resend(BEN))
    assert error.value.status == 404 and not sends(calls)
    (tmp_path / '.env.local').write_text('')
    with pytest.raises(st.StudentError, match='SUPABASE_URL'):
        asyncio.run(students.list())


def test_routes_need_the_dashboard_token():
    from starlette.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    assert client.get('/students').status_code == 401
    assert client.post(f'/students/{ADA}/resend').status_code == 401
