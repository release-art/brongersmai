import subprocess
from pathlib import Path

from setuptools import Extension, setup
from setuptools.command.build_ext import build_ext


class BloodBuild(build_ext):
    def build_extension(self, ext):
        lib = Path(self.build_temp, "libdemo.a").resolve()
        lib.parent.mkdir(parents=True, exist_ok=True)
        command = ["blood", "build", "demo", "--emit", "staticlib", "--release", "-o", str(lib)]
        subprocess.run(command, cwd="workspace", check=True)
        ext.extra_objects.append(str(lib))
        super().build_extension(ext)


setup(
    name="demo",
    version="0.0.1",
    cmdclass={"build_ext": BloodBuild},
    ext_modules=[Extension("demo", ["shim.c"], py_limited_api=True)],
    options={"bdist_wheel": {"py_limited_api": "cp311"}},
)
