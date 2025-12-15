#!/usr/bin/env python3
"""
Solve a FEN for a forced mate in N (for the side to move).

This uses a shared, composable piece-definition system:
- `pieces.json` defines piece symbols and movement components.
- `fairy_engine.py` interprets those definitions.

Limitations:
- No castling or en-passant.
- Ignores draw rules (repetition / 50-move).
"""

from __future__ import annotations

import argparse
import sys
from typing import Sequence

import fairy_engine as fe


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Solve a FEN for a forced mate in N (side to move).")
    p.add_argument("--fen", default=None, help="FEN string; if omitted, read from stdin.")
    p.add_argument("--pieces", default=fe.default_pieces_path(), help="Path to pieces definition JSON.")
    p.add_argument("--mate-in", type=int, required=True, help="Mate in N moves for the side to move.")
    p.add_argument(
        "--at-most",
        action="store_true",
        help="Accept any forced mate in <= N (default is exact mate in N).",
    )
    p.add_argument("--pv", action="store_true", help="Print a principal variation (UCI).")
    return p.parse_args(argv)


def main(argv: Sequence[str]) -> int:
    args = parse_args(argv)
    if args.mate_in < 1:
        print("error: --mate-in must be >= 1", file=sys.stderr)
        return 2

    fen = args.fen
    if fen is None:
        fen = sys.stdin.read().strip()
    if not fen:
        print("error: missing FEN", file=sys.stderr)
        return 2

    try:
        pieces = fe.load_pieces(args.pieces)
        engine = fe.Engine(pieces)
        pos = engine.parse_fen(fen)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    attacker = pos.turn
    target_plies = 2 * args.mate_in - 1

    memo: dict[tuple[bytes, fe.Color, int], int | None] = {}
    dtm = engine.forced_mate_dtm(pos, attacker, target_plies, memo)
    if dtm is None:
        print("NO")
        return 1

    ok = dtm <= target_plies if args.at_most else dtm == target_plies
    if not ok:
        print("NO")
        return 1

    print("YES")
    if args.pv:
        pv = engine.principal_variation(pos, attacker, dtm, memo)
        print("PV:", " ".join(pv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

