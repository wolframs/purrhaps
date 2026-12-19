# Rattle-cats 🐈‍⬛

The cat is uncertain. Its call budget is quite firm.

## Build from a checkout

Use x86-64 Linux with AVX2, Bash, GNU coreutils, Make, Git, flock,
curl, GCC, rustup and network access. The [upstream bootstrap](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle)
calls for 32 GiB of RAM and estimates four to six hours on 12 cores.
Allow extra space for the source checkout, compiler intermediates and Bazel cache.
Use trusted code and local caches. Rattle is a research preview with
[known limitations](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/THREAT_MODEL.md).

```sh
make rattle
build/purrhaps examples/hello.prr --stats
echo 'print(hi(), "kitty" ~= "cat")' | build/purrhaps -
./prr examples/rattle_cats.prr --stats
make check
make test-rattle
```

`make bootstrap` fetches the pinned upstream checkout under `build/upstream`,
checks the Bazel 9.3.1 download against a pinned digest, installs upstream's
nightly toolchain and musl target through rustup, and runs its bootstrap.
It reuses the completed compiler on subsequent runs. Run only one bootstrap
per checkout. To reuse an existing build of that revision, link its repository
root at `build/upstream` before the first run.

`make rattle` also builds the Bazel target in [rattle](../rattle) and installs
the resulting executable at `build/purrhaps`. The interpreter uses Rattle's
Rust dialect for checked arithmetic and indexing. The [policy module](../rattle/src/policy.rt)
uses plain Rattle with contracts on budget reservation, explanation eligibility
and acceptance of an escalation attempt. Those contracts do not establish that
a model's answer is correct, that its confidence is calibrated, or that the
whole interpreter implements the [language specification](language.md).
The tests compare shared syntax with the independent Python implementation
and exercise [Rattle extensions](language.md#rattle-language-extensions)
in the interpreter and generated Rust.
The emitter test requires Cargo with the [native dependencies](rust.md) cached.

## Pick an entry point

| Command | What it runs |
| --- | --- |
| `build/purrhaps file.prr` | Standalone offline Rattle engine. Takes a file or stdin, `--check`, `--types`, `--stats`, `--seed` and `--max-calls`. Use `--rust-source` to print the generated Rust. Ignores manifests. |
| `./prr file.prr` | Rattle engine with project discovery, adapters and Cargo packaging. Requires Python 3.11+. |
| `build/purrhaps --repl` or `./prr --repl` | Interactive offline session or hosted session with project and adapter options. |
| `python3 -m purrhaps file.prr` | Reference Python interpreter and emitter. Also available as `purrhaps` after pip installation. |

The installed `prr` script looks for the binary in the checkout, then for
`purrhaps-rattle` on PATH. Set `PURRHAPS_RATTLE` to an explicit executable
path to override both. A Python package install alone does not build Rattle.

```sh
./prr --project examples/projects/routing --check
./prr --project examples/projects/escalation --seed 7 --stats
./prr examples/hello.prr --emit-rust build/compiled-cat
cargo run --manifest-path build/compiled-cat/Cargo.toml -- --stats
```

Rattle parses, evaluates and emits Rust. It owns the lexical environments,
lazy recipes, per-reader caches, evidence, budget, demo oracles, route selection
and escalation. The Python host reads TOML, handles external processes and
HTTP through the [existing adapters](oracles.md), and packages the emitted
Rust with the existing Cargo runtime. The host exchanges compact JSON lines
with the engine over private pipes. Printed text is a separate event and cannot
be interpreted as a model request. The host adds source text, validates replies
and discards decision rationales before returning data. No external provider
runs during parsing or emission.

Use [RattleSession](beliefs.md#host-a-program-from-python) to host repeated turns
from Python. The engine parses once and retains beliefs, call counts and random
streams. The host can replay a saved journal without invoking external providers.

## Behavioral details

* Rattle uses the native signed 64-bit integer range and demo generator.
  A nonzero-temperature demo may disagree with Python. Random terminal choices
  use a separate SplitMix64 stream in all three engines.
* `--check` resolves imports and parses only. `--types` also infers types
  without execution. An annotation on a deferred value is checked when
  the recipe is forced.
* The evaluator bounds recursive calls and expression depth. Very deeply
  nested programs can fail sooner than in Python. These limits and the
  oracle budget do not sandbox a program or an operator-selected command.
* Use `make test` for the whole suite. Without a Rattle executable the Rattle
  tests skip. `make test-rattle` builds it first.
