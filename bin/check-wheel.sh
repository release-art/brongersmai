#!/bin/bash
# bin/check-wheel.sh WHEEL   install the example's wheel, run its tests, and check them against its type stubs.
# For a machine that has Python and no Blood compiler.
set -euo pipefail
cd "$(dirname "$0")/.."

if command -v blood clang gcc; then echo "this machine isn't clean" >&2; exit 1; fi
python -m venv /tmp/clean
/tmp/clean/bin/python -m pip install --quiet "$1" pytest "pyright[nodejs]"
cp -R examples/word-count/tests /tmp/tests  # away from the Blood code, whose folder has the module's name
cd /tmp/tests
/tmp/clean/bin/python -m pytest -p no:cacheprovider .
echo '{"typeCheckingMode": "strict"}' > pyrightconfig.json
/tmp/clean/bin/python -m pyright --pythonpath /tmp/clean/bin/python .
