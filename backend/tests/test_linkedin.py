from datetime import datetime, timedelta, timezone

import pytest

from app.services import linkedin as li
from test_campaigns import make


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def forward(self, **kw):
        self.now += timedelta(**kw)


def tracker():
    campaigns, _, _ = make()
    clock = Clock()
    return li.LinkedInTracker(campaigns, clock=clock), clock


def one(t, **kw):
    return t.add([{'name': 'Ada Obi', 'company': 'Talent Co', **kw}])['added'][0]


def test_profile_links_are_normalised_and_checked():
    assert li.profile_url('linkedin.com/in/ada-obi/?utm=x') == 'https://www.linkedin.com/in/ada-obi'
    assert li.profile_url('https://nl.linkedin.com/in/ada-obi') == 'https://www.linkedin.com/in/ada-obi'
    assert li.profile_url('') is None
    for bad in ('https://example.com/in/ada', 'https://linkedin.com.evil.test/in/ada', 'https://www.linkedin.com/feed/'):
        with pytest.raises(li.LinkedInError):
            li.profile_url(bad)


def test_the_same_profile_is_only_added_once():
    t, _ = tracker()
    out = t.add([{'name': 'Ada', 'url': 'linkedin.com/in/ada'}, {'name': 'Ada again', 'url': 'https://www.linkedin.com/in/ada/'}, {'name': 'No link'}])
    assert [p['name'] for p in out['added']] == ['Ada', 'No link'] and out['skipped'] == ['Ada again']
    with pytest.raises(li.LinkedInError):
        t.add([{'name': '  '}])


def test_each_stage_records_its_date_and_drives_what_is_due():
    t, clock = tracker()
    p = one(t)
    assert p['stage'] == 'new' and p['due'] is None
    p = t.update(p['id'], stage='requested')
    assert p['requested_at'] and p['due'] is None
    p = t.update(p['id'], stage='accepted')
    assert p['accepted_at'] and p['due'] == 'first_message'
    p = t.update(p['id'], stage='messaged')
    assert p['due'] is None
    clock.forward(days=3)
    assert t.get(p['id']) and t.list('due')['prospects'][0]['due'] == 'followup1'
    p = t.update(p['id'], stage='followup1')
    assert p['due'] is None
    clock.forward(days=4)
    assert t.view(t.get(p['id']))['due'] == 'followup2'
    p = t.update(p['id'], stage='replied')
    assert p['replied_at'] and p['due'] == 'book_call'
    assert t.update(p['id'], stage='call_booked')['due'] is None


def test_an_old_unanswered_request_should_be_withdrawn():
    t, clock = tracker()
    p = one(t, stage='requested')
    clock.forward(days=20)
    assert t.view(t.get(p['id']))['due'] is None
    clock.forward(days=1)
    assert t.view(t.get(p['id']))['due'] == 'withdraw'


def test_skipping_ahead_counts_as_accepted_and_going_back_clears_later_dates():
    t, _ = tracker()
    p = one(t, stage='requested')
    p = t.update(p['id'], stage='replied')  # they answered the note on the request
    assert p['accepted_at'] and p['replied_at'] and not p['messaged_at']
    p = t.update(p['id'], stage='requested')  # ticked the wrong person
    assert p['requested_at'] and not p['replied_at'] and not p['accepted_at']
    p = t.update(p['id'], stage='not_interested')
    assert p['closed_at'] and p['requested_at']
    assert not t.update(p['id'], stage='requested')['closed_at']


def test_limits_count_today_and_the_last_seven_days():
    t, clock = tracker()
    for i in range(3):
        one(t, name=f'Old {i}', stage='requested')
    clock.forward(days=6)
    one(t, name='Today', stage='requested')
    one(t, name='Open', channel='open', stage='messaged')
    limits = t.state()['limits']
    assert limits['requests_today'] == 1 and limits['requests_week'] == 4 and limits['open_today'] == 1
    assert limits['requests_per_week'] == 100
    clock.forward(days=2)
    assert t.state()['limits']['requests_week'] == 1


def test_rates_and_advice():
    t, _ = tracker()
    for i in range(20):
        p = one(t, name=f'P{i}', stage='requested')
        if i < 4:
            t.update(p['id'], stage='messaged')
        if i < 1:
            t.update(p['id'], stage='replied')
    s = t.state()
    assert s['total']['requests'] == 20 and s['total']['accepted'] == 4 and s['total']['acceptance_rate'] == 20.0
    assert s['total']['messaged'] == 4 and s['total']['reply_rate'] == 25.0
    assert s['people'] == 20 and s['stages']['requested'] == 16
    assert len(s['advice']) == 1 and 'accepted' in s['advice'][0]


def test_edit_delete_and_search():
    t, _ = tracker()
    a = one(t, url='linkedin.com/in/ada')
    b = one(t, name='Ben', company='Books Ltd')
    assert t.update(a['id'], note=' call Thursday ', company='Talent Group')['note'] == 'call Thursday'
    with pytest.raises(li.LinkedInError):
        t.update(b['id'], url='https://www.linkedin.com/in/ada')
    assert t.list(q='books')['total'] == 1 and t.list('all')['total'] == 2
    t.delete(b['id'])
    with pytest.raises(li.LinkedInError):
        t.get(b['id'])
    with pytest.raises(li.LinkedInError):
        t.update(a['id'], stage='nonsense')


def test_a_change_sent_later_keeps_the_time_it_was_made():
    t, clock = tracker()
    p = one(t)
    tapped = clock.now - timedelta(hours=5)
    p = t.update(p['id'], stage='requested', at=tapped)
    assert p['requested_at'] == tapped.isoformat() and p['updated_at'] == clock.now.isoformat()
    # the same change arriving twice (a replay that was interrupted) changes nothing
    assert t.update(p['id'], stage='requested', at=clock.now)['requested_at'] == tapped.isoformat()
    # text and naive values are read as UTC; skipping ahead stamps the implied acceptance with the same time
    later = (clock.now - timedelta(hours=1)).isoformat().replace('+00:00', 'Z')
    p = t.update(p['id'], stage='messaged', at=later)
    assert p['messaged_at'] == p['accepted_at'] == (clock.now - timedelta(hours=1)).isoformat()
    # a note on its own ignores the time, and leaving it out stamps now as before
    assert t.update(p['id'], note='hello', at=tapped)['messaged_at'] == p['messaged_at']
    assert t.update(p['id'], stage='followup1')['followup1_at'] == clock.now.isoformat()


def test_a_backdated_change_must_be_recent_and_not_in_the_future():
    t, clock = tracker()
    p = one(t)
    for bad in (clock.now + timedelta(hours=1), clock.now - timedelta(days=31), 'yesterday'):
        with pytest.raises(li.LinkedInError) as e:
            t.update(p['id'], stage='requested', at=bad)
        assert e.value.status == 422
    assert t.get(p['id'])['stage'] == 'new'
    # a phone clock a little ahead of the laptop is accepted and never stamps a future time
    assert t.update(p['id'], stage='requested', at=clock.now + timedelta(minutes=2))['requested_at'] == clock.now.isoformat()
    assert t.update(p['id'], stage='accepted', at=clock.now - timedelta(days=29))['accepted_at']
