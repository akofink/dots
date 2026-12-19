#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# The whole script is one block, so bash parses all of it before running any: piped, bash reads
# the script from stdin, and a child that reads stdin would otherwise eat the rest of it.
printf '#!/usr/bin/env bash\n{\n' > "$ROOT_DIR/bootstrap.sh"
cat "$ROOT_DIR/setup/home-guard.sh" >> "$ROOT_DIR/bootstrap.sh"
cat "$ROOT_DIR/setup/sudo.sh" >> "$ROOT_DIR/bootstrap.sh"
cat "$ROOT_DIR/setup/env.sh" >> "$ROOT_DIR/bootstrap.sh"
cat "$ROOT_DIR/setup/util.sh" >> "$ROOT_DIR/bootstrap.sh"

cat "$ROOT_DIR/setup/git.sh" >> "$ROOT_DIR/bootstrap.sh"
cat "$ROOT_DIR/setup/repos.sh" >> "$ROOT_DIR/bootstrap.sh"

printf '%s\n' '(cd "$DOTS_REPO" && ./setup.sh "$@")' '}' >> "$ROOT_DIR/bootstrap.sh"
chmod +x "$ROOT_DIR/bootstrap.sh"
