import json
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
        raise AssertionError(f"Unexpected generator output:\n{out}")
    return m_fen.group(1).strip(), m_pv.group(1).strip()


def parse_solver_output(out: str) -> str:
    if "YES" not in out.splitlines()[0:1]:
        raise AssertionError(f"Unexpected solver output:\n{out}")
    m = re.search(r"^PV:\s*(.*)$", out, re.M)
    if not m:
        raise AssertionError(f"Solver did not print PV:\n{out}")
    pv = m.group(1).strip()
    if not pv:
        raise AssertionError(f"Empty PV from solver:\n{out}")
    return pv


class TestGenerateSolveVerifyPipeline(unittest.TestCase):
    def test_every_piece_can_generate_solve_verify(self) -> None:
        with open(PIECES_JSON, "r", encoding="utf-8") as f:
            defs = json.load(f)

        symbols = []
        royal = None
        for p in defs.get("pieces", []):
            if p.get("royal"):
                royal = p.get("symbol")
        self.assertIsNotNone(royal, "pieces.json must define exactly one royal piece")

        for p in defs.get("pieces", []):
            sym = p.get("symbol")
            if not isinstance(sym, str) or len(sym) != 1:
                continue
            if sym == royal:
                continue
            symbols.append(sym)

        # Pick a strong anchor to make mate-in-1 generation reliable.
        anchor = "Q" if "Q" in symbols else ("A" if "A" in symbols else None)
        self.assertIsNotNone(anchor, "Need a strong anchor piece like Q or A in pieces.json for pipeline tests")

        engine = fe.Engine(fe.load_pieces(PIECES_JSON))

        for sym in sorted(symbols):
            with self.subTest(piece=sym):
                white_exact = anchor if sym == anchor else (anchor + sym)  # include the piece under test
                gen = run_cmd(
                    [
                        PY,
                        "generate_mate_in_n.py",
                        "--endgame",
                        "random",
                        "--mate-in",
                        "1",
                        "--count",
                        "1",
                        "--seed",
                        "0",
                        "--max-attempts",
                        "5000",
                        "--white-exact",
                        white_exact,
                        "--black-exact",
                        "",
                        "--pieces",
                        PIECES_JSON,
                    ]
                )
                self.assertEqual(
                    gen.returncode,
                    0,
                    f"generator failed for {sym}\nstdout:\n{gen.stdout}\nstderr:\n{gen.stderr}",
                )
                fen, gen_pv = parse_generator_output(gen.stdout)
                self.assertIn(sym, fen.split()[0], f"generated FEN does not include {sym}: {fen}")
                if sym.upper() == "P":
                    placement = fen.split()[0]
                    ranks = placement.split("/")
                    self.assertEqual(len(ranks), 8)
                    self.assertNotIn("P", ranks[0], f"white pawn on 8th rank is not allowed: {fen}")
                    self.assertNotIn("P", ranks[7], f"white pawn on 1st rank is not allowed: {fen}")
                    self.assertNotIn("p", ranks[0], f"black pawn on 8th rank is not allowed: {fen}")
                    self.assertNotIn("p", ranks[7], f"black pawn on 1st rank is not allowed: {fen}")

                # Generated positions should be legal: side not to move is not in check.
                pos = engine.parse_fen(fen)
                not_to_move = fe.BLACK if pos.turn == fe.WHITE else fe.WHITE
                self.assertFalse(engine.in_check(pos, not_to_move), f"illegal position (side not to move in check): {fen}")

                sol = run_cmd(
                    [
                        PY,
                        "solve_mate_in_n.py",
                        "--fen",
                        fen,
                        "--mate-in",
                        "1",
                        "--pv",
                        "--pieces",
                        PIECES_JSON,
                    ]
                )
                self.assertEqual(
                    sol.returncode,
                    0,
                    f"solver failed for {sym}\nstdout:\n{sol.stdout}\nstderr:\n{sol.stderr}",
                )
                solver_pv = parse_solver_output(sol.stdout)

                ver_sol = run_cmd(
                    [
                        PY,
                        "verify_pv_mate_in_n.py",
                        "--fen",
                        fen,
                        "--mate-in",
                        "1",
                        "--pv",
                        solver_pv,
                        "--pieces",
                        PIECES_JSON,
                    ]
                )
                self.assertEqual(
                    ver_sol.returncode,
                    0,
                    f"verifier failed on solver PV for {sym}\nstdout:\n{ver_sol.stdout}\nstderr:\n{ver_sol.stderr}",
                )
                self.assertTrue(ver_sol.stdout.strip().startswith("OK"))

                ver_gen = run_cmd(
                    [
                        PY,
                        "verify_pv_mate_in_n.py",
                        "--fen",
                        fen,
                        "--mate-in",
                        "1",
                        "--pv",
                        gen_pv,
                        "--pieces",
                        PIECES_JSON,
                    ]
                )
                self.assertEqual(
                    ver_gen.returncode,
                    0,
                    f"verifier failed on generator PV for {sym}\nstdout:\n{ver_gen.stdout}\nstderr:\n{ver_gen.stderr}",
                )
                self.assertTrue(ver_gen.stdout.strip().startswith("OK"))
