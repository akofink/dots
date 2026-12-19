#!/usr/bin/env bash
# bin/git-credential-route.sh: on a work machine gh is taken out of Git's GitHub credential helpers,
# and nothing else in the global Git config changes.
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
script="$repo_root/bin/git-credential-route.sh"
tmp=$(mktemp -d "${TMPDIR:-/tmp}/git-credential-route.XXXXXX")
trap 'rm -rf "$tmp"' EXIT

# What `gh auth setup-git` writes after the rendered template, here for both hosts.
gh_sections() {
  local host
  for host in github.com gist.github.com; do
    printf '[credential "https://%s"]\n\thelper = \n\thelper = !/opt/homebrew/bin/gh auth git-credential\n' "$host"
  done
}
rendered=$'[user]\n  name = Test\n[credential]\n  helper = store\n[push]\n  default = simple\n'

# route <class> <home>: stderr in $output; the script never fails.
route() {
  output=$(HOME="$2" MACHINE_CLASS="$1" bash "$script" 2>&1 >/dev/null) ||
    assertion_failed "the script failed for a $1 machine: $output"
}
helpers() { HOME="$1" git config --global --get-all "credential.https://$2.helper" || :; }

# A work machine: both of gh's sections go, the rest stays as it was, and the run says what it did.
home="$tmp/work"
mkdir -p "$home"
{ printf '%s' "$rendered"; gh_sections; } > "$home/.gitconfig"
route work "$home"
[[ "$(<"$home/.gitconfig")"$'\n' == "$rendered" ]] ||
  assertion_failed "a work machine's Git config is not the rendered one again: $(<"$home/.gitconfig")"
[[ "$output" == *'github.com through the general credential helper again'* && "$output" == *'gist.github.com through'* ]] ||
  assertion_failed "the run did not name both hosts: $output"
before=$(<"$home/.gitconfig")
route work "$home"
[[ -z "$output" && "$(<"$home/.gitconfig")" == "$before" ]] || assertion_failed 'a second run was not a silent no-op'

# Other keys of the section survive; only the helpers go.
home="$tmp/work-username"
mkdir -p "$home"
printf '[credential "https://github.com"]\n\tusername = someone\n\thelper = \n\thelper = !gh auth git-credential\n' > "$home/.gitconfig"
route work "$home"
[[ -z "$(helpers "$home" github.com)" ]] || assertion_failed 'gh stayed a helper beside another key'
[[ "$(HOME="$home" git config --global credential.https://github.com.username)" == someone ]] ||
  assertion_failed 'another key of the GitHub credential section was lost'

# gh quotes its path when it has to.
home="$tmp/work-quoted"
mkdir -p "$home"
HOME="$home" git config --global credential.https://github.com.helper "!'/opt/my tools/gh' auth git-credential"
route work "$home"
[[ -z "$(helpers "$home" github.com)" ]] || assertion_failed 'gh under a quoted path stayed a helper'

# A GitHub helper that is not gh is someone's own choice.
home="$tmp/work-other-helper"
mkdir -p "$home"
printf '[credential "https://github.com"]\n\thelper = \n\thelper = !glab auth git-credential\n' > "$home/.gitconfig"
before=$(<"$home/.gitconfig")
route work "$home"
[[ -z "$output" && "$(<"$home/.gitconfig")" == "$before" ]] || assertion_failed 'a helper other than gh was touched'

# Personal and agent machines use gh for GitHub: the template renders that section there.
for class in personal agent; do
  home="$tmp/$class"
  mkdir -p "$home"
  { printf '%s' "$rendered"; gh_sections; } > "$home/.gitconfig"
  before=$(<"$home/.gitconfig")
  route "$class" "$home"
  [[ -z "$output" && "$(<"$home/.gitconfig")" == "$before" ]] ||
    assertion_failed "the Git config of a $class machine was changed"
done

# No global Git config at all: nothing to do, and none is created.
home="$tmp/empty"
mkdir -p "$home"
route work "$home"
[[ -z "$output" && ! -e "$home/.gitconfig" ]] || assertion_failed 'a run without a Git config did something'

printf 'git-credential-route keeps gh out of the GitHub credential helpers on work machines only\n'
