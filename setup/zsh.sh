#!/usr/bin/env bash

if [[ -n "${ZSH_SETUP_COMPLETE:-}" ]]; then
  return
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

if [[ -z "${REPOS_SETUP_COMPLETE:-}" ]]; then
  # shellcheck source=setup/repos.sh
  source "$script_dir/repos.sh"
fi

if [[ ${#ZSH_BUILD_DEPS[@]} -gt 0 ]]; then
  "${PKG_INSTALL[@]}" "${ZSH_BUILD_DEPS[@]}"
fi

# oh-my-zsh
OH_MY_ZSH_DIR="$HOME/.oh-my-zsh"
OH_MY_ZSH_FETCH_HEAD="$OH_MY_ZSH_DIR/.git/FETCH_HEAD"
# Refresh in place: custom/ holds the user's own plugins and themes, so a stale clone is never removed.
if [ -f "$OH_MY_ZSH_FETCH_HEAD" ] && [ -n "$(find "$OH_MY_ZSH_FETCH_HEAD" -mtime +30 -print -quit)" ]; then
  git -C "$OH_MY_ZSH_DIR" pull --ff-only --quiet || echo "Could not update oh-my-zsh; keeping it as it is" >&2
fi

if [ ! -f "$OH_MY_ZSH_DIR/oh-my-zsh.sh" ]; then
  # The installer refuses to repair a directory left behind by an interrupted install. It may hold custom
  # plugins, so it is moved aside rather than removed.
  if [[ -e "$OH_MY_ZSH_DIR" || -L "$OH_MY_ZSH_DIR" ]]; then
    echo "$OH_MY_ZSH_DIR has no oh-my-zsh.sh; moving it to the backups under $DOTS_BACKUP_DIR" >&2
    move_to_backup "$OH_MY_ZSH_DIR"
  fi
  sh -c "$(curl -fsSL https://raw.githubusercontent.com/ohmyzsh/ohmyzsh/master/tools/install.sh)" "" --unattended
fi

# oh-my-zsh plugins
ZSH_CUSTOM_PLUGIN_ROOT=${ZSH_CUSTOM:-"$HOME/.oh-my-zsh/custom"}
ZSH_CUSTOM_PLUGIN_DIR="$ZSH_CUSTOM_PLUGIN_ROOT/plugins"
if [ ! -d "$ZSH_CUSTOM_PLUGIN_DIR/zsh-autosuggestions" ]; then
  git clone https://github.com/zsh-users/zsh-autosuggestions "$ZSH_CUSTOM_PLUGIN_DIR/zsh-autosuggestions"
fi

mkdir -p "$HOME/.oh-my-zsh/custom/themes/"
eval_template "$DOTS_REPO/templates/akofink.zsh-theme" "$HOME/.oh-my-zsh/custom/themes/akofink.zsh-theme" ''
# .zshenv contains only runtime shell variables; do not stamp setup-time values
# into it or PATH/FPATH can retain stale Homebrew Cellar paths after upgrades.
eval_template "$DOTS_REPO/templates/.zshenv" "$HOME/.zshenv" ''
install_symlink "$DOTS_REPO/bin/dots-sync.sh" "$HOME/.local/bin/syncdots"
install_symlink "$DOTS_REPO/bin/agent-board" "$HOME/.local/bin/agent-board"
install_symlink "$DOTS_REPO/bin/card-open" "$HOME/.local/bin/card-open"
install_symlink "$DOTS_REPO/bin/herdr-child" "$HOME/.local/bin/herdr-child"
install_symlink "$DOTS_REPO/bin/hc-link-back.py" "$HOME/.local/bin/hc-link-back"
install_symlink "$DOTS_REPO/bin/take-turn" "$HOME/.local/bin/take-turn"
# Under WSL with Docker Desktop, docker's credsStore names a Windows helper, which a shell without the
# Windows PATH (an agent's) cannot find. One link, not a /mnt/c folder on PATH: those are slow to search.
docker_helper=${DOTS_DOCKER_HELPER:-"/mnt/c/Program Files/Docker/Docker/resources/bin/docker-credential-desktop.exe"}
if [[ "$PLATFORM" == "Linux" && -x "$docker_helper" ]]; then
  install_symlink "$docker_helper" "$HOME/.local/bin/docker-credential-desktop.exe"
fi
if [[ "${MACHINE_CLASS:-}" == personal ]]; then
  install_symlink "$DOTS_REPO/bin/quota-axi" "$HOME/.local/bin/quota-axi"
fi
install_symlink "$DOTS_REPO/bin/notes-task.py" "$HOME/.local/bin/notes-task"
install_symlink "$DOTS_REPO/bin/akupdate.sh" "$HOME/.local/bin/akupdate"
install_symlink "$DOTS_REPO/bin/dots-warmup-report.sh" "$HOME/.local/bin/dots-warmup-report"
# Only $GIT_EMAIL is a setup-time variable; all other $VAR references in
# .zshrc (e.g. $HOME, $PATH, $NVM_DIR) are runtime shell variables and must
# be passed through verbatim.
eval_template "$DOTS_REPO/templates/.zshrc" "$HOME/.zshrc" '$GIT_EMAIL'

# Dots manages no bash startup file, so add the one export to the distribution's.
# Keep the same as the export in templates/.zshenv.
for bash_startup in "$HOME/.bashrc" "$HOME/.profile"; do
  grep -qsx 'export PLAYWRIGHT_SKIP_BROWSER_GC=1' "$bash_startup" ||
    printf '\nexport PLAYWRIGHT_SKIP_BROWSER_GC=1\n' >> "$bash_startup"
done

desired_shell=$(command -v zsh)
if [[ "$PLATFORM" == "Darwin" ]]; then
  current_shell=$(dscl . -read "/Users/$USER" UserShell 2>/dev/null | awk '{print $2}')
else
  current_shell=$(getent passwd "$USER" 2>/dev/null | cut -d: -f7)
  # Only if the passwd lookup gives nothing: $SHELL can lag behind a chsh until the next login.
  current_shell=${current_shell:-${SHELL:-}}
  # /bin/zsh and /usr/bin/zsh are one file on merged-/usr systems.
  if [[ "$current_shell" -ef "$desired_shell" ]]; then
    current_shell=$desired_shell
  fi
fi
if [[ "$current_shell" != "$desired_shell" ]]; then
  "${SUDO[@]}" chsh -s "$desired_shell" "$USER"
fi

export ZSH_SETUP_COMPLETE=1
