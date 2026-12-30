#!/bin/bash
# bin/get-blood.sh   fetch the pinned Blood compiler into .blood/ (git-ignored), unless it is already there.
# To move to a new version, change VERSION and the checksums (`gh release view` shows each file's digest).
set -euo pipefail
cd "$(dirname "$0")/.."

VERSION=0.0.26
case "$(uname -s)-$(uname -m)" in
    Darwin-arm64) PLATFORM=macos-arm64 SHA256=d057a989731a975d68da322a5cee546b72dff5a0553ae9a7df0bf3cdbe2bf028 ;;
    Linux-x86_64) PLATFORM=linux-x86_64 SHA256=48d8559540831112ae35d5699db990eec5176566eee8e3ac29505fd34e62c1e6 ;;
    Linux-aarch64) PLATFORM=linux-arm64 SHA256=5dfb7513c951b806aa32caf6c2bfedefd07e509571634624f5f27062ad219870 ;;
    *) echo "Blood $VERSION has no compiler for $(uname -s) $(uname -m)" >&2; exit 1 ;;
esac

if [ -x .blood/dist/blood ] && [ "$(cat .blood/version 2>/dev/null)" = "$VERSION" ]; then exit 0; fi

rm -rf .blood
mkdir .blood
curl --fail --location --silent --show-error --output .blood/blood.tar.gz \
    "https://github.com/anomalyco/blood/releases/download/v$VERSION/blood-$VERSION-$PLATFORM.tar.gz"
echo "$SHA256  .blood/blood.tar.gz" | shasum -a 256 --check --quiet
mkdir .blood/dist
tar -xzf .blood/blood.tar.gz -C .blood/dist
rm .blood/blood.tar.gz
echo "$VERSION" > .blood/version  # last, so an interrupted run starts again
