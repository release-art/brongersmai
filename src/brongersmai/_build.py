"""Build a Blood package into a Python extension module with setuptools."""

import re
import shutil
import subprocess
import sys
import textwrap
from collections.abc import Mapping, Sequence
from pathlib import Path

from setuptools import Extension, errors
from setuptools.command.build_ext import build_ext as _build_ext

BLOOD_VERSION = "0.0.26"
# Every one: what the extension may use is for its own `package.blood` to say.
_CAPABILITIES = ".Fs, .Net, .Process, .Env, .Stdio, .Tty, .Clock, .Random, .Db, .Scheduler"
# So that two extensions in one process never share symbols. macOS keeps them apart by itself.
_HIDE_SYMBOLS = ["-Wl,--exclude-libs,ALL"] if sys.platform == "linux" else []
_HERE = Path(__file__).parent
_SHIM = _HERE / "shim.c"
_BRIDGE = _HERE / "py"


class Error(Exception):
    """Base of every error this package raises."""


class BuildError(Error, errors.ExecError):
    """The extension could not be built."""


class BloodExtension(Extension):
    """An extension module written in Blood.

    `name` is the module's full Python name. `package` is the folder with the Blood package, relative to `setup.py`.
    `service` is the full name of the service that becomes the module, such as `word_count.Text`, and
    `submodules` maps the name of each submodule to its service. Each service needs a layer called `Live`.
    """

    def __init__(self, name: str, package: str, service: str, *, submodules: Mapping[str, str] | None = None) -> None:
        files = sorted(path.as_posix() for path in Path(package).rglob("*") if path.is_file())
        init = f"PyInit_{name.rpartition('.')[2]}"
        super().__init__(
            name, sources=[], depends=files, define_macros=[("BRONGERSMAI_INIT", init)], py_limited_api=True
        )
        self.package = Path(package)
        self.services = {"": service, **(submodules or {})}


class build_ext(_build_ext):  # noqa: N801  setuptools' own name, which the user passes to `cmdclass`
    """setuptools' `build_ext`, which also builds any `BloodExtension`. With `--debug`, Blood code gets symbols."""

    def build_extension(self, ext: Extension) -> None:
        """Compile the Blood code to a static library, then let setuptools build the shim and link the two."""
        if isinstance(ext, BloodExtension):
            workspace = Path(self.build_temp) / f"{ext.name}-blood"
            write_workspace(workspace, ext)
            library = workspace / "glue.a"
            _run_blood(workspace, ["--dev", "--symbols"] if self.debug else ["--release"], library)
            ext.sources = [str(workspace / _SHIM.name)]
            ext.extra_objects = [str(library)]
            ext.extra_link_args = [*ext.extra_link_args, *_HIDE_SYMBOLS]
            ext.depends = [*ext.depends, str(library)]
            # Python from python.org builds for both of macOS's processors, and Blood for one.
            self.compiler.compiler_so = _without_x86(self.compiler.compiler_so)
            self.compiler.linker_so = _without_x86(self.compiler.linker_so)
        super().build_extension(ext)

    def get_ext_filename(self, fullname: str) -> str:
        """Name the file so that every Python can import it: 3.15 adds its platform, which older ones don't know."""
        return re.sub(r"\.abi3[^.]*\.", ".abi3.", super().get_ext_filename(fullname))


def _without_x86(command: Sequence[str]) -> list[str]:
    return re.sub(r"-arch\0x86_64\0", "", "\0".join([*command, ""])).split("\0")[:-1]


def write_workspace(folder: Path, ext: BloodExtension) -> None:
    """Write everything Blood needs into `folder`: the bridge, the user's package, and the code that joins them.

    They are copies because Blood refuses packages outside the workspace, and links to them.
    """
    shutil.rmtree(folder, ignore_errors=True)
    package = ext.services[""].partition(".")[0]
    layers = ", ".join(f"{service}.Live" for service in ext.services.values())
    shutil.copytree(_BRIDGE, folder / "py")
    shutil.copytree(ext.package, folder / package)
    shutil.copy(_SHIM, folder)
    (folder / "glue").mkdir()
    files = {
        "workspace.blood": f"""\
            Workspace {{
                members: ["py", "{package}", "glue"]
                toolchain: "{BLOOD_VERSION}"
            }}
            """,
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

            /// Run an operation: the module's number in the high half, the function's in the low half.
            @export("brongersmai_dispatch")
            pub fn dispatch(operation: u64, arguments: u64) -> u64 {{
                provide {{ std.sys.Host, std.tasks.PoolTasks, py.Python, {layers} }} {{
                    match operation >> 32 {{
                        {_cases(ext.services)}
                        _ => py.internal.spec([{_specs(ext.services)}])
                    }}
                }}
            }}
            """,
    }
    for name, text in files.items():
        (folder / name).write_text(textwrap.dedent(text))


def _cases(services: Mapping[str, str]) -> str:
    cases = (
        f"{number} => {service}.Py.dispatch(operation & 0xffff_ffff, arguments)"
        for number, service in enumerate(services.values())
    )
    return f"\n{' ' * 24}".join(cases)


def _specs(services: Mapping[str, str]) -> str:
    return ", ".join(f'("{name}", {service}.Py.spec())' for name, service in services.items())


def _run_blood(workspace: Path, options: list[str], library: Path) -> None:
    blood = shutil.which("blood")
    if blood is None:
        raise BuildError(f"the Blood compiler is not on PATH: install Blood {BLOOD_VERSION}")
    command = [blood, "build", "glue", "--emit", "staticlib", *options]
    if subprocess.run([*command, "-o", library.resolve()], cwd=workspace, check=False).returncode != 0:
        raise BuildError("the Blood code did not compile: the compiler's messages are above")
