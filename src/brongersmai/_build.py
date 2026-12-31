"""Build a Blood package into a Python extension module with setuptools."""

import os
import re
import shutil
import subprocess
import sys
import textwrap
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from setuptools import Extension, errors
from setuptools.command.build_ext import build_ext as _build_ext

from brongersmai._stubs import stubs

BLOOD_VERSION = "0.0.26"
# Every one: what the extension may use is for its own `package.blood` to say.
_CAPABILITIES = ".Fs, .Net, .Process, .Env, .Stdio, .Tty, .Clock, .Random, .Db, .Scheduler"
# So that two extensions in one process never share symbols. macOS keeps them apart by itself.
_HIDE_SYMBOLS = ["-Wl,--exclude-libs,ALL"] if sys.platform == "linux" else []
_HERE = Path(__file__).parent
_SHIM = _HERE / "shim.c"
_ASYNC = _HERE / "_async.py"
_BRIDGE = _HERE / "py"
# Where a project gets a copy of the bridge, so that Blood's own tools find it there too.
_PROJECT_BRIDGE = Path("build/py")
_LICENCES = _HERE / "THIRD-PARTY-LICENSES.txt"
# The project's, next to `setup.py`: setuptools runs there.
_SETTINGS = Path("workspace.blood")
_LOCK = Path("package.lock")


class Error(Exception):
    """Base of every error this package raises."""


class BuildError(Error, errors.ExecError):
    """The extension could not be built."""


class BloodExtension(Extension):
    """An extension module written in Blood.

    `name` is the module's full Python name. `package` is the folder with the Blood package, relative to `setup.py`.
    `service` is the full name of the service that becomes the module, such as `word_count.Text`, and
    `submodules` maps the name of each submodule to its service. `classes` maps the full name of each type that becomes
    a class of the module to the service with its methods, or to `None`. A class comes after the one it derives from.
    Each service needs a layer called `Live`. `async_threads` is how many calls of `py.Async` functions can run at
    once: without it they share the threads of `asyncio.to_thread`.

    If there is a `workspace.blood` next to `setup.py`, the extension can use all that it lists: the project's other
    packages, and with `package.lock` those of others.
    """

    def __init__(
        self,
        name: str,
        package: str,
        service: str,
        *,
        submodules: Mapping[str, str] | None = None,
        classes: Mapping[str, str | None] | None = None,
        async_threads: int | None = None,
    ) -> None:
        self.blood_workspace = _workspace(Path(package), service.partition(".")[0])
        init = f"PyInit_{name.rpartition('.')[2]}"
        self.service = service
        self.submodules = dict(submodules or {})
        self.classes = dict(classes or {})
        units = 1 + len(self.classes) + len(self.submodules)
        macros: list[tuple[str, str | None]] = [
            ("BRONGERSMAI_INIT", init),
            ("BRONGERSMAI_UNITS", str(units)),
            ("BRONGERSMAI_ASYNC_THREADS", str(async_threads or 0)),
        ]
        super().__init__(
            name, sources=[], depends=self.blood_workspace.files(), define_macros=macros, py_limited_api=True
        )


class build_ext(_build_ext):  # noqa: N801  setuptools' own name, which the user passes to `cmdclass`
    """setuptools' `build_ext`, which also builds any `BloodExtension`. With `--debug`, Blood code gets symbols."""

    def run(self) -> None:
        """Build the extensions. A project with a workspace first gets the bridge, which `blood pkg lock` needs too."""
        if _SETTINGS.exists():
            shutil.rmtree(_PROJECT_BRIDGE, ignore_errors=True)
            shutil.copytree(_BRIDGE, _PROJECT_BRIDGE)
        super().run()

    def build_extension(self, ext: Extension) -> None:
        """Compile the Blood code to a static library, then let setuptools build the shim and link the two."""
        if isinstance(ext, BloodExtension):
            workspace = Path(self.build_temp) / f"{ext.name}-blood"
            write_workspace(workspace, ext)
            library = workspace / "glue.a"
            options = ["--dev", "--symbols"] if self.debug else ["--release"]
            _run_blood(workspace, "build", "glue", "--emit", "staticlib", *options, "-o", library.resolve())
            ext.sources = [str(workspace / _SHIM.name)]
            ext.extra_objects = [str(library)]
            ext.extra_link_args = [*ext.extra_link_args, *_HIDE_SYMBOLS]
            ext.depends = [*ext.depends, str(library)]
            # Python from python.org builds for both of macOS's processors, and Blood for one.
            self.compiler.compiler_so = _without_x86(self.compiler.compiler_so)
            self.compiler.linker_so = _without_x86(self.compiler.linker_so)
            self._write_companions(ext, workspace)
        super().build_extension(ext)

    def _write_companions(self, ext: BloodExtension, workspace: Path) -> None:
        """Write the type stubs and the licences next to the extension, in the folder where a package would be."""
        folder = self._companions(ext)
        folder.mkdir(parents=True, exist_ok=True)
        package = self.get_ext_fullname(ext.name)
        for name, text in stubs(package, _run_blood(workspace, "run", "glue.main").decode()).items():
            (folder / f"{name or '__init__'}.pyi").write_text(text, encoding="utf-8")
        (folder / "py.typed").touch()
        shutil.copy(_LICENCES, folder)

    def copy_extensions_to_source(self) -> None:
        """Copy the extensions into the project, for an editable install, and the type stubs with them."""
        super().copy_extensions_to_source()
        for ext in self.extensions:
            if isinstance(ext, BloodExtension):
                built = Path(self.build_lib, *self.get_ext_fullname(ext.name).split("."))
                shutil.copytree(built, self._companions(ext), dirs_exist_ok=True)

    def _companions(self, ext: BloodExtension) -> Path:
        return Path(self.get_ext_fullpath(ext.name)).parent / ext.name.rpartition(".")[2]

    def get_ext_filename(self, fullname: str) -> str:
        """Name the file so that every Python can import it: 3.15 adds its platform, which older ones don't know."""
        return re.sub(r"\.abi3[^.]*\.", ".abi3.", super().get_ext_filename(fullname))


def _without_x86(command: Sequence[str]) -> list[str]:
    return re.sub(r"-arch\0x86_64\0", "", "\0".join([*command, ""])).split("\0")[:-1]


@dataclass(frozen=True, slots=True, kw_only=True)
class _Workspace:
    """A Blood workspace: what its `workspace.blood` says, and the folders of its packages but the bridge."""

    settings: str
    packages: Mapping[str, Path]

    def files(self) -> list[str]:
        """Every file that a build of it reads."""
        files = [path for folder in self.packages.values() for path in folder.rglob("*")]
        return sorted(path.as_posix() for path in (_SETTINGS, _LOCK, *files) if path.is_file())


def _workspace(package: Path, name: str) -> _Workspace:
    """The project's own workspace, or one for only this package."""
    if not _SETTINGS.exists():
        return _Workspace(
            settings=f'Workspace {{ members: ["{name}", "{_PROJECT_BRIDGE}"] }}\n', packages={name: package}
        )
    settings = _SETTINGS.read_text(encoding="utf-8")
    patterns = re.findall(r'"([^"]+)"', "".join(re.findall(r"members:\s*\[(.*?)\]", settings, re.DOTALL)))
    folders = {path for pattern in patterns for path in Path().glob(pattern) if (path / "package.blood").is_file()}
    packages = {path.as_posix(): path for path in folders - {_PROJECT_BRIDGE}}
    return _Workspace(settings=settings, packages=packages)


def _with_glue(settings: str) -> str:
    """Add the generated package to a workspace, and our version of Blood in place of any other."""
    without = re.sub(r'toolchain:\s*"[^"]*",?', "", settings)
    return re.sub(r"members:\s*\[", f'toolchain: "{BLOOD_VERSION}"\n    members: ["glue", ', without)


def write_workspace(folder: Path, ext: BloodExtension) -> None:
    """Write everything Blood needs into `folder`: the bridge, the user's packages, and the code that joins them.

    They are copies because Blood refuses packages outside the workspace, and links to them.
    """
    shutil.rmtree(folder, ignore_errors=True)
    package = ext.service.partition(".")[0]
    services = [ext.service, *filter(None, ext.classes.values()), *ext.submodules.values()]
    layers = ", ".join(f"{service}.Live" for service in dict.fromkeys(services))
    units = [
        _module(layers, "", ext.service),
        *(_class(layers, name, service) for name, service in ext.classes.items()),
        *(_module(layers, name, service) for name, service in ext.submodules.items()),
    ]
    specs = ", ".join(unit.spec for unit in units)
    cases = f"\n{' ' * 24}".join(
        [
            *(f"{number} => {unit.dispatch}" for number, unit in enumerate(units)),
            "0xffff_fffe => py.internal.control(function, arguments)",
            f"_ => py.internal.spec([{specs}])",
        ]
    )
    hints = f"\n{' ' * 16}".join(unit.hints for unit in units)
    shutil.copytree(_BRIDGE, folder / _PROJECT_BRIDGE)
    for place, source in ext.blood_workspace.packages.items():
        shutil.copytree(source, folder / place)
    if _LOCK.exists():
        shutil.copy(_LOCK, folder)
    shutil.copy(_SHIM, folder)
    (folder / "glue").mkdir()
    files = {
        # As numbers, since C limits the length of a string.
        "async.h": f"static const char async_source[] = {{{', '.join(map(str, _ASYNC.read_bytes()))}, 0}};\n",
        _SETTINGS.name: _with_glue(ext.blood_workspace.settings),
        "glue/package.blood": f"""\
            Package {{
                name: "glue"
                src: "."
                deps: [
                    Dep {{ name: "py", allow_ffi: true }},
                    Dep {{ name: "{package}", allow_ffi: true, caps: [{_CAPABILITIES}] }},
                ]
                ffi: Ffi {{ symbols: ["brongersmai_*"] }}
            }}
            """,
        "glue/glue.blood": f"""\
            namespace glue

            /// Run an operation: the number of a module or a class in the high half, the function's in the low half.
            @export("brongersmai_dispatch")
            pub fn dispatch(operation: u64, arguments: u64) -> u64 {{
                provide {{ std.sys.Host, std.tasks.PoolTasks, py.Python }} {{
                    let function = operation & 0xffff_ffff
                    match operation >> 32 {{
                        {cases}
                    }}
                }}
            }}

            /// Run a call that Python can cancel until it returns.
            @export("brongersmai_dispatch_async")
            pub fn dispatch_async(operation: u64, arguments: u64) -> u64 {{
                provide {{ std.sys.Host, std.tasks.PoolTasks, py.Python }} {{
                    let function = operation & 0xffff_ffff
                    let source = try {{ py.internal.begin()? }} catch {{ py.Raised {{}} => return 0 }}
                    defer std.tasks.CancelSource.close(move source)
                    scope {{
                        let here = std.tasks.scope_token()
                        let watching = fork {{ py.internal.watch(source, here) }}
                        defer std.tasks.Task.join_ok(move watching)
                        // Nothing is left to watch for when the call returns.
                        defer source.cancel()
                        match operation >> 32 {{
                            {cases}
                        }}
                    }}
                }}
            }}
            """,
        "glue/stubs.blood": f"""\
            namespace glue

            /// Print what `_stubs.py` needs.
            pub fn main() needs {{ std.sys.Stdio }} fails {{ std.sys.IoError }} {{
                let known = py.Hints.new()
                let hints: Vec<str> = []
                {hints}
                std.sys.Stdio.write_out(py.internal.stub(known, [{specs}], hints))?
            }}
            """,
    }
    for name, text in files.items():
        (folder / name).write_text(textwrap.dedent(text))


@dataclass(frozen=True, slots=True, kw_only=True)
class _Unit:
    """The generated code for a module or a class."""

    dispatch: str
    spec: str
    hints: str


def _with(layers: str, service: str) -> str:
    """Run a service's operation. Those on a pipe get no layers, as Python runs them at any time."""
    call = f"provide {{ {layers} }} {{ {service}.Py.dispatch(function, arguments) }}"
    # The number is the first above `PART_BITS` in `shim.c`.
    return f"if function < 0x1_0000 {{ {call} }} else {{ {service}.Py.pipes(function, arguments) }}"


def _module(layers: str, name: str, service: str) -> _Unit:
    return _Unit(
        dispatch=_with(layers, service),
        spec=f'"module\\0{name}\\0", {service}.Py.spec()',
        hints=f"hints.push({service}.Py.hints(mut known))",
    )


def _class(layers: str, name: str, service: str | None) -> _Unit:
    """The operations of a class itself get no layers either."""
    own = f"{name}.Py.dispatch(function, arguments)"
    if service is None:
        return _Unit(dispatch=own, spec=f'{name}.Py.spec("")', hints=f'hints.push({name}.Py.hints(mut known, ""))')
    return _Unit(
        # The number is `FIRST` in `class.blood`.
        dispatch=f"if function < 0x1000_0000 {{ {_with(layers, service)} }} else {{ {own} }}",
        spec=f"{name}.Py.spec({service}.Py.spec())",
        hints=f"let own = {service}.Py.hints(mut known)\n{' ' * 16}hints.push({name}.Py.hints(mut known, own))",
    )


def _run_blood(workspace: Path, *arguments: str | Path) -> bytes:
    blood = shutil.which("blood")
    if blood is None:
        raise BuildError(f"the Blood compiler is not on PATH: install Blood {BLOOD_VERSION}")
    # Blood builds for recent processors by default, which would crash on others that a wheel says it supports.
    environment = {"BLOOD_CPU": "generic", **os.environ}
    done = subprocess.run([blood, *arguments], cwd=workspace, env=environment, check=False, stdout=subprocess.PIPE)
    if done.returncode != 0:
        raise BuildError("the Blood code did not compile: the compiler's messages are above")
    return done.stdout
