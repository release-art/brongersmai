#!/bin/bash
# bin/get-blood.sh   fetch the pinned Blood compiler and source into .blood/ (git-ignored), unless they are already
# there. Only our own style tool needs the source: Blood's parser can't be used outside its repository.
# To move to a new version, change examples/word-count/install-blood.sh and COMMIT.
set -euo pipefail
cd "$(dirname "$0")/.."

COMMIT=5e39bf1df33b6f948a10ad29dc8060682bf0233d  # the tag v0.0.26, so the parser is exactly the compiler's

examples/word-count/install-blood.sh .blood/dist

if [ "$(cat .blood/source/commit 2>/dev/null)" != "$COMMIT" ]; then
    rm -rf .blood/source
    git init --quiet .blood/source
    git -C .blood/source fetch --quiet --depth 1 https://github.com/anomalyco/blood "$COMMIT"
    git -C .blood/source checkout --quiet FETCH_HEAD
    rm -rf .blood/source/.git  # so that it isn't a repository inside ours
    echo "$COMMIT" > .blood/source/commit
fi
