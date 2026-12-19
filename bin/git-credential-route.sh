#!/usr/bin/env bash
# On a work machine, keep Git's GitHub sign-in on the general credential helper.
#
# There `gh` is signed in to the work account, which cannot reach the repositories dots and notes
# live in; Git reads those through the general helper that setup configures. `gh auth login` and
# `gh auth setup-git` add sections to the global Git config that hand GitHub to gh instead, and every
# fetch and push of those repositories then fails. Setup renders no such section for a work machine
# (setup/git.sh); this takes out one that was added later. `syncdots` runs it before its Git work.
# Other machine classes, and a GitHub helper that is not gh, are left alone. Always exits 0.
set -uo pipefail

command -v git >/dev/null 2>&1 || exit 0

# gh writes its own path, quoted when it needs to be.
gh_helper="gh['\"]? auth git-credential"
found=()
for host in github.com gist.github.com; do
  helpers=$(git config --global --get-all "credential.https://$host.helper" 2>/dev/null)
  [[ ! "$helpers" =~ $gh_helper ]] || found+=("$host")
done
(( ${#found[@]} > 0 )) || exit 0

# Only now, with something to do, pay for resolving the machine class the way setup does.
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
class=$(DOTS_REPO="$repo" DOTS_SETUP_ENV_ONLY=1 bash -c 'source "$DOTS_REPO/setup/util.sh" >/dev/null && printf %s "$MACHINE_CLASS"') || exit 0
[[ "$class" == work ]] || exit 0

for host in "${found[@]}"; do
  section="credential.https://$host"
  if ! git config --global --unset-all "$section.helper"; then
    printf 'Unable to take gh out of the Git credential helpers for %s\n' "$host" >&2
    continue
  fi
  # Git can leave the header of the emptied section behind.
  names=$(git config --global --list --name-only 2>/dev/null)
  [[ "$names" == *"$section."* ]] || git config --global --remove-section "$section" 2>/dev/null || :
  printf 'Git signs in to %s through the general credential helper again: gh had replaced it, and on a work machine gh cannot reach the dots and notes repositories\n' "$host" >&2
done
exit 0
