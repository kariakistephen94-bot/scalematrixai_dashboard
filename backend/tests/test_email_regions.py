from datetime import datetime, timezone

from app.services import email_regions as r

WINTER = datetime(2026, 11, 23, 6, 0, tzinfo=timezone.utc)  # Monday
SUMMER = datetime(2026, 6, 22, 6, 0, tzinfo=timezone.utc)


def test_the_day_and_night_sessions_the_sender_asked_for():
    assert {c for c, i in r.REGIONS.items() if i['session'] == 'day'} == {'uk', 'ae', 'qa', 'it'}
    assert {c for c, i in r.REGIONS.items() if i['session'] == 'night'} == {'us', 'ca'}


def test_italy_keeps_the_same_hours_as_nigeria_in_winter_and_an_hour_earlier_in_summer():
    # Nigeria is UTC+1 all year; Italy is UTC+1 in winter and UTC+2 in summer
    assert r.nigeria_hours('it', WINTER) == ('09:30', '16:30')
    assert r.nigeria_hours('it', SUMMER) == ('08:30', '15:30')
    assert 'de' not in r.REGIONS


def test_gulf_and_uk_and_us_hours_in_nigerian_time():
    assert r.nigeria_hours('ae', WINTER) == ('06:30', '13:30')  # Dubai is 3 hours ahead of Nigeria
    assert r.nigeria_hours('qa', WINTER) == ('07:30', '14:30')  # Doha is 2 hours ahead
    assert r.nigeria_hours('uk', WINTER) == ('10:00', '17:30')  # London is 1 hour behind in winter...
    assert r.nigeria_hours('uk', SUMMER) == ('09:00', '16:30')  # ...and level with Nigeria in summer
    assert r.nigeria_hours('us', WINTER) == ('17:00', '22:30')
    assert r.nigeria_hours('us', WINTER)[1] > r.nigeria_hours('uk', WINTER)[1], 'the US window runs later into the evening than the UK one (they overlap by half an hour)'


def test_qatar_works_sunday_to_thursday_and_the_others_monday_to_friday():
    friday, sunday = datetime(2026, 11, 27, 8, 0, tzinfo=timezone.utc), datetime(2026, 11, 22, 8, 0, tzinfo=timezone.utc)
    assert not r.is_open('qa', friday) and r.is_open('qa', sunday)
    assert r.is_open('ae', friday) and not r.is_open('ae', sunday)
    assert r.workdays_label('qa') == 'Sun-Thu' and r.workdays_label('it') == 'Mon-Fri'


def test_next_open_skips_nights_and_weekends():
    friday_evening = datetime(2026, 11, 27, 23, 0, tzinfo=timezone.utc)
    assert r.next_open('us', friday_evening) == datetime(2026, 11, 30, 16, 0, tzinfo=timezone.utc)  # Monday 10:00 Central
    assert r.next_open('us', datetime(2026, 11, 30, 17, 0, tzinfo=timezone.utc)) == datetime(2026, 11, 30, 17, 0, tzinfo=timezone.utc), 'already open'


def test_session_end_is_the_last_window_to_close_in_that_session():
    assert r.session_end(['ae', 'qa', 'it', 'uk'], 'day', WINTER) == datetime(2026, 11, 23, 16, 30, tzinfo=timezone.utc)  # the UK closes last
    assert r.session_end(['ae'], 'day', WINTER) == datetime(2026, 11, 23, 12, 30, tzinfo=timezone.utc)
    assert r.session_end(['us'], 'day', WINTER) is None
