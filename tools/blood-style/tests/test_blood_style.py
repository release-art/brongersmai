import fcntl
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import blood_cov

ROOT = Path(__file__).parents[3]
SAMPLES = Path(__file__).parent / "samples"
SOURCE = ROOT / ".blood/source"
_FINDING = re.compile(r"^(?P<file>.+?):(?P<line>\d+):(?P<column>\d+): (?P<rule>[\w-]+): .+$", re.MULTILINE)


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


@pytest.mark.parametrize("arguments", [[], ["check"], ["other", "a.blood"]])
def test_wrong_arguments_print_the_usage(blood_style: Path, arguments: list[str]) -> None:
    done = _run(blood_style, *arguments)

    assert (done.returncode, done.stderr) == (2, "usage: blood-style check PATH...\n")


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


def test_it_reads_all_of_bloods_own_source(blood_style: Path) -> None:
    folders = [path for path in SOURCE.iterdir() if path.is_dir()]
    running = [subprocess.Popen([blood_style, "check", path], stdout=subprocess.PIPE, text=True) for path in folders]

    output = {path.name: process.communicate()[0] for path, process in zip(folders, running, strict=True)}

    assert {process.returncode for process in running} <= {0, 1}
    refused = [line for text in output.values() for line in text.splitlines() if ": syntax: " in line]
    # Two files of rewrite rules, which aren't Blood code.
    assert all("/releases/migrations/" in line for line in refused), refused
    assert "compiler/" in output["compiler"], "it found the files"


def test_every_line_of_it_runs(blood_style: Path, tmp_path: Path) -> None:
    (tmp_path / "bytes.blood").write_bytes(b"\xff")
    (tmp_path / "broken.blood").write_text("fn go( {}\n")
    (tmp_path / "open/closed").mkdir(parents=True, mode=0)
    shutil.copytree(SAMPLES, tmp_path / "samples")
    commands = [[], *(["check", str(tmp_path / name)] for name in ("samples", "broken.blood", "bytes.blood", "open"))]

    runs = [blood_cov.measure(blood_style, SOURCE / "apps/blood-style", [str(blood_style), *args]) for args in commands]

    missed = {
        path.name: [line for line in sorted(file.lines) if all(line in run.files[path].missed for run in runs)]
        for path, file in runs[0].files.items()
    }
    assert missed == {"main.blood": [], "names.blood": []}
