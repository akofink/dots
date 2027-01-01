#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
command -v shellcheck >/dev/null 2>&1 || { printf 'git-hooks-test: skipped (shellcheck not installed)\n'; exit 0; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com

fail() { echo "git-hooks-test: $*" >&2; exit 1; }
# Without any pre-commit framework: shellcheck's directory plus the system ones.
commit() { PATH="$(dirname "$(command -v shellcheck)"):/usr/bin:/bin" git commit -qm "$1" >"$tmp/out" 2>&1; }

git init -q "$tmp/r"
cd "$tmp/r"
git config commit.gpgsign false
mkdir bin
cp -R "$repo_root/.githooks" .githooks
cp "$repo_root"/bin/{install-git-hooks,lint-shell,verify-staged}.sh bin/
# The shared target runs on a copy of the index, with the hook's Git variables removed.
# shellcheck disable=SC2016 # expanded by make and its shell
printf 'verify:\n\t@bash bin/lint-shell.sh\n\t@test -z "$$GIT_DIR$$GIT_INDEX_FILE"\n\t@test ! -e untracked\n' > Makefile
PATH="$tmp/nopip:$PATH" bash bin/install-git-hooks.sh "$tmp/r" >/dev/null
[[ "$(git config core.hooksPath)" == .githooks ]] || fail 'the Git hook installer did not set core.hooksPath'
git add -A

bad() { printf '#!/usr/bin/env bash\nx= echo hi\n' > a.sh; }   # SC1007
good() { printf '#!/usr/bin/env bash\necho hi\n' > a.sh; }
bad; git add a.sh; good
if commit bad; then fail 'unstaged fix let a staged ShellCheck warning through'; fi
good; git add a.sh; bad
touch untracked
commit good || { cat "$tmp/out" >&2; fail 'unstaged or untracked files failed a clean commit'; }
grep -qx 'x= echo hi' a.sh || fail 'the hook changed an unstaged edit'

# macOS: the user's tools go ahead of the system ones, whatever the caller's PATH. Elsewhere it is left alone.
mkdir -p "$tmp/home/.local/bin" "$tmp/home/.rbenv/shims"
# shellcheck disable=SC2016 # expanded by make and its shell
printf 'verify:\n\t@printf "%%s\\n" "$$PATH" > "$$PATH_SEEN"\n' > Makefile
git add Makefile
caller="$(dirname "$(command -v shellcheck)"):/usr/bin:/bin"
seen() {
  env HOME="$tmp/home" XDG_CACHE_HOME="$tmp/cache" PATH="$caller" PATH_SEEN="$tmp/path" OSTYPE="$1" \
    bash bin/verify-staged.sh
  cat "$tmp/path"
}
mine="$tmp/home/.rbenv/shims:$tmp/home/.local/bin:"
got=$(seen darwin25)
[[ "$got" == "$mine"*"$caller" ]] || fail "on macOS the tests got PATH=$got"
got=$(seen linux-gnu)
[[ "$got" == "$caller" ]] || fail "off macOS the hook changed PATH to $got"

# One command everywhere: no pre-push check, and each caller runs the same target.
[[ ! -e "$repo_root/.githooks/pre-push" ]] || fail 'the repository gained a pre-push hook'
grep -qx 'verify: check test notes-consumers' "$repo_root/Makefile"
grep -q 'run: make verify' "$repo_root/.github/workflows/check.yml"
grep -q 'run: PATH=.* make verify$' "$repo_root/.github/workflows/macos.yml"
grep -q 'entry: ./bin/verify-staged.sh' "$repo_root/.pre-commit-config.yaml"
grep -q 'make -C "$snapshot" --no-print-directory verify' "$repo_root/bin/verify-staged.sh"
printf 'git-hooks-test: ok\n'
