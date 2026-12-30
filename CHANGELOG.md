# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Functions: a Blood `service` becomes a Python module, with signatures, defaults, docs, numbers, strings, bytes,
  `Option`, typed errors, crashes as `BloodTrap`, GIL release and submodules.
- `BloodExtension` and `build_ext`, which build it with setuptools, and an example in `examples/word-count`.
- Containers, tuples, `*args` and `**kwargs`, and `@derive(py.FromPy)` and `@derive(py.IntoPy)` for structs and enums.
- `py.Object`: use any Python object from Blood, import modules, evaluate expressions, raise and catch exceptions.
  `py.frame` releases the objects that a loop makes, and `keep` makes one outlive the call.
- Classes: `@derive(py.Class)` on a struct or an enum, and `@derive(py.Methods)` on the service with its methods. They have
  constructors, properties, class and static methods, operators, subclassing, garbage collection and weak references.
- Type stubs: every build writes them next to the extension, with your docs. `hint` gives the type of a conversion by hand.
- Wheels: extensions run on every processor of their kind, and carry the licences of Blood and brongersmai. The example is
  now a template for a project, with cibuildwheel.
- `tools/blood-cov`: line coverage for Blood code.
- `tools/blood-style`: naming checks and a formatter for Blood code.
