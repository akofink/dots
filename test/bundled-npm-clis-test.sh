#!/usr/bin/env bash
# The unattended flow (dots-warmup.sh update -> akupdate.sh) keeps the bundled npm CLIs installed at
# their pins. Everything runs against a fake npm, a fake global prefix and a throwaway HOME.
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

mkdir -p "$tmp/bin" "$tmp/home" "$tmp/state/dots-warmup"
export CALL_LOG="$tmp/calls"
cat > "$tmp/bin/npm" <<'SH'
#!/usr/bin/env bash
# A global npm prefix in $FAKE_PREFIX: one file per package, holding its version.
printf '%s\n' "$*" >> "$CALL_LOG"
spec=${*: -1}
name=${spec%@*} version=''
[[ "$spec" == *@* ]] && version=${spec##*@}
case "$1" in
  ls)
    [[ -f "$FAKE_PREFIX/pkgs/$name" ]] || exit 1
    [[ -z "$version" || "$(<"$FAKE_PREFIX/pkgs/$name")" == "$version" ]]
    ;;
  install)
    [[ "${FAKE_NPM_FAIL:-}" != "$name" ]] || exit 1
    printf '%s\n' "${version:-1.0.0}" > "$FAKE_PREFIX/pkgs/$name"
    printf '#!/bin/sh\n' > "$FAKE_PREFIX/bin/$name"
    chmod +x "$FAKE_PREFIX/bin/$name"
    ;;
  update)
    for package in "$FAKE_PREFIX"/pkgs/*; do
      [[ ! -e "$package" ]] || printf '99.0.0\n' > "$package"
    done
    ;;
  *) exit 2 ;;
esac
SH
# Everything else the weekly update would call.
for command in brew sudo apt-get uv rustup cargo pi claude codex atlas; do
  printf '#!/bin/sh\nexit 0\n' > "$tmp/bin/$command"
done
chmod +x "$tmp/bin"/*

use_node() {
  FAKE_PREFIX="$tmp/node-$1"
  export FAKE_PREFIX
  mkdir -p "$FAKE_PREFIX/bin" "$FAKE_PREFIX/pkgs"
  path="$tmp/bin:$FAKE_PREFIX/bin:/usr/bin:/bin"
}
# The daily and weekly gates are stamped as just run, as on a machine that warmed up today.
warmup() {
  printf '1000000\n' > "$tmp/state/dots-warmup/daily"
  printf '1000000\n' > "$tmp/state/dots-warmup/weekly"
  rm -f "$tmp/state/dots-warmup/failure"
  : > "$CALL_LOG"
  env -u DOTS_WARMUP_UPDATER -u DOTS_REPO PATH="$path" HOME="$tmp/home" DOTS_REAL_HOME="$tmp/home" \
    XDG_STATE_HOME="$tmp/state" DOTS_WARMUP_NOW=1000001 MACHINE_CLASS="${class:-personal}" \
    bash "$repo/bin/dots-warmup.sh" update > "$tmp/out" 2>&1
}
version_of() { cat "$FAKE_PREFIX/pkgs/$1" 2>/dev/null || printf 'absent\n'; }
pin=$(grep -rhoE 'ccusage@[0-9][0-9.]*' "$repo/setup" | head -1)
pin=${pin##*@}
[[ -n "$pin" ]] || assertion_failed 'no ccusage pin found in setup/'

use_node old
warmup || assertion_failed "warmup failed on a machine without the bundled CLIs: $(<"$tmp/out")"
[[ $(version_of ccusage) == "$pin" ]] || assertion_failed 'the unattended flow did not install the missing ccusage at its pin'
[[ $(version_of acpx) == 1.0.0 && $(version_of pi-acp) == 1.0.0 ]] || assertion_failed 'the unattended flow did not install acpx and pi-acp'
[[ $(version_of chrome-devtools-axi) == 1.0.0 ]] || assertion_failed 'the unattended flow did not install chrome-devtools-axi'

warmup || assertion_failed 'warmup failed with every bundled CLI present'
assert_no_match grep -Eq '^(install|update)' "$CALL_LOG"

rm "$FAKE_PREFIX/pkgs/ccusage" "$FAKE_PREFIX/bin/ccusage"
if FAKE_NPM_FAIL=ccusage warmup; then
  assertion_failed 'a failed install was reported as a successful warmup'
fi
[[ -s "$tmp/state/dots-warmup/failure" ]] || assertion_failed 'a failed install left no failure report'
[[ $(version_of ccusage) == absent ]] || assertion_failed 'the failing fake npm installed ccusage'
warmup || assertion_failed 'the retry warmup failed'
[[ $(version_of ccusage) == "$pin" ]] || assertion_failed 'a failed install was not retried by the next warmup'
[[ $(grep -c '^install' "$CALL_LOG") == 1 ]] || assertion_failed 'the retry reinstalled CLIs that were present'

# A new Node version from nvm has its own empty global prefix.
use_node new
warmup || assertion_failed 'warmup failed under a new Node version'
[[ $(version_of ccusage) == "$pin" && $(version_of acpx) == 1.0.0 && $(version_of pi-acp) == 1.0.0 ]] ||
  assertion_failed 'a new Node version did not get the bundled CLIs'

# npm moved the pinned package (a hand-run `npm update -g`, or a pin changed in dots).
printf '99.0.0\n' > "$FAKE_PREFIX/pkgs/ccusage"
warmup || assertion_failed 'warmup failed with ccusage off its pin'
[[ $(version_of ccusage) == "$pin" ]] || assertion_failed 'ccusage off its pin was not reinstalled at the pin'
[[ $(grep -c '^install' "$CALL_LOG") == 1 ]] || assertion_failed 'repinning ccusage reinstalled unpinned CLIs'

# The weekly update runs `npm update -g` and must not leave ccusage past its pin. Run through a
# symlink, as ~/.local/bin/akupdate is.
ln -s "$repo/bin/akupdate.sh" "$tmp/akupdate"
: > "$CALL_LOG"
env PATH="$path" HOME="$tmp/home" MACHINE_CLASS=personal bash "$tmp/akupdate" --warmup-weekly > "$tmp/out" 2>&1 ||
  assertion_failed "the weekly update failed: $(<"$tmp/out")"
grep -q '^update -g' "$CALL_LOG" || assertion_failed 'the weekly update did not run npm update -g'
[[ $(version_of acpx) == 99.0.0 ]] || assertion_failed 'the weekly update did not update an unpinned CLI'
[[ $(version_of ccusage) == "$pin" ]] || assertion_failed 'the weekly npm update left ccusage past its pin'

# A command npm does not manage here (Homebrew, say) is left alone.
rm "$FAKE_PREFIX/pkgs/ccusage"
warmup || assertion_failed 'warmup failed with ccusage from outside npm'
assert_no_match grep -q '^install' "$CALL_LOG"

# Full setup installs these on work machines too, so the unattended flow does as well.
use_node work
class=work
warmup || assertion_failed 'warmup failed on a work machine'
[[ $(version_of ccusage) == "$pin" ]] || assertion_failed 'a work machine did not get the missing ccusage'

printf 'bundled-npm-clis-test: ok\n'
