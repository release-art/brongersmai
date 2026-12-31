# User guide

How to write a Python extension in Blood, from one function to classes, async and wheels. The Blood code here is one package
called `shop`, which our tests build and run. Its `setup.py` says what becomes what in Python:

```python
from setuptools import setup

from brongersmai import BloodExtension, build_ext

setup(
    ext_modules=[
        BloodExtension(
            "shop",  # the module's name in Python
            package="shop",  # the folder with the Blood package
            service="shop.Prices",
            submodules={"shapes": "shop.Shapes", "orders": "shop.Orders", "suppliers": "shop.Suppliers"},
            classes={"shop.Basket": "shop.BasketMethods"},
        )
    ],
    cmdclass={"build_ext": build_ext},
)
```

[examples/word-count](../examples/word-count) has the other files that a project needs. Copy it to start your own.

## Functions

A `service` with `@derive(py.Module)` is a Python module, and its layer called `Live` is the code.

```blood
namespace shop

/// The price is negative.
@derive(Show, Copy)
@py.Module(base: "ValueError")
pub struct NegativePrice { price: f64 }

/// What things cost.
@derive(py.Module)
pub service Prices {
    /// Add tax to a price.
    fn with_tax(price: f64, @py.Module(default: "0.2") rate: f64) -> f64 fails { NegativePrice }
}

pub layer Prices.Live: Prices {
    fn with_tax(price: f64, rate: f64) -> f64 fails { NegativePrice } {
        if price < 0.0 { fail NegativePrice { price } }
        price * (1.0 + rate)
    }
}
```

```pycon
>>> import shop
>>> shop.with_tax(100, rate=0.5)
150.0
>>> help(shop.with_tax)
Help on built-in function with_tax in module shop:
<BLANKLINE>
with_tax(price, rate=0.2)
    Add tax to a price.
<BLANKLINE>
>>> try:
...     shop.with_tax(-1)
... except ValueError as error:
...     type(error)
<class 'shop.NegativePrice'>
```

**Types.** These work as parameters and results. A number that doesn't fit is an `OverflowError`.

| Blood | Python |
|---|---|
| Integers up to 64 bits, `f32`, `f64`, `bool` | `int`, `float`, `bool` |
| `str`, `std.bytes.Bytes` | `str`, `bytes`, copied |
| `Option<T>`, `()` | the value or `None`, `None` |
| `Vec<T>` | any sequence but a `str`; a `list` as a result |
| `Set<T>`, `Map<K, V>`, tuples of up to 6 | `set`, `dict`, `tuple` |
| `Box<T>` | what `T` is |
| A type with a rule, `type Sides = u32 where self >= 3` | as the type it refines; [breaking the rule](#types-with-a-rule) is a `ValueError` |
| [Your own types](#your-own-types), [`py.Object`](#python-objects), [classes](#classes) | |

**Parameters.** Settings go in `@py.Module(..)` in front of the parameter:

- `default: "None"` is any Python expression, as a string.
- `positional_only: true` and `keyword_only: true` are Python's `/` and `*`.
- `args: true` on a `Vec` and `kwargs: true` on a `Map` are `*args` and `**kwargs`.

**Errors.** Each type in `fails { .. }` becomes an exception class of the module, and `Show` gives its message. It derives from
`Exception`, unless `base` names another built-in one.

**Crashes.** A crash in Blood code, such as reading outside an array, raises the module's `BloodTrap` and Python goes on. The
memory that the call had allocated is never freed, so treat a `BloodTrap` as a bug, and use `fails` for errors you expect.
Like `KeyboardInterrupt`, it isn't an `Exception`: `except Exception` lets it through.

**Threads.** `@py.Detach` on a function releases the GIL while it runs, so other Python threads go on. It can't use Python
meanwhile: that is a `RuntimeError`, and the compiler refuses it in a layer without [`py.Python`](#python-objects) and in any
forked task.

**Files, clocks and the network.** A layer that says `needs { std.sys.Fs }` gets them, as in any Blood program.

## Your own types

`@derive(py.FromPy)` makes a struct or enum from Python objects, and `@derive(py.IntoPy)` does the reverse. The types of the
fields need the same.

```blood
@derive(py.FromPy, py.IntoPy, Copy)
pub struct Point { x: f64, y: f64 }

@derive(py.FromPy, py.IntoPy, Copy)
pub enum Shape {
    Empty,
    Size(f64, f64),
    Circle { center: Point, radius: f64 },
}

pub type Sides = u32 where self >= 3

/// Shapes, as plain Python data.
@derive(py.Module)
pub service Shapes {
    fn area(shape: Shape) -> f64
    /// The angle in each corner of a regular polygon.
    fn corner(sides: Sides) -> f64
    fn unit() -> Shape
}

pub layer Shapes.Live: Shapes {
    fn area(shape: Shape) -> f64 {
        match shape {
            .Empty => 0.0
            .Size(width, height) => width * height
            .Circle { radius, .. } => 3.0 * radius * radius // near enough
        }
    }
    fn corner(sides: Sides) -> f64 {
        let count: u32 = sides
        180.0 - 360.0 / count.to_f64()
    }
    fn unit() -> Shape { .Circle { center: Point { x: 0.0, y: 0.0 }, radius: 1.0 } }
}
```

```pycon
>>> shop.shapes.area("Empty"), shop.shapes.area((2, 3))
(0.0, 6.0)
>>> shop.shapes.unit()
{'center': {'x': 0.0, 'y': 0.0}, 'radius': 1.0}
```

- **A struct** is read from an object's attributes, and becomes a dict. With `@py.FromPy(keys: true)` it is read from a dict.
- **An enum** takes the first variant that fits. A variant without fields is its name, one with a single unnamed field is that
  field's value, and one with several is a tuple.
- **Another name in Python:** `@py.FromPy(name: "class")` and `@py.IntoPy(name: "class")` on the field.
- **By hand:** implement `py.FromPy` and `py.IntoPy`, which convert from and to a `py.Val`. Add
  `fn hint(mut known: py.Hints) -> str` to give the type for the [stubs](#type-stubs), such as `"datetime.date"`.

### Types with a rule

Blood checks the rule of a type such as `Sides` for you: in parameters, results, attributes and the fields of your types.

```pycon
>>> shop.shapes.corner(4)
90.0
>>> shop.shapes.corner(2)
Traceback (most recent call last):
ValueError: argument 'sides': expected Sides (self >= 3)
```

Inside a container, as in `Vec<Sides>` or `Option<Sides>`, the type needs `py.FromPy` and `py.IntoPy` by hand, as Blood can't derive
them for it. They are used only there:

```blood
impl py.FromPy for Sides {
    fn from_val(move v: py.Val) -> Sides fails { py.Mismatch } {
        Sides.check(py.FromPy.from_val<u32>(move v)?) ?? fail py.Mismatch.Value("too few sides")
    }
}
```

## Python objects

`py.Object` is any Python object. A layer that uses one says `needs { py.Python }`, and `fails { py.Raised }` lets a Python
exception through to the caller.

```blood
/// Orders, which can be any Python objects with an `amount`.
@derive(py.Module)
pub service Orders {
    fn total(orders: py.Object) -> f64 fails { py.Raised }
}

pub layer Orders.Live: Orders needs { py.Python } {
    fn total(orders: py.Object) -> f64 fails { py.Raised } {
        let sum: f64 = 0.0
        let items = orders.iter()?
        while items.next()? is .Some(item) {
            let amount: f64 = item.attribute("amount")?.to()?
            sum = sum + amount
        }
        sum
    }
}
```

```pycon
>>> from types import SimpleNamespace as Order
>>> shop.orders.total([Order(amount=2), Order(amount=0.5)])
2.5
>>> shop.orders.total([None])
Traceback (most recent call last):
AttributeError: 'NoneType' object has no attribute 'amount'
```

| To do this | Write |
|---|---|
| `o.name`, `o[key]` | `o.attribute("name")?`, `o.at(key)?`, and `set_attribute`, `set_at` |
| `o(1, "two")`, `o.name(1)` | `o.call((1, "two"))?`, `o.method("name", (1,))?` |
| Convert from Python, and to it | `o.to<i64>()?`, `py.Object.of(value)?` |
| `import os.path`, `len`, an expression | `py.import_module("os.path")?`, `py.builtin("len")?`, `py.eval("a + 1", names)?` |
| Raise an exception | `fail py.error("ValueError", "too long")` |
| See what was raised, in a `catch` | `py.caught()` |

**Lifetime.** You never count references. An object is released when the call from Python returns. Two functions change that:

- `py.frame { => .. }` releases the objects made inside it at its end. Use it in a loop that makes millions.
- `keep` returns a `py.Kept`, which outlives the call until you `release` it.

Using an object too late is a `ReferenceError`, never a crash.

## Classes

`@derive(py.Class)` makes a struct or enum a Python class. Its methods are in a service with `@derive(py.Methods)`.

```blood
/// What a customer wants to buy.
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

pub layer BasketMethods.Live: BasketMethods {
    fn __new__(owner: str) -> Basket { Basket { owner: owner.clone(), prices: [] } }
    fn add(mut this: Basket, price: f64) { this.prices.push(price) }
    fn total(this: Basket) -> f64 {
        let sum: f64 = 0.0
        for price in this.prices { sum = sum + price }
        sum
    }
    fn __len__(this: Basket) -> u64 { this.prices.len() }
}
```

```pycon
>>> basket = shop.Basket("Ada")
>>> basket.add(1.5)
>>> basket.add(2)
>>> basket.owner, basket.total, len(basket)
('Ada', 3.5, 2)
```

**The first parameter decides** what a function is: `this` makes a method, `mut this` one that changes the value, and `class` a
class method. With anything else it is a static method.

**Attributes** come from `get` and `set` on a field, or from `@py.Getter`, `@py.Setter` and `@py.Deleter` on a method. A setter is
called `set_total`, and a deleter `delete_total`. `@py.Constant` makes an attribute of the class.

**Operators and protocols** have Python's own names, such as `__add__`, `__eq__`, `__iter__` and `__enter__`. `__next__` can
return an `Option`, where `None` ends the loop.

**Copies.** A parameter of your type gets a copy of the value, and a result becomes a new instance. Take a `py.Of<Basket>` for the
instance itself, with `value`, `update` and `object`.

**One use at a time.** While a method runs, its instance is on loan. If the method calls Python code that uses the same instance,
that raises `RuntimeError: already borrowed`, even if both only read. After a `BloodTrap` in a method the instance stays that way.

**Settings** go in `@py.Class(..)` on the type: `name`, `base`, `dict: true` for any attribute, and `weakref: true`.

**Subclassing.** `base` is a class of the module or a built-in one, such as `"dict"`. If the base is yours too, `__new__` returns
a value for each: `(Dog { .. }, Animal { .. })`. List the base first in `setup.py`. Python code can derive from your classes.

**Enums.** Variants are attributes of the class. If any has fields, each variant is a subclass whose constructor takes them, and
`match` works.

**Python objects in a value** are `py.Kept`. The garbage collector sees them, and they are released with the instance. If a struct
or enum that is only a part of a class has one, implement `py.Holds` to list them: without it, the build fails.

**Errors** of methods take their base from `@py.Methods(base: "ValueError")`. If the module's functions raise the same error, give
it the same `base` in `@py.Module(..)`, or the import fails.

## Async

`@py.Async` makes a function that Python awaits. It stays ordinary Blood code that may wait: it runs on another thread, with the
GIL released as by `@py.Detach`.

```blood
/// What suppliers charge.
@derive(py.Module)
pub service Suppliers {
    /// Ask a supplier for the price of something.
    @py.Async
    fn ask(item: str) -> f64 fails { std.tasks.Cancelled }
    /// A supplier's price list.
    @py.Async
    fn prices(count: u64, out: std.sync.Sink<f64>)
    @py.Async
    fn total(prices: std.sync.Receiver<f64>) -> f64
}

pub layer Suppliers.Live: Suppliers needs { std.tasks.Tasks } {
    fn ask(item: str) -> f64 fails { std.tasks.Cancelled } {
        std.tasks.sleep(std.time.millis(10))? // suppliers are slow
        1.5
    }
    fn prices(count: u64, out: std.sync.Sink<f64>) {
        for i in 0..count { if out.send(0.5 + i.to_f64()) is .Err(_) { return } }
    }
    fn total(prices: std.sync.Receiver<f64>) -> f64 {
        let sum: f64 = 0.0
        while true { sum = sum + (prices.recv() ?? break) }
        sum
    }
}
```

```pycon
>>> import asyncio
>>> async def main():
...     async with asyncio.timeout(5):
...         print(await asyncio.gather(shop.suppliers.ask("tea"), shop.suppliers.ask("milk")))
...     print([price async for price in shop.suppliers.prices(3)])
...     print(await shop.suppliers.total(shop.suppliers.prices(3)))
>>> asyncio.run(main())
[1.5, 1.5]
[0.5, 1.5, 2.5]
4.5
```

**Generators.** With a parameter of type `std.sync.Sink<T>`, which Python doesn't see, the function is an asynchronous generator
of what it sends there. When Python wants no more, `send` fails: return then.

**Input streams.** A parameter of type `std.sync.Receiver<T>` takes any asynchronous iterable, such as an upload. `recv` fails at
the end of the stream. About 64 values wait on either side, so a slow reader slows the writer down.

**Cancelling.** If Python cancels the call, or its time is up, whatever the function waits for fails with `Cancelled` or the like.
Python waits until the function returns. A loop that never waits must check `std.tasks.scope_cancelled()` itself.

**Broken streams.** If an input stream raises an exception, the call is cancelled, and Python gets that exception whatever the
function returns. `recv` fails then too, so check `std.tasks.scope_cancelled()` after the last value before you save anything.

**Threads.** Calls share the threads of `asyncio.to_thread`, of which there are few. `async_threads=64` in `BloodExtension` gives
the extension that many of its own. A call with a stream always has its own.

**Methods** can be `@py.Async` too, also `__anext__`, `__aenter__` and `__aexit__`. With `this` a method gets a copy of the value,
so calls overlap. With `mut this` the instance is on loan until the call ends.

**Limits.** It works with asyncio only. `inspect.iscoroutinefunction` says no to these functions: wrap one in an `async def` for a
framework that asks. A crash is raised up to 0.1 s late.

## Other packages

List the project's packages in a `workspace.blood` next to `setup.py`, with `build/py`: that is the `py` package, which every build
puts there.

```text
Workspace { members: ["shop", "libs/*", "build/py"] }
```

- **Blood's tools** then work in the project, after its first build: `blood check`, `blood test` and the like.
- **Your own packages,** such as those in `libs/`, can be in `deps` of the extension's `package.blood`.
- **Blood's packages and other people's** too, such as `Dep { name: "regex", source: .Blood }`. Run `blood pkg lock` after a change, and
  commit the `package.lock`.
- **Grants** go in `workspace.blood`. `blood pkg add http` prints those that `http` needs.

An extension is always built with the Blood version that brongersmai needs, whatever `toolchain` says.

## Type stubs

Every build writes type stubs with your names, defaults and docs, so editors and type checkers know the extension. They are in the
wheel, and an editable install puts them in the project.

Arguments are typed by what they accept, and results by what they are: `Vec<i64>` is `Sequence[int]` as a parameter and
`list[int]` as a result. `py.Object` is `object` and `Any`. A `Map` parameter is a `Mapping`, though only a dict will do.

## Wheels

`pip wheel .` makes one wheel for Python 3.11 and every later version. For wheels that work on other people's machines, use
[cibuildwheel](https://cibuildwheel.pypa.io): the example has its settings and a GitHub workflow.

- **Processors.** A wheel runs on every processor of its kind. Set `BLOOD_CPU=native` for a faster build that may only run on
  yours.
- **Licences.** An extension contains code from Blood and brongersmai, so the build adds `THIRD-PARTY-LICENSES.txt`.

## Limits

- Classes go in the main module, not in submodules. One type can't be both a class and a `py.FromPy` or `py.IntoPy`.
- A result can hold about 65,000 new instances. With `py.Of` there is no such limit.
- The GIL is released for a whole function, not for a part of one.
- Blood code can't await a Python coroutine. Give the function an input stream instead.

[From PyO3](from-pyo3.md#not-here) lists what isn't there at all.
