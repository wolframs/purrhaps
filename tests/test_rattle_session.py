"""Round trips through the standalone engine, launcher and adapter protocol."""
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import textwrap
import unittest

from purrhaps.rattle import binary
from purrhaps.syntax import PurrhapsError

ROOT = Path(__file__).resolve().parents[1]
HOST = str(ROOT / "prr")
try:
    ENGINE = binary()
except PurrhapsError:
    ENGINE = None


@unittest.skipUnless(ENGINE, "run make rattle to build the Rattle interpreter")
class SessionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def invoke(self, *args, source="", status=0):
        proc = subprocess.run(args, cwd=self.root, input=textwrap.dedent(source).lstrip(),
                              text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc.stderr)
        return proc

    def test_imports_are_relative_once_and_shared(self):
        directory = self.root / "many cats"
        (directory / "lib").mkdir(parents=True)
        (directory / "base.prr").write_text('print("once")\nval n = 20')
        (directory / "lib/one.prr").write_text('import "../base.prr"\nfun first() { return n }')
        (directory / "two.prr").write_text('import "./base.prr"; // again\nval next = n + 2')
        entry = directory / "main.prr"
        entry.write_text('import "lib/one.prr"\nimport "two.prr"\nprint(first()+next)\n')
        for command in (HOST, ENGINE):
            self.assertEqual(self.invoke(command, entry).stdout, "once\n42\n")
            self.assertIn("syntax is purrfect", self.invoke(command, entry, "--check").stdout)
            result = self.invoke(command, entry, "--types")
            self.assertIn("next: Int", result.stdout)
            self.assertNotIn("once", result.stdout)
        self.invoke(HOST, entry, "--emit-rust", self.root / "project")
        generated = (self.root / "project/src/main.rs").read_text()
        self.assertNotIn("base.prr", generated)
        self.assertIn("once", generated)

    def test_bad_imports_stop_before_execution(self):
        (self.root / "a.prr").write_text('import "b.prr"')
        (self.root / "b.prr").write_text('import "./a.prr"')
        for bad, kind in [('import "a.prr"', "circular import"),
                          ('import "gone.prr"', "ImportError"),
                          ('import "other.txt"', "ImportError"),
                          ('import "a.prr" + 1', "SyntaxError"),
                          ('fun f() {\nimport "a.prr"\n}', "SyntaxError")]:
            result = self.invoke(ENGINE, "-", source='print("too early")\n' + bad, status=1)
            self.assertEqual(result.stdout, "")
            self.assertIn(kind, result.stderr)
        safe = self.invoke(ENGINE, "-", source='// import "missing.prr"\nprint("import")')
        self.assertEqual(safe.stdout, "import\n")

    def test_citations_use_expanded_source_in_file_and_repl(self):
        (self.root / "lib.prr").write_text('// library\nval seed = 12\nmaybe n: Int = seed')
        adapter = """import json,sys
r = json.load(sys.stdin)
assert r["source"].splitlines()[2] == "maybe n: Int = seed", r
assert r["line"] == 3, r
print(json.dumps(dict(value=r["input"], confidence=.9, because="See line 3.", citations=[3])))
"""
        command = shlex.join([sys.executable, "-c", adapter])
        for mode in ("-", "--repl"):
            p = self.invoke(HOST, mode, "--oracle-command", command, "--stats",
                            source='import "lib.prr"\nprint(n!!)\n')
            self.assertEqual(p.stdout, "12\n", p.stderr)
            self.assertIn("calls=1", p.stderr)

    def test_repl_preserves_bindings_scopes_and_budget(self):
        for command in (ENGINE, HOST):
            proc = self.invoke(command, "--repl", "--stats", "--max-calls", "1", source="""
                print("once")
                perhaps x = 1
                val initial = sample(x)
                fun counter(n: Int) {
                    var v = n
                    return { delta: Int -> v = v + delta; v }
                }
                val next = counter(3)
                next(2)
                val broken =
                next(1)
                try {
                   throw "}"
                }
                catch (e) { print(e.message) }
                print(x == initial)
                print(sample(x) == initial)
                maybe other = 2
                other
                val job = async(next(2))
                await(job)
                next(1)
                :q
                print("ignored")
            """)
            self.assertEqual(proc.stdout, "once\n5\n6\n}\ntrue\n8\n7\n", proc.stderr)
            self.assertIn("SyntaxError", proc.stderr)
            self.assertIn("TypeError", proc.stderr)
            self.assertIn("budget", proc.stderr.lower())
            self.assertIn("calls=1", proc.stderr)

    def test_repl_cancel_and_import_cache(self):
        (self.root / "lib.prr").write_text('print("loaded")\nval n = 2')
        result = self.invoke(HOST, "--repl", source="""
            fun broken() {
            :cancel
            import "lib.prr"
            import "./lib.prr"
            n + 1
        """)
        self.assertEqual(result.stdout, "loaded\n3\n")
        self.assertEqual(result.stderr, "")
        self.invoke(ENGINE, "--repl", source="fun unfinished() {\n", status=1)

    def test_types_infer_without_forcing(self):
        source = """
            class Cat(name: String) {
                fun greet() { return this.name.uppercase() }
            }
            val shout = { cat: Cat -> cat.greet() + "!" }
            fun half(n: Int) { return n / 2 }
            fun partial(ok: Bool) { if (ok) return 7 }
            val pairs = mapOf("a" to [1,2])
            val tenant = Cat("Pepper")
            val pending = async(shout(tenant))
            val greeting = await(pending)
            val one = [1,null].first()
            val n = "cat".toIntOrNull()
            maybe answer: Int = "guess"
            val total = sample(answer) + 1
            print("should never run")
            throw "or throw"
        """
        for command in (ENGINE, HOST):
            args = ["--oracle-command", "must-never-start"] if command == HOST else []
            proc = self.invoke(command, "-", "--types", *args, source=source)
            self.assertEqual(proc.stdout.splitlines(), [
                "Cat: Function<String,Cat>", "shout: Function<Cat,String>",
                "half: Function<Int,Float>", "partial: Function<Bool,Int?>",
                "pairs: Map<String,List<Int>>",
                "tenant: Cat", "pending: Task<String>", "greeting: String",
                "one: Int?", "n: Int?", "answer: Int", "total: Int",
            ])

    def test_check_remains_syntax_only(self):
        for bad in ['val y: Int = "kitten"', 'x = false', 'if (x) print(x)',
                    'val z = x + "cat"', 'val f = { n: Int -> n + 1 }; f(false)',
                    'val ys: List<Int> = ["cat"]', 'for (n in false) print(n)',
                    'fun wrong(): Int { return true }', 'val job = await(3)',
                    'val t = Message("user", false)', 'class Cat(n: Int) {}; Cat("bad")',
                    'val letters = "hello".take(2)']:
            with self.subTest(bad=bad):
                source = "var x = 1\n" + bad
                proc = self.invoke(HOST, "--types", "-", source=source, status=1)
                self.assertEqual(proc.stdout, "")
                self.assertIn("TypeError: line 2", proc.stderr)
                self.invoke(HOST, "--check", "-", source=source)

    def test_inference_limits_expanding_pair_types(self):
        source = "val p0 = 0\n" + "".join(
            f"val p{i+1} = p{i} to p{i}\n" for i in range(32))
        p = self.invoke(ENGINE, "--types", "-", source=source, status=1)
        self.assertIn("inferred type is too complex", p.stderr)

    def test_worker_isolation_repeated_await_and_faults(self):
        proc = self.invoke(ENGINE, "-", "--stats", source="""
            var x = 4
            val bump = { i: Int -> x = x + i; x }
            class Box(val n: Int) { fun add(i: Int) { return n + i } }
            val box = Box(5)
            val job = async(box.add(bump(1)))
            x = 11
            val other = async(bump(4))
            print(await(other),await(job),await(job),x)
            val broken = async(1/0)
            for (i in [1,2]) {
                try { await(broken) } catch (e) { print(e.kind) }
            }
            maybe x1 = 2
            val frozen = sample(x1)
            val fine = await(async(frozen+1))
            print(fine.confidence == frozen.confidence, fine.because.contains(frozen.because))
            try { await(async(x1)) } catch (e) { print(e.kind) }
            try { await(async(print("bad"))) } catch (e) { print(e.kind) }
            try { await(async(async(2))) } catch (e) { print(e.kind) }
            fun local() { maybe hidden = 3; return sample(hidden) }
            try { await(async(local())) } catch (e) { print(e.kind) }
        """)
        self.assertEqual(proc.stdout, "15 10 10 11\nTypeError\nTypeError\ntrue true\n" + "AsyncError\n" * 4)
        self.assertIn("calls=1", proc.stderr)
