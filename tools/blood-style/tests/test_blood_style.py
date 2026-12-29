import fcntl
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import blood_cov

ROOT = Path(__file__).parents[3]
SAMPLES = Path(__file__).parent / "samples"
SOURCE = ROOT / ".blood/source"
_FINDING = re.compile(r"^(?P<file>.+?):(?P<line>\d+):(?P<column>\d+): (?P<rule>[\w-]+): .+$", re.MULTILINE)


# Two texts, and the line of the first where they stop being the same code.
COMPARISONS = [
    pytest.param("fn a() { b(1, 2) }", "fn a() {\n    b(\n        1,\n        2,\n    )\n}", None, id="layout"),
    pytest.param("fn a() {}\n// b", "fn a() {}\n// c", 2, id="another comment"),
    pytest.param("fn a() {}\nfn b() {}", "fn a() {}", 2, id="code gone"),
    pytest.param("fn a() {}", "fn a() {}\nfn b() {}", 1, id="code added"),
    pytest.param("fn a() {\n    b(1)\n}", "fn a() {\n    b(1,,)\n}", 2, id="two commas"),
    pytest.param("fn a() {\n    (1)\n}", "fn a() {\n    (1,)\n}", 2, id="a tuple"),
    pytest.param("fn a() {\n    b(c)\n}", "fn a() {\n    b\n    (c)\n}", 2, id="two statements"),
    pytest.param("fn a() {}", 'fn a() { "', 1, id="not Blood"),
    pytest.param("fn a() {}", "fn a() {,}", 1, id="not Blood with a comma"),
]


@pytest.fixture(scope="session")
def blood_style() -> Path:
    # One at a time: on macOS, Blood 0.0.26 can fail when several builds create the same cache at once.
    with (ROOT / ".blood/tests.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        subprocess.run([ROOT / "bin/build-blood-style.sh"], check=True)
    return ROOT / ".blood/blood-style"


def _run(blood_style: Path, *arguments: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blood_style, *arguments], capture_output=True, encoding="utf-8", check=False)


def _rules_by_line(output: str) -> dict[int, set[str]]:
    found: dict[int, set[str]] = {}
    for finding in _FINDING.finditer(output):
        found.setdefault(int(finding["line"]), set()).add(finding["rule"])
    return found


def test_code_that_keeps_every_rule_has_no_findings(blood_style: Path) -> None:
    done = _run(blood_style, "check", SAMPLES / "good.blood")

    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


@pytest.mark.parametrize("sample", ["bad.blood", "notSnake_spec.blood"])
def test_each_broken_rule_is_found_on_its_own_line(blood_style: Path, sample: str) -> None:
    lines = (SAMPLES / sample).read_text().splitlines()

    done = _run(blood_style, "check", SAMPLES / sample)

    assert done.returncode == 1
    assert _rules_by_line(done.stdout) == {
        number: set(line.split(" // ")[1].split()) for number, line in enumerate(lines, 1) if " // " in line
    }


def test_the_samples_break_every_rule_in_the_readme() -> None:
    documented = re.findall(r"^\| `([\w-]+)` \|", (SAMPLES.parents[1] / "README.md").read_text(), re.MULTILINE)
    broken = {
        rule
        for sample in ("bad.blood", "notSnake_spec.blood")
        for comment in re.findall(r" // (.+)", (SAMPLES / sample).read_text())
        for rule in comment.split()
    }

    assert set(documented) == broken


def test_a_finding_says_where_it_is_and_columns_count_characters(blood_style: Path, tmp_path: Path) -> None:
    (tmp_path / "a.blood").write_text('namespace a\n\ntest "né né" { assert "é" == "é" } fn Go() {}\n')

    done = _run(blood_style, "check", tmp_path)

    assert done.stdout == f"{tmp_path}/a.blood:3:39: function-case: `Go` isn't snake_case\n"


def test_a_folder_is_searched_and_manifests_are_left_out(blood_style: Path, tmp_path: Path) -> None:
    (tmp_path / "below").mkdir()
    (tmp_path / "below/a.blood").write_text("namespace a\n\nfn Go() {}\n")
    (tmp_path / "package.blood").write_text('Package { name: "a" }\n')
    (tmp_path / "workspace.blood").write_text('Workspace { members: ["a"] }\n')

    done = _run(blood_style, "check", tmp_path, tmp_path / "package.blood")

    assert [Path(finding["file"]).name for finding in _FINDING.finditer(done.stdout)] == ["a.blood"]


def test_a_file_that_does_not_parse_is_a_finding(blood_style: Path, tmp_path: Path) -> None:
    (tmp_path / "a.blood").write_text("namespace a\n\nfn go( {}\n")

    done = _run(blood_style, "check", tmp_path / "a.blood")

    assert done.returncode == 1
    assert _rules_by_line(done.stdout) == {3: {"syntax"}}


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["check"],
        ["other", "a.blood"],
        ["check", "--check", "a.blood"],
        ["format", "--check"],
        ["compare", "a.blood"],
    ],
)
def test_wrong_arguments_print_the_usage(blood_style: Path, arguments: list[str]) -> None:
    done = _run(blood_style, *arguments)

    assert done.returncode == 2
    assert done.stderr.startswith("usage: blood-style check PATH...")


def test_what_cannot_be_read_is_an_error_and_not_skipped(blood_style: Path, tmp_path: Path) -> None:
    (tmp_path / "bytes.blood").write_bytes(b"\xff")
    closed = tmp_path / "open/closed"
    closed.mkdir(parents=True, mode=0)

    missing = _run(blood_style, "check", tmp_path / "missing.blood")
    not_text = _run(blood_style, "check", tmp_path / "bytes.blood")
    denied = _run(blood_style, "check", tmp_path / "open")

    assert [done.returncode for done in (missing, not_text, denied)] == [2, 2, 2]
    assert "missing.blood" in missing.stderr
    assert "UTF-8" in not_text.stderr
    assert "closed" in denied.stderr


@pytest.mark.parametrize("verb", [["check"], ["format", "--check"]], ids=" ".join)
def test_it_copes_with_all_of_bloods_own_source(blood_style: Path, verb: list[str]) -> None:
    files = [str(path) for path in SOURCE.rglob("*.blood")]
    # More shares than processors, as some take longer. A command line has room for only so many paths.
    shares = [files[number::64] for number in range(64)]

    def run(share: list[str]) -> subprocess.CompletedProcess[str]:
        return _run(blood_style, *verb, *share)

    with ThreadPoolExecutor(os.cpu_count()) as pool:
        done = list(pool.map(run, shares))
    output = "".join(part.stdout for part in done)

    assert {part.returncode for part in done} <= {0, 1}
    # Findings of `format` are places where its safety check stopped it.
    refused = [line for line in output.splitlines() if ": syntax: " in line or ": layout: " in line]
    # Two files of rewrite rules, which aren't Blood code.
    assert all("/releases/migrations/" in line for line in refused), refused
    assert "/compiler/own/" in output, "it found the files"


@pytest.mark.parametrize("sample", [path.name for path in sorted((SAMPLES / "format/before").iterdir())])
def test_a_file_is_laid_out_as_its_sample_shows(blood_style: Path, tmp_path: Path, sample: str) -> None:
    file = tmp_path / sample
    shutil.copy(SAMPLES / "format/before" / sample, file)

    planned = _run(blood_style, "format", "--check", file)

    assert (planned.returncode, planned.stdout) == (1, f"{file}: would be formatted\n")
    assert file.read_text() == (SAMPLES / "format/before" / sample).read_text()

    done = _run(blood_style, "format", file)

    assert (done.returncode, done.stdout, done.stderr) == (0, f"{file}: formatted\n", "")
    assert file.read_text() == (SAMPLES / "format/after" / sample).read_text()


def test_a_file_that_is_laid_out_already_is_left_alone(blood_style: Path) -> None:
    done = _run(blood_style, "format", "--check", SAMPLES / "format/after")

    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("", ""),
        ("\n\n", ""),
        ("// alone", "// alone\n"),
        ("#!/usr/bin/env blood\n\n\nnamespace  a", "#!/usr/bin/env blood\n\nnamespace a\n"),
        ("\ufeffnamespace  a", "\ufeffnamespace a\n"),
        ("namespace  a\r\n// b\r\nfn c() {\r\n}\r\n", "namespace a\n// b\nfn c() {}\n"),
    ],
    ids=["empty", "blank", "comment", "script", "byte order mark", "windows"],
)
def test_the_edges_of_a_file_are_tidied(blood_style: Path, tmp_path: Path, before: str, after: str) -> None:
    file = tmp_path / "a.blood"
    file.write_bytes(before.encode())

    done = _run(blood_style, "format", file)

    assert (done.returncode, done.stderr) == (0, "")
    assert file.read_bytes().decode() == after


def test_formatting_keeps_a_files_mode_and_the_link_to_it(blood_style: Path, tmp_path: Path) -> None:
    file = tmp_path / "a.blood"
    file.write_text("namespace  a\n")
    file.chmod(0o755)
    (tmp_path / "link.blood").symlink_to(file)

    _run(blood_style, "format", tmp_path / "link.blood")

    assert (tmp_path / "link.blood").is_symlink()
    assert (file.read_text(), file.stat().st_mode & 0o777) == ("namespace a\n", 0o755)


def test_a_file_that_does_not_parse_is_not_formatted(blood_style: Path, tmp_path: Path) -> None:
    (tmp_path / "a.blood").write_text("namespace  a\n\nfn go( {}\n")

    done = _run(blood_style, "format", tmp_path / "a.blood")

    assert done.returncode == 1
    assert _rules_by_line(done.stdout) == {3: {"syntax"}}
    assert (tmp_path / "a.blood").read_text() == "namespace  a\n\nfn go( {}\n"


@pytest.mark.parametrize(("before", "after", "line"), COMPARISONS)
def test_only_layout_may_differ_between_two_files(
    blood_style: Path, tmp_path: Path, before: str, after: str, line: int | None
) -> None:
    (tmp_path / "before.blood").write_text(before)
    (tmp_path / "after.blood").write_text(after)

    done = _run(blood_style, "compare", tmp_path / "before.blood", tmp_path / "after.blood")

    assert _rules_by_line(done.stdout) == ({} if line is None else {line: {"layout"}})
    assert done.returncode == (0 if line is None else 1)


def test_every_line_of_it_runs(blood_style: Path, tmp_path: Path) -> None:
    (tmp_path / "bytes.blood").write_bytes(b"\xff")
    (tmp_path / "broken.blood").write_text("fn go( {}\n")
    (tmp_path / "script.blood").write_text("#!/usr/bin/env blood\n\nfn go() {}\n")
    (tmp_path / "open/closed").mkdir(parents=True, mode=0)
    shutil.copytree(SAMPLES, tmp_path / "samples")
    commands: list[list[str | Path]] = [
        [],
        *(["check", tmp_path / name] for name in ("samples", "broken.blood", "bytes.blood", "open")),
        ["format", "--check", tmp_path / "samples"],
        ["format", tmp_path / "samples", tmp_path / "broken.blood", tmp_path / "script.blood"],
    ]
    for number, comparison in enumerate(COMPARISONS):
        before, after, _ = comparison.values
        (tmp_path / f"{number}-before.blood").write_text(str(before))
        (tmp_path / f"{number}-after.blood").write_text(str(after))
        commands.append(["compare", tmp_path / f"{number}-before.blood", tmp_path / f"{number}-after.blood"])

    def measure(arguments: list[str | Path]) -> blood_cov.Run:
        return blood_cov.measure(blood_style, SOURCE / "apps/blood-style", [str(blood_style), *map(str, arguments)])

    with ThreadPoolExecutor() as pool:
        runs = list(pool.map(measure, commands))

    missed = {
        path.name: [line for line in sorted(file.lines) if all(line in run.files[path].missed for run in runs)]
        for path, file in runs[0].files.items()
    }
    names = {path.name for path in (ROOT / "tools/blood-style").glob("*.blood")} - {"package.blood"}
    assert missed == {name: [] for name in names}
