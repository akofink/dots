#!/usr/bin/env bash
# The interactive steps of setup, with stubbed sudo and gh, with and without a controlling
# terminal, so no password is asked for and the host's gh stays out of it.

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
bash_bin=$(command -v bash)
python=$(command -v python3)
sleep_bin=$(command -v sleep)

mkdir "$tmp/bin"
stub() {
  printf '#!/bin/sh\n%s\n' "$2" > "$tmp/bin/$1"
  chmod +x "$tmp/bin/$1"
}
# `-n true` fails until `-v` has "taken a password"; SUDO_STUB=nopasswd or denied overrides.
# shellcheck disable=SC2016 # expanded by the stub
stub sudo 'echo "$*" >> "$CALLS"
case "$*" in
  "-n true") [ "$SUDO_STUB" = nopasswd ] ;;
  -v) [ "$SUDO_STUB" != denied ] ;;
esac'
# shellcheck disable=SC2016 # expanded by the stub
stub gh 'case "$*" in
  "auth status"*) [ "$GH_STUB" = signed-in ] ;;
  "auth login --help") echo "--git-protocol" ;;
  *) echo "$*" >> "$CALLS" ;;
esac'
# Short keepalive rounds.
stub sleep "exec '$sleep_bin' 0.1"

# run <tty|notty> <machine class> <sudo stub> <script> [VAR=value...]
run() {
  local terminal=$1 class=$2 sudo_stub=$3 script=$4
  shift 4
  rm -f "$tmp/calls"
  : > "$tmp/calls"
  # Not pty.spawn: before Python 3.12 it waits forever on macOS once the child is gone.
  local driver='import os, pty, sys
pid, fd = pty.fork()
if not pid:
    os.execvp(sys.argv[1], sys.argv[1:])
while True:
    try:
        data = os.read(fd, 4096)
    except OSError:  # Linux reports the closed terminal this way
        break
    if not data:
        break
    os.write(1, data)
sys.exit(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]))'
  [[ $terminal == tty ]] ||
    driver='import subprocess, sys; sys.exit(subprocess.run(sys.argv[1:], start_new_session=True).returncode)'
  output=$("$python" -I -c "$driver" env -i PATH="$tmp/bin:/usr/bin:/bin" HOME="$tmp" CALLS="$tmp/calls" \
    MACHINE_CLASS="$class" SUDO_STUB="$sudo_stub" "$@" "$bash_bin" -c "set -e
      warn() { echo \"\$@\" >&2; }
      SUDO=(sudo)
      source '$repo_root/setup/sudo.sh'
      source '$repo_root/setup/gh.sh'
      $script" 2>&1 </dev/null) || assertion_failed "setup steps failed: $output"
  calls=$(<"$tmp/calls")
}

# The keepalive refreshes while setup runs, and stops with it.
# shellcheck disable=SC2016 # expanded by the child shell
run tty personal password 'dots_prime_sudo; dots_prime_sudo; "'"$sleep_bin"'" 1; echo "$DOTS_SUDO_KEEPALIVE" > "$HOME/pid"; wait'
[[ "$calls" == $'-n true\n-v\n-n -v'* ]] || assertion_failed "sudo was not primed and kept alive: $calls"
[[ $(grep -cx -- -v "$tmp/calls") == 1 ]] || assertion_failed "sudo was asked for twice: $calls"
for _ in {1..50}; do
  kill -0 "$(<"$tmp/pid")" 2>/dev/null || break
  "$sleep_bin" 0.1
done
! kill -0 "$(<"$tmp/pid")" 2>/dev/null || assertion_failed 'the sudo keepalive outlived setup'

run notty personal nopasswd 'dots_prime_sudo'
[[ "$calls" == '-n true'* && "$calls" != *$'\n-v'* ]] || assertion_failed "passwordless sudo prompted: $calls"
run notty personal password 'dots_prime_sudo; echo "pid=${DOTS_SUDO_KEEPALIVE:-none}"'
[[ "$calls" == '-n true' && "$output" == *pid=none* ]] || assertion_failed "sudo prompted without a terminal: $calls $output"
run tty personal denied 'dots_prime_sudo; echo "pid=${DOTS_SUDO_KEEPALIVE:-none}"'
[[ "$output" == *'will ask again'* && "$output" == *pid=none* ]] || assertion_failed "a refused sudo was not tolerated: $output"
run tty work password 'dots_prime_sudo'
[[ -z "$calls" ]] || assertion_failed "a work machine primed sudo: $calls"
run tty personal password 'SUDO=(); dots_prime_sudo'
[[ -z "$calls" ]] || assertion_failed "root primed sudo: $calls"

hint='https://github.com/login/device'
run tty personal password 'dots_github_login'
[[ "$calls" == 'auth login --hostname github.com --web --git-protocol https' && "$output" == *"$hint"* ]] ||
  assertion_failed "no login with a headless hint: $calls $output"
run tty personal password 'dots_github_login' GH_STUB=signed-in
[[ -z "$calls" && "$output" != *"$hint"* ]] || assertion_failed "a signed-in gh was asked to log in: $calls $output"
run notty personal password 'dots_github_login'
[[ -z "$calls" && "$output" == *'run: gh auth login'* && "$output" != *"$hint"* ]] ||
  assertion_failed "without a terminal: $calls $output"

printf 'setup asks for sudo and the GitHub login without blocking an unattended run\n'
