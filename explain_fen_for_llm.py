#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from typing import Iterable, Sequence

import fairy_engine as fe


@dataclass(frozen=True)
class PieceOnBoard:
    symbol: str  # 'Q' or 'q'
    square: str  # 'e4'


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Explain a FEN position and fairy-piece rules in a model-friendly text format."
    )
    p.add_argument("--fen", required=True, help="FEN (piece-placement and side-to-move required).")
    p.add_argument(
        "--mate-in",
        type=int,
        default=None,
        help="Optional goal: forced mate in N moves for the side to move.",
    )
    p.add_argument("--pieces", default=fe.default_pieces_path(), help="Path to pieces definition JSON.")
    p.add_argument(
        "--include-all-defined-pieces",
        action="store_true",
        help="Include definitions for every piece in pieces.json (not just the ones present in the FEN).",
    )
    return p.parse_args(argv)


def _side_name(color: fe.Color) -> str:
    return "White" if color == fe.WHITE else "Black"


def _escape(s: str) -> str:
    return s.replace("\n", "\\n")


def _format_dirs(dirs: Iterable[tuple[int, int]]) -> str:
    return ", ".join(f"({df:+d},{dr:+d})" for df, dr in dirs)


def _format_deltas(deltas: Iterable[tuple[int, int]]) -> str:
    return ", ".join(f"({df:+d},{dr:+d})" for df, dr in deltas)


def _format_adjacent_enemy_constraint(c: fe.ComponentConstraintAdjacentEnemy) -> str:
    where: list[str] = []
    if c.include_start:
        where.append("start square")
    if c.include_intermediate:
        where.append("intermediate squares")
    if c.include_end:
        where.append("destination square")
    where_s = ", ".join(where) if where else "(none)"
    return f"Requires at least one adjacent enemy (king-adjacent) on: {where_s} of the movement path."


def _piece_def_text(pd: fe.PieceDef) -> str:
    lines: list[str] = []
    sym = chr(pd.symbol_upper)
    lines.append(f"{sym} — {pd.name}{' (ROYAL)' if pd.royal else ''}")
    lines.append("Movement components:")
    if not (pd.leapers or pd.riders or pd.pushers or pd.bouncers or pd.pawn):
        lines.append("- (none)")
    for i, comp in enumerate(pd.leapers, start=1):
        lines.append(f"- Leaper {i}: may jump by deltas df,dr: {_format_deltas(comp.deltas)}")
    for i, comp in enumerate(pd.riders, start=1):
        lines.append(
            f"- Rider {i}: slides along dirs df,dr: {_format_dirs(comp.dirs)} up to {comp.max_steps} steps; "
            "stops before/after captures; cannot jump over pieces."
        )
    for i, comp in enumerate(pd.pushers, start=1):
        lines.append(
            f"- Pusher {i}: slides along dirs df,dr: {_format_dirs(comp.dirs)} up to {comp.max_steps} steps; "
            "like a rider, but may also move onto a friendly non-royal piece if the square immediately beyond it "
            "in the same direction is empty; the pusher lands on the occupied square and pushes that friendly piece "
            "one square further."
        )
    for i, comp in enumerate(pd.bouncers, start=1):
        lines.append(
            f"- Bouncer {i}: slides with edge-reflection along dirs df,dr: {_format_dirs(comp.dirs)}; "
            f"max_steps={comp.max_steps}. Reflection rule: when a step would go off-board in file and/or rank, "
            "flip that component of the direction (df->-df and/or dr->-dr) and continue."
        )
    if pd.pawn is not None:
        pawn = pd.pawn
        lines.append(
            "- Pawn: forward (non-capturing) moves 1 square; from the start rank may move 2 squares if both are empty; "
            "captures diagonally forward 1 square only if the destination is occupied. No en-passant."
        )
        lines.append(
            f"  - Start ranks (1-based): white={pawn.double_from_rank_white}, black={pawn.double_from_rank_black}"
        )
        lines.append(f"  - Promotion: on last rank, may promote to: {', '.join(pawn.promote_to)}")

    specials: list[str] = []
    if pd.allow_friendly_capture:
        specials.append("May capture friendly non-royal pieces (friendly royals may never be captured).")
    if pd.on_friendly_capture_explode_adjacent is not None:
        cfg = pd.on_friendly_capture_explode_adjacent
        specials.append(
            "On a friendly capture, after moving, remove any non-royal piece within "
            f"radius={cfg.radius} of the capture square ({'including' if cfg.include_diagonal else 'excluding'} diagonals)."
        )
    for c in pd.constraints_adjacent_enemy:
        specials.append(_format_adjacent_enemy_constraint(c))

    if specials:
        lines.append("Special rules:")
        for s in specials:
            lines.append(f"- {s}")
    else:
        lines.append("Special rules: (none beyond normal move highlighting)")

    return "\n".join(lines)


def _collect_pieces(pos: fe.Position) -> tuple[list[PieceOnBoard], list[PieceOnBoard]]:
    white: list[PieceOnBoard] = []
    black: list[PieceOnBoard] = []
    for sq, p in enumerate(pos.board):
        if p == fe.EMPTY:
            continue
        sym = chr(p)
        item = PieceOnBoard(symbol=sym, square=fe.sq_name(sq))
        if fe.is_white_piece(p):
            white.append(item)
        else:
            black.append(item)
    white.sort(key=lambda x: x.square)
    black.sort(key=lambda x: x.square)
    return white, black


def explain(fen: str, pieces_path: str, mate_in: int | None, include_all: bool) -> str:
    pieces = fe.load_pieces(pieces_path)
    engine = fe.Engine(pieces)
    pos = engine.parse_fen(fen)

    attacker = pos.turn

    white_pieces, black_pieces = _collect_pieces(pos)

    used: set[str] = {pieces.royal_symbol_upper()}
    for p in pos.board:
        if p == fe.EMPTY:
            continue
        pd = pieces.piece_def(p)
        used.add(chr(pd.symbol_upper))
        if pd.pawn is not None:
            used.update(pd.pawn.promote_to)
    used_syms = sorted(used)

    if include_all:
        syms = sorted(pieces.all_symbols_upper())
    else:
        syms = used_syms

    goal_lines: list[str] = []
    if mate_in is None:
        goal_lines.append(
            f"Side to move: {_side_name(attacker)}. Objective: checkmate the opponent (no legal moves while in check)."
        )
    else:
        if mate_in < 1:
            raise ValueError("--mate-in must be >= 1")
        plies = 2 * mate_in - 1
        goal_lines.append(f"Attacker: {_side_name(attacker)}. Defender: {_side_name(fe.BLACK if attacker == fe.WHITE else fe.WHITE)}.")
        goal_lines.append(f"Side to move: {_side_name(attacker)}.")
        goal_lines.append(f"Objective: mate in {mate_in} moves for the side to move (i.e. within {plies} plies).")

    rules_lines = [
        "Core rules / conventions used by this position:",
        "- Board coordinates: files a..h left-to-right; ranks 1..8 bottom-to-top from White's perspective.",
        "- Squares are named like 'e4'. A move in UCI format is 'e2e4' (promotion adds a suffix like 'a7a8q').",
        f"- Royal piece type is '{pieces.royal_symbol_upper()}' (White) / '{pieces.royal_symbol_lower()}' (Black).",
        "- Check: your royal is in check if its square is attacked by any opposing piece under that piece's attack rules.",
        "- A move is legal only if it does not leave your own royal in check.",
        "- Capturing the enemy royal is not allowed; checkmate ends the game instead.",
        "- Castling and en-passant are not supported.",
        "- When a piece definition says it can capture friendly pieces, it still cannot capture friendly royals.",
        "- Pawns are the only directional pieces: White pawns move toward rank 8; Black pawns move toward rank 1.",
        "",
    ]

    pos_lines = [
        "Position:",
        f"- FEN: {_escape(fen.strip())}",
        f"- Turn: {_side_name(attacker)} to move",
        f"- White pieces ({len(white_pieces)}): " + ", ".join(f"{p.symbol}@{p.square}" for p in white_pieces),
        f"- Black pieces ({len(black_pieces)}): " + ", ".join(f"{p.symbol}@{p.square}" for p in black_pieces),
        "",
    ]

    defs_lines: list[str] = []
    defs_lines.append("Piece definitions (apply to both colors; Black uses lowercase symbols):")
    for sym in syms:
        pd = pieces.piece_def(ord(sym))
        defs_lines.append(_piece_def_text(pd))
        defs_lines.append("")

    out_lines: list[str] = []
    out_lines.append("GOAL")
    out_lines.extend(goal_lines)
    out_lines.append("")
    out_lines.append("RULES")
    out_lines.extend(rules_lines)
    out_lines.append("PIECES")
    out_lines.extend(pos_lines)
    out_lines.append("DEFINITIONS")
    out_lines.extend(defs_lines)
    return "\n".join(out_lines).rstrip() + "\n"


def main(argv: Sequence[str]) -> int:
    args = parse_args(argv)
    try:
        text = explain(
            fen=args.fen,
            pieces_path=args.pieces,
            mate_in=args.mate_in,
            include_all=args.include_all_defined_pieces,
        )
    except ValueError as e:
        print(f"error: {e}")
        return 2
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
