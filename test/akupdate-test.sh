#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin"

for command in brew pi claude codex atlas; do
  cat > "$tmp/bin/$command" <<'STUB'
#!/usr/bin/env bash
printf '%s %s\n' "$(basename "$0")" "$*" >> "$CALL_LOG"
if [[ "${FAIL_COMMAND:-}" == "$(basename "$0")" ]]; then
  exit 17
fi
STUB
  chmod +x "$tmp/bin/$command"
done
for command in sudo apt-get npm uv rustup; do
  cat > "$tmp/bin/$command" <<'STUB'
#!/usr/bin/env bash
printf '%s %s\n' "$(basename "$0")" "$*" >> "$CALL_LOG"
STUB
  chmod +x "$tmp/bin/$command"
done

cat > "$tmp/bin/cargo" <<'STUB'
#!/usr/bin/env bash
printf '%s %s\n' "$(basename "$0")" "$*" >> "$CALL_LOG"
if [[ "$1 $2" == "install --list" ]]; then
  printf 'mdbook v0.5.4:\n    mdbook\nripgrep v13.0.0:\n    rg\nlocal v0.1.0 (/src/local):\n    local\n'
fi
STUB
chmod +x "$tmp/bin/cargo"

export CALL_LOG="$tmp/calls"
# Not the host's own opt-out.
unset DOTS_APT_UPGRADE
export DOTS_MACHINE_ENV_FILE="$tmp/none"
export PATH="$tmp/bin:$PATH"

MACHINE_CLASS=personal bash "$repo_root/bin/akupdate.sh" > "$tmp/personal.out"
grep -q '^brew update$' "$CALL_LOG"
grep -q '^brew upgrade$' "$CALL_LOG"
grep -q '^pi update --all$' "$CALL_LOG"
grep -q '^claude update$' "$CALL_LOG"
grep -q '^codex update$' "$CALL_LOG"
grep -q '^sudo -n apt-get update$' "$CALL_LOG"
assert_no_match grep -q '^atlas ' "$CALL_LOG"
grep -q '^uv tool upgrade --all$' "$CALL_LOG"
grep -q '^rustup update$' "$CALL_LOG"
grep -q '^cargo install --locked mdbook ripgrep$' "$CALL_LOG"
grep -q 'Pi and extensions: OK' "$tmp/personal.out"

: > "$CALL_LOG"
if MACHINE_CLASS=work FAIL_COMMAND=pi bash "$repo_root/bin/akupdate.sh" > "$tmp/work.out"; then
  echo 'Expected failed update to return nonzero' >&2
  exit 1
fi
grep -q '^atlas update$' "$CALL_LOG"
grep -q '^atlas plugin update --all$' "$CALL_LOG"
grep -q 'Pi and extensions: FAILED (exit 17)' "$tmp/work.out"
grep -q 'Atlas CLI: OK' "$tmp/work.out"
grep -q 'Atlas plugins: OK' "$tmp/work.out"

: > "$CALL_LOG"
MACHINE_CLASS=work bash "$repo_root/bin/akupdate.sh" --warmup-weekly > "$tmp/work-weekly.out"
[[ ! -s "$CALL_LOG" ]] || assertion_failed 'weekly warmup ran package updates on a work machine'
grep -q 'Package updates: deferred by work machine policy' "$tmp/work-weekly.out"
MACHINE_CLASS=personal bash "$repo_root/bin/akupdate.sh" --warmup-weekly > "$tmp/personal-weekly.out"
grep -q '^brew update$' "$CALL_LOG"
grep -q '^sudo -n apt-get update$' "$CALL_LOG"
grep -q '^npm update -g --no-fund --no-audit$' "$CALL_LOG"
grep -q '^uv tool upgrade --all$' "$CALL_LOG"
grep -q '^rustup update$' "$CALL_LOG"
grep -q '^cargo install --locked mdbook ripgrep$' "$CALL_LOG"

# A host can turn the APT upgrade off, in the environment or in machine.env; the rest still runs.
: > "$CALL_LOG"
# The false conditional on the last line must not undo the opt-out.
printf 'export DOTS_APT_UPGRADE=0\n[ -d /nonexistent ] && export FOO=1\n' > "$tmp/machine.env"
MACHINE_CLASS=personal DOTS_MACHINE_ENV_FILE="$tmp/machine.env" \
  bash "$repo_root/bin/akupdate.sh" --warmup-weekly > "$tmp/no-apt.out"
assert_no_match grep -q 'apt-get' "$CALL_LOG"
grep -q '^npm update -g --no-fund --no-audit$' "$CALL_LOG"
: > "$CALL_LOG"
MACHINE_CLASS=personal DOTS_APT_UPGRADE=0 bash "$repo_root/bin/akupdate.sh" > "$tmp/no-apt-env.out"
assert_no_match grep -q 'apt-get' "$CALL_LOG"

echo 'akupdate tests passed'
