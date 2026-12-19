# Purrhaps language contract

## Grammar and evaluation

Statements are separated by a newline or semicolon. Blocks use braces; comments
start with `//`. Strings are double-quoted with JSON escapes and support Unicode.
Expressions and function signatures currently occupy a single logical line;
blocks can contain multiple lines. Primitive types are `Int`, `Float`, `String`,
`Bool`, `Unit`, `Any`, and `Json`; `Long`, `Double`, and `Boolean` are aliases.
Recursive `List<T>`, `Map<String,T>`, `Pair<A,B>`, and nullable `T?` annotations and
validated model records are described in the [library reference](standard-library.md).
An omitted type means no type restriction. Booleans are not integers. Types are
checked at runtime when a concrete value is available. `Human` requires exactly
one String field, `lastMessage`. Model record annotations also validate their
complete nested structure.

Precedence, tightest first: calls/fields/indexing/`!!`; unary `-`/`!`; `* / %`; `+ -`;
`< <= > >= to`; `== != ~= ?!=`; `&&`; `||`. Binary operators associate left.
Arithmetic accepts numbers; `+` also concatenates two strings. `/` uses floating
point division. There is no implicit string/number coercion in arithmetic.
Both Boolean operands are evaluated; `&&` and `||` do not short-circuit.

Name lookup is lexical. Declarations may shadow names in outer scopes.
Redeclaration in the same scope is an error. Function declarations capture
their lexical environment. Calls create a fresh scope and check arity. `return`
exits a function. Falling off its end returns `null`. Intrinsic and library names
are reserved call targets.

## Rattle language extensions

The following features work in the Rattle interpreter and in the native Rust it
emits. The Python reference frontend implements the earlier language subset.
See [supper.prr](../examples/rattle/supper.prr) for a runnable example.

### Beliefs and turns

A `belief` starts with a bounded `DecisionInput` or an explicit `prior`.
`revise` appends one successful reading and `history` returns the readings in
order. `with perspective(name)` selects whose history is active. Each
`recordOf` field keeps its own evidence. See [beliefs and sessions](beliefs.md)
for the full rules, including `input()`, `emit(value)` and checkpoint replay.

### Imports

Write `import "lib/cat.prr"` on its own top-level line. Paths are relative to
the importing file, or to the current directory for stdin and the REPL.
The loader expands each canonical file once, in source order. The program and
its imports share a namespace. A duplicate import contributes a blank line.
Missing files, cycles and excessive depth fail before execution. Emitted
programs contain the expanded code and run without the imported files.

Line numbers for evaluation and citations refer to the expanded program.
An external oracle receives this source, including imported code. In a REPL
it receives all successfully parsed submissions through the current one.

### Variables, loops and calls

- `var n: Int = 0` allows `n = n + 1`. Assignment changes the nearest binding
  and preserves any annotation. Other declarations, parameters, fields and
  iteration variables are immutable. An unannotated `var` can change type
  at runtime. The optional inference pass flags incompatible assignments.
- `while (test) { ... }` checks a Boolean with the same confidence gate as
  `if`. `for (x in items) { ... }` collapses a list once. Each element
  inherits the snapshot's evidence. Each iteration gets a fresh body scope,
  including a fresh reading scope for `perhaps`. A `return` inside a loop
  exits the enclosing function.
- Functions are values. `val inc = { x: Int -> x + 1 }` captures lexical
  bindings including later assignments. A lambda returns its final expression
  implicitly. `{ -> 42 }` and `{ 42 }` both take zero arguments.
- `class Cat(val name: String) { fun greet() { return "hi " + this.name } }`
  declares a constructor. Call `Cat("Miso")` to create an instance. Fields
  allow an optional `val` prefix. Class bodies contain methods. Reading
  `cat.greet` produces a bound function that keeps its receiver.
- Instance, function and task values can cross function boundaries. Use a
  class name, `Function` or `Task` for a runtime annotation. Use JSON data
  for collections, oracle requests and printed output.

### Exceptions and tasks

`throw expression` collapses the expression and raises an `Exception` with
its displayed value as the message. `try { ... } catch (e) { ... }` handles
runtime faults including failed confidence gates. The handler can read
`e.kind`, `e.message` and `e.line`. A return crosses the handler normally.
Earlier assignments, output and consumed oracle calls remain in effect.
Syntax, import and static diagnostics happen before execution.

`async(expr)` immediately starts a thread with an isolated copy of lexical
bindings. Functions and methods run against that copy. Only a concrete data
sample can be returned. Printing, nested workers, reading a captured task
or lazy value, and forcing a new recipe are unavailable in the worker.
Freeze uncertain input first with `sample(x)` or `x!!`. The worker preserves
the sample's evidence through ordinary operations. `await(task)` joins on
first use and remembers either the result or the fault. Unawaited work can
end when the process exits.

### Static inference and interactive input

`--types` checks the parsed program without running it. It infers local
bindings, list elements, record fields, function results and task results,
then prints top-level types. In `Function<A,B,R>`, the last type is the
result. `Task<R>` describes what `await` returns. These inferred signatures
are display forms. Runtime `Function` and `Task` annotations take no type
arguments. Inference is conservative and follows declaration order.
Unannotated oracle answers, untyped parameters and mixed collections
can leave types as `Any`. This pass does not predict confidence, effects
or the validity of every possible runtime value.

`--repl` appends new code to a single live module. Enter a complete
statement, an expression or a multiline block. A bare data expression
forces and displays a sample. Declarations remain lazy where appropriate.
The session preserves scopes, cached answers and its oracle budget across
errors. Use `:help`, `:cancel`, `:quit` or `:q`.

## Values and recipes

A definite value holds data, confidence, source citations, and origin metadata.
Generative samples retain rationales; decision samples retain choice evidence.
Literals have confidence 1 and their source line as provenance, but no `.because`. An uncertain value holds a
recipe. Constructing a recipe does not call an oracle. Forcing it returns a
concrete sample. This internal materialization does not change the recipe into a
definite source-level value; `!!` creates an accepted snapshot, while `sample(x)`
creates a snapshot without requiring confidence.

A `maybe` initializer is evaluated in its declaration environment on every forced
read. Its resulting input is sent to the oracle, with its type annotation and
source location. If that input was itself uncertain, it is sampled first; the
outer answer cannot increase its confidence. `val` preserves a recipe's
uncertainty. Arithmetic and ordinary field access defer computation if any
operand is uncertain. Collections and library calls use the same whole-value
lifting: even `xs.size` or `xs[1]` samples every lazy constructor operand. Operands
are sampled left to right. For an expression with
multiple explicit collapses, those collapses execute while constructing the
expression, before remaining lazy operands are forced.

A `definitely` initializer is also lazy and resampled per forced read. A
`DecisionInput` invokes the decision route with a finite option set; an already
decision-backed expression is reused, with its result annotation checked, without
an extra decision call. A request containing prior decision evidence in its
context still requires a fresh selection. Other initializers fail. `?!=` asks
whether its two operands are meaningfully different, with options `[false,true]`.

`maybe x: T ?= DecisionInput(...)` creates a decision-first escalation recipe.
Only `maybe` supports this assignment form. It tries a generative route if the
decision's effective confidence is below the project threshold, then applies
the configured error or random terminal policy. See [escalation](escalation.md)
for routing, evidence and the distinction between acceptance and sampling.

The `perhaps` cache belongs to the declaration but is keyed by **reading scope
identity**. A function invocation, chosen branch, or temperature block creates a
fresh scope; the module is also a scope. Cache hits still transfer ownership.
Failure does not populate the cache. Returning to an earlier scope reuses that
scope's sample. Temperature changes do not invalidate existing cached samples.
An uncertain value returned from a function is consumed in the caller's reading
scope; its lexical bindings remain captured.

`with model("route") { ... }` selects a configured route for its lane during
forced reads in the block; it requires a [project manifest](projects.md). It
creates a reading scope and restores the previous route after normal completion,
errors, and function returns. Lazy values escaping the block use the route active
when later sampled; collapse inside the block to retain that result. The other
lane is unaffected. Profile temperature defaults yield to an explicit temperature
block, except on transports that cannot honor temperature (which reject it).

An initializer is lazy, so `maybe x = x` is recursive. It eventually fails with a
language recursion diagnostic. This interpreter does not attempt cycle inference.

## Collapse and provenance

`!!` requires confidence at least 0.8 by default, except for an explicitly
authorized random terminal result from escalation. It preserves the sample's score
and provenance after collapse. In Rattle and its native Rust output,
`with confidence(t)` changes the gate for the dynamic extent of a block.
The reference Python embedding API can set another threshold.
Deterministic calculations inherit the minimum input confidence. Nested oracle
reads and oracle equivalence use the minimum of input and answer confidence.
This is a conservative propagation rule, not a statistical independence model.
Random terminal results keep confidence zero and carry a separate permission
to pass the gate. Combining them with an unrelated low-confidence operand does
not give that operand permission. Historical attempts do not inherit this bypass.

`.because`, `.confidence`, `.citations`, `.decision`, and `.resolution` each inspect a fresh sample
unless the receiver is definite or cached. Their results are definite metadata.
`.because` requires generative origin without decision origin; plain deterministic
values and anything derived from decision evidence raise `ExplainabilityError`.
The restriction follows samples through copies, operations and function boundaries,
not variable spelling. `.decision` retains decision provenance so using its fields
as fresh model input cannot manufacture an explanation. Other metadata describes
the sample rather than claiming to explain its value. To get
coherent fields for one sample, use `val snapshot = sample(x)` (no confidence gate)
or `val snapshot = x!!` (accepted snapshot) and inspect the snapshot,
or inspect a `perhaps` repeatedly within one scope. Arithmetic combines input
rationales and deduplicates citations; equivalence uses its judgment rationale
and retains input citations. Derived values carrying several decisions currently
retain one trace, not a complete evidence graph. Inspect separate collapsed
decisions when their individual option sets or scores matter.
Escalation's `.resolution` records the attempts and final selection strategy.
The history is decision-tainted even when the final LLM answer has its own
generative explanation. Reading historical decision data through this record
cannot manufacture `.because`.

`if` is a deliberate implicit-collapse boundary to support the original
`if (mood ~= "sunny")` syntax. A low-confidence condition throws; neither branch
runs. A branch must receive a Boolean, never a truthy string or number. This does
not implement control-flow information tracking: a literal returned from a chosen
branch is still a definite literal.

Ownership is the last scope to force a recipe, including metadata reads. Reads
of derived values also transfer ownership of the source recipes they consume.
`.owner` itself is non-forcing and returns a scope label (`module`, `visit#2`,
etc.), `null` before the first read, or `certain` for definite values. Failed
attempted reads still transfer ownership. Ownership does not revoke access.

## Oracle checks

Oracle results must be finite JSON data and have a finite numeric confidence in
[0, 1]. Generative results require a nonempty rationale, integer citations, and
string caveats. Decision results need no rationale; any supplied rationale is discarded
before rationale-specific checks or diagnostics, along with provider-supplied
citations and caveats; input provenance is retained. A decision must strictly match a
supplied option, recursively distinguishing Booleans, integers and floats. Optional
scores must align with options and be finite numbers in [0,1]; normalization is
not required. Provider scores and confidence have no calibration guarantee. Typed results
are checked without coercion by the interpreter. Citation validation checks that
each line exists, not that it supports the conclusion. Structured citations and
simple prose mentions of `line N` are checked.

Caveats are counted as the larger of the structured caveat count and the count of
these case-insensitive whole words in the rationale: `perhaps`, `maybe`,
`possibly`, `probably`, `however`, `although`, `uncertain`. More than three fails.
This is intentionally a specified lexical heuristic, not general natural-language
understanding. Derived rationales can concatenate several already validated
answers; the hedge limit applies to each oracle answer, not that concatenation.

An oracle-call budget bounds model calls, not arbitrary CPU usage. The interpreter
is not a process sandbox. An external oracle command is operator-selected code.
Use a fresh Python `Interpreter` instance for each independent source program.
Use the Rattle REPL for interactive execution.
