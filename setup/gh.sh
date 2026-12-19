#!/usr/bin/env bash

# GitHub CLI, which signs Git in for the private notes clone. Only defines functions;
# setup/repos.sh calls them, and not on work machines.

dots_install_gh() {
  if [[ -x "$HOME/.local/bin/gh" ]]; then
    export PATH="$HOME/.local/bin:$PATH"
  fi
  if command -v gh >/dev/null 2>&1; then
    return 0
  fi

  local package=gh
  if command -v apk >/dev/null 2>&1; then
    package=github-cli
  fi
  "${PKG_INSTALL[@]}" "$package" || warn "The package manager could not install $package"
  if command -v gh >/dev/null 2>&1; then
    return 0
  fi

  # Some distributions (Amazon Linux, older Ubuntu and Debian) do not package it.
  local version=2.108.0 arch='' name tmp_dir
  case "$(uname -m)" in
    x86_64) arch=amd64 ;;
    aarch64 | arm64) arch=arm64 ;;
  esac
  if [[ "$PLATFORM" != "Linux" || -z "$arch" ]]; then
    warn "Unable to install gh; see https://github.com/cli/cli#installation"
    return 0
  fi
  name="gh_${version}_linux_${arch}"
  tmp_dir=$(mktemp -d) || fatal "Failed to create a temporary gh directory"
  if curl -fsSL "https://github.com/cli/cli/releases/download/v${version}/${name}.tar.gz" -o "$tmp_dir/$name.tar.gz" &&
    tar -xzf "$tmp_dir/$name.tar.gz" -C "$tmp_dir" &&
    mkdir -p "$HOME/.local/bin" &&
    install -m 0755 "$tmp_dir/$name/bin/gh" "$HOME/.local/bin/gh"; then
    export PATH="$HOME/.local/bin:$PATH"
  else
    warn "Unable to install gh; see https://github.com/cli/cli#installation"
  fi
  rm -rf "$tmp_dir"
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
