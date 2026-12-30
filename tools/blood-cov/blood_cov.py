"""Line coverage for Blood code, measured with lldb.

A binary built with `blood build --dev --symbols` says which source line each instruction comes from. This sets a
one-shot breakpoint where the code of each line starts, runs a command, and reports the breakpoints that are left: the
lines that never ran.
"""

import argparse
import re
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path


class BloodCovError(Exception):
    """Coverage could not be measured."""


@dataclass(frozen=True, slots=True, kw_only=True)
class FileCoverage:
    """The lines of one source file that hold code, and those of them that never ran."""

    lines: frozenset[int]
    missed: frozenset[int]


@dataclass(frozen=True, slots=True, kw_only=True)
class Run:
    """A measured command: its exit status, what it wrote to stdout and stderr, and the coverage of each source file."""

    status: int
    output: str
    errors: str
    files: dict[Path, FileCoverage]


# Tests and manifests, by the names Blood's style guide gives them: not code under test.
_NOT_MEASURED = re.compile(r"(_tests?|_spec|^tests|^package|^workspace)\.blood$")

_COMMENT_OR_TEXT = re.compile(
    r"""
    //[^\n]*
    | \br(?P<hashes>\#*)".*?"(?P=hashes)  # a raw string
    | "(?:\\.|[^"\\])*"
    | '(?:\\.[^'\n]*|[^'\\\n])'  # a byte
    """,
    re.VERBOSE | re.DOTALL,
)
_FUNCTION = re.compile(r"\bfn\s+[\w.][^\n(]*\(")
_BRACKET = re.compile(r"[(){}\[\]]")
_CLOSING = {"(": ")", "[": "]", "{": "}"}
# From the end of a signature's part to its next brace. The signature goes on over a line break only before a clause.
_TO_BRACE = re.compile(r"(?:[^\n{=]|\n(?=\s*(?:needs|fails|from|->|\{)))*\{")

_LINE_ENTRY = re.compile(
    r"^\s*LineEntry: \[(?P<start>\w+)-.*?\): (?P<path>.+\.blood):(?P<line>\d+)(?::\d+)?\n"
    r"\s*Symbol: id = \{\w+\}, range = \[(?P<function>\w+)-",
    re.MULTILINE,
)
_LEFTOVER = re.compile(r"^(\d+): address = ", re.MULTILINE)
_EXITED = re.compile(r"^Process \d+ exited with status = (-?\d+)", re.MULTILINE)
_CRASHED = re.compile(r"stop reason = (?!one-shot breakpoint)")
_LAUNCH = "(lldb) process launch\n"


def _bracket_end(text: str, start: int) -> int:
    """The position after the bracket that closes the one at `start`."""
    expected: list[str] = []
    for bracket in _BRACKET.finditer(text, start):
        if bracket[0] in _CLOSING:
            expected.append(_CLOSING[bracket[0]])
        elif bracket[0] != expected.pop():
            break
        if not expected:
            return bracket.end()
    raise BloodCovError(f"line {text.count(chr(10), 0, start) + 1}: can't find the end of this bracket")


def _nothing_to_run(source: str) -> set[int]:
    """The lines that are blank, a comment or only closing brackets, where any code is the compiler's clean-up."""
    return {n for n, line in enumerate(source.splitlines(), 1) if not line.split("//")[0].strip(" \t)]},;")}


def function_lines(source: str) -> list[range]:
    """The lines of every function that has a body.

    The compiler drops a function that nothing calls, so the binary alone doesn't show that it was missed.
    """
    # ponytail: a scanner, not a parser; quotes nested in a string's `${...}` around a lone bracket fool it. The
    # compiler's own parser builds only inside a checkout of Blood, and this tool must work without one.
    text = _COMMENT_OR_TEXT.sub(lambda match: re.sub(r"[^\n]", " ", match[0]), source)
    found: list[range] = []
    for function in _FUNCTION.finditer(text):
        at = _bracket_end(text, function.end() - 1)
        while to_brace := _TO_BRACE.match(text, at):
            at = _bracket_end(text, to_brace.end() - 1)
            if not to_brace[0][:-1].rstrip().endswith(("needs", "fails", "from")):
                found.append(range(text.count("\n", 0, function.start()) + 1, text.count("\n", 0, at) + 2))
                break
    return found


def _lldb(commands: Sequence[str], command: Sequence[str]) -> str:
    """Run lldb's commands on a program and return all that both printed."""
    # Looking up a file that has no code is an error. It must not stop the rest, and the script is too late to say so.
    go_on = "settings set interpreter.stop-command-source-on-error false"
    with tempfile.NamedTemporaryFile("w", suffix=".lldb") as script:
        script.write("\n".join(commands) + "\n")
        script.flush()
        try:
            done = subprocess.run(
                ["lldb", "--no-lldbinit", "--batch", "-O", go_on, "--source", script.name, "--", *command],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        except FileNotFoundError as error:
            raise BloodCovError("lldb is not installed; it comes with Xcode, or with LLVM on Linux") from error
    return done.stdout


def _quoted(value: Path) -> str:
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def lines_with_code(binary: Path, source: Path) -> dict[Path, dict[int, frozenset[int]]]:
    """The lines of each Blood file under `source` that hold code, each with the addresses where it starts.

    That is one address in each copy of its function, as Blood compiles a generic function once for each type. It is
    none if the compiler left the function out.
    """
    texts = {
        path: path.read_text(encoding="utf-8")
        for path in sorted(source.resolve().rglob("*.blood"))
        if not _NOT_MEASURED.search(path.name)
    }
    # Line by line: Blood can split a file over several compile units, and `dump line-table` shows only the first.
    places = {(path.name, line) for path, text in texts.items() for line in range(1, len(text.splitlines()) + 1)}
    lookups = [f"image lookup --verbose --file {_quoted(Path(name))} --line {line}" for name, line in sorted(places)]
    # For each file and line, the first address in each function, which is known by where it starts itself.
    compiled: dict[Path, dict[int, dict[str, int]]] = {}
    for entry in _LINE_ENTRY.finditer(_lldb(lookups, [str(binary)])):
        starts = compiled.setdefault(Path(entry["path"]).resolve(), {}).setdefault(int(entry["line"]), {})
        start = int(entry["start"], 16)
        starts[entry["function"]] = min(start, starts.get(entry["function"], start))
    if compiled.keys().isdisjoint(texts):
        raise BloodCovError(
            f"{binary} has no line information for {source}: build it from there with `blood build --dev --symbols`"
        )
    found: dict[Path, dict[int, frozenset[int]]] = {}
    for path, text in texts.items():
        lines = compiled.get(path, {})
        dropped = {line for body in function_lines(text) if lines.keys().isdisjoint(body) for line in body}
        if counted := (lines.keys() | dropped) - _nothing_to_run(text):
            found[path] = {line: frozenset(lines.get(line, {}).values()) for line in counted}
    return found


def measure(binary: Path, source: Path, command: Sequence[str]) -> Run:
    """Run `command`, which loads or is `binary`, and record which lines of the Blood files under `source` ran."""
    files = lines_with_code(binary, source)
    # By address, as lldb on Linux gives a line one breakpoint, in only one of a generic function's copies.
    places = sorted({start for file in files.values() for starts in file.values() for start in starts})
    module = _quoted(Path(binary.name))
    # Straight to files: what a program prints through lldb's own terminal can be lost when it exits.
    with tempfile.TemporaryDirectory() as folder:
        output, errors = Path(folder, "output"), Path(folder, "errors")
        printed = _lldb(
            [
                f"settings set target.output-path {_quoted(output)}",
                f"settings set target.error-path {_quoted(errors)}",
                "settings set target.process.stop-on-exec false",  # some Pythons start another program first
                # An address in a library that isn't there yet is never resolved on Linux.
                f"target modules add {_quoted(binary.resolve())}",
                *(
                    f"breakpoint set --one-shot true --auto-continue true --shlib {module} --address {at:#x}"
                    for at in places
                ),
                "process launch",
                # lldb stops when several threads reach a breakpoint at once, but at most once for each breakpoint.
                # To go on after the end is an error, which does nothing.
                *["process continue"] * len(places),
                "process status",
                "breakpoint list --brief",
            ],
            command,
        )
        said = [
            path.read_text(encoding="utf-8", errors="replace") if path.exists() else "" for path in (output, errors)
        ]
    exited = _EXITED.search(printed)
    if exited is None or _CRASHED.search(printed):
        why = printed.partition(_LAUNCH)[2] or printed
        raise BloodCovError("\n".join(["the command crashed or never started:", *said, why]))
    left = {places[int(number) - 1] for number in _LEFTOVER.findall(printed)}
    return Run(
        status=int(exited[1]),
        output=said[0],
        errors=said[1],
        files={
            path: FileCoverage(
                lines=frozenset(file),
                missed=frozenset(line for line, starts in file.items() if starts <= left),
            )
            for path, file in files.items()
        },
    )


def _ranges(lines: frozenset[int]) -> str:
    """Line numbers as coverage.py writes them: `3-5, 9`."""
    runs: list[list[int]] = []
    for line in sorted(lines):
        if runs and line == runs[-1][-1] + 1:
            runs[-1].append(line)
        else:
            runs.append([line])
    return ", ".join(f"{run[0]}-{run[-1]}" if len(run) > 1 else str(run[0]) for run in runs)


def _percent(files: Sequence[FileCoverage]) -> float:
    lines = sum(len(file.lines) for file in files)
    return 100 * (lines - sum(len(file.missed) for file in files)) / lines


def report(files: dict[Path, FileCoverage], source: Path) -> str:
    """A table of the files, laid out like coverage.py's."""
    names = {path: str(path.relative_to(source.resolve())) for path in files}
    width = max(len(name) for name in [*names.values(), "TOTAL"])
    rows = [f"{'Name':<{width}}  Lines   Miss     Cover   Missing"]
    for path, file in files.items():
        row = f"{names[path]:<{width}}  {len(file.lines):5}  {len(file.missed):5}  {_percent([file]):7.3f}%"
        rows.append(f"{row}   {_ranges(file.missed)}".rstrip())
    everything = list(files.values())
    lines, missed = sum(len(file.lines) for file in everything), sum(len(file.missed) for file in everything)
    rows.append(f"{'TOTAL':<{width}}  {lines:5}  {missed:5}  {_percent(everything):7.3f}%")
    return "\n".join(rows)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line. Returns the command's own status if it failed, 2 if coverage is too low, or 0."""
    parser = argparse.ArgumentParser(prog="blood_cov.py", description="Line coverage for Blood code.")
    parser.add_argument("--binary", type=Path, required=True, help="the program or library built with --symbols")
    parser.add_argument("--source", type=Path, required=True, help="the folder of Blood files to measure")
    parser.add_argument("--fail-under", type=float, default=0, metavar="PERCENT", help="exit with 2 below this")
    parser.add_argument("command", nargs="+", help="what to run, after `--`")
    options = parser.parse_args(argv)
    try:
        run = measure(options.binary, options.source, options.command)
    except BloodCovError as error:
        print(f"blood_cov: {error}", file=sys.stderr)
        return 1
    print(run.errors, end="", file=sys.stderr)
    print(run.output)
    print(report(run.files, options.source))
    if run.status:
        print(f"blood_cov: the command failed with status {run.status}", file=sys.stderr)
        return run.status
    if (percent := _percent(list(run.files.values()))) < options.fail_under:
        print(f"blood_cov: {percent:.3f}% is under {options.fail_under:g}%", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
