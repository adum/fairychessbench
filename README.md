# Mate-in-N generator

Generates *mate in N* chess problems:
- `--endgame kqk` / `--endgame krk`: retrograde analysis (tiny tablebase computed on demand).
- `--endgame random` (default): random positions + a small mate solver.

## Piece definitions (fairy pieces)

Piece types are defined in `pieces.json` and interpreted by `fairy_engine.py`. You can add new fairy pieces by adding a new entry with a unique `symbol` and one or more movement `components` (currently: `leaper`, `rider`, `pawn`).

## Usage

```bash
python3 generate_mate_in_n.py --mate-in 2
python3 generate_mate_in_n.py --mate-in 2 --count 5
python3 generate_mate_in_n.py --mate-in 3 --count 10 --seed 123
python3 generate_mate_in_n.py --endgame kqk --mate-in 3 --count 10
python3 generate_mate_in_n.py --endgame krk --mate-in 2 --count 5 --seed 123
```

Outputs include a FEN and a principal variation (PV) in UCI coordinate notation.

## Piece-count constraints (random mode)

Piece counts include kings. Defaults:
- black: min 2, max 4
- white: min 3, max 5

Random mode currently uses pieces from `{Q,R,B,N}` (no pawns/castling/en-passant).

Example:

```bash
python3 generate_mate_in_n.py --mate-in 2 --count 5 --min-white-pieces 3 --max-white-pieces 5 --min-black-pieces 2 --max-black-pieces 4
```

### Exact material (random mode)

You can also fix the exact non-royal material on each side (the royal piece is always included automatically):

```bash
python3 generate_mate_in_n.py --mate-in 1 --count 5 --white-exact "QR" --black-exact "n"
```

## Cache

By default, tablebases are cached under `.cache/mate_in_n/`. Disable caching with:

```bash
python3 generate_mate_in_n.py --endgame kqk --mate-in 2 --no-cache
```

## UI

Open `ui/index.html` in a browser, paste a FEN, and click **Load**. Click a piece to highlight legal moves, then click a destination square to move.

If your browser blocks local file features, run a local server from the repo root:

```bash
python3 -m http.server 8000
```

Then open `http://localhost:8000/ui/`.

The UI will load piece definitions from `pieces.json` (with a built-in fallback if it can’t fetch files).

## Solver (mate in N)

Solve a FEN for a forced mate in **N** moves for the side to move:

```bash
python3 solve_mate_in_n.py --fen "8/8/8/5Q2/8/4K3/8/3k4 w - - 0 1" --mate-in 1 --pv
```

Notes:
- Castling and en-passant are not supported.
- Promotions are supported; the allowed promotion pieces come from `pieces.json` and UCI output uses the promotion suffix (e.g. `a7a8q`).

## PV verifier

Verify a proposed PV is a valid mate-in-N solution (and that the first move has no refutation within N):

```bash
python3 verify_pv_mate_in_n.py --fen "8/8/8/5Q2/8/4K3/8/3k4 w - - 0 1" --mate-in 1 --pv "f5b1"
```
