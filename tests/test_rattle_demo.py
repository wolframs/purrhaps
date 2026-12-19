"""The offline demo carries real, editable Purrhaps source and a live REPL."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "build/rattle-cats"
SOURCE = ROOT / "rattle/src/demo.prr"


@unittest.skipUnless(DEMO.is_file(), "run make demo-build first")
class RattleDemoTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.binary = self.root / "standalone"
        shutil.copy(DEMO, self.binary)

    def invoke(self, *args, source=""):
        p = subprocess.run([self.binary, *args], cwd=self.root, env={"PATH": ""},
                           input=source, capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p

    def test_runs_without_the_checkout(self):
        demo = self.invoke("--stats")
        self.assertIn("6 / 5 / 6", demo.stdout)
        self.assertIn("6 / 6 / 6", demo.stdout)
        self.assertIn("UncertaintyException", demo.stdout)
        self.assertIn("Case dismissed.", demo.stdout)
        self.assertIn("engine=rattle oracle=DemoOracle decision_oracle=DemoOracle calls=6", demo.stderr)

    def test_export_replays_and_allows_own_programs(self):
        source = self.invoke("--source").stdout
        self.assertEqual(source, SOURCE.read_text(encoding="utf-8"))
        (self.root / "case.prr").write_text(source, encoding="utf-8")
        self.assertEqual(self.invoke().stdout, self.invoke("case.prr", "--seed", "7").stdout)
        self.assertEqual(self.invoke("--seed", "0").stdout, self.invoke("case.prr").stdout)
        self.assertIn("first: Task<String>", self.invoke("--types").stdout)
        self.assertEqual(self.invoke("-", source="print(40 + 2)").stdout, "42\n")

    def test_repl_continues_the_same_case(self):
        result = self.invoke("--repl", "--stats", "--max-calls", "7", source=(
            'print(ledger, ledger, ledger)\nawait(first)\nmatchAlias("dog")\n'
            'alibi!!\nalibi.confidence\n:quit\n'
        ))
        self.assertEqual(result.stdout.count("Case dismissed."), 1)
        self.assertIn("6 6 6\n  Miso", result.stdout)
        self.assertTrue(result.stdout.endswith("false\n0.26\n"))
        line = len(SOURCE.read_text(encoding="utf-8").splitlines()) + 4
        self.assertIn(f"UncertaintyException: line {line}:", result.stderr)
        self.assertIn("calls=7", result.stderr)
        self.assertNotIn("budget exhausted", result.stderr)
