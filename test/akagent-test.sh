#!/usr/bin/env bash

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
test_root=$(mktemp -d)
trap 'rm -rf "$test_root"' EXIT

home="$test_root/home"
repos="$test_root/repos"
fake_bin="$test_root/bin"
mkdir -p "$home" "$repos" "$fake_bin"

cat > "$fake_bin/git" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

if [[ "$1" == "-C" ]]; then
  shift 2
fi
case "$1" in
  clone)
    mkdir -p "$4/.git"
    ;;
  status)
    ;;
  branch)
    printf 'main\n'
    ;;
  fetch|merge)
    ;;
  *)
    printf 'unexpected fake git command: %s\n' "$*" >&2
    exit 1
    ;;
esac
EOF
chmod +x "$fake_bin/git"

cat > "$fake_bin/go" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

output=''
while [[ $# -gt 0 ]]; do
  if [[ "$1" == '-o' ]]; then
    output="$2"
    shift 2
  else
    shift
  fi
done
cat > "$output" <<'BIN'
#!/usr/bin/env bash
if [[ "${1:-}" == update ]]; then
  printf 'source_changed: false\n'
  exit 0
fi
printf 'fake akagent\n'
BIN
chmod +x "$output"
EOF
chmod +x "$fake_bin/go"

run_installer() {
  HOME="$home" \
    DEV_REPOS="$repos" \
    DOTS_REPO="$repo_root" \
    ENV_SETUP_COMPLETE=1 \
    GO_SETUP_COMPLETE=1 \
    PATH="$fake_bin:$PATH" \
    bash "$repo_root/setup/akagent.sh"
}

aka="$home/.local/bin/aka"
akagent="$home/.local/bin/akagent"

run_installer
[[ -L "$aka" ]] || assertion_failed 'the installer did not create an aka symlink'
[[ "$(readlink "$aka")" == 'akagent' ]] || assertion_failed 'aka does not target the sibling akagent'
[[ -x "$aka" ]] || assertion_failed 'aka is not executable'
[[ "$("$aka")" == 'fake akagent' ]] || assertion_failed 'aka did not invoke the installed akagent'

run_installer
[[ "$(readlink "$aka")" == 'akagent' ]] || assertion_failed 'reinstall changed the relative aka symlink'

rm "$aka"
ln -s "$akagent" "$aka"
run_installer
[[ "$(readlink "$aka")" == 'akagent' ]] ||
  assertion_failed 'reinstall did not make the absolute aka symlink relative'

rm "$aka"
printf 'user command\n' > "$aka"
if run_installer; then
  printf 'installer replaced an unrelated aka file\n' >&2
  exit 1
fi
[[ -f "$aka" ]] || assertion_failed 'the installer removed the unrelated aka file'
[[ "$(cat "$aka")" == 'user command' ]] || assertion_failed 'the installer changed the unrelated aka file'

printf 'akagent-test: ok\n'
