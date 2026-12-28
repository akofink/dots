#!/usr/bin/env bash

# GitHub CLI, which signs Git in for the private notes clone. Only defines functions;
# setup/repos.sh calls them.

dots_install_gh() {
  # A launcher with nothing behind it would still count as a gh below.
  if [[ -L "$HOME/.local/bin/gh" && ! -x "${DOTS_SYSTEM_GH:-/usr/bin/gh}" ]]; then
    remove_symlink_if_points_to "$HOME/.local/bin/gh" "$DOTS_REPO/bin/gh-wsl"
    hash -r
  fi
  if [[ -x "$HOME/.local/bin/gh" ]]; then
    export PATH="$HOME/.local/bin:$PATH"
  fi
  if ! command -v gh >/dev/null 2>&1; then
    local package=gh
    if command -v apk >/dev/null 2>&1; then
      package=github-cli
    fi
    "${PKG_INSTALL[@]}" "$package" || warn "The package manager could not install $package"
  fi
  # Some distributions do not package it (Amazon Linux), or package one too old (Ubuntu).
  # Elsewhere (Homebrew) the package manager keeps it current.
  if command -v gh >/dev/null 2>&1; then
    [[ "$PLATFORM" == "Linux" ]] && dots_gh_outdated || return 0
  fi
  if [[ "$PLATFORM" == "Linux" ]] && command -v apt-get >/dev/null 2>&1 &&
    { ((${#SUDO[@]} == 0)) || command -v "${SUDO[0]}" >/dev/null 2>&1; }; then
    dots_install_gh_apt || warn "Unable to install gh from GitHub's apt repository"
    hash -r
    if command -v gh >/dev/null 2>&1 && ! dots_gh_outdated; then
      return 0
    fi
  fi
  dots_install_gh_release
}

# GitHub's apt repository, set up as https://github.com/cli/cli/blob/trunk/docs/install_linux.md
# describes, so that gh stays one package that updates with the system.
dots_install_gh_apt() {
  local apt_dir=${DOTS_APT_DIR:-/etc/apt}
  # A source for it under any name may use another keyring, and two keyrings for one repository
  # stop all of apt ("Conflicting values set for option Signed-By"). Such a setup is left as it is.
  if grep -Eqs '^[^#]*cli\.github\.com/packages' \
    "$apt_dir/sources.list" "$apt_dir"/sources.list.d/*.list "$apt_dir"/sources.list.d/*.sources; then
    "${SUDO[@]}" apt-get update || return 1
  else
    dots_add_gh_apt_source "$apt_dir" || return 1
  fi
  "${SUDO[@]}" apt-get install -y gh
}

# Write the keyring, source and pin, then update. A failure takes away the files this run added.
dots_add_gh_apt_source() {
  local apt_dir=$1 tmp_dir status=0 i
  # The SHA256 those docs publish for the keyring. A reissued one fails here until updated.
  local sha256=6084d5d7bd8e288441e0e94fc6275570895da18e6751f70f057485dc2d1a811b
  local keyring="$apt_dir/keyrings/githubcli-archive-keyring.gpg"
  local from=(keyring.gpg list pin) added=()
  local to=("$keyring" "$apt_dir/sources.list.d/github-cli.list" "$apt_dir/preferences.d/github-cli")
  tmp_dir=$(mktemp -d) || fatal "Failed to create a temporary gh directory"
  {
    curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o "$tmp_dir/keyring.gpg" &&
      echo "$sha256  $tmp_dir/keyring.gpg" | sha256sum -c - >/dev/null &&
      echo "deb [arch=$(dpkg --print-architecture) signed-by=$keyring] https://cli.github.com/packages stable main" >"$tmp_dir/list" &&
      # Above 500, the default, and Ubuntu Pro's 510 for its own, older gh.
      printf 'Package: gh\nPin: origin cli.github.com\nPin-Priority: 600\n' >"$tmp_dir/pin" &&
      # No `install -D`: the tests run this on macOS too, where -D means something else.
      "${SUDO[@]}" mkdir -p -m 755 "$apt_dir/keyrings" "$apt_dir/sources.list.d" "$apt_dir/preferences.d"
  } || status=1
  for i in 0 1 2; do
    ((status == 0)) || break
    [[ -e "${to[i]}" ]] || added+=("${to[i]}")
    "${SUDO[@]}" install -m 0644 "$tmp_dir/${from[i]}" "${to[i]}" || status=1
  done
  if ((status == 0)); then
    "${SUDO[@]}" apt-get update || status=1
  fi
  if ((status != 0 && ${#added[@]} > 0)); then
    "${SUDO[@]}" rm -f "${added[@]}"
  fi
  rm -rf "$tmp_dir"
  return "$status"
}

# Older than 2.82.1, the first to have both `gh pr checks --json` (2.50.0) and a `gh pr edit`
# that survives the end of classic projects. An unreadable version counts as current.
dots_gh_outdated() {
  local version
  version=$(dots_gh_version gh) && ((version < 2082001))
}

# The version of the gh at "$1" as one number to compare. Fails when it cannot be read.
dots_gh_version() {
  [[ "$("$1" --version 2>/dev/null)" =~ ([0-9]+)\.([0-9]+)\.([0-9]+) ]] || return 1
  echo $((BASH_REMATCH[1] * 1000000 + BASH_REMATCH[2] * 1000 + BASH_REMATCH[3]))
}

# Install the pinned upstream release for this user, checked against its checksums file.
dots_install_gh_release() {
  local version=2.108.0 arch='' name url tmp_dir staged
  case "$(uname -m)" in
    x86_64) arch=amd64 ;;
    aarch64 | arm64) arch=arm64 ;;
  esac
  if [[ "$PLATFORM" != "Linux" || -z "$arch" ]]; then
    warn "Unable to install gh; see https://github.com/cli/cli#installation"
    return 0
  fi
  name="gh_${version}_linux_${arch}"
  url="https://github.com/cli/cli/releases/download/v${version}"
  tmp_dir=$(mktemp -d) || fatal "Failed to create a temporary gh directory"
  # Renamed into place, so a gh that is running or starting never sees a partial file.
  staged="$HOME/.local/bin/.gh.$$"
  if curl -fsSL "$url/$name.tar.gz" -o "$tmp_dir/$name.tar.gz" &&
    curl -fsSL "$url/gh_${version}_checksums.txt" -o "$tmp_dir/checksums.txt" &&
    (cd "$tmp_dir" && grep " $name.tar.gz\$" checksums.txt | sha256sum -c - >/dev/null) &&
    tar -xzf "$tmp_dir/$name.tar.gz" -C "$tmp_dir" &&
    mkdir -p "$HOME/.local/bin" &&
    install -m 0755 "$tmp_dir/$name/bin/gh" "$staged" &&
    mv -f "$staged" "$HOME/.local/bin/gh"; then
    export PATH="$HOME/.local/bin:$PATH"
  else
    warn "Unable to install gh $version; see https://github.com/cli/cli#installation"
  fi
  rm -rf "$tmp_dir" "$staged"
}

# Under WSL, put bin/gh-wsl in front of the packaged gh, for a sign-in that works without the keyring.
dots_link_gh_wsl() {
  local system_gh=${DOTS_SYSTEM_GH:-/usr/bin/gh} link="$HOME/.local/bin/gh" magic=''
  local system_version other version
  # By the kernel: services and agents under WSL can lack WSL_DISTRO_NAME.
  [[ "$PLATFORM" == "Linux" && -x "$system_gh" ]] || return 0
  grep -qsi microsoft "${DOTS_PROC_VERSION:-/proc/version}" || return 0
  # A newer gh on PATH, wherever it is, must not end up behind the launcher.
  system_version=$(dots_gh_version "$system_gh") || return 0
  while IFS= read -r other; do
    if version=$(dots_gh_version "$other") && ((version > system_version)); then
      remove_symlink_if_points_to "$link" "$DOTS_REPO/bin/gh-wsl"
      return 0
    fi
  done < <(type -aP gh)
  # A release binary that dots_install_gh_release put there stays.
  if [[ -f "$link" && ! -L "$link" ]]; then
    IFS= read -r -n 2 magic <"$link" || true
    [[ "$magic" == '#!' ]] || return 0
  fi
  # Only when github.com's sign-in works with the keyring hidden, as hiding it would otherwise sign
  # gh out. Token variables would pass this for a sign-in that later shells do not have.
  (
    unset GH_TOKEN GITHUB_TOKEN
    DBUS_SESSION_BUS_ADDRESS=unix:path=/nonexistent timeout 20 "$system_gh" auth status --hostname github.com --active
  ) >/dev/null 2>&1 || return 0
  install_symlink "$DOTS_REPO/bin/gh-wsl" "$link"
  export PATH="$HOME/.local/bin:$PATH"
}

# Never fatal: Git may have another way in, and reports its own failure if not.
dots_github_login() {
  local login=(gh auth login --hostname github.com --web)
  command -v gh >/dev/null 2>&1 || return 0
  # Older releases (Ubuntu 22.04 packages 2.4.0) lack the flag and ask instead.
  if [[ "$(gh auth login --help 2>/dev/null)" == *--git-protocol* ]]; then
    login+=(--git-protocol https)
  fi
  if gh auth status --hostname github.com >/dev/null 2>&1; then
    return 0
  fi
  # A piped bootstrap.sh has the script on stdin, so prompt on the terminal itself.
  if (: </dev/tty) 2>/dev/null; then
    echo "🍄 Log in to GitHub to clone the private notes repository..."
    echo "If no browser opens, open https://github.com/login/device on any device and enter the code shown."
    "${login[@]}" </dev/tty || warn "GitHub login did not finish; run: ${login[*]}"
  else
    warn "No terminal for the GitHub login; run: ${login[*]}"
  fi
}
