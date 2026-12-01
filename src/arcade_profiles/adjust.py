"""Changes a parent makes to a profile's play from a phone (arcade-profiles
M-13, M-15): extra minutes for today, minutes taken off today, and pause /
resume. Kept in STATE_DIR/adjust.json, which the play rules
(arcade_profiles.rules) read beside the play ledger.

    {"days":   {"2026-11-30": {"theo": {"extra": 1800, "taken": 0}}},
     "paused": {"theo": {"by": "Matt", "at": 1764520000}},
     "log":    [{"at", "by", "profile", "action", "seconds"}]}

Extra and taken time belong to one day and end at midnight. A take never
goes below the time already played: only the time left at that moment is
taken. A pause lasts until a parent resumes it, across midnight. The owner's
own profile can never be changed this way.
"""
import contextlib
import datetime as dt
import fcntl
import json
import os

FILE = 'adjust.json'
LOCK = 'adjust.lock'
# Q-9: a profile gets at most this much extra play a day from the phones.
MAX_EXTRA_MINUTES = 60
MAX_TAKE_MINUTES = 240
KEEP_DAYS = 120
KEEP_LOG = 200


class AdjustError(ValueError):
    pass


class Adjustments:
    """Read-only view the rules ask: extra and taken seconds on a day, and
    whether a profile is paused."""

    def __init__(self, data=None):
        data = data if isinstance(data, dict) else {}
        self.data = {'days': data.get('days') or {}, 'paused': data.get('paused') or {},
                     'log': data.get('log') or []}

    def _day(self, pid, date):
        return self.data['days'].get(date.isoformat(), {}).get(pid, {})

    def extra(self, pid, date):
        return self._day(pid, date).get('extra', 0)

    def taken(self, pid, date):
        return self._day(pid, date).get('taken', 0)

    def paused(self, pid):
        return self.data['paused'].get(pid)


def read(directory):
    try:
        with open(os.path.join(directory, FILE)) as f:
            return Adjustments(json.load(f))
    except (OSError, ValueError):
        return Adjustments()


@contextlib.contextmanager
def _locked(directory):
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, LOCK), 'w') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        adj = read(directory)
        yield adj
        _save(directory, adj)


def _save(directory, adj):
    path = os.path.join(directory, FILE)
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(adj.data, f)
    os.replace(tmp, path)


def _prune(adj, today):
    oldest = (today - dt.timedelta(days=KEEP_DAYS)).isoformat()
    adj.data['days'] = {d: v for d, v in adj.data['days'].items() if d >= oldest}
    adj.data['log'] = adj.data['log'][-KEEP_LOG:]


def _check(profile, minutes=None, most=None):
    if profile.role == 'owner':
        raise AdjustError("%s's own account cannot be changed from a phone" % profile.name)
    if minutes is not None and (not isinstance(minutes, int) or isinstance(minutes, bool)
                                or not 1 <= minutes <= most):
        raise AdjustError('minutes must be a whole number from 1 to %d' % most)


def _change(directory, profile, by, wall, action, seconds, apply):
    now = dt.datetime.fromtimestamp(wall)
    with _locked(directory) as adj:
        result = apply(adj, now)
        adj.data['log'].append({'at': int(wall), 'by': by, 'profile': profile.id,
                                'action': action, 'seconds': result if seconds else None})
        _prune(adj, now.date())
    return result


def _day_entry(adj, pid, date):
    return adj.data['days'].setdefault(date.isoformat(), {}).setdefault(pid, {'extra': 0, 'taken': 0})


def grant(directory, profile, minutes, by, wall):
    """Give profile minutes more play today. Returns the seconds given."""
    _check(profile, minutes, MAX_EXTRA_MINUTES)

    def apply(adj, now):
        day = _day_entry(adj, profile.id, now.date())
        room = MAX_EXTRA_MINUTES * 60 - day['extra']
        if minutes * 60 > room:
            raise AdjustError('%s already has %d extra min today; at most %d a day, so up to %d more'
                              % (profile.name, day['extra'] // 60, MAX_EXTRA_MINUTES, room // 60))
        day['extra'] += minutes * 60
        return minutes * 60
    return _change(directory, profile, by, wall, 'grant', True, apply)


def take(directory, profile, minutes, by, wall, left_seconds):
    """Take minutes off profile's play today, but never more than the
    left_seconds it has now. Returns the seconds taken."""
    _check(profile, minutes, MAX_TAKE_MINUTES)
    if left_seconds is None or left_seconds < 1:
        raise AdjustError('%s has no time left today to take' % profile.name)
    seconds = min(minutes * 60, int(left_seconds))

    def apply(adj, now):
        _day_entry(adj, profile.id, now.date())['taken'] += seconds
        return seconds
    return _change(directory, profile, by, wall, 'take', True, apply)


def pause(directory, profile, by, wall):
    _check(profile)

    def apply(adj, now):
        adj.data['paused'].setdefault(profile.id, {'by': by, 'at': int(wall)})
    _change(directory, profile, by, wall, 'pause', False, apply)


def resume(directory, profile, by, wall):
    _check(profile)

    def apply(adj, now):
        adj.data['paused'].pop(profile.id, None)
    _change(directory, profile, by, wall, 'resume', False, apply)
