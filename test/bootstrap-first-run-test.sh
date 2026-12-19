#!/usr/bin/env bash
# bootstrap.sh on a new machine, run as a file and piped like `curl ... | bash`, from an empty
# throwaway HOME. Installers are stubs, Linux is faked, and the only clones git will make are of
# local bare repositories, so nothing here installs packages or uses the network. The clone holds
# this checkout's setup scripts, with the go module replaced by one that records what reached it.

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmp=$(cd -- "$(mktemp -d)" && pwd -P)
trap 'rm -rf "$tmp"' EXIT

real_git=$(command -v git)
stubs="$tmp/stubs"
mkdir -p "$stubs" "$tmp/scratch-tmp"
stub() {
  printf '#!/bin/sh\n%s\n' "$2" > "$stubs/$1"
  chmod +x "$stubs/$1"
}
# The installers read stdin, as a password prompt or a package manager can. Piped, that is the
# pipe bash is reading the script from.
for name in yum apt apt-get apk brew; do
  # shellcheck disable=SC2016 # expanded by the stub
  stub "$name" 'cat >/dev/null; : > "$HOME/stdin-read"'
done
# sudo's own credential calls read no stdin; a command run through it does.
# shellcheck disable=SC2016 # expanded by the stub
stub sudo 'echo "sudo $*" >> "$HOME/calls"; case "$1" in -*) exit 0 ;; esac; cat >/dev/null; : > "$HOME/stdin-read"'
for name in rg python3 shellcheck; do
  stub "$name" 'exit 0'
done
stub uname 'echo Linux'
# Signed out, so bootstrap has to ask for a login before it can clone notes.
# shellcheck disable=SC2016 # expanded by the stub
stub gh 'echo "$*" >> "$HOME/gh-calls"; echo "gh $*" >> "$HOME/calls"; [ "$2" != status ]'
stub envsubst 'cat >/dev/null; echo "# rendered"'
stub curl 'echo "unexpected curl $*" >&2; exit 1'
stub git "if [ \"\$1\" = clone ]; then
  case \"\$2\" in
    https://github.com/akofink/dots.git) exec '$real_git' clone -q '$tmp/dots.git' \"\$3\" ;;
    https://github.com/akofink/notes.git)
      [ ! -f \"\$HOME/.gitconfig\" ] || : > \"\$HOME/config-before-notes\"
      exec '$real_git' clone -q '$tmp/notes.git' \"\$3\" ;;
    *) echo \"unexpected clone \$*\" >&2; exit 1 ;;
  esac
fi
exec '$real_git' \"\$@\""

fixture_git() {
  env -i PATH="$PATH" HOME="$tmp" GIT_CONFIG_NOSYSTEM=1 "$real_git" \
    -c user.name=test -c user.email=test@example.invalid -c commit.gpgsign=false \
    -c init.defaultBranch=main "$@"
}
mkdir -p "$tmp/dots-src"
cp -R "$repo_root/setup" "$repo_root/templates" "$repo_root/setup.sh" "$repo_root/.githooks" "$tmp/dots-src/"
mkdir "$tmp/dots-src/bin"
cp "$repo_root/bin/install-git-hooks.sh" "$tmp/dots-src/bin/"
# shellcheck disable=SC2016 # expanded by the recording module
printf 'printf "%%s %%s\\n" "$MACHINE_CLASS" "$DOTS_REPO" > "$HOME/setup-ran"\n' > "$tmp/dots-src/setup/go.sh"
for name in dots notes; do
  [[ $name == dots ]] || { mkdir "$tmp/notes-src"; printf 'notes\n' > "$tmp/notes-src/README.md"; }
  fixture_git -C "$tmp/$name-src" init -q
  fixture_git -C "$tmp/$name-src" add -A
  fixture_git -C "$tmp/$name-src" commit -q -m fixture
  fixture_git clone -q --bare "$tmp/$name-src" "$tmp/$name.git"
done

# The generated script under test comes from these sources; the committed one must match it,
# because the committed file is what a new machine downloads.
mkdir -p "$tmp/generate" "$tmp/downloads"
cp -R "$repo_root/setup" "$repo_root/create_bootstrap.sh" "$tmp/generate/"
bash "$tmp/generate/create_bootstrap.sh"
cmp -s "$tmp/generate/bootstrap.sh" "$repo_root/bootstrap.sh" ||
  assertion_failed 'bootstrap.sh is stale: run ./create_bootstrap.sh'
script="$tmp/downloads/bootstrap.sh"
cp "$tmp/generate/bootstrap.sh" "$script"

# bootstrap <file|pipe> <home> [VAR=value...]: run it with that home standing in for the real one.
bootstrap() {
  local mode=$1 home=$2
  shift 2
  mkdir -p "$home" "$tmp/elsewhere/cwd"
  rm -f "$home/setup-ran" "$home/stdin-read"
  local -a command=(env -i PATH="$stubs:/usr/bin:/bin" TMPDIR="$tmp/scratch-tmp" USER=tester
    GIT_CONFIG_NOSYSTEM=1 HOME="$home" DOTS_REAL_HOME="$home" "$@" bash)
  status=0
  if [[ $mode == pipe ]]; then
    output=$(cd "$tmp/elsewhere/cwd" && "${command[@]}" -s -- --only go < "$script" 2>&1) || status=$?
  else
    output=$(cd "$tmp/elsewhere/cwd" && "${command[@]}" "$script" --only go 2>&1 </dev/null) || status=$?
  fi
}

bootstrapped() {
  local label=$1 home=$2 class=$3
  [[ $status -eq 0 ]] || assertion_failed "$label failed (exit $status): $output"
  [[ "$output" != *'command not found'* ]] || assertion_failed "$label called something undefined: $output"
  [[ -d "$home/dev/repos/dots/.git" ]] || assertion_failed "$label left no dots clone: $output"
  [[ -f "$home/dev/repos/notes/README.md" ]] || assertion_failed "$label left no notes clone: $output"
  [[ -f "$home/stdin-read" ]] || assertion_failed "$label never ran a stdin-reading installer: $output"
  [[ "$("$real_git" -C "$home/dev/repos/dots" config --local --get core.hooksPath || true)" == .githooks ]] ||
    assertion_failed "$label left the dots git hooks off: $output"
  [[ -f "$home/.gitconfig" ]] || assertion_failed "$label rendered no .gitconfig: $output"
  [[ -f "$home/setup-ran" ]] || assertion_failed "$label never reached setup.sh's modules: $output"
  [[ "$(<"$home/setup-ran")" == "$class $home/dev/repos/dots" ]] ||
    assertion_failed "$label: expected '$class $home/dev/repos/dots', setup saw '$(<"$home/setup-ran")'"
}

for mode in file pipe; do
  bootstrap "$mode" "$tmp/$mode-personal" HAS_JAMF=0
  bootstrapped "$mode bootstrap" "$tmp/$mode-personal" personal
  [[ -f "$tmp/$mode-personal/config-before-notes" ]] ||
    assertion_failed "$mode bootstrap cloned notes before naming gh as a credential helper: $output"
  # With a terminal it logs in; without one it says how to.
  [[ "$(<"$tmp/$mode-personal/gh-calls")" == *'auth login'* || "$output" == *'run: gh auth login'* ]] ||
    assertion_failed "$mode bootstrap never asked for a GitHub login: $output"

  bootstrap "$mode" "$tmp/$mode-jamf" HAS_JAMF=1
  bootstrapped "$mode bootstrap on a Jamf host" "$tmp/$mode-jamf" work
  # A work machine signs Git in through gh too: its account can reach the notes repository.
  [[ -f "$tmp/$mode-jamf/config-before-notes" ]] ||
    assertion_failed "$mode bootstrap on a Jamf host cloned notes before naming gh as a credential helper: $output"
  [[ "$(<"$tmp/$mode-jamf/gh-calls")" == *'auth login'* || "$output" == *'run: gh auth login'* ]] ||
    assertion_failed "$mode bootstrap on a Jamf host never asked for a GitHub login: $output"

  [[ "$(head -n 1 "$tmp/$mode-personal/calls")" == 'sudo -n true' ]] ||
    assertion_failed "$mode bootstrap did not settle sudo first: $(<"$tmp/$mode-personal/calls")"
  ! grep -Eq '^sudo -' "$tmp/$mode-jamf/calls" ||
    assertion_failed "$mode bootstrap on a Jamf host primed sudo: $(<"$tmp/$mode-jamf/calls")"

  # A second run finds the clone already there.
  bootstrap "$mode" "$tmp/$mode-personal" HAS_JAMF=0
  bootstrapped "$mode bootstrap with an existing clone" "$tmp/$mode-personal" personal
done

# Only the primary path is cloned; any other missing DOTS_REPO is still refused.
home="$tmp/other-home"
bootstrap file "$home" HAS_JAMF=0 DOTS_REAL_HOME="$tmp/not-this-home" DOTS_REPO="$tmp/other-dots"
[[ $status -ne 0 && "$output" == *'Refusing to render machine config'* ]] ||
  assertion_failed "a non-primary DOTS_REPO was not refused (exit $status): $output"
[[ ! -e "$tmp/other-dots" && ! -e "$home/dev/repos/dots" && ! -e "$home/.gitconfig" ]] ||
  assertion_failed "a refused bootstrap cloned or rendered config: $output"

# Piped, the home guard checks the DOTS_REPO it will use, as it does for the file.
home="$tmp/guard-home"
mkdir -p "$tmp/real"
bootstrap pipe "$home" HAS_JAMF=0 DOTS_REPO="$tmp/other-dots"
[[ $status -ne 0 && "$output" == *'Refusing to run dots setup'* ]] ||
  assertion_failed "a piped bootstrap with a fixture DOTS_REPO and the real home was not refused (exit $status): $output"
[[ -z "$(ls -A "$home")" ]] || assertion_failed "a refused piped bootstrap wrote to the home: $output"

printf 'bootstrap.sh sets up a new machine from a file and from a pipe\n'
