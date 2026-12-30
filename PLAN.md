# brongersmai: feasibility and plan

Python bindings for [Blood](https://github.com/anomalyco/blood), aiming at feature parity with PyO3.

Assessed 2026-12-29 against Blood `dev` at `44b0126` (latest release v0.0.26) and PyO3 0.30.1.
**Evidence level: Phases 1 to 4 are built** with the v0.0.26 compiler and tested on macOS arm64, Linux x86-64 and Linux
arm64. Phase 5 is still an estimate.

## Verdict

**Go. Feasible, with a different internal design from PyO3.** Blood already has the hard part: a C ABI
library mode with a generated header, and a guard that turns a crash in Blood code into an error
return instead of killing the host process. No compiler changes appear to be needed.

Three PyO3 features cannot match (see the parity table), and calls cost about 25 to 160 ns more than PyO3's. The largest risk is not technical fit but churn: Blood is pre-alpha, promises no compatibility before 1.0, and shipped eight releases
between 22 and 28 December 2026. v0.0.24 and v0.0.26 both had long lists of breaking changes.

"Parity" here means PyO3 itself plus what `maturin` does for packaging. It excludes PyO3's optional
integrations with third-party Rust crates (`chrono`, `serde`, `uuid`, ...) and `rust-numpy`.

## Phase 0 results

A 440-line throwaway extension: C shim, bridge package, module derive, one class. The bridge
has replaced it; the history has it as `docs/spike`.

| Check | Result | Detail |
|---|---|---|
| 1. Static library links and imports | Pass | One `abi3` binary ran on Python 3.11, 3.12, 3.13, 3.14 and 3.15 (macOS). Linux arm64 linked with gcc and ran on 3.14 |
| 2. Traps become exceptions | Pass, with a leak | Process survives, references balance, the GIL is restored if a detached call traps. **Heap memory the call owned is leaked** |
| 3. Third-party derive on a `service` | Pass | Keyword arguments, signature, docstring and typed errors all came from the derive |
| 4. 200,000 live instances | Pass | About 50 MiB; no growth over 2 million create/destroy cycles |
| 5. No-op call within 2x of PyO3 | **Fail, narrowly** | 2.3x. See below |
| 6. Bridge sources from `site-packages` | Pass, by copying | Blood refuses members outside the workspace and symlinks, so the build must copy them in |

Also confirmed: two Blood extensions coexist in one process, a wheel installs on 3.11, 3.12 and 3.15,
and a normal `cdylib` build fails on the unresolved Python symbols as predicted.

Best-of-15 timings on macOS arm64, Python 3.11, PyO3 0.30.1 with `abi3-py311`:

| Call | Blood | PyO3 | Ratio |
|---|---|---|---|
| `zero()` | 30 ns | 13 ns | 2.3 |
| `greet(str)` | 77 ns | 59 ns | 1.3 |
| `count(str, int)` | 134 ns | 57 ns | 2.3 |
| `Counter(1)` | 116 ns | 76 ns | 1.5 |
| `Counter.inc()` | 63 ns | 13 ns | 5.0 |

Measured without Python, entering Blood costs about 15 ns, which is most of the no-op gap and comes
with the trap guard. A method call adds about 35 ns for taking the instance out of the table and
putting it back. This matters only for very
small functions called in tight loops.

**After Phase 1,** the same measurement on the real bridge. The PyO3 module was written again for it, so its numbers
differ from those above:

| Call | Blood | PyO3 | Ratio |
|---|---|---|---|
| `zero()` | 34 ns | 13 ns | 2.6 |
| `greet(str)` | 86 ns | 48 ns | 1.8 |
| `count(str, int)` | 96 ns | 29 ns | 3.3 |

**After Phase 3,** on a busy machine. Constructing costs more than in the spike, which had no type checks, subclassing or
garbage collection. The cached-key API saves a method call about 20 ns, and is in use.

| Call | Blood | PyO3 | Ratio |
|---|---|---|---|
| `zero()` | 38 ns | 14 ns | 2.8 |
| `greet(str)` | 102 ns | 52 ns | 1.9 |
| `count(str, int)` | 119 ns | 31 ns | 3.8 |
| `Counter(1)` | 208 ns | 49 ns | 4.2 |
| `Counter.inc()` | 102 ns | 13 ns | 7.7 |

Not covered by the spike: Linux x86-64 (the archive builds, but was not linked or run), setuptools driving the
Linux link (gcc was called by hand), and free-threaded Python.

## What Blood gives us

| Need | Blood today | Source |
|---|---|---|
| C-callable library | `--emit cdylib` / `staticlib`, `--emit-header` | `docs/guide/ffi.md` |
| Panic safety | Each `@export` catches traps, returns 0, records code and message. Never unwinds foreign frames | `compiler/llvm/ffi/cdylib_embed.blood` |
| Calls from foreign threads | Per-thread memory is adopted on first use and freed on thread exit | same |
| Safe to `dlopen` | Libraries use the general TLS model and skip crash signal handlers | `compiler/llvm/runtime/sigs.blood`, `llvm_crash_unwind.blood` |
| Several extensions in one process | `--rt-prefix` renames runtime hooks | `docs/guide/ffi.md` |
| `#[pyfunction]`-style codegen | Packages can define derives; `http.Api` already turns a `service` into a router, client and contract | `std/meta.blood`, `pkg/http/app/api.blood` |
| Typed errors | A function's `fails { E }` list is visible to a derive | `std/meta.blood` (`FnSig`) |

## What gets in the way

1. **Python symbols can't be left unresolved in a `cdylib`.** An extension module leaves `Py*`
   symbols for the interpreter to supply. Blood links Linux cdylibs with `--no-undefined`, passes no
   `dynamic_lookup` on macOS, and its manifest allowlist refuses the flags that would change this
   (`compiler/drive_core/link_policy.blood`, `workspace/manifest/parse.blood`).
   *Way round:* emit a `staticlib` and let Python's own build tools do the final link.
2. **No user-defined destructors.** There is no equivalent of `Drop`, so handles can't release
   Python references by themselves. Traps also skip `defer`, so manual cleanup would leak.
   *Way round:* the C side owns every reference (see Design).
3. **A derive can't emit `@export`.** Emitted functions have no export attribute.
   *Way round:* the derive emits one dispatch function; a generated 10-line file exports it.
4. **Derives can't see function parameter defaults.** `ParamSig` has no default field.
   *Way round:* an attribute on the parameter, `@py.Module(default: "1")`. Tested. Values are strings.
5. **Downloaded packages can't use `std.Unsafe`,** even with `allow_ffi`. Workspace members can.
   *Way round:* ship the Blood sources in the Python package and copy them into the workspace at build
   time. Tested.
   This also lets the bridge avoid raw pointers almost entirely.
6. **`std.hot`, the standard way to keep state between calls, holds at most 65,536 live handles per
   library.** One handle per Python object would cap a program at about 65k instances.
   *Way round:* one handle per class, holding a `SlotMap` of instances. Tested.
7. **Trait methods must be pure,** so a conversion trait can't touch Python. Found in the spike.
   *Way round:* traits convert to and from a plain `py.Val`; only the bridge talks to Python. Blood's
   own `sql` package works this way. Containers pay for an intermediate copy. A type says beforehand how it wants to be
   copied: see "Recipes" below.
8. **Closures inherit the caller's permissions.** A `detach { ... }` block that calls Python compiles
   without complaint. Found in the spike.
   *Way round:* mark GIL release on the function, where the compiler does check it, and have the shim
   refuse Python calls while detached.

## Design

```
Python  ->  shim.c (stable ABI, compiled by setuptools)
                |  one exported dispatch function: (op, args) -> result
                v
            Blood staticlib:  generated glue -> @derive(py.Module) dispatch -> user code
                |  extern service calls: bpy_*
                v
            shim.c again  ->  Python C API
```

User code (compiled in the spike, apart from the elided body):

```blood
/// Text helpers.
@derive(py.Module)
service Text {
    /// Count words in `s`.
    fn count(s: str, @py.Module(default: "1") min_len: i64) -> i64 fails { TooLong }
}
layer Text.Live: Text { fn count(s: str, min_len: i64) -> i64 fails { TooLong } { ... } }
```

- **All `Python.h` use lives in `shim.c`.** setuptools compiles it, so Python's include path never
  meets Blood's flag allowlist, and Blood sees only opaque `u64` handles.
- **References are scoped to the call.** Every new reference handed to Blood goes in a per-call table
  in the shim, released when the call returns, including after a trap. This is JNI's local-reference
  model. Handles carry a generation, so a stale one is an error, not a use-after-free. Long loops use
  `py.frame { ... }`; references that must outlive the call are explicit.
- **A release drops an object and all made after it.** The table is a stack, so `py.frame` is one release at its end, and
  converting a container releases each item as soon as it is copied. Only what stays in Blood as a `py.Object` is held.
- **Recipes.** `FromPy.want()` says how to copy an object into a `py.Val`: as an object, a list of something, these
  attributes, or the first variant of an enum that fits. The bridge follows it, so `from_val` needs no Python. The parts
  are functions, so a type can contain itself. Data nested over 200 deep is refused.
- **A kept object is a number,** not a linear value, so that it can be stored anywhere. Forgetting to release it leaks
  it; using it afterwards is an error.
- **The GIL is an effect.** Code touching Python declares `needs { py.Python }`, the role of PyO3's
  `Python<'py>` token. A function without it can run with the GIL released, and the compiler checks
  that. The check does not extend to closures (blocker 8). The shim restores the GIL if a detached call
  traps.
  A forked task can't use Python at all: the compiler refuses that.
- **The machine is a layer too.** The generated file provides `std.sys.Host` and `std.tasks.PoolTasks`, which a user's
  package can't provide itself. A layer that `needs { std.sys.Fs }` just gets it, at no cost per call.
- **Submodules come from the build configuration,** as a Blood service can't contain another.
- **Every error type is its own exception class,** made per module, with a built-in base the author chooses.
  `BloodTrap` derives from `BaseException`, like PyO3's `PanicException`.
- **Objects.** The Python object stores a slot number. A method takes the value out of the `SlotMap`
  and puts it back after, so re-entry raises "already borrowed", like PyO3's runtime borrow check. PyO3 lets two
  read-only uses overlap; here they can't. After a trap in a method, the instance stays borrowed.
  Python references held by an instance live in the C object, so the shim alone handles cyclic GC.
- **Classes are ordinary Python types.** The shim makes each one as a `class` statement would, on a small C base that has
  the slot number. So Python itself turns `__add__` or `__iter__` into an operator, and a class can derive from a built-in
  one. A constructor returns the value for its class, and in a tuple the values for the classes that it derives from.
- **A new instance travels in a box of its own,** as a conversion can't touch the class's table. `std.hot` limits those to
  about 65,000 in one result; `py.Of`, the instance itself, has no limit.
- **Packaging.** A small setuptools `build_ext` subclass copies in the bridge sources, runs `blood build --emit staticlib` and passes
  the archive as `extra_objects`. A debug build (`--debug`) keeps Blood's symbols, for lldb and `blood-cov`. setuptools then supplies link flags, file naming, stable-ABI tags
  and wheels, and `cibuildwheel` works on top. No `maturin` equivalent is needed.
- **Type stubs come from the types.** Each conversion has a `hint`, so a type converted by hand can give its own. The build
  runs a small Blood program that prints them all with the spec, and Python writes the `.pyi` files. They go in a folder
  with the extension's name, next to it: type checkers look there first, and Python skips it as it has no `__init__.py`.

### Defaults chosen

- **Python 3.11+, stable ABI.** 3.11 is the first version whose stable ABI includes the buffer protocol.
  One wheel per platform.
- **macOS arm64, Linux x86-64 and arm64.** These are the targets with both a release compiler and
  `staticlib`. Every extension is built with `BLOOD_CPU=generic` unless the user sets it; Blood otherwise assumes recent CPUs.
- **Wheels need macOS 15+ or glibc 2.27+.** These are Blood's own minimums.
- **Apache-2.0.** Blood is MIT and its runtime is linked into every extension, so the build puts its licence, its
  third-party notices and our own licence next to the type stubs.
- **The example is the template.** Copying `examples/word-count` replaces a generator. CI builds its wheels.
- **Blood pinned to one exact version,** upgraded deliberately.

### Quality gates

The rules are in [AGENTS.md](AGENTS.md). How each language meets them, from Phase 1:

| | Warnings as errors | Lines | Branches |
|---|---|---|---|
| Python | pytest, pyright strict, ruff | `coverage` | `coverage` |
| C shim | `-Wall -Wextra -Werror`, in tests and CI only | `llvm-cov` | `llvm-cov`; failed allocations come from CPython's `_testcapi.set_nomemory` |
| Blood | `blood lint`, plus our style checker | Our coverage tool | Exception, see below |

- **CI caches the compiler.** The download is 137 MiB on Linux x86-64: pinned by version and SHA-256, and
  cached under both.

Agreed coverage exceptions:

- **Branches in Blood code** (29 Dec 2026), until Blood has coverage support. An `if` without an `else` that
  is never false looks fully covered, so review checks that both outcomes of each condition are tested.

### Tools for Blood

Blood has no coverage tool and no formatter, and `blood lint` doesn't check the casing of names. We write these
in `tools/`, usable on any Blood project and shaped so that Blood could absorb them.

**[`tools/blood-cov`](tools/blood-cov/README.md): line coverage. Built.** `blood build --symbols` writes source line
tables, so lldb with a breakpoint on each line of each function can tell which lines run. Works on programs, and on an
extension inside Python.
- **Code that runs in the compiler.** A derive runs while Blood builds, so the extension doesn't hold it and the tool
  reports it as missed. But a derive is an ordinary function: a small program can call it with a `Schema` made by
  hand, and the tool measures that. Tried on the prototype's derive with an empty `Schema`.

**[`tools/blood-style`](tools/blood-style/README.md): formatter and naming checks. Built,** in the spirit of ruff.
Written in Blood.
- *Format:* one layout and no options. Lines up to 120, 4 spaces, one item per line with a trailing comma once
  a list splits, and nothing aligned to its neighbours, so a change touches only its own lines. The author has a
  say in two places: a comma after the last item keeps a list split, and a line break after `{` keeps a block split.
- *Names:* only rules in Blood's own [style guide](https://github.com/anomalyco/blood/blob/dev/docs/style.md):
  casing of types, functions, fields and constants, file and test names, no `get_` prefix, no repeated
  namespace. Rules `blood lint` already has stay there, such as types that repeat their namespace.
- *Safety:* it refuses to write a file unless the tokens and comments are the same before and after
  (trailing commas aside), Blood's parser reads both the same way, and formatting twice changes nothing. All of
  Blood's source passes, except two files of rewrite rules that aren't Blood code.
- It uses the compiler's own parser. In all 6,553 of Blood's source files at v0.0.26, that parser's tokens plus
  whitespace and comments accounted for every byte.
- The parser is refused as a dependency outside Blood's repository, so the tool builds inside a checkout of
  Blood pinned to our version. Only our developers and CI need that, not users of the bridge.

**Getting them absorbed.** Blood takes issues but no outside pull requests, so we would offer them in an issue,
once the bindings are open source.
Blood is MIT, so `tools/` is too; the bridge stays Apache-2.0.

## Parity with PyO3

**Direct** = same capability. **Different** = same outcome, other shape. **Gap** = not matched.

| PyO3 feature | Status | Notes | Phase |
|---|---|---|---|
| Modules, submodules | Direct | Derive on `service` | 1 |
| Functions, signatures, keyword args, docs | Direct | Defaults through a parameter attribute | 1 |
| Scalar, string, bytes, `Option` conversions | Direct | Strings and bytes copied | 1 |
| Errors to exceptions | Direct | `fails` list gives a checked mapping | 1 |
| Panics to exceptions | Direct | Trap message becomes `BloodTrap` | 1 |
| Releasing the GIL | Different | Per function, not per block | 1 |
| List, dict, tuple, set, struct, enum conversions | Direct | | 2 |
| Custom conversion traits | Different | Pure traits through `py.Val` | 2 |
| Calling Python, imports, `eval` | Direct | Through `extern service` | 2 |
| Smart pointers (`Bound`, `Py<T>`) | Different | Call-scoped handles; explicit release if kept | 2 |
| Classes, constructors, properties, static and class methods | Different | Methods come from a `service`, not an `impl` block | 3 |
| Operators and protocols (`__add__`, `__iter__`, ...) | Direct | Python finds them by name | 3 |
| Cyclic GC, weakrefs, `__dict__` | Direct | Shim only | 3 |
| Inheriting from Blood classes and builtins | Different | No Blood type inheritance; the constructor returns the base's value too | 3 |
| Generated type stubs | Direct | Derive already has names, types and docs | 4 |
| Wheels, stable ABI, editable installs | Direct | setuptools | 4 |
| Logging bridge | Direct | Layer for `std.log` | 5 |
| Buffer protocol, zero-copy views | Different | Needs `std.Unsafe` in the bridge | 5 |
| Embedding Python in a Blood program | Different | Library-path rules limit where `libpython` can live | 5 |
| Free-threaded Python | Different | Needs shareable values and per-class locking | 5 |
| `async fn` | Gap | Blood has no async functions. Blocking calls can be awaited through a thread | 5 |
| Windows | Gap | Blood support is experimental, with no `staticlib` | later |
| macOS x86-64 | Gap | No release compiler, no `staticlib` | not planned |

Totals: 12 direct, 8 different, 3 gaps.

## Phases

Sizes are rough guesses. [docs/build-steps.md](docs/build-steps.md) says how each is carried out, and tracks progress.

**0. Spike. Done.** Results above.

**Tools. Done.** Before Phase 1, so the first
Blood code is written under the gates.
*Done when* CI runs all three on a sample package, and the formatter passes its safety check on Blood's own
source.

**1. Functions (about 1,500 lines). Done.** The C gates, then modules, signatures, scalars, strings,
errors, traps, GIL release.
*Done when* the word-count example installs with `pip install .` and passes under a debug Python build.

**2. Python objects (about 1,000 lines). Done.** Containers, conversion traits, calling Python.
*Done when* a loop creating 10 million temporaries inside `py.frame` holds steady memory.

**3. Classes (about 1,200 lines). Done.** Fields, methods, protocols, GC, subclassing.
*Done when* PyO3's guide examples for classes have working equivalents.

**4. Distribution (about 400 lines). Done.** Type stubs, CI wheels, project template.
*Done when* a wheel built in CI imports on a clean machine without Blood.

**5. Long tail, on demand.** Buffers and NumPy, free-threading, embedding, async, logging. Build each
when something needs it.

## Risks

| Risk | Likelihood | Response |
|---|---|---|
| Blood releases break the bridge | Near certain | Exact pin; run CI against new releases before moving; use `blood rewrite` |
| Unsound compiler: its ownership checker "still accepts some unsafe programs" | Likely at some point | Keep raw pointers in C; run tests with sanitizers |
| Blood's compiler crashes on Linux arm64 in unoptimised builds with symbols | Confirmed, 1 build in 5 | Release builds aren't affected, so users see it only with `--debug`. CI is x86-64. Ready to [report](docs/upstream-issues.md) |
| A trap leaks the heap memory its call owned | Confirmed | 100,000 traps holding 8 kB each leaked about 780 MiB. Treat traps as bugs, not control flow; use `fails` for expected errors |
| Upstream won't take patches (outside pull requests are closed) | Certain | The design needs none. Issues for blockers 1, 3, 4 and the trap leak wait until we are open source |
| A Blood release changes the parser our style tool uses | Likely | Same exact pin; the tool uses few parser calls |
| Upstream builds its own bridge or formatter | Possible | Accepted: we ask when we open source, and watch their releases until then |

Blood itself says not to use it in production. The same applies to anything built on this bridge.
