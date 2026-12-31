#!/usr/bin/env bash
# setup/herdr.sh: merges herdr/settings-fragment.json into the app's settings.json and installs
# the vim-peek mod. Uses a fake app home; the real app is never touched.
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/home" "$tmp/fake"
# A fake herdr-app, so the real app is never reached. FAKE_APP is the app home; its .shown file
# holds the shown layout (absent: app not running). layout.clone copies it to a personal layout.
cat > "$tmp/fake/herdr-app" <<'FAKE'
#!/usr/bin/env python3
import json, sys, os
app = os.environ["FAKE_APP"]
shown = os.path.join(app, ".shown")
if sys.argv[1:2] == ["status"]:
    if not os.path.exists(shown):
        sys.exit(1)
    print(json.dumps({"layout": open(shown).read().strip()}))
elif sys.argv[1:3] == ["do", "layout.clone"]:
    args = json.loads(sys.argv[3])
    data = json.load(open(f"{app}/layouts/{args['name']}.json"))
    data["cloned_from"] = {"name": args["name"]}
    json.dump(data, open(f"{app}/layouts/{args['as']}.json", "w"))
    open(shown, "w").write(args["as"])
    open(f"{app}/.clones", "a").write("clone\n")
else:
    sys.exit(2)
FAKE
cat > "$tmp/fake/uname" <<'FAKE'
#!/usr/bin/env bash
printf '%s\n' "${MOCK_OS:-Linux}"
FAKE
cat > "$tmp/fake/brew" <<'FAKE'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$BREW_LOG"
case "$*" in
  'list --cask font-hack-nerd-font') [[ -e "$BREW_INSTALLED" ]] ;;
  'install --cask font-hack-nerd-font')
    [[ "${BREW_FAIL:-0}" != 1 ]] && touch "$BREW_INSTALLED"
    ;;
  *) exit 2 ;;
esac
FAKE
chmod +x "$tmp/fake/"{herdr-app,uname,brew}

run_setup() { # run_setup <app home or empty> [extra env...]
  local app=$1
  shift
  env -i PATH="$tmp/fake:$PATH" HOME="$tmp/home" DOTS_REPO="$repo" HERDR_APP_HOME="$app" FAKE_APP="$app" \
    BREW_LOG="$tmp/brew.log" BREW_INSTALLED="$tmp/brew-installed" "$@" \
    bash -c 'source "$DOTS_REPO/setup/herdr.sh"' 2>&1
}

# No app home: silent no-op, nothing created.
out=$(run_setup "$tmp/none")
[[ -z "$out" ]] || assertion_failed "output without the app: $out"
[[ ! -e "$tmp/none" && ! -e "$tmp/brew.log" ]] || assertion_failed 'created an app home or called brew without the app'

# macOS installs the cask once and sets only the font family, not the size.
mac=$tmp/mac
mkdir -p "$mac"
printf '{"font_size":16,"font_family":"Other"}\n' > "$mac/settings.json"
run_setup "$mac" MOCK_OS=Darwin >/dev/null
[[ "$(jq -c '[.font_family,.font_size]' "$mac/settings.json")" == '["Hack Nerd Font Mono",16]' ]] ||
  assertion_failed 'macOS font or size is wrong'
run_setup "$mac" MOCK_OS=Darwin >/dev/null
[[ "$(grep -c '^install --cask font-hack-nerd-font$' "$tmp/brew.log")" == 1 ]] ||
  assertion_failed 'macOS did not install the cask exactly once'

# Do not configure an unavailable font when Homebrew fails.
rm "$tmp/brew-installed"
printf '{"font_size":14,"font_family":"Other"}\n' > "$mac/settings.json"
out=$(run_setup "$mac" MOCK_OS=Darwin BREW_FAIL=1)
[[ "$(jq -r .font_family "$mac/settings.json")" == Other && "$out" == *'font setting left unchanged'* ]] ||
  assertion_failed 'failed cask install changed the font family or was not reported'

# A font-only apply must not add or rewrite layout keys.
printf '{"font_size":16}\n' > "$mac/settings.json"
python3 "$repo/herdr/apply-settings.py" "$mac" "$repo/herdr/settings-font-macos.json" >/dev/null
[[ "$(jq -Sc . "$mac/settings.json")" == '{"font_family":"Hack Nerd Font Mono","font_size":16}' ]] ||
  assertion_failed 'font-only apply changed other settings'
rm "$tmp/brew.log"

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
want='{"layouts":{"custom":{"x":true},"main":{"helpers":"folded","other":1,"sidebar_button":"rail","space_marks":"letter"}},"sounds":{"enabled":false},"theme":{"dark":"solarized-dark","light":"solarized-light"},"zoom":1.2}'
got=$(jq -S -c . "$app/settings.json")
[[ "$got" == "$want" && ! -e "$tmp/brew.log" ]] || assertion_failed "non-macOS merge result or unexpected brew call: $got"
cmp -s "$repo/herdr/mods/vim-peek/mod.json" "$app/mods/vim-peek/mod.json" || assertion_failed 'mod not installed'
for theme in solarized-light solarized-dark; do
  cmp -s "$repo/herdr/themes/$theme.json" "$app/themes/$theme.json" || assertion_failed "$theme not installed"
done
# Official Solarized values (https://ethanschoonover.com/solarized/): background, body text,
# highlight, emphasis, then the 16 terminal colors, which both modes share.
ansi='"#073642","#dc322f","#859900","#b58900","#268bd2","#d33682","#2aa198","#eee8d5","#002b36","#cb4b16","#586e75","#657b83","#839496","#6c71c4","#93a1a1","#fdf6e3"'
colors() { jq -c '[.background, .foreground, .selection, .cursor] + .ansi' "$app/themes/$1.json"; }
[[ "$(colors solarized-dark)" == "[\"#002b36\",\"#839496\",\"#073642\",\"#93a1a1\",$ansi]" ]] || assertion_failed 'solarized-dark is off palette'
[[ "$(colors solarized-light)" == "[\"#fdf6e3\",\"#657b83\",\"#eee8d5\",\"#586e75\",$ansi]" ]] || assertion_failed 'solarized-light is off palette'
grep -q 'layout.clone' <<<"$out" || assertion_failed "no one-time layout command printed: $out"
[[ ! -e "$app/layouts/personal.json" ]] || assertion_failed 'cloned a layout'

# Second run changes nothing (file bytes and mtimes).
snapshot() {
  cksum "$app/settings.json" "$app/mods/vim-peek/"* || return 1
  python3 -c 'import os, sys; print([os.stat(p).st_mtime_ns for p in sys.argv[1:]])' \
    "$app/settings.json" "$app/mods/vim-peek/mod.json"
}
before=$(snapshot)
sleep 1
run_setup "$app" >/dev/null
after=$(snapshot)
[[ "$before" == "$after" ]] || assertion_failed 'second run changed files'

# A personal layout also gets the keys, and the layout line is not printed.
mkdir -p "$app/layouts"
printf '{"id":"root","cloned_from":{"name":"main"},"link_handlers":["vim-peek"]}\n' > "$app/layouts/personal.json"
printf personal > "$app/.shown"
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
for tool in bash python3 cmp cp mv mkdir dirname tr id; do ln -sf "$(command -v "$tool")" "$tmp/nowsl/$tool"; done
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
env -i PATH="$tmp/fakebin:$tmp/fake:$PATH" FAKE_APP="$wsl/.config/herdr-app" HOME="$tmp/home2" DOTS_REPO="$repo" \
  BREW_LOG="$tmp/brew.log" BREW_INSTALLED="$tmp/brew-installed" bash -c 'source "$DOTS_REPO/setup/herdr.sh"' >/dev/null 2>&1
[[ "$(jq -c .layouts.main.helpers "$wsl/.config/herdr-app/settings.json")" == '"folded"' ]] || assertion_failed 'WSL app home not used'
[[ -f "$wsl/.config/herdr-app/mods/vim-peek/mod.json" && ! -e "$tmp/brew.log" ]] ||
  assertion_failed 'WSL mod missing or unexpected brew call'

# Layout: a shown shipped layout is cloned to personal, shown, given the handler; only once.
lay=$tmp/lay
mkdir -p "$lay/layouts"
printf '{}\n' > "$lay/settings.json"
printf '{"id":"root"}\n' > "$lay/layouts/main.json"
printf main > "$lay/.shown"
out=$(run_setup "$lay")
grep -q 'Cloned Herdr layout' <<<"$out" || assertion_failed "no clone line: $out"
[[ "$(<"$lay/.shown")" == personal ]] || assertion_failed 'personal layout not shown'
[[ "$(jq -c .link_handlers "$lay/layouts/personal.json")" == '["vim-peek"]' ]] || assertion_failed 'handler not added'
[[ "$(jq -c .layouts.personal.helpers "$lay/settings.json")" == '"folded"' ]] || assertion_failed 'settings not applied to the new personal layout'
[[ "$(jq -c .id "$lay/layouts/main.json")" == '"root"' && -z "$(jq -c .cloned_from "$lay/layouts/main.json" | grep -v null)" ]] ||
  assertion_failed 'changed the shipped layout'
before=$(cksum "$lay/layouts/personal.json" "$lay/settings.json")
out=$(run_setup "$lay")
[[ "$(wc -l < "$lay/.clones")" -eq 1 ]] || assertion_failed 'cloned twice'
! grep -q 'Cloned' <<<"$out" || assertion_failed 'second run cloned'
[[ "$before" == "$(cksum "$lay/layouts/personal.json" "$lay/settings.json")" ]] || assertion_failed 'second run changed layout files'

# A shown personal layout lacking the handler gets it added, nothing else changed.
printf '{"id":"mine","cloned_from":{"name":"main"},"link_handlers":["img"]}\n' > "$lay/layouts/personal.json"
run_setup "$lay" >/dev/null
[[ "$(jq -c .link_handlers "$lay/layouts/personal.json")" == '["img","vim-peek"]' && "$(jq -r .id "$lay/layouts/personal.json")" == mine ]] ||
  assertion_failed 'handler not appended to the personal layout'

# An existing personal layout that is not shown is never overwritten.
ex=$tmp/ex
mkdir -p "$ex/layouts"
printf '{}\n' > "$ex/settings.json"
printf '{"id":"root"}\n' > "$ex/layouts/main.json"
printf '{"id":"keep"}\n' > "$ex/layouts/personal.json"
printf main > "$ex/.shown"
out=$(run_setup "$ex")
[[ "$(<"$ex/layouts/personal.json")" == '{"id":"keep"}' && ! -e "$ex/.clones" ]] || assertion_failed 'overwrote or cloned over personal'
grep -q 'layout.switch' <<<"$out" || assertion_failed "no switch hint: $out"

# A shipped layout whose handler already works, and an app that is not running, change nothing.
ok=$tmp/ok
mkdir -p "$ok/layouts"
printf '{}\n' > "$ok/settings.json"
printf '{"link_handlers":["vim-peek"]}\n' > "$ok/layouts/main.json"
printf main > "$ok/.shown"
run_setup "$ok" >/dev/null
[[ ! -e "$ok/.clones" && ! -e "$ok/layouts/personal.json" ]] || assertion_failed 'cloned though the handler works'
rm "$ok/.shown"
printf '{"id":"root"}\n' > "$ok/layouts/main.json"
out=$(run_setup "$ok")
[[ ! -e "$ok/layouts/personal.json" ]] && grep -q 'layout.clone' <<<"$out" || assertion_failed "app not running: $out"
