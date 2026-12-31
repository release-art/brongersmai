# Design

How brongersmai works, what was decided, and why. The aim is feature parity with PyO3 and maturin.
[docs/from-pyo3.md](docs/from-pyo3.md) tracks that feature by feature.

Functions, Python objects, classes, async, type stubs and wheels are built. They are tested with Blood 0.0.26 on macOS arm64 and
Linux x86-64, and the wheels on Linux arm64 too.

## How it works

```
Python  ->  shim.c (stable ABI, compiled by setuptools)
                |  one exported dispatch function: (op, args) -> result
                v
            Blood staticlib:  generated glue -> @derive(py.Module) dispatch -> user code
                |  extern service calls: bpy_*
                v
            shim.c again  ->  Python C API
```

- **All `Python.h` use lives in [shim.c](src/brongersmai/shim.c).** Blood sees only opaque `u64` handles, so raw pointers stay in
  one file that sanitizers check.
- **References belong to the call.** Every new reference handed to Blood goes in a table in the shim, which is released when the
  call returns, even after a crash. This is JNI's local-reference model. A handle carries a generation, so a stale one is
  an error, not a use-after-free.
- **The table is a stack.** Releasing an object drops all made after it. So `py.frame` is one release at its end, and
  converting a container releases each item as soon as it is copied.
- **Conversions never touch Python.** `FromPy.want()` says how to copy an object: as a list of something, these attributes, or the
  first variant that fits. The bridge follows that and hands over a plain `py.Val`. Data nested over 200 deep is refused.
- **The GIL is an effect.** Code that uses Python declares `needs { py.Python }`, the role of PyO3's `Python<'py>` token. The
  compiler checks that a layer without it never uses Python. In one that has it, using Python with the GIL released is an
  exception.
- **Classes are ordinary Python types,** made as a `class` statement would, on a small C base. So Python itself turns `__add__`
  into an operator, and a class can derive from a built-in one.
- **An instance holds a number,** the place of its value in a table for its class. A method takes the value out while it runs, so
  using it twice at once raises "already borrowed". The Python objects in the value are also listed in the C object, where
  the garbage collector sees them.
- **An asynchronous call is a blocking one on a thread.** [_async.py](src/brongersmai/_async.py), embedded in the extension, makes
  the coroutine and runs the function in an executor. The glue runs it in a `scope` that Python can cancel. Streams are
  `std.sync` channels, which the shim opens and always closes, so neither side can wait for ever.
- **Building is setuptools.** Our `build_ext` copies the bridge and the project's packages into a workspace of its own, builds a
  static library, and lets setuptools compile the shim and link. That gives link flags, stable-ABI tags, wheels and cibuildwheel
  for free.
- **Type stubs come from the types.** Each conversion has a `hint`. The build runs a small Blood program that prints them, and
  [_stubs.py](src/brongersmai/_stubs.py) writes the `.pyi` files. They go in a folder with the extension's name, next to it:
  type checkers look there first, and Python skips it as it has no `__init__.py`.

## What Blood made us do

Each odd part of the design has a cause in Blood 0.0.26. Check these when Blood changes: some code could go.

| In Blood | So |
|---|---|
| A `cdylib` can't leave Python's symbols unresolved | We build a `staticlib`, and Python's own tools link it |
| No destructors, and a crash skips `defer` | The C side owns every reference. A crash leaks the call's own memory |
| A derive can't write `@export` | It writes one dispatch function, which a generated file exports |
| A derive can't see defaults of parameters | Defaults are strings in an attribute: `@py.Module(default: "1")` |
| Downloaded packages can't use `std.Unsafe` | The Blood code ships in the Python package, and each build copies it into `build/py` |
| `@derive` refuses a type with a rule | The derives for functions, classes and fields check the rule. In a container, its conversion is written by hand |
| `std.hot` keeps at most 65,536 handles | One table per class, not a handle per instance. New instances in one result are still limited |
| Trait methods must be pure | Conversions go through `py.Val`, and containers pay for one more copy |
| Closures inherit the caller's permissions | The GIL is released per function, not per block, which the compiler couldn't check |
| No async functions | Async calls run on threads |
| A derive can't write a `scope` | The generated glue has one, around the whole dispatch |
| Nothing outside `std` can run under a `CancelSource` ([6205](https://github.com/anomalyco/blood/issues/6205)) | Each async call has a second task that waits for Python to cancel. It looks every 0.1 s whether the call crashed |
| A service can't contain another | Submodules and classes are listed in `setup.py` |

## Decisions

- **Python 3.11 or later, stable ABI.** One wheel per platform. 3.11 is the first whose stable ABI has the buffer protocol.
- **macOS arm64, Linux x86-64 and arm64.** Only these have both a release compiler and `staticlib`. macOS 15 and glibc 2.27 are
  Blood's own minimums.
- **`BLOOD_CPU=generic`** unless the user sets it. Blood otherwise assumes a recent processor.
- **Blood pinned to one exact version,** upgraded deliberately. It promises no compatibility before 1.0, and shipped eight
  releases between 22 and 28 December 2026.
- **Every error type is its own exception class,** with a built-in base that the author chooses. `BloodTrap` derives from
  `BaseException`, like PyO3's `PanicException`.
- **A kept object is a number,** not a linear value, so that it can be stored anywhere. Forgetting to release it leaks it.
- **Python waits for a cancelled call to stop.** Otherwise the Blood code would go on unseen, with an instance on loan.
- **A broken input stream cancels the call,** and Python gets the stream's exception whatever the function returns. A half upload
  must not look complete.
- **Async calls share asyncio's threads,** unless `async_threads` gives the extension its own. A call with a stream always gets
  its own: it waits for Python, which may need a shared thread to go on.
- **An async method that only reads gets a copy,** so that calls overlap.
- **A release is a tag.** Pushing `v0.0.1` runs all of CI, and then publishes to Test PyPI and PyPI. They trust the
  workflow, so there is no password to keep. Merging publishes nothing.
- **A project may have a `workspace.blood`.** The build then takes its members, grants and `package.lock` from there, so there is
  one place to list packages, and Blood's own tools work in the project. A project with one package needs none.
- **The example is the template.** Copying `examples/word-count` replaces a generator, and CI builds its wheels.
- **Apache-2.0, and MIT for `tools/`.** Blood is MIT, and could then absorb the tools. Its runtime is linked into every extension,
  so the build adds its licence, its third-party notices and ours.
- **CI tests everything on Linux, and the example's wheels on macOS too.** The full tests run on macOS locally.

## Speed

Speed is measured, not gated. Best of 40 on macOS arm64 with Python 3.11, against PyO3 0.30.1 with `abi3-py311`, on 30 December
2026:

| Call | Blood | PyO3 |
|---|---|---|
| `zero()` | 37 ns | 13 ns |
| `greet(str)` | 96 ns | 50 ns |
| `count(str, int)` | 112 ns | 28 ns |
| `Counter(1)` | 199 ns | 46 ns |
| `Counter.inc()` | 98 ns | 12 ns |

Entering Blood costs about 15 ns, for the guard that catches crashes. Taking an instance's value out of its table and putting it
back costs a method about 35 ns more.

Awaiting an empty `@py.Async` function takes about 58 µs, against 32 µs for `asyncio.to_thread` with a Python function.

## Quality gates

The rules are in [AGENTS.md](AGENTS.md). How each language meets them:

| | Warnings as errors | Lines | Branches |
|---|---|---|---|
| Python | pytest, pyright strict, ruff | `coverage` | `coverage` |
| C shim | `-Wall -Wextra -Werror`, in tests and CI only | `llvm-cov` | `llvm-cov`; failed allocations come from CPython's `_testcapi.set_nomemory` |
| Blood | `blood lint`, `blood-style` | `blood-cov` | Exception, see below |

The address and undefined-behaviour sanitizers check the shim too. A derive runs inside the compiler, so a small program
[calls it with a `Schema` made by hand](tests/samples/bridge/driver) for `blood-cov` to measure.

Agreed coverage exceptions:

- **Branches in Blood code** (29 Dec 2026), until Blood has coverage support. An `if` without an `else` that
  is never false looks fully covered, so review checks that both outcomes of each condition are tested.

## What is left

Build each when something needs it: buffers and NumPy, free-threaded Python, embedding, awaiting Python
coroutines, and a layer for logging.
Buffers need `std.Unsafe` in the bridge, and free threading needs a lock per class.

## Risks

| Risk | Likelihood | Response |
|---|---|---|
| Blood releases break the bridge | Near certain | The exact pin. Run CI against a new release before moving; use `blood rewrite` |
| Blood's ownership checker "still accepts some unsafe programs" | Likely at some point | Raw pointers stay in C; tests run with sanitizers |
| A crash leaks the memory its call owned | Confirmed: 100,000 crashes holding 8 kB each leaked about 780 MiB | Users treat crashes as bugs, and `fails` is for expected errors |
| Blood's compiler crashes on Linux arm64 in builds with `--debug` | Confirmed: 1 build in 5 | Release builds aren't affected. Ready to [report](docs/upstream-issues.md) |
| Blood takes no outside pull requests | Certain | The design needs none. We offer the tools, and ask for the rest, in issues once we are open source |
| Blood builds its own bridge or formatter | Possible | Accepted. Watch their releases |
