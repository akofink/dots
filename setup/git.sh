#!/usr/bin/env bash

if [[ -n "${GIT_SETUP_COMPLETE:-}" ]]; then
  return
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

if [[ -z "${UTIL_SETUP_COMPLETE:-}" ]]; then
  # shellcheck source=setup/util.sh
  source "$script_dir/util.sh"
fi

if command -v rpm &>/dev/null && rpm -q gnupg2-minimal &>/dev/null && ! command -v gpg-agent &>/dev/null; then
  "${PKG_MGR[@]}" swap -y gnupg2-minimal gnupg2
fi

command -v git &>/dev/null || "${PKG_INSTALL[@]}" git

_default_git_email="ajkofink@gmail.com"
_default_github_user="akofink"
if [[ "${MACHINE_CLASS:-personal}" == "work" ]]; then
  _default_git_email="akofink@atlassian.com"
  # The work account is a collaborator on the dots and notes repositories.
  _default_github_user="akofink-atlassian"
fi
# The empty helper resets the list, so gh alone answers for github.com, not the general helper first.
_default_github_credential_config="[credential \"https://github.com\"]"$'\n'"  username = ${_default_github_user}"$'\n  helper =\n  helper = !gh auth git-credential'
export GIT_EMAIL="${GIT_EMAIL:-"${_default_git_email}"}"

export GIT_SIGNINGKEY="${GIT_SIGNINGKEY:-"2C911B0A!"}"
# A host without the signing key sets GIT_COMMIT_GPGSIGN=false in machine.env, or its commits fail.
# setup/env.sh reads that file only while MACHINE_CLASS is unset, so read it here too.
_dots_machine_env="${DOTS_MACHINE_ENV_FILE:-$HOME/.config/dots/machine.env}"
if [[ -z "${GIT_COMMIT_GPGSIGN+x}" && -r "$_dots_machine_env" ]]; then
  # shellcheck source=/dev/null
  GIT_COMMIT_GPGSIGN=$(source "$_dots_machine_env" >/dev/null && printf '%s' "${GIT_COMMIT_GPGSIGN:-}")
fi
unset _dots_machine_env
export GIT_COMMIT_GPGSIGN="${GIT_COMMIT_GPGSIGN:-true}"
export GIT_GPG_PROGRAM="${GIT_GPG_PROGRAM:-"$DOTS_REPO/bin/git-gpg.sh"}"
export GITHUB_USER="${GITHUB_USER:-"${_default_github_user}"}"
export GITHUB_CREDENTIAL_CONFIG="${GITHUB_CREDENTIAL_CONFIG:-"${_default_github_credential_config}"}"
if [[ -n "$WSL_DISTRO_NAME" ]]; then
  GIT_CREDENTIAL_HELPER=${GIT_CREDENTIAL_HELPER:-"/mnt/c/Program\\\\ Files/Git/mingw64/bin/git-credential-manager.exe"}
elif [[ "$PLATFORM" == "Darwin" ]]; then
  GIT_CREDENTIAL_HELPER=${GIT_CREDENTIAL_HELPER:-"osxkeychain"}
fi
export GIT_CREDENTIAL_HELPER=${GIT_CREDENTIAL_HELPER:-"store"}

# Run ShellCheck on commit and push like CI does (tracked hooks in .githooks).
if [[ -d "$DOTS_REPO/.githooks" ]]; then
  bash "$DOTS_REPO/bin/install-git-hooks.sh" "$DOTS_REPO" || warn "Failed to enable dots git hooks"
fi

export GIT_SETUP_COMPLETE=1
