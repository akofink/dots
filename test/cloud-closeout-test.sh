#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com
closeout="$repo_root/bin/cloud-closeout.sh"
# Exercise Claude closeout against the local fixture regardless of the test host.
unset CLOUD_PROVIDER
export CLAUDE_CODE_REMOTE=true

git init -q --bare "$tmp/origin.git" -b main
git clone -q "$tmp/origin.git" "$tmp/seed" 2>/dev/null
(cd "$tmp/seed" && git checkout -q -b main && printf a > a && git add a && git commit -qm a && git push -q origin main)
mkdir "$tmp/root"
git clone -q "$tmp/origin.git" "$tmp/root/repo"

cd "$tmp/root/repo"
git checkout -q -b claude/slug
printf b > b && git add b && git commit -qm b
# Branch has a commit that is not in origin/main: must report and change nothing.
if "$closeout" "$tmp/root" >/dev/null; then echo 'unmerged branch passed' >&2; exit 1; fi
[[ "$(git branch --show-current)" == claude/slug ]] ||
  assertion_failed 'closeout switched away from an unmerged branch'

# Deliver to main, then closeout purges the merged branch and lands on main.
git push -q origin HEAD:main
"$closeout" --check "$tmp/root" >/dev/null && { echo 'check passed off main' >&2; exit 1; }
out=$("$closeout" "$tmp/root")
grep -q 'deleted merged branch claude/slug' <<<"$out"
[[ "$(git branch --show-current)" == main ]] || assertion_failed 'closeout did not return to main'
[[ -z "$(git branch --list claude/slug)" ]] || assertion_failed 'closeout kept the merged branch'
[[ "$(git rev-parse HEAD)" == "$(git rev-parse origin/main)" ]] ||
  assertion_failed 'closeout did not land on the upstream commit'
out=$("$closeout" --check "$tmp/root")
grep -q 'ok (main at origin/main)' <<<"$out"

# Dirty tree and unpushed main are reported and left alone.
printf c >> a
if "$closeout" "$tmp/root" >/dev/null; then echo 'dirty tree passed' >&2; exit 1; fi
git checkout -q -- a
printf d > d && git add d && git commit -qm d
if "$closeout" "$tmp/root" >/dev/null; then echo 'unpushed main passed' >&2; exit 1; fi

# Non-Claude providers retain the harness branch and never switch or delete it.
git reset -q --hard origin/main
git checkout -q -b work
out=$(CLOUD_PROVIDER=codex "$closeout" "$tmp/root")
grep -q 'harness branch work retained' <<<"$out"
[[ "$(git branch --show-current)" == work ]] ||
  assertion_failed 'closeout switched away from the harness branch'
[[ -n "$(git branch --list work)" ]] || assertion_failed 'closeout deleted the harness branch'
printf 'x' > x && git add x && git commit -qm x
if CLOUD_PROVIDER=codex "$closeout" "$tmp/root" >/dev/null; then echo 'unmerged work branch passed' >&2; exit 1; fi

# A stale clean checkout is fast-forwarded; a dirty one is left alone.
source "$repo_root/bin/cloud-lib.sh"
(cd "$tmp/seed" && git pull -q origin main && printf n > n && git add n && git commit -qm n && git push -q origin main)
git checkout -q -B stale origin/main~1
out=$(cloud_update_repos "$tmp/root")
grep -q 'fast-forwarded' <<<"$out"
[[ "$(git rev-parse HEAD)" == "$(git rev-parse origin/main)" ]] ||
  assertion_failed 'the stale checkout did not advance to upstream'
git checkout -q -B stale2 origin/main~1
printf d >> a
grep -q 'dirty; not updated' <<<"$(cloud_update_repos "$tmp/root")"
git checkout -q -- a

# Attach root detection: an explicit root wins; CLOUD_ATTACH_ROOT is next.
[[ "$(cloud_attach_root /x)" == /x ]] || assertion_failed 'cloud attach root ignored its argument'
[[ "$(CLOUD_ATTACH_ROOT=/y cloud_attach_root)" == /y ]] ||
  assertion_failed 'cloud attach root ignored CLOUD_ATTACH_ROOT'
[[ "$(CODEX_ENVIRONMENT_ID=e CLAUDE_CODE_REMOTE="" CCR_AGENT_PROXY_ENABLED="" cloud_provider)" != unknown ]] ||
  assertion_failed 'the Codex environment was not recognized'

printf 'cloud-closeout-test: ok\n'
