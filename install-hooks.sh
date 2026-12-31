#!/bin/sh
# .harness/hooks runs the kaizen gates and then the project checks in .githooks.
set -e
cd "$(dirname "$0")"
git config core.hooksPath .harness/hooks
echo "Git hooks installed (core.hooksPath = .harness/hooks)"
