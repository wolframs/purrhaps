# Rattle-cats 🐈‍⬛

## The case of the missing tuna

Open a terminal in the extracted folder on x86-64 Linux. The entire Rattle
interpreter and the mystery are in one executable. It runs offline with
simulated answers. No installation, credentials or model downloads needed.

```sh
./rattle-cats
./rattle-cats --repl
```

In the REPL, the evidence is still on the table. Enter one line at a time.

```kotlin
print(tins, tins, tins)
print(ledger, ledger, ledger)
clue.because
matchAlias("dog")
await(first)
alibi!!
```

Miso's `maybe` samples again on every read. Tofu's `perhaps` remembers
one answer per scope. The last line asks the detective to swear to a
statement with only 0.26 confidence. The error is part of the demo.
Try `alibi.confidence` afterward, then `:quit`.

## Change the story

```sh
./rattle-cats --seed 23 --stats
./rattle-cats --types
./rattle-cats --source > my-case.prr
./rattle-cats my-case.prr --seed 7
./rattle-cats examples/supper.prr
```

The embedded case uses seed 7. Files and stdin (`-`) default to seed 0.
The tiny offline oracle recognizes a handful of synonyms and numbers.
You can edit any of the included examples and run them as files.
