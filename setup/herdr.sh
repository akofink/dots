#!/usr/bin/env bash

# Apply the Herdr desktop app's managed settings and refresh the vim-peek mod. A no-op without
# the app; never fails setup. Opt out with DOTS_HERDR=0. See herdr/README.md.
if [[ -n "${HERDR_SETUP_COMPLETE:-}" ]]; then
  return
fi

guard_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=setup/home-guard.sh
source "$guard_dir/home-guard.sh"
dots_home_guard "$(cd -- "$guard_dir/.." && pwd)"

herdr_setup() {
  [[ "${DOTS_HERDR:-1}" == 0 ]] && return 0
  local herdr_dir app
  herdr_dir="$guard_dir/../herdr"
  # shellcheck source=herdr/app-home.sh
  source "$herdr_dir/app-home.sh" || return 0
  app=$(herdr_app_home 2>/dev/null) || return 0
  [[ -n "$app" && -d "$app" ]] || return 0

  echo "Herdr app found at $app"
  python3 "$herdr_dir/apply-settings.py" "$app" "$herdr_dir/settings-fragment.json" ||
    echo "Herdr settings not applied: the merge failed." >&2
  HERDR_APP_HOME="$app" "$herdr_dir/install-vim-peek.sh" ||
    echo "Herdr vim-peek mod not installed." >&2
  if [[ ! -f "$app/layouts/personal.json" ]]; then
    echo "vim-peek needs a personal layout; once, run: herdr-app do layout.clone '{\"name\":\"main\",\"as\":\"personal\"}'"
  fi
  return 0
}
herdr_setup || true
unset -f herdr_setup
export HERDR_SETUP_COMPLETE=1
