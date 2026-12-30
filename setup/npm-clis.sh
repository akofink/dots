#!/usr/bin/env bash
# The npm CLIs dots bundles, with their pins. Sourced by setup/llm.sh for full setup and by
# bin/akupdate.sh, which installs the missing ones from the unattended warmup.

if ! declare -F warn >/dev/null; then
  warn() { printf '%s\n' "$*" >&2; }
fi

# install_npm_cli <name> <command> <package>
#
# Installs a global npm CLI when its command is not already on PATH, or when npm
# has a pinned (name@version) package here at another version. A command that npm
# does not manage is left alone. It keeps setup best-effort when npm is missing
# or the install fails.
install_npm_cli() {
  local name="$1"
  local command_name="$2"
  local package_name="$3"

  local pinned_name=''
  if [[ "$package_name" =~ ^(.+)@[0-9][^@]*$ ]]; then
    pinned_name=${BASH_REMATCH[1]}
  fi

  if command -v "$command_name" >/dev/null 2>&1; then
    if [[ -z "$pinned_name" ]] || ! command -v npm >/dev/null 2>&1 ||
      npm ls -g --offline --depth=0 "$package_name" >/dev/null 2>&1 ||
      ! npm ls -g --offline --depth=0 "$pinned_name" >/dev/null 2>&1; then
      echo "$name already installed; skipping."
      return 0
    fi
  fi

  if ! command -v npm >/dev/null 2>&1; then
    warn "npm not found; skipping $name install"
    return 1
  fi

  echo "Installing $name (npm)..."

  if ! npm install -g \
    --ignore-scripts \
    --min-release-age=0 \
    --no-fund \
    --no-audit \
    --loglevel=error \
    --progress=false \
    "$package_name"; then
    warn "Failed to install $name; skipping"
    return 1
  fi
}

install_ccusage() {
  install_npm_cli "ccusage" ccusage ccusage@20.1.3
}

install_acpx() {
  local status=0

  install_npm_cli "ACPX" acpx acpx || status=1
  install_npm_cli "Pi ACP adapter" pi-acp pi-acp || status=1

  return "$status"
}

# The browser-automation skill calls this one by name. Its session-start hook is opt-in
# (`setup hooks`) and dots does not run it.
install_chrome_devtools_axi() {
  install_npm_cli "chrome-devtools-axi" chrome-devtools-axi chrome-devtools-axi
}

install_bundled_npm_clis() {
  local status=0

  install_acpx || status=1
  install_ccusage || status=1
  install_chrome_devtools_axi || status=1

  return "$status"
}
