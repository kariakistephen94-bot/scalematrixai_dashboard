"""Where the Email Engine sends, and when: each country's business hours, working days, and whether that is Nigerian daytime or night.

Nigeria (Lagos) is UTC+1 all year, with no daylight saving. In winter that makes it:
  UAE (UTC+4) is 3h ahead, Qatar (UTC+3) is 2h ahead, Italy (UTC+1) is the SAME time as Nigeria,
  the UK (UTC+0) is 1h behind, and the US (UTC-6 Central, UTC-5 Eastern) is 7h and 6h behind.
So the UAE, Qatar, Italy and the UK all do business during Nigeria's day, and the US during Nigeria's evening and night.
Clocks change in March and October, so every time here is worked out from the country's own timezone, never hard-coded in Nigerian time.

Pure functions only.
"""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

NIGERIA = ZoneInfo('Africa/Lagos')
MON_FRI = (0, 1, 2, 3, 4)
SUN_THU = (6, 0, 1, 2, 3)  # Qatar's working week

# code -> name, timezone, local sending window (start hour, end hour), working days (0 = Monday), session. US uses Central so it lands in business hours coast to coast.
REGIONS = {
    'ae': {'name': 'United Arab Emirates', 'tz': 'Asia/Dubai', 'window': (9.5, 16.5), 'days': MON_FRI, 'session': 'day'},
    'qa': {'name': 'Qatar', 'tz': 'Asia/Qatar', 'window': (9.5, 16.5), 'days': SUN_THU, 'session': 'day'},
    'it': {'name': 'Italy', 'tz': 'Europe/Rome', 'window': (9.5, 16.5), 'days': MON_FRI, 'session': 'day'},
    'uk': {'name': 'United Kingdom', 'tz': 'Europe/London', 'window': (9.0, 16.5), 'days': MON_FRI, 'session': 'day'},
    'us': {'name': 'United States', 'tz': 'America/Chicago', 'window': (10.0, 15.5), 'days': MON_FRI, 'session': 'night'},
    'ca': {'name': 'Canada', 'tz': 'America/Toronto', 'window': (9.5, 16.0), 'days': MON_FRI, 'session': 'night'},
}
SESSIONS = {'day': 'Day', 'night': 'Night'}
DEFAULT_DAILY_LIMIT = 75
DEFAULT_DAY_LIMIT = 45  # of the 75, at most this many go in the day session; whatever the day does not use is still available at night


def region(code):
    return REGIONS.get(code) or REGIONS['us']


def session_of(code):
    return region(code)['session']


def is_open(code, at):
    """True when it is a working day, inside business hours, where this country is."""
    info = region(code)
    local = at.astimezone(ZoneInfo(info['tz']))
    start, end = info['window']
    return local.weekday() in info['days'] and start <= local.hour + local.minute / 60 < end


def _at_hour(local_day, hour):
    return local_day.replace(hour=int(hour), minute=int(round((hour % 1) * 60)), second=0, microsecond=0)


def next_open(code, at):
    """The first moment at or after `at` when this country's business hours are open."""
    if is_open(code, at):
        return at
    info = region(code)
    local = at.astimezone(ZoneInfo(info['tz']))
    start, _ = info['window']
    for k in range(0, 10):
        candidate = _at_hour(local + timedelta(days=k), start)
        if candidate >= local and candidate.weekday() in info['days']:
            return candidate.astimezone(timezone.utc)
    return at


def window_today(code, at):
    """(opens, closes) of this country's business hours on the calendar day it is now there, as UTC, or None on a day off."""
    info = region(code)
    local = at.astimezone(ZoneInfo(info['tz']))
    if local.weekday() not in info['days']:
        return None
    start, end = info['window']
    return _at_hour(local, start).astimezone(timezone.utc), _at_hour(local, end).astimezone(timezone.utc)


def session_end(codes, session, at):
    """When today's last window in this session closes (UTC), counting only the given countries; None when none of them works today or all have closed."""
    ends = []
    for code in codes:
        if session_of(code) != session:
            continue
        window = window_today(code, at)
        if window and window[1] > at:
            ends.append(window[1])
    return max(ends) if ends else None


def nigeria_hours(code, at):
    """('09:30', '16:30') this country's sending window expressed in Nigerian time, for the day `at` falls on in that country."""
    window = window_today(code, at)
    if window is None:  # a day off: show a normal working day so the page still makes sense
        info = region(code)
        local = at.astimezone(ZoneInfo(info['tz']))
        for k in range(1, 8):
            window = window_today(code, (local + timedelta(days=k)).astimezone(timezone.utc))
            if window:
                break
    opens, closes = (w.astimezone(NIGERIA) for w in window)
    return opens.strftime('%H:%M'), closes.strftime('%H:%M')


def local_hours(code):
    start, end = region(code)['window']
    fmt = lambda h: f'{int(h):02d}:{int(round((h % 1) * 60)):02d}'
    return fmt(start), fmt(end)


def workdays_label(code):
    names = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')
    days = sorted(region(code)['days'], key=lambda d: (d + 1) % 7 if code == 'qa' else d)
    return f'{names[days[0]]}-{names[days[-1]]}'
