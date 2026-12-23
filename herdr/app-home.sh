#!/usr/bin/env bash
# Print the Herdr app home (it need not exist). HERDR_APP_HOME wins; on WSL the app is a Windows
# program, so use the Windows profile's .config/herdr-app. Asking Windows needs WSL interop, which can
# fail or time out, so an answer whose directory exists is remembered and used while it still does.
# Sourced or run by the other herdr scripts.
herdr_app_home() {
  if [[ -n "${HERDR_APP_HOME:-}" ]]; then
    printf '%s\n' "$HERDR_APP_HOME"
  elif command -v wslpath >/dev/null 2>&1; then
    local cmd windows_home app cache=${XDG_STATE_HOME:-$HOME/.local/state}/herdr-app-home
    if [[ -r "$cache" ]] && IFS= read -r app < "$cache" && [[ -d "$app" ]]; then
      printf '%s\n' "$app"
      return 0
    fi
    # Windows programs are not always on PATH.
    cmd=$(command -v cmd.exe || echo /mnt/c/Windows/System32/cmd.exe)
    # Run from a Windows drive so cmd.exe does not warn about a Linux working directory.
    windows_home=$( (cd /mnt/c 2>/dev/null || true; "$cmd" /d /c 'echo %USERPROFILE%' 2>/dev/null) | tr -d '\r')
    [[ -n "$windows_home" ]] || return 1
    app=$(wslpath -u "$windows_home")/.config/herdr-app
    if [[ -d "$app" ]]; then
      { mkdir -p "${cache%/*}" && printf '%s\n' "$app" > "$cache"; } 2>/dev/null || true
    fi
    printf '%s\n' "$app"
  else
    printf '%s\n' "$HOME/.config/herdr-app"
  fi
}
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then herdr_app_home; fi
