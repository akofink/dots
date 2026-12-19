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
