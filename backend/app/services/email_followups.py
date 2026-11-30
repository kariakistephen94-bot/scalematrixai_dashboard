"""Follow-up emails for the Email Engine: when each business is due its next follow-up, and why one is stopped.

The plan is a list of days counted from the first email (default 3, 7 and 12), the same idea as the WhatsApp follow-ups. A follow-up never goes out
sooner than MIN_GAP_DAYS after the previous one, so a business that is reached late (for example after the system was off) is not hit with
follow-ups back to back. A business stops being followed up the moment it replies, bounces, opts out, or the sequence is finished.

Pure functions only: no network, no storage. The engine (email_engine.py) does the sending.
"""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

DAY_TZ = ZoneInfo('Africa/Lagos')  # the dashboard's day: a "follow-up day" is a calendar day here
DEFAULT_DAYS = [3, 7, 12]
MIN_GAP_DAYS = 3
EXPIRE_AFTER_DAYS = 21  # a business emailed this long ago is left alone, however the schedule fell

STATES = ('not_started', 'scheduled', 'due', 'blocked', 'complete', 'replied', 'bounced', 'opted_out', 'expired', 'excluded')


def parse(iso):
    if not iso:
        return None
    try:
        value = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def local_day(moment):
    return moment.astimezone(DAY_TZ).date().isoformat()


def day_end(at):
    """The first moment of the next dashboard day, as UTC."""
    local = at.astimezone(DAY_TZ)
    return (local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).astimezone(timezone.utc)


def validate_days(days):
    if not isinstance(days, list) or len(days) != 3 or any(not isinstance(d, int) or isinstance(d, bool) or d < 1 or d > 30 for d in days) or not days[0] < days[1] < days[2]:
        raise ValueError('Follow-up days must be three increasing numbers, for example 3, 7 and 12.')
    return days


def pending_due(first, days, last_sent):
    """When a follow-up planned for `days` after the first email may go out, given when the previous follow-up (if any) was sent."""
    due = first + timedelta(days=days)
    if last_sent:
        due = max(due, last_sent + timedelta(days=MIN_GAP_DAYS))
    return due


def _blocked(box):
    """Why this business's mailbox cannot send a follow-up, or ''. A follow-up goes out from the mailbox that sent the first email, so it stays in the same thread."""
    if not box:
        return 'its mailbox was removed'
    if not box.get('enabled', True):
        return 'its mailbox is switched off'
    if box.get('status') != 'connected':
        return 'its mailbox needs reconnecting'
    if not box.get('reply_tracking'):
        return 'replies cannot be tracked on its mailbox'
    return ''


def state_of(lead, plan, at, suppressed=(), box=None):
    """{'state', 'reason', 'next_n', 'due_at'} for one business.

    not_started (first email not sent) | scheduled | due | blocked (due, but cannot send) | complete (all follow-ups sent) | replied | bounced |
    opted_out | expired | excluded (a test address, or one that was skipped or refused)."""
    out = {'state': 'excluded', 'reason': '', 'next_n': None, 'due_at': None}
    if lead.get('test') or lead.get('status') in ('skip', 'bad'):
        return out
    if lead.get('status') == 'new' or not lead.get('emailed_at'):
        return {**out, 'state': 'not_started'}
    if lead.get('replied_at'):
        return {**out, 'state': 'replied'}
    if lead.get('bounced_at'):
        return {**out, 'state': 'bounced'}
    if (lead.get('email') or '').lower() in suppressed:
        return {**out, 'state': 'opted_out'}
    sent = int(lead.get('fu_sent') or 0)
    if sent >= len(plan):
        return {**out, 'state': 'complete'}
    first = parse(lead['emailed_at'])
    if first is None:
        return out
    if at > first + timedelta(days=max(EXPIRE_AFTER_DAYS, plan[-1] + 10)):
        return {**out, 'state': 'expired'}
    log = lead.get('fu_log') or []
    due = pending_due(first, plan[sent], parse(log[-1]['at']) if sent and log else None)
    reason = _blocked(box)
    state = 'blocked' if reason else 'due' if due <= at else 'scheduled'
    return {'state': state, 'reason': reason, 'next_n': sent + 1, 'due_at': due}


def steps_of(lead, plan, at, state, next_open):
    """The follow-ups one business will get: each with the day it is planned, when it was sent, or the earliest moment it can go out.

    `next_open(lead, moment)` moves a moment forward to the next time the business's local business hours are open."""
    log = {e['n']: e for e in (lead.get('fu_log') or [])}
    first = parse(lead.get('emailed_at'))
    live = state in ('scheduled', 'due')
    cancelled = state in ('replied', 'bounced', 'opted_out', 'expired')
    sent = int(lead.get('fu_sent') or 0)
    out, previous = [], parse(log[sent]['at']) if sent and sent in log else None
    for n, days in enumerate(plan, start=1):
        if n in log:
            out.append({'n': n, 'days': days, 'status': 'sent', 'sent_at': log[n]['at'], 'due_at': None, 'send_from': None})
            previous = parse(log[n]['at'])
            continue
        if first is None or state in ('not_started', 'excluded'):
            out.append({'n': n, 'days': days, 'status': 'later', 'sent_at': None, 'due_at': None, 'send_from': None})
            continue
        due = pending_due(first, days, previous)
        if cancelled:
            out.append({'n': n, 'days': days, 'status': 'cancelled', 'sent_at': None, 'due_at': due.isoformat(), 'send_from': None})
            continue
        send_from = next_open(lead, max(due, at)) if live else None
        out.append({'n': n, 'days': days, 'status': 'next' if n == sent + 1 else 'later', 'sent_at': None, 'due_at': due.isoformat(),
                    'send_from': send_from.isoformat() if send_from else None})
        previous = send_from or due
    return out
