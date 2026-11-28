"""The cabinet guide as pages of text for the screen saver (arcade-profiles M-8).

The guide is docs/cabinet-guide/guide.html, the printable guide (cabinet-guide.pdf
is printed from it), so an edit there reaches the screen saver too. Each card
of the printed guide becomes one page: a game list, a box of the controls, or
one system's game moves.

    [{'section': 'What should I play?', 'heading': 'High Score Showdown',
      'lines': ['3–10 MIN', 'One life, one number. ...', '', '* Pac-Man  ARC', ...]}]

Lines are laid out for the cabinet's console font, at most WIDTH characters.
"""

import os
import re
import textwrap
from html.parser import HTMLParser

from .settings import REPO_DIR

GUIDE = os.path.join(REPO_DIR, 'docs', 'cabinet-guide', 'guide.html')
WIDTH = 72
# A card longer than this goes on two pages, so every page fits the screen.
MAX_BODY = 23
# Characters the console font (Lat15-TerminusBold32x16) has no glyph for.
PLAIN = {'★': '*', 'α': 'Alpha'}
VOID = {'br', 'meta', 'link', 'img', 'hr', 'input'}
# Elements whose text is a word of its own, not run into the next.
SPACED = {'i', 'div', 'span', 'td', 'th', 'li', 'p', 'h4'}


class _Node:
    def __init__(self, tag, attrs, parent):
        self.tag = tag
        self.classes = set((dict(attrs).get('class') or '').split())
        self.children = []
        self.parent = parent

    def has(self, cls):
        return cls in self.classes

    def find_all(self, pred):
        for child in self.children:
            if isinstance(child, _Node):
                if pred(child):
                    yield child
                yield from child.find_all(pred)

    def find(self, pred):
        return next(self.find_all(pred), None)

    def elements(self):
        return [c for c in self.children if isinstance(c, _Node)]


class _Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = self.node = _Node('root', [], None)

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, attrs, self.node)
        self.node.children.append(node)
        if tag not in VOID:
            self.node = node

    def handle_endtag(self, tag):
        node = self.node
        while node is not self.root and node.tag != tag:
            node = node.parent
        if node is not self.root:
            self.node = node.parent

    def handle_data(self, data):
        if self.node.tag not in ('style', 'script', 'title'):
            self.node.children.append(data)


def _raw(node, skip=lambda n: False):
    out = []
    for child in node.children:
        if isinstance(child, str):
            out.append(child)
        elif child.tag == 'br':
            out.append('\n')
        elif not skip(child):
            inner = _raw(child, skip)
            out.append(' %s ' % inner if child.tag in SPACED else inner)
    return ''.join(out)


def _text(node, skip=lambda n: False):
    """The node's text: whitespace collapsed, <br> kept as a line break."""
    raw = _raw(node, skip)
    for ch, plain in PLAIN.items():
        raw = raw.replace(ch, plain)
    lines = [re.sub(r'\( ', '(', re.sub(r' ([,.;:!?)])', r'\1', ' '.join(part.split())))
             for part in raw.split('\n')]
    return '\n'.join(line for line in lines if line)


def _wrap(text, indent=''):
    out = []
    for para in text.split('\n'):
        out += textwrap.wrap(para, WIDTH, subsequent_indent=indent) or ['']
    return out


def _pairs(rows, gap='  '):
    """Two columns, the second wrapped under itself."""
    left = max(len(a) for a, _ in rows)
    out = []
    for a, b in rows:
        wrapped = textwrap.wrap(b, WIDTH - left - len(gap)) or ['']
        out.append((a.ljust(left) + gap + wrapped[0]).rstrip())
        out += [' ' * (left + len(gap)) + more for more in wrapped[1:]]
    return out


def _table(node):
    rows = [[_text(cell) for cell in tr.elements() if cell.tag in ('td', 'th')]
            for tr in node.find_all(lambda n: n.tag == 'tr')]
    widths = [max(len(row[i]) for row in rows if i < len(row)) for i in range(max(map(len, rows)))]
    return ['  '.join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in rows]


def _game_list(card):
    """A .cat card: its time, why, and each game with its system tags."""
    h2 = card.find(lambda n: n.tag == 'h2')
    em = h2.find(lambda n: n.tag == 'em')
    lines = [_text(em)] if em else []
    why = card.find(lambda n: n.has('why'))
    if why:
        lines += _wrap(_text(why))
    items = []
    for li in card.find_all(lambda n: n.tag == 'li'):
        tags = li.find(lambda n: n.has('tags'))
        name = _text(li, skip=lambda n: n.has('tags'))
        items.append((('* ' if li.has('star') else '  ') + name, _text(tags) if tags else ''))
    return _text(h2, skip=lambda n: n.tag == 'em'), lines + [''] + _pairs(items, ' ')


def _box_cards(box):
    """A .box of the controls page: a card per <h3> in it."""
    cards = []
    for child in box.elements():
        if child.tag == 'h3':
            cards.append((_text(child), []))
            continue
        if not cards:
            continue
        lines = cards[-1][1]
        if child.has('board'):
            continue                  # the paper board to write on; the saver shows the real scores
        if lines:
            lines.append('')
        if child.has('panel'):
            buttons = [_text(b) for b in child.find_all(lambda n: n.has('btn'))]
            rows = ['  '.join(buttons[i:i + 3]) for i in range(0, len(buttons), 3)]
            lines += _pairs([('Buttons' if i == 0 else '', row) for i, row in enumerate(rows)])
        elif child.tag == 'table':
            lines += _table(child)
        elif child.has('keys'):
            spans = child.elements()
            lines += _pairs([(_text(spans[i]), _text(spans[i + 1]))
                             for i in range(0, len(spans) - 1, 2)])
        else:
            lines += _wrap(_text(child))
    return cards


def _moves(sys_card):
    """A .sys card of the game moves page: each game and its moves."""
    heading = _text(sys_card.find(lambda n: n.tag == 'h3'), skip=lambda n: n.has('t'))
    lines = []
    for child in sys_card.elements():
        if child.has('sysnote'):
            lines += _wrap(_text(child)) + ['']
        elif child.has('mv'):
            name, move = child.elements()[:2]
            lines += _wrap('%s: %s' % (_text(name), _text(move)), indent='  ')
    return heading, lines


def _section(page):
    """(section title, intro lines, footer lines) of a printed page."""
    h1 = page.find(lambda n: n.tag == 'h1')
    title = _text(h1, skip=lambda n: n.tag == 'small')
    legend = page.find(lambda n: n.has('legend'))
    intro = []
    if legend is not None:
        spans = [s for s in legend.elements() if s.tag == 'span']
        intro = _wrap(' · '.join(_text(s) for s in spans) if spans else _text(legend))
    footer = page.find(lambda n: n.tag == 'footer')
    spans = footer.elements() if footer is not None else []
    return title, intro, _wrap(_text(spans[0])) if spans else []


def load_pages(path=GUIDE):
    """The guide's pages, in the printed order; [] if the guide can't be read."""
    try:
        with open(path, encoding='utf-8') as f:
            tree = _Tree()
            tree.feed(f.read())
    except OSError:
        return []
    pages = []
    for page in tree.root.find_all(lambda n: n.tag == 'section' and n.has('page')):
        section, intro, footer = _section(page)
        cards = []
        for node in page.find_all(lambda n: n.has('newbie') or n.has('cat') or n.has('box')
                                  or n.has('sys')):
            if node.has('newbie'):
                b = node.find(lambda n: n.tag == 'b')
                cards.append((_text(b), _wrap(_text(node, skip=lambda n: n is b))))
            elif node.has('cat'):
                cards.append(_game_list(node))
            elif node.has('box'):
                cards += _box_cards(node)
            else:
                cards.append(_moves(node))
        cards = [card for card in cards if card[1]]
        for i, (heading, lines) in enumerate(cards):
            body = (intro + [''] if i == 0 and intro else []) + lines
            while body and not body[-1]:
                body.pop()
            parts = [body[n:n + MAX_BODY] for n in range(0, len(body), MAX_BODY)]
            for n, part in enumerate(parts):
                while part and not part[-1]:
                    part.pop()
                pages.append({'section': section,
                              'heading': heading if len(parts) == 1
                              else '%s (%d of %d)' % (heading, n + 1, len(parts)),
                              'lines': part + ([''] + footer if footer else [])})
    return pages
