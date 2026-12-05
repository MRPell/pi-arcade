"""Idle sign-out (arcade-profiles M-10): a signed-in player who leaves the
cabinet on the menu is signed out after IDLE_SECONDS with no button, so the
next person starts at sign-in rather than as them. A game left running with no
button for GAME_IDLE_SECONDS is quit and its player signed out, and that idle
time is not counted.

The cabinet's helper over EmulationStation (arcade_profiles.hud), the welcome
screen (arcade_profiles.signin), a game's guard (arcade_profiles.gate_console)
and the simulator all count with this. The menu's count does not run during a
game: its caller touches the timer while one runs.
"""

IDLE_SECONDS = 180.0
GAME_IDLE_SECONDS = 300.0   # longer than a menu: cutscenes are watched hands off


class Idle:
    def __init__(self, now, seconds=IDLE_SECONDS):
        self.since = now        # the last button, or the start
        self.seconds = seconds

    def touch(self, now):
        """A button pressed or let go, or something that is not idle (a game)."""
        self.since = now

    def due(self, now):
        return now - self.since >= self.seconds
