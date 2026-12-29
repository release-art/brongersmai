#!/bin/bash
# bin/build-blood-style.sh   build tools/blood-style into .blood/blood-style, unless that is up to date.
# Blood's parser is refused as a dependency outside Blood's repository, and so are symlinks into it: build a copy there.
set -euo pipefail
cd "$(dirname "$0")/.."

COPY=.blood/source/apps/blood-style
mkdir -p "$COPY"
if [ -x .blood/blood-style ] && diff -q <(cat tools/blood-style/*.blood) <(cat "$COPY"/*.blood 2>/dev/null) >/dev/null; then exit 0; fi

rm -f .blood/blood-style "$COPY"/*.blood
cp tools/blood-style/*.blood "$COPY"
export BLOOD_TOOLCHAIN=local XDG_CACHE_HOME="$PWD/.blood/cache"
cd .blood/source
../dist/blood build apps/blood-style --dev --symbols -o ../blood-style
