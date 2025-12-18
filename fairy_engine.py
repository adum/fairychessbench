from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Iterable, Iterator, Literal, Sequence

Color = Literal[0, 1]
WHITE: Color = 0
BLACK: Color = 1

FILES = "abcdefgh"
RANKS = "12345678"
EMPTY = 0


def sq_name(sq: int) -> str:
    return f"{FILES[sq & 7]}{RANKS[sq >> 3]}"


def parse_sq(name: str) -> int:
    if len(name) != 2:
        raise ValueError(f"Invalid square: {name!r}")
    f = FILES.find(name[0])
    r = RANKS.find(name[1])
    if f < 0 or r < 0:
        raise ValueError(f"Invalid square: {name!r}")
    return (r << 3) | f


def uci(from_sq: int, to_sq: int, promo: str | None = None) -> str:
    s = f"{sq_name(from_sq)}{sq_name(to_sq)}"
    return s + promo if promo else s


def lower(p: int) -> int:
    if 65 <= p <= 90:
        return p + 32
    return p


def upper(p: int) -> int:
    if 97 <= p <= 122:
        return p - 32
    return p


def is_white_piece(p: int) -> bool:
    return p != EMPTY and 65 <= p <= 90


def is_black_piece(p: int) -> bool:
    return p != EMPTY and 97 <= p <= 122


def piece_color(p: int) -> Color | None:
    if p == EMPTY:
        return None
    return WHITE if is_white_piece(p) else BLACK


@dataclass(frozen=True)
class Move:
    from_sq: int
    to_sq: int
    promo: int = 0  # ord(lowercase piece symbol) or 0


@dataclass(frozen=True)
class Position:
    board: bytes  # 64 entries of ord(piece) or 0
    turn: Color
    white_royal: int
    black_royal: int


@dataclass(frozen=True)
class ComponentLeaper:
    deltas: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class ComponentRider:
    dirs: tuple[tuple[int, int], ...]
    max_steps: int  # 1..7


@dataclass(frozen=True)
class ComponentPusher:
    dirs: tuple[tuple[int, int], ...]
    max_steps: int  # 1..7


@dataclass(frozen=True)
class ComponentPawn:
    double_from_rank_white: int
    double_from_rank_black: int
    promote_to: tuple[str, ...]  # uppercase symbols


@dataclass(frozen=True)
class ComponentOnFriendlyCaptureExplodeAdjacent:
    radius: int
    include_diagonal: bool


@dataclass(frozen=True)
class PieceDef:
    id: str
    name: str
    symbol_upper: int  # ord('Q')
    royal: bool
    allow_friendly_capture: bool
    on_friendly_capture_explode_adjacent: ComponentOnFriendlyCaptureExplodeAdjacent | None
    leapers: tuple[ComponentLeaper, ...]
    riders: tuple[ComponentRider, ...]
    pushers: tuple[ComponentPusher, ...]
    pawn: ComponentPawn | None
    bouncers: tuple["ComponentBouncer", ...]
    constraints_adjacent_enemy: tuple["ComponentConstraintAdjacentEnemy", ...]


@dataclass(frozen=True)
class ComponentBouncer:
    dirs: tuple[tuple[int, int], ...]
    max_steps: int  # safeguard against infinite cycles


@dataclass(frozen=True)
class ComponentConstraintAdjacentEnemy:
    include_start: bool
    include_intermediate: bool
    include_end: bool


class PieceSet:
    def __init__(self, pieces: Iterable[PieceDef]):
        by_lower: dict[int, PieceDef] = {}
        royals: list[PieceDef] = []
        for p in pieces:
            lo = lower(p.symbol_upper)
            if lo in by_lower:
                raise ValueError(f"Duplicate piece symbol: {chr(p.symbol_upper)!r}")
            by_lower[lo] = p
            if p.royal:
                royals.append(p)
        if not royals:
            raise ValueError("At least one royal piece must be defined (e.g. King)")
        if len(royals) != 1:
            raise ValueError("Exactly one royal piece type is supported for now")
        self._by_lower = by_lower
        self._royal_upper = royals[0].symbol_upper
        self._royal_lower = lower(self._royal_upper)

    def piece_def(self, piece_ord: int) -> PieceDef:
        lo = lower(piece_ord)
        try:
            return self._by_lower[lo]
        except KeyError:
            raise ValueError(f"Unknown piece symbol: {chr(piece_ord)!r}") from None

    def is_defined_symbol(self, ch: str) -> bool:
        if len(ch) != 1:
            return False
        o = ord(ch)
        try:
            _ = self._by_lower[lower(o)]
            return True
        except KeyError:
            return False

    def is_royal(self, piece_ord: int) -> bool:
        return lower(piece_ord) == self._royal_lower

    def royal_symbol_upper(self) -> str:
        return chr(self._royal_upper)

    def royal_symbol_lower(self) -> str:
        return chr(self._royal_lower)

    def all_symbols_upper(self) -> list[str]:
        return [chr(upper(k)) for k in self._by_lower.keys()]


def load_pieces(path: str) -> PieceSet:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or "pieces" not in data:
        raise ValueError("Invalid pieces JSON")
    pieces_raw = data["pieces"]
    if not isinstance(pieces_raw, list):
        raise ValueError("Invalid pieces JSON: pieces must be a list")
    pieces: list[PieceDef] = []
    for item in pieces_raw:
        if not isinstance(item, dict):
            raise ValueError("Invalid piece definition (not an object)")
        pid = str(item.get("id", ""))
        name = str(item.get("name", pid))
        sym = item.get("symbol")
        if not isinstance(sym, str) or len(sym) != 1 or not sym.isalpha() or sym.upper() != sym:
            raise ValueError(f"Invalid piece symbol: {sym!r} (must be 1 uppercase letter)")
        royal = bool(item.get("royal", False))
        comps = item.get("components", [])
        if not isinstance(comps, list):
            raise ValueError(f"Invalid components for {sym}")
        leapers: list[ComponentLeaper] = []
        riders: list[ComponentRider] = []
        pushers: list[ComponentPusher] = []
        pawn: ComponentPawn | None = None
        bouncers: list[ComponentBouncer] = []
        constraints_adjacent_enemy: list[ComponentConstraintAdjacentEnemy] = []
        allow_friendly_capture = False
        on_friendly_capture_explode_adjacent: ComponentOnFriendlyCaptureExplodeAdjacent | None = None
        for c in comps:
            if not isinstance(c, dict) or "type" not in c:
                raise ValueError(f"Invalid component for {sym}")
            ctype = c["type"]
            if ctype == "leaper":
                deltas_raw = c.get("deltas")
                if not isinstance(deltas_raw, list) or not deltas_raw:
                    raise ValueError(f"leaper.deltas invalid for {sym}")
                deltas: list[tuple[int, int]] = []
                for d in deltas_raw:
                    if (
                        not isinstance(d, list)
                        or len(d) != 2
                        or not isinstance(d[0], int)
                        or not isinstance(d[1], int)
                    ):
                        raise ValueError(f"leaper.deltas invalid for {sym}")
                    deltas.append((d[0], d[1]))
                leapers.append(ComponentLeaper(deltas=tuple(deltas)))
            elif ctype == "rider":
                dirs_raw = c.get("dirs")
                if not isinstance(dirs_raw, list) or not dirs_raw:
                    raise ValueError(f"rider.dirs invalid for {sym}")
                dirs: list[tuple[int, int]] = []
                for d in dirs_raw:
                    if (
                        not isinstance(d, list)
                        or len(d) != 2
                        or not isinstance(d[0], int)
                        or not isinstance(d[1], int)
                    ):
                        raise ValueError(f"rider.dirs invalid for {sym}")
                    dirs.append((d[0], d[1]))
                max_steps = int(c.get("max", 7))
                if not (1 <= max_steps <= 7):
                    raise ValueError(f"rider.max invalid for {sym} (must be 1..7)")
                riders.append(ComponentRider(dirs=tuple(dirs), max_steps=max_steps))
            elif ctype == "pusher":
                dirs_raw = c.get("dirs", [[1, 0], [-1, 0], [0, 1], [0, -1]])
                if not isinstance(dirs_raw, list) or not dirs_raw:
                    raise ValueError(f"pusher.dirs invalid for {sym}")
                dirs: list[tuple[int, int]] = []
                for d in dirs_raw:
                    if (
                        not isinstance(d, list)
                        or len(d) != 2
                        or not isinstance(d[0], int)
                        or not isinstance(d[1], int)
                    ):
                        raise ValueError(f"pusher.dirs invalid for {sym}")
                    dirs.append((d[0], d[1]))
                max_steps = int(c.get("max", 7))
                if not (1 <= max_steps <= 7):
                    raise ValueError(f"pusher.max invalid for {sym} (must be 1..7)")
                pushers.append(ComponentPusher(dirs=tuple(dirs), max_steps=max_steps))
            elif ctype == "pawn":
                if pawn is not None:
                    raise ValueError(f"Multiple pawn components for {sym}")
                dw = int(c.get("double_from_rank_white", 2))
                db = int(c.get("double_from_rank_black", 7))
                promote_to_raw = c.get("promote_to", ["Q"])
                if not isinstance(promote_to_raw, list) or not promote_to_raw:
                    raise ValueError(f"pawn.promote_to invalid for {sym}")
                promote_to: list[str] = []
                for s in promote_to_raw:
                    if not isinstance(s, str) or len(s) != 1 or not s.isalpha() or s.upper() != s:
                        raise ValueError(f"pawn.promote_to invalid entry for {sym}: {s!r}")
                    promote_to.append(s)
                pawn = ComponentPawn(
                    double_from_rank_white=dw,
                    double_from_rank_black=db,
                    promote_to=tuple(promote_to),
                )
            elif ctype == "bouncer":
                dirs_raw = c.get("dirs")
                if not isinstance(dirs_raw, list) or not dirs_raw:
                    raise ValueError(f"bouncer.dirs invalid for {sym}")
                dirs: list[tuple[int, int]] = []
                for d in dirs_raw:
                    if (
                        not isinstance(d, list)
                        or len(d) != 2
                        or not isinstance(d[0], int)
                        or not isinstance(d[1], int)
                    ):
                        raise ValueError(f"bouncer.dirs invalid for {sym}")
                    dirs.append((d[0], d[1]))
                max_steps = int(c.get("max", 256))
                if not (1 <= max_steps <= 2048):
                    raise ValueError(f"bouncer.max invalid for {sym} (must be 1..2048)")
                bouncers.append(ComponentBouncer(dirs=tuple(dirs), max_steps=max_steps))
            elif ctype == "constraint_adjacent_enemy":
                include_start = bool(c.get("include_start", True))
                include_intermediate = bool(c.get("include_intermediate", True))
                include_end = bool(c.get("include_end", True))
                constraints_adjacent_enemy.append(
                    ComponentConstraintAdjacentEnemy(
                        include_start=include_start,
                        include_intermediate=include_intermediate,
                        include_end=include_end,
                    )
                )
            elif ctype == "allow_friendly_capture":
                allow_friendly_capture = bool(c.get("enabled", True))
            elif ctype == "on_friendly_capture_explode_adjacent":
                if on_friendly_capture_explode_adjacent is not None:
                    raise ValueError(f"Multiple on_friendly_capture_explode_adjacent components for {sym}")
                radius = int(c.get("radius", 1))
                if not (1 <= radius <= 7):
                    raise ValueError(f"on_friendly_capture_explode_adjacent.radius invalid for {sym} (must be 1..7)")
                include_diagonal = bool(c.get("include_diagonal", True))
                on_friendly_capture_explode_adjacent = ComponentOnFriendlyCaptureExplodeAdjacent(
                    radius=radius,
                    include_diagonal=include_diagonal,
                )
            else:
                raise ValueError(f"Unsupported component type: {ctype!r}")
        pieces.append(
            PieceDef(
                id=pid,
                name=name,
                symbol_upper=ord(sym),
                royal=royal,
                allow_friendly_capture=allow_friendly_capture,
                on_friendly_capture_explode_adjacent=on_friendly_capture_explode_adjacent,
                leapers=tuple(leapers),
                riders=tuple(riders),
                pushers=tuple(pushers),
                pawn=pawn,
                bouncers=tuple(bouncers),
                constraints_adjacent_enemy=tuple(constraints_adjacent_enemy),
            )
        )
    return PieceSet(pieces)


def default_pieces_path() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(here, "pieces.json")


@lru_cache(maxsize=1)
def default_pieces() -> PieceSet:
    return load_pieces(default_pieces_path())


def _ray_from(sq: int, df: int, dr: int, max_steps: int) -> Iterator[int]:
    f0 = sq & 7
    r0 = sq >> 3
    f = f0 + df
    r = r0 + dr
    steps = 0
    while 0 <= f < 8 and 0 <= r < 8 and steps < max_steps:
        yield (r << 3) | f
        f += df
        r += dr
        steps += 1


def _step_from(sq: int, df: int, dr: int) -> int | None:
    f0 = sq & 7
    r0 = sq >> 3
    f = f0 + df
    r = r0 + dr
    if 0 <= f < 8 and 0 <= r < 8:
        return (r << 3) | f
    return None


def _bounce_step(f: int, r: int, df: int, dr: int) -> tuple[int, int, int, int]:
    nf = f + df
    nr = r + dr
    if nf < 0 or nf > 7:
        df = -df
        nf = f + df
    if nr < 0 or nr > 7:
        dr = -dr
        nr = r + dr
    return nf, nr, df, dr


def _bouncer_squares(from_sq: int, df: int, dr: int, max_steps: int) -> Iterator[tuple[int, int, int]]:
    f = from_sq & 7
    r = from_sq >> 3
    steps = 0
    seen: set[tuple[int, int, int, int]] = set()
    while steps < max_steps:
        state = (f, r, df, dr)
        if state in seen:
            return
        seen.add(state)
        nf, nr, df, dr = _bounce_step(f, r, df, dr)
        to_sq = (nr << 3) | nf
        yield to_sq, df, dr
        f, r = nf, nr
        steps += 1


@lru_cache(maxsize=64)
def _adjacent_squares(sq: int) -> tuple[int, ...]:
    f0 = sq & 7
    r0 = sq >> 3
    out: list[int] = []
    for df in (-1, 0, 1):
        for dr in (-1, 0, 1):
            if df == 0 and dr == 0:
                continue
            f = f0 + df
            r = r0 + dr
            if 0 <= f < 8 and 0 <= r < 8:
                out.append((r << 3) | f)
    return tuple(out)


@lru_cache(maxsize=4096)
def _squares_within(sq: int, radius: int, include_diagonal: bool) -> tuple[int, ...]:
    f0 = sq & 7
    r0 = sq >> 3
    out: list[int] = []
    for df in range(-radius, radius + 1):
        for dr in range(-radius, radius + 1):
            if df == 0 and dr == 0:
                continue
            if include_diagonal:
                if max(abs(df), abs(dr)) > radius:
                    continue
            else:
                if abs(df) + abs(dr) > radius:
                    continue
            f = f0 + df
            r = r0 + dr
            if 0 <= f < 8 and 0 <= r < 8:
                out.append((r << 3) | f)
    return tuple(out)


class Engine:
    def __init__(self, pieces: PieceSet | None = None):
        self.pieces = pieces or default_pieces()

    def _has_adjacent_enemy(self, pos: Position, sq: int, us: Color) -> bool:
        b = pos.board
        for a in _adjacent_squares(sq):
            p = b[a]
            if p != EMPTY and piece_color(p) != us:
                return True
        return False

    def _constraints_ok(self, pos: Position, us: Color, path: Sequence[int], pd: PieceDef) -> bool:
        if not pd.constraints_adjacent_enemy:
            return True
        if not path:
            return False
        start = path[0]
        end = path[-1]
        for c in pd.constraints_adjacent_enemy:
            ok = False
            if c.include_start and self._has_adjacent_enemy(pos, start, us):
                ok = True
            if not ok and c.include_end and self._has_adjacent_enemy(pos, end, us):
                ok = True
            if not ok and c.include_intermediate and len(path) > 2:
                for sq in path[1:-1]:
                    if self._has_adjacent_enemy(pos, sq, us):
                        ok = True
                        break
            if not ok:
                return False
        return True

    def parse_fen(self, fen: str) -> Position:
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
        for rank in range(7, -1, -1):
            row = rows[7 - rank]
            file = 0
            for ch in row:
                if ch.isdigit():
                    file += int(ch)
                    continue
                if not ch.isalpha() or len(ch) != 1:
                    raise ValueError(f"Invalid piece in FEN: {ch!r}")
                if not self.pieces.is_defined_symbol(ch):
                    raise ValueError(f"Unknown piece in FEN: {ch!r}")
                if file > 7:
                    raise ValueError("Invalid FEN rank width")
                board[(rank << 3) | file] = ord(ch)
                file += 1
            if file != 8:
                raise ValueError("Invalid FEN rank width")

        wr = -1
        br = -1
        for sq, p in enumerate(board):
            if p == EMPTY:
                continue
            if self.pieces.is_royal(p):
                if is_white_piece(p):
                    wr = sq
                else:
                    br = sq
        if wr < 0 or br < 0:
            raise ValueError("FEN must contain one royal piece per side (default: K and k)")
        return Position(board=bytes(board), turn=turn, white_royal=wr, black_royal=br)

    def is_square_attacked(self, pos: Position, square: int, by: Color) -> bool:
        b = pos.board
        for from_sq, p in enumerate(b):
            if p == EMPTY:
                continue
            if piece_color(p) != by:
                continue
            pd = self.pieces.piece_def(p)
            for comp in pd.leapers:
                f0 = from_sq & 7
                r0 = from_sq >> 3
                for df, dr in comp.deltas:
                    f = f0 + df
                    r = r0 + dr
                    if 0 <= f < 8 and 0 <= r < 8 and ((r << 3) | f) == square:
                        if self._constraints_ok(pos, by, (from_sq, square), pd):
                            return True
            for comp in pd.riders:
                for df, dr in comp.dirs:
                    path: list[int] = [from_sq]
                    for to_sq in _ray_from(from_sq, df, dr, comp.max_steps):
                        path.append(to_sq)
                        if to_sq == square:
                            if self._constraints_ok(pos, by, path, pd):
                                return True
                        if b[to_sq] != EMPTY:
                            break
                    if len(path) > 1:
                        path.pop()
            for comp in pd.pushers:
                for df, dr in comp.dirs:
                    path = [from_sq]
                    for to_sq in _ray_from(from_sq, df, dr, comp.max_steps):
                        path.append(to_sq)
                        if to_sq == square:
                            if self._constraints_ok(pos, by, path, pd):
                                return True
                        if b[to_sq] != EMPTY:
                            break
                    if len(path) > 1:
                        path.pop()
            for comp in pd.bouncers:
                for df0, dr0 in comp.dirs:
                    df, dr = df0, dr0
                    path = [from_sq]
                    for to_sq, df, dr in _bouncer_squares(from_sq, df, dr, comp.max_steps):
                        path.append(to_sq)
                        if to_sq == square:
                            if self._constraints_ok(pos, by, path, pd):
                                return True
                        if b[to_sq] != EMPTY:
                            break
                    if len(path) > 1:
                        path.pop()
            if pd.pawn is not None:
                f0 = from_sq & 7
                r0 = from_sq >> 3
                dir = 1 if by == WHITE else -1
                for df in (-1, 1):
                    f = f0 + df
                    r = r0 + dir
                    if 0 <= f < 8 and 0 <= r < 8 and ((r << 3) | f) == square:
                        if self._constraints_ok(pos, by, (from_sq, square), pd):
                            return True
        return False

    def in_check(self, pos: Position, color: Color) -> bool:
        king_sq = pos.white_royal if color == WHITE else pos.black_royal
        attacker = BLACK if color == WHITE else WHITE
        return self.is_square_attacked(pos, king_sq, attacker)

    def apply_move(self, pos: Position, m: Move) -> Position:
        b = bytearray(pos.board)
        moving = b[m.from_sq]
        captured = b[m.to_sq]
        moving_color = piece_color(moving)

        pd = self.pieces.piece_def(moving)
        if (
            captured != EMPTY
            and moving_color is not None
            and piece_color(captured) == moving_color
            and pd.pushers
            and not self.pieces.is_royal(captured)
        ):
            f0 = m.from_sq & 7
            r0 = m.from_sq >> 3
            f1 = m.to_sq & 7
            r1 = m.to_sq >> 3
            df = 0 if f1 == f0 else (1 if f1 > f0 else -1)
            dr = 0 if r1 == r0 else (1 if r1 > r0 else -1)
            push_sq = _step_from(m.to_sq, df, dr)
            if push_sq is None or b[push_sq] != EMPTY:
                raise ValueError("Invalid pusher move: cannot push target piece")
            b[push_sq] = captured
            captured = EMPTY

        b[m.from_sq] = EMPTY
        placed = moving
        if m.promo:
            placed = upper(m.promo) if moving_color == WHITE else lower(m.promo)
        b[m.to_sq] = placed

        if (
            captured != EMPTY
            and moving_color is not None
            and piece_color(captured) == moving_color
            and pd.on_friendly_capture_explode_adjacent is not None
        ):
            cfg = pd.on_friendly_capture_explode_adjacent
            for sq in _squares_within(m.to_sq, cfg.radius, cfg.include_diagonal):
                p = b[sq]
                if p == EMPTY:
                    continue
                if self.pieces.is_royal(p):
                    continue
                b[sq] = EMPTY

        wr = pos.white_royal
        br = pos.black_royal
        if self.pieces.is_royal(moving):
            if piece_color(moving) == WHITE:
                wr = m.to_sq
            else:
                br = m.to_sq
        return Position(board=bytes(b), turn=(BLACK if pos.turn == WHITE else WHITE), white_royal=wr, black_royal=br)

    def iter_pseudo_moves(self, pos: Position) -> Iterator[Move]:
        b = pos.board
        us = pos.turn
        enemy_royal_sq = pos.black_royal if us == WHITE else pos.white_royal

        for from_sq, p in enumerate(b):
            if p == EMPTY:
                continue
            if piece_color(p) != us:
                continue

            pd = self.pieces.piece_def(p)
            for comp in pd.leapers:
                f0 = from_sq & 7
                r0 = from_sq >> 3
                for df, dr in comp.deltas:
                    f = f0 + df
                    r = r0 + dr
                    if 0 <= f < 8 and 0 <= r < 8:
                        to_sq = (r << 3) | f
                        if to_sq == enemy_royal_sq:
                            continue
                        t = b[to_sq]
                        if t != EMPTY and piece_color(t) == us:
                            if not pd.allow_friendly_capture:
                                continue
                            if self.pieces.is_royal(t):
                                continue
                        if self._constraints_ok(pos, us, (from_sq, to_sq), pd):
                            yield Move(from_sq, to_sq)

            for comp in pd.riders:
                for df, dr in comp.dirs:
                    path: list[int] = [from_sq]
                    for to_sq in _ray_from(from_sq, df, dr, comp.max_steps):
                        path.append(to_sq)
                        if to_sq == enemy_royal_sq:
                            break
                        t = b[to_sq]
                        if t != EMPTY and piece_color(t) == us:
                            if pd.allow_friendly_capture and not self.pieces.is_royal(t):
                                if self._constraints_ok(pos, us, path, pd):
                                    yield Move(from_sq, to_sq)
                            break
                        if self._constraints_ok(pos, us, path, pd):
                            yield Move(from_sq, to_sq)
                        if t != EMPTY:
                            break
                    if len(path) > 1:
                        path.pop()
            for comp in pd.pushers:
                for df, dr in comp.dirs:
                    path = [from_sq]
                    for to_sq in _ray_from(from_sq, df, dr, comp.max_steps):
                        path.append(to_sq)
                        if to_sq == enemy_royal_sq:
                            break
                        t = b[to_sq]
                        if t != EMPTY and piece_color(t) == us:
                            if not self.pieces.is_royal(t):
                                push_sq = _step_from(to_sq, df, dr)
                                if push_sq is not None and b[push_sq] == EMPTY:
                                    if self._constraints_ok(pos, us, path, pd):
                                        yield Move(from_sq, to_sq)
                            break
                        if self._constraints_ok(pos, us, path, pd):
                            yield Move(from_sq, to_sq)
                        if t != EMPTY:
                            break
                    if len(path) > 1:
                        path.pop()
            for comp in pd.bouncers:
                for df0, dr0 in comp.dirs:
                    df, dr = df0, dr0
                    yielded: set[int] = set()
                    path = [from_sq]
                    for to_sq, df, dr in _bouncer_squares(from_sq, df, dr, comp.max_steps):
                        path.append(to_sq)
                        if to_sq == enemy_royal_sq:
                            break
                        t = b[to_sq]
                        if t != EMPTY and piece_color(t) == us:
                            if pd.allow_friendly_capture and not self.pieces.is_royal(t):
                                if to_sq not in yielded:
                                    if self._constraints_ok(pos, us, path, pd):
                                        yield Move(from_sq, to_sq)
                                    yielded.add(to_sq)
                            break
                        if to_sq not in yielded:
                            if self._constraints_ok(pos, us, path, pd):
                                yield Move(from_sq, to_sq)
                            yielded.add(to_sq)
                        if t != EMPTY:
                            break
                    if len(path) > 1:
                        path.pop()

            if pd.pawn is not None:
                f0 = from_sq & 7
                r0 = from_sq >> 3
                dir = 1 if us == WHITE else -1
                start_rank = pd.pawn.double_from_rank_white if us == WHITE else pd.pawn.double_from_rank_black
                promo_rank = 8 if us == WHITE else 1
                # ranks are 1-based for params; board ranks are 0..7
                r1 = r0 + 1

                nr = r0 + dir
                if 0 <= nr < 8:
                    one = (nr << 3) | f0
                    if b[one] == EMPTY:
                        if (nr + 1) == promo_rank:
                            for sym in pd.pawn.promote_to:
                                move = Move(from_sq, one, promo=ord(sym.lower()))
                                if self._constraints_ok(pos, us, (from_sq, one), pd):
                                    yield move
                        else:
                            if self._constraints_ok(pos, us, (from_sq, one), pd):
                                yield Move(from_sq, one)
                        if r1 == start_rank:
                            two = ((r0 + 2 * dir) << 3) | f0
                            if b[two] == EMPTY:
                                if self._constraints_ok(pos, us, (from_sq, one, two), pd):
                                    yield Move(from_sq, two)
                    for df in (-1, 1):
                        nf = f0 + df
                        if nf < 0 or nf > 7:
                            continue
                        to_sq = (nr << 3) | nf
                        if to_sq == enemy_royal_sq:
                            continue
                        t = b[to_sq]
                        if t == EMPTY:
                            continue
                        if piece_color(t) == us:
                            if not pd.allow_friendly_capture:
                                continue
                            if self.pieces.is_royal(t):
                                continue
                        if (nr + 1) == promo_rank:
                            for sym in pd.pawn.promote_to:
                                move = Move(from_sq, to_sq, promo=ord(sym.lower()))
                                if self._constraints_ok(pos, us, (from_sq, to_sq), pd):
                                    yield move
                        else:
                            if self._constraints_ok(pos, us, (from_sq, to_sq), pd):
                                yield Move(from_sq, to_sq)

    def iter_legal_moves(self, pos: Position) -> Iterator[Move]:
        us = pos.turn
        for m in self.iter_pseudo_moves(pos):
            nxt = self.apply_move(pos, m)
            if not self.in_check(nxt, us):
                yield m

    def is_checkmate(self, pos: Position) -> bool:
        for _ in self.iter_legal_moves(pos):
            return False
        return self.in_check(pos, pos.turn)

    def forced_mate_dtm(
        self,
        pos: Position,
        attacker: Color,
        max_plies: int,
        memo: dict[tuple[bytes, Color, int], int | None],
    ) -> int | None:
        key = (pos.board, pos.turn, max_plies)
        cached = memo.get(key, "missing")
        if cached != "missing":
            return cached  # type: ignore[return-value]

        moves = list(self.iter_legal_moves(pos))
        if not moves:
            if self.in_check(pos, pos.turn) and pos.turn != attacker:
                memo[key] = 0
                return 0
            memo[key] = None
            return None
        if max_plies <= 0:
            memo[key] = None
            return None

        best: int | None = None
        if pos.turn == attacker:
            for m in moves:
                child = self.forced_mate_dtm(self.apply_move(pos, m), attacker, max_plies - 1, memo)
                if child is None:
                    continue
                v = child + 1
                if best is None or v < best:
                    best = v
        else:
            for m in moves:
                child = self.forced_mate_dtm(self.apply_move(pos, m), attacker, max_plies - 1, memo)
                if child is None:
                    memo[key] = None
                    return None
                v = child + 1
                if best is None or v > best:
                    best = v

        memo[key] = best
        return best

    def principal_variation(
        self,
        pos: Position,
        attacker: Color,
        dtm: int,
        memo: dict[tuple[bytes, Color, int], int | None],
    ) -> list[str]:
        pv: list[str] = []
        cur = pos
        remaining = dtm
        while remaining > 0:
            moves = list(self.iter_legal_moves(cur))
            if not moves:
                break

            chosen: Move | None = None
            chosen_child: int | None = None
            if cur.turn == attacker:
                for m in moves:
                    nxt = self.apply_move(cur, m)
                    child = self.forced_mate_dtm(nxt, attacker, remaining - 1, memo)
                    if child is None or child != remaining - 1:
                        continue
                    u = uci(m.from_sq, m.to_sq, chr(m.promo) if m.promo else None)
                    if chosen is None:
                        chosen, chosen_child = m, child
                    else:
                        u2 = uci(chosen.from_sq, chosen.to_sq, chr(chosen.promo) if chosen.promo else None)
                        if u < u2:
                            chosen, chosen_child = m, child
            else:
                for m in moves:
                    nxt = self.apply_move(cur, m)
                    child = self.forced_mate_dtm(nxt, attacker, remaining - 1, memo)
                    if child is None or child != remaining - 1:
                        continue
                    u = uci(m.from_sq, m.to_sq, chr(m.promo) if m.promo else None)
                    if chosen is None:
                        chosen, chosen_child = m, child
                    else:
                        u2 = uci(chosen.from_sq, chosen.to_sq, chr(chosen.promo) if chosen.promo else None)
                        if child > (chosen_child or -1) or (child == chosen_child and u < u2):
                            chosen, chosen_child = m, child

            if chosen is None or chosen_child is None:
                break
            pv.append(uci(chosen.from_sq, chosen.to_sq, chr(chosen.promo) if chosen.promo else None))
            cur = self.apply_move(cur, chosen)
            remaining = chosen_child
        return pv
