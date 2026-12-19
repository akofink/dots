#!/usr/bin/env bash

if [[ -n "${REPOS_SETUP_COMPLETE:-}" ]]; then
  return
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

if [[ -z "${GIT_SETUP_COMPLETE:-}" ]]; then
  # shellcheck source=setup/git.sh
  source "$script_dir/git.sh"
fi

primary_repo="${DOTS_PRIMARY_REPO:-$DEV_REPOS/dots}"
# A new machine has no clone yet; make it before requiring it. Only the primary path is cloned.
if [[ "$DOTS_REPO" == "$primary_repo" && ! -d "$DOTS_REPO" ]]; then
  mkdir -p "$(dirname -- "$DOTS_REPO")"
  git clone https://github.com/akofink/dots.git "$DOTS_REPO"
  # git.sh ran before there was a clone to turn the hooks on in.
  bash "$DOTS_REPO/bin/install-git-hooks.sh" "$DOTS_REPO" || warn "Failed to enable dots git hooks"
fi

if [[ ! -d "$primary_repo/.git" ]]; then
  echo "Refusing to render machine config: primary dots clone not found at $primary_repo" >&2
  exit 1
fi
actual_repo=$(git -C "$DOTS_REPO" rev-parse --show-toplevel 2>/dev/null) || {
  echo "Refusing to render machine config: $DOTS_REPO is not a Git checkout" >&2
  exit 1
}
primary_repo=$(cd -- "$primary_repo" && pwd -P)
actual_repo=$(cd -- "$actual_repo" && pwd -P)
if [[ "$actual_repo" != "$primary_repo" ]]; then
  echo "Refusing to render machine config from $actual_repo; use the primary dots clone at $primary_repo" >&2
  exit 1
fi

mkdir -p "$DEV_REPOS"

# Work machines sign in their own way, and gh there holds the work account.
if [[ "${MACHINE_CLASS:-personal}" != "work" ]]; then
  # shellcheck source=setup/gh.sh
  source "$DOTS_REPO/setup/gh.sh"
  dots_install_gh
fi

if is_truthy "${SETUP_NOTES_REPO:-1}" && [[ ! -d "$NOTES_REPO" ]]
then
  if [[ "${MACHINE_CLASS:-personal}" != "work" && "$NOTES_REPO_URL" == https://github.com/* ]]; then
    # Git asks gh only once the global config names it as the credential helper.
    eval_template "$DOTS_REPO/templates/.gitconfig" "$HOME/.gitconfig"
    dots_github_login
  fi
  git clone "$NOTES_REPO_URL" "$NOTES_REPO"
fi

eval_template "$DOTS_REPO/templates/gitignore.template" "$HOME/.gitignore" ''
eval_template "$DOTS_REPO/templates/.gitconfig" "$HOME/.gitconfig"
# shellcheck source=setup/ssh.sh
source "$DOTS_REPO/setup/ssh.sh"

export REPOS_SETUP_COMPLETE=1
