"""Beliefs, dynamic scopes and restartable hosting, with no external providers."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from purrhaps import Answer, BayesianUpdateException, RattleSession, TurnError
from purrhaps.rattle import binary
from purrhaps.syntax import PurrhapsError

try:
    ENGINE = binary()
except PurrhapsError:
    ENGINE = None


class Listener:
    def __init__(self):
        self.requests = []

    def ask(self, request):
        self.requests.append(request)
        context = request["input"]["context"]
        return Answer(context["heard"], context["confidence"], scores=[0.99, 0.01])


LISTEN = """
belief answer: Bool = DecisionInput("Was that a meow?", [true, false], input())
if (input().revise) { revise(answer, input()) }
emit(answer)
emit(history(answer))
print(perspective(), history(answer).size)
"""


@unittest.skipUnless(ENGINE, "run make rattle first")
class BeliefTests(unittest.TestCase):
    def test_decision_revision_perspectives_and_restore(self):
        listener = Listener()
        first = dict(heard=True, confidence=0.55, revise=False)
        second = dict(heard=False, confidence=0.98, revise=True)
        with RattleSession(LISTEN, decision_oracle=listener) as session:
            a = session.turn(first, perspective="Soot")
            self.assertEqual(a["prints"], ["Soot 1"])
            self.assertEqual(a["calls"], 1)
            self.assertEqual(a["outputs"][0]["confidence"], 0.55)
            self.assertEqual(session.turn(first, perspective="Soot"), a)
            b = session.turn(second, perspective="Soot")
            self.assertEqual(b["prints"], ["Soot 2"])
            self.assertIs(b["outputs"][0]["value"], False)
            self.assertEqual(b["outputs"][0]["confidence"], 0.98)
            history = b["outputs"][1]
            self.assertEqual(history["confidence"], 0.55)
            self.assertEqual(history["value"], [a["outputs"][0], b["outputs"][0]])
            c = session.turn(first, perspective="Moth")
            self.assertEqual(c["prints"], ["Moth 1"])
            self.assertIs(c["outputs"][0]["value"], True)
            self.assertEqual(c["calls"], 3)
            checkpoint = json.loads(json.dumps(session.checkpoint()))
        self.assertEqual([r["input"]["context"] for r in listener.requests], [first, second, first])
        self.assertNotIn(LISTEN, str(checkpoint))
        with RattleSession(LISTEN, decision_oracle=listener, checkpoint=checkpoint) as restored:
            self.assertEqual(restored.turn(first, perspective="Soot")["outputs"], b["outputs"])
            self.assertEqual(restored.turn(first, perspective="Moth"), c)
            self.assertEqual(len(listener.requests), 3)
            self.assertEqual(restored.turn(second, perspective="Moth")["calls"], 4)
        self.assertEqual(len(listener.requests), 4)

    def test_bad_checkpoint_never_falls_through_to_adapter(self):
        listener = Listener()
        with RattleSession(LISTEN, decision_oracle=listener) as session:
            session.turn(dict(heard=False, confidence=0.4, revise=False))
            checkpoint = session.checkpoint()
        for change in ("source", "missing", "extra", "modified", "request", "null"):
            bad = deepcopy(checkpoint)
            record = bad["turns"][0]
            if change == "missing":
                record["answers"].clear()
            if change == "extra":
                record["answers"] *= 2
            if change == "modified":
                record["answers"][0]["reply"]["confidence"] = 0.95
            if change == "request":
                record["turn"]["input"]["heard"] = True
            if change == "null":
                record["answers"] = None
            source = LISTEN + ("\n// changed" if change == "source" else "")
            with self.subTest(change=change), self.assertRaises(PurrhapsError):
                RattleSession(source, decision_oracle=listener, checkpoint=bad)
        self.assertEqual(len(listener.requests), 1)

    def test_failing_turn_rolls_back_beliefs_but_spends_budget(self):
        listener = Listener()
        source = LISTEN + 'if (input().fail) throw "scrap that"'
        payload = dict(heard=True, confidence=0.9, revise=False, fail=False)
        with RattleSession(source, decision_oracle=listener, max_calls=2) as session:
            a = session.turn(payload)
            with self.assertRaises(TurnError) as fault:
                session.turn(dict(payload, heard=False, revise=True, fail=True))
            self.assertEqual((fault.exception.kind, fault.exception.calls), ("Exception", 2))
            checkpoint = session.checkpoint()
        with RattleSession(source, decision_oracle=listener, max_calls=2, checkpoint=checkpoint) as session:
            self.assertEqual(session.turn(payload), dict(a, calls=2))
            with self.assertRaisesRegex(TurnError, "budget exhausted"):
                session.turn(dict(payload, revise=True))
            self.assertEqual(session.turn(payload), dict(a, calls=2))
        self.assertEqual(len(listener.requests), 2)

    def test_revision_requires_a_valid_decision(self):
        listener = Listener()
        with RattleSession(LISTEN, decision_oracle=listener) as session:
            payload = dict(heard=False, confidence=0.6, revise=False)
            a = session.turn(payload)
            with self.assertRaisesRegex(TurnError, "OracleError"):
                session.turn(dict(payload, heard=1, revise=True))
            self.assertEqual(session.turn(payload), dict(a, calls=2))

    def test_impossible_and_malformed_updates_do_not_change_belief(self):
        source = """
belief cause: String = prior(["dog", "cat", "wind"], [0.75, 0.25, 0.0])
try { revise(cause, input()) } catch (e) { print(e.kind) }
emit(cause)
emit(history(cause))
"""
        with RattleSession(source) as s:
            for bad in ([0, 0, 1], [1, 0], [1, -0.1, 0], [0, 1.01, 0], [True, 1, 0], "no"):
                result = s.turn(bad)
                self.assertEqual(result["prints"], ["BayesianUpdateException"])
                self.assertEqual(result["outputs"][0]["decision"]["scores"], [0.75, 0.25, 0])
                self.assertEqual(len(result["outputs"][1]["value"]), 1)
            result = s.turn([0.1, 0.9, 1])
            answer = result["outputs"][0]
            self.assertEqual(answer["value"], "cat")
            self.assertAlmostEqual(answer["confidence"], 0.75)
            self.assertEqual(answer["decision"]["kind"], "bayes")
            self.assertEqual(result["calls"], 0)

    def test_host_can_catch_impossible_observations_by_name(self):
        source = """
belief cause: String = prior(["wind","cat"], [0.8,0.2])
if (input().update) { revise(cause, input().likelihoods) }
emit(history(cause))
"""
        with RattleSession(source) as s:
            good = s.turn(dict(update=True, likelihoods=[0.01, 0.99]))
            with self.assertRaises(BayesianUpdateException) as error:
                s.turn(dict(update=True, likelihoods=[0, 0]))
            self.assertIsInstance(error.exception, TurnError)
            self.assertEqual(error.exception.kind, "BayesianUpdateException")
            self.assertEqual(error.exception.calls, 0)
            self.assertEqual(s.turn(dict(update=False)), good)

    def test_bayesian_validation_ties_and_tiny_likelihoods(self):
        source = """
belief b: String = prior(input().options, input().weights)
emit(b)
"""
        with RattleSession(source) as s:
            for options, weights in [(["a", "a"], [0.3, 0.7]), (["a", "b"], [0.3, 0.6]),
                                     (["a", "b"], [1.1, -0.1]), (["a", "b"], [1]),
                                     (["a", "b", "c"], [0.5, 0.5]), (["a", "b"], [True, 0])]:
                with self.assertRaisesRegex(TurnError, "BayesianUpdateException"):
                    s.turn(dict(options=options, weights=weights))
            with self.assertRaisesRegex(TurnError, "TypeError"):
                s.turn(dict(options=["a", 1], weights=[0.9, 0.1]))
            result = s.turn(dict(options=["a", "b"], weights=[0.5, 0.5]))
            self.assertEqual(result["outputs"][0]["value"], "a")
        with RattleSession('belief b: Bool = prior([true,false], [0.5,0.5])\nemit(revise(b,input()))') as s:
            s.turn([1e-250, 1])
            s.turn([1e-250, 1])
            s.turn([1, 1e-250])
            result = s.turn([1, 1e-250])
            self.assertAlmostEqual(result["outputs"][0]["confidence"], 0.5)

    def test_snapshot_fields_and_history_have_their_own_evidence(self):
        source = """
belief sound: String = prior(["cat","dog"], [0.9,0.1])
belief place: String = prior(["attic","roof"], [0.55,0.45])
val report = recordOf("sound" to sound, "place" to place)
val plain = mapOf("sound" to sample(sound), "place" to sample(place))
fun relocate(b: String) { revise(b, [0,1]) }
val alias = place
relocate(alias)
with confidence(0.5) {
    for (item in history(alias)) { print(item.value, item.confidence) }
}
print(report.sound!!, report["sound"]!!, report.place, place!!)
print(plain.sound.confidence, report.confidence, report.sound.confidence)
print(history(place)[0].confidence, history(place).last().confidence)
print(history(place).first().decision.selected, history(place).get(1).decision.selected)
try { print(history(place)!!) } catch (e) { print(e.kind) }
try { print(place.because) } catch (e) { print(e.kind) }
try { revise(report.place, [1,1]) } catch (e) { print(e.kind) }
emit(report)
"""
        with RattleSession(source) as s:
            result = s.turn()
            self.assertEqual(result["prints"], ["attic 0.55", "roof 1.0", "cat cat attic roof", "0.55 0.55 0.9", "0.55 1.0",
                                                "attic roof", "UncertaintyException",
                                                "ExplainabilityError", "TypeError"])
            fields = result["outputs"][0]["fields"]
            self.assertEqual(fields["sound"]["confidence"], 0.9)
            self.assertEqual(fields["place"]["decision"]["selected"], "attic")

    def test_dynamic_scopes_restore_on_early_return_throw_and_async(self):
        source = """
belief cat: Bool = prior([true,false], [0.7997,0.2003])
fun peek() {
    with perspective("Finch") {
        with confidence(0.7) {
            val frozen = sample(cat)
            print(await(async(frozen!!)), await(async(perspective())))
            return cat!!
        }
    }
}
print(peek(), perspective())
try {
    with confidence(0.7) {
        with perspective("Other") { throw "oops" }
    }
} catch (e) { print(e.kind, perspective()) }
try { if (cat) print("never") } catch (e) { print(e.kind,e.message) }
try { with confidence(1.1) { print("never") } } catch (e) { print(e.kind) }
try { with perspective("") { print("never") } } catch (e) { print(e.kind) }
"""
        with RattleSession(source) as s:
            self.assertEqual(s.turn(perspective="Birch")["prints"], [
                "true Finch", "true Birch", "Exception Birch",
                "UncertaintyException confidence 0.7997 is below 0.8", "TypeError", "TypeError",
            ])

    def test_malformed_input_does_not_close_or_advance_session(self):
        with RattleSession("emit(input())") as session:
            for bad in ([2**63], float("nan"), {1: "cat"}, ("kitten",)):
                with self.assertRaises(ValueError):
                    session.turn(bad)
            self.assertEqual(session.checkpoint()["turns"], [])
            self.assertEqual(session.turn(-(2**63))["outputs"][0]["value"], -(2**63))
        session.close()
        with self.assertRaisesRegex(PurrhapsError, "closed"):
            session.turn()
        with self.assertRaisesRegex(PurrhapsError, "SyntaxError"):
            RattleSession("belief broken =")

    def test_demo_rng_budget_and_fresh_perhaps_cache_survive_replay(self):
        source = 'perhaps n: Int = "answer to everything"\nprint(n,n)\nemit(n)'
        with RattleSession(source, seed=7) as original:
            first = original.turn()
            self.assertEqual(first["calls"], 1)
            saved = original.checkpoint()
            next_turn = original.turn()
            self.assertEqual(next_turn["calls"], 2)
        with RattleSession(source, seed=7, checkpoint=saved) as restored:
            self.assertEqual(restored.turn(), next_turn)

    def test_project_entry_imports_and_independent_local_turns(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "purrhaps.toml").write_text(
                (Path(__file__).resolve().parents[1] / "examples/projects/routing/purrhaps.toml").read_text())
            (root / "main.prr").write_text('import "helpers.prr"\nprint(name())\nemit(input())')
            helper = root / "helpers.prr"
            helper.write_text('fun name() { return "tabby" }')
            with RattleSession(project=root) as s:
                payload = {"box": ["🐈", 4, None, False]}
                self.assertEqual(s.turn(payload)["outputs"][0]["value"], payload)
                payload["box"].clear()
                self.assertEqual(s.turn()["prints"], ["tabby"])
                saved = s.checkpoint()
                self.assertEqual(saved["turns"][0]["turn"]["input"]["box"][0], "🐈")
            helper.write_text('fun name() { return "tiger" }')
            with self.assertRaisesRegex(PurrhapsError, "incompatible"):
                RattleSession(project=root, checkpoint=saved)

    def test_repl_keeps_separate_declaration_sites(self):
        source = """belief b: Bool = prior([true,false], [0.9,0.1])
revise(b,[0,1])
belief c: Bool = prior([true,false], [0.9,0.1])
recordOf("old" to b,"new" to c).new!!
b!!
:quit
"""
        run = subprocess.run([ENGINE, "--repl"], text=True, input=source, capture_output=True, timeout=10)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stderr, "")
        self.assertEqual(run.stdout.splitlines(), ["false", "true", "false"])
