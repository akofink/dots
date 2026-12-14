#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
script="$repo_root/templates/cloud/environment-setup.sh"
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
scratch=$(mktemp -d "${TMPDIR:-/tmp}/cloud-environment-test.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
mkdir -p "$scratch"/{bin,empty,workspace/dots/bin,workspace/notes/.git,workspace/akagent-cli/.git}
: > "$scratch/workspace/dots/.git"

cat > "$scratch/bin/git" <<'GIT'
#!/usr/bin/env bash
case "$2/${3:-}" in
  */notes/status) printf ' M changed\n' ;;
  */akagent-cli/fetch) exit 1 ;;
esac
GIT
chmod +x "$scratch/bin/git"

cat > "$scratch/workspace/dots/bin/cloud-session-setup.sh" <<'SETUP'
[[ "$1" == --llm && "$2" == "$PWD" ]] || exit 99
echo 'HOME is not writable: using scratch mode'
echo 'unexpected output with a fake credential' >&2
exit 7
SETUP

# Redirect the platform-specific paths to scratch so the test can run anywhere.
sed -e "s|/workspace|$scratch/platform-workspace|g" \
  -e "s|/home/user|$scratch/platform-home|g" \
  -e "s|/root/.ccr|$scratch/platform-claude|g" \
  "$script" > "$scratch/environment-setup.sh"

run_setup() (
  cd "$1"
  env CLAUDE_CODE_REMOTE="$2" CCR_AGENT_PROXY_ENABLED= HOME="$scratch" \
    PATH="$scratch/bin:$PATH" bash "$scratch/environment-setup.sh"
)

log="$scratch/workspace/.cloud-environment-setup.log"
run_setup "$scratch/workspace" false > "$scratch/console" 2>&1
grep -Fq 'setup started at' "$log"
grep -Fq "user=$(id -un) HOME=$scratch PWD=$scratch/workspace" "$log"
grep -Fxq "setup root=$scratch/workspace" "$log"
grep -Fxq 'dots: fast-forward check and merge succeeded' "$log"
grep -Fxq 'notes: skipped dirty checkout' "$log"
grep -Fxq 'akagent-cli: fetch failed' "$log"
grep -Fxq 'cloud-session-setup exit=7' "$log"
grep -Fxq 'setup output: HOME is not writable: using scratch mode' "$log"
grep -Fq 'fake credential' "$scratch/console"
grep -Fxq 'cloud-session-setup failed' "$scratch/console"
assert_no_match grep -Fq 'fake credential' "$log"

mv "$log" "$scratch/openai-log"
run_setup "$scratch/workspace" true > "$scratch/claude-out" 2> "$scratch/claude-err"
[[ ! -e "$log" ]] || assertion_failed 'Claude setup unexpectedly wrote a local log'
grep -Fxq 'HOME is not writable: using scratch mode' "$scratch/claude-out"
grep -Fxq 'cloud-session-setup failed' "$scratch/claude-out"
grep -Fq 'fake credential' "$scratch/claude-err"

run_setup "$scratch/empty" false > "$scratch/empty-out"
grep -Fxq 'no setup root found' "$scratch/empty/.cloud-environment-setup.log"

mkdir "$scratch/empty-fallback"
ln -s "$scratch/openai-log" "$scratch/empty-fallback/.cloud-environment-setup.log"
run_setup "$scratch/empty-fallback" false > "$scratch/fallback-out"
grep -Fxq "Cloud environment setup log: $scratch/.cloud-environment-setup.log" "$scratch/fallback-out"
grep -Fxq 'no setup root found' "$scratch/.cloud-environment-setup.log"
