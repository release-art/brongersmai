"""The example, installed as its user would install it."""

import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

from tests.conftest import ROOT


@pytest.mark.usefixtures("blood")
def test_the_word_count_example_installs_with_pip_and_passes_its_tests(tmp_path: Path) -> None:
    example, environment = tmp_path / "example", tmp_path / "environment"
    shutil.copytree(ROOT / "examples/word-count", example)

    def python(*arguments: str | Path) -> None:
        subprocess.run([environment / "bin/python", *arguments], cwd=example, check=True)

    subprocess.run([sys.executable, "-m", "venv", environment], check=True)
    python("-m", "pip", "uninstall", "--yes", "setuptools")  # the old one that Python 3.11 puts there
    # Lend it our development packages, so that nothing is downloaded. What it installs itself comes first.
    installed = Path(sysconfig.get_path("purelib", vars={"base": str(environment)}))
    (installed / "borrowed.pth").write_text(sysconfig.get_path("purelib"))
    install = ("-m", "pip", "install", "--no-index", "--no-build-isolation", "--no-deps", "--force-reinstall")
    python(*install, ROOT)
    python(*install, ".")
    python("-m", "pytest", "--import-mode=importlib", "-p", "no:cacheprovider", "-c", os.devnull, "tests")
