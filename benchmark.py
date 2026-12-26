#!/usr/bin/env -S nix shell --impure --expr "with import (builtins.getFlake ''nixpkgs'') {}; buildEnv { name = ''blockblast''; paths = [ (python3.withPackages (p: [p.tkinter p.numpy p.scipy])) gcc ]; }" --command python3
"""Seeded self-play on uniformly sampled fixture shapes, not the game's actual dealer."""
import json
import random
from pathlib import Path
from statistics import mean, median
from time import perf_counter

from blockblast import C_SOLVER, NO_STREAK, drop, solve, step


def play(seed, shapes, trays=200):
    rng = random.Random(seed)
    board = moves = lines = longest = score = 0
    combo = NO_STREAK
    for _ in range(trays):
        pieces = [(i, rng.choice(shapes), '') for i in range(3)]
        start = perf_counter()
        k, _, plan = solve(board, pieces, combo)
        if not moves:
            opening_ms = (perf_counter() - start) * 1000
        for _, _, _, mask, before, n in plan:
            assert before == board and not board & mask
            board, cleared = drop(board, mask)
            assert cleared == n
            combo = step(*combo, n)
            score += mask.bit_count() + 10 * n * n * combo[0] * (n > 0)  # in-game rules: 1/cell, 10 x lines² x streak
            longest = max(longest, combo[0])
            moves += 1
            lines += n
        if k < 3:
            break
    return moves, lines, longest, opening_ms, score


if __name__ == '__main__':
    if C_SOLVER is None:
        raise SystemExit('Native solver required for benchmark')
    fixtures = Path(__file__).parent / 'fixtures'
    shapes = sorted({tuple(sorted(map(tuple, cells))) for path in fixtures.glob('*.json')
                     for cells in json.loads(path.read_text())['pieces'] or []})
    moves, lines, streaks, times, scores = zip(*(play(seed, shapes) for seed in range(100)))
    print(f'{len(moves)} games, {len(shapes)} shapes, 600-move cap: {moves.count(600)} reached cap')
    print(f'Moves mean/median {mean(moves):.2f}/{median(moves):g}, mean lines {mean(lines):.2f}, '
          f'mean longest streak {mean(streaks):.2f}, median opening {median(times):.2f} ms')
    print(f'Score mean/median {mean(scores):.0f}/{median(scores):g}, per move {sum(scores) / sum(moves):.2f}')
