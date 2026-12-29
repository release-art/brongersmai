#!/bin/bash
# bin/lint-blood.sh   check all our Blood code with `blood lint` and tools/blood-style: names and format.
# Not docs/spike, nor the samples in tools/blood-style/tests, which break the rules on purpose.
set -euo pipefail
cd "$(dirname "$0")/.."

bin/build-blood-style.sh
export BLOOD_TOOLCHAIN=local XDG_CACHE_HOME="$PWD/.blood/cache"

# Blood wants every package inside one workspace, and refuses links: lint copies.
BRIDGE=.blood/bridge
rm -rf "$BRIDGE"
mkdir "$BRIDGE"
cp -R src/brongersmai/py tests/samples/bridge/kitchen tests/samples/bridge/driver examples/word-count/word_count "$BRIDGE"
echo 'Workspace { members: ["py", "kitchen", "driver", "word_count"] }' > "$BRIDGE/workspace.blood"

for project in "$BRIDGE" .blood/source/apps/blood-style tools/blood-cov/tests/sample tools/blood-cov/tests/sample_library; do
    (cd "$project" && "$OLDPWD/.blood/dist/blood" lint .)
done
.blood/blood-style check tools/blood-style/*.blood tools/blood-cov src tests examples
bin/format-blood.sh --check
