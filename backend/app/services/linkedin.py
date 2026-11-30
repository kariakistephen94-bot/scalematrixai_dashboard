"""LinkedIn tracker: a manual log of LinkedIn outreach, one row per person, with a date for every stage.

Nothing here talks to LinkedIn. You send connection requests and messages by hand and record each step here; the tracker counts them against LinkedIn's
unofficial limits (about 100 connection requests in any 7 days), says who is due a first message or a follow-up, and works out the acceptance and reply rates.
"""
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from .tiktok import TikTokError

LinkedInError = TikTokError
LOCAL = ZoneInfo('Africa/Lagos')  # "today" follows the dashboard's own clock

# Stage -> the column that records when it happened. The order is the order a prospect moves through them.
STAGES = {
    'new': None,
    'requested': 'requested_at',
    'accepted': 'accepted_at',
    'messaged': 'messaged_at',
    'followup1': 'followup1_at',
    'followup2': 'followup2_at',
    'replied': 'replied_at',
    'call_booked': 'call_at',
    'pilot': 'pilot_at',
    'client': 'client_at',
    'not_interested': 'closed_at',
}
ORDER = list(STAGES)
CHANNELS = ('connect', 'open')  # a connection request first, or a free message to an open profile

# LinkedIn publishes no limits. These are the conservative figures outreach tools report for a warmed-up profile.
WEEKLY_REQUESTS = 100
DAILY_REQUESTS = 20
DAILY_OPEN_MESSAGES = 20
FOLLOWUP1_DAYS = 3   # days after the first message
FOLLOWUP2_DAYS = 7   # days after the first message
STALE_REQUEST_DAYS = 21
MAX_BACKDATE_DAYS = 30  # how far back an offline change may be dated when it is sent later
MIN_SAMPLE = 20      # rates below this many people say nothing yet
LOW_ACCEPTANCE = 25
LOW_REPLY = 6

SCHEMA = '''
CREATE TABLE IF NOT EXISTS linkedin_prospects (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, company TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '', url TEXT,
  niche TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '', channel TEXT NOT NULL DEFAULT 'connect', stage TEXT NOT NULL DEFAULT 'new',
  requested_at TEXT, accepted_at TEXT, messaged_at TEXT, followup1_at TEXT, followup2_at TEXT, replied_at TEXT, call_at TEXT, pilot_at TEXT, client_at TEXT, closed_at TEXT,
  note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS linkedin_prospects_url ON linkedin_prospects(url) WHERE url IS NOT NULL;
CREATE INDEX IF NOT EXISTS linkedin_prospects_stage ON linkedin_prospects(stage);
'''


def profile_url(value):
    """A LinkedIn profile address in one fixed form, so the same person is never added twice. None when empty; an error when it is not LinkedIn."""
    text = (value or '').strip()
    if not text:
        return None
    parsed = urlparse(text if '://' in text else f'https://{text}')
    host = (parsed.hostname or '').lower()
    path = re.sub(r'/+$', '', parsed.path)
    if not (host == 'linkedin.com' or host.endswith('.linkedin.com')) or not re.match(r'^/(in|sales/lead|sales/people|company)/[^/]+', path):
        raise LinkedInError('The profile link must be a linkedin.com profile address.', 422)
    return f'https://www.linkedin.com{path}'


def rate(part, whole):
    return round(100 * part / whole, 1) if whole else None


class LinkedInTracker:
    def __init__(self, campaigns, clock=None):
        self.campaigns = campaigns
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        with campaigns.mu:
            campaigns.db.executescript(SCHEMA)
            campaigns.db.commit()

    @property
    def q(self):
        return self.campaigns.q

    @property
    def x(self):
        return self.campaigns.x

    def stamp(self, when=None):
        return (when or self.clock()).astimezone(timezone.utc).isoformat()

    def day_start(self):
        """The start of today on the dashboard's clock, as a UTC timestamp string."""
        local = self.clock().astimezone(LOCAL).replace(hour=0, minute=0, second=0, microsecond=0)
        return self.stamp(local)

    # ---------------- adding and changing ----------------
    def add(self, items):
        """Add people. Returns what was added and what was skipped because that profile is already tracked."""
        added, skipped = [], []
        for item in items:
            name = re.sub(r'\s+', ' ', item.get('name') or '').strip()
            if not name:
                raise LinkedInError('Every person needs a name.', 422)
            channel = item.get('channel') or 'connect'
            if channel not in CHANNELS:
                raise LinkedInError('Reach them by a connection request or an open-profile message.', 422)
            url = profile_url(item.get('url'))
            if url and self.q('SELECT 1 FROM linkedin_prospects WHERE url = ?', url):
                skipped.append(name)
                continue
            now = self.stamp()
            self.x('INSERT INTO linkedin_prospects (name, company, title, url, niche, location, channel, note, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)',
                   name[:120], (item.get('company') or '').strip()[:120], (item.get('title') or '').strip()[:120], url, (item.get('niche') or '').strip()[:80],
                   (item.get('location') or '').strip()[:80], channel, (item.get('note') or '').strip()[:500], now, now)
            row = self.q('SELECT * FROM linkedin_prospects ORDER BY id DESC LIMIT 1')[0]
            stage = item.get('stage') or 'new'
            added.append(self.update(row['id'], stage=stage) if stage != 'new' else self.view(row))
        return {'added': added, 'skipped': skipped}

    def get(self, prospect_id):
        rows = self.q('SELECT * FROM linkedin_prospects WHERE id = ?', prospect_id)
        if not rows:
            raise LinkedInError('That person is not in the tracker.', 404)
        return rows[0]

    def update(self, prospect_id, stage=None, at=None, **fields):
        """`at` is optional: when a stage change was made earlier (ticked offline, sent later), the time it was really made."""
        row = self.get(prospect_id)
        when = self.happened(at)
        changes = {}
        for key, limit in (('name', 120), ('company', 120), ('title', 120), ('niche', 80), ('location', 80), ('note', 500)):
            if fields.get(key) is not None:
                changes[key] = fields[key].strip()[:limit]
        if 'name' in changes and not changes['name']:
            raise LinkedInError('Every person needs a name.', 422)
        if fields.get('channel') is not None:
            if fields['channel'] not in CHANNELS:
                raise LinkedInError('Reach them by a connection request or an open-profile message.', 422)
            changes['channel'] = fields['channel']
        if fields.get('url') is not None:
            url = profile_url(fields['url'])
            if url and self.q('SELECT 1 FROM linkedin_prospects WHERE url = ? AND id != ?', url, prospect_id):
                raise LinkedInError('That profile is already in the tracker.', 409)
            changes['url'] = url
        if stage is not None and stage != row['stage']:
            if stage not in STAGES:
                raise LinkedInError('Unknown stage.', 422)
            changes.update(self.stage_changes({**row, **changes}, stage, when))
        if changes:
            changes['updated_at'] = self.stamp()
            self.x(f'UPDATE linkedin_prospects SET {", ".join(f"{k} = ?" for k in changes)} WHERE id = ?', *changes.values(), prospect_id)
        return self.view(self.get(prospect_id))

    def happened(self, at):
        """Checks a caller-supplied time for a stage change: not in the future (five minutes of clock drift allowed) and not older than MAX_BACKDATE_DAYS."""
        if at is None:
            return None
        if isinstance(at, str):
            try:
                at = datetime.fromisoformat(at.replace('Z', '+00:00'))
            except ValueError:
                raise LinkedInError('The time of the change is not a valid date.', 422)
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        now = self.clock()
        if at > now + timedelta(minutes=5):
            raise LinkedInError('The time of the change is in the future.', 422)
        if at < now - timedelta(days=MAX_BACKDATE_DAYS):
            raise LinkedInError(f'The time of the change is more than {MAX_BACKDATE_DAYS} days old.', 422)
        return min(at, now)

    def stage_changes(self, row, stage, when=None):
        """Moving forward records today's date for the new stage. Moving back (a correction) clears the dates of the stages that have not happened after all."""
        now = self.stamp(when)
        changes = {'stage': stage}
        if stage == 'not_interested':
            changes['closed_at'] = now
            return changes
        changes['closed_at'] = None
        position = ORDER.index(stage)
        for later in ORDER[position + 1:-1]:
            changes[STAGES[later]] = None
        column = STAGES[stage]
        if column and not row[column]:
            changes[column] = now
        # Someone who is talking to you has accepted the request, even if that step was never ticked.
        if row['channel'] == 'connect' and position > ORDER.index('accepted') and row['requested_at'] and not row['accepted_at']:
            changes['accepted_at'] = now
        return changes

    def delete(self, prospect_id):
        self.get(prospect_id)
        self.x('DELETE FROM linkedin_prospects WHERE id = ?', prospect_id)
        return {'deleted': prospect_id}

    # ---------------- what to do next ----------------
    def due(self, row):
        """The one thing this person is waiting on from you, or None."""
        now = self.clock()

        def days_since(column):
            return (now - datetime.fromisoformat(row[column])).days if row[column] else 0

        stage = row['stage']
        if stage == 'accepted':
            return 'first_message'
        if stage == 'messaged' and days_since('messaged_at') >= FOLLOWUP1_DAYS:
            return 'followup1'
        if stage == 'followup1' and days_since('messaged_at') >= FOLLOWUP2_DAYS:
            return 'followup2'
        if stage == 'replied':
            return 'book_call'
        if stage == 'requested' and days_since('requested_at') >= STALE_REQUEST_DAYS:
            return 'withdraw'
        return None

    def view(self, row):
        return {**row, 'due': self.due(row)}

    def list(self, stage='', q='', offset=0, limit=25):
        where, args = [], []
        if stage and stage not in ('all', 'due'):
            where.append('stage = ?')
            args.append(stage)
        if q:
            where.append("(name || ' ' || company || ' ' || title || ' ' || niche || ' ' || location) LIKE ?")
            args.append(f'%{q}%')
        clause = ('WHERE ' + ' AND '.join(where)) if where else ''
        rows = [self.view(r) for r in self.q(f'SELECT * FROM linkedin_prospects {clause} ORDER BY updated_at DESC, id DESC', *args)]
        if stage == 'due':
            rows = [r for r in rows if r['due']]
        return {'total': len(rows), 'prospects': rows[offset:offset + limit]}

    # ---------------- numbers ----------------
    def state(self):
        rows = self.q('SELECT * FROM linkedin_prospects')
        today, week = self.day_start(), self.stamp(self.clock() - timedelta(days=7))

        def since(column, start, channel=None):
            return sum(1 for r in rows if r[column] and r[column] >= start and (channel is None or r['channel'] == channel))

        def numbers(start=''):
            requests = [r for r in rows if r['channel'] == 'connect' and r['requested_at'] and r['requested_at'] >= start]
            talked = [r for r in rows if (r['messaged_at'] or r['replied_at']) and (r['messaged_at'] or r['replied_at']) >= start]
            return {
                'requests': len(requests),
                'accepted': sum(1 for r in requests if r['accepted_at']),
                'acceptance_rate': rate(sum(1 for r in requests if r['accepted_at']), len(requests)),
                'messaged': len(talked),
                'replied': sum(1 for r in talked if r['replied_at']),
                'reply_rate': rate(sum(1 for r in talked if r['replied_at']), len(talked)),
                'calls': sum(1 for r in rows if r['call_at'] and r['call_at'] >= start),
                'pilots': sum(1 for r in rows if r['pilot_at'] and r['pilot_at'] >= start),
                'clients': sum(1 for r in rows if r['client_at'] and r['client_at'] >= start),
            }

        total = numbers()
        advice = []
        if total['requests'] >= MIN_SAMPLE and total['acceptance_rate'] < LOW_ACCEPTANCE:
            advice.append(f"Only {total['acceptance_rate']}% of your requests are accepted. Change who you target or tidy your profile before sending more.")
        elif total['messaged'] >= MIN_SAMPLE and total['reply_rate'] < LOW_REPLY:
            advice.append(f"People accept but only {total['reply_rate']}% reply. Change the message, not the targeting.")
        due = {}
        for r in rows:
            action = self.due(r)
            if action:
                due[action] = due.get(action, 0) + 1
        return {
            'limits': {
                'requests_today': since('requested_at', today, 'connect'), 'requests_per_day': DAILY_REQUESTS,
                'requests_week': since('requested_at', week, 'connect'), 'requests_per_week': WEEKLY_REQUESTS,
                'open_today': sum(1 for r in rows if r['channel'] == 'open' and r['messaged_at'] and r['messaged_at'] >= today), 'open_per_day': DAILY_OPEN_MESSAGES,
            },
            'total': total,
            'week': numbers(week),
            'stages': {s: sum(1 for r in rows if r['stage'] == s) for s in ORDER},
            'people': len(rows),
            'due': due,
            'due_total': sum(due.values()),
            'advice': advice,
            'followup_days': [FOLLOWUP1_DAYS, FOLLOWUP2_DAYS],
        }
