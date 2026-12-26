#!/usr/bin/env -S nix shell --impure --expr "with import (builtins.getFlake ''nixpkgs'') {}; buildEnv { name = ''blockblast''; paths = [ (python3.withPackages (p: [p.numpy p.scipy])) gcc libusbmuxd libimobiledevice ]; }" --command python3
"""Block Blast helper: finds a visible browser window with "Block Blast" in its title, reads the board and the
pieces in whatever colours that site uses, and shows the best order and spots in its own window.
Run: ./blockblast.py   (asks Manual or Autoplay; Autoplay forwards WDA over the iPad cable with WDA_PROFILE=1)
Flags skip the menu: --manual, or --autoplay (also play the plan on the mirrored iPad through WebDriverAgent; Space pauses)
Enable continuous play in the helper window to tap Start, Finished, and Play Again on the mirrored iPad.
The menu can also start and stop mirror-ipad, so no second terminal is needed.
The window is the Rust program in ui/ (egui), built by nix on start unless packaged; this script streams it JSON lines.
Add --usb to forward WDA over the iPad cable instead of using WDA_URL.
WDA_DIRECT=1 uses the custom portrait drag route; WDA_PROFILE=1 prints timing data."""
import ctypes, hashlib, http.client, json, os, queue, re, select, socket, struct, subprocess, sys, threading, time
from urllib.parse import urlsplit
from collections import Counter
from contextlib import contextmanager, nullcontext
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import logging.handlers
import random
import traceback

import numpy as np
from scipy import ndimage

LINES = [0xFF << 8 * r for r in range(8)] + [0x0101010101010101 << c for c in range(8)]
TITLE = 'Block Blast helper'


# ---------- screen ----------

def parse_ppm(b):
    m = re.match(rb'P6\s+(\d+)\s+(\d+)\s+255\s', b)
    if not m:
        raise ValueError('invalid PPM header')
    w, h = int(m[1]), int(m[2])
    return np.frombuffer(b, np.uint8, w * h * 3, m.end()).reshape(h, w, 3)


def hypr(what):
    # Hyprland's IPC socket directly: spawning hyprctl cost ~6 ms a call
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(1)
        s.connect(f"{os.environ['XDG_RUNTIME_DIR']}/hypr/{os.environ['HYPRLAND_INSTANCE_SIGNATURE']}/.socket.sock")
        s.sendall(f'j/{what}'.encode())
        return json.loads(b''.join(iter(lambda: s.recv(1 << 16), b'')))


def sway_clients(qvh_handles=False):
    """Visible client rectangles, or verified qvh handles across all Sway workspaces."""
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(1)
        s.connect(os.environ['SWAYSOCK'])
        s.sendall(b'i3-ipc' + struct.pack('=II', 0, 4))
        buf = b''
        while len(buf) < 14 or len(buf) < 14 + struct.unpack('=I', buf[6:10])[0]:
            chunk = s.recv(1 << 16)
            if not chunk:
                raise ConnectionError('truncated Sway response')
            buf += chunk
    def walk(n):
        if qvh_handles:
            handle = n.get('foreign_toplevel_identifier')
            if handle and n.get('pid') and (n.get('name') == 'qvh' or n.get('app_id') == 'qvh'):
                try:
                    exe = os.readlink(f"/proc/{n['pid']}/exe")
                except OSError:
                    pass  # window closed during lookup
                else:
                    if os.path.basename(exe) in ('qvh', '.qvh-wrapped'):
                        yield handle
        elif n.get('pid') and n.get('visible'):
            r = n['rect']
            inner = n.get('window_rect')
            if inner and inner['width'] > 0 and inner['height'] > 0:
                r = dict(inner, x=r['x'] + inner['x'], y=r['y'] + inner['y'])
            yield {'title': n.get('name') or '', 'class': n.get('app_id') or (n.get('window_properties') or {}).get('class', ''),
                   'at': [r['x'], r['y']], 'size': [r['width'], r['height']]}
        for c in n.get('nodes', []) + n.get('floating_nodes', []):
            yield from walk(c)
    return list(walk(json.loads(buf[14:])))


class SwayMirror:
    def __init__(self, handle):
        self.handle = handle

    def connected(self):
        return sway_clients(qvh_handles=True) == [self.handle]

    def sample(self):
        try:
            data = subprocess.check_output(['grim', '-T', self.handle, '-t', 'ppm', '-'], timeout=1,
                                           stderr=subprocess.DEVNULL)
            return time.monotonic(), parse_ppm(data)
        except (OSError, subprocess.SubprocessError, ValueError):
            return None


def video_source(background):
    if 'SWAYSOCK' in os.environ and 'HYPRLAND_INSTANCE_SIGNATURE' not in os.environ:
        handles = sway_clients(qvh_handles=True)
        if len(handles) == 1:
            return nullcontext(SwayMirror(handles[0]))
        if handles:
            raise OSError('Keep just one iPad mirror open.')
    if background:
        from qvh_frames import mirror_stream
        return mirror_stream()
    return nullcontext()


def visible_clients():
    if 'SWAYSOCK' in os.environ and 'HYPRLAND_INSTANCE_SIGNATURE' not in os.environ:
        return [c for c in sway_clients() if c['title'] != TITLE]
    visible = {m['activeWorkspace']['id'] for m in hypr('monitors')}
    return [c for c in hypr('clients') if c['title'] != TITLE and c['workspace']['id'] in visible]


def mirror(c):
    """Recognize the dedicated WDA player, UxPlay or qvh."""
    if c['class'] == 'mpv':
        return c['title'] == 'iPad — WDA MJPEG'
    return 'uxplay' in (c['title'] + c['class']).lower() or c['title'] == 'qvh'


def game_windows(mirrors_only=False):
    """[x, y, w, h] of visible windows titled "... Block Blast ..." (not the terminal running blockblast.py),
    or a mirrored iPad/iPhone."""
    wins = visible_clients()
    if mirrors_only:
        return [c['at'] + c['size'] for c in wins if mirror(c)]
    known = lambda c: 'block blast' in c['title'].lower() or mirror(c)
    # then every other visible window: clones and mirror apps use titles we can't predict (Jungle Blocks, iDescriptor...)
    return [c['at'] + c['size'] for c in sorted(wins, key=lambda c: not known(c))]


def grab(x, y, w, h):
    return parse_ppm(subprocess.run(['grim', '-g', f'{x},{y} {w}x{h}', '-t', 'ppm', '-'],
                                    capture_output=True, check=True, timeout=1).stdout)


# ---------- detection (a = HxWx3 image; colours are compared as ints) ----------

def runs(mask, gap=0):
    """[start, end) spans of True in a 1-D mask, bridging holes of <= gap."""
    out = []
    for i in np.flatnonzero(mask):
        if out and i - out[-1][1] <= gap:
            out[-1][1] = i + 1
        else:
            out.append([i, i + 1])
    return out


def longest(spans):
    return max(spans, key=lambda s: s[1] - s[0], default=[0, 0])


def chroma(c):
    r, g, b = c[..., 0], c[..., 1], c[..., 2]  # not c.max(-1): numpy reduces a length-3 axis ~10x slower
    return np.maximum(np.maximum(r, g), b) - np.minimum(np.minimum(r, g), b)


def csum(c):
    return c[..., 0] + c[..., 1] + c[..., 2]  # c.sum(-1), fast (see chroma)


def cell_colours(a, box, fx=.5, fy=.5, q=40):
    """(64, 3) median colour of each board cell around the point (fx, fy) of the way across it."""
    x0, y0, s = box[:3]
    q = max(1, s // q)
    ys = (y0 + (np.arange(8) + fy) * s / 8).astype(int)[:, None, None, None] + np.arange(-q, q + 1)[None, None, :, None]
    xs = (x0 + (np.arange(8) + fx) * s / 8).astype(int)[None, :, None, None] + np.arange(-q, q + 1)[None, None, None, :]
    return np.median(a[ys, xs].reshape(64, -1, 3), 1).astype(int)


def is_block(colours, empty):
    # blocks are vivid next to the empty cells; drop previews and hover tints are dimmed or greyed out
    return chroma(colours) - chroma(empty) > 25


def has_lines(a, box, empty):
    """True if the square shows lines (or blocks) between its 8 columns, like a board does."""
    x0, y0, s = box[:3]
    d = max(2, s // 64)
    ys = (y0 + (np.arange(8) + .5) * s / 8).astype(int)[:, None, None]
    xs = (x0 + np.arange(1, 8) * s // 8)[None, :, None] + np.arange(-d, d + 1)[None, None, :]
    return np.median(np.abs(a[ys, xs].astype(int) - empty).sum(3).max(2)) > 8


def inside_bigger_grid(a, box, empty):
    """True if a cell's width outside any side is mostly more empty cells: the box is an empty corner of the real board."""
    x0, y0, s = box[:3]
    c, q = s / 8, max(1, s // 80)
    along = ((np.arange(8) + .5) * c).astype(int)
    for xs, ys in ((x0 - c / 2 + 0 * along, y0 + along), (x0 + s + c / 2 + 0 * along, y0 + along),
                   (x0 + along, y0 - c / 2 + 0 * along), (x0 + along, y0 + s + c / 2 + 0 * along)):
        xs, ys = xs.astype(int), ys.astype(int)
        if xs.min() < q or ys.min() < q or xs.max() >= a.shape[1] - q or ys.max() >= a.shape[0] - q:
            continue
        patch = np.median(a[ys[:, None, None] + np.arange(-q, q + 1)[:, None], xs[:, None, None] + np.arange(-q, q + 1)], (1, 2))
        if (np.abs(patch - empty).sum(1) < 30).sum() >= 5:
            return True
    return False


def odd_cells(a, box):
    """How many cells are neither empty nor a block (a drop preview, or not a board), or None if no empty cell."""
    if box[0] < 0 or box[1] < 0 or box[0] + box[2] > a.shape[1] or box[1] + box[2] > a.shape[0]:
        return None
    empty = np.array(box[3])
    if not has_lines(a, box, empty):
        return None  # a flat patch of page, not a grid
    if inside_bigger_grid(a, box, empty):
        return None
    cols = cell_colours(a, box)
    empties = np.abs(cols - empty).sum(1) < 30
    return (~empties & ~is_block(cols, empty)).sum() if empties.any() else None


def still_there(a, box):
    """True if last frame's board is still in place. Jungle's sunbeams light up its empty cells; banners and glows hide them."""
    odd = odd_cells(a, box)
    if odd is None or odd <= 12:
        return odd is not None
    empty = np.array(box[3])
    cols = cell_colours(a, box)
    add = cols - empty  # a sunbeam adds about the same to red, green and blue
    bare = (csum(np.abs(add)) < 30) | (add.min(1) >= 0) & (csum(add) < 135) & (chroma(add) < 20)
    return (~bare & ~is_block(cols, empty)).sum() <= 8 and not off_grid(a, box)


def snap_to_grid(a, box):
    """Shrink/shift the box onto the board's own grid lines when the flat colour runs past them (Jungle's dark margin)."""
    x0, y0, s = box[:3]
    m = s // 8
    ya, xa = max(0, y0 - m), max(0, x0 - m)
    r = a[ya:y0 + s + m, xa:x0 + s + m].astype(np.int16)
    fit, axes = [], []
    for prof, base, lo in ((np.abs(np.diff(r, axis=1)).sum(2).mean(0), xa, x0), (np.abs(np.diff(r, axis=0)).sum(2).mean(1), ya, y0)):
        peak = np.maximum(prof, np.maximum(np.roll(prof, 1), np.roll(prof, -1)))

        def score(o, c, prof=prof, peak=peak):  # how much stronger the 7 inner lines are than the cell middles, per offset o
            at = lambda k: (o[:, None] + c * k).round().astype(int).clip(0, len(prof) - 1)
            return np.median(peak[at(np.arange(1, 8))], 1) - np.median(prof[at(np.arange(8) + .5)], 1)
        o = np.arange(lo - base - m // 2, lo - base + m // 2 + 1e-9, .5)
        fit.append(score(np.array([lo - base]), s / 8)[0])
        axes.append((score, o, base))
    # cells are square: one size for both axes, so block edges on a busy board can't pull one axis off on its own
    (fx, ox, bx), (fy, oy, by) = axes
    best = None
    for c in np.arange(.85 * s / 8, 1.04 * s / 8, .25):
        vx, vy = fx(ox, c), fy(oy, c)
        cand = (vx.max() + vy.max(), c, bx + ox[vx.argmax()], by + oy[vy.argmax()], vx.max(), vy.max())
        best = cand if best is None or cand > best else best
    _, c, nx, ny, vx, vy = best
    if fit[0] < .5 * vx and fit[1] < .5 * vy:  # only when the first guess clearly misses the lines
        return (int(round(nx)), int(round(ny)), int(round(8 * c)), box[3])
    return box


def find_board(a, last=None, tolerance=24):
    """(x, y, size, empty colour) of the 8x8 board, else None. `last` is the previous frame's board, checked first.

    The board is a square in one flat colour (its empty cells) that holds only that colour and vivid blocks.
    Every row and column keeps an empty cell, since full lines clear, so the colour spans the whole square."""
    if last is not None and still_there(a, last):
        return last  # still where it was: skips the full search
    h = a[::2, ::2].astype(int)  # half resolution is plenty to find it
    q = h // 8
    code = (q[..., 0] * 32 + q[..., 1]) * 32 + q[..., 2]
    cands = [np.array(last[3])] if last is not None else []
    cands += [np.median(h[code == t], 0) for t in np.argsort(-np.bincount(code[::2, ::2].ravel()))[:12]]
    hp = np.ascontiguousarray(h.transpose(2, 0, 1), np.float32)  # colour planes: exact for these ints and .5 medians, and fast
    best = None
    for c in cands:
        mask = np.abs(hp[0] - c[0]) + np.abs(hp[1] - c[1]) + np.abs(hp[2] - c[2]) < tolerance
        ys, need = slice(None), 4
        for _ in range(3):  # alternate axes so same-coloured things outside the board drop out
            x0, x1 = longest(runs(mask[ys].sum(0) > need, 2))
            y0, y1 = longest(runs(mask[:, x0:x1].sum(1) > need, 2))
            ys, need = slice(y0, y1), max(4, (x1 - x0) // 16)  # then: at least half an empty cell per line
        w = x1 - x0
        if w < 50 or abs(y1 - y0 - w) > w * .06 or min(x0, y0) < 2 or x1 > h.shape[1] - 2 or y1 > h.shape[0] - 2:
            continue  # not square, or cut off by the window edge
        empty = np.median(h[y0:y1, x0:x1][mask[y0:y1, x0:x1]], 0).astype(int)
        box = (2 * int(x0), 2 * int(y0), 2 * int(w), tuple(int(v) for v in empty))
        odd = odd_cells(a, box)
        if odd is not None and odd <= 12 and (best is None or (odd, -w) < best[0]):
            best = (odd, -w), box
            if odd == 0:
                break
    best = best and snap_to_grid(a, best[1])
    if best and last is not None and best[2] < .8 * last[2]:
        return None  # boards don't shrink mid-game: that's an empty corner showing while a line-clear glow hides the board
    return best


def read_board(a, box):
    return sum(1 << int(i) for i in np.flatnonzero(is_block(cell_colours(a, box), np.array(box[3]))))


def off_grid(a, box):
    """Bitmask of cells only partly covered by a block: a piece being dragged over the board doesn't sit on the grid,
    and Jungle draws a see-through ghost of it underneath. One quarter of the cell is a block, another bare or ghost."""
    e = np.array(box[3])
    c = np.array([cell_colours(a, box, fx, fy, 80) for fx in (.25, .75) for fy in (.25, .75)])  # (4 quarters, 64, 3)
    ch = chroma(c) - chroma(e)
    d = c[ch.argmax(0), np.arange(64)] - e  # empty colour -> the cell's most vivid quarter
    along = ((c - e) * d).sum(2) / np.maximum((d * d).sum(1), 1)  # 0: bare board, 1: that block, between: a ghost
    part = (along > -.3) & (along < .7) & (np.abs(c - e - along[..., None] * d).sum(2) < 40)  # glare/icons sit off the line
    return sum(1 << int(i) for i in np.flatnonzero((ch > 25).any(0) & part.any(0)))


def settled_board(a, box):
    """The board without anything off the grid: a piece in hand, or Jungle's tiger walking along the bottom row."""
    return read_board(a, box) & ~off_grid(a, box)


def rescan(a, box):
    """Ignore cached geometry, but don't switch grids or trust a partially covered board."""
    fresh = find_board(a)
    if fresh and max(abs(x - y) for x, y in zip(fresh[:3], box[:3])) < box[2] / 8 and not off_grid(a, fresh):
        return fresh


def seams(t, on, nr, nc):
    """True if every inner line of an nr x nc grid over this piece runs along a seam between blocks."""
    h, w = on.shape
    for img, m, n, size in ((t, on, nc, w), (t.transpose(1, 0, 2), on.T, nr, h)):
        d = max(1, int(size / n / 10))
        for k in range(1, n):
            x = round(k * size / n)
            if x - d < 1 or x + d + 1 >= size:
                return False
            rows = m[:, x - d:x + d + 1].any(1)  # only where the piece is there
            g = np.abs(img[:, x - d + 1:x + d + 2] - img[:, x - d - 1:x + d]).sum(2).max(1)
            if rows.any() and (g[rows] > 40).mean() < .75:  # a seam runs the whole way; a gem or text doesn't
                return False
    return True


def grid(t, on, cell):
    """Cells of one piece: the finest square grid whose lines all sit on seams, else None."""
    h, w = on.shape
    for nr, nc in sorted(((r, c) for r in range(1, 6) for c in range(1, 6)), key=lambda n: -n[0] * n[1]):
        ch, cw = h / nr, w / nc
        if abs(ch - cw) > .2 * max(ch, cw) or not .35 * cell < cw < 1.05 * cell or not seams(t, on, nr, nc):
            continue
        fill = [on[int((r + .25) * ch):int((r + .75) * ch) + 1, int((c + .25) * cw):int((c + .75) * cw) + 1].mean()
                for r in range(nr) for c in range(nc)]
        if all(f > .6 or f < .3 for f in fill) and max(fill) > .6:
            filled = np.reshape(fill, (nr, nc)) > .6
            silhouette = filled[np.arange(h)[:, None] * nr // h, np.arange(w) * nc // w]
            # skip the dark seams between tiles: on a small thin bar they alone could fail the check
            y, x = np.arange(h) / ch, np.arange(w) / cw
            ky, kx = y.round(), x.round()
            solid = np.outer((abs(y - ky) >= .1) | (ky % nr == 0), (abs(x - kx) >= .1) | (kx % nc == 0))
            if (on & silhouette & solid).sum() >= .8 * ((on | silhouette) & solid).sum():  # foliage can cover the centres, not whole tiles
                return tuple((i // nc, i % nc) for i, f in enumerate(fill) if f > .6)
    return None


def tray_crop(a, box):
    x0, y0, s = box[:3]
    cy0, cx0 = y0 + s + s // 50, max(0, x0 - s // 8)
    return a[cy0:y0 + s * 7 // 4, cx0:x0 + s + s // 8], cx0, cy0


def read_tray(a, box, centres=None, *, stride=1):
    """[(id, cells, colour)] for the pieces under the board, left to right. Fills `centres` with {id: (x, y)}."""
    s = box[2] // stride
    crop, cx0, cy0 = tray_crop(a, box)
    crop = crop[::stride, ::stride]
    if crop.shape[0] < 8:
        return []
    # Contiguous channel planes keep the row reductions and colour comparisons vectorized.
    t = np.ascontiguousarray(crop.transpose(2, 0, 1), np.float32).transpose(1, 2, 0)
    # page background, per row: its most common colour (pieces can fill over half a row, banners sit under the board)
    red, green, blue = crop.transpose(2, 0, 1)
    code = (red.astype(np.uint16) & 240) << 4 | (green & 240) | (blue >> 4)
    top = np.array([np.bincount(row, minlength=4096).argmax() for row in code])
    sel = code == top[:, None]
    sums = np.einsum('ijk,ij->ik', t, sel.astype(np.float32))
    bg = (sums / sel.sum(1)[:, None]).astype(np.float32)[:, None, :]
    # far from the background, and not duller than it: slot panels and drag shadows aren't pieces
    score = csum(np.abs(t - bg)) + np.maximum(chroma(t) - chroma(bg), 0)
    light = np.maximum(csum(bg), 1)
    k = csum(t) / light
    dark = k < 1 - 60 / light
    if dark.any():  # a dark background can't cast a shadow 60 levels darker
        score[dark & (csum(np.abs(t - k[..., None] * bg)) < 45)] = 0
    # pale blocks can sit close to the page colour (light pink on pink): keep them when they touch a clear block
    weak, n = ndimage.label(score > 60)
    strong = np.zeros(n + 1, dtype=bool)
    strong[weak[score > 110]] = True
    on = strong[weak]
    r = max(2, s // 200)
    core = ndimage.binary_opening(on, iterations=r)  # drop thin slot borders and specks
    found = []
    p = r + max(r, s // 64)  # retries run on a crop padded this much: same result as the whole tray, far faster

    def find(mask, img, x, y, retry):
        # join each piece's blocks across their seams; separate pieces and banners stay apart
        labels = ndimage.label(ndimage.binary_dilation(mask, iterations=r))[0]
        for i, sl in enumerate(ndimage.find_objects(labels), 1):
            w = tuple(slice(max(0, d.start - p), d.stop + p) for d in sl)  # work in the blob's own padded patch
            m, img_w, xw, yw = mask[w] & (labels[w] == i), img[w], x + w[1].start, y + w[0].start
            ys, xs = np.nonzero(m)
            if not ys.size:
                continue
            sl = (slice(ys.min(), ys.max() + 1), slice(xs.min(), xs.max() + 1))
            if xs.max() - xs.min() + 1 <= .35 * s / 8 or ys.max() - ys.min() + 1 <= .28 * s / 8:
                continue  # smaller than grid()'s smallest cell, and retries only shrink it: a speck, never a piece
            cells = grid(img_w[sl], m[sl], s / 8)
            if cells:  # buttons, banners and text have no block grid
                centre = (cx0 + stride * (xw + (sl[1].start + sl[1].stop) / 2),
                          cy0 + stride * (yw + (sl[0].start + sl[0].stop) / 2))
                found.append((xw + sl[1].start, cells, np.median(img_w[sl][m[sl]], 0).astype(int), centre))
            elif retry:  # a piece touching scenery (Jungle's tray foliage): strip thin leaves off it and look again
                at = tuple(slice(max(0, d.start - p), d.stop + p) for d in sl)
                m, sub, n = m[at], img_w[at], len(found)
                find(ndimage.binary_opening(m, iterations=max(r, s // 64)), sub, xw + at[1].start, yw + at[0].start, False)
                if len(found) == n:  # stonework flush with a piece's ends survives that: keep only the piece's own colour
                    colours = sub[m]
                    red, green, blue = (colours.astype(np.int32) // 16).T
                    bins = red * 256 + green * 16 + blue
                    colour = colours[bins == np.bincount(bins).argmax()].mean(0)
                    find(m & (csum(np.abs(sub - colour)) < 100), sub, xw + at[1].start, yw + at[0].start, False)
    find(core, t, 0, 0, True)
    found.sort(key=lambda f: f[0])
    if centres is not None:
        centres.update((i, f[3]) for i, f in enumerate(found))
    return [(i, cells, '#%02x%02x%02x' % tuple(rgb)) for i, (_, cells, rgb, _) in enumerate(found)]


# ---------- solver (board = 64-bit int, bit r*8+c) ----------

@lru_cache(maxsize=None)
def masks(cells):
    return [(r0, c0, sum(1 << 8 * (r0 + r) + c0 + c for r, c in cells))
            for r0 in range(8 - max(r for r, _ in cells)) for c0 in range(8 - max(c for _, c in cells))]


def placements(board, cells):
    return [p for p in masks(cells) if not board & p[2]]


@lru_cache(maxsize=None)
def touched(m):
    return [ln for ln in LINES if ln & m]


def drop(board, m):
    b = board | m
    full = [ln for ln in touched(m) if b & ln == ln]  # only lines the piece touches can have just filled up
    for ln in full:
        b &= ~ln
    return b, len(full)


def grow(m):
    """m plus its 4 neighbours (no wrapping across rows)."""
    return (m | m << 1 & ~0x0101010101010101 | m >> 1 & ~0x8080808080808080 | m << 8 | m >> 8) & 0xFFFFFFFFFFFFFFFF


COLS = [int.from_bytes(bytes([(1 << 9 - w) - 1 & 0xFF]) * 8, 'little') for w in range(10)]  # per width: allowed start columns


def fits(b, h, w):
    """Does an empty h x w rectangle exist on board b? (bit tricks: AND the empty cells with shifted copies)"""
    e = ~b & 0xFFFFFFFFFFFFFFFF
    x = e
    for i in range(1, w):
        x &= e >> i
    x &= COLS[w]  # start columns that don't wrap past column 7
    y = x
    for j in range(1, h):
        y &= x >> 8 * j
    return y != 0


# look-ahead: the pieces that end games. shortcut: fixed hand-picked weights, tune with self-play if it still dies
DANGER = ((3, 3, 30), (1, 5, 15), (5, 1, 15))


def value(b):
    # fewer filled cells and fewer filled/empty edges = more room for the next pieces
    return (-b.bit_count() - ((b ^ b >> 1) & 0x7F7F7F7F7F7F7F7F).bit_count() - ((b ^ b >> 8) & 0xFFFFFFFFFFFFFF).bit_count()
            - sum(p for h, w, p in DANGER if not fits(b, h, w)))


def clear_bonus(n, streak):
    """n lines at once, after `streak` clearing moves in a row: multi-line clears and combos score more than singles."""
    # A double already earns 10 more than successive singles. Win by one on equal boards.
    return 10 * n * (n + streak) + (KEEP * WINDOW - 10 + 1) * max(0, n - 1)


WINDOW = 3  # the game ends a streak after this many moves without a clear
NO_STREAK = (0, WINDOW)  # (streak, moves since the last clear)
KEEP = 50  # per streak level, per move left in the window. shortcut: picked by self-play (10/25/50 similar, 50 best)


def step(streak, since, n):
    """Streak state after a move that clears n lines."""
    return (streak + 1, 0) if n else (streak if since < WINDOW - 1 else 0, min(since + 1, WINDOW))


def alive(streak, since):
    # a live streak with moves left to save it is worth keeping: the next tray can still extend it
    return KEEP * streak * (WINDOW - since)


def best(b, left, streak=0, since=WINDOW):
    """-> (pieces placed, score, plan); plan steps are (piece, r0, c0, mask, board_before, lines)."""
    k, _, score, plan = _best(b, left, streak, since)
    _best.cache_clear()
    return k, score, plan


@lru_cache(maxsize=None)
def _best(b, left, streak, since):
    # Place the tray, avoid streak breaks, then score the board and clears.
    out = (0, 0, value(b) + alive(streak, since), ())
    if len(left) == 1:  # last piece: score the boards directly instead of caching every one of them
        piece = left[0]
        for r0, c0, m in placements(b, piece[1]):
            nb, n = drop(b, m)
            s2, t2 = step(streak, since, n)
            sc = value(nb) + alive(s2, t2) + clear_bonus(n, streak)
            rank = (1, -int(streak > 0 and not s2), sc)
            if rank > out[:3]:
                out = (*rank, ((piece, r0, c0, m, b, n),))
        return out
    for i, piece in enumerate(left):
        if any(piece[1] == p[1] for p in left[:i]):  # identical pieces: order doesn't matter
            continue
        for r0, c0, m in placements(b, piece[1]):
            nb, n = drop(b, m)
            s2, t2 = step(streak, since, n)
            k, safe, sc, plan = _best(nb, left[:i] + left[i + 1:], s2, t2)
            cand = (k + 1, safe - (streak > 0 and not s2),
                    sc + clear_bonus(n, streak), ((piece, r0, c0, m, b, n),) + plan)
            if cand[:3] > out[:3]:
                out = cand
    return out


def load_c_solver():
    """solver.c (the same search as best(), threaded), compiled once per version into ~/.cache; None without a compiler."""
    here = os.path.dirname(os.path.abspath(__file__))
    src, so = os.path.join(here, 'solver.c'), os.path.join(here, 'solver.so')  # solver.so: prebuilt by the Nix package
    try:
        if not os.path.exists(so):
            so = os.path.expanduser(f'~/.cache/blockblast/solver-{hashlib.sha1(open(src, "rb").read()).hexdigest()[:12]}.so')
        if not os.path.exists(so):
            os.makedirs(os.path.dirname(so), exist_ok=True)
            tmp = f'{so}.{os.getpid()}'  # per process: two copies starting at once must not write the same file
            subprocess.run(['cc', '-O3', '-march=native', '-shared', '-fPIC', '-pthread', src, '-o', tmp], check=True)
            os.replace(tmp, so)
        lib = ctypes.CDLL(so)
    except (OSError, subprocess.CalledProcessError) as e:
        print(f'C solver unavailable ({e}); using the slower Python one')
        return None
    P, I = ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(ctypes.c_int)
    lib.solve.argtypes = [ctypes.c_int, P, I, ctypes.c_uint64] + [ctypes.c_int] * 5 + [I, ctypes.c_int, ctypes.POINTER(ctypes.c_longlong), I]
    return lib


def solve(board, pieces, combo=NO_STREAK):
    if C_SOLVER is None or len(pieces) > 8 or len(DANGER) > 8:  # fixed-size tables in solver.c
        return best(board, tuple(pieces), *combo)
    n, ints = len(pieces), lambda v: (ctypes.c_int * len(v))(*v)
    shapes = (ctypes.c_uint64 * n)(*(sum(1 << 8 * r + c for r, c in p[1]) for p in pieces))
    hw = ints([v for p in pieces for v in (max(r for r, _ in p[1]) + 1, max(c for _, c in p[1]) + 1)])
    score, plan = ctypes.c_longlong(), (ctypes.c_int * (3 * n))()
    k = C_SOLVER.solve(n, shapes, hw, board, *combo, WINDOW, KEEP, len(DANGER), ints([v for d in DANGER for v in d]),
                       os.cpu_count() or 1, ctypes.byref(score), plan)
    steps, b = [], board  # rebuild best()'s plan steps from (piece, r0, c0)
    for i, r0, c0 in zip(plan[0:3 * k:3], plan[1:3 * k:3], plan[2:3 * k:3]):
        m = sum(1 << 8 * (r0 + r) + c0 + c for r, c in pieces[i][1])
        nb, lines = drop(b, m)
        steps.append((pieces[i], r0, c0, m, b, lines))
        b = nb
    return k, score.value, tuple(steps)


C_SOLVER = load_c_solver()
if C_SOLVER is not None:
    solve(0, [(i, ((0, 0), (1, 1), (2, 2)), None) for i in range(3)])  # warm the threaded search


class Tracker:
    """Keeps one plan on screen until the board says otherwise, so picking a piece up never hides its spot."""
    solve_ms = None

    def __init__(self):
        self.plan = self.seen = self.solved = None
        self.k, self.held_at = 0, -1e9
        self.last_board, self.board_since = None, 0
        self.combo = NO_STREAK  # streak state when the current plan started

    def boards(self):
        """Board before each step, then the board after the last one."""
        return [s[4] for s in self.plan] + [drop(self.plan[-1][4], self.plan[-1][3])[0] if self.plan else self.board]

    def combo_at(self, k):
        """Streak state after the first k planned moves."""
        c = self.combo
        for s in self.plan[:k]:
            c = step(*c, s[5])
        return c

    def solve(self, board, pieces, now, combo=None):
        self.planned_at = now
        self.combo = combo or self.combo
        self.board, self.pieces, self.solved, self.k = board, list(pieces), self.seen, 0
        start = time.perf_counter()
        self.placed, _, self.plan = solve(board, pieces, self.combo)
        self.solve_ms = round(1000 * (time.perf_counter() - start), 2)
        return True

    def update(self, state, now, held=0):
        """Feed one frame's (board, tray) and its off-grid cells (`held`); True when the window needs redrawing."""
        board, tray = state
        if len(tray) > 3:  # scenery misread as pieces; never search an impossible deal
            return False
        state = (board, tuple(p[1] for p in tray))  # shapes only: video noise shifts the colours frame to frame
        self.seen = state  # act on the first frame
        if board != self.last_board:  # the tray flickers (drags, slide-ins), so the board gets its own clock
            self.last_board, self.board_since = board, now
        steady = now - self.board_since
        if self.plan is None:
            return bool(tray) and self.solve(board, tray, now)
        boards = self.boards()
        before = boards[self.k]
        # A drag ghost can match the target exactly. Check its edges before advancing or re-planning.
        if board != before and len(tray) < len(self.pieces) - self.k and held & grow(board ^ before):
            self.held_at = now
        if board != before and now - self.held_at < .25:
            return False
        if board in boards[self.k:]:
            # A clear can repeat a board. Never rewind to spent pieces; let regressions settle below.
            k = boards.index(board, self.k)
            if k == len(self.plan) and tray and (k > 0 or state != self.solved):
                return self.solve(board, tray, now, self.combo_at(k))  # every planned piece is down and a new set arrived
            # Correct slide-in reads only while the tray arrives. Pickup can distort a settled shape.
            if k == 0:
                seen, planned = Counter(state[1]), Counter(p[1] for p in self.pieces)
                if seen > planned or (now - self.planned_at < .25 and seen - planned):
                    return self.solve(board, tray, now)
            changed, self.k = k != self.k, k
            return changed
        # off plan: a piece went somewhere else, so plan the rest from here
        left = [p for p in self.pieces if p not in [s[0] for s in self.plan[:self.k]]]  # what's still to place
        if steady < .25:  # wait out slides and clear animations
            return False
        if not self.plan:  # a different stable board after game over starts a fresh streak
            return bool(tray) and self.solve(board, tray, now, NO_STREAK)
        for i, p in enumerate(left):
            for *_, m in placements(before, p[1]):
                nb, n = drop(before, m)
                if nb != board:
                    continue
                rest, combo = left[:i] + left[i + 1:], step(*self.combo_at(self.k), n)
                if not rest:  # that was the last piece: plan the new set right away, it's often already showing
                    return bool(tray) and self.solve(board, tray, now, combo)
                return self.solve(board, rest, now, combo)
        # new game, revive, a misread, or two pieces down during an animation: plan from what's on screen
        return bool(tray) and self.solve(board, tray, now, self.combo_at(self.k))


# ---------- autoplay: drags on the iPad through WebDriverAgent ----------

CONF = os.path.expanduser('~/.config/blockblast/autoplay.json')
log = logging.getLogger('blockblast')
log.addHandler(logging.NullHandler())
log.propagate = False


@contextmanager
def diagnostics(folder=os.path.expanduser('~/.local/state/blockblast'), *, app=None, timeout=15):
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(os.path.join(folder, 'incidents.log'),
                                                       maxBytes=1024 * 1024, backupCount=2, encoding='utf-8')
    except OSError as e:
        print(f'Cannot save diagnostics: {e}', file=sys.stderr)
        yield
        return
    handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
    log.addHandler(handler)
    stop = threading.Event()
    owner = threading.get_ident()

    def watch(app):
        reported = None
        while not stop.wait(min(1, timeout / 4)):
            beat = app.heartbeat
            if beat != reported and time.monotonic() - beat >= timeout:
                reported = beat
                stack = traceback.format_stack(sys._current_frames()[owner])
                log.warning('Loop stalled for %.1fs: board=%s\n%s', timeout, app.track.last_board, ''.join(stack))

    try:
        if app:
            app.heartbeat = time.monotonic()
            watcher = threading.Thread(target=watch, args=(app,), daemon=True)
            watcher.start()
        yield
    except Exception:
        log.exception('Helper stopped')
        raise
    finally:
        stop.set()
        if app:
            watcher.join()
        log.removeHandler(handler)
        handler.close()


def to_points(px, py, aw, ah, pw, ph):
    """Mirror-window pixel -> iPad point. The mirror keeps the iPad's aspect, centred in bars (GStreamer's default)."""
    k = min(aw / pw, ah / ph)
    return (px - (aw - pw * k) / 2) / k, (py - (ah - ph * k) / 2) / k


def target(box, r0, c0, cells, off):
    """Window pixel to lift the finger at so the piece lands at (r0, c0). off = (dx, dy) of finger vs piece centre, in cells."""
    x0, y0, s = box[:3]
    return (x0 + (c0 + (max(c for _, c in cells) + 1) / 2 + off[0]) * s / 8,
            y0 + (r0 + (max(r for r, _ in cells) + 1) / 2 + off[1]) * s / 8)


def landed(before, board, cells):
    """(r0, c0) the piece went to if `board` is `before` plus that piece (after clears), else None."""
    return next(((r0, c0) for r0, c0, m in placements(before, cells) if drop(before, m)[0] == board), None)


@contextmanager
def usb_url():
    devices = subprocess.check_output(['idevice_id', '-l'], text=True, timeout=5).splitlines()
    if len(devices) != 1:
        raise OSError('Connect exactly one unlocked, trusted iPad over USB')
    with socket.socket() as port:
        port.bind(('127.0.0.1', 0))
        host, number = port.getsockname()
    with subprocess.Popen(['iproxy', '-l', '-u', devices[0], '-s', host, f'{number}:8100']) as proxy:
        try:
            for _ in range(50):
                if proxy.poll() is not None:
                    raise OSError('iproxy exited during startup')
                try:
                    with socket.create_connection((host, number), timeout=.2):
                        break
                except ConnectionRefusedError:
                    time.sleep(.02)
            else:
                raise OSError('Timed out starting iproxy')
            yield f'http://{host}:{number}'
        finally:
            proxy.terminate()


@lru_cache(maxsize=1)
def jungle_labels():
    with np.load(os.path.join(os.path.dirname(__file__), 'jungle-buttons.npz')) as crops:
        return {name: crop.astype(np.int16) for name, crop in crops.items()}


def round_button(a):
    # Quarter-size portrait reference, centred inside the mirror's black bars.
    h, w = a.shape[:2]
    scale = min(w / 417, h / 597)
    if scale < .8:
        return None

    def matches(name, x, y):
        label = jungle_labels()[name]
        rows, cols = label.shape[:2]
        xs = (w - round(417 * scale)) // 2 + (np.arange(cols) + x + .5) * round(417 * scale) / 417
        ys = (h - round(597 * scale)) // 2 + (np.arange(rows) + y + .5) * round(597 * scale) / 597
        sample = a[ys.astype(int)[:, None], xs.astype(int)]
        error = np.abs(sample - label)
        return error[:, :, 1].mean() < 43 and error.mean() < 40

    if matches('title', 179, 23):
        if matches('start', 176, 460):
            return 'Start', 940
        if matches('finished', 169, 483):
            return 'Finished', 986
        if matches('again', 168, 404):
            return 'Play Again', 819


class Autoplay:
    """Plays the tracker's plan with touch drags, and learns the finger offset from where each piece really lands."""
    off = [0.0, 2.0]  # guess: the game draws a held piece above the finger. The first landing corrects it.
    calibrated = False
    correction = None

    def __init__(self, url):
        endpoint = urlsplit(url)
        if endpoint.scheme not in ('http', 'https') or not endpoint.hostname:
            raise ValueError('Expected an HTTP or HTTPS WebDriverAgent URL')
        connection = http.client.HTTPSConnection if endpoint.scheme == 'https' else http.client.HTTPConnection
        self.conn = connection(endpoint.hostname, endpoint.port, timeout=10)
        self.prefix = endpoint.path.rstrip('/')
        self.sent, self.misses, self.paused = None, 0, False
        if os.path.exists(CONF):
            self.off = json.load(open(CONF))
            self.calibrated = True
        r = self.wda('/session', {'capabilities': {}})
        self.sid = r.get('sessionId') or r['value']['sessionId']
        size = self.wda(f'/session/{self.sid}/window/size')['value']
        self.pts = size['width'], size['height']

    def wda(self, path, body=None):
        direct = path.endswith('/wda/directDrag')
        profile = (direct or path.endswith('/actions')) and os.getenv('WDA_PROFILE') == '1'
        if profile:
            body = {**body, 'profileActions': True}
            started = time.monotonic()
        data = None if body is None else json.dumps(body).encode()
        # Discard idle sockets closed by WDA; never resend a touch after a transport error.
        if self.conn.sock and select.select([self.conn.sock], [], [], 0)[0]:
            self.conn.close()
        try:
            self.conn.request('GET' if data is None else 'POST', self.prefix + path, data,
                              {'Content-Type': 'application/json'})
            with self.conn.getresponse() as r:
                if not 200 <= r.status < 300:
                    raise OSError(f'WDA {path}: HTTP {r.status} {r.reason}')
                result = json.load(r)
                value = result.get('value')
                if isinstance(value, dict) and value.get('error'):
                    raise OSError(value.get('message') or value['error'])
                if profile:
                    elapsed = round((time.monotonic() - started) * 1000, 3)
                    self.request_timing = ('direct' if direct else 'w3c', elapsed)
                    if isinstance(value, dict) and 'handler' in value:
                        value = dict(value, outside=round(elapsed - value['handler'], 3))
                    else:
                        value = {'profile': 'unavailable'}
                    print('WDA-ms', json.dumps(dict(value, roundtrip=elapsed, direct=direct)), flush=True)
                return result
        except Exception:
            self.conn.close()
            raise

    worker = ThreadPoolExecutor(max_workers=1)
    pending = sent = refill_board = refill_frame = None
    rescan_at = 0.
    expected = clear_since = recovery = None
    clearing = False
    idle_since = None
    drag_time = 1.25
    input_ms = request_timing = None
    settle_plan = None
    think_until = 0

    def ready(self):
        if self.pending is None:
            return True
        if not self.pending.done():
            return False
        job, self.pending = self.pending, None
        try:
            job.result()
            self.drag_time = time.monotonic() - self.started
            self.input_ms = round(1000 * self.drag_time, 1)
        except Exception:
            self.paused = True  # a timeout doesn't tell us whether the touch landed
            raise
        return True

    def drag(self, a, start, end):
        self.request_timing = None

        def jitter(xy, radius):
            return tuple(max(0, min(limit - 1, round(v) + random.randint(-radius, radius)))
                         for v, limit in zip(xy, self.pts))

        start, end = (to_points(*p, a.shape[1], a.shape[0], *self.pts) for p in (start, end))
        (x0, y0), (x1, y1) = jitter(start, 3), jitter(end, 2)
        pickup = random.randint(75, 95) if self.misses else random.randint(45, 70)
        travel = random.randint(230, 280) if self.misses else random.randint(145, 185)
        hold = random.randint(45, 70)
        move = lambda x, y, ms: {'type': 'pointerMove', 'duration': ms, 'x': x, 'y': y}
        self.started = time.monotonic()
        self.capture_at = self.started + self.drag_time - .15
        if os.getenv('WDA_DIRECT') == '1':
            self.pending = self.worker.submit(self.wda, f'/session/{self.sid}/wda/directDrag', {
                'x0': x0, 'y0': y0, 'x1': x1, 'y1': y1,
                'width': self.pts[0], 'height': self.pts[1], 'pickup': pickup, 'travel': travel, 'hold': hold})
            return
        self.pending = self.worker.submit(self.wda, f'/session/{self.sid}/actions', {'actions': [{
            'type': 'pointer', 'id': 'finger', 'parameters': {'pointerType': 'touch'}, 'actions': [
                move(x0, y0, 0), {'type': 'pointerDown', 'button': 0}, {'type': 'pause', 'duration': pickup},
                move(x1, y1, travel), {'type': 'pause', 'duration': hold}, {'type': 'pointerUp', 'button': 0}]}]})

    def tap(self, y):
        try:
            self.wda(f'/session/{self.sid}/actions', {'actions': [{
                'type': 'pointer', 'id': 'finger', 'parameters': {'pointerType': 'touch'}, 'actions': [
                    {'type': 'pointerMove', 'duration': 0, 'x': 417 + random.randint(-14, 14), 'y': y + random.randint(-5, 5)},
                    {'type': 'pointerDown', 'button': 0}, {'type': 'pause', 'duration': random.randint(45, 70)},
                    {'type': 'pointerUp', 'button': 0}]}]})
        except Exception:
            self.paused = True
            raise

    def learn(self, dr, dc):
        # A single bad snap shouldn't move every future drop on a calibrated device.
        if self.calibrated and self.correction != (dr, dc):
            self.correction = dr, dc
            return
        # Snapping hides fractional error; full-row corrections oscillate between 2 and 3 on Jungle Blocks.
        self.off = [self.off[0] - dc, self.off[1] - dr / 2]
        self.calibrated, self.correction = True, None
        log.warning('Drag calibration: error=%s offset=%s', (dr, dc), self.off)
        os.makedirs(os.path.dirname(CONF), exist_ok=True)
        json.dump(self.off, open(CONF, 'w'))

    def act(self, t, a, box, tray, centres, now, frame_ms=None):
        """One frame: check the last drag, then drag the plan's next piece. Returns a status line, or None."""
        steady = now - t.board_since
        chain = False
        if self.sent:
            before, cells, r0, c0, at = self.sent
            refill = (self.refill_board == t.last_board == t.board and t.planned_at > at
                      and t.k == 0 and len(tray) == len(t.pieces) == 3 and t.seen == t.solved)
            if 0 < t.k < len(t.plan) == len(t.pieces):
                piece, r, c, _, prev, _ = t.plan[t.k - 1]
                chain = ((before, cells, r0, c0) == (prev, piece[1], r, c)
                         and t.last_board == t.plan[t.k][4]
                         and Counter(p[1] for p in tray) == Counter(s[0][1] for s in t.plan[t.k:]))
            if refill or (chain and self.clearing):
                frame = (t.planned_at, tuple((shape, centres[i]) for i, shape, _ in tray))
                chain = self.refill_frame == frame
                self.refill_frame = frame
            else:
                self.refill_frame = None
            if not chain and steady <= .25:
                return None  # let the board settle before counting either a landing or a miss
            if t.last_board != before:
                got = landed(before, t.last_board, cells)
                outcome = 'target' if got == (r0, c0) else 'off-target' if got else 'unknown'
                if got != (r0, c0):
                    log.warning('Unexpected board: target=%s landed=%s cells=%s before=%016x after=%016x offset=%s '
                                'expected=%s box=%s input_ms=%s', (r0, c0), got, cells, before, t.last_board, self.off,
                                hex(self.expected) if self.expected is not None else None, box[:3], self.input_ms)
                if got and got != (r0, c0):
                    self.learn(got[0] - r0, got[1] - c0)
                else:
                    self.correction = None
                    if got:
                        self.calibrated = True
                self.sent, self.misses = None, 0
                self.idle_since = None
            elif now - at > 2.5:  # nothing changed: it fell back to the tray (dropped off the board, or no pickup)
                outcome = 'miss'
                self.sent, self.misses = None, self.misses + 1
                self.correction = None
                log.warning('Miss %d: target=%s cells=%s board=%016x offset=%s paused=%s box=%s input_ms=%s',
                            self.misses, (r0, c0), cells, before, self.off, self.misses >= 2 or self.paused,
                            box[:3], self.input_ms)
                if self.misses >= 2:
                    self.paused = True
            else:
                return None
            if self.request_timing:
                route, elapsed = self.request_timing
                log.warning('Move: route=%s result=%s roundtrip_ms=%s resolve_ms=%.1f frame_ms=%s',
                            route, outcome, elapsed, (now - at) * 1000, frame_ms)
                self.request_timing = None
        if self.paused:
            return f'Autoplay paused (Space resumes). Finger offset {self.off[0]:+.1f}, {self.off[1]:+.1f} cells' + \
                   (' — 2 drags missed' if self.misses >= 2 else '')
        if not t.plan or t.k >= len(t.plan):
            return None
        if self.settle_plan != (t.planned_at, t.k):
            self.settle_plan = t.planned_at, t.k
            self.think_until = now + random.uniform(.15, .4) if not chain and random.random() < .02 else 0
            self.settle = random.uniform(.3, .38)
        if not chain and min(steady, now - max(t.planned_at, self.think_until)) < self.settle:
            return None  # wait out slide-ins, clears and fresh re-plans
        (_, cells, _), r0, c0, _, before, lines = t.plan[t.k]
        here = [centres[i] for i, c, _ in tray if c == cells]
        if t.last_board != before or not here:
            return None  # the tracker is about to re-plan
        self.drag(a, here[0], target(box, r0, c0, cells, self.off))
        self.sent = before, cells, r0, c0, now
        self.expected = t.boards()[t.k + 1]
        self.clearing, self.clear_since, self.recovery = bool(lines), None, None
        self.refill_board = self.expected if t.k + 1 == len(t.pieces) else None
        self.refill_frame = None


# ---------- window ----------

MUTED = '#9aa1c4'  # the rest of the palette lives in ui/src/main.rs


class App:
    stream = None
    frame_at = float('-inf')
    auto = None
    crop_win = None
    tray_cache = None
    last_error = None
    stale = None

    def tray(self, a, box, board=None):
        crop, _, _ = tray_crop(a, box)
        t = self.track
        expected = ()
        if self.auto and t.plan and len(t.plan) == len(t.pieces) and box[2] >= 480:
            boards = t.boards()
            k = t.k + 1 if t.k < len(t.plan) and board == boards[t.k + 1] else t.k
            if board == boards[k]:
                expected = tuple(sorted(s[0][1] for s in t.plan[k:]))
        key = box[:3], expected
        if self.tray_cache is not None:
            geometry, pixels, result = self.tray_cache
            # A full read stays valid when the new plan enables reduced sampling; don't shift pickup centres.
            if geometry in (key, (box[:3], ())) and np.array_equal(crop, pixels):
                return result  # centres are absolute window coordinates
        centres = {}
        if expected:
            pieces = tuple(read_tray(a, box, centres, stride=2))
        if not expected or tuple(sorted(p[1] for p in pieces)) != expected:
            centres.clear()
            pieces = tuple(read_tray(a, box, centres))
        result = pieces, centres
        self.tray_cache = key, crop.copy(), result
        return result

    continuous = False
    candidate = tapped = None

    def input_source(self, win):
        if self.stream is not None:
            return self.stream.connected() and time.monotonic() - self.frame_at < .2
        return any(mirror(c) and c['at'] + c['size'] == win for c in visible_clients())

    def round_menu(self, a, win, previous):
        if not self.auto or self.auto.pts != (834, 1194):
            return False
        button = round_button(a)
        if not button or not self.input_source(win):
            return False
        self.candidate = win, button
        if previous != self.candidate:
            self.tap_at = time.monotonic() + random.uniform(.12, .28)
        elif self.tapped != button and time.monotonic() >= self.tap_at:
            name, y = button
            self.tapped = button  # never retry a lingering prompt or an ambiguous POST
            self.track, self.box, self.tray_cache = Tracker(), None, None
            self.auto.sent = self.auto.refill_frame = self.auto.refill_board = None
            self.auto.clear_since = self.auto.recovery = None
            self.auto.correction = None
            self.auto.misses = 0
            self.send(plan=[], k=0, board=0)
            self.status(f'Continuous play: {name}…')
            self.auto.tap(y)
            self.auto.idle_since = None
        return True

    def __init__(self, autoplay, url, ui, commands):
        self.ui, self.commands, self.sent = ui, commands, {}
        self.track, self.box, self.win, self.lost = Tracker(), None, None, False
        if autoplay:
            self.auto = Autoplay(url or os.environ.get('WDA_URL', 'http://localhost:8100'))
        self.status('Starting…')

    def send(self, **msg):
        msg = {k: v for k, v in msg.items() if self.sent.get(k) != v}  # the window keeps the rest
        if msg:
            self.sent.update(msg)
            try:
                self.ui.stdin.write(json.dumps(msg) + '\n')
                self.ui.stdin.flush()
            except BrokenPipeError:
                pass  # window closed: its reader thread ends the loop

    def command(self, msg):
        if msg.get('pause') and self.auto:
            self.toggle_pause()
        if 'continuous' in msg:
            self.continuous = msg['continuous']
        if msg.get('mirror') and self.auto and self.mirror_until is None:
            self.mirror_until, self.mirror_started = time.monotonic() + 30, False
            self.send(mirror=(True, 'Starting the iPad mirror. Keep the iPad unlocked…'))

    mirrors = mirror_until = None

    def open_mirror(self):
        """One step towards an open mirror. True once its window is open and autoplay reads from it."""
        if mirror_open():
            if self.stream is None or not self.stream.connected():
                with video_source(False) as self.stream:
                    pass
            return True
        if time.monotonic() > self.mirror_until:
            for proc in self.mirrors:
                proc.terminate()
            raise OSError('The iPad mirror did not open. Unlock or replug the iPad, then try again.')
        if not self.mirror_started and not self.auto.paused:
            self.toggle_pause()
        if not self.auto.ready():
            return False  # starting the mirror resets USB: let the current touch finish
        if self.mirrors and self.mirrors[0].poll() is not None:
            error = self.mirrors.pop().stderr.read().strip()
            if self.mirror_started:
                raise OSError(error or 'The iPad mirror closed.')
        if not self.mirrors:  # otherwise it's starting, or the previous one is still closing
            start_mirror(self.mirrors)
            self.mirror_started = True
        return False

    def mirror_step(self):
        try:
            if not self.open_mirror():
                return
            error = ''
        except Exception as e:
            log.exception('Mirror launch failed')
            error = str(e)
        self.mirror_until = None
        self.send(mirror=(False, error))

    def show_state(self):
        """Always-on autoplay indicator; also catches pauses Autoplay sets itself (misses, failed POSTs)."""
        if self.auto:
            self.send(paused=self.auto.paused)

    def toggle_pause(self):
        if not self.auto:
            return
        self.auto.paused = not self.auto.paused
        self.auto.correction = None
        self.auto.idle_since = None
        self.auto.misses = 0
        self.show_state()
        self.status('Autoplay paused (Space resumes).' if self.auto.paused else 'Autoplay resumed.')

    def status(self, msg, colour=MUTED):
        self.send(status=(msg, colour))

    def run(self):
        delay = 0
        while True:
            try:
                msg = self.commands.get(timeout=delay)
            except queue.Empty:
                self.tick()
                delay = random.uniform(.004, .007) if self.auto else .005
                if self.auto and self.auto.pending and not self.auto.pending.done():
                    delay = max(delay, min(.025, self.auto.capture_at - time.monotonic()))
                elif self.lost or (self.auto and self.auto.paused):
                    delay = random.uniform(.08, .15)
                elif self.auto:
                    delay = max(delay, self.auto.think_until - time.monotonic())
                continue
            if msg is None:
                return  # window closed
            self.command(msg)
            delay = 0

    def tick(self):
        self.heartbeat = time.monotonic()
        self.capture_ms = self.detect_ms = None
        if self.mirror_until is not None:
            self.mirror_step()
            return self.show_state()
        try:
            reason = self.update()
            self.last_error = None
        except Exception as e:  # keep watching; a bad frame shouldn't kill the window
            reason = 'frame-error'
            if self.last_error != (type(e), str(e)):
                log.exception('Frame failed: board=%s drag=%s', self.track.last_board, self.auto and self.auto.sent)
                self.last_error = type(e), str(e)
            self.status(f'Error: {e}', '#ff6b6b')
        self.show_state()
        if self.auto:
            a = self.auto
            if a.paused or (self.track.plan == [] and not self.continuous):
                a.idle_since = None
            elif a.idle_since is None:
                a.idle_since = self.heartbeat
            elif self.heartbeat - a.idle_since >= 15:
                t = self.track
                expected = a.expected if a.sent else t.boards()[t.k] if t.plan else None
                log.warning('Autoplay idle for 15s: reason=%s lost=%s seen=%s step=%s drag=%s pending=%s menu=%s '
                            'box=%s expected=%s capture_ms=%s detect_ms=%s solve_ms=%s input_ms=%s',
                            reason, self.lost, t.seen, t.k, a.sent, a.pending is not None, self.candidate,
                            self.box, expected, self.capture_ms, self.detect_ms, t.solve_ms, a.input_ms)
                a.idle_since = float('inf')  # one report until a landing, menu tap or pause

    def capture(self, win, last):
        """Use a crop only for a validated 1:1 window. Never search a padded frame for a board."""
        x, y, w, h = win
        if last and win == self.crop_win:
            bx, by, s = last[:3]
            left, right = max(0, bx - s // 8), min(w, bx + s + s // 8)
            top, bottom = max(0, by - s // 8), min(h, by + s * 7 // 4)
            if self.continuous:  # keep the title and all menu labels in the centre strip
                top, bottom = 0, h
                left, right = min(left, w // 3), max(right, w - w // 3)
            try:
                region = grab(x + left, y + top, right - left, bottom - top)
            except (OSError, subprocess.SubprocessError, ValueError):
                region = None
            if region is not None and region.shape[:2] == (bottom - top, right - left):
                # Preserve full-window letterboxing and absolute pickup/drop coordinates.
                a = np.zeros((h, w, 3), np.uint8)
                a[top:bottom, left:right] = region
                if still_there(a, last):
                    return a, last
        a = grab(*win)
        self.crop_win = win if sys.platform == 'linux' and a.shape[:2] == (h, w) else None
        return a, None

    def update(self):
        # Start sampling near the previous response time, or immediately on an early reply.
        overlapping = self.auto and not self.auto.ready()
        if overlapping and time.monotonic() < self.auto.capture_at:
            return 'input'
        auto = self.auto
        start = time.perf_counter()
        if self.stream is not None:
            sample = self.stream.sample()
            if sample is None or time.monotonic() - sample[0] >= .2:
                self.candidate = self.box = self.tray_cache = None
                self.lost, self.lost_at = True, time.monotonic()
                if auto and not auto.paused:
                    self.toggle_pause()
                self.status('USB video stopped. Check the mirror before resuming.', '#ff9f43')
                return 'stale-stream'
            if self.frame_at == sample[0]:
                return 'waiting-frame'
            self.frame_at, frame = sample
        stale, self.stale = self.stale, None
        if auto and auto.sent and auto.clear_since is not None and time.monotonic() - auto.clear_since >= 3:
            log.warning('Clear timeout: expected=%016x box=%s; reacquiring board', auto.expected, self.box)
            self.status('Clear not confirmed. Checking the board and tray again…', '#ff9f43')
            self.box = self.tray_cache = auto.clear_since = auto.refill_frame = None
            auto.recovery = ()
        recovery = auto.recovery if auto and auto.sent else None
        if auto and recovery is not None:
            auto.recovery = ()  # a missing or rejected frame breaks confirmation
        previous, self.candidate = self.candidate, None
        box = None
        windows = ([[0, 0, frame.shape[1], frame.shape[0]]] if self.stream is not None
                   else game_windows(mirrors_only=auto is not None))
        for win in windows:
            last = self.box if win == self.win else None
            crop = auto and not self.lost and not stale and auto.clear_since is None and recovery is None
            try:
                if self.stream is not None:
                    a, cached = frame, None
                else:
                    a, cached = self.capture(win, last if crop else None)
                captured = time.perf_counter()
                self.capture_ms = round(1000 * (captured - start), 1)
            except (OSError, subprocess.SubprocessError, ValueError):
                continue  # a window can close between discovery and capture
            if (self.continuous and self.auto and not self.auto.paused and not overlapping
                    and self.round_menu(a, win, previous)):
                return 'menu'
            box = cached or find_board(a, last)
            if not box and self.stream is not None and last is None:
                # YUV conversion can bring dark tiles within the normal tolerance of black bars.
                box = find_board(a, tolerance=16)
            # Even after losing the cached size, a tiny corner of a glowing board isn't a new iPad game.
            if auto and box and box[2] < min(a.shape[:2]) / 4:
                if not self.lost:
                    log.warning('Rejected small board: box=%s frame=%s', box, a.shape[:2])
                box = None
            if box or (win == self.win and self.box):
                break  # board briefly hidden in its own window (line-clear glow): don't full-search every other one
            start = time.perf_counter()
        if not box:
            if not self.lost:
                self.lost_at = time.monotonic()
            elif time.monotonic() - self.lost_at > 3:
                self.box = None  # gone for good (zoomed, new game screen): search afresh, smaller boards allowed
            self.lost = True
            self.status('Open Block Blast (in a browser or an iPad mirror) and keep the whole game on screen.')
            return 'no-board'
        off = off_grid(a, box)  # a piece in hand, or Jungle's tiger: not on the grid
        board = read_board(a, box)
        if box is self.box and off & board:
            # A cached box can include Jungle's margins even when all cell centres still agree.
            fitted = snap_to_grid(a, box)
            if fitted != box and not off_grid(a, fitted):
                corrected = read_board(a, fitted)
                # A wide grid can include scenery. Only drop stray cells if the refill matches the sent move.
                if corrected == board or (self.auto and self.auto.sent and corrected == self.auto.refill_board
                                          and (corrected ^ board) & ~off == 0):
                    if cached:  # the corrected tray may extend past the captured pixels
                        self.crop_win = None
                        return 'refit'
                    box, board, off = fitted, corrected, 0
        self.detect_ms = round(1000 * (time.perf_counter() - captured), 1)
        if recovery is not None and (off or any(board & line == line for line in LINES)):
            return 'recovering'
        self.box, self.win = box, win
        board &= ~off
        if overlapping and board != auto.expected:
            return 'input'  # don't scan the tray on a pre-response frame we can't use
        if recovery is None and auto and auto.clearing and auto.sent and board not in (auto.sent[0], auto.expected):
            # A clear banner can outlast the ordinary settle delay. Real off-target drops still count.
            if landed(auto.sent[0], board, auto.sent[1]) is None:
                now = time.monotonic()
                if auto.clear_since is None:
                    auto.clear_since = now
                    auto.rescan_at = now + .75
                    log.warning('Clear pending: expected=%016x observed=%016x off=%016x box=%s', auto.expected, board, off, box)
                if now < auto.rescan_at:
                    auto.refill_frame = None
                    self.track.board_since = now
                    return 'clear'
                fresh = rescan(a, box)
                if fresh:
                    board = read_board(a, fresh)
                if not fresh or any(board & line == line for line in LINES):
                    self.detect_ms = round(1000 * (time.perf_counter() - captured), 1)
                    auto.rescan_at = now + .75
                    return 'clear'
                self.box = box = fresh
                off = 0
                self.tray_cache = None
                auto.clear_since = None
                auto.clearing = board == auto.expected  # other outcomes use normal off-plan settling
        tray, centres = self.tray(a, box, board)
        self.detect_ms = round(1000 * (time.perf_counter() - captured), 1)
        if overlapping and not auto.ready():
            return 'input'
        if len(tray) > 3:
            return 'invalid-tray'
        now = time.monotonic()
        if auto and recovery is not None:
            key = win, box[:3], board, tuple((shape, centres[i]) for i, shape, _ in tray)
            if not tray or key != recovery:
                auto.recovery = key
                self.box = self.tray_cache = None
                return 'recovering'
            auto.recovery = None
            auto.clearing = board == auto.expected
            self.track.board_since = now
            log.warning('Clear recovered: expected=%016x observed=%016x box=%s', auto.expected, board, box)
            self.status('Board and tray confirmed.')
        if off & LINES[7] and self.track.plan:
            # The tiger can hide occupied cells just as a move lands. Skip planning and input together.
            expected = self.track.boards()[self.track.k:self.track.k + 2]
            if board not in expected and any(board | (e & LINES[7]) == e for e in expected):
                self.track.board_since = now
                return 'overlay'
        if self.track.update((board, tray), now, off) or self.lost:
            self.lost = False
            self.draw() if self.track.plan is not None else self.status('Reading the pieces…')
        # only drag in the iPad mirror: the board could be in a browser tab
        if not auto or not self.input_source(win):
            return 'no-mirror'
        t = self.track
        frame_ms = round(1000 * (time.perf_counter() - start), 1)
        if msg := auto.act(t, a, box, tray, centres, now, frame_ms):
            self.status(msg, '#ff9f43')
        if auto.sent:
            self.tapped = None  # a gameplay drag re-arms the next round's menu
            return 'landing'
        if not tray or not t.plan or t.k >= len(t.plan):
            return 'no-tray' if not tray else 'no-move'
        if auto.paused or auto.misses or off or board != t.plan[t.k][4] or t.plan[t.k][0][1] in t.seen[1]:
            return 'settling'
        # A tray that's merely short could be a pickup. Require a different, stable deal.
        left = Counter(p[1] for p in t.pieces) - Counter(s[0][1] for s in t.plan[:t.k])
        if Counter(t.seen[1]) <= left:
            return 'missing-piece'
        key = win, box, t.planned_at, t.seen, tuple(centres.values())
        self.stale = stale if stale and stale[0] == key else (key, now)
        if now - self.stale[1] < 1.5:
            return 'checking-tray'
        self.stale = None
        fresh = rescan(a, box)
        if not fresh or read_board(a, fresh) != board or tuple(p[1] for p in read_tray(a, fresh)) != t.seen[1]:
            return 'rescan-mismatch'
        self.box, self.tray_cache = fresh, None
        t.solve(board, tray, now, t.combo_at(t.k))
        log.warning('Stale plan recovered: board=%016x box=%s tray=%s', board, fresh, t.seen[1])
        self.draw()
        return 'replanned'

    def draw(self):
        t = self.track
        self.send(board=t.board, k=t.k, plan=[
            {'colour': colour, 'cells': cells, 'mask': m, 'before': before, 'lines': n,
             'clears': [j for j, ln in enumerate(LINES) if n and (before | m) & ln == ln]}  # rows 0-7, columns 8-15
            for (_, cells, colour), _, _, m, before, n in t.plan or ()])
        if not t.plan:
            self.status('No piece fits. Game over.', '#ff6b6b')
        elif t.placed < len(t.pieces):
            self.status(f'Only {t.placed} of {len(t.pieces)} pieces fit. This is the best you can do.', '#ff9f43')
        else:
            streak, since = t.combo_at(t.k)
            keep = f'  Streak {streak}: clear a line within {WINDOW - since} move{"s" * (WINDOW - since > 1)}.' if streak else ''
            self.status('Put each piece where it is outlined in white. This plan stays up while you drag.' + keep)


def start_ui():
    """Builds the Rust window (nix caches it), starts it, and returns it with a queue of its commands."""
    here = os.path.dirname(os.path.abspath(__file__))
    exe = os.path.join(here, 'blockblast-ui')  # prebuilt by the Nix package
    if not os.path.exists(exe):
        out = subprocess.check_output(['nix', 'build', '--impure', '--no-link', '--print-out-paths', '-f',
                                       os.path.join(here, 'ui')], text=True)
        exe = os.path.join(out.split()[-1], 'bin', 'blockblast-ui')
    proc = subprocess.Popen([exe], text=True, bufsize=1, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    commands = queue.Queue()

    def read():
        for line in proc.stdout:
            try:
                commands.put(json.loads(line))
            except ValueError:
                pass
        commands.put(None)  # window closed
    threading.Thread(target=read, daemon=True).start()
    return proc, commands


def mirror_open():
    if 'SWAYSOCK' in os.environ and 'HYPRLAND_INSTANCE_SIGNATURE' not in os.environ:
        return bool(sway_clients(qvh_handles=True))
    return any(c['title'] == 'qvh' for c in hypr('clients'))


def start_mirror(mirrors):
    mirrors.append(subprocess.Popen(['mirror-ipad'], stderr=subprocess.PIPE, text=True))


def menu(ui, commands, mirrors):
    """The picked mode, or None if the window closed. A mirror started here goes in `mirrors` for the caller to stop."""
    mode, shown = None, None

    def status(text, colour=MUTED):
        nonlocal shown
        if shown != text:
            shown = text
            try:
                ui.stdin.write(json.dumps({'status': [text, colour]}) + '\n')
                ui.stdin.flush()
            except BrokenPipeError:
                pass  # window closed: its reader thread sends None

    while True:
        try:
            msg = commands.get(timeout=.5)
        except queue.Empty:
            msg = {}
        if msg is None:
            return None
        mode = msg.get('mode', mode)
        if msg.get('mirror') and not mirrors and not mirror_open():  # a second mirror would reset the first one's USB
            try:
                start_mirror(mirrors)
            except OSError as e:
                status(f'Could not start mirror-ipad: {e}', '#ff6b6b')
        if mirrors and mirrors[0].poll() is not None:
            error = mirrors.pop().stderr.read().strip() or 'The iPad mirror closed.'
            if mode:
                raise OSError(error)
            status(error, '#ff9f43')
        elif mirrors and not mirror_open():
            status('Starting the iPad mirror. Keep the iPad unlocked…')
            continue  # starting the mirror re-enumerates USB, so nothing else may use the cable yet
        elif mirrors or msg.get('mirror') and mirror_open():
            status('iPad mirror is open.')
        if mode:
            return mode


if __name__ == '__main__':
    ui, mirrors = None, []
    try:
        ui, commands = start_ui()
        usb = '--usb' in sys.argv
        if '--autoplay' in sys.argv or '--manual' in sys.argv:
            autoplay = '--autoplay' in sys.argv
        else:
            mode = menu(ui, commands, mirrors)
            if mode is None:
                sys.exit()  # closed at the menu
            autoplay = mode == 'auto'
            if autoplay:  # same as the usual `WDA_PROFILE=1 ./blockblast.py --autoplay --usb`
                usb = True
                os.environ.setdefault('WDA_PROFILE', '1')
        ui.stdin.write(json.dumps({'mode': 'auto' if autoplay else 'manual', 'status': ['Starting…', MUTED]}) + '\n')
        ui.stdin.flush()
        background = '--background' in sys.argv
        with video_source(background) as stream, usb_url() if autoplay and (usb or background) else nullcontext() as url:
            app = App(autoplay, url, ui, commands)
            app.stream, app.mirrors = stream, mirrors
            if stream and not isinstance(stream, SwayMirror) and app.auto and app.auto.pts != (834, 1194):
                raise ValueError('Background autoplay requires the upright 834 × 1194 iPad.')
            with diagnostics(app=app):
                app.run()
    except (OSError, subprocess.SubprocessError, http.client.HTTPException, ValueError) as e:
        message = f'Could not start Block Blast helper: {e}'
        print(message, file=sys.stderr)
        if ui and ui.poll() is None:  # show it in the window too, until it's closed
            try:
                ui.stdin.write(json.dumps({'status': [message, '#ff6b6b']}) + '\n')
                ui.stdin.flush()
                ui.wait()
            except BrokenPipeError:
                pass
        sys.exit(1)
    finally:
        for mirror_proc in mirrors:
            mirror_proc.terminate()  # mirror-ipad hands the iPad back to normal USB mode before it exits
            mirror_proc.wait()
