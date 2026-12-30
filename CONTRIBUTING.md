# Contributing

Issues and pull requests are welcome. For anything large, open an issue first.

You need [pdm](https://pdm-project.org), and clang, LLVM's tools and lldb: part of Xcode, or `apt install clang llvm lldb`.

```bash
pdm install
bin/get-blood.sh    # the pinned Blood compiler and source, into .blood/ (about 200 MiB to download)
pdm run autoformat  # fix formatting, of Blood code too
pdm run lint        # ruff, pyright strict, blood lint, blood-style
pdm run test        # pytest in parallel; 100% line and branch coverage
```

- [AGENTS.md](AGENTS.md) has the rules for code, tests and docs, for people too. [PLAN.md](PLAN.md) has the design and its reasons.
- New behaviour comes with a test, and a line under `## [Unreleased]` in [CHANGELOG.md](CHANGELOG.md) if a user would notice it.
- CI must be green. It runs all of this on Linux with Python 3.11 and 3.15, and builds and tests the example's wheels on macOS too.
- Your contribution is under the licence of what it changes: MIT in `tools/`, and Apache-2.0 elsewhere.
- [docs/releasing.md](docs/releasing.md) says how to release.

Everyone here follows the [code of conduct](CODE_OF_CONDUCT.md). Report vulnerabilities [in private](SECURITY.md).
