import fcntl
import os
import runpy
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import blood_cov

ROOT = Path(__file__).parents[3]
SAMPLE = Path(__file__).parent / "sample"


def _build(source: Path, binary: Path, *flags: str) -> Path:
    blood = ROOT / ".blood/dist/blood"
    assert blood.exists(), "run bin/get-blood.sh first: these tests need the pinned Blood compiler"
    env = {**os.environ, "BLOOD_TOOLCHAIN": "local", "XDG_CACHE_HOME": str(ROOT / ".blood/cache")}
    # One at a time: on macOS, Blood 0.0.26 can fail when several builds create the same cache at once.
    with (ROOT / ".blood/tests.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        subprocess.run([blood, "build", *flags, "-o", binary], cwd=source, env=env, check=True)
    return binary


@pytest.fixture(scope="session")
def binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _build(SAMPLE, tmp_path_factory.mktemp("built") / "sample", "--dev", "--symbols")


def _main(binary: Path, *arguments: str, source: Path = SAMPLE) -> int:
    return blood_cov.main(["--binary", str(binary), "--source", str(source), *arguments])


def test_lines_that_never_ran_are_missed_and_the_others_are_not(binary: Path) -> None:
    run = blood_cov.measure(binary, SAMPLE, [str(binary)])

    text = (SAMPLE / "main.blood").read_text().splitlines()
    missed = {text[line - 1].strip() for line in run.files[SAMPLE / "main.blood"].missed}
    assert run.output == "few 0!\n"
    assert 'return same("many")' in missed
    assert "}" not in missed
    assert not missed & {'"few ${same(n)}"', '"$text!"', "if n > MANY {"}


def test_a_function_the_compiler_dropped_is_missed(binary: Path) -> None:
    text = (SAMPLE / "main.blood").read_text().splitlines()

    missed = blood_cov.measure(binary, SAMPLE, [str(binary)]).files[SAMPLE / "main.blood"].missed

    assert {'"$text?"', '"nobody"'} <= {text[line - 1].strip() for line in missed}


def test_a_generic_function_is_measured_whichever_of_its_copies_ran(binary: Path) -> None:
    text = (SAMPLE / "main.blood").read_text().splitlines()
    line = text.index("    x.clone()") + 1

    lines = blood_cov.lines_with_code(binary, SAMPLE)[SAMPLE / "main.blood"]
    few, many = (
        blood_cov.measure(binary, SAMPLE, [str(binary), *arguments]).files[SAMPLE / "main.blood"]
        for arguments in ([], ["a", "b", "c"])
    )

    assert len(lines[line]) == 2
    assert line not in few.missed | many.missed


def test_other_arguments_run_other_lines(binary: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _main(binary, "--fail-under", "50", "--", str(binary), "a", "b", "c") == 0

    printed = capsys.readouterr().out
    assert "many!" in printed
    assert printed.splitlines()[-2].endswith("12-13, 21, 28, 30")


def test_too_little_coverage_fails(binary: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _main(binary, "--fail-under", "100", "--", str(binary)) == 2
    assert "is under 100%" in capsys.readouterr().err


def test_a_program_started_by_the_command_is_measured_when_it_replaces_it(binary: Path) -> None:
    replace = f"import os; os.execv({str(binary)!r}, ['sample', 'a', 'b', 'c'])"

    run = blood_cov.measure(binary, SAMPLE, [sys.executable, "-c", replace])

    assert run.output == "many!\n"


def test_what_the_command_prints_is_passed_on(binary: Path, capsys: pytest.CaptureFixture[str]) -> None:
    speak = "import sys; print('to stdout'); print('to stderr', file=sys.stderr)"

    assert _main(binary, "--", sys.executable, "-c", speak) == 0

    printed = capsys.readouterr()
    assert printed.out.startswith("to stdout\n")
    assert printed.err == "to stderr\n"


def test_a_failing_command_fails_with_its_own_status(binary: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _main(binary, "--", sys.executable, "-c", "raise SystemExit(7)") == 7
    assert "failed with status 7" in capsys.readouterr().err


def test_a_crash_is_an_error_and_not_a_result(binary: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _main(binary, "--", sys.executable, "-c", "import os; os.abort()") == 1
    assert "crashed or never started" in capsys.readouterr().err


def test_a_binary_without_line_information_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    stripped = _build(SAMPLE, tmp_path / "stripped", "--release")

    assert _main(stripped, "--", str(stripped)) == 1
    assert "--symbols" in capsys.readouterr().err


def test_tests_and_manifests_are_not_measured(tmp_path: Path) -> None:
    project = shutil.copytree(SAMPLE, tmp_path / "project")
    for name in ("main_tests.blood", "tests.blood"):
        (project / name).write_text("namespace sample\n\nfn left_out() -> i64 {\n    1\n}\n")
    built = _build(project, tmp_path / "sample", "--dev", "--symbols")

    assert [path.name for path in blood_cov.lines_with_code(built, project)] == ["main.blood"]


def test_code_that_blood_splits_over_compile_units_is_all_found(tmp_path: Path) -> None:
    library = Path(__file__).parent / "sample_library"
    built = _build(library, tmp_path / "library", "sample", "--emit", "cdylib", "--dev", "--symbols")

    lines = blood_cov.lines_with_code(built, library)[library / "library.blood"]

    assert (library / "library.blood").read_text().splitlines().index("    n * 2") + 1 in lines
    assert all(lines.values()), "every function is in the library"


def test_threads_can_run_the_same_lines_at_once(tmp_path: Path) -> None:
    source = Path(__file__).parent / "sample_threads"
    built = _build(source, tmp_path / "threads", "--dev", "--symbols")

    run = blood_cov.measure(built, source, [str(built)])

    assert run.output == "821\n"
    assert run.files[source / "main.blood"].missed == frozenset()


def test_a_file_without_functions_is_left_out_of_the_report(binary: Path) -> None:
    assert (SAMPLE / "limits.blood").exists()
    assert list(blood_cov.lines_with_code(binary, SAMPLE)) == [SAMPLE / "main.blood"]


def test_it_runs_as_a_script(binary: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = str(ROOT / "tools/blood-cov/blood_cov.py")
    monkeypatch.setattr(sys, "argv", [script, "--binary", str(binary), "--source", str(SAMPLE), "--", str(binary)])

    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(script, run_name="__main__")

    assert stopped.value.code == 0


def test_a_missing_lldb_is_an_error_that_says_so(
    binary: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PATH", "")
    assert shutil.which("lldb") is None

    assert _main(binary, "--", str(binary)) == 1
    assert "lldb is not installed" in capsys.readouterr().err


def test_functions_are_found_whatever_their_signature_looks_like() -> None:
    source = textwrap.dedent(
        """\
        service S {
            fn declared(a: i64) -> i64 fails { Bad }
            fn also_declared()
        }
        @inline fn short(c: u8) -> bool { c == '{' }
        pub fn long<T: Show>(
            a: T, // a comment with a {
            b: str,
        ) -> str
            needs { std.sys.Stdio }
            fails { Bad } {
            "a { in text"
        }
        fn raw() -> str { r#"{ " "# }
        pub fn built_in(a: u8) -> u8 = @intrinsic("x")
        """
    )

    assert blood_cov.function_lines(source) == [range(5, 6), range(6, 14), range(14, 15)]


@pytest.mark.parametrize("source", ["fn f() {", "fn f() { ( }"])
def test_source_that_cannot_be_read_is_an_error(source: str) -> None:
    with pytest.raises(blood_cov.BloodCovError, match="line 1"):
        blood_cov.function_lines(source)
