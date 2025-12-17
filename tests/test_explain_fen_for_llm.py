import os
import subprocess
import sys
import unittest


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PY = sys.executable


def run_cmd(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


class TestExplainFenForLLM(unittest.TestCase):
    def test_includes_piece_names_and_special_rules(self) -> None:
        # Include several fairy pieces with special rules: V (constraint), S (bouncer), X (friendly-capture explosion).
        fen = "8/8/8/8/8/4K3/3XS3/2Vk4 w - - 0 1"
        r = run_cmd([PY, "explain_fen_for_llm.py", "--fen", fen, "--mate-in", "2"])
        self.assertEqual(r.returncode, 0, f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}")

        out = r.stdout
        self.assertIn("Objective: mate in 2 moves", out)
        self.assertIn("V — Proximity Queen", out)
        self.assertIn("S — Bouncer Bishop", out)
        self.assertIn("X — Bomb Rook", out)
        self.assertIn("Requires at least one adjacent enemy", out)
        self.assertIn("edge-reflection", out)
        self.assertIn("On a friendly capture, after moving, remove any non-royal piece within radius=1", out)

