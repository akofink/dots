#!/usr/bin/env bash
# setup/hc.sh with stubbed curl, uname, systemctl and loginctl: install only where hc is absent, and
# start at boot only on non-WSL Linux that did not opt out. Work machines get neither.

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# The stubs record their calls in $HOME/calls. The fake installer puts a herdr-core in place.
mkdir -p "$tmp/bin"
cat > "$tmp/bin/curl" <<'EOF'
#!/usr/bin/env bash
echo "curl $2" >> "$HOME/calls"
printf 'mkdir -p "$HOME/.local/bin"; printf "#!/bin/sh\\n" > "$HOME/.local/bin/herdr-core"; chmod +x "$HOME/.local/bin/herdr-core"\n' > "$4"
EOF
printf '#!/usr/bin/env bash\necho "${FAKE_UNAME:-Linux}"\n' > "$tmp/bin/uname"
printf '#!/usr/bin/env bash\necho "systemctl $*" >> "$HOME/calls"\n' > "$tmp/bin/systemctl"
printf '#!/usr/bin/env bash\necho "loginctl $*" >> "$HOME/calls"\n[[ $1 != show-user ]] || echo Linger=no\n' > "$tmp/bin/loginctl"
chmod +x "$tmp/bin"/*
echo 'Linux version 6.12.0-rpi' > "$tmp/proc-native"
echo 'Linux version 6.6.0-microsoft-standard-WSL2' > "$tmp/proc-wsl"

# run_case <name> [VAR=value...]: source the module in a scratch HOME; the calls end up in $calls.
run_case() {
  home="$tmp/$1"
  shift
  mkdir -p "$home"
  : > "$home/calls"
  env -u DOTS_HC_BOOT -u XDG_CONFIG_HOME -u HC_SETUP_COMPLETE -u UTIL_SETUP_COMPLETE \
    HOME="$home" PATH="$tmp/bin:/usr/bin:/bin" DOTS_REPO="$repo_root" MACHINE_CLASS=personal \
    DOTS_MACHINE_ENV_FILE="$home/machine.env" DOTS_PROC_VERSION="$tmp/proc-native" "$@" \
    bash -c 'set -e; source "$1/setup/hc.sh"' _ "$repo_root" >"$home/output" 2>&1 ||
    assertion_failed "setup/hc.sh failed in $home: $(<"$home/output")"
  calls=$(<"$home/calls")
}

# A scratch HOME is a throwaway one, so the home guard lets the module run from any checkout.
if command -v hc >/dev/null 2>&1 && [[ "$(command -v hc)" == /usr/bin/* || "$(command -v hc)" == /bin/* ]]; then
  echo "a system hc would hide the install path; not run" >&2
  exit 1
fi

run_case headless
[[ "$calls" == *"curl https://releases.herdr.dev/core/install.sh"* ]] || assertion_failed "hc was not installed: $calls"
cmp -s "$repo_root/templates/systemd/hc-core.service" "$home/.config/systemd/user/hc-core.service" ||
  assertion_failed 'the boot unit was not installed'
[[ "$calls" == *"systemctl --user enable --now hc-core.service"* ]] || assertion_failed "the unit was not enabled: $calls"
[[ "$calls" == *"loginctl enable-linger "* ]] || assertion_failed "lingering was not turned on: $calls"

run_case headless
[[ "$calls" != *curl* ]] || assertion_failed "an existing hc was installed again: $calls"

run_case wsl DOTS_PROC_VERSION="$tmp/proc-wsl"
[[ "$calls" == *curl* && "$calls" != *systemctl* && "$calls" != *loginctl* ]] ||
  assertion_failed "WSL: expected an install and no boot start: $calls"

run_case macos FAKE_UNAME=Darwin
[[ "$calls" != *systemctl* && "$calls" != *loginctl* ]] || assertion_failed "macOS: expected no boot start: $calls"

run_case opted-out DOTS_HC_BOOT=0
[[ "$calls" != *systemctl* ]] || assertion_failed "DOTS_HC_BOOT=0 was ignored: $calls"

mkdir -p "$tmp/file-opt-out"
echo 'export DOTS_HC_BOOT=0' > "$tmp/file-opt-out/machine.env"
run_case file-opt-out
[[ "$calls" != *systemctl* ]] || assertion_failed "machine.env opt-out was ignored: $calls"

run_case work MACHINE_CLASS=work
[[ -z "$calls" ]] || assertion_failed "a work machine was changed: $calls"

printf 'setup/hc.sh installs hc once and starts it at boot only on headless Linux\n'
