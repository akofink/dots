#!/usr/bin/env bash

set -ae

err() { echo "$@" 1>&2; }
fatal() { err "$@" 1>&2; exit 1; }
# Also in util.sh, which bootstrap.sh embeds after this file.
if ! declare -F is_truthy >/dev/null; then
  is_truthy() {
    case "${1:-}" in
      1|true|TRUE|yes|YES|on|ON) return 0 ;;
      *) return 1 ;;
    esac
  }
fi

# A piped bootstrap.sh (`curl ... | bash`) has no script path.
current_script_name="$(basename -- "${BASH_SOURCE[0]:-bootstrap.sh}")"

if [ "$current_script_name" != "bootstrap.sh" ]; then
  if [[ -n "${ENV_SETUP_COMPLETE:-}" ]]; then
    return
  fi

  echo "🍄 Setting up common environment variables..."
fi

# Playwright's install and uninstall otherwise delete cached browsers that other checkouts still use.
export PLAYWRIGHT_SKIP_BROWSER_GC=1

export DEV_REPOS="${DEV_REPOS:-"$HOME/dev/repos"}"
export NOTES_REPO="${NOTES_REPO:-"$DEV_REPOS/notes"}"
export NOTES_AGENT_REPO="${NOTES_AGENT_REPO:-"$DEV_REPOS/notes-agent"}"
export NOTES_REPO_URL="${NOTES_REPO_URL:-"https://github.com/akofink/notes.git"}"
export DOTS_PRIMARY_REPO="${DOTS_PRIMARY_REPO:-"$DEV_REPOS/dots"}"

if [ "$current_script_name" = "bootstrap.sh" ]; then
  dots_repo_default="$DEV_REPOS/dots"
else
  env_script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
  dots_repo_default=$(cd -- "$env_script_dir/.." && pwd)
fi
export DOTS_REPO="${DOTS_REPO:-"$dots_repo_default"}"

if [ "$current_script_name" = "env.sh" ]; then
  # shellcheck source=setup/home-guard.sh
  source "$env_script_dir/home-guard.sh"
  dots_home_guard "$dots_repo_default" "$DOTS_REPO"
elif [ "$current_script_name" = "bootstrap.sh" ]; then
  dots_home_guard "$DOTS_REPO"
elif declare -F dots_home_guard >/dev/null; then
  # bootstrap.sh saved under another name; the clone it will set up is this one.
  dots_home_guard "$DEV_REPOS/dots"
fi

# Keep large installer temp files off tiny tmpfs /tmp mounts, common on small EC2 instances.
export DOTS_SETUP_TMPDIR="${DOTS_SETUP_TMPDIR:-"$HOME/.cache/dots/tmp"}"
mkdir -p "$DOTS_SETUP_TMPDIR"
export TMPDIR="${TMPDIR:-"$DOTS_SETUP_TMPDIR"}"

# Keep machine role selection outside synchronized dotfiles. An explicit
# environment value still wins for one-off setup overrides.
export DOTS_MACHINE_ENV_FILE="${DOTS_MACHINE_ENV_FILE:-"$HOME/.config/dots/machine.env"}"
if [[ -z "${MACHINE_CLASS+x}" && -r "$DOTS_MACHINE_ENV_FILE" ]]; then
  # shellcheck source=/dev/null
  source "$DOTS_MACHINE_ENV_FILE"
fi

has_jamf_default=0
if [[ -d /usr/local/jamf ]] || [[ -x /usr/local/bin/jamf ]]; then
  has_jamf_default=1
fi
export HAS_JAMF="${HAS_JAMF:-"$has_jamf_default"}"

# MACHINE_CLASS identifies the role of this machine.
# Current values: "work" | "personal" | "agent"
# Defaults to "work" on Jamf-managed hosts; override before running setup
# to force a specific class (e.g. MACHINE_CLASS=personal ./setup.sh).
# Avoid adding new behavior gated directly on HAS_JAMF; use MACHINE_CLASS
# instead so the detection logic stays in one place.
_default_machine_class=personal
if is_truthy "${HAS_JAMF}"; then
  _default_machine_class=work
fi
export MACHINE_CLASS="${MACHINE_CLASS:-"$_default_machine_class"}"

# Link-only synchronization needs the canonical machine classification without
# refreshing packages or installing prerequisites.
if is_truthy "${DOTS_SETUP_ENV_ONLY:-0}"; then
  export ENV_SETUP_COMPLETE=1
  return
fi

# Ensure USER
if [[ -z "${USER-}" ]]
then
  USER="$(id -un)"
  export USER
fi

# Set SUDO if non-root
if [[ "$USER" == "root" ]]
then
  SUDO=()
else
  SUDO=(sudo)
fi
export SUDO

PLATFORM="$(uname)"
export PLATFORM # Linux | Darwin

# bootstrap.sh embeds sudo.sh ahead of this file.
if ! declare -F dots_prime_sudo >/dev/null; then
  # shellcheck source=setup/sudo.sh
  source "$env_script_dir/sudo.sh"
fi
# On macOS only installing Homebrew needs it.
if [[ "$PLATFORM" != "Darwin" || ! -f /opt/homebrew/bin/brew ]]; then
  dots_prime_sudo
fi

if [[ "$PLATFORM" == "Darwin" ]]
then
  PKG_MGR=(brew)
  PKG_INDEX_UPDATE_SUBCOMMAND=(update)
  PKG_INSTALL_SUBCOMMAND=(install -q)
  ENVSUBST_PKG="gettext"
  # shellcheck disable=SC2034
  VIM_BUILD_DEPS=(gcc make libtool)
  # shellcheck disable=SC2034
  TMUX_BUILD_DEPS=(autoconf automake bison gcc jemalloc libevent ncurses pkgconf utf8proc)
  # shellcheck disable=SC2034
  RUBY_BUILD_DEPS=(libyaml)
  # coreutils has gtimeout: macOS has no timeout(1), and syncdots bounds its network commands with it.
  PKG_LIST=(make ripgrep coreutils)
  if [[ -n "$ENVSUBST_PKG" ]]; then
    PKG_LIST+=("$ENVSUBST_PKG")
  fi
  if [ ! -f /opt/homebrew/bin/brew ]; then
    # With sudo already in hand, the installer need not stop for RETURN.
    brew_noninteractive=''
    if [[ "$MACHINE_CLASS" != "work" ]] && sudo -n true </dev/null 2>/dev/null; then
      brew_noninteractive=1
    fi
    NONINTERACTIVE="${NONINTERACTIVE:-$brew_noninteractive}" /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  fi
  eval "$(/opt/homebrew/bin/brew shellenv)"
elif [[ "$PLATFORM" == "Linux" ]]
then
  # shellcheck disable=SC2034
  ZSH_BUILD_DEPS=(zsh)

  # LINUX_COMMON_PKG_LIST=""
  if command -v yum &> /dev/null
  then
    PKG_MGR=("${SUDO[@]}" yum)
    PKG_INDEX_UPDATE_SUBCOMMAND=(check-update)
    PKG_INSTALL_SUBCOMMAND=(install -y)
    ENVSUBST_PKG="gettext"
    # shellcheck disable=SC2034
    VIM_BUILD_DEPS=(gcc make clang libtool ncurses-devel)
    # shellcheck disable=SC2034
    TMUX_BUILD_DEPS=(autoconf automake bison gcc g++ libevent-devel ncurses-devel pkg-config)
    # shellcheck disable=SC2034
    RUBY_BUILD_DEPS=()
    PKG_LIST=(bubblewrap make)
    if [[ -n "$ENVSUBST_PKG" ]]; then
      PKG_LIST+=("$ENVSUBST_PKG")
    fi
  elif command -v apt &> /dev/null
  then
    PKG_MGR=("${SUDO[@]}" apt)
    PKG_INDEX_UPDATE_SUBCOMMAND=(update)
    PKG_INSTALL_SUBCOMMAND=(install -y)
    ENVSUBST_PKG="gettext-base"
    # shellcheck disable=SC2034
    VIM_BUILD_DEPS=(autoconf g++ gcc make ncurses-dev)
    # shellcheck disable=SC2034
    TMUX_BUILD_DEPS=(autoconf automake bison build-essential libevent-dev libncurses-dev locales pkg-config)
    # shellcheck disable=SC2034
    RUBY_BUILD_DEPS=(git autoconf bison build-essential libssl-dev libyaml-dev libreadline6-dev zlib1g-dev libncurses5-dev libffi-dev libgdbm-dev)
    PKG_LIST=(gettext ripgrep)
    if [[ -n "$ENVSUBST_PKG" ]]; then
      PKG_LIST+=("$ENVSUBST_PKG")
    fi
  elif command -v apk &> /dev/null
  then
    PKG_MGR=("${SUDO[@]}" apk)
    PKG_INDEX_UPDATE_SUBCOMMAND=(update)
    PKG_INSTALL_SUBCOMMAND=(add)
    # shellcheck disable=SC2034
    VIM_BUILD_DEPS=(gcc make clang libtool-bin ncurses-dev)
    # shellcheck disable=SC2034
    TMUX_BUILD_DEPS=(autoconf automake bison build-essential libevent-dev libncurses-dev locales pkg-config)
    # shellcheck disable=SC2034
    RUBY_BUILD_DEPS=()
    ENVSUBST_PKG="gettext"
    PKG_LIST=(bubblewrap shadow bash ripgrep)
    if [[ -n "$ENVSUBST_PKG" ]]; then
      PKG_LIST+=("$ENVSUBST_PKG")
    fi
  else
    fatal "Failed to identify a package manager (yum, apt, apk, ?)"
  fi
fi


export PKG_MGR
export PKG_INSTALL=("${PKG_MGR[@]}" "${PKG_INSTALL_SUBCOMMAND[@]}")
export PKG_INDEX_UPDATE=("${PKG_MGR[@]}" "${PKG_INDEX_UPDATE_SUBCOMMAND[@]}")

set +e

printf 'Running: %s\n' "${PKG_INDEX_UPDATE[*]}"
"${PKG_INDEX_UPDATE[@]}"

set -e

if [[ ${#PKG_LIST[@]} -gt 0 ]]; then
  printf 'Installing: %s %s\n' "${PKG_INSTALL[*]}" "${PKG_LIST[*]}"
  "${PKG_INSTALL[@]}" "${PKG_LIST[@]}"
fi

if ! command -v rg >/dev/null 2>&1; then
  if [[ "$PLATFORM" == "Linux" ]] && command -v yum >/dev/null 2>&1; then
    ripgrep_version=14.1.1
    # Releases publish different libcs per arch: x86_64 is musl (static), aarch64 is gnu.
    case "$(uname -m)" in
      aarch64)
        ripgrep_target=aarch64-unknown-linux-gnu
        ;;
      x86_64)
        ripgrep_target=x86_64-unknown-linux-musl
        ;;
      *)
        fatal "ripgrep is not packaged and no release is available for $(uname -m)"
        ;;
    esac

    ripgrep_tmp_dir=$(mktemp -d) || fatal "Failed to create a temporary ripgrep directory"
    ripgrep_archive="ripgrep-${ripgrep_version}-${ripgrep_target}.tar.gz"
    ripgrep_url="https://github.com/BurntSushi/ripgrep/releases/download/${ripgrep_version}/${ripgrep_archive}"
    if ! curl -fsSL "$ripgrep_url" -o "$ripgrep_tmp_dir/$ripgrep_archive"; then
      rm -rf "$ripgrep_tmp_dir"
      fatal "Failed to download ripgrep from $ripgrep_url"
    fi
    if ! tar -xzf "$ripgrep_tmp_dir/$ripgrep_archive" -C "$ripgrep_tmp_dir"; then
      rm -rf "$ripgrep_tmp_dir"
      fatal "Failed to unpack ripgrep"
    fi
    mkdir -p "$HOME/.local/bin"
    if ! install -m 0755 "$ripgrep_tmp_dir/ripgrep-${ripgrep_version}-${ripgrep_target}/rg" "$HOME/.local/bin/rg"; then
      rm -rf "$ripgrep_tmp_dir"
      fatal "Failed to install ripgrep"
    fi
    rm -rf "$ripgrep_tmp_dir"
    export PATH="$HOME/.local/bin:$PATH"
  fi
fi

if ! command -v rg >/dev/null 2>&1; then
  fatal "ripgrep did not install rg"
fi

export ENV_SETUP_COMPLETE=1
