# Piece Rule Catalog

This project defines chess pieces via *composable rule components* in `pieces.json`, interpreted by `fairy_engine.py` and the UI.

This document is a living catalog of rule types: **implemented now** vs **ideas to add**.

## Implemented (today)

### `leaper`

A leaper moves/attacks to a destination square using fixed deltas, ignoring intermediate squares.

- Parameters:
  - `deltas`: list of `[df, dr]` pairs
- Examples:
  - Knight: `[[1,2],[2,1], ...]`
  - Camel: `[[1,3],[3,1], ...]`

### `rider`

A rider moves/attacks by sliding along one or more directions until blocked.

- Parameters:
  - `dirs`: list of `[df, dr]` direction vectors
  - `max` (optional): maximum steps (default `7`)
- Examples:
  - Rook: `dirs` orthogonal
  - Bishop: `dirs` diagonal
  - Queen: `dirs` orthogonal + diagonal
  - “Wazir” (orthogonal step): same as rook but `max: 1`

### `pawn`

A pawn has special forward and capture rules, plus a configurable double-step and promotion set.

- Behavior:
  - Forward moves: 1 square forward (2 from a configured start rank if clear)
  - Captures: 1 square diagonally forward
  - Promotions: on rank 8 (white) / rank 1 (black)
- Parameters:
  - `double_from_rank_white`: 1-based rank where white can double-step (default `2`)
  - `double_from_rank_black`: 1-based rank where black can double-step (default `7`)
  - `promote_to`: list of uppercase symbols (must exist in `pieces.json`)

### `bouncer`

A bouncer is like a rider, but it **reflects off board edges** instead of stopping at the edge.

- Parameters:
  - `dirs`: list of `[df, dr]` direction vectors
  - `max` (optional): max steps to prevent infinite cycles (default `256`)
- Notes:
  - Still stops when it hits a piece (can capture an enemy, but then stops).
  - Can revisit squares due to bouncing; move generation de-duplicates destinations.

### `constraint_adjacent_enemy`

Restricts a piece’s legal moves: the piece must be **adjacent (king-distance 1)** to at least one opposing piece at some point during its move path.

- Parameters:
  - `include_start` (default `true`): allow satisfying the constraint from the starting square
  - `include_intermediate` (default `true`): allow satisfying the constraint from intermediate squares along the move
  - `include_end` (default `true`): allow satisfying the constraint from the ending square
- Notes:
  - “Adjacent” means any orthogonal or diagonal neighbor square.
  - Applies to move legality and attack generation (check).

### `allow_friendly_capture`

Allows the piece to **capture a piece of the same color** (i.e. move onto an occupied friendly square and remove the occupant).

- Parameters:
  - `enabled` (optional, default `true`)
- Notes:
  - Friendly capture of a **royal** piece is still disallowed.

### `on_friendly_capture_explode_adjacent`

Adds a **post-move effect**: when the piece captures a friendly piece, it explodes and removes pieces near the captured square.

- Parameters:
  - `radius` (default `1`): how far the explosion reaches
  - `include_diagonal` (default `true`): whether diagonals count (king-distance / Chebyshev ball)
- Behavior:
  - Trigger: only on **friendly captures** by that piece.
  - Removes: all pieces (either color) on squares within the radius of the capture square, excluding the capture square itself.
  - Royals: the current engine does **not** remove royals via explosion (it assumes royals cannot be captured).

## Engine-level rules (currently “global”)

These are not per-piece components yet, but behaviors the engine assumes:

- **Royal piece**: exactly one `royal: true` piece type exists, and check/checkmate are defined against it.
- **No castling / en-passant**: not implemented.
- **No draw rules**: repetition / 50-move are ignored.

## Ideas to add next (variants / fairy chess)

### Movement & geometry

- `hopper`: jumps over exactly one screen piece in a direction (e.g. Grasshopper).
- `bouncer` / `ricochet`: continues after capture or “bounces” off board edges.
- `cylindrical` / `toroidal` board topology: wrap files/ranks.
- `zone restricted`: cannot enter certain squares (or only can).
- `ray stop conditions`: stop-on-empty / stop-on-capture / stop-after-N-captures.

### Capture rules

- `move_without_capture` / `capture_without_move`: separate move-set and capture-set.
- `must_capture` (global or per-piece): mandatory capture (checkers-like).
- `friendly_capture` / “push”: capturing own piece causes push/merge instead of illegal (note: `allow_friendly_capture` exists today, but without push/merge mechanics).
- `ranged_capture`: capture at distance without moving (cannon-like).

### State & conditional moves

- `cooldown`: piece can only use a power every N moves.
- `charge`: piece gains capabilities after moving/capturing.
- `directional`: deltas depend on piece facing, which can change (e.g. Shogi-like turning).
- `phase-based`: different movement in “opening/midgame/endgame” (probably too game-specific, but useful for experiments).

### Promotions & transformations

- `promote_on_capture`: promotion triggers by capturing instead of reaching last rank.
- `demote`: piece transforms into another piece after moving/capturing.
- `spawn_on_capture`: captured piece becomes another piece type or drops to hand (Crazyhouse-like).
- `drop`: pieces in hand can be dropped onto empty squares (Crazyhouse/Bughouse).

### Royal / win conditions

- `multi_royal`: multiple royal pieces per side; check applies to any/all.
- `royal_capture_wins`: “king capture” style (no check rule), common in many variants.
- `regicide`: only the royal matters; other pieces can be sacrificed freely.
- `goal_squares`: win by reaching destination squares (racing variants).

### Special interaction rules (known variants)

- **Chess960 castling**: castling rules that depend on starting positions.
- **Atomic chess**: captures explode adjacent pieces (including capturer).
- **Antichess / Suicide chess**: must-capture and goal is to lose all pieces.
- **Horde**: asymmetric armies, custom setup, different win conditions.
- **Fog of war / Dark chess**: hidden information / limited visibility.
- **Capablanca / Seirawan**: new pieces (e.g. Archbishop/Chancellor) plus drop-in rules.
- **Shogi-like**: drops + promotion zones + piece flipping.

## Notes on future encoding

As we add rule types, prefer:

- Small, composable components with well-defined precedence when multiple components apply.
- Explicit separation between:
  - **move generation** (where the piece can go)
  - **capture generation** (what it can take)
  - **post-move effects** (transformations, explosions, drops, etc.)
- Versioned `pieces.json` schema changes (`"version": 1`, `2`, …).
