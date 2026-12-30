# brongersmai

[![CI](https://github.com/release-art/brongersmai/actions/workflows/ci.yml/badge.svg)](https://github.com/release-art/brongersmai/actions/workflows/ci.yml)

Write Python extension modules in [Blood](https://github.com/anomalyco/blood). It does for Blood what
[PyO3](https://pyo3.rs) and maturin do for Rust.

```blood
namespace word_count

/// Count words.
@derive(py.Module)
pub service Text {
    /// Count the words in `text` of at least `min_length` characters.
    fn count(text: str, @py.Module(default: "1") min_length: u64) -> u64
}

pub layer Text.Live: Text {
    fn count(text: str, min_length: u64) -> u64 {
        let words: u64 = 0
        for word in text.split_whitespace() { if word.char_count() >= min_length { words += 1 } }
        words
    }
}
```

```pycon
>>> import word_count
>>> word_count.count("the quick brown fox", min_length=4)
2
```

- **Plain Blood.** You write a `service`; the signature, defaults, docs and exceptions in Python come from it.
- **Classes** with properties, operators, subclassing and garbage collection, from a struct or an enum.
- **Async.** Python can await Blood functions, and stream values out of them and into them.
- **Any Python object** can be used from Blood, with no reference counting to get wrong.
- **Crashes are exceptions.** Reading outside an array raises `BloodTrap`, and Python goes on.
- **Type stubs** come with every build, so editors and type checkers know your extension.
- **One wheel** per platform runs on Python 3.11 and every later version. Your users don't need Blood.

**Not for production.** Blood is pre-alpha and says so itself, and so is this. A call costs more than in PyO3, by about
25 to 160 ns ([measurements](PLAN.md#speed)), which matters only for tiny functions called in tight loops.

## Get started

You need:

- macOS 15 or later on Apple silicon, or Linux on x86-64 or arm64 with glibc 2.27 or later.
- Python 3.11 or later.
- A C compiler: Xcode's command line tools, or clang 16 or later on Linux.

brongersmai isn't on PyPI yet, so this installs it from a checkout, and then builds the example:

```bash
git clone https://github.com/release-art/brongersmai
cd brongersmai/examples/word-count
./install-blood.sh ~/.local/share/blood    # Blood 0.0.26, the only version that works
export PATH="$HOME/.local/share/blood:$PATH"
pip install "setuptools>=80" ../..
pip install --no-build-isolation .
python -c "import word_count; print(word_count.count('the quick brown fox'))"
```

The example is also the template for your own project: [copy it](examples/word-count/README.md).

## Documentation

- [User guide](docs/guide.md): functions, your own types, Python objects, classes, async, stubs and wheels.
- [From PyO3](docs/from-pyo3.md): what each PyO3 feature is called here, and what is missing.
- [Design](PLAN.md): how it works, and why.
- [Changelog](CHANGELOG.md).

## Tools for Blood

These work on any Blood project, and need nothing else from here:

- [blood-style](tools/blood-style/README.md) formats Blood code, and checks names against Blood's style guide.
- [blood-cov](tools/blood-cov/README.md) measures line coverage.

## Development

You need [pdm](https://pdm-project.org), and clang, LLVM's tools and lldb: part of Xcode, or `apt install clang llvm lldb`.
[AGENTS.md](AGENTS.md) has the rules for code, for people too.

```bash
pdm install
bin/get-blood.sh    # the pinned Blood compiler and source, into .blood/ (about 200 MiB to download)
pdm run lint        # ruff, pyright strict, blood lint, blood-style
pdm run test        # pytest in parallel; 100% line and branch coverage
pdm run autoformat  # fix formatting, of Blood code too
```

To release, date the version in the [changelog](CHANGELOG.md), and push a tag such as `v0.1.0` on `main`.
[release.yml](.github/workflows/release.yml) tests it and publishes to PyPI.

## Licence

[Apache-2.0](LICENSE), except `tools/`, which is [MIT](tools/LICENSE) like Blood itself.
