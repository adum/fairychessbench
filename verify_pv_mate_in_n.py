#!/usr/bin/env python3
"""
Verify that a proposed PV is a correct solution for a mate-in-N problem from a FEN.

What it checks:
- The PV is legal from the given FEN.
- The PV delivers checkmate within N moves (<= 2N-1 plies).
- Most importantly: the *first move* of the PV is a true solution move:
  after that move, there is no defensive refutation that prevents mate within N.

Limitations (matches solve_mate_in_n.py):
- No castling or en-passant.
- Ignores draw rules (repetition / 50-move).
"""

from __future__ import annotations

import argparse
import sys
from typing import Sequence

import solve_mate_in_n as eng


def parse_sq(name: str) -> int:
    if len(name) != 2:
        raise ValueError(f"Invalid square: {name!r}")
    f = eng.FILES.find(name[0])
    r = eng.RANKS.find(name[1])
    if f < 0 or r < 0:
        raise ValueError(f"Invalid square: {name!r}")
    return (r << 3) | f


def normalize_pv_tokens(pv_text: str) -> list[str]:
    tokens: list[str] = []
    for raw in pv_text.replace("\n", " ").split():
        t = raw.strip()
        if not t:
            continue
        if t in ("PV:", "PV"):
            continue
        if t.endswith(".") and t[:-1].isdigit():
            continue
        tokens.append(t)
    return tokens


def parse_uci_move(token: str) -> tuple[int, int, str | None]:
    t = token.strip()
    if len(t) not in (4, 5):
        raise ValueError(f"Invalid UCI move: {token!r}")
    from_sq = parse_sq(t[0:2])
    to_sq = parse_sq(t[2:4])
    promo = None
    if len(t) == 5:
        promo = t[4].lower()
        if promo not in ("q", "r", "b", "n"):
            raise ValueError(f"Invalid promotion in UCI move: {token!r}")
    return from_sq, to_sq, promo


def uci_of_move(m: eng.Move) -> str:
    return eng.uci(m.from_sq, m.to_sq, chr(m.promo) if m.promo else None)


def find_legal_move_by_uci(pos: eng.Position, token: str) -> eng.Move:
    from_sq, to_sq, promo = parse_uci_move(token)
    promo_ord = ord(promo) if promo else 0
    matches: list[eng.Move] = []
    for m in eng.iter_legal_moves(pos):
        if m.from_sq == from_sq and m.to_sq == to_sq and m.promo == promo_ord:
            matches.append(m)
    if not matches:
        raise ValueError(f"Illegal move for side to move: {token!r}")
    # Should be unique given our move encoding; keep deterministic anyway.
    return matches[0]


def is_checkmate(pos: eng.Position) -> bool:
    for _ in eng.iter_legal_moves(pos):
        return False
    return eng.in_check(pos, pos.turn)


def verify_pv_mates_within_n(start: eng.Position, pv_tokens: list[str], mate_in: int) -> tuple[bool, str]:
    max_plies = 2 * mate_in - 1
    pos = start
    for ply, tok in enumerate(pv_tokens, start=1):
        if ply > max_plies:
            return False, f"PV too long: exceeds {max_plies} plies for mate-in-{mate_in}"
        try:
            m = find_legal_move_by_uci(pos, tok)
        except ValueError as e:
            return False, f"PV illegal at ply {ply}: {e}"
        pos = eng.apply_move(pos, m)
        if is_checkmate(pos):
            # Checkmate happens when it's the opponent's turn and they have no legal moves while in check.
            # That means mate was delivered on the previous move (this ply).
            return True, f"PV checkmates at ply {ply} (<= {max_plies})"
    return False, f"PV does not reach checkmate within {max_plies} plies"


def find_refutation_after_first_move(start: eng.Position, first: eng.Move, mate_in: int) -> tuple[bool, str]:
    attacker = start.turn
    max_plies = 2 * mate_in - 1
    after_first = eng.apply_move(start, first)
    remaining = max_plies - 1
    if remaining < 0:
        return False, "Internal error: remaining plies negative"

    # Quick check: does the attacker have any forced mate from here within remaining?
    memo: dict[tuple[bytes, eng.Color, int], int | None] = {}
    dtm = eng.forced_mate_dtm(after_first, attacker, remaining, memo)
    if dtm is None:
        return False, "First move is refuted: defender can avoid mate within N"

    # Find explicit refutation move (if any).
    defender_memo: dict[tuple[bytes, eng.Color, int], int | None] = {}
    for def_move in eng.iter_legal_moves(after_first):
        after_def = eng.apply_move(after_first, def_move)
        child = eng.forced_mate_dtm(after_def, attacker, remaining - 1, defender_memo)
        if child is None:
            return False, f"Refutation exists: {uci_of_move(def_move)}"

    return True, "No refutation found for the first move"


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Verify a PV solves a mate-in-N from a FEN.")
    p.add_argument("--fen", default=None, help="FEN string; if omitted, read from stdin.")
    p.add_argument("--pv", required=True, help="PV in UCI, e.g. \"f5b1 ...\" (solver output is OK).")
    p.add_argument("--mate-in", type=int, required=True, help="Mate in N moves for the side to move.")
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

    pv_tokens = normalize_pv_tokens(args.pv)
    if not pv_tokens:
        print("error: empty PV", file=sys.stderr)
        return 2

    try:
        board, turn = eng.parse_fen(fen)
        wk, bk = eng.find_kings(board)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    start = eng.Position(board=board, turn=turn, wk=wk, bk=bk)

    try:
        first_move = find_legal_move_by_uci(start, pv_tokens[0])
    except ValueError as e:
        print(f"FAIL: first PV move invalid: {e}")
        return 1

    ok, msg = find_refutation_after_first_move(start, first_move, args.mate_in)
    if not ok:
        print(f"FAIL: {msg}")
        return 1

    ok2, msg2 = verify_pv_mates_within_n(start, pv_tokens, args.mate_in)
    if not ok2:
        print(f"FAIL: {msg2}")
        return 1

    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

