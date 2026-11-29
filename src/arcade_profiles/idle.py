"""Idle sign-out (arcade-profiles M-10): a signed-in player who leaves the
cabinet on the menu is signed out after IDLE_SECONDS with no button, so the
next person starts at sign-in rather than as them.

The cabinet's helper over EmulationStation (arcade_profiles.hud), the welcome
screen (arcade_profiles.signin) and the simulator all count with this. A
running game never counts: its caller touches the timer while one runs.
"""

IDLE_SECONDS = 180.0


class Idle:
    def __init__(self, now):
        self._since = now

    def touch(self, now):
        """A button pressed or let go, or something that is not idle (a game)."""
        self._since = now

    def due(self, now):
        return now - self._since >= IDLE_SECONDS
