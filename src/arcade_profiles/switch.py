"""The switch-player action: Coin held on its own for HOLD_SECONDS.

Read on the EmulationStation menu and the welcome screen, never in a game.
Coin is never part of a sign-in combo, and holding it with anything else is a
RetroArch hotkey or the Coin + Start exit (F-2), so only Coin alone counts,
and only if it went down while nothing else was held.
"""

HOLD_SECONDS = 2.0


class CoinHold:
    def __init__(self):
        self._held = set()
        self._since = None

    def feed(self, name, pressed, now):
        if pressed:
            self._held.add(name)
            self._since = now if self._held == {'coin'} else None
        else:
            self._held.discard(name)
            if name == 'coin':
                self._since = None

    def tick(self, now):
        """True once, when Coin has been held alone for HOLD_SECONDS."""
        if self._since is not None and now - self._since >= HOLD_SECONDS:
            self._since = None
            return True
        return False

    def reset(self):
        self._held.clear()
        self._since = None
