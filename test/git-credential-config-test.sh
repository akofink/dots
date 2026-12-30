#!/usr/bin/env bash
# The rendered .gitconfig: gh alone answers for github.com on every machine class, under that class's
# GitHub account.
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmp=$(mktemp -d "${TMPDIR:-/tmp}/git-credential-config.XXXXXX")
trap 'rm -rf "$tmp"' EXIT

# A copy without .githooks, so sourcing setup/git.sh writes nothing to this checkout.
mkdir -p "$tmp/dots" "$tmp/bin"
cp -R "$repo_root/setup" "$repo_root/templates" "$tmp/dots/"
# Both helpers record that Git asked them; the answers are made up.
printf '#!/usr/bin/env bash\necho gh >> "$HOME/asked"\nprintf "username=from-gh\\npassword=fake\\n"\n' > "$tmp/bin/gh"
printf '#!/usr/bin/env bash\necho general >> "$HOME/asked"\nprintf "username=from-general\\npassword=fake\\n"\n' > "$tmp/bin/general"
chmod +x "$tmp/bin/gh" "$tmp/bin/general"

# render <class>: the .gitconfig setup writes for that class, in $home.
render() {
  home="$tmp/$1"
  mkdir -p "$home"
  # shellcheck disable=SC2016 # expanded by the child shell
  env -u GITHUB_CREDENTIAL_CONFIG -u GITHUB_USER -u GIT_EMAIL -u WSL_DISTRO_NAME \
    -u GIT_COMMIT_GPGSIGN -u DOTS_MACHINE_ENV_FILE \
    HOME="$home" MACHINE_CLASS="$1" DOTS_REPO="$tmp/dots" DOTS_SETUP_ENV_ONLY=1 \
    GIT_CREDENTIAL_HELPER="$tmp/bin/general" bash -c '
      source "$DOTS_REPO/setup/util.sh" >/dev/null
      source "$DOTS_REPO/setup/git.sh"
      eval_template "$DOTS_REPO/templates/.gitconfig" "$HOME/.gitconfig"
    ' >/dev/null || assertion_failed "rendering the $1 Git config failed"
}

# asked <host>: which helpers Git runs for a sign-in there.
asked() {
  rm -f "$home/asked"
  printf 'protocol=https\nhost=%s\n\n' "$1" |
    HOME="$home" PATH="$tmp/bin:$PATH" GIT_CONFIG_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0 git -C "$home" credential fill >/dev/null ||
    assertion_failed "git credential fill failed for $1"
  cat "$home/asked"
}

for class in personal agent work; do
  render "$class"
  expected_user=akofink
  [[ "$class" != work ]] || expected_user=akofink-atlassian
  [[ "$(HOME="$home" git config --global --get credential.https://github.com.username)" == "$expected_user" ]] ||
    assertion_failed "$class: expected the GitHub username $expected_user"
  helpers=$(HOME="$home" git config --global --get-all credential.https://github.com.helper)
  [[ "$helpers" == $'\n!gh auth git-credential' ]] ||
    assertion_failed "$class: expected an empty helper then gh for github.com, got: $helpers"
  [[ "$(asked github.com)" == gh ]] || assertion_failed "$class: Git did not ask gh alone for github.com"
  [[ "$(asked example.invalid)" == general ]] || assertion_failed "$class: another host lost the general helper"
done

# Commits are signed unless the host opts out, here through machine.env.
render personal
[[ "$(HOME="$home" git config --global --get commit.gpgsign)" == true ]] ||
  assertion_failed "expected signed commits by default"
mkdir -p "$tmp/agent/.config/dots"
echo 'export GIT_COMMIT_GPGSIGN=false' > "$tmp/agent/.config/dots/machine.env"
render agent
[[ "$(HOME="$home" git config --global --get commit.gpgsign)" == false ]] ||
  assertion_failed "machine.env did not turn commit signing off"

printf 'the rendered Git config asks gh alone for github.com on every machine class\n'
