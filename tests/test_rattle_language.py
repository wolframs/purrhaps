"""Language behavior in the proof-built interpreter, without the Python host."""
import subprocess
import textwrap
import unittest

from purrhaps.rattle import binary
from purrhaps.syntax import PurrhapsError


try:
    ENGINE = binary()
except PurrhapsError:
    ENGINE = None


@unittest.skipUnless(ENGINE, "run make rattle to build the Rattle interpreter")
class RattleLanguageTests(unittest.TestCase):
    def execute(self, source, status=0):
        proc = subprocess.run(
            [ENGINE, "-", "--stats"], input=textwrap.dedent(source).strip(),
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc.stderr)
        return proc

    def test_loops_and_assignment(self):
        proc = self.execute("""
            var total: Int = 0
            var i = 3
            while (i > 0) {
                val n = i
                for (j in [1,2]) total = total + n*j
                i = i - 1
            }
            for (i in []) print("empty")
            if (true) { var total = 100; total = total + 1; print(total) }
            print(total,i)
            fun find() {
                while (true) {
                    for (n in [0,1,2]) if (n > 0) return n
                }
            }
            print(find())
        """)
        self.assertEqual(proc.stdout, "101\n18 0\n1\n")

    def test_failed_assignment_preserves_value(self):
        proc = self.execute("""
            var x: Int = 7
            try { x = "no" } catch (e) { print(e.kind, x) }
            try { val x = 1; x = 2 } catch (e) { print(e.kind, x) }
            try { missing = 1 } catch (e) { print(e.kind) }
            try { for (i in [1]) i = 2 } catch (e) { print(e.kind) }
        """)
        self.assertEqual(proc.stdout, "TypeError 7\nTypeError 7\nNameError\nTypeError\n")

    def test_lexical_functions_and_lambda_results(self):
        proc = self.execute("""
            fun counter(start: Int): Function {
                var n = start
                return { step: Int -> n = n + step; n }
            }
            fun apply(f: Function, x) { val n = 900; return f(x) }
            val a = counter(0)
            val b = counter(10)
            print(apply(a,2), apply(b,4), a(1), counter(5)(3))
            fun double(x) { return x * 2 }
            print(apply(double,5), {x,y -> x+y}(3,4), { -> 42 }())
            val outer = { { y -> y+1 } }
            print(outer()(6))
        """)
        self.assertEqual(proc.stdout, "2 14 3 8\n10 7 42\n7\n")

    def test_instances_fields_and_bound_methods(self):
        proc = self.execute("""
            val prefix = "hello "
            class Cat(val name: String, age: Int) {
                fun greet(): String { return prefix + this.name }
                fun describe() { return greet() + "!" }
                fun birthday(): Cat { return Cat(name, age + 1) }
                fun change() { name = "other" }
            }
            fun visit(c: Cat) { val prefix = "bad "; return c.describe() }
            val c: Cat = Cat("Mimi",4)
            val greeting = c.greet
            print(visit(c), c.birthday().age, greeting())
            try { c.change() } catch (e) { print(e.kind, c.name) }
            try { print(c.prefix) } catch (e) { print(e.kind) }
        """)
        self.assertEqual(proc.stdout, "hello Mimi! 5 hello Mimi\nTypeError Mimi\nTypeError\n")

    def test_call_and_control_errors(self):
        for source in [
            "val f = { x -> x }; f()",
            'val f = { x: Int -> x }; f("bad")',
            "class Cat(x: String) {}; Cat(5)",
            "class Cat() {}; class Dog() {}; val c: Cat = Dog()",
            "class Cat() {}; val n: Int = Cat()",
            "class Cat() {}; val c: Cat = emptyMap()",
            "while (1) print(1)",
            'for (x in "cat") print(x)',
        ]:
            with self.subTest(source=source):
                proc = self.execute(source, 1)
                self.assertIn("TypeError", proc.stderr)
                self.assertEqual(proc.stdout, "")

    def test_source_exceptions_and_returns(self):
        proc = self.execute("""
            fun fail() {
                throw "empty bowl"
            }
            fun run(ok) {
                try { if (ok) return 7; fail() }
                catch (e) { print(e.kind,e.message,e.line); return 8 }
            }
            print(run(true), run(false))
            try { print(1/0) } catch (e) { print(e.kind,e.line) }
            try { try { fail() } catch (e) { throw e.message } }
            catch (e) { print(e.kind,e.line) }
        """)
        self.assertEqual(proc.stdout, "Exception empty bowl 2\n7 8\nTypeError 9\nException 10\n")
        uncaught = self.execute('throw "meow"', 1)
        self.assertIn("Exception: line 1: meow", uncaught.stderr)

    def test_escaped_loop_scopes_and_recipes(self):
        proc = self.execute("""
            var read = { 0 }
            var saved: Int = 0
            for (i in [1,2,3]) {
                if (i == 2) {
                    read = { i }
                    maybe n: Int = i
                    saved = n
                }
            }
            for (i in [4,5,6]) { val j = i }
            print(read(), saved.owner, saved!!, saved.confidence)
        """)
        self.assertEqual(proc.stdout, "2 null 2 0.92\n")
        self.assertIn("calls=2", proc.stderr)

    def test_iteration_cache_and_owner_identity(self):
        proc = self.execute("""
            perhaps shared = 1
            print(shared)
            for (n in [1,2,3]) { print(shared,shared); print(shared.owner) }
            print(shared.owner)
            print(shared)
        """)
        self.assertEqual(proc.stdout, "1\n1 1\nfor#1\n1 1\nfor#2\n1 1\nfor#3\nfor#3\n1\n")
        self.assertIn("calls=4", proc.stderr)

    def test_list_snapshot_and_lazy_fields(self):
        proc = self.execute("""
            maybe numbers = [2,3]
            for (n in numbers) print(n,n.confidence)
            class Box(value: Int) { fun plus(x) { return value + x } }
            maybe n = 4
            val box = Box(n)
            val add = { x -> box.plus(x) }
            val result = add(1)
            print(n.owner, result.owner)
            val snapshot = result!!
            print(snapshot,snapshot.confidence)
        """)
        self.assertEqual(proc.stdout, "2 0.92\n3 0.92\nnull null\n5 0.92\n")
        self.assertIn("calls=2", proc.stderr)

    def test_assignment_defers_uncertain_type_check(self):
        proc = self.execute("""
            var n: Int = 0
            maybe x = "no"
            n = x
            print(n.owner, x.owner)
            try { print(n) } catch (e) { print(e.kind, e.line) }
            n = 9
            print(n)
        """)
        self.assertEqual(proc.stdout, "null null\nTypeError 5\n9\n")
        self.assertIn("calls=1", proc.stderr)

    def test_confidence_gates(self):
        proc = self.execute("""
            maybe low = this
            try { while (low) print("bad") } catch (e) { print(e.kind) }
            try { for (x in [low]) print(x) } catch (e) { print(e.kind) }
            try { throw low } catch (e) { print(e.kind) }
        """)
        self.assertEqual(proc.stdout, "UncertaintyException\n" * 3)
        self.assertIn("calls=3", proc.stderr)

    def test_invalid_syntax_does_not_run(self):
        for source in [
            "class Cat(var name: String) {}", "class Cat() { print(1) }",
            "class Cat(x) {}; val c = Cat(1); c.x = 2",
            "for (x of [1]) print(x)", "try { throw 1 }",
            "val f = { x,y x+y }", "var x ?= 1",
        ]:
            with self.subTest(source=source):
                proc = self.execute('print("early")\n' + source, 1)
                self.assertIn("SyntaxError", proc.stderr)
                self.assertEqual(proc.stdout, "")
