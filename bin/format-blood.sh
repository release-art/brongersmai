#!/bin/bash
# bin/format-blood.sh [--check]   lay out all our Blood code with tools/blood-style, or only report what isn't.
# Not docs/spike, nor the samples in tools/blood-style/tests, which are laid out badly on purpose.
set -euo pipefail
cd "$(dirname "$0")/.."

bin/build-blood-style.sh
.blood/blood-style format "$@" tools/blood-style/*.blood tools/blood-cov src tests examples
