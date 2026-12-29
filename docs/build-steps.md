# Build steps

For an agent building the project unattended, in this order. [PLAN.md](../PLAN.md) says what and why, and
[AGENTS.md](../AGENTS.md) holds the rules. This file adds the order, what is already decided, and when to stop.

## Progress

Update this table in each step's pull request. It is how a new session finds its place.

| Step | Status | Pull request |
|---|---|---|
| 1. Naming checker | In review | [2](https://github.com/release-art/brongersmai/pull/2) |
| 2. Formatter | In review | [3](https://github.com/release-art/brongersmai/pull/3) |
| 3. Functions (Phase 1) | In review | [4](https://github.com/release-art/brongersmai/pull/4) |
| 4. Python objects (Phase 2) | In review | [5](https://github.com/release-art/brongersmai/pull/5) |
| 5. Classes (Phase 3) | In review | [6](https://github.com/release-art/brongersmai/pull/6) |
| 6. Distribution (Phase 4) | In review | [7](https://github.com/release-art/brongersmai/pull/7) |

Phase 5 is on demand and isn't part of this run. After step 6, report and stop.

## How each step runs

1. **Branch** `step-N-<name>` from the previous step's branch, or from `main` if that has been merged.
2. **Build** in small commits. Run lint and the related tests as you go.
3. **Pass every gate:** `pdm run lint` and `pdm run test` in full, on Python 3.11 and 3.15, with the step's
   *Done when* shown by a test or a command whose output you have read.
4. **Review:** `/ponytail-review`, then `/code-review`, on the step's diff. Fix what they find and repeat 3.
5. **Update** PLAN.md where reality differed, the changelog, and the table above.
6. **Open a pull request** against the branch you started from, and get CI green on Linux. A failure only seen on
   Linux gets a cause, not a retry.
7. **Go on to the next step** without waiting for a review. Never merge. If review comments arrive on an earlier
   step, fix them there and merge that branch forward. Never rebase or force-push.

## Quality gates

A gate exists before the code it checks. From the step that adds it, each runs in `pdm run lint` or
`pdm run test`, and so in CI:

| Gate | Checks | From |
|---|---|---|
| ruff, pyright strict, pytest with 100% lines and branches | Python | Now |
| `blood-cov` at 100% of lines | Blood | Step 1 |
| `blood lint` with no warnings | Blood | Step 1 |
| `blood-style` names | Blood | Step 1 |
| `blood-style` format, and `pdm run autoformat` applies it | Blood | Step 2 |
| `-Wall -Wextra -Werror`, `llvm-cov` at 100% of lines and branches, address and undefined-behaviour sanitizers | C | Step 3 |

- Test samples that break a rule on purpose are outside the gates; list those by name.
- Running the tools on themselves and on each other's code is part of the gate.

## Decided already

Don't stop for these.

- **Blood stays at 0.0.26.** Work round its bugs.
- **The formatter comes before Phase 1,** so all bridge code is written under the gates.
- **A trap leaks the memory its call owned.** Accepted. Document it for users and test that nothing else leaks.
- **Speed is measured, not gated.** Record the PLAN.md timings again after steps 3 and 5. Try the cached-key API in
  step 5.
- **Coverage of code that runs in the compiler:** a derive is an ordinary function. Call it from a small program
  built with `--dev --symbols`, passing a `Schema` made by hand, and run that under `blood-cov`, as
  [the bridge's tests](../tests/samples/bridge/driver) do. `blood test` can't do this: it has no `--symbols`.
- **New dependencies** are fine if the step needs them and the licence is MIT, BSD or Apache-2.0. Development tools
  belong in the `dev` group.
- **Nothing goes to Blood's developers until the bindings are open source.** Put each bug or request in
  `docs/upstream-issues.md`, ready to post, with a minimal reproduction. Search their issues first, open and closed,
  and leave out anything already reported.
- **CI stays on Linux.** macOS runners cost more on a private repository, so macOS jobs run only when started by
  hand. Check macOS locally.
- **Choices inside a step** (names, file layout, test design, which of two workable designs) are yours. Take the
  simpler one and note it in the pull request if a reviewer would ask.

## When to stop and ask

Only for these:

- A coverage exception, or any gate that would have to be loosened. Bring the effort to reach 100% and the trade-offs.
- A *Done when* that can't be met, or a PyO3 feature that would drop to a lower status in PLAN.md's parity table.
- A change to a decision in PLAN.md or above, including moving to another Blood version.
- Anything public, paid or hard to undo: publishing a package, posting an issue, tagging a release, changing
  repository settings, merging, or deleting work you didn't make.
- Something unexpected that puts the plan in doubt: a compiler bug with no way round, a crash you can't explain, or
  someone else's changes in your way.
- The same failure after three different, reasoned attempts.

First finish whatever in the step doesn't depend on the answer, and push it. Then ask one question: what happened,
the options, what each costs, and which you recommend. A slow step, a failing test, a missing tool you may install or
a choice between equals is not a reason to stop.

## The steps

### 1. Naming checker

`tools/blood-style`, written in Blood, MIT. About 400 lines. Rules and design are in
[PLAN.md](../PLAN.md#tools-for-blood).

- It needs Blood's own parser, which Blood only allows inside its repository. Fetch that source into `.blood/source`
  with `bin/get-blood.sh`, pinned to a commit, shallow, and cached in CI. Copy `tools/blood-style` into its `apps/`
  to build; symlinks are refused.
- Commit `44b0126bc5e164d15edc163a830d229c7e5b4ff4` is known to work with the 0.0.26 compiler. Prefer the `v0.0.26`
  tag if the parser probe builds there, since its parser is exactly the compiler's.
- `blood-cov` needs `--source` to be the folder it was built from, so point it at the copy.
- Output is `file:line:column: rule: message`, and the exit status is non-zero on any finding.
- Each rule cites the section of Blood's style guide it comes from. No section, no rule.
- Then replace the regex scanner in `blood_cov.py` with the parser, as its `ponytail:` comment says, only if
  `blood-cov` can stay usable without a Blood checkout. Otherwise reword the comment and leave it.

*Done when* every rule has a passing and a failing sample, our own Blood code is clean, it reads all of Blood's
source without crashing, and lint runs it in CI.

### 2. Formatter

`blood-style format`, and `format --check`. About 2,000 lines.

- Build the safety check first: tokens and comments unchanged, trailing commas aside, and a second run changes
  nothing. It guards every write from then on, not only in tests.
- Then add one construct at a time. Something it doesn't know is an error naming the place, never a guess.

*Done when* it passes its safety check on all of Blood's source, our own Blood code is formatted, `pdm run autoformat`
applies it, and lint checks it in CI.

### 3. Functions (Phase 1)

About 1,500 lines: modules, signatures, scalars, strings, bytes, `Option`, errors, traps, GIL release. The bridge
goes in `src/brongersmai/`: Blood sources, the shim and the setuptools `build_ext`.

- Put the C gates in first, on the first lines of the shim.
- Start from the prototype (in the history as `docs/spike`), which skips what real code can't: fixed-size buffers, unchecked
  allocations, overflow in `bpy_as_i64`, and errors raised while a call is in progress.
- Failed allocations need fault injection to reach 100%.
- Test at least: arguments by position and keyword, defaults, every error message, trap in a plain, nested and
  detached call, a Python exception passing through Blood, reference balance over 100,000 calls, eight threads, and
  two extensions in one process.

*Done when* a word-count example in `examples/` installs with `pip install .` and its tests pass on a debug build of
Python and on Linux x86-64.

### 4. Python objects (Phase 2)

About 1,000 lines: list, dict, tuple, set, struct and enum conversions, custom conversions, calling Python, `py.frame`,
and references that outlive a call.

*Done when* a loop creating 10 million temporaries inside `py.frame` holds steady memory.

### 5. Classes (Phase 3)

About 1,200 lines: constructors, fields, properties, methods, static and class methods, operators and protocols,
cyclic GC, weak references, `__dict__`, subclassing.

- One `SlotMap` per class, as in the prototype. Re-entry raises "already borrowed".
- Test 200,000 live instances, reference cycles, and an instance dropped during a call on itself.

*Done when* PyO3's guide examples for classes have working equivalents in our tests, and the prototype in `docs/spike` is deleted.

### 6. Distribution (Phase 4)

About 400 lines: type stubs from the derive, `cibuildwheel`, a project template, and Blood's licence and third-party
notices in every wheel.

- Linux x86-64 and arm64 wheels in CI, macOS arm64 started by hand. Build with `BLOOD_CPU=generic`.
- Write the user documentation: install, a first extension, the parity table, and the known limits.
- Prepare a release. Don't publish or tag one.

*Done when* a wheel built in CI imports and works on a clean machine without Blood, and pyright strict accepts code that
uses the generated stubs.
