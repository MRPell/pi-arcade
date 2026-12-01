"""Arcade profiles M-14: the admin names every button by the letter printed on
the panel (top row Y X L, bottom row B A R), and combos already saved with
button numbers still sign in (AC-26, G-14)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from test_admin import AdminTest  # noqa: E402

PANEL = {'1': 'A', '2': 'B', '3': 'X', '4': 'Y', '5': 'L', '6': 'R'}


class PanelLettersTest(AdminTest):
    def labels(self):
        status, state = self.call('/api/cabinet')
        self.assertEqual(status, 200, state)
        return state, dict(state['inputs'])

    def test_ac26_admin_names_buttons_1_to_6_as_a_b_x_y_l_r(self):
        _, labels = self.labels()
        for button, letter in PANEL.items():
            self.assertEqual(labels[button], letter)

    def test_ac26_theo_combo_reads_left_right_left_right_a(self):
        state, labels = self.labels()
        theo = next(p for p in state['profiles']['profiles'] if p['id'] == 'theo')
        self.assertEqual([labels[i] for i in theo['combo']], ['← Left', '→ Right', '← Left', '→ Right', 'A'])

    def test_ac26_every_combo_input_has_a_label_and_coin_is_not_one(self):
        state, labels = self.labels()
        self.assertEqual([i for i, _ in state['inputs']],
                         ['up', 'down', 'left', 'right', '1', '2', '3', '4', '5', '6', 'start'])
        self.assertNotIn('coin', labels)

    def test_ac26_saved_combo_still_signs_theo_in_after_the_admin_saves(self):
        status, state = self.owner_edits(lambda p: None)
        self.assertEqual(status, 200, state)
        self.assertEqual(self.combo('theo'), ('left', 'right', 'left', 'right', '1'))
        self.assertIn('Theo', self.sign_in('theo'))

    def test_ac26_combo_entered_with_letters_signs_in_with_those_buttons(self):
        # The owner presses Y then R on the admin pad: the cabinet takes Button 4, Button 6.
        letter_to_input = {v: k for k, v in self.labels()[1].items()}
        combo = ['up', letter_to_input['Y'], letter_to_input['R']]
        status, state = self.owner_edits(lambda p: p['theo'].update(combo=combo))
        self.assertEqual(status, 200, state)
        self.assertEqual(self.combo('theo'), ('up', '4', '6'))
        self.assertIn('Theo', self.sign_in('theo'))


if __name__ == '__main__':
    unittest.main()
