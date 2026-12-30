#!/usr/bin/env bash
{
#!/usr/bin/env bash

# Setup writes to HOME and the machine from whatever checkout it runs in. With the account's own
# HOME it runs only from the canonical clones, the same rule dots-sync.sh applies to link setup and
# warmup, so a fixture or task worktree that inherited HOME stops before its first write. A
# throwaway HOME is unaffected. DOTS_REAL_HOME is for tests.
#
# dots_home_guard <dots checkout>...: exit unless every given checkout may set up this HOME.
dots_home_guard() {
  local user real_home=${DOTS_REAL_HOME:-} path canonical
  if [[ -z "$real_home" ]]; then
    user=$(id -un)
    [[ "$user" =~ ^[A-Za-z0-9._-]+$ ]] && eval "real_home=~$user"
    [[ -d "$real_home" ]] || real_home=$HOME
  fi
  [[ "$HOME" -ef "$real_home" ]] || return 0
  canonical="$real_home/dev/repos"
  # String equality covers a first bootstrap, before the clone exists; -ef covers cloud links.
  for path in "$@"; do
    if [[ "$path" != "$canonical/dots" && ! "$path" -ef "$canonical/dots" ]]; then
      printf 'Refusing to run dots setup: %s is not %s and HOME is the real home. Run it from that clone, or set HOME to a throwaway directory.\n' "$path" "$canonical/dots" >&2
      exit 1
    fi
  done
  path=${NOTES_REPO:-}
  if [[ -n "$path" && "$path" != "$canonical/notes" && ! "$path" -ef "$canonical/notes" && ! "$path" -ef "$canonical/notes-agent" ]]; then
    printf 'Refusing to run dots setup: NOTES_REPO=%s is not %s and HOME is the real home. Run it with the canonical clone, or set HOME to a throwaway directory.\n' "$path" "$canonical/notes" >&2
    exit 1
  fi
}
#!/usr/bin/env bash

# Up-front sudo for setup. Only defines functions; setup/env.sh calls them.

# Ask for the sudo password before anything long, and keep it valid, so the rest of setup runs
# unattended. Never fatal: a later sudo asks again. Work machines are left as they were.
dots_prime_sudo() {
  [[ "$MACHINE_CLASS" != "work" && ${#SUDO[@]} -gt 0 ]] || return 0
  command -v sudo >/dev/null 2>&1 || return 0
  # bootstrap.sh already keeps it alive for the setup.sh it runs.
  [[ -n "${DOTS_SUDO_KEEPALIVE:-}" ]] && kill -0 "$DOTS_SUDO_KEEPALIVE" 2>/dev/null && return 0
  # sudo prompts on the terminal itself; /dev/null keeps it off a piped bootstrap.sh.
  if ! sudo -n true </dev/null 2>/dev/null; then
    (: </dev/tty) 2>/dev/null || return 0
    echo "🍄 Setup uses sudo; asking for the password now..."
    if ! sudo -v </dev/null; then
      echo "Could not get sudo up front; setup will ask again when it needs it." >&2
      return 0
    fi
  fi
  (
    # Ends with this shell. Bounded, so `source bootstrap.sh` cannot hold sudo open for good.
    for ((i = 0; i < 240; i++)); do
      sleep 50
      kill -0 "$$" && sudo -n -v || break
    done
  ) </dev/null >/dev/null 2>&1 &
  export DOTS_SUDO_KEEPALIVE=$!
  # A later bare `wait` must not wait for it.
  disown "$DOTS_SUDO_KEEPALIVE"
}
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
#!/usr/bin/env bash

# shellcheck source-path=SCRIPTDIR

if ! declare -F err >/dev/null 2>&1; then
  err() { echo "$@" 1>&2; }
fi

if ! declare -F fatal >/dev/null 2>&1; then
  fatal() { err "$@" 1>&2; exit 1; }
fi

if ! declare -F warn >/dev/null 2>&1; then
  warn() { err "$@"; }
fi

if [[ -z "${DOTS_REPO:-}" ]]; then
  util_script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
  DOTS_REPO=$(cd -- "$util_script_dir/.." && pwd)
  export DOTS_REPO
fi

# Before the early return: an inherited UTIL_SETUP_COMPLETE must not skip this. bootstrap.sh
# embeds this file and guards from its env.sh part instead.
if [[ "$(basename -- "${BASH_SOURCE[0]:-bootstrap.sh}")" == util.sh ]]; then
  util_guard_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
  # shellcheck source=setup/home-guard.sh
  source "$util_guard_dir/home-guard.sh"
  dots_home_guard "$(cd -- "$util_guard_dir/.." && pwd)" "$DOTS_REPO"
fi

if [[ -n "${UTIL_SETUP_COMPLETE:-}" ]]; then
  return
fi

is_truthy() {
  case "${1:-}" in
    1|true|TRUE|yes|YES|on|ON)
      return 0
      ;;
    *)
      return 1
      ;;
  esac
}

if [[ -z "${ENV_SETUP_COMPLETE:-}" ]]; then
  script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
  if [[ -z "$script_dir" ]]; then
    fatal "Unable to determine util.sh directory"
  fi

  if ! pushd "$script_dir" > /dev/null; then
    fatal "Failed to enter $script_dir"
  fi

  # shellcheck source=setup/env.sh
  source env.sh

  if ! popd > /dev/null; then
    fatal "Failed to return from $script_dir"
  fi
fi

DOTS_BACKUP_DIR=${DOTS_BACKUP_DIR:-$DOTS_REPO/.backups}
export DOTS_BACKUP_DIR

backup_path_prefix() {
  local destination="$1"
  printf '%s/%s' "$DOTS_BACKUP_DIR" "${destination#/}"
}

# Returns 0 when an archived copy of the destination already has the same contents.
destination_has_matching_backup() {
  local destination="$1"
  local backup
  local backup_prefix
  # A link is preserved only by moving it aside, and a backed-up link preserves no contents.
  [[ -L "$destination" ]] && return 1
  backup_prefix=$(backup_path_prefix "$destination") || fatal "Failed to determine backup path for $destination"
  for backup in "$backup_prefix".old.*; do
    [[ -e "$backup" && ! -L "$backup" ]] || continue
    if cmp -s "$destination" "$backup"; then
      return 0
    fi
  done
  return 1
}

# Creates a timestamped backup when no existing archive matches current contents.
backup_destination_if_needed() {
  local destination="$1"

  if destination_has_matching_backup "$destination"; then
    return
  fi

  move_to_backup "$destination"
}

# Moves a path into the backups. Never replaces one: a taken name moves to the next stamp, which stays
# in the 12-digit form dots-backups.sh recognizes.
move_to_backup() {
  local destination="$1"
  local timestamp prefix backup
  timestamp=$(date +%y%m%d%H%M%S) || fatal "Failed to generate backup timestamp"
  prefix=$(backup_path_prefix "$destination") || fatal "Failed to determine backup path for $destination"
  backup="$prefix.old.$timestamp"
  while [[ -e "$backup" || -L "$backup" ]]; do
    timestamp=$((10#$timestamp + 1))
    backup="$prefix.old.$timestamp"
  done
  # Checked here: callers run with errexit off, and a rewrite must never follow a failed backup.
  mkdir -p "$(dirname -- "$backup")" && mv "$destination" "$backup" || fatal "Failed to back up $destination"
}

install_symlink() {
  local source="$1"
  local destination="$2"

  if [[ -z "$source" || -z "$destination" ]]; then
    return
  fi

  if [[ ! -e "$source" ]]; then
    fatal "Cannot symlink missing source: $source"
  fi

  local destination_dir
  destination_dir=$(dirname -- "$destination") || fatal "Failed to determine directory for $destination"
  mkdir -p "$destination_dir"

  if [[ -L "$destination" ]]; then
    local current_target
    current_target=$(readlink "$destination") || fatal "Failed to read symlink $destination"
    if [[ "$current_target" == "$source" ]]; then
      return
    fi
  fi

  if [[ -e "$destination" || -L "$destination" ]]; then
    move_to_backup "$destination"
  fi

  ln -s "$source" "$destination"
}

remove_symlink_if_points_to() {
  local destination="$1"
  local source_prefix="$2"

  if [[ ! -L "$destination" ]]; then
    return
  fi

  local current_target
  current_target=$(readlink "$destination") || fatal "Failed to read symlink $destination"
  if [[ "$current_target" == "$source_prefix" || "$current_target" == "$source_prefix"/* ]]; then
    rm -f "$destination"
  fi
}

# eval_template templates/.vimrc.template ~/.vimrc
# eval_template templates/.zshrc ~/.zshrc '$GIT_EMAIL $GIT_SIGNINGKEY'
#
# Safely applies envsubst to a template file and installs it at the destination.
# Archives existing destination files in place by appending a timestamp.
#
# 1: template file
# 2: destination file
# 3: (optional) shell-format string of variables to substitute, e.g. '$FOO $BAR'.
#    When provided, only the listed variables are expanded; all other $VAR
#    references are passed through verbatim, which is essential for templates
#    (such as .zshrc) that contain runtime shell variables alongside the
#    setup-time variables being substituted.
#    When omitted, envsubst expands every $VAR in the template.
eval_template() {
  local template="$1"
  local destination="$2"
  local subst_vars="${3:-}"
  local has_subst_vars=0
  if [[ $# -ge 3 ]]; then
    has_subst_vars=1
  fi

  if [[ -z "$destination" ]]; then
    return
  fi

  if ! command -v envsubst &> /dev/null; then
    fatal "No envsubst command found!"
  fi

  local rendered
  rendered=$(mktemp) || fatal "Failed to create temp file for rendering $template"
  # Render the template once so we can compare before overwriting.
  # Pass $subst_vars whenever the caller provides the third argument. An empty
  # string intentionally tells envsubst to substitute nothing at all.
  if [[ $has_subst_vars -eq 1 ]]; then
    if ! envsubst "$subst_vars" < "$template" > "$rendered"; then
      rm -f "$rendered"
      fatal "Failed to render template $template"
    fi
  else
    if ! envsubst < "$template" > "$rendered"; then
      rm -f "$rendered"
      fatal "Failed to render template $template"
    fi
  fi

  if [[ -f "$destination" || -L "$destination" ]]; then
    # Nothing to do when the destination already matches the rendered template.
    if cmp -s "$rendered" "$destination"; then
      rm -f "$rendered"
      return
    fi

    # Only archive the current file when its contents are not already preserved.
    backup_destination_if_needed "$destination"
  fi

  if ! cat "$rendered" > "$destination"; then
    rm -f "$rendered"
    fatal "Failed to write rendered template to $destination"
  fi
  rm -f "$rendered"
}

export UTIL_SETUP_COMPLETE=1
#!/usr/bin/env bash

if [[ -n "${GIT_SETUP_COMPLETE:-}" ]]; then
  return
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

if [[ -z "${UTIL_SETUP_COMPLETE:-}" ]]; then
  # shellcheck source=setup/util.sh
  source "$script_dir/util.sh"
fi

if command -v rpm &>/dev/null && rpm -q gnupg2-minimal &>/dev/null && ! command -v gpg-agent &>/dev/null; then
  "${PKG_MGR[@]}" swap -y gnupg2-minimal gnupg2
fi

command -v git &>/dev/null || "${PKG_INSTALL[@]}" git

_default_git_email="ajkofink@gmail.com"
_default_github_user="akofink"
if [[ "${MACHINE_CLASS:-personal}" == "work" ]]; then
  _default_git_email="akofink@atlassian.com"
  # The work account is a collaborator on the dots and notes repositories.
  _default_github_user="akofink-atlassian"
fi
# The empty helper resets the list, so gh alone answers for github.com, not the general helper first.
_default_github_credential_config="[credential \"https://github.com\"]"$'\n'"  username = ${_default_github_user}"$'\n  helper =\n  helper = !gh auth git-credential'
export GIT_EMAIL="${GIT_EMAIL:-"${_default_git_email}"}"

export GIT_SIGNINGKEY="${GIT_SIGNINGKEY:-"2C911B0A!"}"
# A host without the signing key sets GIT_COMMIT_GPGSIGN=false in machine.env, or its commits fail.
# setup/env.sh reads that file only while MACHINE_CLASS is unset, so read it here too.
_dots_machine_env="${DOTS_MACHINE_ENV_FILE:-$HOME/.config/dots/machine.env}"
if [[ -z "${GIT_COMMIT_GPGSIGN+x}" && -r "$_dots_machine_env" ]]; then
  # shellcheck source=/dev/null
  GIT_COMMIT_GPGSIGN=$(source "$_dots_machine_env" >/dev/null && printf '%s' "${GIT_COMMIT_GPGSIGN:-}")
fi
unset _dots_machine_env
export GIT_COMMIT_GPGSIGN="${GIT_COMMIT_GPGSIGN:-true}"
export GIT_GPG_PROGRAM="${GIT_GPG_PROGRAM:-"$DOTS_REPO/bin/git-gpg.sh"}"
export GITHUB_USER="${GITHUB_USER:-"${_default_github_user}"}"
export GITHUB_CREDENTIAL_CONFIG="${GITHUB_CREDENTIAL_CONFIG:-"${_default_github_credential_config}"}"
if [[ -n "$WSL_DISTRO_NAME" ]]; then
  GIT_CREDENTIAL_HELPER=${GIT_CREDENTIAL_HELPER:-"/mnt/c/Program\\\\ Files/Git/mingw64/bin/git-credential-manager.exe"}
elif [[ "$PLATFORM" == "Darwin" ]]; then
  GIT_CREDENTIAL_HELPER=${GIT_CREDENTIAL_HELPER:-"osxkeychain"}
fi
export GIT_CREDENTIAL_HELPER=${GIT_CREDENTIAL_HELPER:-"store"}

# Run ShellCheck on commit and push like CI does (tracked hooks in .githooks).
if [[ -d "$DOTS_REPO/.githooks" ]]; then
  bash "$DOTS_REPO/bin/install-git-hooks.sh" "$DOTS_REPO" || warn "Failed to enable dots git hooks"
fi

export GIT_SETUP_COMPLETE=1
#!/usr/bin/env bash

if [[ -n "${REPOS_SETUP_COMPLETE:-}" ]]; then
  return
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

if [[ -z "${GIT_SETUP_COMPLETE:-}" ]]; then
  # shellcheck source=setup/git.sh
  source "$script_dir/git.sh"
fi

# A shell that ran an older git.sh skips it above; an empty value would turn signing off.
export GIT_COMMIT_GPGSIGN="${GIT_COMMIT_GPGSIGN:-true}"

primary_repo="${DOTS_PRIMARY_REPO:-$DEV_REPOS/dots}"
# A new machine has no clone yet; make it before requiring it. Only the primary path is cloned.
if [[ "$DOTS_REPO" == "$primary_repo" && ! -d "$DOTS_REPO" ]]; then
  mkdir -p "$(dirname -- "$DOTS_REPO")"
  git clone https://github.com/akofink/dots.git "$DOTS_REPO"
  # git.sh ran before there was a clone to turn the hooks on in.
  bash "$DOTS_REPO/bin/install-git-hooks.sh" "$DOTS_REPO" || warn "Failed to enable dots git hooks"
fi

if [[ ! -d "$primary_repo/.git" ]]; then
  echo "Refusing to render machine config: primary dots clone not found at $primary_repo" >&2
  exit 1
fi
actual_repo=$(git -C "$DOTS_REPO" rev-parse --show-toplevel 2>/dev/null) || {
  echo "Refusing to render machine config: $DOTS_REPO is not a Git checkout" >&2
  exit 1
}
primary_repo=$(cd -- "$primary_repo" && pwd -P)
actual_repo=$(cd -- "$actual_repo" && pwd -P)
if [[ "$actual_repo" != "$primary_repo" ]]; then
  echo "Refusing to render machine config from $actual_repo; use the primary dots clone at $primary_repo" >&2
  exit 1
fi

mkdir -p "$DEV_REPOS"

# shellcheck source=setup/gh.sh
source "$DOTS_REPO/setup/gh.sh"
dots_install_gh
dots_link_gh_wsl

if is_truthy "${SETUP_NOTES_REPO:-1}" && [[ ! -d "$NOTES_REPO" ]]
then
  if [[ "$NOTES_REPO_URL" == https://github.com/* ]]; then
    # Git asks gh only once the global config names it as the credential helper.
    eval_template "$DOTS_REPO/templates/.gitconfig" "$HOME/.gitconfig"
    dots_github_login
  fi
  git clone "$NOTES_REPO_URL" "$NOTES_REPO"
fi

eval_template "$DOTS_REPO/templates/gitignore.template" "$HOME/.gitignore" ''
eval_template "$DOTS_REPO/templates/.gitconfig" "$HOME/.gitconfig"
# shellcheck source=setup/ssh.sh
source "$DOTS_REPO/setup/ssh.sh"

export REPOS_SETUP_COMPLETE=1
(cd "$DOTS_REPO" && ./setup.sh "$@")
}
