# brongersmai

Write Python extension modules in [Blood](https://github.com/anomalyco/blood). Functions work; classes, containers and
ready-made wheels are still to come. [PLAN.md](PLAN.md) says what is planned, and why it is built this way.

Works on macOS arm64 and Linux with Python 3.11 or later and Blood 0.0.26.

## A first extension

[examples/word-count](examples/word-count) is a complete one. The Blood code:

```blood
namespace word_count

/// Count words.
@derive(py.Module)
pub service Text {
    /// Count the words in `text` of at least `min_length` characters.
    fn count(text: str, @py.Module(default: "1") min_length: i64) -> u64
}

pub layer Text.Live: Text {
    fn count(text: str, min_length: i64) -> u64 { ... }
}
```

and `setup.py`, which makes the service a Python module:

```python
setup(
    ext_modules=[BloodExtension("word_count", package="word_count", service="word_count.Text")],
    cmdclass={"build_ext": build_ext},
)
```

With `blood` on the path, `pip install .` builds and installs it.

- **Types.** All of Blood's integers up to 64 bits, `f32`, `f64`, `bool`, `str`, `std.bytes.Bytes`, `Option` and `()`.
  A number that doesn't fit is an `OverflowError`. Your own types work once they implement `py.FromPy` and `py.IntoPy`.
- **Parameters.** `@py.Module(..)` on a parameter takes `default` (Python source, such as `"None"`),
  `positional_only: true` and `keyword_only: true`.
- **Errors.** Each type in `fails { .. }` becomes an exception class in the module, with `Show` as its message. The class
  derives from `Exception`, or from the built-in named by `@py.Module(base: "ValueError")` on the type.
- **The GIL.** `@py.Detach` on an operation runs it with the GIL released.
- **Files, clocks, threads.** A layer that says `needs { std.sys.Fs }` gets them, as in any Blood program. A forked task
  can't use Python: the compiler refuses it.
- **Submodules.** `BloodExtension(..., submodules={"name": "package.Service"})`.

**Crashes leak.** A crash in Blood code, such as reading outside an array, raises the module's `BloodTrap` and Python goes on.
But the memory that the call had allocated is never freed. Treat a `BloodTrap` as a bug to fix, and use `fails` for errors
you expect. Like `KeyboardInterrupt`, it isn't an `Exception`, so `except Exception` lets it through.

## Tools for Blood

[tools/blood-cov](tools/blood-cov/README.md) measures line coverage of Blood code. It works on any Blood project.

[tools/blood-style](tools/blood-style/README.md) formats Blood code, and checks names against Blood's style guide. It works on any Blood project, but builds only inside a checkout of Blood.

## Development

Needs [pdm](https://pdm-project.org), Python 3.11 or later, and clang, LLVM's tools and lldb (part of Xcode, or `apt install clang llvm lldb`).

```bash
pdm install
bin/get-blood.sh    # the pinned Blood compiler and source, into .blood/ (about 200 MiB to download)
pdm run lint        # ruff check and format check, pyright strict, blood lint, blood-style
pdm run test        # pytest in parallel; 100% line and branch coverage
pdm run autoformat  # fix formatting, of Blood code too
```

## Licence

[Apache-2.0](LICENSE), except `tools/`, which is [MIT](tools/LICENSE) like Blood itself.
