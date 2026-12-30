"""The code in the docs: each file's Blood code is built as one package, and its Python sessions are run."""

import doctest
import re
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

from brongersmai import BloodExtension

from tests.conftest import ROOT, build, write_package


@pytest.mark.parametrize(
    ("file", "name", "service", "submodules", "classes"),
    [
        ("README.md", "word_count", "Text", {}, {}),
        (
            "docs/guide.md",
            "shop",
            "Prices",
            {"shapes": "shop.Shapes", "orders": "shop.Orders", "suppliers": "shop.Suppliers"},
            {"shop.Basket": "shop.BasketMethods"},
        ),
    ],
)
@pytest.mark.usefixtures("blood")
def test_the_code_in_the_docs_works(
    file: str,
    name: str,
    service: str,
    submodules: Mapping[str, str],
    classes: Mapping[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    text = (ROOT / file).read_text()

    def blocks(language: str) -> str:
        return "\n".join(re.findall(rf"^```{language}\n(.*?)^```", text, re.DOTALL | re.MULTILINE))

    package = write_package(tmp_path / "code", name, blocks("blood"))
    build(tmp_path, [BloodExtension(name, str(package), f"{name}.{service}", submodules=submodules, classes=classes)])
    monkeypatch.setattr(sys, "path", [str(tmp_path), *sys.path])
    session = doctest.DocTestParser().get_doctest(blocks("pycon"), {}, file, file, 0)
    assert session.examples
    assert doctest.DocTestRunner().run(session).failed == 0
