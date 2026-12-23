#!/usr/bin/env bash
# Install or remove the vim-peek link mod; see herdr/install-mod.sh.
# Usage: herdr/install-vim-peek.sh [install|remove]
set -euo pipefail
exec "$(dirname -- "${BASH_SOURCE[0]}")/install-mod.sh" vim-peek "${1:-install}"
