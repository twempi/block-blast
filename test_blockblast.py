#!/usr/bin/env -S nix shell --impure --expr "with import (builtins.getFlake ''nixpkgs'') {}; buildEnv { name = ''blockblast''; paths = [ (python3.withPackages (p: [p.tkinter p.numpy p.scipy])) gcc ]; }" --command python3
"""Self-checks: ./test_blockblast.py
Fixtures are real frames from blockblast.co (headless screenshots with DOM ground truth, and live grabs of
Edward's window), and block-blast.app, colorblock.cc, blockblastonline.com, blockblast.co's challenge banner and
gold theme, Edward's iPad mirrored with UxPlay, and Jungle Blocks (boards read by eye)."""
import glob, gzip, json, os, tempfile
import numpy as np
from blockblast import C_SOLVER, NO_STREAK, Tracker, best, clear_bonus, drop, find_board, fits, grow, off_grid, parse_ppm, placements, read_board, read_tray, settled_board, solve, step

HERE = os.path.dirname(os.path.abspath(__file__))


def bits(rows):
    return sum(1 << 8 * r + c for r in range(8) for c in range(8) if rows[r][c] == '#')


def piece(i, *cells):
    return i, tuple(cells), '#ffffff'


# solver: a 1x1 must go in the single gap of the nearly full bottom row and clear it
board = bits(['........'] * 7 + ['###.####'])
placed, _, plan = solve(board, [piece(0, (0, 0))])
assert placed == 1 and plan[0][1:3] == (7, 3) and plan[0][5] == 1, plan

# solver: order matters - the 1x5 and 1x2 only fit after the 1x1 completes row 4
board = bits(['.#######'] * 4 + ['#######.'] + ['.#######'] * 2 + ['########'])
dot, bar, pair = piece(1, (0, 0)), piece(0, *((r, 0) for r in range(5))), piece(2, (0, 0), (0, 1))
placed, _, plan = solve(board, [bar, dot, pair])
assert placed == 3 and plan[0][0] != bar, plan  # (any order that places all 3; streak scoring picks between them)

# look-ahead: fits() finds empty rectangles without wrapping across rows
grid4 = bits([('..#..#..', '########')[r in (2, 5)] for r in range(8)])  # only 2x2 rooms
assert fits(0, 3, 3) and fits(0, 1, 5) and not fits(0, 1, 9) and not fits(grid4, 3, 3) and not fits(grid4, 1, 5)
assert fits(grid4, 2, 2) and not fits(bits(['####....', '.#######'] + ['########'] * 6), 1, 5)  # 4 + wrapped 1 != 5
# combo: clearing 2 lines at once beats two single clears, and a streak raises each clear
assert clear_bonus(2, 0) > 2 * clear_bonus(1, 0) and clear_bonus(1, 2) > clear_bonus(1, 0) and clear_bonus(0, 5) == 0
# streak rule: after a clear, a clear within the next 3 moves keeps it; 3 moves without one end it
c = step(*NO_STREAK, 1)
assert c == (1, 0) and step(*step(*c, 0), 0) == (1, 2) and step(*step(*step(*c, 0), 0), 0)[0] == 0
assert step(*step(*step(*c, 0), 0), 1) == (2, 0)  # saved on the 3rd move
# with 1 move left in a streak, the solver clears now (the 1x1 into row 7) even though elsewhere looks tidier
board = bits(['........'] * 7 + ['###.####'])
assert solve(board, [piece(0, (0, 0))], (3, 2))[2][0][5] == 1
# Fill the second row's extra gap, then clear both with a domino, unless the streak expires now.
rows = bits(['.#######', '..######'] + ['........'] * 6)
vertical = piece(2, (0, 0), (1, 0))
for since, expected in [(1, [0, 2]), (2, [1, 1])]:
    lines = [s[5] for s in solve(rows, [dot, vertical], (5, since))[2]]
    assert lines == expected, (since, lines)
# spacing clears: with two clears in hand, save one for the end (clear, filler, clear), so the next tray starts with the full window
two = bits(['###.####'] + ['........'] * 6 + ['####.###'])
for combo in (NO_STREAK, (2, 0)):
    lines = [s[5] for s in solve(two, [piece(0, (0, 0)), piece(1, (0, 0)), piece(2, (0, 0), (0, 1), (0, 2))], combo)[2]]
    assert sum(map(bool, lines)) == 2 and lines[-1], (combo, lines)
# one clear in hand and the streak live with 3 moves left: place the fillers first, clear on the last move
lines = [s[5] for s in solve(board, [piece(0, (0, 0)), piece(1, (0, 0), (1, 0)), piece(2, (0, 0), (0, 1), (0, 2))], (2, 0))[2]]
assert lines == [0, 0, 1], lines

# the C solver matches the Python one exactly (same plan, same tie-breaks) on random boards, trays and streaks
assert C_SOLVER is not None
import random
rng, shapes = random.Random(0), [((0, 0),), ((0, 0), (0, 1)), ((0, 0), (1, 0), (1, 1)), tuple((0, c) for c in range(5)),
                                 tuple((r, 0) for r in range(4)), tuple((r, c) for r in range(3) for c in range(3)), ((0, 1), (1, 0), (1, 1), (1, 2))]
for _ in range(150):
    b = sum(1 << i for i in range(64) if rng.random() < rng.choice((.2, .4, .6)))
    ps, combo = [piece(i, *rng.choice(shapes)) for i in range(rng.randint(1, 3))], (rng.randint(0, 4), rng.randint(0, 3))
    want = best(b, tuple(ps), *combo)
    assert solve(b, ps, combo) == want, (hex(b), ps, combo)

# tracker: the plan stays up while a piece is in hand, however long it's held
L, dot, pair = piece(0, (0, 0), (1, 0), (1, 1)), piece(1, (0, 0)), piece(2, (0, 0), (0, 1))
t, b0 = Tracker(), bits(['........'] * 7 + ['####.###'])
assert t.update((b0, (L, dot, pair)), 0)  # planned on the very first frame
plan = t.plan
held = tuple(p for p in (L, dot, pair) if p != plan[0][0])
for now in (1, 1.25, 9, 60):  # piece picked up: tray is one short, board unchanged
    assert not t.update((b0, held), now) and t.plan is plan and t.k == 0
b1 = drop(b0, plan[0][3])[0]  # dropped where the plan said: same plan, next step lit
assert t.update((b1, held), 61) and t.plan is plan and t.k == 1
# Once the tray has settled, a distorted pickup must not replace the plan.
drag = Tracker()
drag.update((0, (L, pair)), 0)
original = drag.plan
assert not drag.update((0, (dot, pair)), 1) and drag.plan is original
# A ghost on the exact target is not a drop while the piece still overlaps its edges.
target, rest = original[0][3], (original[1][0],)
for now in (2, 2.4, 5):
    assert not drag.update((target, rest), now, held=grow(target) & ~target) and drag.k == 0
assert drag.update((target, rest), 5.3) and drag.k == 1 and drag.plan is original
# second piece dropped somewhere else: re-plan the last piece from the real board, even mid-drag of the third
other = next(m for *_, m in placements(b1, plan[1][0][1]) if m != plan[1][3])
b2 = drop(b1, other)[0]
t.update((b2, ()), 62)  # off-plan drops wait .25 s for the board to stop moving
assert t.update((b2, ()), 62.3) and [s[0] for s in t.plan] == [plan[2][0]], t.plan
b3 = drop(b2, t.plan[0][3])[0]
t.update((b3, ()), 63)
assert t.k == 1
new = (piece(0, (0, 0), (0, 1), (0, 2)), dot, pair)  # every piece down and a fresh set arrives: new plan
assert t.update((b3, new), 64) and t.k == 0 and len(t.plan) == 3
# last piece dropped off-plan in the same frame the next set shows up: plan that set at once, don't stall
last = t.plan[2]
b4 = drop(drop(drop(b3, t.plan[0][3])[0], t.plan[1][3])[0], next(m for *_, m in placements(t.plan[2][4], last[0][1]) if m != last[3]))[0]
t.k, nxt = 2, (dot, pair, L)
t.update((b4, nxt), 65)
assert t.update((b4, nxt), 65.3) and t.pieces == list(nxt) and t.board == b4

# one-piece trays (Jungle Blocks): each new piece is planned at once, not after the 1.5 s settle wait
t = Tracker()
t.update((0, (dot,)), 0)
b = drop(0, t.plan[0][3])[0]
assert t.update((b, (pair,)), .1) and t.pieces == [pair]
# the streak carries into the next tray: a clear on the last move of a set leaves a live streak for the new set
t = Tracker()
t.update((b0, (dot,)), 0)
assert t.plan[0][5] == 1 and t.update((drop(b0, t.plan[0][3])[0], (pair,)), .1) and t.combo == (1, 0)

# a set read mid slide-in animation gets re-planned once the full tray reads differently, before any move
t = Tracker()
t.update((b0, (dot, dot, dot)), 0)
assert t.update((b0, (L, dot, pair)), .03) and sorted(p[1] for p in t.pieces) == sorted(p[1] for p in (L, dot, pair))
assert not t.update((b0, (dot, pair)), .06) and t.k == 0  # then picking a piece up still doesn't re-plan
# Jungle deals 1-3 pieces a set: after a set of 3, a set of 2 is planned at once (stuck on "Done" before), and a
# 1x3 read mid slide-in that turns out to be a 1x4 is re-planned even though the tray never held 3 again
bar3, bar4 = piece(3, (0, 0), (1, 0), (2, 0)), piece(4, (0, 0), (1, 0), (2, 0), (3, 0))
t = Tracker()
t.update((0, (dot, pair, L)), 0)
b = 0
for s in t.plan:
    b = drop(b, s[3])[0]
    t.update((b, ()), 1)
assert t.update((b, (bar3, pair)), 1.03) and t.pieces == [bar3, pair]
t.update((b, (bar3,)), 1.1)  # pair picked up: still no re-plan
assert t.pieces == [bar3, pair] and t.update((b, (bar4,)), 1.13) and t.pieces == [bar4]
# Late arrivals can still finish a partial tray without replacing a settled shape.
assert t.update((b, (bar4, pair)), 2) and t.pieces == [bar4, pair]
# An earlier board with a replacement tray must settle, not rewind to pieces that are gone.
t = Tracker()
t.update((0, (dot, pair, L)), 0)
assert t.update((t.boards()[1], ()), 1) and t.k == 1
assert not t.update((0, (bar4,)), 2) and t.k == 1
assert t.update((0, (bar4,)), 2.3) and t.pieces == [bar4]
# a piece in hand over the board (Jungle draws it plus a ghost under it) isn't taken for a drop while it shows
t = Tracker()
t.update((0, (bar3, pair)), 0)
p = next(s for s in t.plan if s[0] == pair)
hover = drop(0, next(m for *_, m in placements(0, pair[1]) if m != p[3]))[0]
for now in np.arange(.03, 3.5, .03):  # Jungle: the piece half-covers the cells next to its ghost
    assert not t.update((hover, (bar3,)), now, held=grow(hover) & ~hover) and t.board == 0
t.update((hover, (bar3,)), 3.6)  # let go there: it's a real drop, planned once the board holds still
assert t.update((hover, (bar3,)), 3.9) and t.board == hover and t.pieces == [bar3]
# ...but Jungle's tiger walking the bottom row (off the grid, away from the drop) doesn't hold up the re-plan
t = Tracker()
t.update((0, (bar3, pair)), 0)
t.update((hover, (bar3,)), .03, held=bits(['........'] * 7 + ['###.....']))
assert t.update((hover, (bar3,)), .3, held=bits(['........'] * 7 + ['.###....'])) and t.board == hover
assert grow(1 << 7) == 1 << 6 | 1 << 7 | 1 << 15 and grow(1 << 8) == 1 | 1 << 8 | 1 << 9 | 1 << 16  # no row wrap

# Jungle Blocks slides a dropped piece into place: one frame shows it a row off. Don't plan from that frame.
t, bar5 = Tracker(), piece(0, *((0, c) for c in range(5)))
t.update((0, (bar5, dot, L)), 0)
slide, landed = bits(['........'] * 7 + ['...#####']), bits(['........'] * 6 + ['...#####', '........'])
slide, landed = (drop(0, m)[0] for m in (slide, landed))
t.update((slide, (dot, L)), .03)
for now in (.06, .1, .2, .4):
    t.update((landed, (dot, L)), now)
assert t.board == landed and len(t.plan) == 2, hex(t.board)
# a board nothing explains (a misread plan) re-plans once the board holds still, even while the tray flickers
t, weird = Tracker(), bits(['#.#.#...'] + ['........'] * 7)
t.update((0, (dot, pair)), 0)
for i, now in enumerate(np.arange(.03, 2, .03)):
    t.update((weird, ((dot, pair), (pair,))[i % 10 < 2]), now)
assert t.board == weird, hex(t.board)

# detection on real frames, plus the same frames with colours swapped round and inverted (a light theme)
for path in sorted(glob.glob(f'{HERE}/fixtures/*.ppm.gz')):
    name = os.path.basename(path)[:-7]
    gt = json.load(open(f'{HERE}/fixtures/{name}.json'))
    img = parse_ppm(gzip.open(path).read())
    looks = [('as is', img), ('hues swapped', img[..., [1, 2, 0]])] + [('inverted', 255 - img)] * ('no_invert' not in gt)
    for look, a in looks:
        a = np.ascontiguousarray(a)
        box = find_board(a)
        assert box and read_board(a, box) == bits(gt['rows']), (name, look, box)
        assert bool(off_grid(a, box) & read_board(a, box)) == name.startswith('drag'), (name, look)
        if 'settled' in gt:  # what's really on the grid once overlays (the walking tiger) are masked out
            assert settled_board(a, box) == bits(gt['settled']), (name, look)
        if gt['pieces'] is not None:  # None: a drag or tutorial animation is in the tray
            got = [sorted(map(list, cells)) for _, cells, _ in read_tray(a, box)]
            assert got == [sorted(p) for p in gt['pieces']], (name, look, got)
# A cached recording preview must not outrank the actual game when its board becomes visible.
from unittest.mock import patch
from blockblast import App, sway_clients, tray_crop
app = App.__new__(App)
game, preview = [0, 0, 1264, 1380], [1284, 0, 1264, 1380]
app.win, app.box, app.track, app.lost = preview, None, Tracker(), False
frame = parse_ppm(gzip.open(f'{HERE}/fixtures/jungle-tray-foliage.ppm.gz').read())
with patch('blockblast.game_windows', return_value=[game, preview]), patch('blockblast.grab', return_value=frame), patch.object(app, 'draw'):
    app.update()
assert app.win == game and len(app.track.plan) == 3
# Jungle's dark margins can pass cached validation while edge tiles look half covered.
for suffix, stale in [('84d33', (312, 394, 656, (13, 13, 6))), ('eb5bf', (262, 330, 654, (15, 16, 8)))]:
    path = f'{HERE}/fixtures/jungle-stall-{suffix}'
    shot = parse_ppm(gzip.open(path + '.ppm.gz').read())
    expected = bits(json.load(open(path + '.json'))['rows'])
    replay = App.__new__(App)
    replay.win, replay.box, replay.track, replay.lost = game, stale, Tracker(), False
    with patch('blockblast.game_windows', return_value=[game]), patch('blockblast.grab', return_value=shot), patch.object(replay, 'draw'):
        replay.update()
    assert replay.track.last_board == expected and len(replay.track.plan) == 1, suffix
# a half-size box inside the board (an empty corner, latched during the game's intro animation) must not stick
a = parse_ppm(gzip.open(f'{HERE}/fixtures/jungle-snap-square.ppm.gz').read())
for wrong in ((634, 318, 279, (17, 17, 12)), (714, 305, 248, (17, 17, 12))):
    assert find_board(a, wrong)[:3] == find_board(a)[:3], find_board(a, wrong)
# a line-clear glow hides the board: don't jump to an empty corner of it (Main Edit2 at 0:50)
glow = parse_ppm(gzip.open(f'{HERE}/fixtures/glow/jungle-line-clear.ppm.gz').read())
assert find_board(glow, (352, 319, 561, (17, 17, 12))) is None
assert find_board(glow) is not None  # with no earlier board (fresh start) a smaller one is still allowed
# sunbeams brighten the empty cells after a dark moment set the empty colour: the board is still there
beams = parse_ppm(gzip.open(f'{HERE}/fixtures/glow/jungle-sunbeams.ppm.gz').read())
lit = find_board(beams, (214, 236, 419, (17, 17, 9)))
assert lit and lit[:3] == (214, 236, 419), lit
assert read_board(beams, lit) == bits(['.....#..', '.....#..', '##......', '####....', '##......', '........', '..#.....', '........']), hex(read_board(beams, lit))
# while a glow hides the board in its own window, the other windows aren't grabbed and full-searched every frame
app.box, app.win, app.lost, grabs = (352, 319, 561, (17, 17, 12)), game, False, []
with patch('blockblast.game_windows', return_value=[game, preview]), patch('blockblast.grab', side_effect=lambda *w: grabs.append(w) or glow), patch.object(app, 'status'):
    app.update()
assert grabs == [tuple(game)] and app.box and app.lost, grabs

# autoplay: window pixels -> iPad points, with the black bars of an aspect-kept mirror
import blockblast
from blockblast import Autoplay, landed, target, to_points
assert to_points(600, 859, 1200, 1718, 834, 1194) == (417, 597)  # qvh stream size -> points: centre stays centre
x, y = to_points(100 + 417, 597, 1034, 1194, 834, 1194)  # 100 px bars left and right
assert abs(x - 417) < 1e-9 and abs(y - 597) < 1e-9
assert target((0, 0, 80), 0, 0, ((0, 0),), (0, 0)) == (5, 5)  # 1x1 at the top-left cell: its centre
assert target((0, 0, 80), 2, 3, ((0, 0), (0, 1)), (0, 1.5)) == (40, 40)  # 1x2: centre between its cells, finger 1.5 lower
board = bits(['........'] * 7 + ['###.####'])
assert landed(board, 0, ((0, 0),)) == (7, 3)  # the dot filled the gap and the row cleared
assert landed(board, board | 1, ((0, 0),)) == (0, 0) and landed(board, board | 3, ((0, 0),)) is None
# read_tray's centres: one per piece, left to right, below the board
a = parse_ppm(gzip.open(f'{HERE}/fixtures/jungle-tray-foliage.ppm.gz').read())
box, centres = find_board(a), {}
tray = read_tray(a, box, centres)
assert sorted(centres) == [p[0] for p in tray] and [c[0] for c in sorted(centres.values())] == [centres[i][0] for i in sorted(centres)]
assert all(box[1] + box[2] < cy < box[1] + 1.75 * box[2] and box[0] - box[2] / 8 < cx < box[0] + 1.125 * box[2]
           for cx, cy in centres.values()), (box, centres)
# A tiger hides a filled bottom cell. Never act on that frame.
tiger = App.__new__(App)
tiger.track, tiger.auto, tiger.lost = Tracker(), Autoplay.__new__(Autoplay), False
tiger.win, tiger.box = game, None
bottom = 15 << 56
tiger.track.update((bottom, (bar4,)), 0)
with (patch('blockblast.game_windows', return_value=[game]), patch('blockblast.grab', return_value=frame),
      patch('blockblast.read_board', return_value=bottom), patch('blockblast.off_grid', return_value=1 << 56),
      patch.object(tiger, 'tray', return_value=((bar4,), {})), patch.object(tiger, 'draw'),
      patch('blockblast.visible_clients', return_value=[{'at': game[:2], 'size': game[2:]}]),
      patch('blockblast.mirror', return_value=True), patch.object(tiger.auto, 'act', return_value=None) as act):
    tiger.update()
    assert tiger.track.last_board == bottom and not act.called

# A wide cached grid picks up foliage and masks the entire right column after a clear.
shot = parse_ppm(gzip.open(f'{HERE}/fixtures/jungle-stall-0f8e5.ppm.gz').read())
replay = App.__new__(App)
replay.win, replay.box, replay.track, replay.lost = game, (310, 356, 662, (13, 13, 6)), Tracker(), False
before = 0xc0404000004040c0
zig = piece(0, (0, 1), (1, 0), (1, 1), (2, 0))
replay.track.update((before, (zig,)), 0)
replay.auto = Autoplay.__new__(Autoplay)
replay.auto.sent = before, zig[1], 2, 6, 1
replay.auto.refill_board = replay.track.boards()[-1]
with (patch('blockblast.game_windows', return_value=[game]), patch('blockblast.grab', return_value=shot),
      patch('blockblast.visible_clients', return_value=[]), patch.object(replay, 'draw')):
    replay.update()
assert replay.track.board == 0x8000000080800080 and len(replay.track.pieces) == 3

# Never let iproxy pick a different device when the cable is unplugged.
with patch('blockblast.subprocess.check_output', return_value='one\ntwo\n'), patch('blockblast.subprocess.Popen') as spawn:
    try:
        with blockblast.usb_url():
            raise AssertionError('ambiguous USB target')
    except OSError:
        assert not spawn.called

os.environ.pop('WDA_PROFILE', None)
os.environ.pop('WDA_DIRECT', None)
# Session setup and touches share a connection. Never replay an ambiguous failed POST.
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
requests = []
class WDA(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def do_GET(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or b'{}')
        requests.append((self.client_address, self.path))
        data = b'{"sessionId":"test","value":{"width":834,"height":1194}}'
        if body.get('profileActions'):
            if self.path.endswith('/wda/directDrag'):
                assert body == dict(x0=123, y0=903, x1=632, y1=137, width=834, height=1194,
                                    pickup=70, travel=185, hold=70, profileActions=True)
            else:
                assert self.path.endswith('/actions')
            data = b'{"value":{"handler":0.1,"coordinates":0.02}}'
        self.send_response_only(500 if self.path.endswith('/actions') and not body.get('profileActions') else 200)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_GET

with ThreadingHTTPServer(('127.0.0.1', 0), WDA) as server:
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with patch('blockblast.CONF', os.devnull + '/unused'):
            client = Autoplay(f'http://127.0.0.1:{server.server_port}')
        try:
            client.tap(940)
        except OSError:
            pass
        else:
            raise AssertionError('ignored WDA failure')
        assert client.paused
        client.paused = False
        assert len(requests) == 3 and len({addr for addr, _ in requests}) == 1, requests
        with patch.dict(os.environ, WDA_PROFILE='1'), patch('builtins.print') as log:
            client.tap(940)
            timing = json.loads(log.call_args.args[1])
            assert timing['coordinates'] == .02 and timing['roundtrip'] >= 0
            assert abs(timing['outside'] + timing['handler'] - timing['roundtrip']) < .001
        with patch.dict(os.environ, WDA_PROFILE='1', WDA_DIRECT='1'), patch('builtins.print') as log:
            with patch('random.randint', side_effect=lambda lo, hi: hi):
                client.drag(np.zeros((1194, 834, 3), np.uint8), (120, 900), (630, 135))
            client.pending.result(timeout=2)
            assert client.ready() and requests[-1][1] == '/session/test/wda/directDrag'
            assert json.loads(log.call_args.args[1])['direct'] is True
        # A completed request alone is not a confirmed move. Keep results separate by route.
        with tempfile.TemporaryDirectory() as folder, blockblast.diagnostics(folder), \
             patch.dict(os.environ, WDA_PROFILE='1'), patch('builtins.print'), patch('random.randint', side_effect=lambda lo, hi: hi):
            for direct, outcome in [('0', 'target'), ('1', 'miss'), ('0', 'unknown')]:
                os.environ['WDA_DIRECT'] = direct
                client.misses = 0
                client.paused = False
                client.drag(np.zeros((1194, 834, 3), np.uint8), (120, 900), (630, 135))
                client.pending.result(timeout=2)
                assert client.ready()
                client.sent, client.expected, client.paused = (0, ((0, 0),), 0, 0, 1), 1, True
                observed = Tracker()
                observed.update(({'target': 1, 'miss': 0, 'unknown': 3}[outcome], (dot,)), 2)
                for now in (2.1, 4, 5):
                    client.act(observed, frame, box, (), {}, now)
            records = [line for line in open(os.path.join(folder, 'incidents.log')) if 'Move:' in line]
            assert len(records) == 3, records
            for line, route, outcome in zip(records, ('w3c', 'direct', 'w3c'), ('target', 'miss', 'unknown')):
                assert f'route={route} result={outcome}' in line and 'roundtrip_ms=' in line and 'resolve_ms=3000' in line
        client.conn.close()
    finally:
        server.shutdown()

finger = Autoplay.__new__(Autoplay)
finger.pts, finger.sid, finger.misses = (200, 200), 'test', 0
from threading import Event
release = Event()
with patch.object(finger, 'wda', side_effect=lambda *args: release.wait(3)):
    finger.drag(frame, (10, 190), (110, 90))
    assert not finger.ready() and not release.is_set()
    app.auto = finger
    with patch('blockblast.game_windows', return_value=[game]), patch('blockblast.grab', return_value=frame) as grab:
        app.update()
        assert not grab.called  # don't capture continuously during a long request
        finger.capture_at = 0
        with patch.object(app.track, 'update', return_value=False) as track:
            app.update()
            assert grab.called and not track.called
            with (patch.object(app, 'tray', return_value=((), {})) as read,
                  patch.object(finger, 'ready', side_effect=lambda: read.called),
                  patch('blockblast.read_board', return_value=123), patch('blockblast.off_grid', return_value=0)):
                app.update()
                assert not track.called and not read.called  # off-plan pre-response frame: skip tray detection
    app.auto = None
    release.set()
    assert finger.pending.result(timeout=1) and finger.ready()
with patch.object(finger, 'wda', side_effect=OSError('offline')):
    finger.drag(frame, (10, 190), (110, 90))
    finger.pending.exception(timeout=1)
    try:
        finger.ready()
    except OSError:
        assert finger.paused and finger.pending is None
    else:
        raise AssertionError('lost WDA failure')
with patch.object(finger, 'wda') as send, patch('random.randint', side_effect=lambda lo, hi: lo):
    finger.drag(np.zeros((200, 200, 3)), (10, 190), (110, 90))
    finger.pending.result(timeout=1)
    assert finger.ready()
moves = [m for m in send.call_args.args[1]['actions'][0]['actions'] if m['type'] == 'pointerMove']
assert [m['duration'] for m in moves] == [0, 145]
assert [m['duration'] for m in send.call_args.args[1]['actions'][0]['actions'] if m['type'] == 'pause'] == [45, 45]
assert [(m['x'], m['y']) for m in moves] == [(7, 187), (108, 88)]

finger.misses = 1
with patch.object(finger, 'wda') as send, patch('random.randint', side_effect=lambda lo, hi: hi):
    finger.drag(np.zeros((200, 200, 3)), (10, 190), (110, 90))
    finger.pending.result(timeout=1)
    assert finger.ready()
retry = [m for m in send.call_args.args[1]['actions'][0]['actions'] if m['type'] == 'pointerMove']
assert [m['duration'] for m in retry] == [0, 280]
assert abs(retry[0]['x'] - 10) <= 3 and abs(retry[-1]['y'] - 90) <= 2

with patch.dict(os.environ, WDA_DIRECT='1'), patch.object(finger, 'wda') as send, patch('random.randint', side_effect=lambda lo, hi: hi):
    finger.drag(np.zeros((200, 200, 3)), (10, 190), (110, 90))
    finger.pending.result(timeout=1)
    assert finger.ready() and send.call_count == 1
    assert send.call_args.args[1] == dict(x0=13, y0=193, x1=112, y1=92, width=200, height=200,
                                          pickup=95, travel=280, hold=70)

# autoplay: drags the planned piece, then learns from where it really landed
blockblast.CONF = f"{os.environ.get('TMPDIR', '/tmp')}/blockblast-autoplay-test.json"
auto, drags = Autoplay.__new__(Autoplay), []
auto.sent, auto.misses, auto.paused, auto.off = None, 0, False, [0.0, 2.0]
auto.drag = lambda a, start, end: drags.append((start, end))
t, dot, img = Tracker(), piece(0, (0, 0)), np.zeros((100, 80, 3), np.uint8)
t.update((board, (dot,)), 0.0)
with patch('random.random', return_value=.019) as roll, patch('random.uniform', side_effect=lambda lo, hi: hi):
    for now in (.1, .5, .87):
        auto.act(t, img, (0, 0, 80), (dot,), {0: (40, 90)}, now)
        assert not drags and auto.think_until == .5  # settle starts after the thinking pause
    roll.assert_called_once()
auto.act(t, img, (0, 0, 80), (dot,), {0: (40, 90)}, 1.0)
assert drags == [((40, 90), (35, 95))], drags  # to the gap (7, 3), finger 2 cells below its centre
auto.misses = 1  # late landing on the retry must not trigger a pause
t.update((board | 1 << 6 * 8 + 3, ()), 3.6)  # it landed a row high, at (6, 3)
auto.act(t, img, (0, 0, 80), (), {}, 3.7)
assert auto.sent and auto.misses == 1
with tempfile.TemporaryDirectory() as folder, blockblast.diagnostics(folder):
    auto.act(t, img, (0, 0, 80), (), {}, 3.9)
    assert 'target=(7, 3) landed=(6, 3)' in open(os.path.join(folder, 'incidents.log')).read()
assert auto.misses == 0
assert auto.off == [0.0, 2.5] and json.load(open(blockblast.CONF)) == auto.off and not auto.sent, auto.off
# A fresh calibration from +3: the teal bar aimed at row 3 landed on row 4 instead.
auto.off, auto.calibrated = [0.0, 3.0], False
auto.sent = board, ((0, 0), (0, 1)), 3, 6, 1.0
t.update((board | (3 << (4 * 8 + 6)), ()), 2.0)
auto.act(t, img, (0, 0, 80), (), {}, 2.4)
assert auto.off == [0.0, 2.5], auto.off
# One low landing at 18:58:17 moved every subsequent release half a cell high.
with patch.object(Autoplay, 'wda', side_effect=[{'sessionId': 'test'}, {'value': {'width': 834, 'height': 1194}}]):
    calibrated = Autoplay('http://localhost:8100')
calibrated.paused = True
tee = ((0, 0), (0, 1), (0, 2), (1, 1))
low, correct = 0x9880b0005039c700, 0x9880b00040110000
for i, result in enumerate((low, correct, low, low)):
    calibrated.sent = 0x9880b0004001c700, tee, 1, 3, 0
    observed = Tracker()
    observed.update((result, (dot,)), 1)
    calibrated.act(observed, img, (0, 0, 80), (dot,), {}, 2)
    assert calibrated.off == json.load(open(blockblast.CONF)) == [0.0, 2.0 if i == 3 else 2.5]
# two drags that never land pause it instead of dragging forever
auto.sent = board, ((0, 0),), 7, 3, 0.0
t2 = Tracker(); t2.update((board, (dot,)), 0.0)
auto.act(t2, img, (0, 0, 80), (dot,), {0: (40, 90)}, 3.0)
assert auto.sent and auto.misses == 1
assert 'missed' in auto.act(t2, img, (0, 0, 80), (dot,), {0: (40, 90)}, 6.0)
# The Rust window gets only what changed; its Space / button presses come back as commands.
import queue
from unittest.mock import MagicMock
ui = MagicMock()
# Without a cached box, a glow can look like a tiny board even in a full-size mirror.
transition = App(False, None, MagicMock(), None)
transition.auto = Autoplay.__new__(Autoplay)
transition.auto.pts = (834, 1194)
with (patch('blockblast.game_windows', return_value=[game]), patch('blockblast.grab', return_value=glow),
      patch.object(transition, 'tray', wraps=transition.tray) as scan, patch('blockblast.visible_clients', return_value=[])):
    assert transition.update() == 'no-board' and transition.box is None and not scan.called
    with patch('blockblast.grab', return_value=frame):
        transition.update()
        assert transition.box == find_board(frame) and scan.called
sent = lambda: [json.loads(c.args[0]) for c in ui.stdin.write.call_args_list]
with patch('blockblast.Autoplay', return_value=auto):
    window = blockblast.App(True, None, ui, queue.Queue())
    window.command({'pause': True})
    assert not auto.paused and not auto.misses and {'paused': False} in sent()
    window.command({'pause': True})
    assert auto.paused and sent()[-2] == {'paused': True}
    window.command({'continuous': True})
    assert window.continuous
    count = len(sent())
    window.show_state()
    assert len(sent()) == count  # unchanged state isn't resent
    window.track.update((board, (dot,)), 0)  # the dot fills row 7's gap
    window.draw()
    plan = next(m['plan'] for m in sent() if 'plan' in m)
    assert plan[0]['clears'] == [7] and plan[0]['lines'] == 1 and plan[0]['before'] == board, plan
    window.commands.put({'pause': True}); window.commands.put(None)
    with patch.object(window, 'tick') as tick:
        window.run()  # the window closing ends the loop
    assert not auto.paused and not tick.called
    auto.think_until = .5
    with patch.object(window, 'tick'), patch('time.monotonic', return_value=.25), \
         patch.object(window.commands, 'get', side_effect=[queue.Empty, {'pause': True}, None]) as get:
        window.run()
        assert get.call_args_list[1].kwargs['timeout'] == .25 and auto.paused
    # Back off while paused, lost or early in a request. Don't sleep past the next capture.
    auto.think_until = 0
    for auto.paused, window.lost, wait, low, high in (
            (True, False, None, .08, .15), (False, True, None, .08, .15),
            (False, False, .8, .02, .03), (False, False, .012, .011, .0121),
            (False, False, None, .004, .007)):
        auto.pending = MagicMock() if wait else None
        if auto.pending:
            auto.pending.done.return_value = False
            auto.capture_at = 1 + wait
        with patch.object(window, 'tick'), patch('time.monotonic', return_value=1), \
             patch.object(window.commands, 'get', side_effect=[queue.Empty, None]) as get:
            window.run()
            assert low <= get.call_args.kwargs['timeout'] <= high, get.call_args
with tempfile.TemporaryDirectory() as folder, blockblast.diagnostics(folder, app=window, timeout=.1):
    import time
    with patch.object(window, 'update', side_effect=TimeoutError('test capture')):
        window.tick(); window.tick()
    with patch.object(window, 'update', side_effect=lambda: time.sleep(.35)):
        window.tick()
    events = open(os.path.join(folder, 'incidents.log')).read()
    assert events.count('TimeoutError: test capture') == 1, events
    assert events.count('Loop stalled') == 1 and 'in tick' in events, events
with tempfile.TemporaryDirectory() as folder, blockblast.diagnostics(folder), \
     patch.object(window, 'update'), patch('blockblast.time.monotonic', return_value=100) as clock:
    auto.paused = True
    window.tick()
    clock.return_value = 150
    window.tick()
    assert not os.path.getsize(os.path.join(folder, 'incidents.log'))
    auto.paused = False
    window.tick()
    clock.return_value = 170
    window.tick(); window.tick()
    assert open(os.path.join(folder, 'incidents.log')).read().count('Autoplay idle') == 1
os.remove(blockblast.CONF)

bars = tuple((i, tuple((0, c) for c in range(n)), '#ffffff') for i, n in enumerate((5, 3)))
t = Tracker()
assert t.update((0, bars), 0) and t.boards()[-1] == 0
assert not t.update((0, bars), 1) and t.k == 0
assert not t.update((0, bars[1:]), 2) and t.k == 0
assert t.update((t.boards()[1], bars[1:]), 3) and t.k == 1
assert t.update((0, ()), 4) and t.k == 2
assert t.update((0, bars), 5) and t.k == 0 and t.combo == (1, 0)

# Chain on the first matching frame, never on a stale tray.
auto.sent, auto.paused = None, False
drags.clear()
centres = {0: (20, 90), 1: (60, 90)}
with patch('random.random', return_value=.02):
    auto.act(t, img, (0, 0, 80), bars, centres, 6)
    assert not auto.think_until
remaining = (t.plan[1][0],)
for now, tray in [(6.4, bars), (6.41, remaining)]:
    t.update((t.boards()[1], tray), now)
    auto.act(t, img, (0, 0, 80), tray, centres, now)
    assert len(drags) == (2 if tray == remaining else 1), drags

# A clear refills the tray. Don't pick up a sliding piece, or wait 300 ms once it stops.
refill = (*bars, piece(2, (0, 0)))
for now, x in [(7, 10), (7.08, 30), (7.16, 30)]:
    t.update((0, refill), now)
    auto.act(t, img, (0, 0, 80), refill, {**centres, 2: (x, 90)}, now)
    assert len(drags) == (3 if now == 7.16 else 2), drags

# Replay the 17:40 clear: an empty animation frame must not replace the real landing.
client = {'title': 'qvh', 'class': '', 'at': game[:2], 'size': game[2:]}
hidden = App(False, None, MagicMock(), None)
hidden.auto = Autoplay.__new__(Autoplay)
browser = dict(client, title='Block Blast', at=preview[:2])
with patch('blockblast.visible_clients', return_value=[browser]) as windows, patch('blockblast.grab', return_value=frame) as capture:
    assert hidden.update() == 'no-board' and not capture.called
    assert blockblast.game_windows() == [preview]
    windows.return_value = [browser, client]
    assert blockblast.game_windows(mirrors_only=True) == [game]
    stream = {**client, 'title': 'iPad — WDA MJPEG', 'class': 'mpv'}
    windows.return_value = [dict(browser, title=stream['title']), dict(stream, title='movie'), stream]
    assert blockblast.game_windows(mirrors_only=True) == [game]
    assert blockblast.game_windows()[0] == game
window = App(False, None, MagicMock(), None)
window.auto = auto
auto.sent, auto.paused, auto.misses = None, False, 0
window.track.update((before, (zig,)), 0)
drags.clear()
with (patch('blockblast.visible_clients', return_value=[client]), patch('blockblast.grab', return_value=shot),
      patch('blockblast.time.monotonic', return_value=1) as clock, patch('random.random', return_value=.5)):
    auto.act(window.track, shot, (310, 356, 662), (zig,), {0: (400, 1300)}, 1)
    assert auto.sent[:4] == (before, zig[1], 2, 6)
    with patch('blockblast.read_board', return_value=0), patch('blockblast.off_grid', return_value=0):
        for clock.return_value in (2, 2.35, 2.55):
            window.update()
        assert window.track.last_board == before and auto.sent and len(drags) == 1
    # A persistent bad cached read needs a fresh grid check, not a timeout-based acceptance.
    clock.return_value = 2.8
    with patch('blockblast.read_board', side_effect=[0, 0x8000000080800080]), patch('blockblast.off_grid', return_value=0):
        window.update()
    assert window.track.last_board != 0 and len(drags) == 1
    for clock.return_value in (2.9, 3.0):
        window.update()
        if len(drags) == 2:
            break
    assert window.track.combo == (1, 0) and len(drags) == 2 and auto.sent[0] == 0x8000000080800080

# Rejected rescans can't keep extending the same clear. Reacquire without replaying the drag.
replay = App(False, None, MagicMock(), None)
replay.auto = auto
replay.track.update((before, (zig,)), 0)
auto.sent = None
drags.clear()
with (patch('blockblast.visible_clients', return_value=[client]), patch('blockblast.grab', return_value=shot),
      patch('blockblast.time.monotonic', return_value=1) as clock, patch('random.random', return_value=.5),
      patch('blockblast.log.warning') as warning):
    auto.act(replay.track, shot, (310, 356, 662), (zig,), {0: (400, 1300)}, 1)
    with patch('blockblast.read_board', return_value=0xff), patch('blockblast.off_grid', return_value=0):
        for clock.return_value in (2, 2.8):
            assert replay.update() == 'clear'  # a complete row still on screen isn't a settled board
        assert replay.detect_ms is not None
    with patch('blockblast.read_board', return_value=0), patch('blockblast.off_grid', return_value=1):
        for clock.return_value in (3.6, 4.4):
            assert replay.update() == 'clear'
        for clock.return_value in (5, 6):
            assert replay.update() == 'recovering'
        assert replay.box is None and replay.track.last_board == before and len(drags) == 1
        assert sum('Clear timeout' in c.args[0] for c in warning.call_args_list) == 1
    for clock.return_value in (6.1, 6.15, 6.18):
        with patch('blockblast.off_grid', return_value=int(clock.return_value == 6.15)):
            assert replay.update() == 'recovering' and len(drags) == 1
    for clock.return_value in (6.2, 6.3, 6.8):
        replay.update()
        if len(drags) == 2:
            break
    assert len(drags) == 2 and auto.sent[0] == 0x8000000080800080 and replay.track.combo == (1, 0)

# A cropped capture must keep full-window coordinates, including with a nonzero window origin.
region = App(False, None, MagicMock(), None)
mirror_win = [50, 90, shot.shape[1], shot.shape[0]]
mirror_client = dict(client, at=mirror_win[:2], size=mirror_win[2:])
region.auto = Autoplay.__new__(Autoplay)
region.auto.paused, region.auto.pts, region.auto.misses = False, (834, 1194), 0
region.auto.drag = MagicMock()
def crop_frame(x, y, w, h):
    return shot[y-90:y-90+h, x-50:x-50+w]

with (patch('blockblast.sys.platform', 'linux'), patch('blockblast.visible_clients', return_value=[mirror_client]),
      patch('blockblast.grab', side_effect=crop_frame) as capture, patch('random.random', return_value=.5),
      patch('blockblast.time.monotonic', return_value=1) as clock):
    region.update()
    assert capture.call_args.args == tuple(mirror_win)
    original = region.box
    points = region.tray_cache[2][1]
    (i, cells, _), row, col, *_ = region.track.plan[0]
    clock.return_value = 2
    region.update()
    x, y, w, h = capture.call_args.args
    assert w * h < shot.shape[0] * shot.shape[1] / 2 and region.box == original
    image, pickup, release_point = region.auto.drag.call_args.args
    assert image.shape == shot.shape and pickup == points[i]
    assert release_point == target(original, row, col, cells, region.auto.off)
    region.continuous = True
    region.update()
    assert capture.call_args.args[2] < mirror_win[2] and capture.call_args.args[3] == mirror_win[3]
    capture.side_effect = [np.zeros((8, 8, 3), np.uint8), shot]
    region.update()
    assert capture.call_args.args == tuple(mirror_win) and region.box == original
    capture.side_effect = [np.zeros_like(crop_frame(*capture.call_args_list[-2].args)), shot]
    region.update()
    assert capture.call_args.args == tuple(mirror_win) and region.box == original

# A mid-tray clear can chain once the remaining piece stops moving.
t = Tracker()
t.combo = (3, 2)
t.update((board, (dot, pair)), 0)
auto.sent = None
drags.clear()
with patch('random.random', return_value=.5):
    auto.act(t, img, (0, 0, 80), (dot, pair), {0: (20, 90), 2: (60, 90)}, 1)
    for now, x in ((2, 20), (2.05, 30), (2.1, 30)):
        t.update((0, (pair,)), now)
        auto.act(t, img, (0, 0, 80), (pair,), {2: (x, 90)}, now)
        assert len(drags) == (2 if now == 2.1 else 1)

# A missing target on an unchanged board needs a stable replacement tray and a fresh scan.
window.track = Tracker()
window.track.combo = (2, 1)
window.track.update((0x8000000080800080, (zig,)), 0)
auto.sent = None
drags.clear()
with (patch('blockblast.visible_clients', return_value=[client]), patch('blockblast.grab', return_value=shot),
      patch('blockblast.time.monotonic') as clock, patch('random.random', return_value=.5),
      patch('blockblast.find_board', wraps=find_board) as scan):
    for clock.return_value, auto.paused in ((1, False), (3, True), (4, False), (4.4, False)):
        window.update()
        assert window.track.pieces == [zig] and not drags
    scan.reset_mock()
    clock.return_value = 6
    window.update()
    assert len(window.track.pieces) == 3 and window.track.combo == (2, 1) and not drags
    assert scan.call_count == 2 and len(scan.call_args.args) == 1
    clock.return_value = 6.5
    window.update()
    assert len(drags) == 1 and auto.sent[0] == 0x8000000080800080

# A short tray alone isn't a new deal. Include the reason and stage timings in the idle report.
auto.sent, auto.idle_since = None, 0
held = window.track.plan[0][0]
rest = tuple(p for p in window.track.pieces if p != held)
with (tempfile.TemporaryDirectory() as folder, blockblast.diagnostics(folder),
      patch('blockblast.visible_clients', return_value=[client]), patch('blockblast.grab', return_value=shot),
      patch.object(window, 'tray', return_value=(rest, {p[0]: (20, 90) for p in rest})),
      patch('blockblast.time.monotonic', return_value=16) as clock):
    window.tick()
    clock.return_value = 20
    window.tick()
    events = open(os.path.join(folder, 'incidents.log')).read()
    assert len(drags) == 1 and window.track.plan[0][0] == held
    assert all(k in events for k in ('reason=missing-piece', 'box=', 'expected=', 'capture_ms=', 'detect_ms=', 'solve_ms=', 'input_ms=')), events

t = Tracker(); t.update((0, bars), 0)
with patch('blockblast.solve', side_effect=AssertionError('invalid tray reached solver')):
    assert not t.update((0, bars + bars), 6) and t.pieces == list(bars)

with (patch('blockblast.game_windows', return_value=[preview, game]),
      patch('blockblast.grab', side_effect=[OSError('gone'), frame]), patch.object(app, 'draw')):
    app.update()
assert app.win == game and not app.lost

with patch.dict(os.environ, SWAYSOCK='test'), patch('blockblast.socket.socket') as sock:
    sock.return_value.__enter__.return_value.recv.side_effect = [b'i3', b'']
    try:
        sway_clients()
    except ConnectionError:
        pass
    else:
        raise AssertionError('accepted truncated Sway response')

expected = {}
pieces = tuple(read_tray(frame, app.box, expected))
first = app.tray(frame, app.box)
assert first == (pieces, expected) and app.tray(frame.copy(), app.box) is first
shifted = (app.box[0] + 1, *app.box[1:])
assert app.tray(np.roll(frame, 1, axis=1), shifted)[1] == {i: (x + 1, y) for i, (x, y) in expected.items()}

changed = frame.copy()
tray_crop(changed, app.box)[0][:] = 0
assert app.tray(changed, app.box) == ((), {})
assert app.tray(frame, app.box) == first

# Reduced sampling must recover the planned shapes in window coordinates or retry at full size.
app.auto, app.tray_cache = auto, None
app.track = Tracker()
app.track.update((0, pieces), 0)
with patch('blockblast.read_tray', wraps=read_tray) as sample:
    quick, points = app.tray(frame, app.box, 0)
    assert sample.call_args_list[0].kwargs.get('stride') == 2
    assert [p[1] for p in quick] == [p[1] for p in pieces]
    assert all(np.allclose(points[i], expected[i], atol=2) for i in points)
    sample.reset_mock()
    assert app.tray(changed, app.box, 0) == ((), {}) and sample.call_count == 2

with patch('blockblast.DANGER', ((1, 1, 1),) * 9), patch('blockblast.C_SOLVER.solve', side_effect=AssertionError('danger table overflow')):
    assert solve(0, ()) == (0, 0, ())

t = Tracker()
large = (0, tuple((r,c) for r in range(3) for c in range(3)), '#ffffff')
assert t.solve(0xAA55AA55AA55AA55, [large], 0, (7, 1)) and not t.plan
assert not t.update((0, bars), 1)
assert t.update((0, bars), 1.3) and t.combo == NO_STREAK

# Sway reports the client area relative to the outer, decorated window.
node = dict(name='qvh', pid=1, visible=True, rect=dict(x=853, y=24, width=853, height=1042),
            window_rect=dict(x=2, y=2, width=849, height=1038))
body = json.dumps(node).encode()
with patch.dict(os.environ, SWAYSOCK='test'), patch('blockblast.socket.socket') as sock:
    sock.return_value.__enter__.return_value.recv.return_value = b'i3-ipc' + blockblast.struct.pack('=II', len(body), 4) + body
    view, = blockblast.sway_clients()
    assert view['at'] + view['size'] == [855, 26, 849, 1038], view

# The usual mirror-first launch must attach to qvh even on a hidden workspace.
body = json.dumps(dict(node, visible=False, foreign_toplevel_identifier='ipad')).encode()
with (patch.dict(os.environ, SWAYSOCK='test'), patch('blockblast.socket.socket') as sock,
      patch('blockblast.os.readlink', return_value='/bin/.qvh-wrapped'),
      patch('blockblast.subprocess.check_output', return_value=gzip.open(f'{HERE}/fixtures/jungle-a.ppm.gz').read()) as grab,
      patch('blockblast.visible_clients', side_effect=AssertionError)):
    os.environ.pop('HYPRLAND_INSTANCE_SIGNATURE', None)
    sock.return_value.__enter__.return_value.recv.return_value = b'i3-ipc' + blockblast.struct.pack('=II', len(body), 4) + body
    assert not sway_clients()
    for explicit in (False, True):
        with blockblast.video_source(explicit) as source:
            attached = App(False, None, MagicMock(), None)
            attached.stream = source
            with patch('time.monotonic', return_value=100):  # a slow machine must not age the frame
                attached.update()
                assert attached.track.plan and attached.input_source(attached.win)
            assert grab.call_args.args[0] == ['grim', '-T', 'ipad', '-t', 'ppm', '-']
    with patch('blockblast.os.readlink', return_value='/bin/browser'):
        assert not attached.input_source(attached.win)
        with blockblast.video_source(False) as source:
            assert source is None

# Real label crops in a letterboxed mirror; never send a touch to the device.
client = {'title': 'qvh', 'class': '', 'at': [0, 0], 'size': [500, 597]}
pad = np.zeros((597, 500, 3), np.uint8)
finger = blockblast.Autoplay.__new__(blockblast.Autoplay)
finger.pts, finger.sid, finger.paused = (834, 1194), 'test', False
window.auto = finger
with np.load(f'{HERE}/jungle-buttons.npz') as labels, patch('blockblast.visible_clients', return_value=[client]), \
     patch('blockblast.grab', return_value=pad), patch('blockblast.find_board', return_value=None), \
     patch.object(finger, 'wda') as post:
    for name, x, y, target_y in [('finished', 169, 483, 986), ('start', 176, 460, 940)]:
        pad[:] = 0
        h, w = labels[name].shape[:2]
        pad[y:y+h, 41+x:41+x+w] = labels[name]
        for enabled, paused, title in [(True, False, 'qvh'), (False, False, 'qvh'), (True, True, 'qvh'), (True, False, 'browser')]:
            window.command({'continuous': enabled})
            finger.paused, client['title'] = paused, title
            window.update(); window.update()
            post.assert_not_called()
            pad[23:33, 220:279] = labels['title']
        client['title'] = 'qvh'
        with (patch('blockblast.game_windows', return_value=[[0, 0, 10, 10], [0, 0, 500, 597]]),
              patch('blockblast.grab', side_effect=lambda *rect: pad if rect[2] == 500 else pad[:10, :10])):
            with patch('time.monotonic', return_value=10) as clock:
                window.update(); window.update()
                post.assert_not_called()
                clock.return_value = 11
                window.update()
                window.update()
        post.assert_called_once()
        move = post.call_args.args[1]['actions'][0]['actions'][0]
        assert abs(move['x'] - 417) <= 14 and abs(move['y'] - target_y) <= 5
        assert 45 <= post.call_args.args[1]['actions'][0]['actions'][2]['duration'] <= 70
        post.reset_mock()
    assert window.track.plan is None

# A hidden mirror needs neither a visible client nor a desktop screenshot.
from qvh_frames import Frames
stream = Frames()
hidden = App(False, None, MagicMock(), None)
hidden.stream = stream
with patch('blockblast.visible_clients', side_effect=AssertionError), patch('blockblast.grab', side_effect=AssertionError), \
     patch('time.monotonic', return_value=20) as clock:
    stream.latest = (20, parse_ppm(gzip.open(f'{HERE}/fixtures/jungle-a.ppm.gz').read()))
    hidden.update()
    assert hidden.track.plan and hidden.input_source(hidden.win)
    assert hidden.update() == 'waiting-frame'
    clock.return_value += 1
    assert not hidden.input_source(hidden.win)
    assert hidden.update() == 'stale-stream'
    stream.latest = None
    assert not hidden.input_source(hidden.win)

# Near-black empty tiles after YUV conversion must not merge into black side bars.
dark = parse_ppm(gzip.open(f'{HERE}/fixtures/jungle-stall-84d33.ppm.gz').read())
dark = np.maximum(dark.astype(np.int16) - 4, 0).astype(np.uint8)
hidden = App(False, None, MagicMock(), None)
hidden.stream = stream
hidden.auto = Autoplay.__new__(Autoplay)
hidden.auto.paused, hidden.auto.pts, hidden.auto.misses = False, (834, 1194), 0
hidden.auto.drag = MagicMock()
with patch('time.monotonic', return_value=30) as clock, patch('random.random', return_value=.5), \
     patch('blockblast.visible_clients', side_effect=AssertionError):
    stream.latest = (30, dark)
    hidden.update()
    assert hidden.track.plan and hidden.track.board == bits(json.load(open(f'{HERE}/fixtures/jungle-stall-84d33.json'))['rows'])
    clock.return_value = 31
    stream.latest = (31, dark)
    hidden.update()
    hidden.auto.drag.assert_called_once()
    clock.return_value = 32
    assert hidden.update() == 'stale-stream' and hidden.auto.paused
    hidden.auto.drag.assert_called_once()

# The menu starts one mirror, holds the picked mode until its window opens, and reports a failed start.
def run_menu(messages, opened, exit_code=None, error='', popen=None):
    ui, mirrors, proc = MagicMock(), [], MagicMock()
    proc.poll.return_value, proc.stderr.read.return_value = exit_code, error
    commands = MagicMock()
    commands.get.side_effect = messages
    with patch('blockblast.subprocess.Popen', side_effect=popen, return_value=proc) as start, \
         patch('blockblast.mirror_open', side_effect=opened):
        mode = blockblast.menu(ui, commands, mirrors)
    return mode, mirrors, start.call_count, [json.loads(c.args[0])['status'][0] for c in ui.stdin.write.call_args_list]

mode, mirrors, starts, shown = run_menu([{'mirror': True}, {'mirror': True}, {'mode': 'auto'}, queue.Empty], [False] * 4 + [True])
assert mode == 'auto' and starts == len(mirrors) == 1 and len(shown) == 2, (mode, starts, shown)
assert run_menu([{'mode': 'manual'}], [])[::2] == ('manual', 0)
assert run_menu([{'mirror': True}, None], [True, True])[:3] == (None, [], 0)  # already open: don't start a second
assert run_menu([{'mirror': True}, None], [False], 1, 'No iPad.')[1:] == ([], 1, ['No iPad.'])
assert 'mirror-ipad' in run_menu([{'mirror': True}, None], [False, False], popen=FileNotFoundError('missing'))[3][0]
try:
    run_menu([{'mode': 'auto', 'mirror': True}], [False], 1, 'No iPad.')
except OSError as e:
    assert str(e) == 'No iPad.'
else:
    raise AssertionError('a dead mirror must not start autoplay')

# Launching from autoplay pauses, lets the current touch finish, then reads from the new mirror.
play = App(False, None, MagicMock(), None)
play.auto, play.mirrors = MagicMock(paused=False), []
play.auto.ready.return_value = False
notes = lambda: [m['mirror'] for c in play.ui.stdin.write.call_args_list if 'mirror' in (m := json.loads(c.args[0]))]
with patch('blockblast.subprocess.Popen') as start, patch('blockblast.mirror_open', return_value=False) as opened, \
     patch('blockblast.video_source') as source, patch.object(play, 'update') as update, \
     patch('time.monotonic', return_value=50) as clock:
    proc = start.return_value
    proc.poll.return_value = None
    play.command({'mirror': True}); play.tick()
    assert play.auto.paused and not start.called
    play.auto.ready.return_value = True
    play.tick(); play.command({'mirror': True}); play.tick()
    start.assert_called_once()
    update.assert_not_called()
    opened.return_value = True
    play.tick(); play.tick()
    assert play.stream is source.return_value.__enter__.return_value and notes()[-1] == [False, '']
    update.assert_called_once()
    # Relaunch while the old mirror is still closing: wait for it, then report the new one's failure.
    opened.return_value = False
    play.command({'mirror': True}); play.tick()
    start.assert_called_once()
    proc.poll.return_value, proc.stderr.read.return_value = 1, 'No iPad.'
    play.tick()
    assert start.call_count == 2
    play.tick()
    assert notes()[-1] == [False, 'No iPad.'] and play.mirror_until is None and not play.mirrors
    # A mirror that never opens is stopped.
    proc.poll.return_value = None
    play.command({'mirror': True}); play.tick()
    clock.return_value = 81
    play.tick()
    proc.terminate.assert_called_once()
    assert 'did not open' in notes()[-1][1]

print('ok')