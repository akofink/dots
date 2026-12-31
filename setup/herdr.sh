#!/usr/bin/env bash

# Apply the Herdr desktop app's managed settings and themes, and refresh the vim-peek mod. A no-op without
# the app; never fails setup. Clones the shown shipped layout to a personal one when vim-peek
# needs it. Also installs the resources mod (CPU and memory of each machine, in place of Files and Changes), the
# agent-host mod (machine names in the Agents list), the nav-history mod (back and forward buttons), and the operator-attention mod, its layout nodes and the Claude Code hook that
# labels a terminal whose agent ended with a question; DOTS_HERDR_ATTENTION=0 leaves those alone.
# Opt out of all of it with DOTS_HERDR=0. See herdr/README.md.
if [[ -n "${HERDR_SETUP_COMPLETE:-}" ]]; then
  return
fi

guard_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=setup/home-guard.sh
source "$guard_dir/home-guard.sh"
dots_home_guard "$(cd -- "$guard_dir/.." && pwd)"

# The opt-in for a window title bar (herdr/README.md): the environment, else this machine's machine.env.
herdr_title_bar() {
  local machine_env="${DOTS_MACHINE_ENV_FILE:-$HOME/.config/dots/machine.env}"
  if [[ -z "${DOTS_HERDR_SYSTEM_TITLEBAR+x}" && -r "$machine_env" ]]; then
    # shellcheck source=/dev/null
    (source "$machine_env" >/dev/null && printf '%s' "${DOTS_HERDR_SYSTEM_TITLEBAR:-}")
  else
    printf '%s' "${DOTS_HERDR_SYSTEM_TITLEBAR:-}"
  fi
}

herdr_setup() {
  [[ "${DOTS_HERDR:-1}" == 0 ]] && return 0
  local herdr_dir app theme
  herdr_dir="$guard_dir/../herdr"
  # shellcheck source=herdr/app-home.sh
  source "$herdr_dir/app-home.sh" || return 0
  app=$(herdr_app_home 2>/dev/null) || return 0
  [[ -n "$app" && -d "$app" ]] || return 0

  echo "Herdr app found at $app"
  HERDR_APP_HOME="$app" "$herdr_dir/install-vim-peek.sh" ||
    echo "Herdr vim-peek mod not installed." >&2
  python3 "$herdr_dir/ensure-layout.py" "$app" ||
    echo "Herdr layout check failed." >&2
  if [[ "${DOTS_HERDR_ATTENTION:-1}" != 0 ]]; then
    python3 "$herdr_dir/question-label.py" install ||
      echo "Herdr chat question hook not installed." >&2
    if HERDR_APP_HOME="$app" "$herdr_dir/install-mod.sh" operator-attention; then
      DOTS_HERDR_SYSTEM_TITLEBAR=$(herdr_title_bar) python3 "$herdr_dir/ensure-layout.py" "$app" --attention ||
        echo "Herdr attention layout not added." >&2
    else
      echo "Herdr operator-attention mod not installed." >&2
    fi
  fi
  if HERDR_APP_HOME="$app" "$herdr_dir/install-mod.sh" nav-history; then
    python3 "$herdr_dir/ensure-layout.py" "$app" --nav ||
      echo "Herdr back and forward buttons not added." >&2
  else
    echo "Herdr nav-history mod not installed." >&2
  fi
  if HERDR_APP_HOME="$app" "$herdr_dir/install-mod.sh" agent-host; then
    python3 "$herdr_dir/ensure-layout.py" "$app" --hosts ||
      echo "Herdr agent machine names not added." >&2
  else
    echo "Herdr agent-host mod not installed." >&2
  fi
  # A removed panel stays removed, so Files and Changes stay back; `install-mod.sh resources add` returns it.
  if [[ ! -e "$app/.removed-resources" ]]; then
    if HERDR_APP_HOME="$app" "$herdr_dir/install-mod.sh" resources; then
      python3 "$herdr_dir/ensure-layout.py" "$app" --resources ||
        echo "Herdr machine resources panel not added." >&2
    else
      echo "Herdr resources mod not installed." >&2
    fi
  fi
  mkdir -p "$app/themes"
  for theme in "$herdr_dir"/themes/*.json; do
    cmp -s "$theme" "$app/themes/${theme##*/}" || cp "$theme" "$app/themes/" ||
      echo "Herdr theme ${theme##*/} not installed." >&2
  done
  python3 "$herdr_dir/apply-settings.py" "$app" "$herdr_dir/settings-fragment.json" ||
    echo "Herdr settings not applied: the merge failed." >&2
  if [[ "$(uname -s)" == Darwin ]]; then
    if bash "$herdr_dir/install-font-macos.sh"; then
      python3 "$herdr_dir/apply-settings.py" "$app" "$herdr_dir/settings-font-macos.json" ||
        echo "Herdr font setting not applied: the merge failed." >&2
    else
      echo "Herdr font setting left unchanged: Hack Nerd Font is not installed." >&2
    fi
  fi
  return 0
}
herdr_setup || true
unset -f herdr_setup herdr_title_bar
export HERDR_SETUP_COMPLETE=1
