import json
import os
import tempfile
import unittest

import fairy_engine as fe


def fen_from_map(piece_map: dict[str, str], turn: str = "w") -> str:
    board = [["" for _ in range(8)] for _ in range(8)]
    for sq, ch in piece_map.items():
        f = fe.FILES.index(sq[0])
        r = fe.RANKS.index(sq[1])
        board[r][f] = ch

    rows = []
    for r in range(7, -1, -1):
        empty = 0
        row = []
        for f in range(8):
            p = board[r][f]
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
    return f"{'/'.join(rows)} {turn} - - 0 1"


def uci_set(engine: fe.Engine, pos: fe.Position) -> set[str]:
    out: set[str] = set()
    for m in engine.iter_legal_moves(pos):
        out.add(fe.uci(m.from_sq, m.to_sq, chr(m.promo) if m.promo else None))
    return out


class TestPieceDefinitions(unittest.TestCase):
    def test_pieces_json_loads(self) -> None:
        pieces = fe.default_pieces()
        self.assertTrue(pieces.is_defined_symbol("K"))
        self.assertTrue(pieces.is_defined_symbol("Q"))
        self.assertTrue(pieces.is_defined_symbol("A"))

    def test_parse_unknown_symbol_fails(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        fen = fen_from_map({"e1": "K", "e8": "k", "d4": "Z"}, "w")
        with self.assertRaises(ValueError):
            engine.parse_fen(fen)

    def test_custom_rider_max_one(self) -> None:
        defs = {
            "version": 1,
            "pieces": [
                {
                    "id": "king",
                    "name": "King",
                    "symbol": "K",
                    "royal": True,
                    "components": [{"type": "leaper", "deltas": [[-1, -1], [0, -1], [1, -1], [-1, 0], [1, 0], [-1, 1], [0, 1], [1, 1]]}],
                },
                {"id": "wazir", "name": "Wazir", "symbol": "W", "components": [{"type": "rider", "dirs": [[1, 0], [-1, 0], [0, 1], [0, -1]], "max": 1}]},
            ],
        }
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "pieces.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(defs, f)
            engine = fe.Engine(fe.load_pieces(path))
            pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "d4": "W"}, "w"))
            moves = uci_set(engine, pos)
            self.assertIn("d4d5", moves)
            self.assertIn("d4d3", moves)
            self.assertIn("d4e4", moves)
            self.assertIn("d4c4", moves)
            self.assertNotIn("d4d6", moves)
            self.assertNotIn("d4a4", moves)


class TestRiderBlocking(unittest.TestCase):
    def test_rook_blocking_does_not_stop_other_rays_regression(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        # White rook on d4, a friendly blocker on e4. Rook should still attack/move north.
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "d4": "R", "e4": "N"}, "w"))
        self.assertTrue(engine.is_square_attacked(pos, fe.parse_sq("d8"), fe.WHITE))

        moves = uci_set(engine, pos)
        self.assertIn("d4d8", moves)
        self.assertNotIn("d4e4", moves)  # can't capture own piece

    def test_rook_capture_stops_ray(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        # Capture on d7 should be allowed, squares beyond blocked.
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "d4": "R", "d7": "n"}, "w"))
        moves = uci_set(engine, pos)
        self.assertIn("d4d7", moves)
        self.assertNotIn("d4d8", moves)


class TestBouncer(unittest.TestCase):
    def test_bouncer_bishop_bounces_off_edge(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        # Bouncer bishop on g2 can reach squares that a normal bishop cannot, via edge bounces.
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "g2": "S"}, "w"))
        moves = uci_set(engine, pos)
        # This requires a bounce: g2->h3->(bounce)->g4
        self.assertIn("g2g4", moves)
        self.assertIn("g2h3", moves)

    def test_bouncer_bishop_respects_blockers(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        # Put a blocker on h3: then g2->h3 is blocked, and the ray should stop.
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "g2": "S", "h3": "N"}, "w"))
        moves = uci_set(engine, pos)
        self.assertNotIn("g2h3", moves)
        # It can still go in other directions.
        self.assertIn("g2f1", moves)

    def test_bouncer_bishop_can_capture_and_stops(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        # Enemy on h3 is capturable; after capture, it stops (does not go beyond).
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "g2": "S", "h3": "n"}, "w"))
        moves = uci_set(engine, pos)
        self.assertIn("g2h3", moves)


class TestPusher(unittest.TestCase):
    def test_pusher_can_push_friendly_piece_one_square(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        # Pusher on d4 can move onto friendly N on d6 and push it to d7 (if empty).
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "d4": "U", "d6": "N"}, "w"))
        moves = uci_set(engine, pos)
        self.assertIn("d4d6", moves)

        pushed = None
        for m in engine.iter_legal_moves(pos):
            if fe.uci(m.from_sq, m.to_sq, chr(m.promo) if m.promo else None) == "d4d6":
                pushed = engine.apply_move(pos, m)
                break
        self.assertIsNotNone(pushed)

        assert pushed is not None
        self.assertEqual(pushed.board[fe.parse_sq("d6")], ord("U"))
        self.assertEqual(pushed.board[fe.parse_sq("d7")], ord("N"))

    def test_pusher_cannot_push_if_blocked(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        # Block the push square d7 => move d4d6 should not exist.
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "d4": "U", "d6": "N", "d7": "B"}, "w"))
        moves = uci_set(engine, pos)
        self.assertNotIn("d4d6", moves)


class TestBombRook(unittest.TestCase):
    def test_bomb_rook_can_capture_friendly(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        pos = engine.parse_fen(fen_from_map({"a1": "K", "h8": "k", "d4": "X", "d6": "P"}, "w"))
        moves = uci_set(engine, pos)
        self.assertIn("d4d6", moves)

    def test_bomb_rook_friendly_capture_explodes_adjacent_but_not_royals(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        pos = engine.parse_fen(
            fen_from_map(
                {
                    "a1": "K",
                    "e7": "k",
                    "d4": "X",
                    "d6": "P",  # friendly piece to capture (triggers explosion)
                    "c5": "p",
                    "c6": "P",
                    "c7": "n",
                    "d7": "p",
                    "e5": "p",
                    "e6": "N",
                },
                "w",
            )
        )
        move = fe.Move(fe.parse_sq("d4"), fe.parse_sq("d6"))
        nxt = engine.apply_move(pos, move)

        self.assertEqual(nxt.board[fe.parse_sq("d6")], ord("X"))  # capturer remains
        self.assertEqual(nxt.board[fe.parse_sq("e7")], ord("k"))  # royals are not removed

        for sq in ["c5", "c6", "c7", "d7", "e5", "e6"]:
            with self.subTest(square=sq):
                self.assertEqual(nxt.board[fe.parse_sq(sq)], fe.EMPTY)


class TestLeapers(unittest.TestCase):
    def test_knight_moves_and_captures(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "d4": "N", "e6": "b", "c5": "P"}, "w"))
        moves = uci_set(engine, pos)
        self.assertIn("d4e6", moves)  # capture
        self.assertNotIn("d4c5", moves)  # cannot capture own pawn

    def test_camel_moves(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "d4": "C"}, "w"))
        moves = uci_set(engine, pos)
        self.assertIn("d4e7", moves)
        self.assertIn("d4g5", moves)
        self.assertIn("d4c7", moves)


class TestAmazon(unittest.TestCase):
    def test_amazon_includes_queen_and_knight(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "d4": "A", "f5": "p"}, "w"))
        moves = uci_set(engine, pos)
        # Queen-like slide
        self.assertIn("d4d8", moves)
        # Knight-like leap
        self.assertIn("d4f5", moves)
        # Capture
        self.assertIn("d4f5", moves)


class TestPawn(unittest.TestCase):
    def test_white_pawn_forward_and_double(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "d2": "P"}, "w"))
        moves = uci_set(engine, pos)
        self.assertIn("d2d3", moves)
        self.assertIn("d2d4", moves)

    def test_white_pawn_blocked_no_forward(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "d2": "P", "d3": "n"}, "w"))
        moves = uci_set(engine, pos)
        self.assertNotIn("d2d3", moves)
        self.assertNotIn("d2d4", moves)

    def test_white_pawn_captures(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        # Use non-sliding enemy pieces so captures are legal and not affected by discovered checks.
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "d2": "P", "e3": "n", "c3": "n"}, "w"))
        moves = uci_set(engine, pos)
        self.assertIn("d2e3", moves)
        self.assertIn("d2c3", moves)

    def test_white_pawn_capture_can_be_illegal_if_pinned(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        # Capturing e3 would expose a bishop line c3-d2-e1 (discovered check), so it should be illegal.
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "d2": "P", "e3": "n", "c3": "b"}, "w"))
        moves = uci_set(engine, pos)
        self.assertNotIn("d2e3", moves)
        self.assertIn("d2c3", moves)

    def test_white_pawn_promotion_moves(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "a7": "P"}, "w"))
        moves = uci_set(engine, pos)
        self.assertIn("a7a8q", moves)
        self.assertIn("a7a8r", moves)
        self.assertIn("a7a8b", moves)
        self.assertIn("a7a8n", moves)

    def test_black_pawn_forward_and_double(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "d7": "p"}, "b"))
        moves = uci_set(engine, pos)
        self.assertIn("d7d6", moves)
        self.assertIn("d7d5", moves)


class TestProximityConstraint(unittest.TestCase):
    def test_proximity_queen_requires_adjacent_enemy_somewhere_on_path(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        # No adjacent enemies near d4 or d5, so a short move like d4->d5 is illegal.
        pos = engine.parse_fen(fen_from_map({"e1": "K", "h8": "k", "d4": "V"}, "w"))
        moves = uci_set(engine, pos)
        self.assertNotIn("d4d5", moves)
        # But moving to g7 ends adjacent to the enemy king on h8, so it is legal.
        self.assertIn("d4g7", moves)

    def test_proximity_queen_start_adjacency_enables_moves(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        # Enemy next to start square satisfies the constraint immediately.
        pos = engine.parse_fen(fen_from_map({"e1": "K", "h8": "k", "d4": "V", "e5": "n"}, "w"))
        moves = uci_set(engine, pos)
        self.assertIn("d4d5", moves)
        self.assertIn("d4h4", moves)

    def test_proximity_queen_attack_is_constrained(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        pos = engine.parse_fen(fen_from_map({"e1": "K", "a8": "k", "d4": "V"}, "w"))
        # Queen-line exists to h4, but no adjacent enemy anywhere along the path, so it is not attacked.
        self.assertFalse(engine.is_square_attacked(pos, fe.parse_sq("h4"), fe.WHITE))
        # Add an enemy piece adjacent to a path square (g5 adjacent to h4 / g4).
        pos2 = engine.parse_fen(fen_from_map({"e1": "K", "a8": "k", "d4": "V", "g5": "n"}, "w"))
        self.assertTrue(engine.is_square_attacked(pos2, fe.parse_sq("h4"), fe.WHITE))


class TestLegality(unittest.TestCase):
    def test_pinned_piece_cannot_move(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        # White rook on e2 is pinned by black rook on e8 against white king e1.
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "r", "e2": "R", "a8": "k"}, "w"))
        moves = uci_set(engine, pos)
        # Moving away from e-file would expose check and should be illegal.
        self.assertNotIn("e2a2", moves)
        self.assertNotIn("e2h2", moves)
        # Capturing the pinning rook is legal if path is clear.
        self.assertIn("e2e8", moves)

    def test_no_move_can_capture_royal(self) -> None:
        engine = fe.Engine(fe.default_pieces())
        # White rook aligned with black king, but capturing royal is disallowed.
        pos = engine.parse_fen(fen_from_map({"e1": "K", "e8": "k", "e2": "R"}, "w"))
        moves = uci_set(engine, pos)
        self.assertNotIn("e2e8", moves)
