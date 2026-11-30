"""Small in-memory activity feed shared by the lead engines (resets when the backend restarts)."""
from collections import deque
from datetime import datetime, timezone

_events = deque(maxlen=300)


def log(source, message, level='info'):
    _events.append({'at': datetime.now(timezone.utc).isoformat(), 'source': source, 'message': message, 'level': level})


def recent(limit=100):
    return list(_events)[-limit:][::-1]
