# blood-cov

Line coverage for [Blood](https://github.com/anomalyco/blood) code. Blood has no coverage tool yet; this one uses lldb and the line information Blood already writes, so the compiler needs no change.

```bash
blood build --dev --symbols -o app
python blood_cov.py --binary app --source . --fail-under 100 -- ./app some arguments
```

```text
Name        Lines   Miss     Cover   Missing
main.blood     13      5   61.538%   12-13, 19, 24, 26
TOTAL          13      5   61.538%
```

The command after `--` is whatever runs the code. For a library, that is the program that loads it: `--binary ext.abi3.so -- python tests.py`.

It exits with the command's own status if that fails, 2 if coverage is under `--fail-under`, and 1 if it can't measure.

It is one file, needs Python 3.11 or later and lldb, and is tested with Blood 0.0.26.

## What counts as a line

- Every line the compiler made code for. Lines with only closing brackets don't count.
- Every line of a function that is missing from the binary. The compiler drops a function that nothing calls, and `blood lint --dead` doesn't list an unused service operation.
- Not tests (`*_tests.blood` and the like) or manifests.

## Limits

- Lines, not branches: an `if` without an `else` that is never false looks covered.
- Build with `--dev`. An optimised build merges and moves lines.
- One process. A child process isn't measured, so run pytest with `--numprocesses=0`; a program that replaces the command (`exec`) is.
- Code that runs in the compiler, such as a derive, is reported as missed: it is in no binary.
- lldb can't run programs that macOS protects, such as `/usr/bin/python3`.
- The command's output is printed when it has finished, together with lldb's own lines about the process.

## Licence

[MIT](../LICENSE), like Blood.
