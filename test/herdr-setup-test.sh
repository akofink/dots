#!/usr/bin/env bash
# setup/herdr.sh: merges herdr/settings-fragment.json into the app's settings.json and installs
# the vim-peek mod. Uses a fake app home; the real app is never touched.
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/home"

run_setup() { # run_setup <app home or empty> [extra env...]
  local app=$1
  shift
  env -i PATH="$PATH" HOME="$tmp/home" DOTS_REPO="$repo" HERDR_APP_HOME="$app" "$@" \
    bash -c 'source "$DOTS_REPO/setup/herdr.sh"' 2>&1
}

# No app home: silent no-op, nothing created.
out=$(run_setup "$tmp/none")
[[ -z "$out" ]] || assertion_failed "output without the app: $out"
[[ ! -e "$tmp/none" ]] || assertion_failed 'created an app home'

# Merge keeps unrelated keys and a user's other layout keys; fragment keys win.
app=$tmp/app
mkdir -p "$app"
cat > "$app/settings.json" <<'JSON'
{
  "zoom": 1.2,
  "sounds": { "enabled": false },
  "layouts": { "main": { "helpers": "expanded", "other": 1 }, "custom": { "x": true } }
}
JSON
out=$(run_setup "$app")
want='{"layouts":{"custom":{"x":true},"main":{"helpers":"folded","other":1,"sidebar_button":"rail","space_marks":"letter"}},"sounds":{"enabled":false},"zoom":1.2}'
got=$(jq -S -c . "$app/settings.json")
[[ "$got" == "$want" ]] || assertion_failed "merge result: $got"
cmp -s "$repo/herdr/mods/vim-peek/mod.json" "$app/mods/vim-peek/mod.json" || assertion_failed 'mod not installed'
grep -q 'layout.clone' <<<"$out" || assertion_failed "no one-time layout command printed: $out"
[[ ! -e "$app/layouts/personal.json" ]] || assertion_failed 'cloned a layout'

# Second run changes nothing (file bytes and mtimes).
before=$(cksum "$app/settings.json" "$app/mods/vim-peek/"*; stat -c %Y "$app/settings.json" "$app/mods/vim-peek/mod.json")
sleep 1
run_setup "$app" >/dev/null
after=$(cksum "$app/settings.json" "$app/mods/vim-peek/"*; stat -c %Y "$app/settings.json" "$app/mods/vim-peek/mod.json")
[[ "$before" == "$after" ]] || assertion_failed 'second run changed files'

# A personal layout also gets the keys, and the layout line is not printed.
mkdir -p "$app/layouts"
printf '{"id":"root"}\n' > "$app/layouts/personal.json"
out=$(run_setup "$app")
got=$(jq -S -c .layouts.personal "$app/settings.json")
[[ "$got" == '{"helpers":"folded","sidebar_button":"rail","space_marks":"letter"}' ]] ||
  assertion_failed "personal layout: $got"
if grep -q 'layout.clone' <<<"$out"; then assertion_failed 'printed layout line though personal exists'; fi

# Mod refresh: a stale copy is replaced.
echo stale > "$app/mods/vim-peek/link.js"
run_setup "$app" >/dev/null
cmp -s "$repo/herdr/mods/vim-peek/link.js" "$app/mods/vim-peek/link.js" || assertion_failed 'stale mod not refreshed'

# Invalid or missing settings: not written, said so, mod still installed, setup continues.
bad=$tmp/bad
mkdir -p "$bad"
printf '{not json' > "$bad/settings.json"
out=$(run_setup "$bad")
[[ "$(<"$bad/settings.json")" == '{not json' ]] || assertion_failed 'rewrote invalid settings'
grep -qi 'settings' <<<"$out" || assertion_failed "no message for invalid settings: $out"
[[ -f "$bad/mods/vim-peek/mod.json" ]] || assertion_failed 'mod skipped after settings problem'
missing=$tmp/missing
mkdir -p "$missing"
out=$(run_setup "$missing")
[[ ! -e "$missing/settings.json" ]] || assertion_failed 'created settings.json'
grep -qi 'settings' <<<"$out" || assertion_failed "no message for missing settings: $out"

# Opt-out.
off=$tmp/off
mkdir -p "$off"
printf '{}\n' > "$off/settings.json"
out=$(run_setup "$off" DOTS_HERDR=0)
[[ -z "$out" && "$(<"$off/settings.json")" == '{}' && ! -e "$off/mods" ]] || assertion_failed 'DOTS_HERDR=0 did not opt out'

# Missing tools never fail the sourcing shell.
nopy=$tmp/nopy
mkdir -p "$nopy" "$tmp/emptybin"
printf '{}\n' > "$nopy/settings.json"
ln -s "$(command -v bash)" "$tmp/emptybin/bash"
env -i PATH="$tmp/emptybin" HOME="$tmp/home" DOTS_REPO="$repo" HERDR_APP_HOME="$nopy" \
  "$tmp/emptybin/bash" -c 'source "$DOTS_REPO/setup/herdr.sh"' >/dev/null 2>&1 ||
  assertion_failed 'setup failed when tools were missing'

# macOS-style home: no HERDR_APP_HOME, app at $HOME/.config/herdr-app.
mkdir -p "$tmp/home/.config/herdr-app"
printf '{"zoom":2}\n' > "$tmp/home/.config/herdr-app/settings.json"
# PATH without wslpath so a WSL host's real Windows app is never reached.
mkdir -p "$tmp/nowsl"
for tool in bash python3 cmp cp mkdir dirname tr id; do ln -sf "$(command -v "$tool")" "$tmp/nowsl/$tool"; done
env -i PATH="$tmp/nowsl" HOME="$tmp/home" DOTS_REPO="$repo" \
  bash -c 'source "$DOTS_REPO/setup/herdr.sh"' >/dev/null 2>&1
[[ "$(jq -c .zoom "$tmp/home/.config/herdr-app/settings.json")" == 2 ]] || assertion_failed 'lost zoom on default home'
[[ -f "$tmp/home/.config/herdr-app/mods/vim-peek/mod.json" ]] || assertion_failed 'default home mod missing'

# WSL: the Windows home comes from cmd.exe and wslpath.
wsl=$tmp/wsl
mkdir -p "$tmp/fakebin" "$wsl/.config/herdr-app"
printf '{}\n' > "$wsl/.config/herdr-app/settings.json"
printf '#!/usr/bin/env bash\nprintf "%%s\\n" "%s"\n' "$wsl" > "$tmp/fakebin/wslpath"
printf '#!/usr/bin/env bash\nprintf "C:\\\\Users\\\\x\\r\\n"\n' > "$tmp/fakebin/cmd.exe"
chmod +x "$tmp/fakebin/wslpath" "$tmp/fakebin/cmd.exe"
env -i PATH="$tmp/fakebin:$PATH" HOME="$tmp/home2" DOTS_REPO="$repo" \
  bash -c 'source "$DOTS_REPO/setup/herdr.sh"' >/dev/null 2>&1
[[ "$(jq -c .layouts.main.helpers "$wsl/.config/herdr-app/settings.json")" == '"folded"' ]] || assertion_failed 'WSL app home not used'
[[ -f "$wsl/.config/herdr-app/mods/vim-peek/mod.json" ]] || assertion_failed 'WSL mod missing'
