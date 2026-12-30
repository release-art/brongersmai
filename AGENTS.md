# AGENTS.md

Guidance for AI agents working in this repository.

## Project

Python bindings for the Blood language, aiming at feature parity with PyO3. [PLAN.md](PLAN.md) holds the design, the decisions and what is left to build: read it before proposing anything, and update it in the same change when a decision changes.
[docs/guide.md](docs/guide.md) is for users, and a test runs its code. [docs/from-pyo3.md](docs/from-pyo3.md) tracks parity.

`tools/` holds tools for Blood that any project can use, under MIT so that Blood can absorb them; the rest is Apache-2.0.

The project is to be open source: nothing private (other repositories, local paths, client names) goes into code, docs or commit messages.

## Working rules

- **Docs.** File and folder names are kebab case (README.md, PLAN.md and the like excepted). Keep them short: say what was decided and why, and link to the code rather than describe it.
- **Claims.** When the maintainer states or disputes a fact, check it against sources before recording it as settled.
- **House style.** Plain, direct British English in short, complete sentences. Lead with the result.
- **Pull requests.** Work on a branch, and run both gates in full on Python 3.11 and 3.15 before opening one. CI must be green on Linux; a failure only seen there gets a cause, not a retry. Never merge, rebase or force-push.
- **Blood's developers hear nothing** until the bindings are open source. Put each bug or request in [docs/upstream-issues.md](docs/upstream-issues.md), ready to post, with a minimal reproduction. Search their issues first, open and closed, and leave out anything already reported.
- **CI stays on Linux.** macOS jobs cost more and run only when the maintainer starts them. Check macOS locally.

### When to stop and ask

When working unattended, choose between workable options yourself: take the simpler one and note it in the pull request. Stop only for:

- A coverage exception, or any gate that would have to be loosened. Bring the effort to reach 100% and the trade-offs.
- A PyO3 feature that would be lost, or work less like PyO3 than [docs/from-pyo3.md](docs/from-pyo3.md) says.
- A change to a decision in PLAN.md, including moving to another Blood version.
- Anything public, paid or hard to undo: publishing a package, posting an issue, tagging a release, changing repository settings, merging, or deleting work you didn't make.
- Something unexpected that puts the plan in doubt: a compiler bug with no way round, a crash you can't explain, or someone else's changes in your way.
- The same failure after three different, reasoned attempts.

First finish and push whatever doesn't depend on the answer. Then ask one question: what happened, the options, what each costs, and which you recommend.

## Coding

All coding runs with **ponytail at full**, enabled in `.claude/settings.json`. Don't switch level unless the maintainer asks.

- Python 3.11 or later; pdm; ruff; pyright strict; pytest with 100% line and branch coverage.
- While a feature is being built, run lint and only the related tests (`pdm run pytest --no-cov <files>`). It isn't finished until both gates pass in full (`.github/workflows/ci.yml`):

  ```bash
  pdm run lint   # ruff check and format check, pyright strict, blood lint, blood-style
  pdm run test   # pytest in parallel; 100% line and branch coverage
  ```

  Both need the pinned Blood compiler and source, which `bin/get-blood.sh` puts in `.blood/`, and the tests need clang, LLVM's tools and lldb. `pdm run autoformat` fixes formatting, of Blood code too.
- No warnings. Deprecations and other warnings are fixed, not tolerated: pytest turns every warning into an error, and pyright reports deprecated APIs as errors. A warning from a dependency we can't fix gets a targeted filter for that message only, with a comment saying why and when to remove it.
- The same holds for the C shim and the Blood sources: C compiles with `-Wall -Wextra -Werror` in our tests and CI, and `blood lint` fails on warnings. Blood names and layout follow [Blood's style guide](https://github.com/anomalyco/blood/blob/dev/docs/style.md). `-Werror` stays out of the flags users build with, or a newer compiler's new warning would break their install.
- 100% coverage applies to Python, C and Blood, wherever reasonably possible. **Any exception is the maintainer's decision: ask first, with an estimate of the effort to reach 100% and the trade-offs.** Agreed exceptions are listed in [PLAN.md](PLAN.md#quality-gates).
- Don't weaken the gates to make them pass: no `# noqa`, `# type: ignore`, `# pragma: no cover` or loosened config without a justified, commented reason.
- If coverage reports an impossible miss (an import line, say), delete `__pycache__`: Python can reuse a stale `.pyc` after a same-second rewrite.
- Every `enum.Enum` (and `IntEnum`, `StrEnum`) carries `@enum.unique`.
- Write Python by the Zen of Python (PEP 20) and PEP 8: readable, explicit, simple and flat, one obvious way to do a thing, and errors never passing silently unless explicitly handled.
- Keep changes small. Reuse before adding. No speculative abstractions, options or dependencies. A dependency needs a permissive licence (MIT, BSD, Apache-2.0).
- Every non-trivial change leaves a test behind, and updates the docs and `CHANGELOG.md` in the same change.
- Run `/ponytail-review` on a diff before calling it done.

### Design

- Values are frozen dataclasses (`@dataclass(frozen=True, slots=True, kw_only=True)`); a class only where there is state to hold or a protocol to meet.
- A function that returns several values returns them named (a frozen dataclass, or a `NamedTuple` where callers unpack the result), never as a bare tuple. A signature a framework fixes is the exception.
- A multi-line string literal is indented with the code around it and wrapped in `textwrap.dedent()`. Dedent a template before inserting a value of several lines into it. Docstrings are exempt.
- Typed all the way: no `Any` in a public signature. What a caller plugs in is a `Protocol`. A dependency without types gets a narrow stub in `typings/` covering what we use.
- Dependencies are passed in. No module-level singletons, no hidden global settings, and no environment reads below the entry point.
- The package has one base exception and specific subclasses. A message says what went wrong and what to do. Catch `Exception` only at a process boundary.
- Log with `logging.getLogger(__name__)`.
- No commented-out code. A deliberate shortcut carries a `ponytail:` comment naming its limit.

### Public API

- It is what `brongersmai/__init__.py` lists in `__all__`; everything else lives in `_`-prefixed modules. Every public name has a docstring.
- Until there is an external user it may break freely, with no shims. A 0.x minor version marks each break, and the changelog says how to update.

### Tests

- A test's name is a sentence saying what must hold (`test_the_package_tells_type_checkers_it_is_typed`).
- Test through the public API. Use the real thing where it runs; mock only what we don't own and can't run here.
