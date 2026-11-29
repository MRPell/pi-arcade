"""Text drawn over EmulationStation on the cabinet's screen.

EmulationStation keeps the screen while it runs, so the who-is-playing bar and
the switch-player sign-in (arcade_profiles.hud) are drawn on a VideoCore
dispmanx layer above it, the way RetroPie's own overlay tools do it. Text uses
the console's PSF font (the one the sign-in console uses, MH-7), so nothing
beyond Raspbian's own libbcm_host is needed.

load_psf and draw_text are plain Python and run anywhere; Layer needs the Pi.
"""

import ctypes
import gzip
import struct
from collections import namedtuple

FONT = '/usr/share/consolefonts/Lat15-TerminusBold32x16.psf.gz'

Font = namedtuple('Font', 'width height glyphs unicode')

PSF1_MAGIC = b'\x36\x04'
PSF2_MAGIC = 0x864ab572

# RGB565 colours.
PHOSPHOR = 0xD7BC     # the simulator's #d7f5e3
SCREEN = 0x0841       # near black
BAR_BG = 0x10A3       # dark slate


def load_psf(path=FONT):
    """A PSF1 or PSF2 console font: glyph bitmaps and its unicode table."""
    opener = gzip.open if path.endswith('.gz') else open
    with opener(path, 'rb') as f:
        data = f.read()
    if data[:2] == PSF1_MAGIC:
        mode, size = data[2], data[3]
        count = 512 if mode & 1 else 256
        width, height, row_bytes, offset = 8, size, 1, 4
        glyph_size = size
        table = data[offset + count * glyph_size:] if mode & 2 else b''
        unicode = _psf1_table(table, count)
    else:
        magic, _, header, flags, count, glyph_size, height, width = struct.unpack('<8I', data[:32])
        if magic != PSF2_MAGIC:
            raise ValueError('%s: not a PSF font' % path)
        row_bytes, offset = (width + 7) // 8, header
        table = data[offset + count * glyph_size:] if flags & 1 else b''
        unicode = _psf2_table(table, count)
    glyphs = [data[offset + i * glyph_size:offset + (i + 1) * glyph_size] for i in range(count)]
    return Font(width, height, [_rows(g, width, height, row_bytes) for g in glyphs], unicode)


def _rows(glyph, width, height, row_bytes):
    """Each pixel row of a glyph as a tuple of on/off pixels."""
    out = []
    for r in range(height):
        bits = int.from_bytes(glyph[r * row_bytes:(r + 1) * row_bytes], 'big')
        total = row_bytes * 8
        out.append(tuple(bool(bits >> (total - 1 - c) & 1) for c in range(width)))
    return out


def _psf1_table(table, count):
    out, glyph, i = {}, 0, 0
    while glyph < count and i + 1 < len(table):
        (code,) = struct.unpack('<H', table[i:i + 2])
        i += 2
        if code == 0xFFFF:
            glyph += 1
        elif code != 0xFFFE:
            out.setdefault(chr(code), glyph)
    return out


def _psf2_table(table, count):
    out = {}
    for glyph, entry in enumerate(table.split(b'\xff')[:count]):
        text = entry.split(b'\xfe')[0].decode('utf-8', 'ignore')
        for ch in text:
            out.setdefault(ch, glyph)
    return out


def _glyph(font, ch):
    if font.unicode:
        return font.unicode.get(ch, font.unicode.get('?', 0))
    return ord(ch) if ord(ch) < len(font.glyphs) else ord('?')


def draw_text(font, lines, width, height, fg=PHOSPHOR, bg=SCREEN, line_cache=None):
    """lines (already laid out, one per text row) as a width x height RGB565 image.

    line_cache, a dict kept by the caller, holds each line's pixels between
    calls, so redrawing a screen where one line changed costs one line."""
    fg_px, bg_px = struct.pack('<H', fg), struct.pack('<H', bg)
    cache = {}
    if line_cache is None:
        line_cache = {}

    def glyph_row(ch, r):
        key = (ch, r)
        if key not in cache:
            row = font.glyphs[_glyph(font, ch)][r]
            cache[key] = b''.join(fg_px if on else bg_px for on in row)
        return cache[key]

    cols = width // font.width
    pad = bg_px * (width - cols * font.width)
    blank = bg_px * width
    out = []
    rows = height // font.height
    for line in lines[:rows]:
        line = line[:cols].ljust(cols)
        key = (line, fg, bg, width)
        if key not in line_cache:
            line_cache[key] = b''.join(b''.join(glyph_row(ch, r) for ch in line) + pad
                                       for r in range(font.height))
        out.append(line_cache[key])
    out.append(blank * (height - min(len(lines), rows) * font.height))
    return b''.join(out)


# -- dispmanx (Pi only) -------------------------------------------------- #

VC_IMAGE_RGB565 = 1
DISPMANX_FLAGS_ALPHA_FIXED_ALL_PIXELS = 1
# EmulationStation and RetroArch draw on layers up to about 10000.
LAYER = 30000


class _Rect(ctypes.Structure):
    _fields_ = [('x', ctypes.c_int32), ('y', ctypes.c_int32),
                ('width', ctypes.c_int32), ('height', ctypes.c_int32)]


class _Alpha(ctypes.Structure):
    _fields_ = [('flags', ctypes.c_int32), ('opacity', ctypes.c_uint32), ('mask', ctypes.c_uint32)]


class Layer:
    """One rectangle of the screen drawn above everything else.

    A new picture replaces the old one in a single dispmanx update, so the
    screen never shows a frame without the layer in between (F-6): taking the
    old element off in one update and putting the new one on in the next
    left EmulationStation showing through for a frame at every redraw, which
    on the cabinet was the switch screen flashing as it came up and went away."""

    def __init__(self, lib='/opt/vc/lib/libbcm_host.so', bcm=None):
        self._bcm = bcm or ctypes.CDLL(lib)
        self._bcm.bcm_host_init()
        w, h = ctypes.c_uint32(), ctypes.c_uint32()
        if self._bcm.graphics_get_display_size(0, ctypes.byref(w), ctypes.byref(h)) < 0:
            raise OSError('no display')
        self.screen = (w.value, h.value)
        self._display = self._bcm.vc_dispmanx_display_open(0)
        if not self._display:
            raise OSError('dispmanx display did not open')
        self._element = None
        self._resource = None
        self._rect = None

    def show(self, image, x, y, width, height):
        """Show an RGB565 image (width a multiple of 16) at x, y; replaces what was shown."""
        handle = ctypes.c_uint32()
        resource = self._bcm.vc_dispmanx_resource_create(
            VC_IMAGE_RGB565, width, height, ctypes.byref(handle))
        rect = _Rect(0, 0, width, height)
        buf = ctypes.create_string_buffer(image, len(image))
        self._bcm.vc_dispmanx_resource_write_data(resource, VC_IMAGE_RGB565, width * 2,
                                                  buf, ctypes.byref(rect))
        old_element, old_resource = self._element, self._resource
        update = self._bcm.vc_dispmanx_update_start(0)
        if old_element and self._rect == (x, y, width, height):
            # Same place and size: swap the picture under the element.
            self._bcm.vc_dispmanx_element_change_source(update, old_element, resource)
        else:
            dst = _Rect(x, y, width, height)
            src = _Rect(0, 0, width << 16, height << 16)
            alpha = _Alpha(DISPMANX_FLAGS_ALPHA_FIXED_ALL_PIXELS, 255, 0)
            self._element = self._bcm.vc_dispmanx_element_add(
                update, self._display, LAYER, ctypes.byref(dst), resource, ctypes.byref(src),
                0, ctypes.byref(alpha), None, 0)
            if old_element:
                self._bcm.vc_dispmanx_element_remove(update, old_element)
        self._bcm.vc_dispmanx_update_submit_sync(update)
        if old_resource:
            self._bcm.vc_dispmanx_resource_delete(old_resource)
        self._resource = resource
        self._rect = (x, y, width, height)

    def hide(self):
        if self._element:
            update = self._bcm.vc_dispmanx_update_start(0)
            self._bcm.vc_dispmanx_element_remove(update, self._element)
            self._bcm.vc_dispmanx_update_submit_sync(update)
            self._element = None
        if self._resource:
            self._bcm.vc_dispmanx_resource_delete(self._resource)
            self._resource = None
        self._rect = None

    def close(self):
        self.hide()
        self._bcm.vc_dispmanx_display_close(self._display)
