[ -f "$HOME/.cargo/env" ] && . "$HOME/.cargo/env"

# Keep machine role outside synchronized dotfiles so personal machines are not
# classified as work when they use the same templates.
# Export MACHINE_CLASS for ordinary zsh, tmux panes, and agent shells, not only
# during a dots setup run.
machine_env_file="${DOTS_MACHINE_ENV_FILE:-$HOME/.config/dots/machine.env}"
if [[ -r "$machine_env_file" ]]; then
  source "$machine_env_file"
fi
unset machine_env_file
if [[ -z "${MACHINE_CLASS:-}" ]]; then
  if [[ -d /usr/local/jamf || -x /usr/local/bin/jamf ]]; then
    MACHINE_CLASS=work
  else
    MACHINE_CLASS=personal
  fi
fi
export MACHINE_CLASS

# Discard versioned Homebrew zsh function paths inherited from old shells. Brew
# cleanup removes those Cellar directories during zsh upgrades, which breaks
# autoloaded functions such as compinit, add-zsh-hook, and colors.
if [ -d /opt/homebrew/opt/zsh/share/zsh/functions ]; then
  fpath=(${fpath:#/opt/homebrew/Cellar/zsh/*/share/zsh/functions})
  fpath+=(/opt/homebrew/opt/zsh/share/zsh/functions)
fi

# In an agent's shell an unmatched glob reaches the command as written. By default zsh skips the
# command, and a later `;` or pipe still reports success. Interactive shells and scripts keep that.
if [[ ! -o interactive && -n "${ZSH_EXECUTION_STRING:-}" && -n "${CLAUDECODE:-}${CODEX_THREAD_ID:-}" ]]; then
  unsetopt nomatch
fi

export EDITOR=vim

# Playwright's install and uninstall otherwise delete cached browsers that other checkouts still use.
export PLAYWRIGHT_SKIP_BROWSER_GC=1

export PATH="$HOME/.local/bin:$PATH"

export GOPATH=$HOME/go
export PATH="$GOPATH/bin:$PATH"

# goenv shims for non-interactive shells (SSH, agents); .zshrc runs `goenv init`.
export GOENV_ROOT="$HOME/.goenv"
if [[ -d $GOENV_ROOT ]]; then
  export GOENV_PATH_ORDER=front
  export PATH="$GOENV_ROOT/shims:$GOENV_ROOT/bin:$PATH"
fi

export PYENV_ROOT="$HOME/.pyenv"
[[ -d $PYENV_ROOT/bin ]] && export PATH="$PYENV_ROOT/bin:$PATH"

# Default nvm Node bin for non-interactive shells (SSH, tmux).
# Do not source nvm.sh here; it is too heavy for every zsh invocation.
export NVM_DIR="$HOME/.nvm"
if [[ -d "$NVM_DIR/versions/node" ]]; then
  nvm_alias_name=default
  nvm_alias_target=
  while [[ -r "$NVM_DIR/alias/$nvm_alias_name" ]]; do
    nvm_alias_target=${$(<"$NVM_DIR/alias/$nvm_alias_name")%%$'\n'*}
    nvm_alias_target=${nvm_alias_target%%[[:space:]]#}
    [[ -z "$nvm_alias_target" || "$nvm_alias_target" == "$nvm_alias_name" ]] && break
    nvm_alias_name=$nvm_alias_target
  done
  if [[ -d "$NVM_DIR/versions/node/$nvm_alias_name/bin" ]]; then
    export PATH="$NVM_DIR/versions/node/$nvm_alias_name/bin:$PATH"
  else
    nvm_node_versions=("$NVM_DIR"/versions/node/v<->.<->.<->(N/:t))
    if (( ${#nvm_node_versions[@]} > 0 )); then
      nvm_default_node=$(printf '%s\n' "${nvm_node_versions[@]#v}" | sort -t. -k1,1n -k2,2n -k3,3n | tail -n 1)
      if [[ -n "$nvm_default_node" ]]; then
        export PATH="$NVM_DIR/versions/node/v$nvm_default_node/bin:$PATH"
      fi
    fi
    unset nvm_node_versions nvm_default_node
  fi
  unset nvm_alias_name nvm_alias_target
fi

# Keep dots-managed commands ahead of NVM bins, which may contain stale CLIs.
typeset -U path
path=("$HOME/.local/bin" $path)

# Ubuntu runs compinit from /etc/zsh/zshrc before ~/.zshrc unless this is set.
# Only disable the global invocation under WSL, where Docker Desktop can
# leave a broken vendor completion symlink behind.
if [ -n "$WSL_DISTRO_NAME" ]; then
  skip_global_compinit=1
fi
