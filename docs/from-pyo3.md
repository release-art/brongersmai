# From PyO3

What each PyO3 feature is called here, and what is missing. The [user guide](guide.md) shows each in use.

| PyO3 | Here |
|---|---|
| `#[pymodule]`, `#[pyfunction]` | `@derive(py.Module)` on a `service`, with a layer called `Live` |
| Submodules | `submodules=` in `setup.py` |
| `#[pyo3(signature = (a, b=1, *, c))]` | `@py.Module(default: "1")`, `@py.Module(keyword_only: true)` on the parameter |
| `*args`, `**kwargs` | `@py.Module(args: true)` on a `Vec`, `@py.Module(kwargs: true)` on a `Map` |
| `PyResult<T>` with your own error | `fails { MyError }` |
| `create_exception!(m, E, PyValueError)` | `@py.Module(base: "ValueError")` on the error's type |
| `PyErr`, `PyValueError::new_err("..")` | `py.Raised`, `fail py.error("ValueError", "..")` |
| `PanicException` | `BloodTrap` |
| `py.detach(\|\| ..)` | `@py.Detach`, on the whole function |
| `async fn` | `@py.Async` on a function that may wait; it runs on a thread |
| `#[derive(FromPyObject, IntoPyObject)]` | `@derive(py.FromPy, py.IntoPy)` |
| `Bound<'py, PyAny>` | `py.Object`, until the call returns |
| `Py<PyAny>` | `py.Kept`, from `keep`, until `release` |
| `Python<'py>`, `Python::attach` | A layer that says `needs { py.Python }` has it |
| `#[pyclass]`, `#[pymethods]` | `@derive(py.Class)` on the type, `@derive(py.Methods)` on a service |
| `#[new]`, `#[getter]`, `#[setter]`, `#[classattr]` | `__new__`, `@py.Getter`, `@py.Setter`, `@py.Constant` |
| `&self`, `&mut self`, `Bound<'_, Self>` | `this: T`, `mut this: T`, `this: py.Of<T>` |
| `#[pyclass(extends=Base)]` | `@py.Class(base: "Base")`; `__new__` returns a value for each |
| `__traverse__`, `__clear__` | Not needed: Python's garbage collector sees every `py.Kept` |
| Crates, `Cargo.toml` | Blood's packages, with a [`workspace.blood`](guide.md#other-packages) |
| `maturin develop`, `maturin build` | `pip install -e .`, `pip wheel .` |
| `pyo3-stub-gen`, `experimental-inspect` | Not needed: every build writes type stubs |

## What will surprise you

- **No lifetimes and no counting.** A `py.Object` belongs to the call. One used too late is a `ReferenceError` at run time, not
  a compile error.
- **Reads can't overlap.** PyO3 lets several `&self` calls share an instance. Here a second use of any kind raises
  `already borrowed`. Only `@py.Async` methods that read can overlap, as each gets a copy.
- **Your types are copied** when they are a parameter. Take a `py.Of<T>` where you would take a `&T`.
- **A panic leaks** the memory of its call. Rust unwinds and frees it; Blood can't.
- **Calls are slower,** by about 25 to 160 ns. See the [measurements](../PLAN.md#speed).

## Not here

| PyO3 | Why | Instead |
|---|---|---|
| Buffer protocol, NumPy arrays without a copy | Not built yet | Pass `bytes` or a list, which are copied |
| Python embedded in a program | Not built yet | |
| Free-threaded Python | Not built yet | |
| Logging bridge | Not built yet | Call Python's `logging` through `py.import_module` |
| Awaiting Python coroutines (`pyo3-async-runtimes`) | Blood has no async functions | An [input stream](guide.md#async) |
| Windows, macOS on Intel | Blood can't build a static library for them | |
| `chrono`, `serde`, `rust-numpy` and the like | They are for Rust crates | |
