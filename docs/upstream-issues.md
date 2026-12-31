# Issues to report to Blood

Ready to post once the bindings are open source. Each was searched for in Blood's issues, open and closed, and isn't
there yet. All were seen with v0.0.26.

## `--dev --symbols` crashes or hangs the compiler in about 1 build in 5 on Linux arm64

A package with one function, built with a new cache each time:

```blood
// workspace.blood
Workspace { members: ["hello"] }

// hello/package.blood
Package {
    name: "hello"
    src: "."
    caps: []
    ffi: Ffi { symbols: ["hello_add"] }
}

// hello/hello.blood
namespace hello

@export("hello_add")
pub fn add(a: u64, b: u64) -> u64 { a + b }
```

```bash
for i in $(seq 40); do
    rm -rf /tmp/cache
    XDG_CACHE_HOME=/tmp/cache timeout 15 blood build hello --emit staticlib --dev --symbols -o /tmp/hello.a || echo bad
done
```

Most failures are `blood crash: SIGSEGV (signal 11)` at an address that differs each time. A few builds use one
processor for ever. Ubuntu 24.04, clang 18.1.3, in Docker on Apple silicon.

| Options | Failed |
|---|---|
| `--dev --symbols` | 11 of 40 |
| `--symbols --opt=0` | 5 of 24 |
| `--dev --symbols`, `BLOOD_DEV_BACKEND=llvm` | 6 of 31 |
| `--emit cdylib --dev --symbols` | 8 of 40 |
| `--dev` | 0 of 40 |
| `--release --symbols` | 0 of 40 |
| `--dev --symbols` on Linux x86-64, emulated | 0 of 45 |

On a larger package one job (`BLOOD_JOBS=1`) failed as well. We have never seen it on macOS arm64.

*For us:* only an extension built with `--debug` on Linux arm64 is affected. Run the build again.

## Let `@derive` work on a refined type

```blood
namespace app

@derive(std.Json)
pub type Month = u8 where self >= 1 && self <= 12

@derive(std.Json)
pub struct Year { months: Vec<Month> }
```

`blood check` answers `` `@derive` is not supported on a refined `type`: write `impl Trait for Month { ... }` by hand ``. A field
`m: Month` works, as a derive finds the rule in `Field.refined`. In a container the type needs its own impl, and each is the same few
lines: read the base, check the rule, or fail with its name.

Derives already know all they need: `std.meta.DefShape.Refined` has the base, the name, the rule and `holds`. Could `@derive` accept
such a type, and leave it to each deriver to refuse?

*For us:* `Vec<Month>` as a parameter needs `py.FromPy` for `Month` by hand.
