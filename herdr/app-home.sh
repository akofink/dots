#!/usr/bin/env bash
# Print the Herdr app home (it need not exist). HERDR_APP_HOME wins; on WSL the app is a Windows
# program, so use the Windows profile's .config/herdr-app. Sourced or run by the other herdr scripts.
herdr_app_home() {
  if [[ -n "${HERDR_APP_HOME:-}" ]]; then
    printf '%s\n' "$HERDR_APP_HOME"
  elif command -v wslpath >/dev/null 2>&1; then
    local cmd windows_home
    # Windows programs are not always on PATH.
    cmd=$(command -v cmd.exe || echo /mnt/c/Windows/System32/cmd.exe)
    # Run from a Windows drive so cmd.exe does not warn about a Linux working directory.
    windows_home=$( (cd /mnt/c 2>/dev/null || true; "$cmd" /d /c 'echo %USERPROFILE%' 2>/dev/null) | tr -d '\r')
    [[ -n "$windows_home" ]] || return 1
    printf '%s\n' "$(wslpath -u "$windows_home")/.config/herdr-app"
  else
    printf '%s\n' "$HOME/.config/herdr-app"
  fi
}
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then herdr_app_home; fi
