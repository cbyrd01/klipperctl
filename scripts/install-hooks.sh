#!/usr/bin/env bash
# Points this clone's git hooks at scripts/git-hooks. Run once per clone.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
git config core.hooksPath scripts/git-hooks
