"""The parents' phone page (arcade-profiles M-13, M-15), served by the cabinet
on the home wifi.

The owner and the owner's wife, each with their own PIN, can give a profile
extra minutes for today (up to 60 a day), take minutes off today, pause or
resume a profile's play, never for the owner's own account, and start or end
a free session, when play counts against nobody's time
(arcade_profiles.adjust, Q-9, DEC-3). Profiles, combos, hours, limits and
the two PINs (`set_parents`, through arcade_profiles.settings) are the
admin's, on the owner's computer and, for the owner's PIN only, at /admin/
here.

Apart from /admin/, it answers only while arcade-profiles.enforce is on (a 404 otherwise, as if
nothing listened), only to addresses on the home network, and only to a
phone signed in with a parent's PIN. Five wrong PINs in 10 minutes lock
signing in for 10 minutes. Changing a parent's PIN signs that parent's
phones out.

    python3 -m arcade_profiles.phone [--port 8090] [--host 0.0.0.0]

GET  /             the page
GET  /api/status   who is signed in, and every profile's time today
POST /api/signin   {"pin": "1234"}          sets the sign-in cookie
POST /api/signout
POST /api/grant    {"profile": "theo", "minutes": 30}
POST /api/take     {"profile": "theo", "minutes": 30}
POST /api/pause    {"profile": "theo"}
POST /api/resume   {"profile": "theo"}
POST /api/free     {"minutes": 60}          a free session from now, up to 240
POST /api/free-end

The owner also has the whole admin here (the page admin/index.html, as on
the owner's computer), at /admin/, signed in with the owner's PIN only. It
answers with enforce on or off, so the owner can turn enforcement back on
from a phone:

GET  /admin/              the admin page
POST /admin/api/signin    {"pin": "1234"}: the owner's PIN only; sets the sign-in cookie
POST /admin/api/signout
GET  /admin/api/cabinet   what the admin on the owner's computer shows, with "signed_in"
POST /admin/api/profiles, /enforce, /scores, /phone   as admin/server.py

The simulator serves the same app under /phone/ on its own clock (make sim).
"""
import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import adjust, play, settings
from .profiles import COMBO_INPUT_LABELS, COMBO_INPUTS
from .rules import remaining_seconds, window_at
from .session import state_dir

PORT = 8090
PARENTS_FILE = 'phone.json'
SIGNINS_FILE = 'phone-signins.json'
LOCK = 'phone.lock'
PARENT_IDS = ('owner', 'wife')
PARENT_LABELS = {'owner': 'The owner', 'wife': "The owner's wife"}
PIN = re.compile(r'^\d{4,8}$')
MAX_NAME = 20
HASH_ROUNDS = 20000
SIGNIN_DAYS = 30
MAX_TRIES = 5
LOCK_SECONDS = 600
COOKIE = 'arcade_parent'
PAGE = os.path.join(os.path.dirname(__file__), 'phone.html')
ADMIN_PAGE = os.path.join(settings.REPO_DIR, 'admin', 'index.html')
ADMIN_INPUTS = [[i, COMBO_INPUT_LABELS[i]] for i in COMBO_INPUTS]
OWNER_ONLY = 'Only the owner can change the cabinet\'s settings.'


class PhoneError(ValueError):
    pass


# -- the parents and their PINs (set from the owner's computer) ---------- #

def _hash(pin, salt):
    return hashlib.pbkdf2_hmac('sha256', pin.encode(), bytes.fromhex(salt), HASH_ROUNDS).hex()


def _read_json(path, empty):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else empty
    except (OSError, ValueError):
        return empty


def _write_json(path, data):
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(data, f)
    os.replace(tmp, path)


@contextlib.contextmanager
def _locked(directory):
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, LOCK), 'w') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def read_parents(directory):
    """{id: {"name", "salt", "hash"}} for the parents whose PIN is set."""
    data = _read_json(os.path.join(directory, PARENTS_FILE), {})
    return {pid: p for pid, p in (data.get('parents') or {}).items()
            if pid in PARENT_IDS and isinstance(p, dict) and p.get('hash')}


def parents_public(directory):
    """What the admin shows: each parent slot's name and whether its PIN is set."""
    stored = _read_json(os.path.join(directory, PARENTS_FILE), {}).get('parents') or {}
    return [{'id': pid, 'label': PARENT_LABELS[pid], 'name': (stored.get(pid) or {}).get('name', ''),
             'pin_set': bool((stored.get(pid) or {}).get('hash'))} for pid in PARENT_IDS]


def _match(parents, pin):
    for pid, p in parents.items():
        if hmac.compare_digest(_hash(pin, p['salt']), p['hash']):
            return pid
    return None


def check_parents(change):
    """A change from the admin: {"parents": [{"id", "name", "pin"}]}, pin a
    new PIN or null to keep the one set. Raises PhoneError."""
    rows = change.get('parents') if isinstance(change, dict) else None
    if not isinstance(rows, list) or not rows:
        raise PhoneError('phone parents must be a list of {"id", "name", "pin"}')
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or row.get('id') not in PARENT_IDS or row['id'] in seen:
            raise PhoneError('a phone parent is "owner" or "wife", each at most once')
        seen.add(row['id'])
        name = row.get('name')
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > MAX_NAME:
            raise PhoneError('%s needs a name of 1 to %d characters' % (PARENT_LABELS[row['id']], MAX_NAME))
        pin = row.get('pin')
        if pin is not None and (not isinstance(pin, str) or not PIN.match(pin)):
            raise PhoneError('a PIN is 4 to 8 digits')
    names = [r['name'].strip().lower() for r in rows]
    if len(set(names)) != len(names):
        raise PhoneError('the two parents need different names')
    return rows


def set_parents(directory, change):
    rows = check_parents(change)
    with _locked(directory):
        path = os.path.join(directory, PARENTS_FILE)
        stored = _read_json(path, {}).get('parents') or {}
        out = {pid: dict(p) for pid, p in stored.items() if pid in PARENT_IDS}
        for row in rows:
            entry = out.setdefault(row['id'], {})
            entry['name'] = row['name'].strip()
            if row.get('pin') is not None:
                entry['salt'] = secrets.token_hex(16)
                entry['hash'] = _hash(row['pin'], entry['salt'])
        set_pins = [(pid, p) for pid, p in out.items() if p.get('hash')]
        new_pins = {r['id']: r['pin'] for r in rows if r.get('pin') is not None}
        for pid, pin in new_pins.items():
            for other, p in set_pins:
                if other != pid and hmac.compare_digest(_hash(pin, p['salt']), p['hash']):
                    raise PhoneError('the two parents need different PINs')
        _write_json(path, {'_comment': 'Written by the admin on the owner\'s computer. '
                                       'PINs are kept hashed.', 'parents': out})


# -- signed-in phones ------------------------------------------------------ #

def _signins(directory):
    data = _read_json(os.path.join(directory, SIGNINS_FILE), {})
    return {'phones': data.get('phones') or {}, 'fails': data.get('fails') or []}


def sign_in(directory, pin, now):
    """A new phone token for the parent whose PIN this is. Raises PhoneError."""
    with _locked(directory):
        data = _signins(directory)
        data['fails'] = [t for t in data['fails'] if t > now - LOCK_SECONDS]
        if len(data['fails']) >= MAX_TRIES:
            wait = int(data['fails'][-MAX_TRIES] + LOCK_SECONDS - now + 59) // 60
            raise PhoneError('Too many wrong PINs. Try again in %d min.' % max(1, wait))
        parents = read_parents(directory)
        pid = _match(parents, pin) if isinstance(pin, str) and PIN.match(pin) else None
        if pid is None:
            data['fails'].append(now)
            _write_json(os.path.join(directory, SIGNINS_FILE), data)
            raise PhoneError('That PIN is not a parent\'s PIN.')
        token = secrets.token_urlsafe(32)
        data['phones'] = {t: p for t, p in data['phones'].items() if p['expires'] > now}
        data['phones'][token] = {'parent': pid, 'salt': parents[pid]['salt'],
                                 'expires': now + SIGNIN_DAYS * 86400}
        _write_json(os.path.join(directory, SIGNINS_FILE), data)
        return token


def signed_in(directory, token, now):
    """The parent ({"id", "name"}) a phone token belongs to, or None."""
    if not token:
        return None
    phone = _signins(directory)['phones'].get(token)
    if not phone or phone['expires'] <= now:
        return None
    parent = read_parents(directory).get(phone['parent'])
    if not parent or parent['salt'] != phone['salt']:
        return None              # the PIN was changed since
    return {'id': phone['parent'], 'name': parent['name']}


def sign_out(directory, token):
    with _locked(directory):
        data = _signins(directory)
        if data['phones'].pop(token, None) is not None:
            _write_json(os.path.join(directory, SIGNINS_FILE), data)


# -- the page's app ---------------------------------------------------------- #

def _home_network(address):
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if getattr(ip, 'ipv4_mapped', None):
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local


SIGNOUT_COOKIE = '%s=; Path=/; Max-Age=0' % COOKIE


def _signin_cookie(token):
    return '%s=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Strict' % (COOKIE, token, SIGNIN_DAYS * 86400)


def _cookie(headers, name):
    for part in (headers.get('Cookie') or '').split(';'):
        key, _, value = part.strip().partition('=')
        if key == name:
            return value
    return None


class LedgerPlays:
    """Plays from the cabinet's ledger on disk."""

    def __init__(self, directory):
        self.directory = directory

    def __call__(self):
        from .usage import read
        data = read(self.directory)
        plays = list(data.get('plays') or [])
        if data.get('open'):
            o = data['open']
            plays.append({'profile': o['profile'], 'start': o['start'], 'seconds': o.get('seconds') or 0})
        return plays, data.get('since')


class PhoneApp:
    """The phone page and its API. wall: the cabinet's clock (epoch seconds);
    plays: () -> (plays, since) from the play ledger."""

    def __init__(self, directory=None, wall=time.time, plays=None, cabinet_default=None):
        self.directory = directory or state_dir()
        self.wall = wall
        self.plays = plays or LedgerPlays(self.directory)
        self.cabinet_default = cabinet_default

    def handle(self, method, path, headers, body, client):
        """(status, content type, body bytes, extra headers)."""
        path = path.split('?', 1)[0]
        if path == '/admin' or path.startswith('/admin/'):
            if not _home_network(client):
                return self._json({'error': 'only phones on the home wifi can use this'}, 403)
            return self._admin(method, path[len('/admin'):], headers, body)
        if not settings.enforce_on(self.directory, self.cabinet_default):
            return self._json({'error': 'not found'}, 404)
        if not _home_network(client):
            return self._json({'error': 'only phones on the home wifi can use this'}, 403)
        if method == 'GET' and path in ('/', '/index.html'):
            with open(PAGE, 'rb') as f:
                return 200, 'text/html; charset=utf-8', f.read(), []
        if not path.startswith('/api/'):
            return self._json({'error': 'not found'}, 404)
        action = path[len('/api/'):]
        try:
            request = json.loads(body.decode() or '{}') if method == 'POST' else {}
        except ValueError:
            request = None
        if not isinstance(request, dict):
            return self._json({'error': 'send JSON'}, 400)
        token = _cookie(headers, COOKIE)
        now = time.time()
        if method == 'POST' and action == 'signin':
            try:
                token = sign_in(self.directory, request.get('pin'), now)
            except PhoneError as e:
                return self._json({'error': str(e)}, 403)
            cookie = _signin_cookie(token)
            return self._json(self.status(signed_in(self.directory, token, now)),
                              headers=[('Set-Cookie', cookie)])
        parent = signed_in(self.directory, token, now)
        if parent is None:
            return self._json({'error': 'Sign in with your PIN.', 'signed_out': True}, 401)
        if method == 'GET' and action == 'status':
            return self._json(self.status(parent))
        if method == 'POST' and action == 'signout':
            sign_out(self.directory, token)
            return self._json({'signed_out': True}, headers=[('Set-Cookie', SIGNOUT_COOKIE)])
        if method == 'POST' and action in ('grant', 'take', 'pause', 'resume', 'free', 'free-end'):
            try:
                message = self.change(action, parent, request)
            except adjust.AdjustError as e:
                return self._json({'error': str(e)}, 400)
            return self._json(dict(self.status(parent), message=message))
        return self._json({'error': 'not found'}, 404)

    def _admin(self, method, path, headers, body):
        """The whole admin, for the owner only, with enforce on or off."""
        if path == '':
            return 302, 'text/plain', b'', [('Location', 'admin/')]
        if method == 'GET' and path in ('/', '/index.html'):
            with open(ADMIN_PAGE, 'rb') as f:
                return 200, 'text/html; charset=utf-8', f.read(), []
        if not path.startswith('/api/'):
            return self._json({'error': 'not found'}, 404)
        action = path[len('/api/'):]
        try:
            request = json.loads(body.decode() or '{}') if method == 'POST' else {}
        except ValueError:
            request = None
        if not isinstance(request, dict):
            return self._json({'error': 'send JSON'}, 400)
        now = time.time()
        token = _cookie(headers, COOKIE)
        if method == 'POST' and action == 'signin':
            try:
                token = sign_in(self.directory, request.get('pin'), now)
            except PhoneError as e:
                return self._json({'error': str(e)}, 403)
            parent = signed_in(self.directory, token, now)
            if parent['id'] != 'owner':
                sign_out(self.directory, token)
                return self._json({'error': OWNER_ONLY}, 403)
            return self._json(self.admin_state(parent), headers=[('Set-Cookie', _signin_cookie(token))])
        parent = signed_in(self.directory, token, now)
        if parent is None:
            return self._json({'error': 'Sign in with your PIN.', 'signed_out': True}, 401)
        if parent['id'] != 'owner':
            return self._json({'error': OWNER_ONLY}, 403)
        if method == 'GET' and action == 'cabinet':
            return self._json(dict(self.admin_state(parent), inputs=ADMIN_INPUTS))
        if method != 'POST':
            return self._json({'error': 'not found'}, 404)
        if action == 'signout':
            sign_out(self.directory, token)
            return self._json({'signed_out': True}, headers=[('Set-Cookie', SIGNOUT_COOKIE)])
        if action == 'profiles':
            change = {'profiles': request.get('profiles')}
        elif action == 'enforce':
            change = {'enforce': request.get('enforce')}
        elif action == 'scores':
            game, holder = request.get('game'), request.get('holder')
            if not isinstance(game, str) or not (holder is None or isinstance(holder, str)):
                return self._json({'error': 'a score change is {"game": "<game>", '
                                            '"holder": "<profile id>" or null}'}, 400)
            change = {'scores': {game: holder}}
        elif action == 'phone':
            change = {'phone': {'parents': request.get('parents')}}
        else:
            return self._json({'error': 'not found'}, 404)
        try:
            settings.write(change, self.directory)
        except ValueError as e:            # SettingsError and ProfileError
            return self._json({'error': str(e)}, 400)
        # A changed owner PIN signs this phone out too; the page then asks for the new one.
        return self._json(self.admin_state(signed_in(self.directory, token, now) or parent))

    def admin_state(self, parent):
        return dict(settings.show(self.directory, self.cabinet_default),
                    target='this cabinet', signed_in=parent['name'])

    @staticmethod
    def _json(body, status=200, headers=()):
        return status, 'application/json', json.dumps(body).encode(), list(headers)

    def _profile(self, profiles, pid):
        profile = next((p for p in profiles if p.id == pid), None)
        if profile is None:
            raise adjust.AdjustError('no such profile')
        return profile

    def _left(self, profile, wall):
        plays, since = self.plays()
        return remaining_seconds(profile, dt.datetime.fromtimestamp(wall), plays, since,
                                 adjust.read(self.directory))

    def change(self, action, parent, request):
        wall = self.wall()
        minutes = request.get('minutes')
        by = parent['name']
        if action == 'free':
            adjust.start_free(self.directory, minutes, by, wall)
            return 'Free session until %s. Play counts against nobody\'s time.' % play.clock_time(
                dt.datetime.fromtimestamp(wall + minutes * 60))
        if action == 'free-end':
            adjust.end_free(self.directory, by, wall)
            return 'Ended the free session. Play counts again.'
        profiles = settings.load_profiles(self.directory)
        profile = self._profile(profiles, request.get('profile'))
        if action == 'grant':
            adjust.grant(self.directory, profile, minutes, by, wall)
            return 'Gave %s %d extra min for today. %s left.' % (
                profile.name, minutes, play.minutes_text(self._left(profile, wall)))
        if action == 'take':
            taken = adjust.take(self.directory, profile, minutes, by, wall,
                                self._left(profile, wall) if profile.role != 'owner' else None)
            return 'Took %s off %s\'s day. %s left.' % (
                play.minutes_text(taken), profile.name, play.minutes_text(self._left(profile, wall)))
        if action == 'pause':
            adjust.pause(self.directory, profile, by, wall)
            return 'Paused %s. No game can start until a parent resumes.' % profile.name
        adjust.resume(self.directory, profile, by, wall)
        return 'Resumed %s.' % profile.name

    def status(self, parent):
        wall = self.wall()
        now = dt.datetime.fromtimestamp(wall)
        profiles = settings.load_profiles(self.directory)
        adj = adjust.read(self.directory)
        plays, since = self.plays()
        rows = []
        for p in profiles:
            row = {'id': p.id, 'name': p.name, 'role': p.role}
            if p.role == 'owner':
                row.update(owner=True, text='No limit')
                rows.append(row)
                continue
            left = remaining_seconds(p, now, plays, since, adj)
            paused = adj.paused(p.id)
            extra = adj.extra(p.id, now.date())
            row.update(owner=False, left=left, period=play.period_text(p.limits),
                       text='%s left %s' % (play.minutes_text(left), play.period_text(p.limits)),
                       hours=play.hours_today(p, now), in_hours=window_at(p.limits, now) is not None,
                       paused=bool(paused), paused_by=paused and paused['by'],
                       extra_today=extra // 60,
                       extra_room=(adjust.MAX_EXTRA_MINUTES * 60 - extra) // 60,
                       taken_today=adj.taken(p.id, now.date()) // 60)
            rows.append(row)
        free = adj.free_now(wall)
        if free:
            free = {'until': play.clock_time(dt.datetime.fromtimestamp(free['end'])), 'by': free['by']}
        return {'free': free, 'parent': parent and parent['name'], 'admin': bool(parent) and parent['id'] == 'owner',
                'today': '%s, %s' % (now.strftime('%a %d %b'), play.clock_time(now)),
                'max_extra': adjust.MAX_EXTRA_MINUTES, 'profiles': rows}


# -- the cabinet's server ---------------------------------------------------- #

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _answer(self, method):
        length = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(length) if length else b''
        status, ctype, data, headers = self.server.app.handle(
            method, self.path, self.headers, body, self.client_address[0])
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._answer('GET')

    def do_POST(self):
        self._answer('POST')


def make_server(app, port=PORT, host='0.0.0.0'):
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.app = app
    return httpd


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--port', type=int, default=PORT)
    parser.add_argument('--host', default='0.0.0.0')
    parser.add_argument('--state-dir', default=None)
    args = parser.parse_args(argv)
    httpd = make_server(PhoneApp(args.state_dir), args.port, args.host)
    print('Arcade profiles phone page on port %d' % args.port, flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
