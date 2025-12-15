#!/usr/bin/env python3
"""
Solve a FEN for a forced mate in N (for the side to move).

This is dependency-free and intentionally simple:
- Supports normal piece moves including pawns + promotions.
- Does NOT support castling or en-passant.
- Ignores draw rules (repetition / 50-move).

It returns whether the side-to-move can force checkmate on their Nth move, and prints
a principal variation (PV) in UCI notation (e.g. "e2e4", "a7a8q").
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from typing import Iterator, Literal, Sequence

Color = Literal[0, 1]
WHITE: Color = 0
BLACK: Color = 1

FILES = "abcdefgh"
RANKS = "12345678"


def sq_name(sq: int) -> str:
    return f"{FILES[sq & 7]}{RANKS[sq >> 3]}"


def uci(from_sq: int, to_sq: int, promo: str | None = None) -> str:
    s = f"{sq_name(from_sq)}{sq_name(to_sq)}"
    return s + promo if promo else s


def parse_fen(fen: str) -> tuple[bytes, Color]:
    parts = fen.strip().split()
    if len(parts) < 2:
        raise ValueError("FEN must include piece placement and side-to-move")
    placement, side = parts[0], parts[1]
    if side not in ("w", "b"):
        raise ValueError("FEN side-to-move must be 'w' or 'b'")
    turn: Color = WHITE if side == "w" else BLACK

    rows = placement.split("/")
    if len(rows) != 8:
        raise ValueError("FEN piece placement must have 8 ranks")

    board = bytearray([0]) * 64
    pieces = set("KQRBNPkqrbnp")
    for rank in range(7, -1, -1):
        row = rows[7 - rank]
        file = 0
        for ch in row:
            if ch.isdigit():
                file += int(ch)
                continue
            if ch not in pieces:
                raise ValueError(f"Invalid piece in FEN: {ch!r}")
            if file > 7:
                raise ValueError("Invalid FEN rank width")
            board[(rank << 3) | file] = ord(ch)
            file += 1
        if file != 8:
            raise ValueError("Invalid FEN rank width")

    return bytes(board), turn


EMPTY = 0


def is_white_piece(p: int) -> bool:
    return p != EMPTY and 65 <= p <= 90  # 'A'..'Z'


def is_black_piece(p: int) -> bool:
    return p != EMPTY and 97 <= p <= 122  # 'a'..'z'


def piece_color(p: int) -> Color | None:
    if p == EMPTY:
        return None
    return WHITE if is_white_piece(p) else BLACK


def lower(p: int) -> int:
    if 65 <= p <= 90:
        return p + 32
    return p


def upper(p: int) -> int:
    if 97 <= p <= 122:
        return p - 32
    return p


def _precompute_king_moves() -> list[tuple[int, ...]]:
    out: list[tuple[int, ...]] = []
    for sq in range(64):
        f0 = sq & 7
        r0 = sq >> 3
        dests: list[int] = []
        for df in (-1, 0, 1):
            for dr in (-1, 0, 1):
                if df == 0 and dr == 0:
                    continue
                f = f0 + df
                r = r0 + dr
                if 0 <= f < 8 and 0 <= r < 8:
                    dests.append((r << 3) | f)
        out.append(tuple(dests))
    return out


def _precompute_knight_moves() -> list[tuple[int, ...]]:
    out: list[tuple[int, ...]] = []
    jumps = ((1, 2), (2, 1), (-1, 2), (-2, 1), (1, -2), (2, -1), (-1, -2), (-2, -1))
    for sq in range(64):
        f0 = sq & 7
        r0 = sq >> 3
        dests: list[int] = []
        for df, dr in jumps:
            f = f0 + df
            r = r0 + dr
            if 0 <= f < 8 and 0 <= r < 8:
                dests.append((r << 3) | f)
        out.append(tuple(dests))
    return out


def _rays_for_dirs(dirs: Sequence[tuple[int, int]]) -> list[tuple[tuple[int, ...], ...]]:
    out: list[tuple[tuple[int, ...], ...]] = []
    for sq in range(64):
        f0 = sq & 7
        r0 = sq >> 3
        rays: list[tuple[int, ...]] = []
        for df, dr in dirs:
            f = f0 + df
            r = r0 + dr
            ray: list[int] = []
            while 0 <= f < 8 and 0 <= r < 8:
                ray.append((r << 3) | f)
                f += df
                r += dr
            rays.append(tuple(ray))
        out.append(tuple(rays))
    return out


KING_MOVES = _precompute_king_moves()
KNIGHT_MOVES = _precompute_knight_moves()
ROOK_RAYS = _rays_for_dirs(((1, 0), (-1, 0), (0, 1), (0, -1)))
BISHOP_RAYS = _rays_for_dirs(((1, 1), (1, -1), (-1, 1), (-1, -1)))
QUEEN_RAYS = _rays_for_dirs(
    ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))
)


@dataclass(frozen=True)
class Position:
    board: bytes  # 64 entries of ord(piece) or 0
    turn: Color
    wk: int
    bk: int


@dataclass(frozen=True)
class Move:
    from_sq: int
    to_sq: int
    promo: int = 0  # ord('q'/'r'/'b'/'n') or 0


def find_kings(board: bytes) -> tuple[int, int]:
    wk = -1
    bk = -1
    for sq, p in enumerate(board):
        if p == ord("K"):
            wk = sq
        elif p == ord("k"):
            bk = sq
    if wk < 0 or bk < 0:
        raise ValueError("FEN must contain both kings (K and k)")
    return wk, bk


def is_square_attacked(pos: Position, square: int, by: Color) -> bool:
    b = pos.board
    by_king = ord("K") if by == WHITE else ord("k")
    by_queen = ord("Q") if by == WHITE else ord("q")
    by_rook = ord("R") if by == WHITE else ord("r")
    by_bishop = ord("B") if by == WHITE else ord("b")
    by_knight = ord("N") if by == WHITE else ord("n")
    by_pawn = ord("P") if by == WHITE else ord("p")

    # King adjacency
    for src in KING_MOVES[square]:
        if b[src] == by_king:
            return True

    # Knights (reverse lookup)
    for src in KNIGHT_MOVES[square]:
        if b[src] == by_knight:
            return True

    # Pawns: attacker pawn must be one rank behind the attacked square
    f = square & 7
    r = square >> 3
    if by == WHITE:
        r2 = r - 1
        if r2 >= 0:
            if f - 1 >= 0 and b[(r2 << 3) | (f - 1)] == by_pawn:
                return True
            if f + 1 < 8 and b[(r2 << 3) | (f + 1)] == by_pawn:
                return True
    else:
        r2 = r + 1
        if r2 < 8:
            if f - 1 >= 0 and b[(r2 << 3) | (f - 1)] == by_pawn:
                return True
            if f + 1 < 8 and b[(r2 << 3) | (f + 1)] == by_pawn:
                return True

    # Sliding pieces
    for ray in ROOK_RAYS[square]:
        for sq in ray:
            p = b[sq]
            if p == EMPTY:
                continue
            if p == by_rook or p == by_queen:
                return True
            break

    for ray in BISHOP_RAYS[square]:
        for sq in ray:
            p = b[sq]
            if p == EMPTY:
                continue
            if p == by_bishop or p == by_queen:
                return True
            break

    return False


def in_check(pos: Position, color: Color) -> bool:
    king_sq = pos.wk if color == WHITE else pos.bk
    attacker = BLACK if color == WHITE else WHITE
    return is_square_attacked(pos, king_sq, attacker)


def apply_move(pos: Position, m: Move) -> Position:
    b = bytearray(pos.board)
    moving = b[m.from_sq]
    b[m.from_sq] = EMPTY
    placed = moving
    if m.promo:
        placed = upper(m.promo) if piece_color(moving) == WHITE else lower(m.promo)
    b[m.to_sq] = placed

    wk = pos.wk
    bk = pos.bk
    if moving == ord("K"):
        wk = m.to_sq
    elif moving == ord("k"):
        bk = m.to_sq
    return Position(board=bytes(b), turn=(BLACK if pos.turn == WHITE else WHITE), wk=wk, bk=bk)


def iter_pseudo_moves(pos: Position) -> Iterator[Move]:
    b = pos.board
    us = pos.turn
    enemy_king = ord("k") if us == WHITE else ord("K")

    for from_sq, p in enumerate(b):
        if p == EMPTY:
            continue
        if piece_color(p) != us:
            continue
        pt = chr(lower(p))

        if pt == "k":
            for to_sq in KING_MOVES[from_sq]:
                t = b[to_sq]
                if t != EMPTY and piece_color(t) == us:
                    continue
                if t == enemy_king:
                    continue
                yield Move(from_sq, to_sq)

        elif pt == "n":
            for to_sq in KNIGHT_MOVES[from_sq]:
                t = b[to_sq]
                if t != EMPTY and piece_color(t) == us:
                    continue
                if t == enemy_king:
                    continue
                yield Move(from_sq, to_sq)

        elif pt in ("b", "r", "q"):
            rays = BISHOP_RAYS[from_sq] if pt == "b" else ROOK_RAYS[from_sq] if pt == "r" else QUEEN_RAYS[from_sq]
            for ray in rays:
                for to_sq in ray:
                    t = b[to_sq]
                    if t != EMPTY and piece_color(t) == us:
                        break
                    if t == enemy_king:
                        break
                    yield Move(from_sq, to_sq)
                    if t != EMPTY:
                        break

        elif pt == "p":
            f = from_sq & 7
            r = from_sq >> 3
            dir = 1 if us == WHITE else -1
            start_rank = 1 if us == WHITE else 6
            promo_rank = 7 if us == WHITE else 0

            # forward moves
            nr = r + dir
            if 0 <= nr < 8:
                one = (nr << 3) | f
                if b[one] == EMPTY:
                    if nr == promo_rank:
                        for promo in (ord("q"), ord("r"), ord("b"), ord("n")):
                            yield Move(from_sq, one, promo=promo)
                    else:
                        yield Move(from_sq, one)
                    if r == start_rank:
                        two = ((r + 2 * dir) << 3) | f
                        if b[two] == EMPTY:
                            yield Move(from_sq, two)

                # captures
                for df in (-1, 1):
                    nf = f + df
                    if nf < 0 or nf > 7:
                        continue
                    to_sq = (nr << 3) | nf
                    t = b[to_sq]
                    if t == EMPTY:
                        continue
                    if piece_color(t) == us:
                        continue
                    if t == enemy_king:
                        continue
                    if nr == promo_rank:
                        for promo in (ord("q"), ord("r"), ord("b"), ord("n")):
                            yield Move(from_sq, to_sq, promo=promo)
                    else:
                        yield Move(from_sq, to_sq)


def iter_legal_moves(pos: Position) -> Iterator[Move]:
    us = pos.turn
    for m in iter_pseudo_moves(pos):
        nxt = apply_move(pos, m)
        if not in_check(nxt, us):
            yield m


def forced_mate_dtm(
    pos: Position,
    attacker: Color,
    max_plies: int,
    memo: dict[tuple[bytes, Color, int], int | None],
) -> int | None:
    """
    Returns minimal plies to mate (0..max_plies) if attacker can force mate, else None.
    Mate is defined as checkmate of the non-attacker king.
    """
    key = (pos.board, pos.turn, max_plies)
    cached = memo.get(key, "missing")
    if cached != "missing":
        return cached  # type: ignore[return-value]

    moves = list(iter_legal_moves(pos))
    if not moves:
        # side to move has no moves
        if in_check(pos, pos.turn):
            # checkmated
            if pos.turn != attacker:
                memo[key] = 0
                return 0
        memo[key] = None
        return None

    if max_plies <= 0:
        memo[key] = None
        return None

    best: int | None = None
    if pos.turn == attacker:
        # attacker chooses the fastest mate
        for m in moves:
            child = forced_mate_dtm(apply_move(pos, m), attacker, max_plies - 1, memo)
            if child is None:
                continue
            v = child + 1
            if best is None or v < best:
                best = v
    else:
        # defender chooses to avoid mate; if unavoidable, prolong it
        for m in moves:
            child = forced_mate_dtm(apply_move(pos, m), attacker, max_plies - 1, memo)
            if child is None:
                memo[key] = None
                return None
            v = child + 1
            if best is None or v > best:
                best = v

    memo[key] = best
    return best


def principal_variation(
    pos: Position,
    attacker: Color,
    dtm: int,
    memo: dict[tuple[bytes, Color, int], int | None],
) -> list[str]:
    pv: list[str] = []
    cur = pos
    remaining = dtm
    while remaining > 0:
        moves = list(iter_legal_moves(cur))
        if not moves:
            break

        chosen: Move | None = None
        chosen_child: int | None = None
        if cur.turn == attacker:
            # choose a move that preserves the minimal dtm (remaining-1)
            for m in moves:
                nxt = apply_move(cur, m)
                child = forced_mate_dtm(nxt, attacker, remaining - 1, memo)
                if child is None or child != remaining - 1:
                    continue
                if chosen is None or uci(m.from_sq, m.to_sq, (chr(m.promo) if m.promo else None)) < uci(
                    chosen.from_sq, chosen.to_sq, (chr(chosen.promo) if chosen.promo else None)
                ):
                    chosen = m
                    chosen_child = child
        else:
            # defender: choose a move that maximizes dtm (remaining-1), deterministic tie-break by UCI
            for m in moves:
                nxt = apply_move(cur, m)
                child = forced_mate_dtm(nxt, attacker, remaining - 1, memo)
                if child is None or child != remaining - 1:
                    continue
                u = uci(m.from_sq, m.to_sq, (chr(m.promo) if m.promo else None))
                if chosen is None:
                    chosen = m
                    chosen_child = child
                else:
                    u2 = uci(chosen.from_sq, chosen.to_sq, (chr(chosen.promo) if chosen.promo else None))
                    if child > (chosen_child or -1) or (child == chosen_child and u < u2):
                        chosen = m
                        chosen_child = child

        if chosen is None or chosen_child is None:
            break
        pv.append(uci(chosen.from_sq, chosen.to_sq, chr(chosen.promo) if chosen.promo else None))
        cur = apply_move(cur, chosen)
        remaining = chosen_child

    return pv


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Solve a FEN for a forced mate in N (side to move).")
    p.add_argument("--fen", default=None, help="FEN string; if omitted, read from stdin.")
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
        board, turn = parse_fen(fen)
        wk, bk = find_kings(board)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    pos = Position(board=board, turn=turn, wk=wk, bk=bk)
    attacker = turn
    target_plies = 2 * args.mate_in - 1

    memo: dict[tuple[bytes, Color, int], int | None] = {}
    dtm = forced_mate_dtm(pos, attacker, target_plies, memo)
    if dtm is None:
        print("NO")
        return 1

    ok = dtm <= target_plies if args.at_most else dtm == target_plies
    if not ok:
        print("NO")
        return 1

    print("YES")
    if args.pv:
        pv = principal_variation(pos, attacker, dtm, memo)
        print("PV:", " ".join(pv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

