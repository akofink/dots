# Path to your oh-my-zsh configuration.
ZSH=$HOME/.oh-my-zsh

# Set name of the theme to load.
# Look in ~/.oh-my-zsh/themes/
# Optionally, if you set this to "random", it'll load a random theme each
# time that oh-my-zsh is loaded.
ZSH_THEME="akofink"

# Enable auto-updating of oh-my-zsh
zstyle ':omz:update' mode auto

# Example aliases
alias l='ls -la'
alias mux=tmuxinator
alias s='source ~/.zshrc'
alias gpullr='git pull --rebase'
alias gpush='git push'
alias :e="vim"
alias v='vim'
alias g='git'
alias dots='cd ~/dev/repos/dots'

# Sync in the background at most once every six hours so shell startup never waits on Git or the network.
# Only with this account's own state folder: a probe or test shell that redirects XDG_STATE_HOME has no
# stamp, locks or task records there, and its sync would prune worktrees that live tasks own.
zmodload zsh/datetime 2>/dev/null
dots_sync_state="${XDG_STATE_HOME:-$HOME/.local/state}/dots-sync"
dots_sync_stamp="$dots_sync_state/last-attempt"
if [[ "$dots_sync_state" == "$HOME/.local/state/dots-sync" && -x "$HOME/dev/repos/dots/bin/dots-sync.sh" ]] && { [[ ! -f "$dots_sync_stamp" ]] || (( EPOCHSECONDS - $(<"$dots_sync_stamp") >= 21600 )); }; then
  if mkdir -p "$dots_sync_state" 2>/dev/null; then
    "$HOME/dev/repos/dots/bin/dots-sync.sh" --quiet </dev/null >>"$dots_sync_state/sync.log" 2>&1 &!
  fi
fi
unset dots_sync_state dots_sync_stamp

# Report deferred or failed background warmup once; routine success stays quiet.
[[ -x "$HOME/.local/bin/dots-warmup-report" ]] && "$HOME/.local/bin/dots-warmup-report"

plugins=(gem git rails ruby zsh-autosuggestions)

# rbenv completions need to be on fpath before compinit runs
if [ -d "$HOME/.rbenv/completions" ]; then
  fpath=("$HOME/.rbenv/completions" $fpath)
fi

# Docker Desktop on WSL can leave a broken _docker symlink in the system
# vendor completions directory, which makes compinit error during startup.
if [ -n "$WSL_DISTRO_NAME" ] && [ -L /usr/share/zsh/vendor-completions/_docker ] && [ ! -e /usr/share/zsh/vendor-completions/_docker ]; then
  fpath=(${fpath:#/usr/share/zsh/vendor-completions})
fi

# Tmux Options
export ZSH_TMUX_AUTOCONNECT=false
export ZSH_TMUX_AUTOQUIT=false

if [ -f $ZSH/oh-my-zsh.sh ]; then source $ZSH/oh-my-zsh.sh; fi
if [ -f ~/.secrets ]; then source ~/.secrets; fi # Secret key environment variables
if [ -f ~/.env ]; then source ~/.env; fi # Other environment variables

# AWS CLI ships a bash-compatible completer.
if command -v aws_completer >/dev/null 2>&1; then
  if (( ! $+functions[compdef] )); then
    autoload -Uz compinit && compinit
  fi
  autoload -Uz bashcompinit && bashcompinit
  complete -C "$(command -v aws_completer)" aws
fi

# Keep curses pinentry attached to the current terminal, especially inside tmux.
if GPG_TTY=$(tty 2>/dev/null); then
  export GPG_TTY
  if command -v gpg-connect-agent >/dev/null; then
    gpg-connect-agent updatestartuptty /bye >/dev/null 2>&1
  fi
fi

# Rubygems user binary path setup
if command -v ruby >/dev/null 2>&1 && command -v gem >/dev/null 2>&1; then
    PATH="$(ruby -r rubygems -e 'puts Gem.user_dir')/bin:$PATH"
fi

# Customize to your needs...
export PATH=$HOME/.local/bin:$HOME/bin:/usr/local/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:/opt/X11/bin:/usr/local/git/bin:$PATH
# Atlas CLI env setup
if [ -d /opt/atlassian/bin ]; then
  export PATH=$PATH:/opt/atlassian/bin
fi

# Homebrew env setup
if [ -d /opt/homebrew ]; then
  eval "$(/opt/homebrew/bin/brew shellenv)"
fi

# Homebrew prepends its bin directory. Keep tools built by dots ahead of it.
export PATH="$HOME/.local/bin:$PATH"

# Keep the memorable HTTPie command names while preferring xh when available.
# Without xh, the aliases invoke HTTPie's native binaries without recursion.
if command -v xh >/dev/null 2>&1; then
  alias http='xh'
else
  alias http='command http'
fi
if command -v xhs >/dev/null 2>&1; then
  alias https='xhs'
else
  alias https='command https'
fi

# nvm lazy wrappers. Default Node bin PATH lives in .zshenv for non-interactive shells.
if [ -d ~/.nvm ]; then
  export NVM_DIR="$HOME/.nvm"

  load_nvm() {
    unset -f nvm node npm npx 2>/dev/null
    [ -s "$NVM_DIR/nvm.sh" ] && \. "$NVM_DIR/nvm.sh" --no-use
    [ -s "$NVM_DIR/bash_completion" ] && \. "$NVM_DIR/bash_completion"
    if [ -z "${NVM_LAZY_LOADED-}" ]; then
      typeset -g NVM_LAZY_LOADED=1
      typeset -f nvm_auto >/dev/null 2>&1 && nvm_auto use >/dev/null 2>&1
    fi
  }
  nvm() { load_nvm; nvm "$@"; }
  node() { load_nvm; node "$@"; }
  npm() { load_nvm; npm "$@"; }
  npx() { load_nvm; npx "$@"; }
fi

# Agents typed by hand run in agents.slice, whose CPU setup/agent-cap.sh caps. In any other shell, or
# when something is missing or fails, the program starts unchanged. Nothing is defined for `zsh -c`
# and `-ic`: there `exec claude` (a dispatched launch) must replace the shell with the program, and a
# function would start it as a child.
if [[ -z ${ZSH_EXECUTION_STRING-} ]]; then
  dots_agent_launch() {
    emulate -L zsh
    local program=$1 real cgroup unit
    local -a options
    shift
    if [[ -o interactive && -f ${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/agents.slice ]]; then
      { cgroup=$(<${DOTS_PROC_CGROUP:-/proc/self/cgroup}) } 2>/dev/null
      real=$(whence -p $program)
      if [[ -n $real && $cgroup != */agents.slice/* && $cgroup != */agents.slice ]]; then
        options=(--user --scope --quiet --collect --slice=agents.slice)
        # systemd 254 and later: leave `$` in arguments alone, and do not stop the whole scope, agent
        # included, at one out-of-memory kill. Older ones do neither and reject at least the first.
        [[ $(command systemd-run --help 2>/dev/null) == *--expand-environment* ]] &&
          options+=(--expand-environment=no -p OOMPolicy=continue)
        # hc's host shutdown marker must stop before the programs in its terminals do.
        for unit in ${(f)"$(command timeout 5 systemctl --user list-units 'hc-shutdown-*' --plain --no-legend 2>/dev/null)"}; do
          options+=(-p Before=${${=unit}[1]})
        done
        # Try the scope first: this also fails when the user manager does not answer.
        if command timeout 10 systemd-run $options -- true </dev/null >/dev/null 2>&1; then
          command systemd-run $options -- $real "$@"
          return
        fi
      fi
    fi
    command $program "$@"
  }
  function claude { dots_agent_launch claude "$@"; }
  function codex {
    # Under WSL, codex comes with the default Node, which nvm puts on PATH when first asked.
    [[ -n $WSL_DISTRO_NAME && -z ${NVM_LAZY_LOADED-} ]] && (( $+functions[load_nvm] )) && load_nvm
    dots_agent_launch codex "$@"
  }
elif [[ -n $WSL_DISTRO_NAME ]] && (( $+functions[load_nvm] )); then
  function codex { [[ -z ${NVM_LAZY_LOADED-} ]] && load_nvm; command codex "$@"; }
fi

# rbenv
if [ -d ~/.rbenv ]; then
  export PATH="$HOME/.rbenv/bin:$PATH"

  eval "$(~/.rbenv/bin/rbenv init - zsh)"
fi

rbenv_update() {
  git -C "$HOME/.rbenv" pull --ff-only
  git -C "$HOME/.rbenv/plugins/ruby-build" pull --ff-only
}

# pyenv
if [ -d ~/.pyenv ]; then
  eval "$(pyenv init -)"
fi

# goenv
# .zshenv puts goenv on PATH; the PATH reset above pushes its shims behind system bins.
if [ -d "$GOENV_ROOT" ]; then
  eval "$(goenv init -)"
  # goenv does not reposition an existing shim entry, even when front is requested.
  export PATH="$GOENV_ROOT/shims:$PATH"
fi

if [ -d "$HOME/.sdkman" ]; then
  export SDKMAN_DIR="$HOME/.sdkman"
  [[ -s "$HOME/.sdkman/bin/sdkman-init.sh" ]] && source "$HOME/.sdkman/bin/sdkman-init.sh"
fi

# grok
if [ -d "$HOME/.grok/bin" ]; then
  export PATH="$HOME/.grok/bin:$PATH"
fi

# Local source build of rovodev (patched to keep claude-opus selections).
# Only activated on machines with the acra-python repo checked out (work).
if [ -d "$HOME/dev/repos/atlassian/acra-python" ]; then
  rovodev() {
    local repo="$HOME/dev/repos/atlassian/acra-python"
    local stamp="$repo/.git/.rovodev-last-pull"
    if [[ ! -f "$stamp" || $(( $(date +%s) - $(stat -f %m "$stamp") )) -ge 43200 ]]; then
      (cd "$repo" && git pull --rebase --autostash && uv sync) && touch "$stamp"
    fi
    AUTH_METHOD=oauth uv run --project "$repo" rovodev "$@"
  }
fi
