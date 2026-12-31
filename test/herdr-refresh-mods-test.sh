#!/usr/bin/env bash
# herdr/refresh-mods.py: what a sync may copy into an app home. Uses a throwaway repository and app
# home; the real app is never touched.
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo/test/assert.sh"
# The real path: macOS keeps mktemp's folder behind a /var symlink, and the tool prints resolved paths.
tmp=$(cd -- "$(mktemp -d)" && pwd -P)
trap 'rm -rf "$tmp"' EXIT

src=$tmp/src
app=$tmp/app
mkdir -p "$src" "$app/mods" "$app/layouts"
cp -R "$repo/herdr" "$src/herdr"
g() { git -C "$src" -c user.name=t -c user.email=t@example.com -c commit.gpgsign=false -c core.hooksPath=/dev/null "$@"; }
g init -q
g add -A
g commit -qm one

run() { env -u DOTS_HERDR -u DOTS_HERDR_ATTENTION HERDR_APP_HOME="$app" "$@" python3 "$src/herdr/refresh-mods.py" 2>&1; }
installed() { cat "$app/mods/operator-attention/$1"; }

# No app home, and an app without the mods: silent, nothing created.
out=$(run HERDR_APP_HOME="$tmp/none")
[[ -z "$out" && ! -e "$tmp/none" ]] || assertion_failed "acted without the app: $out"
out=$(run)
[[ -z "$(ls -A "$app/mods")" && -z "$(ls "$app/layouts")" ]] || assertion_failed "installed an absent mod: $out"
# One line each for the mods `add` installs, naming the command; none for vim-peek.
[[ "$(wc -l <<<"$out" | tr -d ' ')" == 4 && "$out" != *vim-peek* ]] || assertion_failed "absent mods: $out"
for mod in agent-host nav-history operator-attention resources; do
  grep -qF "Herdr mod $mod is not installed here; to install it: $src/herdr/install-mod.sh $mod add" <<<"$out" ||
    assertion_failed "no command for $mod: $out"
done
[[ "$(run DOTS_HERDR_ATTENTION=0)" != *operator-attention* ]] || assertion_failed 'named an opted-out mod'
# Taken out on purpose, even before it was ever installed: silent.
HERDR_APP_HOME="$app" "$src/herdr/install-mod.sh" agent-host remove >/dev/null
HERDR_APP_HOME="$app" "$src/herdr/install-mod.sh" nav-history remove >/dev/null
# Its removal asks the running app for something first: never a real one.
mkdir -p "$tmp/bin"
printf '#!/bin/sh\nexit 1\n' > "$tmp/bin/herdr-app"
chmod +x "$tmp/bin/herdr-app"
PATH="$tmp/bin:$PATH" HERDR_APP_HOME="$app" "$src/herdr/install-mod.sh" resources remove >/dev/null
[[ "$(run)" != *nav-history* ]] || assertion_failed 'named a removed mod'

HERDR_APP_HOME="$app" "$src/herdr/install-mod.sh" operator-attention >/dev/null
cat > "$app/layouts/personal.json" <<'JSON'
{"id":"root","options":{"attention_auto_open":{"default":false}},"children":[{"id":"attention","content":{"mod":"operator-attention"}}]}
JSON
printf '{"id":"other"}\n' > "$app/layouts/other.json"

# Missing options are declared, the operator's own are kept, other layouts are untouched.
out=$(run)
[[ "$(jq -c '.options.attention_auto_open' "$app/layouts/personal.json")" == '{"default":false}' ]] || assertion_failed 'overwrote an option'
[[ "$(jq -r '.options.attention_auto_close.kind' "$app/layouts/personal.json")" == switch ]] || assertion_failed "option not added: $out"
[[ "$(<"$app/layouts/other.json")" == '{"id":"other"}' ]] || assertion_failed 'touched a layout without the mod'
[[ -z "$(run)" ]] || assertion_failed 'a current mod is not silent'

# A published change reaches the installed copy, including a new file; vim-peek stays absent.
echo '// two' >> "$src/herdr/mods/operator-attention/asks.js"
echo 'export {}' > "$src/herdr/mods/operator-attention/new.js"
g add -A
g commit -qm two
echo '// uncommitted' >> "$src/herdr/mods/operator-attention/main.js"
out=$(run)
[[ "$(wc -l <<<"$out" | tr -d ' ')" == 1 ]] && grep -q refreshed <<<"$out" || assertion_failed "output: $out"
[[ "$(installed asks.js)" == *'// two' && -f "$app/mods/operator-attention/new.js" ]] || assertion_failed 'not refreshed'
[[ "$(installed main.js)" != *uncommitted* ]] || assertion_failed 'copied uncommitted work'
[[ ! -e "$app/mods/vim-peek" ]] || assertion_failed 'installed vim-peek'
g checkout -q -- herdr

# A local edit is kept and reported each time, and holds back the whole mod.
echo '// three' >> "$src/herdr/mods/operator-attention/main.js"
g commit -qam three
echo '// mine' >> "$app/mods/operator-attention/asks.js"
for _ in 1 2; do
  out=$(run)
  [[ "$(wc -l <<<"$out" | tr -d ' ')" == 1 ]] && grep -q 'local edits in asks.js' <<<"$out" || assertion_failed "edit: $out"
  [[ "$(installed asks.js)" == *'// mine' && "$(installed main.js)" != *'// three'* ]] || assertion_failed 'overwrote beside a local edit'
done
cp "$src/herdr/mods/operator-attention/asks.js" "$app/mods/operator-attention/asks.js"

# Turned off: left alone.
for off in DOTS_HERDR=0 DOTS_HERDR_ATTENTION=0; do
  [[ -z "$(run "$off")" && "$(installed main.js)" != *'// three'* ]] || assertion_failed "$off ignored"
done

# A write that fails says so in one line, exits 0, and succeeds on a later run.
if [[ "$(id -u)" != 0 ]]; then
  chmod a-w "$app/mods/operator-attention"
  out=$(run) || assertion_failed 'a failed write failed'
  chmod u+w "$app/mods/operator-attention"
  [[ "$(wc -l <<<"$out" | tr -d ' ')" == 1 ]] && grep -q 'will retry' <<<"$out" || assertion_failed "failure: $out"
fi
run >/dev/null
[[ "$(installed main.js)" == *'// three' ]] || assertion_failed 'no retry'

# An `add` that could not place its blocks is named until it does.
: > "$app/.unplaced-operator-attention"
grep -q 'operator-attention is not in the layout yet; to finish: .* operator-attention add' <<<"$(run)" ||
  assertion_failed 'unfinished add not named'
rm "$app/.unplaced-operator-attention"

# Removed stays removed.
HERDR_APP_HOME="$app" "$src/herdr/install-mod.sh" operator-attention remove >/dev/null
[[ -z "$(run)" && ! -e "$app/mods/operator-attention" ]] || assertion_failed 'brought back a removed mod'

# An app home that cannot be found or read never fails.
mkdir -p "$tmp/fakebin"
printf '#!/usr/bin/env bash\nexit 1\n' > "$tmp/fakebin/wslpath"
printf '#!/usr/bin/env bash\nexit 1\n' > "$tmp/fakebin/cmd.exe"
chmod +x "$tmp/fakebin/"*
out=$(env -u HERDR_APP_HOME -u XDG_STATE_HOME HOME="$tmp/nocache" PATH="$tmp/fakebin:$PATH" python3 "$src/herdr/refresh-mods.py" 2>&1) || assertion_failed 'unreachable home failed'
[[ "$(wc -l <<<"$out" | tr -d ' ')" == 1 ]] && grep -q 'will retry' <<<"$out" || assertion_failed "unreachable: $out"

# Once found, the Windows app home is remembered, so a later interop failure does not matter.
mkdir -p "$tmp/win/.config/herdr-app"
printf '#!/usr/bin/env bash\nprintf "%%s\\n" "%s"\n' "$tmp/win" > "$tmp/fakebin/wslpath"
printf '#!/usr/bin/env bash\necho C:\n' > "$tmp/fakebin/cmd.exe"
home_of() { env -u HERDR_APP_HOME -u XDG_STATE_HOME HOME="$tmp/cached" PATH="$tmp/fakebin:$PATH" bash "$src/herdr/app-home.sh"; }
[[ "$(home_of)" == "$tmp/win/.config/herdr-app" ]] || assertion_failed 'home not resolved'
printf '#!/usr/bin/env bash\nexit 1\n' > "$tmp/fakebin/cmd.exe"
[[ "$(home_of)" == "$tmp/win/.config/herdr-app" ]] || assertion_failed 'home not remembered'
rm -r "$tmp/win"
! home_of >/dev/null || assertion_failed 'used a remembered home that is gone'

# End to end: an ordinary sync pulls a published change and the installed mod follows it.
mkdir -p "$src/bin" "$tmp/home"
cp "$repo/bin/dots-sync.sh" "$src/bin/"
printf '#!/usr/bin/env bash\nexit 0\n' > "$src/bin/dots-warmup.sh"
chmod +x "$src/bin/dots-warmup.sh"
g add -A
g commit -qm sync
for name in dots notes; do git init -q --bare -b main "$tmp/$name.git"; done
g branch -M main
g remote add origin "$tmp/dots.git"
g push -qu origin main
git clone -q "$tmp/notes.git" "$tmp/notes" 2>/dev/null
git -C "$tmp/notes" -c user.name=t -c user.email=t@example.com -c commit.gpgsign=false -c core.hooksPath=/dev/null commit -q --allow-empty -m one
git -C "$tmp/notes" push -qu origin HEAD
HERDR_APP_HOME="$app" "$src/herdr/install-mod.sh" vim-peek >/dev/null
git clone -q "$tmp/dots.git" "$tmp/publisher"
echo '// published' >> "$tmp/publisher/herdr/mods/vim-peek/link.js"
git -C "$tmp/publisher" -c user.name=t -c user.email=t@example.com -c commit.gpgsign=false -c core.hooksPath=/dev/null commit -qam published
git -C "$tmp/publisher" push -q
sync() { env HOME="$tmp/home" XDG_STATE_HOME="$tmp/state" DOTS_REPO="$src" NOTES_REPO="$tmp/notes" HERDR_APP_HOME="$1" \
  NOTES_TASK_ENABLE_PRUNE=0 bash "$src/bin/dots-sync.sh" --quiet 2>&1; }
out=$(sync "$app") || assertion_failed "sync failed: $out"
[[ "$(<"$app/mods/vim-peek/link.js")" == *'// published' ]] || assertion_failed "sync did not refresh: $out"
out=$(sync "$tmp/none") || assertion_failed "sync failed without the app: $out"

# agent-host also follows the app's shipped sidebar modules.
mkdir -p "$app/mods/sheet-side" "$app/mods/peek"
for file in main.js agents.js; do echo "// shipped $file" > "$app/mods/sheet-side/$file"; done
echo '// shipped peek' > "$app/mods/peek/main.js"
HERDR_APP_HOME="$app" "$src/herdr/install-mod.sh" agent-host >/dev/null
[[ "$(run)" != *agent-host* ]] || assertion_failed 'a current agent-host is not silent'
echo '// app updated' >> "$app/mods/sheet-side/main.js"
out=$(run)
grep -q 'Herdr mod agent-host refreshed' <<<"$out" || assertion_failed "shipped change: $out"
cmp -s "$app/mods/sheet-side/main.js" "$app/mods/agent-host/shipped.js" || assertion_failed 'shipped module not refreshed'
# An install from before the peek window gets the header's module with the new code.
rm "$app/mods/agent-host/shipped-peek.js"
echo '// app updated' >> "$app/mods/peek/main.js"
out=$(run)
grep -q 'Herdr mod agent-host refreshed' <<<"$out" || assertion_failed "shipped peek: $out"
cmp -s "$app/mods/peek/main.js" "$app/mods/agent-host/shipped-peek.js" || assertion_failed 'shipped peek not copied'
# Without a shipped mod, what is installed stays whole: nothing is written.
echo '// local' > "$app/mods/agent-host/shipped.js"
rm "$app/mods/agent-host/peek.js"
mv "$app/mods/peek" "$tmp/no-peek"
out=$(run)
grep -q 'Herdr mod agent-host not refreshed: ' <<<"$out" || assertion_failed "no shipped peek: $out"
[[ "$(<"$app/mods/agent-host/shipped.js")" == '// local' && ! -e "$app/mods/agent-host/peek.js" ]] ||
  assertion_failed 'wrote without the shipped peek'
mv "$tmp/no-peek" "$app/mods/peek"
# main.js is written after what it imports.
python3 -I -c 'import importlib.util as u, sys
spec = u.spec_from_file_location("refresh", sys.argv[1]); module = u.module_from_spec(spec); spec.loader.exec_module(module)
assert list(module.committed("agent-host"))[-2:] == ["main.js", "mod.json"]' "$src/herdr/refresh-mods.py" ||
  assertion_failed 'main.js not written after its imports'
