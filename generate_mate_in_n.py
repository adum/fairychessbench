#!/usr/bin/env python3
"""
Generate mate-in-N chess problems.

Modes:
- Tablebase/retrograde for KQK and KRK (exact DTM in plies).
- Random positions with a small mate solver (supports piece-count constraints).
"""

from __future__ import annotations

import argparse
import gzip
import os
import pickle
import random
import sys
from array import array
from dataclasses import dataclass
from heapq import heappop, heappush
from typing import Iterable, Iterator, Literal, Sequence

import fairy_engine as fe

PieceKind = Literal["Q", "R"]

WHITE = 0
BLACK = 1

UNKNOWN = 0
WIN = 1
LOSE = 2
DRAW = 3

NO_PIECE = 64  # sentinel square for "captured"

CODE_BITS = 20
CODE_SIZE = 1 << CODE_BITS


def _precompute_square_names() -> list[str]:
    names: list[str] = []
    for sq in range(64):
        file = sq & 7
        rank = sq >> 3
        names.append(f"{chr(ord('a') + file)}{chr(ord('1') + rank)}")
    return names


SQUARE_NAME = _precompute_square_names()


def _precompute_king_moves() -> list[tuple[int, ...]]:
    moves: list[tuple[int, ...]] = []
    for sq in range(64):
        f = sq & 7
        r = sq >> 3
        dests: list[int] = []
        for df in (-1, 0, 1):
            for dr in (-1, 0, 1):
                if df == 0 and dr == 0:
                    continue
                nf = f + df
                nr = r + dr
                if 0 <= nf < 8 and 0 <= nr < 8:
                    dests.append((nr << 3) | nf)
        moves.append(tuple(dests))
    return moves


KING_MOVES = _precompute_king_moves()


def _precompute_king_attack_masks() -> list[int]:
    masks: list[int] = []
    for sq in range(64):
        mask = 0
        for d in KING_MOVES[sq]:
            mask |= 1 << d
        masks.append(mask)
    return masks


KING_ATTACK_MASK = _precompute_king_attack_masks()


def are_adjacent(a: int, b: int) -> bool:
    return bool(KING_ATTACK_MASK[a] & (1 << b))


def _precompute_rays() -> tuple[list[tuple[tuple[int, ...], ...]], list[tuple[tuple[int, ...], ...]]]:
    rook_dirs = ((1, 0), (-1, 0), (0, 1), (0, -1))
    queen_dirs = rook_dirs + ((1, 1), (1, -1), (-1, 1), (-1, -1))

    def rays_for_dirs(dirs: Sequence[tuple[int, int]]) -> list[tuple[tuple[int, ...], ...]]:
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

    rook_rays = rays_for_dirs(rook_dirs)
    queen_rays = rays_for_dirs(queen_dirs)
    return rook_rays, queen_rays


ROOK_RAYS, QUEEN_RAYS = _precompute_rays()


def encode(wk: int, bk: int, wp: int, turn: int) -> int:
    # wk: 0..63, bk: 0..63, wp: 0..64 (NO_PIECE), turn: 0..1
    return wk | (bk << 6) | (wp << 12) | (turn << 19)


def decode(code: int) -> tuple[int, int, int, int]:
    wk = code & 63
    bk = (code >> 6) & 63
    wp = (code >> 12) & 127
    turn = (code >> 19) & 1
    return wk, bk, wp, turn


def slider_rays(kind: PieceKind, src: int) -> tuple[tuple[int, ...], ...]:
    return QUEEN_RAYS[src] if kind == "Q" else ROOK_RAYS[src]


def attacked_by_white(square: int, wk: int, wp: int, kind: PieceKind) -> bool:
    if are_adjacent(square, wk):
        return True
    if wp == NO_PIECE:
        return False
    for ray in slider_rays(kind, wp):
        for sq in ray:
            if sq == wk:
                break
            if sq == square:
                return True
    return False


def in_check(code: int, kind: PieceKind) -> bool:
    wk, bk, wp, turn = decode(code)
    if turn == BLACK:
        return attacked_by_white(bk, wk, wp, kind)
    return are_adjacent(wk, bk)


def is_legal_position(wk: int, bk: int, wp: int, turn: int, kind: PieceKind) -> bool:
    if wk == bk:
        return False
    if wp != NO_PIECE and (wp == wk or wp == bk):
        return False
    if are_adjacent(wk, bk):
        return False
    # "Side not to move" may not be in check in a legal chess position.
    if turn == WHITE:
        # Black is the side not to move.
        if attacked_by_white(bk, wk, wp, kind):
            return False
    else:
        # White is the side not to move; Black has only a king, so adjacency covers checks.
        if are_adjacent(wk, bk):
            return False
    return True


def iter_successor_codes(code: int, kind: PieceKind) -> Iterator[int]:
    wk, bk, wp, turn = decode(code)

    if turn == WHITE:
        for dst in KING_MOVES[wk]:
            if dst == bk or dst == wp:
                continue
            if are_adjacent(dst, bk):
                continue
            yield encode(dst, bk, wp, BLACK)

        if wp != NO_PIECE:
            for ray in slider_rays(kind, wp):
                for dst in ray:
                    if dst == wk:
                        break
                    if dst == bk:
                        break
                    yield encode(wk, bk, dst, BLACK)
    else:
        for dst in KING_MOVES[bk]:
            if dst == wk:
                continue
            if are_adjacent(dst, wk):
                continue
            new_wp = NO_PIECE if dst == wp else wp
            if attacked_by_white(dst, wk, new_wp, kind):
                continue
            yield encode(wk, dst, new_wp, WHITE)


def iter_successors_with_move(code: int, kind: PieceKind) -> Iterator[tuple[int, int, int]]:
    wk, bk, wp, turn = decode(code)

    if turn == WHITE:
        for dst in KING_MOVES[wk]:
            if dst == bk or dst == wp:
                continue
            if are_adjacent(dst, bk):
                continue
            yield wk, dst, encode(dst, bk, wp, BLACK)

        if wp != NO_PIECE:
            for ray in slider_rays(kind, wp):
                for dst in ray:
                    if dst == wk:
                        break
                    if dst == bk:
                        break
                    yield wp, dst, encode(wk, bk, dst, BLACK)
    else:
        for dst in KING_MOVES[bk]:
            if dst == wk:
                continue
            if are_adjacent(dst, wk):
                continue
            new_wp = NO_PIECE if dst == wp else wp
            if attacked_by_white(dst, wk, new_wp, kind):
                continue
            yield bk, dst, encode(wk, dst, new_wp, WHITE)


def to_fen(code: int, kind: PieceKind) -> str:
    wk, bk, wp, turn = decode(code)

    board = [""] * 64
    board[wk] = "K"
    board[bk] = "k"
    if wp != NO_PIECE:
        board[wp] = "Q" if kind == "Q" else "R"

    rows: list[str] = []
    for rank in range(7, -1, -1):
        empty = 0
        row = []
        for file in range(8):
            sq = (rank << 3) | file
            p = board[sq]
            if not p:
                empty += 1
            else:
                if empty:
                    row.append(str(empty))
                    empty = 0
                row.append(p)
        if empty:
            row.append(str(empty))
        rows.append("".join(row))

    side = "w" if turn == WHITE else "b"
    return f"{'/'.join(rows)} {side} - - 0 1"


def uci_move(from_sq: int, to_sq: int) -> str:
    return f"{SQUARE_NAME[from_sq]}{SQUARE_NAME[to_sq]}"


@dataclass(frozen=True)
class Tablebase:
    kind: PieceKind
    codes: array  # array('I')
    status: bytearray  # UNKNOWN/WIN/LOSE/DRAW (per index)
    dtm: array  # array('h') in plies, only valid for WIN/LOSE

    def build_index(self) -> array:
        idx = array("i", [-1]) * CODE_SIZE
        for i, code in enumerate(self.codes):
            idx[code] = i
        return idx


def compute_tablebase(kind: PieceKind, verbose: bool = False) -> Tablebase:
    if verbose:
        print(f"[tb] Enumerating legal positions for K{kind}K...", file=sys.stderr)

    codes_list: list[int] = []
    for wk in range(64):
        for bk in range(64):
            if wk == bk:
                continue
            if are_adjacent(wk, bk):
                continue
            # wp = NO_PIECE (captured) included to handle sacrifices/captures correctly.
            for wp in range(65):
                if wp != NO_PIECE and (wp == wk or wp == bk):
                    continue
                for turn in (WHITE, BLACK):
                    if not is_legal_position(wk, bk, wp, turn, kind):
                        continue
                    codes_list.append(encode(wk, bk, wp, turn))

    codes = array("I", codes_list)
    n = len(codes)

    if verbose:
        print(f"[tb] Positions: {n:,}", file=sys.stderr)
        print("[tb] Building edge counts (pass 1/2)...", file=sys.stderr)

    idx_of_code = array("i", [-1]) * CODE_SIZE
    for i, code in enumerate(codes):
        idx_of_code[code] = i

    outdegree = array("H", [0]) * n
    indegree = array("I", [0]) * n
    status = bytearray([UNKNOWN]) * n
    dtm = array("h", [-1]) * n

    for i, code in enumerate(codes):
        wk, bk, wp, turn = decode(code)
        if wp == NO_PIECE:
            status[i] = DRAW
            dtm[i] = 0
            continue

        move_count = 0
        for succ in iter_successor_codes(code, kind):
            j = idx_of_code[succ]
            if j < 0:
                raise RuntimeError("Internal error: successor not in tablebase set")
            indegree[j] += 1
            move_count += 1

        outdegree[i] = move_count
        if move_count == 0:
            if in_check(code, kind):
                status[i] = LOSE
                dtm[i] = 0
            else:
                status[i] = DRAW
                dtm[i] = 0

    if verbose:
        total_edges = int(sum(indegree))
        print(f"[tb] Edges: {total_edges:,}", file=sys.stderr)
        print("[tb] Building predecessor lists (pass 2/2)...", file=sys.stderr)

    pred_offsets = array("I", [0]) * (n + 1)
    running = 0
    for i in range(n):
        pred_offsets[i] = running
        running += indegree[i]
    pred_offsets[n] = running

    pred_nodes = array("I", [0]) * running
    cursor = array("I", pred_offsets)  # copy

    for i, code in enumerate(codes):
        if status[i] == DRAW and decode(code)[2] == NO_PIECE:
            continue
        for succ in iter_successor_codes(code, kind):
            j = idx_of_code[succ]
            pos = cursor[j]
            pred_nodes[pos] = i
            cursor[j] = pos + 1

    if verbose:
        print("[tb] Solving via retrograde analysis...", file=sys.stderr)

    out_remaining = array("H", outdegree)
    max_child_dtm = array("h", [-1]) * n
    heap: list[tuple[int, int]] = []
    for i in range(n):
        if status[i] == LOSE:
            heappush(heap, (dtm[i], i))

    while heap:
        dist, s = heappop(heap)
        if dtm[s] != dist:
            continue

        s_status = status[s]
        if s_status not in (WIN, LOSE):
            continue

        start = pred_offsets[s]
        end = pred_offsets[s + 1]
        for k in range(start, end):
            p = pred_nodes[k]
            if status[p] != UNKNOWN:
                continue

            if s_status == LOSE:
                status[p] = WIN
                dtm[p] = dist + 1
                heappush(heap, (dtm[p], p))
            else:
                out_remaining[p] -= 1
                if dist > max_child_dtm[p]:
                    max_child_dtm[p] = dist
                if out_remaining[p] == 0:
                    status[p] = LOSE
                    dtm[p] = max_child_dtm[p] + 1
                    heappush(heap, (dtm[p], p))

    # Any remaining unknown nodes are draws (no forced mate).
    for i in range(n):
        if status[i] == UNKNOWN:
            status[i] = DRAW
            dtm[i] = 0

    if verbose:
        wins = sum(1 for s in status if s == WIN)
        loses = sum(1 for s in status if s == LOSE)
        draws = sum(1 for s in status if s == DRAW)
        print(f"[tb] Solved: WIN={wins:,} LOSE={loses:,} DRAW={draws:,}", file=sys.stderr)

    return Tablebase(kind=kind, codes=codes, status=status, dtm=dtm)


def cache_path(cache_dir: str, kind: PieceKind) -> str:
    return os.path.join(cache_dir, f"tablebase_K{kind}K.pkl.gz")


def load_tablebase(cache_dir: str, kind: PieceKind) -> Tablebase | None:
    path = cache_path(cache_dir, kind)
    if not os.path.exists(path):
        return None
    with gzip.open(path, "rb") as f:
        tb = pickle.load(f)
    if not isinstance(tb, Tablebase) or tb.kind != kind:
        return None
    return tb


def save_tablebase(cache_dir: str, tb: Tablebase) -> None:
    os.makedirs(cache_dir, exist_ok=True)
    path = cache_path(cache_dir, tb.kind)
    with gzip.open(path, "wb") as f:
        pickle.dump(tb, f, protocol=pickle.HIGHEST_PROTOCOL)


def mate_in_moves(dtm_plies: int) -> int:
    if dtm_plies <= 0:
        return 0
    # Mate on the mover's Nth move => 2N-1 plies
    return (dtm_plies + 1) // 2


def choose_pv(tb: Tablebase, start_code: int, idx_of_code: array, max_plies: int) -> list[str]:
    pv: list[str] = []
    code = start_code

    while True:
        i = idx_of_code[code]
        if i < 0:
            break
        if tb.status[i] not in (WIN, LOSE):
            break
        if tb.dtm[i] == 0:
            break
        if len(pv) >= max_plies:
            break

        best: tuple[str, int] | None = None
        if tb.status[i] == WIN:
            target_dtm = tb.dtm[i] - 1
            for f, t, succ in iter_successors_with_move(code, tb.kind):
                j = idx_of_code[succ]
                if j < 0:
                    continue
                if tb.status[j] == LOSE and tb.dtm[j] == target_dtm:
                    u = uci_move(f, t)
                    if best is None or u < best[0]:
                        best = (u, succ)
        else:
            best_child_dtm = -1
            for f, t, succ in iter_successors_with_move(code, tb.kind):
                j = idx_of_code[succ]
                if j < 0:
                    continue
                if tb.status[j] != WIN:
                    continue
                if tb.dtm[j] > best_child_dtm:
                    best_child_dtm = tb.dtm[j]
                    best = (uci_move(f, t), succ)
                elif tb.dtm[j] == best_child_dtm and best is not None:
                    u = uci_move(f, t)
                    if u < best[0]:
                        best = (u, succ)

        if best is None:
            break
        pv.append(best[0])
        code = best[1]

    return pv


def has_unique_first_move_tablebase(tb: Tablebase, start_code: int, idx_of_code: array) -> bool:
    i = idx_of_code[start_code]
    if i < 0:
        return False
    if tb.status[i] != WIN or tb.dtm[i] <= 0:
        return False
    target_dtm = tb.dtm[i] - 1
    wins = 0
    for _, _, succ in iter_successors_with_move(start_code, tb.kind):
        j = idx_of_code[succ]
        if j < 0:
            continue
        if tb.status[j] == LOSE and tb.dtm[j] == target_dtm:
            wins += 1
            if wins > 1:
                return False
    return wins == 1


def sample_mate_positions(
    tb: Tablebase,
    mate_in: int,
    count: int,
    seed: int | None,
    verbose: bool = False,
    unique_first_move: bool = False,
) -> list[int]:
    dtm_target = 2 * mate_in - 1
    idx_of_code = tb.build_index()
    candidates: list[int] = []
    for code in tb.codes:
        wk, bk, wp, turn = decode(code)
        if turn != WHITE:
            continue
        if wp == NO_PIECE:
            continue
        i = idx_of_code[code]
        if i < 0:
            continue
        if tb.status[i] == WIN and tb.dtm[i] == dtm_target:
            candidates.append(code)

    if verbose:
        print(f"[gen] Candidates for mate in {mate_in}: {len(candidates):,}", file=sys.stderr)

    if not candidates:
        return []

    rng = random.Random(seed)
    rng.shuffle(candidates)
    if not unique_first_move:
        return candidates[:count]

    out: list[int] = []
    for code in candidates:
        if has_unique_first_move_tablebase(tb, code, idx_of_code):
            out.append(code)
            if len(out) >= count:
                break
    return out


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Generate mate-in-N problems (tablebase for KQK/KRK, or random positions)."
    )
    p.add_argument("--endgame", choices=["random", "kqk", "krk"], default="random")
    p.add_argument("--mate-in", type=int, required=True, help="Mate in N moves (White to move).")
    p.add_argument("--count", type=int, default=1, help="Number of problems to output.")
    p.add_argument(
        "--unique-first-move",
        action="store_true",
        help="Require exactly one winning first move (i.e. only one first move preserves the forced mate-in-N).",
    )
    p.add_argument("--seed", type=int, default=None, help="Random seed for sampling.")
    p.add_argument("--cache-dir", default=".cache/mate_in_n", help="Cache directory for tablebases.")
    p.add_argument("--no-cache", action="store_true", help="Do not read/write tablebase cache.")
    p.add_argument("--format", choices=["text", "jsonl"], default="text")
    p.add_argument("--pieces", default=fe.default_pieces_path(), help="Path to pieces definition JSON.")
    p.add_argument(
        "--random-piece-symbols",
        default="QRBN",
        help="Non-royal piece symbols to use in random mode (e.g. 'QRBNA' to include Amazon).",
    )
    p.add_argument(
        "--white-exact",
        default=None,
        help="Random mode: exact WHITE non-royal pieces to place (e.g. 'QQRN'); overrides --random-piece-symbols and min/max counts.",
    )
    p.add_argument(
        "--black-exact",
        default=None,
        help="Random mode: exact BLACK non-royal pieces to place (e.g. 'qrn' or 'QRN'); overrides --random-piece-symbols and min/max counts.",
    )
    p.add_argument("--min-black-pieces", type=int, default=2, help="Includes king. Random mode only.")
    p.add_argument("--max-black-pieces", type=int, default=4, help="Includes king. Random mode only.")
    p.add_argument("--min-white-pieces", type=int, default=3, help="Includes king. Random mode only.")
    p.add_argument("--max-white-pieces", type=int, default=5, help="Includes king. Random mode only.")
    p.add_argument("--max-attempts", type=int, default=5000, help="Random mode attempts.")
    p.add_argument("--verbose", action="store_true")
    return p.parse_args(argv)


def _board_to_fen(board: bytes, turn: int) -> str:
    rows: list[str] = []
    for rank in range(7, -1, -1):
        empty = 0
        row: list[str] = []
        for file in range(8):
            sq = (rank << 3) | file
            p = board[sq]
            if not p:
                empty += 1
            else:
                if empty:
                    row.append(str(empty))
                    empty = 0
                row.append(chr(p))
        if empty:
            row.append(str(empty))
        rows.append("".join(row))
    side = "w" if turn == WHITE else "b"
    return f"{'/'.join(rows)} {side} - - 0 1"


EMPTY = 0
WK = 1
WQ = 2
WR = 3
WB = 4
WN = 5
WP = 6
BK = 7
BQ = 8
BR = 9
BB = 10
BN = 11
BP = 12

PIECE_TO_FEN = {
    WK: "K",
    WQ: "Q",
    WR: "R",
    WB: "B",
    WN: "N",
    WP: "P",
    BK: "k",
    BQ: "q",
    BR: "r",
    BB: "b",
    BN: "n",
    BP: "p",
}


def piece_color(piece: int) -> int | None:
    if WK <= piece <= WP:
        return WHITE
    if BK <= piece <= BP:
        return BLACK
    return None


def piece_type(piece: int) -> int:
    if piece == EMPTY:
        return 0
    return ((piece - 1) % 6) + 1


def _precompute_knight_moves() -> list[tuple[int, ...]]:
    moves: list[tuple[int, ...]] = []
    jumps = ((1, 2), (2, 1), (-1, 2), (-2, 1), (1, -2), (2, -1), (-1, -2), (-2, -1))
    for sq in range(64):
        f = sq & 7
        r = sq >> 3
        dests: list[int] = []
        for df, dr in jumps:
            nf = f + df
            nr = r + dr
            if 0 <= nf < 8 and 0 <= nr < 8:
                dests.append((nr << 3) | nf)
        moves.append(tuple(dests))
    return moves


KNIGHT_MOVES = _precompute_knight_moves()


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


ROOK_RAYS_FULL = _rays_for_dirs(((1, 0), (-1, 0), (0, 1), (0, -1)))
BISHOP_RAYS_FULL = _rays_for_dirs(((1, 1), (1, -1), (-1, 1), (-1, -1)))
QUEEN_RAYS_FULL = _rays_for_dirs(
    ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))
)


@dataclass(frozen=True)
class Position:
    board: bytes  # 64 entries, piece codes above
    turn: int  # WHITE/BLACK
    wk: int
    bk: int


def pos_to_fen(pos: Position) -> str:
    rows: list[str] = []
    b = pos.board
    for rank in range(7, -1, -1):
        empty = 0
        row: list[str] = []
        for file in range(8):
            sq = (rank << 3) | file
            p = b[sq]
            if p == EMPTY:
                empty += 1
            else:
                if empty:
                    row.append(str(empty))
                    empty = 0
                row.append(PIECE_TO_FEN[p])
        if empty:
            row.append(str(empty))
        rows.append("".join(row))
    side = "w" if pos.turn == WHITE else "b"
    return f"{'/'.join(rows)} {side} - - 0 1"


def is_square_attacked(pos: Position, square: int, by_color: int) -> bool:
    b = pos.board
    if by_color == WHITE:
        if are_adjacent(square, pos.wk):
            return True
        attacker_knight = WN
        attacker_bishop = WB
        attacker_rook = WR
        attacker_queen = WQ
    else:
        if are_adjacent(square, pos.bk):
            return True
        attacker_knight = BN
        attacker_bishop = BB
        attacker_rook = BR
        attacker_queen = BQ

    for src in KNIGHT_MOVES[square]:
        if b[src] == attacker_knight:
            return True

    for ray in ROOK_RAYS_FULL[square]:
        for sq in ray:
            p = b[sq]
            if p == EMPTY:
                continue
            if p == attacker_rook or p == attacker_queen:
                return True
            break

    for ray in BISHOP_RAYS_FULL[square]:
        for sq in ray:
            p = b[sq]
            if p == EMPTY:
                continue
            if p == attacker_bishop or p == attacker_queen:
                return True
            break

    return False


def in_check_pos(pos: Position, color: int) -> bool:
    if color == WHITE:
        return is_square_attacked(pos, pos.wk, BLACK)
    return is_square_attacked(pos, pos.bk, WHITE)


def apply_move(pos: Position, from_sq: int, to_sq: int) -> Position:
    b = bytearray(pos.board)
    moving = b[from_sq]
    b[from_sq] = EMPTY
    b[to_sq] = moving
    wk = pos.wk
    bk = pos.bk
    if moving == WK:
        wk = to_sq
    elif moving == BK:
        bk = to_sq
    return Position(board=bytes(b), turn=(BLACK if pos.turn == WHITE else WHITE), wk=wk, bk=bk)


def iter_legal_moves(pos: Position) -> Iterator[tuple[str, Position]]:
    b = pos.board
    us = pos.turn
    their_king = BK if us == WHITE else WK

    for from_sq in range(64):
        piece = b[from_sq]
        if piece == EMPTY:
            continue
        if piece_color(piece) != us:
            continue

        pt = piece_type(piece)
        if pt == 1:  # king
            for to_sq in KING_MOVES[from_sq]:
                target = b[to_sq]
                if target != EMPTY and piece_color(target) == us:
                    continue
                if target == their_king:
                    continue
                nxt = apply_move(pos, from_sq, to_sq)
                if in_check_pos(nxt, us):
                    continue
                yield uci_move(from_sq, to_sq), nxt
        elif pt == 5:  # knight
            for to_sq in KNIGHT_MOVES[from_sq]:
                target = b[to_sq]
                if target != EMPTY and piece_color(target) == us:
                    continue
                if target == their_king:
                    continue
                nxt = apply_move(pos, from_sq, to_sq)
                if in_check_pos(nxt, us):
                    continue
                yield uci_move(from_sq, to_sq), nxt
        else:
            rays = (
                QUEEN_RAYS_FULL[from_sq]
                if pt == 2
                else ROOK_RAYS_FULL[from_sq]
                if pt == 3
                else BISHOP_RAYS_FULL[from_sq]
            )
            for ray in rays:
                for to_sq in ray:
                    target = b[to_sq]
                    if target != EMPTY and piece_color(target) == us:
                        break
                    if target == their_king:
                        break
                    nxt = apply_move(pos, from_sq, to_sq)
                    if not in_check_pos(nxt, us):
                        yield uci_move(from_sq, to_sq), nxt
                    if target != EMPTY:
                        break


def dtm_plies_random(
    pos: Position,
    max_plies: int,
    memo: dict[tuple[bytes, int, int], int | None],
) -> int | None:
    key = (pos.board, pos.turn, max_plies)
    if key in memo:
        return memo[key]

    moves = list(iter_legal_moves(pos))
    if not moves:
        if in_check_pos(pos, pos.turn) and pos.turn == BLACK:
            memo[key] = 0
            return 0
        memo[key] = None
        return None
    if max_plies <= 0:
        memo[key] = None
        return None

    best: int | None = None
    if pos.turn == WHITE:
        for _, nxt in moves:
            child = dtm_plies_random(nxt, max_plies - 1, memo)
            if child is None:
                continue
            v = child + 1
            if best is None or v < best:
                best = v
    else:
        for _, nxt in moves:
            child = dtm_plies_random(nxt, max_plies - 1, memo)
            if child is None:
                memo[key] = None
                return None
            v = child + 1
            if best is None or v > best:
                best = v

    memo[key] = best
    return best


def pv_from_dtm_random(
    pos: Position,
    dtm: int,
    memo: dict[tuple[bytes, int, int], int | None],
) -> list[str]:
    pv: list[str] = []
    cur = pos
    remaining = dtm
    while remaining > 0:
        chosen_uci: str | None = None
        chosen_pos: Position | None = None
        chosen_child: int | None = None

        moves = list(iter_legal_moves(cur))
        if not moves:
            break

        if cur.turn == WHITE:
            for uci, nxt in moves:
                child = dtm_plies_random(nxt, remaining - 1, memo)
                if child is None or child != remaining - 1:
                    continue
                if chosen_uci is None or uci < chosen_uci:
                    chosen_uci, chosen_pos, chosen_child = uci, nxt, child
        else:
            for uci, nxt in moves:
                child = dtm_plies_random(nxt, remaining - 1, memo)
                if child is None:
                    continue
                if child != remaining - 1:
                    continue
                if chosen_uci is None or child > (chosen_child or -1) or (
                    child == chosen_child and uci < (chosen_uci or "")
                ):
                    chosen_uci, chosen_pos, chosen_child = uci, nxt, child

        if chosen_uci is None or chosen_pos is None or chosen_child is None:
            break

        pv.append(chosen_uci)
        cur = chosen_pos
        remaining = chosen_child

    return pv


def random_position(rng: random.Random, white_pieces: int, black_pieces: int) -> Position | None:
    if white_pieces < 1 or black_pieces < 1:
        return None
    if white_pieces > 16 or black_pieces > 16:
        return None

    b = bytearray([EMPTY]) * 64
    squares = list(range(64))
    rng.shuffle(squares)

    wk = squares.pop()
    b[wk] = WK

    bk: int | None = None
    while squares:
        cand = squares.pop()
        if not are_adjacent(wk, cand):
            bk = cand
            b[bk] = BK
            break
    if bk is None:
        return None

    # Keep the solver small: no pawns, no castling/en-passant.
    white_pool = [WQ, WR, WB, WN]
    black_pool = [BQ, BR, BB, BN]

    for _ in range(white_pieces - 1):
        if not squares:
            return None
        sq = squares.pop()
        b[sq] = rng.choice(white_pool)
    for _ in range(black_pieces - 1):
        if not squares:
            return None
        sq = squares.pop()
        b[sq] = rng.choice(black_pool)

    pos = Position(board=bytes(b), turn=WHITE, wk=wk, bk=bk)
    # White to move => black must not already be in check (illegal position).
    if in_check_pos(pos, BLACK):
        return None
    return pos


def has_unique_first_move_fairy(
    engine: fe.Engine,
    pos: fe.Position,
    attacker: fe.Color,
    dtm: int,
    memo: dict[tuple[bytes, fe.Color, int], int | None],
) -> bool:
    if dtm <= 0:
        return False
    winning = 0
    for m in engine.iter_legal_moves(pos):
        nxt = engine.apply_move(pos, m)
        child = engine.forced_mate_dtm(nxt, attacker, dtm - 1, memo)
        if child is None or child != dtm - 1:
            continue
        winning += 1
        if winning > 1:
            return False
    return winning == 1


def main(argv: Sequence[str]) -> int:
    args = parse_args(argv)
    if args.mate_in < 1:
        print("error: --mate-in must be >= 1", file=sys.stderr)
        return 2
    if args.count < 1:
        print("error: --count must be >= 1", file=sys.stderr)
        return 2

    if args.min_white_pieces < 1 or args.min_black_pieces < 1:
        print("error: minimum piece counts must be >= 1 (kings count as pieces)", file=sys.stderr)
        return 2
    if args.min_white_pieces > args.max_white_pieces:
        print("error: --min-white-pieces must be <= --max-white-pieces", file=sys.stderr)
        return 2
    if args.min_black_pieces > args.max_black_pieces:
        print("error: --min-black-pieces must be <= --max-black-pieces", file=sys.stderr)
        return 2

    if args.endgame == "random":
        try:
            pieces = fe.load_pieces(args.pieces)
            engine = fe.Engine(pieces)
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2

        royal_up = pieces.royal_symbol_upper()

        def parse_exact(label: str, s: str | None) -> list[str] | None:
            if s is None:
                return None
            out: list[str] = []
            for ch in s.strip():
                if not ch.isalpha() or len(ch) != 1:
                    continue
                up = ch.upper()
                if up == royal_up:
                    print(
                        f"error: {label} includes royal piece {royal_up!r}; "
                        f"omit it (it is always included automatically)",
                        file=sys.stderr,
                    )
                    return None
                if not pieces.is_defined_symbol(up):
                    print(f"error: unknown piece symbol {up!r} (not in {args.pieces})", file=sys.stderr)
                    return None
                if pieces.is_royal(ord(up)):
                    print(f"error: piece symbol {up!r} is royal; cannot be used in {label}", file=sys.stderr)
                    return None
                out.append(up)
            return out

        white_exact = parse_exact("--white-exact", args.white_exact)
        if args.white_exact is not None and white_exact is None:
            return 2
        black_exact = parse_exact("--black-exact", args.black_exact)
        if args.black_exact is not None and black_exact is None:
            return 2

        pool: list[str] = []
        if white_exact is None or black_exact is None:
            for ch in args.random_piece_symbols.strip():
                if not ch.isalpha() or len(ch) != 1:
                    continue
                up = ch.upper()
                if not pieces.is_defined_symbol(up):
                    print(f"error: unknown random piece symbol {up!r} (not in {args.pieces})", file=sys.stderr)
                    return 2
                if pieces.is_royal(ord(up)):
                    print(
                        f"error: random piece symbol {up!r} is royal; exclude it from --random-piece-symbols",
                        file=sys.stderr,
                    )
                    return 2
                pool.append(up)
            if not pool:
                print("error: --random-piece-symbols produced an empty pool", file=sys.stderr)
                return 2

        def random_position_fairy(
            rng: random.Random,
            white_nonroyal: list[str],
            black_nonroyal: list[str],
        ) -> fe.Position | None:
            squares = list(range(64))
            rng.shuffle(squares)
            b = bytearray([0]) * 64

            def pop_square_for(sym_upper: str) -> int | None:
                if not squares:
                    return None
                pd = pieces.piece_def(ord(sym_upper))
                if pd.pawn is None:
                    return squares.pop()
                # Never place pawns on the first or last rank.
                for i in range(len(squares) - 1, -1, -1):
                    sq = squares[i]
                    rank = sq >> 3
                    if rank not in (0, 7):
                        return squares.pop(i)
                return None

            w_roy = royal_up
            b_roy = pieces.royal_symbol_lower()

            w_sq = squares.pop()
            b[w_sq] = ord(w_roy)

            b_sq: int | None = None
            while squares:
                cand = squares.pop()
                b_sq = cand
                b[b_sq] = ord(b_roy)
                break
            if b_sq is None:
                return None

            for sym in white_nonroyal:
                sq = pop_square_for(sym)
                if sq is None:
                    return None
                b[sq] = ord(sym)
            for sym in black_nonroyal:
                sq = pop_square_for(sym)
                if sq is None:
                    return None
                b[sq] = ord(sym.lower())

            pos = fe.Position(board=bytes(b), turn=WHITE, white_royal=w_sq, black_royal=b_sq)
            # White to move => black must not already be in check (illegal position).
            if engine.in_check(pos, BLACK):
                return None
            return pos

        rng = random.Random(args.seed)
        target_plies = 2 * args.mate_in - 1
        found = 0
        attempts = 0
        while found < args.count and attempts < args.max_attempts:
            attempts += 1
            if white_exact is None:
                wcount = rng.randint(args.min_white_pieces, args.max_white_pieces)
                white_nonroyal = [rng.choice(pool) for _ in range(wcount - 1)]
            else:
                white_nonroyal = white_exact
                wcount = 1 + len(white_nonroyal)

            if black_exact is None:
                bcount = rng.randint(args.min_black_pieces, args.max_black_pieces)
                black_nonroyal = [rng.choice(pool) for _ in range(bcount - 1)]
            else:
                black_nonroyal = black_exact
                bcount = 1 + len(black_nonroyal)

            pos = random_position_fairy(rng, white_nonroyal, black_nonroyal)
            if pos is None:
                continue

            memo: dict[tuple[bytes, fe.Color, int], int | None] = {}
            dtm = engine.forced_mate_dtm(pos, WHITE, target_plies, memo)
            if dtm != target_plies:
                continue
            if args.unique_first_move and not has_unique_first_move_fairy(engine, pos, WHITE, dtm, memo):
                continue

            pv = engine.principal_variation(pos, WHITE, dtm, memo)
            fen = _board_to_fen(pos.board, WHITE)
            found += 1
            if args.format == "text":
                print(f"#{found}")
                print(f"FEN: {fen}")
                print(f"Mate in: {args.mate_in}")
                print(f"Pieces: white={wcount} black={bcount}")
                print(f"PV (UCI): {' '.join(pv)}")
                print()
            else:
                pv_str = "[" + ", ".join(f"\"{m}\"" for m in pv) + "]"
                print(
                    "{"
                    + f"\"fen\":\"{fen}\","
                    + f"\"mate_in\":{args.mate_in},"
                    + "\"endgame\":\"random\","
                    + f"\"white_pieces\":{wcount},"
                    + f"\"black_pieces\":{bcount},"
                    + f"\"pv_uci\":{pv_str}"
                    + "}"
                )

        if found == 0:
            print(
                f"No positions found after {attempts} attempts (mate in {args.mate_in}, "
                f"white pieces {args.min_white_pieces}-{args.max_white_pieces}, "
                f"black pieces {args.min_black_pieces}-{args.max_black_pieces}).",
                file=sys.stderr,
            )
            return 1
        if args.verbose:
            print(f"[gen] Found {found}/{args.count} after {attempts} attempts", file=sys.stderr)
        return 0

    kind: PieceKind = "Q" if args.endgame == "kqk" else "R"

    tb: Tablebase | None = None
    if not args.no_cache:
        tb = load_tablebase(args.cache_dir, kind)
        if tb and args.verbose:
            print(f"[tb] Loaded cached tablebase from {cache_path(args.cache_dir, kind)}", file=sys.stderr)

    if tb is None:
        tb = compute_tablebase(kind, verbose=args.verbose)
        if not args.no_cache:
            save_tablebase(args.cache_dir, tb)
            if args.verbose:
                print(f"[tb] Saved cache to {cache_path(args.cache_dir, kind)}", file=sys.stderr)

    idx_of_code = tb.build_index()
    problems = sample_mate_positions(
        tb=tb,
        mate_in=args.mate_in,
        count=args.count,
        seed=args.seed,
        verbose=args.verbose,
        unique_first_move=args.unique_first_move,
    )

    if not problems:
        extra = " with --unique-first-move" if args.unique_first_move else ""
        print(f"No positions found for mate in {args.mate_in} in K{kind}K{extra}.", file=sys.stderr)
        return 1

    for n, code in enumerate(problems, start=1):
        fen = to_fen(code, tb.kind)
        i = idx_of_code[code]
        pv = choose_pv(tb, code, idx_of_code, max_plies=tb.dtm[i])
        if args.format == "text":
            print(f"#{n}")
            print(f"FEN: {fen}")
            print(f"Mate in: {args.mate_in}")
            print(f"PV (UCI): {' '.join(pv)}")
            print()
        else:
            # jsonl without importing json for speed/zero deps.
            pv_str = "[" + ", ".join(f"\"{m}\"" for m in pv) + "]"
            print(
                "{"
                + f"\"fen\":\"{fen}\","
                + f"\"mate_in\":{args.mate_in},"
                + f"\"endgame\":\"K{kind}K\","
                + f"\"pv_uci\":{pv_str}"
                + "}"
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
