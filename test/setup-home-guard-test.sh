#!/usr/bin/env bash
# Setup writes to HOME and the machine from whatever checkout it runs in. With the account's own
# HOME it must run only from the canonical dots clone, like the fixture-sync guard in dots-sync.sh.
# DOTS_REAL_HOME stands in for the account's home and every run gets a stubbed PATH, so nothing
# here touches the real home, installs packages or uses the network.

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmp=$(cd -- "$(mktemp -d)" && pwd -P)
trap 'rm -rf "$tmp"' EXIT

stubs="$tmp/stubs"
calls="$tmp/calls"
mkdir -p "$stubs" "$tmp/scratch-tmp"
for name in sudo apt apt-get apk yum brew curl git go python3 rbenv pass gem make wslpath rpm envsubst; do
  printf '#!/bin/sh\nprintf "%s %%s\\n" "$*" >> "%s"\nexit 1\n' "$name" "$calls" > "$stubs/$name"
  chmod +x "$stubs/$name"
done

checkout() {
  mkdir -p "$1"
  cp -R "$repo_root/setup" "$repo_root/bin" "$repo_root/templates" "$repo_root/setup.sh" "$repo_root/bootstrap.sh" "$1/"
}

home="$tmp/home"
canonical="$home/dev/repos/dots"
fixture="$tmp/fixture/dots"
checkout "$canonical"
checkout "$fixture"
mkdir -p "$home/dev/repos/notes" "$home/dev/repos/notes-agent" "$tmp/fixture/notes"

# run [VAR=value...] command...: a setup command with the stand-in real home as HOME.
run() {
  : > "$calls"
  status=0
  output=$(cd "$tmp" && env -i PATH="$stubs:/usr/bin:/bin" TMPDIR="$tmp/scratch-tmp" USER=tester \
    HOME="$home" DOTS_REAL_HOME="$home" HAS_JAMF=0 MACHINE_CLASS=personal "$@" 2>&1 </dev/null) || status=$?
}

home_state() {
  (cd "$home" && find . -print | sort)
}

refused() {
  local label=$1 before
  shift
  before=$(home_state)
  run "$@"
  [[ $status -ne 0 && "$output" == *'Refusing to run dots setup'* ]] ||
    assertion_failed "$label was not refused (exit $status): $output"
  [[ "$(home_state)" == "$before" ]] || assertion_failed "$label changed the real home"
  [[ ! -s "$calls" ]] || assertion_failed "$label ran: $(<"$calls")"
}

allowed() {
  local label=$1
  shift
  run "$@"
  [[ "$output" != *'Refusing to run dots setup'* ]] || assertion_failed "$label was refused: $output"
}

# Direct runs from a fixture checkout with the real HOME inherited.
refused 'fixture setup.sh' bash "$fixture/setup.sh"
refused 'fixture setup.sh --only llm' bash "$fixture/setup.sh" --only llm
refused 'fixture setup.sh --changed' bash "$fixture/setup.sh" --changed
for path in "$fixture"/setup/*.sh; do
  module=${path##*/}
  case "$module" in
    clean.sh | gh.sh | gpg.sh | home-guard.sh | npm-clis.sh | sudo.sh) continue ;; # print, or only define functions
    ghostty.sh) [[ $(uname -s) == Darwin ]] || continue ;; # returns first thing elsewhere
  esac
  refused "fixture setup/$module" bash "$path"
done
refused 'fixture util.sh with the environment step already done' \
  ENV_SETUP_COMPLETE=1 bash -c 'source "$1"' _ "$fixture/setup/util.sh"

# Either half from a fixture is enough to refuse.
refused 'fixture script with the canonical DOTS_REPO' DOTS_REPO="$canonical" bash "$fixture/setup/llm.sh"
refused 'canonical script with a fixture DOTS_REPO' DOTS_REPO="$fixture" bash "$canonical/setup/llm.sh"
refused 'canonical script with a fixture NOTES_REPO' NOTES_REPO="$tmp/fixture/notes" bash "$canonical/setup/llm.sh"
refused 'bootstrap.sh with a fixture DEV_REPOS' DEV_REPOS="$tmp/fixture" bash "$fixture/bootstrap.sh"

# A dry run writes nothing, so it stays available from any checkout.
run bash "$fixture/setup.sh" --dry-run --only go
[[ $status -eq 0 && "$output" == *'Would run setup modules: go'* ]] ||
  assertion_failed "a fixture dry run failed: $output"

# The canonical clone runs as before, through setup.sh and directly.
printf 'printf "go module ran\\n"\n' > "$canonical/setup/go.sh"
printf '#!/bin/sh\nprintf "fingerprint\\n"\n' > "$stubs/python3"
chmod +x "$stubs/python3"
run REPOS_SETUP_COMPLETE=1 bash "$canonical/setup.sh" --only go
[[ $status -eq 0 && "$output" == *'go module ran'* ]] || assertion_failed "canonical setup.sh did not run: $output"
for notes in notes notes-agent; do
  run ENV_SETUP_COMPLETE=1 DOTS_REPO="$canonical" NOTES_REPO="$home/dev/repos/$notes" \
    bash -c 'source "$DOTS_REPO/setup/util.sh"; printf loaded'
  [[ $status -eq 0 && "$output" == loaded ]] || assertion_failed "canonical util.sh with $notes did not load: $output"
done

# A throwaway HOME may run any checkout.
mkdir -p "$tmp/throwaway"
run HOME="$tmp/throwaway" ENV_SETUP_COMPLETE=1 bash -c 'source "$1"; printf loaded' _ "$fixture/setup/util.sh"
[[ $status -eq 0 && "$output" == loaded ]] || assertion_failed "a throwaway HOME was stopped: $output"

# Cloud setup: the canonical path is a link to the attached checkout, which is what runs.
cloud_home="$tmp/cloud-home"
checkout "$tmp/workspace/dots"
mkdir -p "$cloud_home/dev/repos"
ln -s "$tmp/workspace/dots" "$cloud_home/dev/repos/dots"
printf 'printf "llm module ran\\n"\n' > "$tmp/workspace/dots/setup/llm.sh"
run HOME="$cloud_home" DOTS_REAL_HOME="$cloud_home" REPOS_SETUP_COMPLETE=1 bash "$tmp/workspace/dots/setup.sh" --only llm
[[ $status -eq 0 && "$output" == *'llm module ran'* ]] || assertion_failed "cloud setup did not run: $output"

# First bootstrap: no clone exists yet, and the downloaded script can sit anywhere. The stubbed
# package manager stops it just past the guard.
new_home="$tmp/new-home"
mkdir -p "$new_home" "$tmp/downloads"
cp "$repo_root/bootstrap.sh" "$tmp/downloads/"
# On macOS setup puts an installed Homebrew ahead of the stubs, by its full path. A function still
# wins over that, so a developer's Mac installs nothing here.
printf 'brew() { printf "brew %%s\\n" "$*" >> "%s"; return 1; }\n' "$calls" > "$tmp/brew-stub.sh"
allowed 'first bootstrap' HOME="$new_home" DOTS_REAL_HOME="$new_home" BASH_ENV="$tmp/brew-stub.sh" bash "$tmp/downloads/bootstrap.sh"
[[ -s "$calls" ]] || assertion_failed "first bootstrap did not reach package setup: $output"

printf 'setup runs from a fixture stay out of the real home\n'
