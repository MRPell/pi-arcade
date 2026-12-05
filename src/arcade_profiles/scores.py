"""High scores and who holds them (arcade-profiles M-4).

The games keep their own high scores: the MAME core saves each game's table in
its hi or nvram folder when the game exits, the PC ports write their own score
files, and a console game saves its records in its own save (a PlayStation
memory card, a Game Boy Advance cartridge save).
config/hiscores.json says where in those saves each game's scores are. The
cabinet notes who holds each of the top three in STATE_DIR/scores.json, the
second and third under "lower". A score the Guest profile holds can carry the
guest's own "name", which the owner gives:

    {"games": {"galaga": {"score": 12340, "holder": "theo", "set_at": 1764270000,
                          "lower": [{"score": 9000, "holder": null, "set_at": 1764270000}]}}}

Before a game (runcommand-onstart.sh) the scores are read and any new one
since the last read is noted with no holder: it was set while profiles were
off. After a game (runcommand-onend.sh) a new score is credited to the profile
that just played; one that only moved down a place keeps its holder. The owner changes a holder from their computer
(arcade_profiles.settings); nothing at the cabinet can.

An idle sign-in screen shows every top score at once, then every second and
third place (Attract).
"""

import contextlib
import fcntl
import glob
import json
import os
import re
from collections import Counter, namedtuple

from .session import state_dir

REPO_DIR = os.environ.get(
    'PI_ARCADE_DIR', os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))
PLACES = 3
GUEST_NAME_LENGTH = 8                 # the holder column of the high-score screen
PLACE_TITLES = ('High scores', '2nd highest scores', '3rd highest scores')
FILE = 'scores.json'
LOCK = 'scores.lock'
# RetroArch on the cabinet sets no savefile_directory, so each MAME core saves
# beside the roms: lr-mame2003 is the cabinet's default core, and the
# runcommand menu can switch a game to lr-mame2003-plus.
DEFAULT_HI_DIRS = ('/home/pi/RetroPie/roms/mame-libretro/mame2003/hi',
                   '/home/pi/RetroPie/roms/mame-libretro/mame2003-plus/hi')
# Numbers in a save: packed decimal (two digits a byte) with the lowest or the
# highest byte first; a screen digit a byte, lowest first; a digit in the low
# half of each byte, highest first (Williams CMOS); a plain binary number.
NUMBERS = ('bcd-le', 'bcd-be', 'tiles-le', 'nibbles-be', 'uint-le')
ENCODINGS = NUMBERS + ('psx-card', 'lbreakout2', 'spacecadet')
TILE_BLANK = 0x24
CARD_BLOCK = 8192                     # a PlayStation memory card is 16 of these
CARD_FRAME = 128                      # block 0 is a directory of these

Game = namedtuple('Game', 'rom title file offset length encoding scale entries stride best save continues per_profile')


class ScoreError(ValueError):
    pass


def hi_dirs():
    """Where the games' hiscore saves are: PI_ARCADE_HISCORE_DIR (folders
    separated by os.pathsep) or the cabinet's MAME cores' hi folders."""
    env = os.environ.get('PI_ARCADE_HISCORE_DIR')
    return env.split(os.pathsep) if env else list(DEFAULT_HI_DIRS)


def load_games(path=None):
    """{id: Game} from config/hiscores.json."""
    with open(path or os.path.join(REPO_DIR, 'config', 'hiscores.json')) as f:
        raw = json.load(f)['games']
    games = {}
    for rom, g in raw.items():
        if g['encoding'] not in ENCODINGS:
            raise ScoreError('%s: encoding must be one of %s' % (rom, ', '.join(ENCODINGS)))
        length = int(g.get('length', 0))
        games[rom] = Game(rom, g['title'], g['file'], int(g.get('offset', 0)), length, g['encoding'],
                          int(g.get('scale', 1)), int(g.get('entries', 1)),
                          int(g.get('stride', length)), g.get('best'), g.get('save'),
                          bool(g.get('continues')), g.get('per_profile'))
    return games


def _number(encoding, raw):
    if encoding == 'uint-le':
        return int.from_bytes(raw, 'little')
    if encoding in ('bcd-be', 'nibbles-be'):
        raw = raw[::-1]
    digits = []                       # lowest first
    for byte in raw:
        if encoding in ('bcd-le', 'bcd-be'):
            lo, hi = byte & 0x0F, byte >> 4
            if lo > 9 or hi > 9:
                return None
            digits += [lo, hi]
        else:
            if encoding == 'nibbles-be':
                byte &= 0x0F
            elif byte == TILE_BLANK:
                byte = 0
            if byte > 9:
                return None
            digits.append(byte)
    return sum(d * 10 ** i for i, d in enumerate(digits))


def _card_save(save, data):
    """The memory card block holding the save whose file name starts with save."""
    for slot in range(1, 16):
        frame = data[slot * CARD_FRAME:(slot + 1) * CARD_FRAME]
        if frame[:1] == b'\x51' and frame[10:].startswith(save.encode('ascii')):
            return data[slot * CARD_BLOCK:(slot + 1) * CARD_BLOCK]
    return b''


def _entry(game, encoding, data, start):
    raw = data[start:start + game.length]
    return _number(encoding, raw) if len(raw) == game.length else None


def table(game, data):
    """Every score in a game's save, highest first. Empty if none can be read."""
    if game.encoding == 'lbreakout2':
        # A header line, then name, level reached and score for each place.
        lines = data.decode('latin-1').split('\n')
        found = [int(v) for v in lines[3::3] if v.isdigit()] if lines[0] == '>>>LBreakout2' else []
    elif game.encoding == 'spacecadet':
        # An empty place holds -999.
        found = [int(v) for v in re.findall(rb'(?m)^\d+\.Score=(\d+)\s*$', data)]
    else:
        encoding = game.encoding
        if encoding == 'psx-card':
            data, encoding = _card_save(game.save, data), 'uint-le'
        found = [_entry(game, encoding, data, game.offset + i * game.stride)
                 for i in range(game.entries)]
        found = [v for v in found if v is not None]
        if game.best is not None:
            # The copy the game updates as it is played can be ahead of its table.
            best = _entry(game, encoding, data, game.best)
            if best is not None and best > max(found, default=-1):
                found.append(best)
        found = [v * game.scale for v in found]
    return sorted(found, reverse=True)


def decode(game, data):
    """The top score in a game's save, or None if it can't be read."""
    return max(table(game, data), default=None)


def max_score(game):
    """The highest score the game's save can hold."""
    return 10 ** (game.length * (2 if game.encoding == 'bcd-le' else 1)) - 1


def _put(game, data, start, score):
    digits = [int(c) for c in reversed(str(int(score)))]
    per_byte = 2 if game.encoding == 'bcd-le' else 1
    if len(digits) > game.length * per_byte:
        raise ScoreError('%s cannot hold a score of %d' % (game.title, score))
    digits += [0] * (game.length * per_byte - len(digits))
    if per_byte == 2:
        raw = bytes(digits[i] | digits[i + 1] << 4 for i in range(0, len(digits), 2))
    else:
        raw = bytes(digits)
    data[start:start + game.length] = raw


def encode(game, score, data=b''):
    """data (a hiscore save, padded as needed) with score entered in its table:
    what the game writes. Used by the simulator's stand-in games."""
    starts = [game.offset + i * game.stride for i in range(game.entries)]
    ends = starts + ([game.best] if game.best is not None else [])
    out = bytearray(bytes(data).ljust(max(ends) + game.length, b'\0'))
    held = [_entry(game, game.encoding, out, s) or 0 for s in starts]
    placed = sorted(held + [int(score)], reverse=True)[:len(starts)]
    for start, value in zip(starts, placed):
        _put(game, out, start, value)
    if game.best is not None:
        best = _entry(game, game.encoding, out, game.best) or 0
        _put(game, out, game.best, max(placed[0], best))
    return bytes(out)


def save_paths(game, directory=None):
    """Every file there is that may hold the game's top score. A MAME save is
    named relative to a core's hi folder: in directory, or else in each of
    hi_dirs(). A save outside MAME has a full path; given a directory (tests,
    the simulator) it is looked for there by name. Each profile has its own
    console saves (arcade_profiles.saves), so such a game has one per profile."""
    if not os.path.isabs(game.file):
        paths = [os.path.join(d, game.file) for d in ([directory] if directory else hi_dirs())]
    else:
        env = os.environ.get('PI_ARCADE_HISCORE_DIR')
        dirs = [directory] if directory else env.split(os.pathsep) if env else []
        name = os.path.basename(game.file)
        paths = [os.path.join(d, name) for d in dirs] or [game.file]
        if game.per_profile:
            for root in dirs or [state_dir()]:
                paths += glob.glob(os.path.join(glob.escape(root), 'saves', '*', game.per_profile,
                                                glob.escape(name)))
    return [p for p in paths if os.path.isfile(p)]


def save_path(game, directory=None):
    """The game's save written last (the core it last ran on). None if there is none."""
    found = save_paths(game, directory)
    return max(found, key=os.path.getmtime) if found else None


def _read(game, path):
    try:
        with open(path, 'rb') as f:
            return table(game, f.read())
    except OSError:
        return []


def read_places(game, directory=None):
    """The game's best scores, up to PLACES: for a game each profile saves for
    itself the best across all of them, otherwise what the save written last says."""
    if not game.per_profile:
        path = save_path(game, directory)
        found = [] if path is None else _read(game, path)
    else:
        # A memory card starts with the game's own records, so a score on
        # several saves counts once (as often as the save holding it most).
        cards = Counter()
        for path in save_paths(game, directory):
            cards |= Counter(_read(game, path))
        found = sorted(cards.elements(), reverse=True)
    # An empty lower place in a table reads as 0.
    return found[:1] + [v for v in found[1:PLACES] if v]


def read_top(game, directory=None):
    """The game's top score, or None if there is none."""
    return max(read_places(game, directory), default=None)


# -- the board: who holds each top score ------------------------------------ #

def _path(directory):
    return os.path.join(directory, FILE)


def read_board(directory):
    try:
        with open(_path(directory)) as f:
            board = json.load(f)
        return board if isinstance(board.get('games'), dict) else {'games': {}}
    except (OSError, ValueError, AttributeError):
        return {'games': {}}


def _write_board(directory, board):
    tmp = _path(directory) + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(board, f, indent=2)
        f.write('\n')
    os.replace(tmp, _path(directory))


@contextlib.contextmanager
def locked(directory):
    """The board, held exclusively against the game hooks and the admin; saved on the way out."""
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, LOCK), 'w') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        board = read_board(directory)
        before = json.dumps(board, sort_keys=True)
        yield board
        if json.dumps(board, sort_keys=True) != before:
            _write_board(directory, board)


def _held(entry):
    """A game's places on the board, first place first."""
    return [entry] + entry.get('lower', []) if entry else []


def _place(score, holder, set_at):
    return {'score': score, 'holder': holder, 'set_at': set_at}


def sync(directory, holder, wall, games=None, hiscores=None):
    """Read every game's best scores; note each new one as held by holder (a
    profile id, or None). Returns the roms whose places changed."""
    games = load_games() if games is None else games
    changed = []
    with locked(directory) as board:
        for rom, game in games.items():
            found = read_places(game, hiscores)
            if not found:
                continue
            entry = board['games'].get(rom)
            old = _held(entry)
            # A board with no lower places has never read them, so there is
            # no telling who set them.
            read_lower = entry is not None and 'lower' in entry
            places = []
            for i, score in enumerate(found):
                was = next((p for p in old if p['score'] == score), None)
                if was is not None:
                    old.remove(was)
                    places.append(dict(was))
                else:
                    by = holder if i == 0 or read_lower else None
                    places.append(_place(score, by, int(wall)))
            new = dict(places[0], lower=places[1:])
            if entry != new:
                board['games'][rom] = new
                changed.append(rom)
    return changed


def _holder(value, roles):
    """(profile id or None, the guest's name or None) from an owner's change."""
    name = None
    if isinstance(value, dict):
        value, name = value.get('holder'), value.get('name')
    if value is not None and value not in roles:
        raise ScoreError('%r is not a profile' % (value,))
    if name is not None:
        if not isinstance(name, str) or len(name.strip()) > GUEST_NAME_LENGTH \
                or not (name.strip() or ' ').isprintable():
            raise ScoreError("a guest's name is up to %d characters" % GUEST_NAME_LENGTH)
        name = name.strip() or None
        if name and roles.get(value) != 'guest':
            raise ScoreError('only a score the Guest holds takes a name')
    return value, name


def assign(directory, changes, profiles):
    """The owner's changes {rom, or "rom#2" for its second place: profile id,
    None, or {"holder": the guest's id, "name": the guest's name}}, all or
    nothing."""
    if not isinstance(changes, dict) or not changes:
        raise ScoreError('a score change is {"<game>": "<profile id>" or null}')
    roles = {p.id: p.role for p in profiles}
    with locked(directory) as board:
        targets = []
        for key, holder in changes.items():
            rom, mark, place = key.partition('#')
            held = _held(board['games'].get(rom))
            n = 1 if not mark else int(place) if place.isdigit() else 0
            if not 1 <= n <= len(held):
                raise ScoreError('there is no high score for %s on the cabinet' % key)
            targets.append((held[n - 1],) + _holder(holder, roles))
        for entry, holder, name in targets:
            entry['holder'] = holder
            entry.pop('name', None)
            if name:
                entry['name'] = name


def rows(directory, profiles, games=None, place=1):
    """Every game with a score above 0 in that place, by title, with its
    holder's name (None: no profile holds it); a guest given a name is shown by
    it, and the row says so in "guest_name"."""
    games = load_games() if games is None else games
    names = {p.id: p.name for p in profiles}
    out = []
    for rom, entry in read_board(directory)['games'].items():
        held = _held(entry)
        if rom not in games or len(held) < place or not held[place - 1].get('score'):
            continue
        score, holder = held[place - 1]['score'], held[place - 1].get('holder')
        guest_name = held[place - 1].get('name') if holder in names else None
        row = {'game': rom, 'title': games[rom].title, 'score': score,
               'holder': holder if holder in names else None,
               'holder_name': guest_name or names.get(holder)}
        if guest_name:
            row['guest_name'] = guest_name
        if games[rom].continues:
            # These games count the continues used in the score's last digit.
            row['continues'] = score % 10
        out.append(row)
    return sorted(out, key=lambda r: r['title'])


def all_rows(directory, profiles, games=None):
    """Every place of every game, by title then place; second and third places
    say which in "place"."""
    games = load_games() if games is None else games
    out = rows(directory, profiles, games)
    for n in range(2, PLACES + 1):
        out += [dict(r, place=n) for r in rows(directory, profiles, games, n)]
    return sorted(out, key=lambda r: (r['title'], r.get('place', 1)))


def boards(directory, profiles, games=None):
    """[(title, rows)] for each place any game has a score in."""
    games = load_games() if games is None else games
    found = ((title, rows(directory, profiles, games, n))
             for n, title in enumerate(PLACE_TITLES, 1))
    return [(title, r) for title, r in found if r]


def score_text(score):
    return '{:,}'.format(score)


# -- every score at once ---------------------------------------------------- #

# Lines of scores that fit the cabinet's screen; past that, a second column.
TABLE_ROWS = 24
COLUMN_GAP = '    '


def _cell(row):
    coins = row.get('continues')
    return '%-21.21s %10s  %-8.8s %-8s' % (
        row['title'], score_text(row['score']), row['holder_name'] or '-',
        '+%d coins' % coins if coins else '')


def table_pages(score_rows):
    """Every score as pages of lines, a game's title, score, holder and extra
    coins each: one column while they fit, then two side by side. The lines of
    a page are one width, so centring them keeps the columns lined up."""
    pages = []
    for start in range(0, len(score_rows), 2 * TABLE_ROWS):
        cells = [_cell(row) for row in score_rows[start:start + 2 * TABLE_ROWS]]
        if len(cells) > TABLE_ROWS:
            half = (len(cells) + 1) // 2
            right = cells[half:] + [' ' * len(cells[0])]
            cells = [a + COLUMN_GAP + b for a, b in zip(cells[:half], right)]
        pages.append(cells)
    return pages


def board_pages(score_boards):
    """[(title, lines)]: each board's pages in turn."""
    return [(title, page) for title, score_rows in score_boards for page in table_pages(score_rows)]


def board_screen(score_boards, index, footer):
    """(title, lines) of one page, ready for the screen, with how to leave."""
    pages = board_pages(score_boards)
    title, page = pages[index]
    lines = list(page)
    if len(pages) > 1:
        lines += ['', '%d of %d' % (index + 1, len(pages))]
    return title, lines + ['', footer]


class Attract:
    """An idle sign-in screen turns into the table of every high score. Any
    input brings sign-in back, and that input does nothing else."""

    IDLE_SECONDS = 30.0
    PAGE_SECONDS = 10.0

    def __init__(self, now):
        self._last_input = now
        self._since = None

    @property
    def active(self):
        return self._since is not None

    def input(self, now):
        """An input at the cabinet. True if it woke the screen (so it is not passed on)."""
        woke = self.active
        self._since = None
        self._last_input = now
        return woke

    def tick(self, now, can_show):
        """can_show: sign-in is idle (nothing entered, nobody signed in) and there are scores."""
        if not can_show:
            self._since = None
        elif self._since is None and now - self._last_input >= self.IDLE_SECONDS:
            self._since = now
        return self.active

    def screen(self, now, score_boards):
        index = int((now - self._since) // self.PAGE_SECONDS) % len(board_pages(score_boards))
        title, lines = board_screen(score_boards, index, 'Press any button to sign in')
        return {
            'view': 'scores',
            'title': title,
            'lines': lines,
            'entered': 0,
            'message': None,
        }


def signin_idle(screen):
    return screen['view'] == 'signin' and not screen['entered'] and not screen['message']
