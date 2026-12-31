# word-count

A Python extension module written in Blood, and a template for your own.

- `word_count/`: the Blood code, a package with one service and its tests.
- `workspace.blood`: the packages, so that `blood check` and `blood test` work here once it is built.
- `setup.py`: which service and types become Python's.
- `pyproject.toml`: the project, and how [cibuildwheel](https://cibuildwheel.pypa.io) builds its wheels.
- `install-blood.sh`: downloads the pinned Blood compiler.
- `tests/`: tests in Python.
- `.github/workflows/wheels.yml`: builds a wheel for each platform, tests it and keeps it.

## Build it

On Linux, install clang 16 or later. On macOS, install the Xcode command line tools.

```bash
./install-blood.sh ~/.local/share/blood
export PATH="$HOME/.local/share/blood:$PATH"
pip install .
python -c "import word_count; print(word_count.count('the quick brown fox'))"
```

## Start your own

1. Copy this folder.
2. Rename `word_count/` and the `name` in its `package.blood`, and change the names in `workspace.blood`, `setup.py` and `pyproject.toml`.
3. Write your service, and replace the tests.
