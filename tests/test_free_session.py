"""Arcade profiles free session: a parent starts one from the phone page for a
set time, and while it runs, play counts against nobody's time limit.

Walked through the simulator's HTTP server and cabinet stand-in, as
test_phone does."""

import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from test_phone import COMBOS, MATT_PIN, MOM_PIN, Phone, SimPhoneBase  # noqa: E402

from arcade_profiles import adjust, play  # noqa: E402
from arcade_profiles.profiles import load_profiles, parse_profiles  # noqa: E402
from arcade_profiles.rules import remaining_seconds  # noqa: E402

REPO = os.path.join(os.path.dirname(__file__), '..')
PROFILES = load_profiles(os.path.join(REPO, 'config', 'profiles.json'))


class FreeSessionTest(SimPhoneBase):
    def free(self, phone, minutes):
        status, body = phone.call('/api/free', {'minutes': minutes})
        self.assertEqual(status, 200, body)
        return body

    def end_free(self, phone):
        status, body = phone.call('/api/free-end', {})
        self.assertEqual(status, 200, body)
        return body

    def run_for(self, minutes):
        self.clock.advance(minutes * 60)
        with self.httpd.lock:
            self.sim.tick()
        return self.sim.view

    def use_up_theo(self):
        self.sign_in_at_cabinet('theo')
        self.play_minutes(60)
        self.assertEqual(self.sim.view, 'timeup')
        self.tap('1')
        self.clock.advance(2)
        self.tap('1')
        self.clock.advance(20)

    def to_menu(self):
        self.tap('1')
        self.clock.advance(20)
        with self.httpd.lock:
            self.sim.tick()
        self.assertEqual(self.sim.view, 'menu')

    def test_play_in_a_free_session_counts_against_nobody(self):
        p = self.signed_in_phone()
        body = self.free(p, 60)
        self.assertEqual(body['free'], {'until': '5:00 pm', 'by': 'Matt'})
        self.assertIn('until 5:00 pm', body['message'])
        self.sign_in_at_cabinet('theo')
        self.play_minutes(45)
        self.assertEqual(self.left('theo'), 60 * 60)
        self.run_for(30)                                   # the session is over
        self.assertIsNone(p.call('/api/status')[1]['free'])
        self.assertEqual(self.left('theo'), 60 * 60)       # and stays uncounted

    def test_only_the_part_of_a_game_outside_the_session_counts(self):
        self.free(self.signed_in_phone(), 30)
        self.sign_in_at_cabinet('theo')
        self.play_minutes(45)
        self.assertEqual(self.left('theo'), 45 * 60)

    def test_a_game_runs_for_the_session_and_then_the_time_left(self):
        self.free(self.signed_in_phone(), 30)
        self.sign_in_at_cabinet('theo')
        self.assertEqual(self.start_game(), 'game')
        self.assertEqual(self.run_for(89), 'game')
        self.assertEqual(self.run_for(2), 'timeup')

    def test_a_used_up_player_plays_until_the_session_ends(self):
        self.use_up_theo()
        self.free(self.signed_in_phone(), 30)
        with self.httpd.lock:
            self.sim.tick()
        self.assertEqual(self.sim.view, 'menu')
        self.assertEqual(self.start_game(), 'game')
        self.assertEqual(self.run_for(29), 'game')
        self.assertEqual(self.run_for(2), 'timeup')
        self.assertEqual(self.left('theo'), 0)
        self.to_menu()
        self.assertEqual(self.start_game(), 'refused')

    def test_starting_a_session_mid_game_stops_the_count(self):
        self.sign_in_at_cabinet('theo')
        self.assertEqual(self.start_game(), 'game')
        self.run_for(20)
        self.free(self.signed_in_phone(), 60)
        self.assertEqual(self.run_for(59), 'game')
        self.assertEqual(self.run_for(31), 'game')         # 51 of his 60 min counted
        self.assertEqual(self.run_for(10), 'timeup')

    def test_ending_a_session_early_stops_a_used_up_players_game(self):
        self.use_up_theo()
        p = self.signed_in_phone()
        self.free(p, 60)
        with self.httpd.lock:
            self.sim.tick()
        self.assertEqual(self.start_game(), 'game')
        self.assertEqual(self.run_for(10), 'game')
        body = self.end_free(p)
        self.assertIsNone(body['free'])
        self.assertEqual(self.run_for(1), 'timeup')

    def test_starting_again_sets_a_new_end(self):
        p = self.signed_in_phone()
        self.free(p, 120)
        self.assertEqual(self.free(p, 30)['free']['until'], '4:30 pm')
        self.sign_in_at_cabinet('theo')
        self.play_minutes(40)
        self.assertEqual(self.left('theo'), 50 * 60)

    def test_guest_plays_free_while_a_player_is_used_up_but_not_after(self):
        self.use_up_theo()
        self.clock.advance(200)                            # idle: back to sign-in
        with self.httpd.lock:
            self.sim.tick()
        self.free(self.signed_in_phone(), 30)
        self.sign_in_at_cabinet('guest')
        self.assertEqual(self.start_game(), 'game')
        self.assertEqual(self.run_for(25), 'game')
        self.assertEqual(self.run_for(10), 'timeup')
        self.assertEqual(self.left('guest'), 30 * 60)

    def test_the_cabinet_says_it_is_a_free_session(self):
        self.free(self.signed_in_phone(), 60)
        self.tap(*COMBOS['theo'])
        with self.httpd.lock:
            lines = self.sim.state()['screen']['lines']
        self.assertIn('Free session: time not counted (play until 6:00 pm)', lines)

    def test_a_paused_player_stays_paused(self):
        p = self.signed_in_phone()
        self.free(p, 60)
        p.call('/api/pause', {'profile': 'theo'})
        self.sign_in_at_cabinet('theo')
        self.assertEqual(self.start_game(), 'refused')

    def test_the_owners_wife_can_start_one_and_it_is_logged(self):
        self.free(self.signed_in_phone(MOM_PIN), 30)
        entry = adjust.read(self.dir).data['log'][-1]
        self.assertEqual((entry['by'], entry['action'], entry['seconds']), ('Mom', 'free', 1800))

    def test_nobody_else_can_start_or_end_one(self):
        stranger = Phone(self.base)
        self.assertEqual(stranger.call('/api/free', {'minutes': 30})[0], 401)
        self.assertEqual(stranger.call('/api/free-end', {})[0], 401)

    def test_bad_lengths_are_refused(self):
        p = self.signed_in_phone(MATT_PIN)
        for minutes in (0, 241, '30', None, True):
            status, body = p.call('/api/free', {'minutes': minutes})
            self.assertEqual(status, 400, minutes)
        status, body = p.call('/api/free-end', {})
        self.assertEqual(status, 400, body)                # none running


class FreeSessionRulesTest(unittest.TestCase):
    def test_free_play_leaves_the_whole_allowance_to_roll_over(self):
        raw = [{'id': p.id, 'name': p.name, 'role': p.role, 'combo': list(p.combo)} for p in PROFILES]
        for r in raw:
            if r['role'] != 'owner':
                r['limits'] = {'hours': {'weekdays': '15:00-20:00', 'weekends': '09:00-20:00'},
                               'time': {'minutes': 60, 'per': 'week', 'rollover': True}}
        theo = next(p for p in parse_profiles({'profiles': raw}) if p.id == 'theo')
        last = dt.datetime(2026, 11, 20, 16, 0)
        now = dt.datetime(2026, 11, 27, 16, 0)
        plays = [{'profile': 'theo', 'start': last.timestamp(), 'seconds': 3600.0}]
        adj = adjust.Adjustments({'free': [{'start': last.timestamp(),
                                            'end': last.timestamp() + 3600, 'by': 'Matt'}]})
        since = dt.datetime(2026, 11, 1).timestamp()
        self.assertEqual(remaining_seconds(theo, now, plays, since, adj), 2 * 3600)


if __name__ == '__main__':
    unittest.main()
