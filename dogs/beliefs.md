# A cat can change her mind

Run [the paw-print case](../examples/rattle/priors.prr) with
`./prr examples/rattle/priors.prr --stats`. It spends zero oracle calls.
These language features work in the Rattle interpreter, the REPL and Rust
emitted by `./prr`. The Python class below hosts the compiled Rattle engine.
The original Python interpreter implements the earlier language subset.

## Two ways to revise a belief

### Ask the decision model again

```kotlin
belief heard: String = DecisionInput("Which door?", ["front", "back"], "A tap outside.")
val first = sample(heard)
revise(heard, "A tap outside. Now the back door is rattling.")
print(first, heard, history(heard).size)
```

A belief is lazy. Its first read asks the active decision route once. A second
read finds the same answer, even in a different function. `sample(heard)`
freezes that reading. An unannotated alias such as `val other = heard` still
refers to the belief. Pass the belief itself to `revise` and `history`.

`revise(heard, context)` asks the original question with the original options
and **replaces the entire context**. Include earlier observations if they still
matter. The route and temperature are selected at the time of the request.
The new answer can change the choice and raise or lower confidence. The new
context's own uncertainty still applies. The old guess stays in history.
Revising an unread model belief first initializes it, so that operation takes
two calls. A failed request adds no reading. Budget already spent stays spent.

Model confidence and optional option scores are separate claims. Scores need
not sum to one. The runtime never treats them as likelihoods automatically.

### Give the cat a probability model

```kotlin
belief cause: String = prior(["wind", "cat"], [0.8, 0.2])
revise(cause, [0.01, 0.99])
print(cause, cause.confidence, cause.decision.scores)
```

The two likelihoods mean “how likely are muddy paw prints if it was the
wind?” and “how likely are they if it was a cat?” Multiply each current
probability by its likelihood and divide by the sum of those products.
The cat gets `0.2 × 0.99 / (0.8 × 0.01 + 0.2 × 0.99)`, about **96.12%**.

* Supply at least two distinct hypotheses. Each must fit the declared type.
  Supply one probability per hypothesis, each in [0, 1], summing to one
  within 1e-12. The initial prior is the first history entry.
* A revision takes one likelihood in [0, 1] per hypothesis in the same order.
  They need not sum to one. Use the likelihood of the new observation given
  what you have already seen. Repeating an observation counts it again.
* The most probable hypothesis wins. Ties go to the first in declaration
  order. Its probability becomes `.confidence`. The full distribution is
  `.decision.scores`, with `.decision.kind` equal to `"bayes"`. Internally,
  positive weights stay in log space even when a displayed probability
  rounds to zero. A true zero prior stays zero.
* `BayesianUpdateException` means the prior or likelihood vector is malformed,
  its input is uncertain, or the observation has zero probability under
  every hypothesis that still has positive weight. A mismatch with the
  declared type is a `TypeError`. Failed revisions leave the current reading
  and history intact. Catch the exception and reconsider the model.

Both forms return the new snapshot from `revise`. Use `history(cause)[0].value`
for the first choice, `history(cause).last().confidence` for the latest score
and `history(cause)[i].decision.input` for the evidence used at that step.
The history as a whole carries the minimum confidence. Individual entries
retain their original evidence. Neither kind of belief supplies `.because`.

## Who knows what?

A belief belongs to a declaration site and the current perspective. A function
called twice at the same site sees the same belief. Two declarations with the
same name in different scopes have separate histories. A perspective starts
with the initializer on its first read, even if another cat has already revised
that belief. Use `perspective()` to inspect the active name. The default is
the empty string. A named block requires a nonblank string.

```kotlin
belief who: String = prior(["cat", "dog"], [0.9, 0.1])
belief why: String = prior(["hunger", "science"], [0.55, 0.45])
with perspective("Miso") {
    val report = recordOf("suspect" to who, "motive" to why)
    print(report.suspect!!)                         // cat
    with confidence(0.55) { print(report.motive!!) } // hunger
    print(report.confidence)                        // 0.55
}
```

`recordOf` takes distinct deterministic string keys and snapshots every field
once. Dot access and string indexing recover that field's evidence. Use
brackets for keys that overlap metadata names. Reading the entire record
uses the minimum confidence, as does ordinary `mapOf` even after indexing.
An uncertain lookup key also contributes its evidence.

`with confidence(t)` sets the acceptance threshold in [0, 1] for `!!`, conditions,
loop inputs and thrown values. It leaves the score and the project's `?=`
escalation policy alone. Both kinds of block restore the outer setting on
exit, return or failure. Async workers inherit the settings and can use
frozen snapshots. They cannot read or revise live beliefs.

Perspective names separate memory within a trusted program. Code can switch
perspectives, share a snapshot, or send data to a provider. The host decides
which observations a character receives. Adapters also receive the expanded
program source. Keep private state out of source literals.

## Host a program from Python

Build with `make rattle`. This example uses the offline decision oracle.
It picks the first option, which makes the call counts easy to check.

```python
import json
from purrhaps import RattleSession

source = """
belief door: String = DecisionInput("Which door?", ["front", "back"], input().heard)
if (input().changed) { revise(door, input().heard) }
emit(door)
print(perspective(), history(door).size)
"""

with RattleSession(source, max_calls=2) as cats:
    first = cats.turn({"heard": "A tap.", "changed": False}, perspective="Miso")
    assert first["calls"] == 1
    saved = json.loads(json.dumps(cats.checkpoint()))

with RattleSession(source, max_calls=2, checkpoint=saved) as cats:
    next_turn = cats.turn({"heard": "A tap at the back.", "changed": True}, perspective="Miso")
    assert next_turn["prints"] == ["Miso 2"]
    assert next_turn["calls"] == 2
    print(next_turn["outputs"][0]["decision"])
```

* Pass `project=directory` or a manifest path to use configured routes, budget
  and timeout. Omitting `source` loads the project's entry file. There is no
  implicit project discovery. You can also pass `decision_oracle=` and
  `oracle=` objects implementing `ask(request) -> Answer` for the two default
  routes. `seed`, `max_calls` and `timeout` are optional.
* One context manager owns one process. Submit turns sequentially. Each turn
  starts the program with fresh locals and `perhaps` caches. Beliefs, random
  streams and the shared call budget persist. `input()` returns the supplied
  JSON value. Use finite numbers and signed 64-bit integers.
* `emit(x)` takes one sample without requiring `!!`. Each item in `outputs`
  contains `value`, `confidence`, `decision` and `citations`. A nonempty
  `recordOf` also supplies `fields` with per-field envelopes. `prints` holds
  ordinary printed lines. `calls` is cumulative. In a standalone run,
  `input()` is null and `emit` prints one JSON envelope per line.
* An uncaught program error raises `purrhaps.TurnError` with `kind`,
  `message`, `line` and `calls`. The turn loses its outputs and belief
  changes. External calls cannot be undone. The next turn can continue.
  Catch `purrhaps.BayesianUpdateException`, a subclass of `TurnError`, to
  handle invalid updates separately from provider failures.
* `checkpoint()` returns a JSON journal of turn inputs, perspectives, external
  replies and fingerprints for checking the program, requests and results.
  **Keep it private.** It contains the history of every perspective.
  Reopen it with the same program, imports and engine settings. Restore
  re-executes the saved turns, including failed ones, using recorded replies
  only. A mismatch stops restoration. A new turn can contact the configured
  provider again. Journal size and replay time grow with the session.
