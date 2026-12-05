"""The screen saver with the high scores and the cabinet guide (arcade-profiles M-8).

EmulationStation's own screen saver (Coin on the home page, "launch
screensaver", or its idle timer) only dims the screen. Under profiles,
EmulationStation runs scripts/es-screensaver-start.sh and -stop.sh as its
screen saver starts and stops; they create and remove STATE_DIR/screensaver,
and arcade_profiles.hud draws this screen saver over EmulationStation while
the file is there. Any button ends EmulationStation's screen saver and this
one with it. With arcade-profiles.enforce off none of this runs: the screen
saver dims the screen as before.

The rotation: the table of every high score at once, naming who holds each,
then those of every second and third place (TABLE_SECONDS each), then the next
page of the cabinet guide (GUIDE_SECONDS), and
round again, so the scores come back often and the whole guide shows over time
(Q-6).
"""

from .scores import board_pages, board_screen

MARKER = 'screensaver'
TABLE_SECONDS = 15.0
GUIDE_SECONDS = 10.0
FOOTER = 'Press any button to return to the menu'


def _scores(score_boards, index):
    title, lines = board_screen(score_boards, index, FOOTER)
    return {'view': 'saver', 'kind': 'scores', 'title': title, 'lines': lines}


def _guide(page, index, count):
    # One width for the page's lines, so centring the lines on the screen
    # keeps the page's columns and lists lined up.
    width = max([len(line) for line in page['lines']] or [0])
    return {
        'view': 'saver', 'kind': 'guide', 'title': 'Cabinet guide: %s' % page['section'],
        'lines': [page['heading'], ''] + [line.ljust(width) for line in page['lines']]
                 + ['', 'Guide page %d of %d' % (index + 1, count), FOOTER],
        'page': index,
    }


def screen(elapsed, score_boards, guide_pages):
    """What the screen saver shows elapsed seconds after it started."""
    scores_len = len(board_pages(score_boards)) * TABLE_SECONDS
    cycle = scores_len + (GUIDE_SECONDS if guide_pages else 0)
    if not cycle:
        return {'view': 'saver', 'kind': 'empty', 'title': 'Pi Arcade',
                'lines': ['No high scores yet', '', FOOTER]}
    rounds, into = divmod(max(0.0, elapsed), cycle)
    if into < scores_len:
        return _scores(score_boards, int(into // TABLE_SECONDS))
    index = int(rounds) % len(guide_pages)
    return _guide(guide_pages[index], index, len(guide_pages))


class Watch:
    """Whether the cabinet's helper shows the screen saver: while
    EmulationStation's is on (the marker file is there), until a button
    pressed after it started. The Coin press that launched it is read after
    the marker appears, so presses are told apart by when they happened."""

    def __init__(self):
        self._started = None          # the marker's mtime
        self._dismissed = False
        self._since = 0.0             # monotonic time the rotation began

    def update(self, started, now=0.0):
        """started: the marker's mtime, or None if there is none. True if the saver shows."""
        if started != self._started:
            self._started = started
            self._dismissed = False
            self._since = now
        return self.showing

    @property
    def showing(self):
        return self._started is not None and not self._dismissed

    def press(self, at):
        """A button pressed at wall time at. True if it ended the saver."""
        if self.showing and at > self._started:
            self._dismissed = True
            return True
        return False

    def dismiss(self):
        """Ended by the cabinet itself (a switch of player over it)."""
        self._dismissed = True

    def elapsed(self, now):
        return now - self._since
