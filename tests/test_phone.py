"""Arcade profiles M-13 and M-15: the owner and the owner's wife change a
profile's time for today from a phone on the home wifi: extra minutes
(AC-25, Q-9), minutes taken off, pause and resume (AC-27, DEC-3); nobody
else can, the owner's own account never, and with arcade-profiles.enforce
off nothing changes (MH-1, MH-4).

Walked through the simulator's HTTP server, which serves the cabinet's phone
page (arcade_profiles.phone) at /phone/ on its own clock, with the cabinet
stand-in driven by the same buttons as the cabinet."""

import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, REPO)

from admin import server as admin  # noqa: E402
from arcade_profiles import adjust, phone, play, settings  # noqa: E402
from arcade_profiles.profiles import load_profiles, parse_profiles  # noqa: E402
from arcade_profiles.rules import decide, remaining_seconds  # noqa: E402
from sim import server  # noqa: E402
from sim.cabinet_sim import SimClock  # noqa: E402

PROFILES_JSON = os.path.join(REPO, 'config', 'profiles.json')
DEV_CABINET = os.path.join(REPO, 'config', 'cabinet.dev.json')
OFF_CABINET = os.path.join(REPO, 'config', 'cabinet.json')
COMBOS = {p.id: p.combo for p in load_profiles(PROFILES_JSON)}
FRI_4PM = dt.datetime(2026, 11, 27, 16, 0)
MATT_PIN, MOM_PIN = '1234', '5678'   # config/phone.dev.json


class Phone:
    """A phone's browser: keeps its sign-in cookie."""

    def __init__(self, base):
        self.base = base
        self.cookie = None

    def call(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + '/phone' + path, data=data,
                                     method='GET' if body is None else 'POST',
                                     headers={'Content-Type': 'application/json'})
        if self.cookie:
            req.add_header('Cookie', self.cookie)
        try:
            with urllib.request.urlopen(req) as r:
                status, headers, raw = r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            status, headers, raw = e.code, e.headers, e.read()
        set_cookie = headers.get('Set-Cookie')
        if set_cookie:
            self.cookie = set_cookie.split(';', 1)[0]
        try:
            return status, json.loads(raw.decode())
        except ValueError:
            return status, raw.decode()

    def sign_in(self, pin):
        return self.call('/api/signin', {'pin': pin})

    def profile(self, pid):
        status, body = self.call('/api/status')
        assert status == 200, body
        return next(p for p in body['profiles'] if p['id'] == pid)


class SimPhoneBase(unittest.TestCase):
    """The simulator's cabinet and phone site, driven by its buttons."""
    cabinet = DEV_CABINET

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.clock = SimClock(wall=FRI_4PM.timestamp(), mono_source=lambda: 0.0)
        self.httpd = server.make_server(0, self.cabinet, PROFILES_JSON, self.dir, clock=self.clock)
        self.base = 'http://127.0.0.1:%d' % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    @property
    def sim(self):
        return self.httpd.sim

    # -- the cabinet ---------------------------------------------------------- #

    def tap(self, *names):
        with self.httpd.lock:
            for n in names:
                self.sim.feed(n, True)
                self.sim.feed(n, False)

    def sign_in_at_cabinet(self, pid):
        self.tap(*COMBOS[pid])
        self.assertEqual(self.sim.view, 'welcome')
        self.tap('start')
        self.assertEqual(self.sim.view, 'menu')

    def start_game(self):
        self.tap('1')                     # Galaga, top of the list
        return self.sim.view

    def quit_game(self):
        with self.httpd.lock:
            self.sim.feed('coin', True)
            self.sim.feed('start', True)
            self.sim.feed('start', False)
            self.sim.feed('coin', False)

    def play_minutes(self, minutes):
        self.assertEqual(self.start_game(), 'game')
        self.clock.advance(minutes * 60)
        self.sim.kept_playing()
        with self.httpd.lock:
            self.sim.tick()
        if self.sim.view == 'game':
            self.quit_game()

    def left(self, pid):
        with self.httpd.lock:
            return next(u['left'] for u in self.sim.state()['usage'] if u['id'] == pid)

    def next_day(self):
        self.clock.set_wall(dt.datetime(2026, 11, 28, 10, 0).timestamp())   # Saturday, in hours

    def signed_in_phone(self, pin=MATT_PIN):
        p = Phone(self.base)
        status, body = p.sign_in(pin)
        self.assertEqual(status, 200, body)
        return p


class SimPhoneTest(SimPhoneBase):
    # -- AC-25: extra time for today --------------------------------------------- #

    def test_ac25_parent_grants_extra_minutes_for_today_only(self):
        self.sign_in_at_cabinet('theo')
        self.play_minutes(60)                            # stopped at his hour
        self.assertEqual(self.sim.view, 'timeup')
        self.tap('1')
        self.clock.advance(2)
        self.sim.kept_playing()
        self.tap('1')
        self.assertEqual(self.start_game(), 'refused')   # used up
        self.clock.advance(20)
        self.sim.kept_playing()

        p = self.signed_in_phone(MATT_PIN)
        status, body = p.call('/api/grant', {'profile': 'theo', 'minutes': 30})
        self.assertEqual(status, 200, body)
        self.assertIn('Gave Theo 30 extra min', body['message'])
        self.assertEqual(p.profile('theo')['left'], 30 * 60)

        with self.httpd.lock:
            self.sim.tick()
        self.assertEqual(self.sim.view, 'menu')
        self.assertEqual(self.start_game(), 'game')      # 30 more minutes today
        self.clock.advance(29 * 60)
        self.sim.kept_playing()
        with self.httpd.lock:
            self.sim.tick()
        self.assertEqual(self.sim.view, 'game')
        self.clock.advance(61)
        self.sim.kept_playing()
        with self.httpd.lock:
            self.sim.tick()
        self.assertEqual(self.sim.view, 'timeup')        # and then no more

        self.next_day()
        self.assertEqual(self.left('theo'), 60 * 60)     # his usual hour, not 90 minutes

    def test_a_parent_gives_and_takes_five_minutes(self):
        p = self.signed_in_phone(MATT_PIN)
        status, body = p.call('/api/grant', {'profile': 'theo', 'minutes': 5})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.left('theo'), 65 * 60)
        status, body = p.call('/api/take', {'profile': 'theo', 'minutes': 5})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.left('theo'), 60 * 60)

    def test_ac25_the_owners_wife_grants_with_her_own_pin(self):
        p = self.signed_in_phone(MOM_PIN)
        status, body = p.call('/api/status')
        self.assertEqual(body['parent'], 'Mom')
        status, body = p.call('/api/grant', {'profile': 'theo', 'minutes': 15})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.left('theo'), 75 * 60)
        log = adjust.read(self.dir).data['log']
        self.assertEqual(log[-1]['by'], 'Mom')

    def test_ac25_nobody_else_can_grant(self):
        stranger = Phone(self.base)
        status, body = stranger.call('/api/grant', {'profile': 'theo', 'minutes': 30})
        self.assertEqual(status, 401)                    # not signed in
        status, body = stranger.sign_in('0000')
        self.assertEqual(status, 403)                    # not a parent's PIN
        status, body = stranger.call('/api/grant', {'profile': 'theo', 'minutes': 30})
        self.assertEqual(status, 401)
        stranger.cookie = 'arcade_parent=made-up-token'
        status, body = stranger.call('/api/grant', {'profile': 'theo', 'minutes': 30})
        self.assertEqual(status, 401)
        self.assertEqual(self.left('theo'), 60 * 60)

    def test_ac25_at_most_60_extra_minutes_a_day(self):
        p = self.signed_in_phone()
        self.assertEqual(p.call('/api/grant', {'profile': 'theo', 'minutes': 45})[0], 200)
        status, body = p.call('/api/grant', {'profile': 'theo', 'minutes': 30})
        self.assertEqual(status, 400)
        self.assertIn('up to 15 more', body['error'])
        self.assertEqual(p.call('/api/grant', {'profile': 'theo', 'minutes': 15})[0], 200)
        self.assertEqual(p.profile('theo')['extra_room'], 0)
        self.assertEqual(self.left('theo'), 120 * 60)
        self.next_day()
        self.assertEqual(p.call('/api/grant', {'profile': 'theo', 'minutes': 60})[0], 200)

    def test_extra_time_given_mid_game_lengthens_it(self):
        self.sign_in_at_cabinet('theo')
        self.assertEqual(self.start_game(), 'game')
        self.clock.advance(50 * 60)
        self.sim.kept_playing()
        p = self.signed_in_phone()
        p.call('/api/grant', {'profile': 'theo', 'minutes': 30})
        self.clock.advance(20 * 60)                      # past his usual hour
        self.sim.kept_playing()
        with self.httpd.lock:
            self.sim.tick()
        self.assertEqual(self.sim.view, 'game')
        self.clock.advance(21 * 60)
        self.sim.kept_playing()
        with self.httpd.lock:
            self.sim.tick()
        self.assertEqual(self.sim.view, 'timeup')

    # -- AC-27: take time away, pause and resume ------------------------------------ #

    def test_ac27_take_pause_resume(self):
        self.sign_in_at_cabinet('theo')
        self.play_minutes(20)
        self.assertEqual(self.left('theo'), 40 * 60)

        p = self.signed_in_phone(MOM_PIN)
        status, body = p.call('/api/take', {'profile': 'theo', 'minutes': 30})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.left('theo'), 10 * 60)
        self.assertEqual(p.profile('theo')['left'], 10 * 60)

        status, body = p.call('/api/pause', {'profile': 'theo'})
        self.assertEqual(status, 200, body)
        self.assertTrue(p.profile('theo')['paused'])
        self.assertEqual(self.start_game(), 'refused')
        self.assertEqual(self.sim.notice['title'], 'Play is paused')
        with self.httpd.lock:
            self.assertEqual(self.sim.state()['view'], 'refused')
        self.clock.advance(11)
        self.sim.kept_playing()
        with self.httpd.lock:
            self.sim.tick()
        with self.httpd.lock:
            self.assertEqual(self.sim.state()['who'][1], 'Play is paused')

        status, body = p.call('/api/resume', {'profile': 'theo'})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.start_game(), 'game')      # plays again
        self.clock.advance(10 * 60 + 1)
        self.sim.kept_playing()
        with self.httpd.lock:
            self.sim.tick()
        self.assertEqual(self.sim.view, 'timeup')        # his 10 minutes

        self.next_day()
        self.assertEqual(self.left('theo'), 60 * 60)     # his usual hour

    def test_ac27_take_never_goes_below_time_played(self):
        self.sign_in_at_cabinet('theo')
        self.play_minutes(50)
        p = self.signed_in_phone()
        status, body = p.call('/api/take', {'profile': 'theo', 'minutes': 30})
        self.assertEqual(status, 200, body)
        self.assertIn('Took 10 min', body['message'])
        self.assertEqual(self.left('theo'), 0)
        status, body = p.call('/api/take', {'profile': 'theo', 'minutes': 15})
        self.assertEqual(status, 400)
        # a later grant still gives its full minutes
        p.call('/api/grant', {'profile': 'theo', 'minutes': 15})
        self.assertEqual(self.left('theo'), 15 * 60)

    def test_ac27_a_pause_lasts_past_midnight_until_resumed(self):
        p = self.signed_in_phone()
        p.call('/api/pause', {'profile': 'theo'})
        self.next_day()
        self.sign_in_at_cabinet('theo')
        self.assertEqual(self.start_game(), 'refused')
        self.assertEqual(self.sim.notice['title'], 'Play is paused')

    def test_ac27_pause_stops_a_running_game(self):
        self.sign_in_at_cabinet('theo')
        self.assertEqual(self.start_game(), 'game')
        self.clock.advance(5 * 60)
        self.sim.kept_playing()
        p = self.signed_in_phone()
        p.call('/api/pause', {'profile': 'theo'})
        with self.httpd.lock:
            self.sim.tick()
        self.assertEqual(self.sim.view, 'timeup')
        self.assertEqual(self.sim.notice['title'], 'Play is paused')
        self.assertEqual(self.left('theo'), 55 * 60)     # the 5 minutes played still count

    def test_ac27_take_mid_game_shortens_it(self):
        self.sign_in_at_cabinet('theo')
        self.assertEqual(self.start_game(), 'game')
        self.clock.advance(20 * 60)
        self.sim.kept_playing()
        p = self.signed_in_phone()
        p.call('/api/take', {'profile': 'theo', 'minutes': 30})
        self.clock.advance(9 * 60)
        self.sim.kept_playing()
        with self.httpd.lock:
            self.sim.tick()
        self.assertEqual(self.sim.view, 'game')
        self.clock.advance(61)
        self.sim.kept_playing()
        with self.httpd.lock:
            self.sim.tick()
        self.assertEqual(self.sim.view, 'timeup')

    def test_ac27_guest_cannot_play_while_a_player_is_paused(self):
        p = self.signed_in_phone()
        p.call('/api/pause', {'profile': 'theo'})
        self.sign_in_at_cabinet('guest')
        self.assertEqual(self.start_game(), 'refused')
        self.assertEqual(self.sim.notice['title'], 'Guest play is paused')
        self.assertIn('A parent paused Theo,', self.sim.notice['lines'])

    def test_ac27_the_owners_account_cannot_be_reduced_or_paused(self):
        p = self.signed_in_phone()
        for action, body in (('take', {'minutes': 30}), ('pause', {}), ('grant', {'minutes': 30})):
            status, answer = p.call('/api/' + action, dict(body, profile='matt'))
            self.assertEqual(status, 400, action)
            self.assertIn("own account cannot be changed", answer['error'])
        self.sign_in_at_cabinet('matt')
        self.assertEqual(self.start_game(), 'game')
        self.assertTrue(p.profile('matt')['owner'])

    def test_ac27_nobody_else_can_take_pause_or_resume(self):
        parent = self.signed_in_phone()
        parent.call('/api/pause', {'profile': 'john'})
        stranger = Phone(self.base)
        stranger.sign_in('9999')
        for action, body in (('take', {'minutes': 30}), ('pause', {}), ('resume', {})):
            status, _ = stranger.call('/api/' + action, dict(body, profile='theo' if action != 'resume' else 'john'))
            self.assertEqual(status, 401, action)
        self.assertEqual(self.left('theo'), 60 * 60)
        self.assertIsNone(adjust.read(self.dir).paused('theo'))
        self.assertIsNotNone(adjust.read(self.dir).paused('john'))

    # -- PINs ---------------------------------------------------------------------- #

    def test_five_wrong_pins_lock_signing_in(self):
        stranger = Phone(self.base)
        for _ in range(phone.MAX_TRIES):
            self.assertEqual(stranger.sign_in('0000')[0], 403)
        status, body = stranger.sign_in(MATT_PIN)
        self.assertEqual(status, 403)
        self.assertIn('Too many wrong PINs', body['error'])

    def test_changing_a_pin_signs_that_parents_phones_out(self):
        p = self.signed_in_phone(MATT_PIN)
        mom = self.signed_in_phone(MOM_PIN)
        settings.write({'phone': {'parents': [{'id': 'owner', 'name': 'Matt', 'pin': '4321'}]}}, self.dir)
        self.assertEqual(p.call('/api/status')[0], 401)
        self.assertEqual(mom.call('/api/status')[0], 200)
        self.assertEqual(Phone(self.base).sign_in('4321')[0], 200)
        self.assertEqual(Phone(self.base).sign_in(MATT_PIN)[0], 403)

    def test_the_page_loads(self):
        status, body = Phone(self.base).call('/')
        self.assertEqual(status, 200)
        self.assertIn('Arcade time', body)


class FlagOffPhoneTest(unittest.TestCase):
    """MH-4: with arcade-profiles.enforce off, there is no phone page."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.clock = SimClock(wall=FRI_4PM.timestamp(), mono_source=lambda: 0.0)
        self.httpd = server.make_server(0, OFF_CABINET, PROFILES_JSON, self.dir, clock=self.clock)
        self.base = 'http://127.0.0.1:%d' % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def test_flag_off_nothing_is_served(self):
        p = Phone(self.base)
        self.assertEqual(p.call('/')[0], 404)
        self.assertEqual(p.sign_in(MATT_PIN)[0], 404)
        self.assertEqual(p.call('/api/grant', {'profile': 'theo', 'minutes': 30})[0], 404)
        self.assertEqual(self.httpd.sim.view, 'menu')    # boots to EmulationStation as before
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'adjust.json')))

    def test_flag_off_the_admin_shows_no_phone_section(self):
        self.assertNotIn('phone', settings.show(self.dir))


class PhoneAppTest(unittest.TestCase):
    """The cabinet's own server, as a phone reaches it."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        server.fresh_cabinet(self.dir, DEV_CABINET, PROFILES_JSON)
        self.app = phone.PhoneApp(self.dir, wall=lambda: FRI_4PM.timestamp())

    def test_only_the_home_network_is_answered(self):
        for client in ('192.168.4.30', '10.0.0.5', '127.0.0.1', '::ffff:192.168.1.9', 'fe80::1'):
            self.assertEqual(self.app.handle('GET', '/', {}, b'', client)[0], 200, client)
        for client in ('8.8.8.8', '2001:4860::8888'):
            self.assertEqual(self.app.handle('GET', '/', {}, b'', client)[0], 403, client)

    def test_the_cabinets_server_answers(self):
        httpd = phone.make_server(self.app, port=0, host='127.0.0.1')
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        url = 'http://127.0.0.1:%d/api/signin' % httpd.server_address[1]
        req = urllib.request.Request(url, data=json.dumps({'pin': MATT_PIN}).encode(), method='POST')
        with urllib.request.urlopen(req) as r:
            self.assertIn('arcade_parent=', r.headers['Set-Cookie'])
            self.assertEqual(json.loads(r.read().decode())['parent'], 'Matt')

    def test_pins_are_kept_hashed(self):
        with open(os.path.join(self.dir, phone.PARENTS_FILE)) as f:
            raw = f.read()
        self.assertNotIn(MATT_PIN, raw)
        self.assertNotIn(MOM_PIN, raw)


class AdminPhoneTest(unittest.TestCase):
    """MH-1: the PINs are set from the owner's computer."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        server.fresh_cabinet(self.dir, DEV_CABINET, PROFILES_JSON)
        self.httpd = admin.make_server(0, admin.sim_cabinet(self.dir, 'http://x/phone/'))
        self.base = 'http://127.0.0.1:%d' % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def call(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method='GET' if body is None else 'POST',
                                     headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def test_admin_shows_and_sets_the_parents(self):
        status, body = self.call('/api/cabinet')
        self.assertEqual([(p['id'], p['name'], p['pin_set']) for p in body['phone']],
                         [('owner', 'Matt', True), ('wife', 'Mom', True)])
        self.assertEqual(body['phone_url'], 'http://x/phone/')
        status, body = self.call('/api/phone', {'parents': [
            {'id': 'owner', 'name': 'Matt', 'pin': None}, {'id': 'wife', 'name': 'Sarah', 'pin': '2468'}]})
        self.assertEqual(status, 200, body)
        self.assertEqual(body['phone'][1]['name'], 'Sarah')
        self.assertEqual(phone.sign_in(self.dir, MATT_PIN, 0) and 'ok', 'ok')   # kept
        self.assertTrue(phone.sign_in(self.dir, '2468', 0))

    def test_admin_refuses_bad_pins(self):
        for parents in ([{'id': 'wife', 'name': 'Mom', 'pin': '12'}],
                        [{'id': 'wife', 'name': 'Mom', 'pin': MATT_PIN}],
                        [{'id': 'nana', 'name': 'Nana', 'pin': '9999'}],
                        [{'id': 'wife', 'name': '', 'pin': '9999'}]):
            status, body = self.call('/api/phone', {'parents': parents})
            self.assertIn(status, (400, 502), parents)
            self.assertIn('error', body)
        self.assertTrue(phone.sign_in(self.dir, MOM_PIN, 0))     # unchanged


class RulesWithAdjustmentsTest(unittest.TestCase):
    """Extra time on a multi-day period ends at midnight when unused."""

    def test_unused_extra_time_on_a_weekly_limit_ends_at_midnight(self):
        with open(PROFILES_JSON) as f:
            raw = json.load(f)
        for p in raw['profiles']:
            if p['id'] == 'theo':
                p['limits']['time'] = {'minutes': 300, 'per': 'week', 'rollover': False}
        profiles = parse_profiles(raw)
        theo = next(p for p in profiles if p.id == 'theo')
        mon = dt.datetime(2026, 11, 23, 16, 0)
        adj = adjust.Adjustments({'days': {'2026-11-23': {'theo': {'extra': 1800, 'taken': 0}}}})
        plays = [{'profile': 'theo', 'start': mon.timestamp(), 'seconds': 600.0}]
        since = mon.timestamp() - 86400 * 30
        self.assertEqual(remaining_seconds(theo, mon, plays, since, adj), (300 + 30 - 10) * 60)
        tue = mon + dt.timedelta(days=1)
        self.assertEqual(remaining_seconds(theo, tue, plays, since, adj), (300 - 10) * 60)
        # the week used up on Monday with 20 of the 30 extra minutes: Tuesday's
        # own extra time is then all his, not eaten by Monday's extra play
        plays = [{'profile': 'theo', 'start': mon.timestamp(), 'seconds': 320 * 60.0}]
        self.assertEqual(remaining_seconds(theo, tue, plays, since, adj), 0)
        adj.data['days']['2026-11-24'] = {'theo': {'extra': 1800, 'taken': 0}}
        self.assertEqual(remaining_seconds(theo, tue, plays, since, adj), 30 * 60)

    def test_paused_refusal_says_to_ask_a_parent(self):
        profiles = load_profiles(PROFILES_JSON)
        theo = next(p for p in profiles if p.id == 'theo')
        adj = adjust.Adjustments({'paused': {'theo': {'by': 'Matt', 'at': 0}}})
        d = decide(profiles, theo, FRI_4PM, [], FRI_4PM.timestamp() - 86400, True, adj)
        self.assertEqual((d.allowed, d.reason), (False, 'paused'))
        screen = play.refusal_screen(profiles, d, FRI_4PM.timestamp())
        self.assertEqual(screen['title'], 'Play is paused')
        self.assertIn('Ask a parent to resume it.', screen['lines'])


if __name__ == '__main__':
    unittest.main()
