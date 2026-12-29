# From PyO3

What PyO3 calls it, and what to write here. [PLAN.md](../PLAN.md#parity-with-pyo3) compares the features one by one.

| PyO3 | Here |
|---|---|
| `#[pymodule]`, `#[pyfunction]` | `@derive(py.Module)` on a `service`, with a layer called `Live` |
| `#[pyo3(signature = (a, b=1, *, c))]` | `@py.Module(default: "1")`, `@py.Module(keyword_only: true)` on the parameter |
| `*args`, `**kwargs` | `@py.Module(args: true)` on a `Vec`, `@py.Module(kwargs: true)` on a `Map` |
| `PyResult<T>` with your own error | `fails { MyError }` |
| `create_exception!(m, E, PyValueError)` | `@py.Module(base: "ValueError")` on the error's type |
| `PyErr`, `PyValueError::new_err("..")` | `py.Raised`, `fail py.error("ValueError", "..")` |
| `PanicException` | `BloodTrap` |
| `py.detach(\|\| ..)` | `@py.Detach` on the whole operation |
| `#[derive(FromPyObject, IntoPyObject)]` | `@derive(py.FromPy, py.IntoPy)` |
| `Bound<'py, PyAny>` | `py.Object`, until the call returns |
| `Py<PyAny>` | `py.Kept`, from `keep`, until `release` |
| `Python::attach` | None: a layer that says `needs { py.Python }` has it |
| `#[pyclass]`, `#[pymethods]` | `@derive(py.Class)` on the type, `@derive(py.Methods)` on a service |
| `#[new]`, `#[getter]`, `#[setter]`, `#[classattr]` | `__new__`, `@py.Getter`, `@py.Setter`, `@py.Constant` |
| `&self`, `&mut self`, `Bound<'_, Self>` | `this: T`, `mut this: T`, `this: py.Of<T>` |
| `#[pyclass(extends=Base)]` | `@py.Class(base: "Base")`; `__new__` returns a value for each |
| `__traverse__`, `__clear__` | Not needed: Python's garbage collector sees every `py.Kept` |
| `maturin develop`, `maturin build` | `pip install -e .`, `pip wheel .` |
| `pyo3-stub-gen`, `experimental-inspect` | Nothing to add: every build writes type stubs |
