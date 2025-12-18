import os
import re
import subprocess
import sys
import unittest

import fairy_engine as fe


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PY = sys.executable
PIECES_JSON = os.path.join(ROOT, "pieces.json")


def run_cmd(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def parse_generator_output(out: str) -> tuple[str, str]:
    m_fen = re.search(r"^FEN: (.*)$", out, re.M)
    m_pv = re.search(r"^PV \(UCI\):\s*(.*)$", out, re.M)
    if not m_fen or not m_pv:
        raise AssertionError(f"Unexpected generator output:\\n{out}")
    return m_fen.group(1).strip(), m_pv.group(1).strip()


class TestUniqueFirstMove(unittest.TestCase):
    def test_kqk_mate_in_1_has_unique_first_move(self) -> None:
        gen = run_cmd(
            [
                PY,
                "generate_mate_in_n.py",
                "--endgame",
                "kqk",
                "--mate-in",
                "1",
                "--unique-first-move",
                "--count",
                "1",
                "--seed",
                "0",
            ]
        )
        self.assertEqual(gen.returncode, 0, f"stdout:\\n{gen.stdout}\\nstderr:\\n{gen.stderr}")
        fen, _pv = parse_generator_output(gen.stdout)

        engine = fe.Engine(fe.load_pieces(PIECES_JSON))
        pos = engine.parse_fen(fen)
        self.assertEqual(pos.turn, fe.WHITE)

        mates = 0
        for m in engine.iter_legal_moves(pos):
            nxt = engine.apply_move(pos, m)
            if engine.is_checkmate(nxt):
                mates += 1
        self.assertEqual(mates, 1, f"Expected exactly 1 mate-in-1 move, got {mates} for FEN: {fen}")
