"""The whole admin on the parents' phone site, at /admin/: only the owner's
PIN opens it, it works with arcade-profiles.enforce on or off (so the owner
can turn enforcement back on from a phone), and it changes the same
settings as the admin on the owner's computer.

Walked through the simulator, which serves the cabinet's phone site at
/phone/, so the admin is at /phone/admin/."""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from test_phone import MATT_PIN, MOM_PIN, OFF_CABINET, Phone, SimPhoneBase  # noqa: E402
from arcade_profiles import phone, settings  # noqa: E402
from arcade_profiles.profiles import COMBO_INPUT_LABELS  # noqa: E402


def theo(state):
    return next(p for p in state['profiles']['profiles'] if p['id'] == 'theo')


class PhoneAdminTest(SimPhoneBase):
    def test_the_admin_page_is_at_admin_on_the_phone_site(self):
        status, page = Phone(self.base).call('/admin/')
        self.assertEqual(status, 200)
        self.assertIn('Arcade profiles admin', page)

    def test_admin_without_the_trailing_slash_goes_to_the_page(self):
        status, page = Phone(self.base).call('/admin')      # urllib follows the redirect
        self.assertEqual(status, 200)
        self.assertIn('Arcade profiles admin', page)

    def test_a_phone_not_signed_in_gets_nothing_from_the_admin(self):
        status, body = Phone(self.base).call('/admin/api/cabinet')
        self.assertEqual(status, 401)
        self.assertTrue(body['signed_out'])
        self.assertNotIn('profiles', body)

    def test_the_owner_signed_in_on_the_phone_page_opens_the_admin(self):
        p = self.signed_in_phone(MATT_PIN)
        status, state = p.call('/admin/api/cabinet')
        self.assertEqual(status, 200, state)
        self.assertEqual(state['signed_in'], 'Matt')
        self.assertEqual(theo(state)['name'], 'Theo')
        self.assertEqual(state['inputs'], [[i, COMBO_INPUT_LABELS[i]] for i in
                                           ('up', 'down', 'left', 'right', '1', '2', '3', '4', '5', '6', 'start')])

    def test_the_wifes_pin_keeps_the_phone_page_but_not_the_admin(self):
        p = self.signed_in_phone(MOM_PIN)
        status, body = p.call('/admin/api/cabinet')
        self.assertEqual(status, 403)
        self.assertIn('owner', body['error'])
        self.assertEqual(p.call('/api/status')[0], 200)

    def test_the_phone_page_offers_the_admin_to_the_owner_only(self):
        self.assertTrue(self.signed_in_phone(MATT_PIN).call('/api/status')[1]['admin'])
        self.assertFalse(self.signed_in_phone(MOM_PIN).call('/api/status')[1]['admin'])

    def test_the_owner_signs_in_on_the_admin_page(self):
        p = Phone(self.base)
        status, state = p.call('/admin/api/signin', {'pin': MATT_PIN})
        self.assertEqual(status, 200, state)
        self.assertEqual(state['signed_in'], 'Matt')
        self.assertEqual(p.call('/admin/api/cabinet')[0], 200)

    def test_the_wife_cannot_sign_in_on_the_admin_page(self):
        p = Phone(self.base)
        status, body = p.call('/admin/api/signin', {'pin': MOM_PIN})
        self.assertEqual(status, 403)
        self.assertIn('owner', body['error'])
        self.assertEqual(p.call('/api/status')[0], 401)     # and is not left signed in

    def test_a_wrong_pin_on_the_admin_page_counts_toward_the_lockout(self):
        p = Phone(self.base)
        for _ in range(phone.MAX_TRIES):
            self.assertEqual(p.call('/admin/api/signin', {'pin': '0000'})[0], 403)
        status, body = p.call('/admin/api/signin', {'pin': MATT_PIN})
        self.assertEqual(status, 403)
        self.assertIn('Too many wrong PINs', body['error'])

    def test_the_owner_changes_a_profile_from_the_phone(self):
        p = self.signed_in_phone(MATT_PIN)
        state = p.call('/admin/api/cabinet')[1]
        theo(state)['limits']['time']['minutes'] = 45
        status, after = p.call('/admin/api/profiles', {'profiles': state['profiles']})
        self.assertEqual(status, 200, after)
        self.assertEqual(theo(after)['limits']['time']['minutes'], 45)
        saved = settings.load_raw_profiles(self.dir)
        self.assertEqual(theo({'profiles': saved})['limits']['time']['minutes'], 45)

    def test_a_bad_profile_change_writes_nothing(self):
        p = self.signed_in_phone(MATT_PIN)
        state = p.call('/admin/api/cabinet')[1]
        before = settings.load_raw_profiles(self.dir)
        theo(state)['combo'] = ['coin']
        status, body = p.call('/admin/api/profiles', {'profiles': state['profiles']})
        self.assertEqual(status, 400)
        self.assertIn('coin', body['error'])
        self.assertEqual(settings.load_raw_profiles(self.dir), before)

    def test_the_owner_sets_the_phone_pins_and_bad_score_changes_are_refused(self):
        p = self.signed_in_phone(MATT_PIN)
        status, body = p.call('/admin/api/scores', {'game': 'galaga'})
        self.assertEqual(status, 400)
        status, state = p.call('/admin/api/phone', {'parents': [
            {'id': 'owner', 'name': 'Matt', 'pin': None}, {'id': 'wife', 'name': 'Jen', 'pin': '2468'}]})
        self.assertEqual(status, 200, state)
        self.assertEqual([x['name'] for x in state['phone']], ['Matt', 'Jen'])
        self.assertEqual(Phone(self.base).sign_in('2468')[0], 200)

    def test_the_owner_signs_out_of_the_admin(self):
        p = self.signed_in_phone(MATT_PIN)
        self.assertEqual(p.call('/admin/api/signout', {})[0], 200)
        self.assertEqual(p.call('/admin/api/cabinet')[0], 401)

    def test_the_admin_answers_only_the_home_network(self):
        app = phone.PhoneApp(directory=self.dir)
        status, _, body, _ = app.handle('GET', '/admin/', {}, b'', '8.8.8.8')
        self.assertEqual(status, 403)
        status, _, body, _ = app.handle('POST', '/admin/api/signin', {}, b'{"pin": "1234"}', '8.8.8.8')
        self.assertEqual(status, 403)
        self.assertNotIn('Set-Cookie', json.dumps(body.decode()))


class PhoneAdminEnforceOffTest(SimPhoneBase):
    cabinet = OFF_CABINET

    def test_the_owner_turns_enforcement_on_from_the_phone(self):
        self.assertEqual(Phone(self.base).call('/api/status')[0], 404)   # the phone page is off
        p = Phone(self.base)
        status, state = p.call('/admin/api/signin', {'pin': MATT_PIN})
        self.assertEqual(status, 200, state)
        self.assertFalse(state['enforce'])
        status, state = p.call('/admin/api/enforce', {'enforce': True})
        self.assertEqual(status, 200, state)
        self.assertTrue(state['enforce'])
        self.assertEqual(p.call('/api/status')[0], 200)                   # and now it is on

    def test_the_owner_turns_enforcement_off_and_keeps_the_admin(self):
        p = Phone(self.base)
        p.call('/admin/api/signin', {'pin': MATT_PIN})
        p.call('/admin/api/enforce', {'enforce': True})
        status, state = p.call('/admin/api/enforce', {'enforce': False})
        self.assertEqual(status, 200, state)
        self.assertEqual(p.call('/admin/api/cabinet')[0], 200)


if __name__ == '__main__':
    unittest.main()
