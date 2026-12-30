# brongersmai

Write Python extension modules in [Blood](https://github.com/anomalyco/blood): functions, classes, type stubs and wheels.
If you know PyO3, start with [docs/from-pyo3.md](docs/from-pyo3.md). [PLAN.md](PLAN.md) says why it is built this way, and what is still to come.

Blood is pre-alpha and says not to use it in production. The same goes for this.

## Install

You need:

- macOS 15 or later on Apple silicon, or Linux on x86-64 or arm64 with glibc 2.27 or later.
- Python 3.11 or later.
- A C compiler: the Xcode command line tools, or clang 16 or later on Linux.
- Blood 0.0.26, exactly. [install-blood.sh](examples/word-count/install-blood.sh) downloads it.

brongersmai isn't on PyPI yet, so install it from a checkout: `pip install path/to/brongersmai`. It is only needed to build an
extension. Those who install your wheels need neither it nor Blood.

## A first extension

[examples/word-count](examples/word-count) is a complete one, and a template for your own. The Blood code:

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

With `blood` on the path, `pip install .` builds and installs it. Until brongersmai is on PyPI, first run
`pip install "setuptools>=80"` and add `--no-build-isolation`.

- **Types.** All of Blood's integers up to 64 bits, `f32`, `f64`, `bool`, `str`, `std.bytes.Bytes`, `Option`, `()`, `Vec`,
  `Set`, `Map`, `Box` and tuples of up to 6. A `Vec` takes any sequence. A number that doesn't fit is an `OverflowError`.
  [Your own types](#your-own-types) work too.
- **Parameters.** `@py.Module(..)` on a parameter takes `default` (Python source, such as `"None"`),
  `positional_only: true` and `keyword_only: true`. `args: true` makes a `Vec` take all other arguments, like `*args`,
  and `kwargs: true` makes a `Map` take the other keyword arguments, like `**kwargs`.
- **Errors.** Each type in `fails { .. }` becomes an exception class in the module, with `Show` as its message. The class
  derives from `Exception`, or from the built-in named by `@py.Module(base: "ValueError")` on the type.
- **The GIL.** `@py.Detach` on an operation runs it with the GIL released.
- **Files, clocks, threads.** A layer that says `needs { std.sys.Fs }` gets them, as in any Blood program. A forked task
  can't use Python: the compiler refuses it.
- **Submodules.** `BloodExtension(..., submodules={"name": "package.Service"})`.

**Crashes leak.** A crash in Blood code, such as reading outside an array, raises the module's `BloodTrap` and Python goes on.
But the memory that the call had allocated is never freed. Treat a `BloodTrap` as a bug to fix, and use `fails` for errors
you expect. Like `KeyboardInterrupt`, it isn't an `Exception`, so `except Exception` lets it through.

### Your own types

`@derive(py.FromPy)` and `@derive(py.IntoPy)` convert your structs and enums. Their fields need the same.

```blood
@derive(py.FromPy, py.IntoPy)
pub enum Shape {
    Empty,                               // "Empty"
    Size(f64, f64),                      // (1.0, 2.0)
    Circle { center: Point, radius: f64 }, // an object with these attributes; a dict when returned
}
```

- **A struct** is read from an object's attributes, and becomes a dict. `@py.FromPy(keys: true)` on it reads a dict instead.
- **An enum** takes the first variant that fits. A variant with one unnamed field is that field's value.
- **Names.** `@py.FromPy(name: "class")` on a field gives its name in Python, and `@py.IntoPy(name: "class")` likewise.
- **By hand.** Implement `py.FromPy` and `py.IntoPy`, which convert from and to a `py.Val`.

### Python objects

`py.Object` is any Python object. A layer that uses one says `needs { py.Python }`, and `fails { py.Raised }` lets an
exception through to the caller.

```blood
fn total(prices: py.Object) -> f64 fails { py.Raised } {
    let sum: f64 = 0.0
    let items = prices.method("values", ())?.iter()?
    while items.next()? is .Some(item) { sum = sum + py.frame { => item.attribute("amount")?.to<f64>()? }? }
    sum
}
```

- **Use it** with `attribute`, `at` (`o[key]`), `call`, `method`, `iter`, `len`, `text`, and `to`, which converts it.
  `py.Object.of(value)` makes one.
- **Get to Python** with `py.import_module("os.path")`, `py.builtin("len")` and `py.eval("a + 1", names)`.
- **Exceptions.** `fail py.error("ValueError", "too long")` raises one. In a `catch`, `py.caught()` is the exception.
- **Lifetime.** Objects are released when the call from Python returns. In a long loop, `py.frame { => .. }` releases
  those made inside it. `keep` makes an object outlive the call, until you `release` it. Using an object too late is a
  `ReferenceError`, never a crash.

### Classes

`@derive(py.Class)` makes a struct or an enum a Python class. Its methods are in a service with `@derive(py.Methods)`, and
`setup.py` lists both: `BloodExtension(..., classes={"shop.Basket": "shop.BasketMethods"})`.

```blood
@derive(py.Class)
pub struct Basket {
    @py.Class(get: true, set: true)
    pub owner: str,
    pub prices: Vec<f64>,
}

@derive(py.Methods)
pub service BasketMethods {
    fn __new__(owner: str) -> Basket
    fn add(mut this: Basket, price: f64)
    @py.Getter
    fn total(this: Basket) -> f64
    fn __len__(this: Basket) -> u64
}
```

- **The first parameter decides.** `this` makes a method, and `mut this` one that changes the value. `class` makes a class
  method. Anything else is a static method.
- **Attributes.** `get` and `set` on a field, `@py.Getter`, `@py.Setter` and `@py.Deleter` on a method (its name without
  `set_` or `delete_`), or `@py.Constant` for one of the class.
- **Operators and protocols** have Python's own names: `__add__`, `__eq__`, `__iter__`, `__enter__` and so on. `__next__`
  can return an `Option`, where `None` ends the loop.
- **Settings.** `@py.Class(..)` on the type takes `name`, `base`, `dict: true` for any attribute, and `weakref: true`.
- **Subclassing.** `base` is a class of the module or a built-in one, such as `"dict"`. If the base is yours too, `__new__`
  returns a tuple with a value for each: `(Dog { .. }, Animal { .. })`. Python code can derive from your classes.
- **Enums.** Variants are attributes of the class. If any has fields, each is a subclass whose constructor takes them, and
  `match` works.
- **Copies.** A parameter of your type gets a copy of the value, and a result becomes a new instance. `py.Of<Basket>` is
  the instance itself, with `value`, `update` and `object`.
- **Python objects in a value** are `py.Kept`, from `keep`. The garbage collector sees them, and nobody has to release them.
  A struct or enum of yours that has one, and is only a part of a class, needs an `impl py.Holds` that lists them: without
  it, the build fails.
- **Errors** of methods take their base from `@py.Methods(base: "ValueError")`. An error that a module's functions raise
  too needs the same `base` in `@py.Module(..)`, or the import fails.
- **One use at a time.** While a method runs, its instance's value is out on loan. Using the same instance from Python code
  that the method calls raises `RuntimeError: already borrowed`, even if both only read. A `BloodTrap` in a method leaves the
  instance that way for good.

### Type stubs

Every build writes type stubs for the extension, with your names, defaults and docs, so editors and type checkers know it.
They are in the wheel, and an editable install puts them in the project.

- Arguments are typed by what they accept, and results by what they are: a `Vec<i64>` parameter is `Sequence[int]`, and a
  `Vec<i64>` result is `list[int]`. A `Map` parameter is a `Mapping`, though only a dict will do.
- `py.Object` is `object` as a parameter and `Any` as a result.
- For a conversion by hand, `fn hint(mut known: py.Hints) -> str` in the `impl` gives the type, such as `"datetime.date"`.

### Wheels

`pip wheel .` makes one wheel for Python 3.11 and every later version. For wheels that work on other people's machines, use
[cibuildwheel](https://cibuildwheel.pypa.io): the example has its settings and a GitHub workflow.

- **Processors.** An extension runs on every processor of its kind. Set `BLOOD_CPU=native` for a faster one that may only
  run on yours.
- **Licences.** Each wheel holds code from Blood and brongersmai, so the build adds `THIRD-PARTY-LICENSES.txt` for them.

### Known limits

- A `BloodTrap` leaks the memory of its call, and a method that ends in one leaves its instance unusable.
- An instance can't be used twice at once, even if both uses only read.
- Classes go in the main module, not in submodules. One type can't be both a class and a `py.FromPy` or `py.IntoPy`.
- A result can hold about 65,000 new instances. With `py.Of` there is no such limit.
- The GIL is released for a whole function, not for a part of one.
- There is no Windows, macOS x86-64, free-threaded Python, buffer protocol, `async` functions, or Python embedded in a
  Blood program.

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
