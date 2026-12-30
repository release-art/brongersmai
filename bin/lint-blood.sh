#!/bin/bash
# bin/lint-blood.sh   check all our Blood code with `blood lint` and tools/blood-style: names and format.
# Not docs/spike, nor the samples in tools/blood-style/tests, which break the rules on purpose.
set -euo pipefail
cd "$(dirname "$0")/.."

bin/build-blood-style.sh
export BLOOD_TOOLCHAIN=local XDG_CACHE_HOME="$PWD/.blood/cache"
for project in .blood/source/apps/blood-style tools/blood-cov/tests/sample tools/blood-cov/tests/sample_library; do
    (cd "$project" && "$OLDPWD/.blood/dist/blood" lint .)
done
.blood/blood-style check tools/blood-style/*.blood tools/blood-cov
bin/format-blood.sh --check
