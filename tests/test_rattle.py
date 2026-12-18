"""Black-box conformance tests for the compiled Rattle interpreter and its CLI."""
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

from purrhaps.rattle import binary
from purrhaps.syntax import PurrhapsError


ROOT = Path(__file__).resolve().parents[1]
try:
    ENGINE = binary()
except PurrhapsError:
    ENGINE = None


def invoke(*args, source="", env=None):
    return subprocess.run(args, cwd=ROOT, input=source, text=True, capture_output=True,
                          env=env, timeout=15)


def observed(proc):
    count = re.search(r"\bcalls=(\d+)", proc.stderr)
    error = re.search(r"^(\w+):(?: line (\d+):)?", proc.stderr, re.MULTILINE)
    return (proc.stdout, proc.returncode, count[1] if count else None, error.groups() if error else None)


@unittest.skipUnless(ENGINE, "run make rattle to build the Rattle interpreter")
class RattleTests(unittest.TestCase):
    def compare(self, program, *args):
        py = invoke(sys.executable, "-m", "purrhaps", "-", "--stats", *args, source=program)
        rt = invoke("./prr", "-", "--stats", *args, source=program)
        self.assertIn(py.returncode, (0, 1))
        self.assertNotIn("Traceback", py.stderr)
        self.assertEqual(observed(rt), observed(py), rt.stderr)
        return rt

    def test_examples(self):
        for path in sorted((ROOT / "examples").rglob("*.prr")):
            with self.subTest(path=path):
                check = invoke("./prr", str(path), "--check")
                self.assertEqual(check.returncode, 0, check.stderr)
                if path.parent.name == "rattle":  # New syntax lives in the Rattle frontend.
                    types = invoke("./prr", str(path), "--types")
                    self.assertEqual(types.returncode, 0, types.stderr)
                    solo = invoke(ENGINE, str(path), "--stats")
                    rt = invoke("./prr", str(path), "--stats")
                    self.assertEqual(solo.returncode, 0, solo.stderr)
                    self.assertEqual(observed(solo), observed(rt), rt.stderr)
                elif path.name == "hello.prr":  # Backend-specific nonzero-temperature RNG.
                    proc = invoke("./prr", str(path), "--stats")
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertIn("calls=11", proc.stderr)
                    self.assertIn("Demo oracle at zero temperature: 42 42", proc.stdout)
                else:
                    args = [str(path), "--stats"] if path.name != "main.prr" else ["--project", str(path.parent), "--stats"]
                    py = invoke(sys.executable, "-m", "purrhaps", *args)
                    rt = invoke("./prr", *args)
                    self.assertEqual(observed(rt), observed(py), rt.stderr)

    def test_no_host_or_path(self):
        proc = invoke(ENGINE, "-", "--stats", source='print(hi(), "cat" ~= "kitty")', env={"PATH": ""})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "hi! 🐈‍⬛ true\n")
        self.assertIn("calls=1", proc.stderr)

    def test_grammar_and_library(self):
        for program in [
            'val a: List<Map<String,Long?>>=[mapOf("x" to null)]\nval b: Int?=null\nprint(a,b)',
            'print(1+2*3, (1+2)*3, -7%3, 7% -3, 7/2, !false && false || true)',
            'print("!","if","else","[","<eof>","//", "\\ud83d\\udc08", "\\u0000".length)',
            'print("🐾cat"[1], "☀️".length, "ab🐈cd".substring(2,4), "Straße".uppercase())',
            'print([true,1,1.0,1].distinct(), [true].contains(1), true == 1, [1] == [1.0])',
            'print([3,1,2].sorted().drop(1).reversed().take(1), mapOf("a" to 3,"a" to 4).values)',
            'print("cat".replace("c","h").split("a"), "-1.0e3".toDoubleOrNull(), "1e999".toDoubleOrNull())',
            'print((-1).abs(), minOf(1,2.0), maxOf(2,3), 9.coerceIn(1,4), [1,2].getOrNull(-1))',
            'fun sign(x: Int): String { if (x < 0) return "-"\nelse if (x == 0) return "0"\nelse return "+" }\nprint(sign(-1),sign(0),sign(1))',
            'fun f(n: Int): Int { if (n == 0) return 1; return n*f(n-1) }\nprint(f(5))',
            'val key: Pair<String, List<Bool>> = "cats" to [false]\nprint(key.first,key.second)',
            'fun f() { val offset = 1; maybe x = 5; return x + offset }\nval y = f()\nprint(y.owner,y,y.owner)\nprint(y.owner)',
            'val x: List<Bad> = []', 'val x: Map<Bool,Int> = emptyMap()',
            'print(Message("stray","bad"))', 'print(Prompt([]))', 'print(TokenUsage(2,-1))',
            'print(DecisionInput("?", [1,1],null))', 'print("a"[1])', 'print(2/0)',
            'print(false && hi())', 'fun f(x,x) {}', 'val x = 1; val x = 2',
            'maybe x = 1; print(x == 1)', 'print(42.because)', 'if (1) print("no")',
            'maybe x = this; print((sample(x) + "")!!)', 'return 1',
            'definitely x = "cat" ?!= "dog"; print(x!!,x.decision.selected)',
            'definitely x = "cat" ?!= "dog"; maybe y = x; print(y.because)',
            'maybe x: String ?= DecisionInput("?",["a",2],null); print(x)',
            'perhaps n = 2; print(n,n); with temperature(0) {print(n,n)}; print(n,n.owner)',
            'maybe x = 1; print(sample(x,x!!))',
        ]:
            with self.subTest(source=program):
                self.compare(program, "--no-project")

    def test_syntax_errors_have_no_effects(self):
        for s in ["val x =", 'if (true) {', r'print("\q")', 'val x ?= 3', 'print(', 'val x = 1 val y = 2',
                  'val x: List<> = []', 'with cat(1) {}', 'maybe = 3', '@']:
            with self.subTest(source=s):
                result = invoke(ENGINE, "-", source='print("too early")\n' + s)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertIn("SyntaxError: line 2", result.stderr)

    def test_recursion_and_native_ranges(self):
        for expr, diagnostic in [('maybe x = x; print(x)', "recursion limit"),
                                 ('fun f() { f() }; f()', "recursion limit"),
                                 ('print(9223372036854775807 + 1)', "integer overflow"),
                                 ('print(9223372036854775808)', "signed 64-bit")]:
            result = invoke(ENGINE, "-", source=expr)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(diagnostic, result.stderr)
        proc = invoke(ENGINE, "-", source="print(-9223372036854775808)")
        self.assertEqual(proc.stdout, "-9223372036854775808\n")

    def test_forcing_and_budget(self):
        self.compare('maybe n = 3; print(n.owner); print(n,n)', "--max-calls", "1")
        self.compare('maybe n = 3; val x = n + 4; print(n.owner,x.owner); print(x,x)')
        self.compare('maybe n = 3; val x = n + n; print(x!!,x.citations,x.confidence,x.because)')
        self.compare('maybe n = 3; val xs = [n,n+1]; print(xs.size,xs[0],xs.owner)')

    def test_provider_evidence(self):
        for answer in [
            dict(value=4, confidence=.8, because="box", citations=[1]),
            dict(value=4, confidence=.79, because="box"),
            dict(value=4, confidence=True, because="box"),
            dict(value=4, confidence=.95, because="See line 999."),
            dict(value=4, confidence=.95, because="Perhaps maybe possibly however"),
            dict(value=True, confidence=.95, because="a bool"),
        ]:
            with self.subTest(answer=answer):
                command = shlex.join([sys.executable, "-c", f"print({json.dumps(answer)!r})"])
                self.compare('maybe n: Int = "count"\nval x = sample(n)\nprint(x,x.citations,x.confidence,x.because)\nprint((x+1)!!)',
                             "--oracle-command", command)

    def test_informed_and_blind(self):
        command = shlex.join([sys.executable, "-c", """
import json,sys
r=json.load(sys.stdin)
if r["kind"] == "decision":
    answer = dict(value="box", confidence=.2, scores=[.2,.8])
else:
    answer = dict(value="sofa", confidence=.95, because="prior" if "prior_decision" in r else "blind")
print(json.dumps(answer))
"""])
        source = '''maybe x: String ?= DecisionInput("nap?",["box","sofa"],null)
val y = sample(x)
print(y!!,y.because,y.resolution)
print(y.resolution.decision.selected!!)
'''
        with tempfile.TemporaryDirectory() as d:
            for exposure in ["blind","informed"]:
                manifest = (ROOT / "purrhaps.toml").read_text().replace('exposure = "blind"', f'exposure = "{exposure}"')
                (Path(d) / "purrhaps.toml").write_text(manifest)
                proc = self.compare(source, "--project", d, "--oracle-command", command, "--decision-oracle-command", command)
                self.assertIn("sofa " + ("prior" if exposure == "informed" else "blind"),proc.stdout)
                self.assertIn("UncertaintyException", proc.stderr)

    def test_scoped_command_routes_and_cache(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "adapter.py").write_text("""
import json,sys
r=json.load(sys.stdin)
with open("calls", "a") as log:
    print(json.dumps([r["route"],r["temperature"],r["kind"]]), file=log)
if r["kind"] == "difference":
    print(json.dumps(dict(value=False,confidence=.97)))
else:
    print(json.dumps(dict(value=r["input"],confidence=.9,because=r["route"])))
""")
            command = json.dumps([sys.executable, "adapter.py"])
            manifest = (ROOT / "purrhaps.toml").read_text().replace(
                'transport = "demo"', f'transport = "command"\ncommand = {command}')
            (root / "purrhaps.toml").write_text(manifest)
            source = '''perhaps x = "cat"
fun get() { with model("careful") { return x } }
with model("careful") {
    print(x,x)
    with temperature(1.5) { print(x) }
    with model("triage") { print("cat" ?!= "kitty") }
}
print(get().because)
'''
            checked = invoke("./prr", "-", "--project", d, "--check", source=source)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            self.assertFalse((root / "calls").exists())
            proc = invoke("./prr", "-", "--project", d, "--stats", source=source)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout, "cat cat\ncat\nfalse\nwriting\n")
            self.assertIn("calls=4", proc.stderr)
            calls = [json.loads(line) for line in (root / "calls").read_text().splitlines()]
            self.assertEqual(calls, [["careful", 0, "read"], ["careful", 1.5, "read"],
                                     ["triage", .7, "difference"], ["writing", .7, "read"]])

    @unittest.skipUnless(shutil.which("cargo"), "Cargo required for native differential")
    def test_rust_emission(self):
        source = (ROOT / "examples/rattle_cats.prr").read_text() + r'print("escape: \"## \\ ☀️", -9223372036854775808)'
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "project"
            result = invoke("./prr", "-", "--emit-rust", out, source=source)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Generated by Purrhaps in Rattle", (out / "src/main.rs").read_text())
            self.assertNotEqual(invoke("./prr", "-", "--emit-rust", out, source="").returncode, 0)
            built = subprocess.run(["cargo","run","--offline","--quiet","--","--stats"], cwd=out,
                                   capture_output=True,text=True,timeout=120)
            self.assertEqual(built.returncode,0,built.stderr)
            self.assertEqual(observed(built),observed(invoke("./prr","-","--stats",source=source)))
