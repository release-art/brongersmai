# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.0.2] - 2026-12-31

It works with Blood 0.0.26 only.

### Added

- Types with a rule, such as `type Month = u8 where self <= 12`: a value from Python that breaks it is a `ValueError`.
- Other packages, Blood's own included, from a `workspace.blood` in the project. `blood check` and `blood test` work there too.
- `examples/word-count` has a `workspace.blood` and a test in Blood.

### Changed

- If you wrote `py.FromPy` or `py.IntoPy` by hand for a type with a rule, it is now used only inside containers, such as
  `Vec<Month>`. Elsewhere the rule decides. To convert the value in your own way, use a struct instead.
- A `workspace.blood` next to `setup.py` was ignored, and is now used. List the extension's package and `build/py` in its `members`.

## [0.0.1] - 2026-12-30

The first release. It works with Blood 0.0.26 only.

### Added

- Functions: a Blood `service` becomes a Python module, with signatures, defaults, docs, numbers, strings, bytes,
  `Option`, typed errors, crashes as `BloodTrap`, GIL release and submodules.
- `BloodExtension` and `build_ext`, which build it with setuptools, and a template for a project in `examples/word-count`.
- Containers, tuples, `*args` and `**kwargs`, and `@derive(py.FromPy)` and `@derive(py.IntoPy)` for structs and enums.
- `py.Object`: use any Python object from Blood, import modules, evaluate expressions, raise and catch exceptions.
  `py.frame` releases the objects that a loop makes, and `keep` makes one outlive the call.
- Classes: `@derive(py.Class)` on a struct or an enum, and `@derive(py.Methods)` on the service with its methods. They have
  constructors, properties, class and static methods, operators, subclassing, garbage collection and weak references.
- Async: `@py.Async` makes a function or method that Python awaits. With a `std.sync.Sink` it is an asynchronous generator, and a
  `std.sync.Receiver` takes an asynchronous iterable. Cancelling reaches the Blood code. `async_threads` gives an extension
  threads of its own.
- Type stubs: every build writes them next to the extension, with your docs. `hint` gives the type of a conversion by hand.
- Wheels: extensions run on every processor of their kind, and carry the licences of Blood and brongersmai.
- `tools/blood-cov`: line coverage for Blood code.
- `tools/blood-style`: naming checks and a formatter for Blood code.

[Unreleased]: https://github.com/release-art/brongersmai/compare/v0.0.2...HEAD
[0.0.2]: https://github.com/release-art/brongersmai/compare/v0.0.1...v0.0.2
[0.0.1]: https://github.com/release-art/brongersmai/releases/tag/v0.0.1
