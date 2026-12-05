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
from arcade_profiles.rules import decide, remaining_seconds  # noqa: E402

REPO = os.path.join(os.path.dirname(__file__), '..')
PROFILES = load_profiles(os.path.join(REPO, 'config', 'profiles.json'))
BY_ID = {p.id: p for p in PROFILES}
FRI_9PM = dt.datetime(2026, 11, 27, 21, 0)   # past every profile's hours (3pm-8pm)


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
        self.sim.kept_playing()
        with self.httpd.lock:
            self.sim.tick()
        return self.sim.view

    def use_up_theo(self):
        self.sign_in_at_cabinet('theo')
        self.play_minutes(60)
        self.assertEqual(self.sim.view, 'timeup')
        self.tap('1')
        self.clock.advance(2)
        self.sim.kept_playing()
        self.tap('1')
        self.clock.advance(20)
        self.sim.kept_playing()

    def to_menu(self):
        self.tap('1')
        self.clock.advance(20)
        self.sim.kept_playing()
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
        self.sim.kept_playing()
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


class FreeSessionHoursTest(FreeSessionTest):
    """AC-29 (DEC-4): a free session lifts play hours for everyone, Guest
    included, but not a pause; once it ends, a running game stops at the end
    of the profile's hours."""

    def at(self, hour, minute=0):
        self.clock.set_wall(dt.datetime(2026, 11, 27, hour, minute).timestamp())

    def screen(self):
        with self.httpd.lock:
            return self.sim.state()['screen']

    def test_ac29_play_outside_the_hours_in_a_free_session(self):
        self.at(21)
        p = self.signed_in_phone()
        self.free(p, 60)
        self.tap(*COMBOS['theo'])
        self.assertIn('Free session: time not counted (play until 10:00 pm)', self.screen()['lines'])
        self.tap('start')
        self.assertEqual(self.start_game(), 'game')
        self.assertEqual(self.run_for(30), 'game')
        self.assertEqual(self.left('theo'), 60 * 60)         # no profile's time is used
        self.assertEqual(self.left('john'), 60 * 60)
        self.assertEqual(self.left('guest'), 30 * 60)
        self.assertEqual(self.run_for(29), 'game')
        self.assertEqual(self.run_for(2), 'timeup')          # the session ended at 10 pm
        screen = self.screen()
        self.assertEqual(screen['title'], 'Time is up')
        self.assertIn("Theo's play hours are over", screen['lines'])
        self.assertIn('Next play: tomorrow at 9:00 am', screen['lines'])
        self.assertEqual(self.left('theo'), 60 * 60)
        self.to_menu()
        self.assertEqual(self.start_game(), 'refused')       # as in AC-2
        screen = self.screen()
        self.assertEqual(screen['title'], 'Not play time')
        self.assertIn('Next play: tomorrow at 9:00 am', screen['lines'])

    def test_ac29_ending_the_session_early_stops_the_game_outside_the_hours(self):
        self.at(21)
        p = self.signed_in_phone()
        self.free(p, 120)
        self.sign_in_at_cabinet('theo')
        self.assertEqual(self.start_game(), 'game')
        self.assertEqual(self.run_for(10), 'game')
        self.end_free(p)
        self.assertEqual(self.run_for(0), 'timeup')          # at the cabinet's next check
        self.assertIn("Theo's play hours are over", self.screen()['lines'])
        self.assertEqual(self.left('theo'), 60 * 60)

    def test_a_session_ending_inside_the_hours_plays_on_to_their_end(self):
        self.at(19)
        self.free(self.signed_in_phone(), 30)                # 7:00 to 7:30 pm
        self.sign_in_at_cabinet('theo')
        self.assertEqual(self.start_game(), 'game')
        self.assertEqual(self.run_for(59), 'game')           # 7:59 pm: counted since 7:30
        self.assertEqual(self.run_for(2), 'timeup')          # hours end at 8 pm
        self.assertIn("Theo's play hours are over", self.screen()['lines'])
        self.assertEqual(self.left('theo'), 30 * 60)

    def test_a_session_reaching_past_the_hours_plays_on_to_its_end(self):
        self.at(19, 30)
        self.free(self.signed_in_phone(), 60)                # 7:30 to 8:30 pm
        self.sign_in_at_cabinet('theo')
        self.assertEqual(self.start_game(), 'game')
        self.assertEqual(self.run_for(59), 'game')
        self.assertEqual(self.run_for(2), 'timeup')
        self.assertEqual(self.left('theo'), 60 * 60)

    def test_ac29_guest_plays_outside_the_hours_too(self):
        self.at(21)
        self.free(self.signed_in_phone(), 30)
        self.sign_in_at_cabinet('guest')
        self.assertEqual(self.start_game(), 'game')
        self.assertEqual(self.run_for(29), 'game')
        self.assertEqual(self.run_for(2), 'timeup')
        self.assertEqual(self.left('guest'), 30 * 60)

    def test_ac29_a_paused_player_still_cannot_play_outside_the_hours(self):
        self.at(21)
        p = self.signed_in_phone()
        self.free(p, 60)
        p.call('/api/pause', {'profile': 'theo'})
        self.sign_in_at_cabinet('theo')
        self.assertEqual(self.start_game(), 'refused')
        self.assertEqual(self.screen()['title'], 'Play is paused')

    def test_a_pause_still_stops_a_free_game_outside_the_hours(self):
        self.at(21)
        p = self.signed_in_phone()
        self.free(p, 60)
        self.sign_in_at_cabinet('theo')
        self.assertEqual(self.start_game(), 'game')
        p.call('/api/pause', {'profile': 'theo'})
        self.assertEqual(self.run_for(1), 'timeup')
        self.assertEqual(self.screen()['title'], 'Play is paused')

    def test_a_paused_player_still_stops_guest_outside_the_hours(self):
        self.at(21)
        p = self.signed_in_phone()
        self.free(p, 60)
        p.call('/api/pause', {'profile': 'john'})
        self.sign_in_at_cabinet('guest')
        self.assertEqual(self.start_game(), 'refused')

    def test_the_phone_says_hours_do_not_apply(self):
        status, page = self.signed_in_phone().call('/')
        self.assertEqual(status, 200)
        self.assertIn('Play hours do not apply; pauses still do.', page)


class FreeSessionHoursRulesTest(unittest.TestCase):
    def free(self, start, minutes):
        return adjust.Adjustments({'free': [{'start': start.timestamp(),
                                             'end': start.timestamp() + minutes * 60, 'by': 'Matt'}]})

    def test_a_free_session_lifts_the_hours_until_it_ends(self):
        d = decide(PROFILES, BY_ID['theo'], FRI_9PM, [], None, True, self.free(FRI_9PM, 60))
        self.assertTrue(d.allowed)
        self.assertEqual(d.until, dt.datetime(2026, 11, 27, 22, 0))

    def test_a_day_with_no_hours_is_free_too(self):
        raw = [{'id': p.id, 'name': p.name, 'role': p.role, 'combo': list(p.combo)} for p in PROFILES]
        for r in raw:
            if r['role'] != 'owner':
                r['limits'] = {'hours': {'weekdays': []},
                               'time': {'minutes': 60, 'per': 'day', 'rollover': False}}
        profiles = parse_profiles({'profiles': raw})
        john = next(p for p in profiles if p.id == 'john')
        d = decide(profiles, john, FRI_9PM, [], None, True, self.free(FRI_9PM, 30))
        self.assertTrue(d.allowed)
        self.assertEqual(d.until, dt.datetime(2026, 11, 27, 21, 30))

    def test_without_a_session_the_hours_hold(self):
        d = decide(PROFILES, BY_ID['theo'], FRI_9PM, [], None, True, adjust.Adjustments())
        self.assertFalse(d.allowed)
        self.assertEqual(d.reason, 'hours')
        self.assertEqual(d.next_allowed, dt.datetime(2026, 11, 28, 9, 0))

    def test_a_past_session_does_not_lift_the_hours(self):
        d = decide(PROFILES, BY_ID['theo'], FRI_9PM, [], None, True,
                   self.free(FRI_9PM - dt.timedelta(hours=1), 30))
        self.assertFalse(d.allowed)
        self.assertEqual(d.reason, 'hours')

    def test_the_clock_rule_still_holds(self):
        d = decide(PROFILES, BY_ID['theo'], FRI_9PM, [], None, False, self.free(FRI_9PM, 60))
        self.assertEqual(d.reason, 'clock')


if __name__ == '__main__':
    unittest.main()
