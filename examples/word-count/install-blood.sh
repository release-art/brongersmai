#!/bin/bash
# install-blood.sh FOLDER   put the Blood compiler that brongersmai needs into FOLDER. Then add FOLDER to your PATH.
# To move to a new version, change VERSION and the checksums (`gh release view` shows each file's digest).
set -euo pipefail

VERSION=0.0.26
case "$(uname -s)-$(uname -m)" in
    Darwin-arm64) PLATFORM=macos-arm64 SHA256=d057a989731a975d68da322a5cee546b72dff5a0553ae9a7df0bf3cdbe2bf028 ;;
    Linux-x86_64) PLATFORM=linux-x86_64 SHA256=48d8559540831112ae35d5699db990eec5176566eee8e3ac29505fd34e62c1e6 ;;
    Linux-aarch64) PLATFORM=linux-arm64 SHA256=5dfb7513c951b806aa32caf6c2bfedefd07e509571634624f5f27062ad219870 ;;
    *) echo "Blood $VERSION has no compiler for $(uname -s) $(uname -m)" >&2; exit 1 ;;
esac

if [ "$(cat "$1/blood-version" 2>/dev/null)" = "$VERSION" ]; then exit; fi
if [ -e "$1/blood-version" ]; then rm -rf "$1"; fi  # an older one that this script put there
mkdir -p "$1"
curl --fail --location --silent --show-error --output "$1/blood.tar.gz" \
    "https://github.com/anomalyco/blood/releases/download/v$VERSION/blood-$VERSION-$PLATFORM.tar.gz"
SUM="$(sha256sum "$1/blood.tar.gz")"
if [ "${SUM%% *}" != "$SHA256" ]; then echo "the download is damaged: its checksum is wrong" >&2; exit 1; fi
tar -xzf "$1/blood.tar.gz" -C "$1"
rm "$1/blood.tar.gz"
echo "$VERSION" > "$1/blood-version"  # last, so an interrupted run starts again
