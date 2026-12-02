#!/bin/bash
# Cloud session setup for the attached akofink repos (dots, notes, akagent-cli).
# Finds the directory holding the checkouts, then delegates to dots, which links the
# repos into ~/dev/repos, builds akagent, exposes notes-task/syncdots, enables the dots
# git hooks, turns commit signing off, fixes PATH, and wires agent skills and instruction links.
# Best effort: a failure here must not block the session from starting.
#
# This file is the canonical copy of the setup script pasted into the Claude Code cloud
# environment settings and the OpenAI cloud environment (install script) settings. Edit it here, then paste.
# OpenAI cloud captures the prepared filesystem and may start tasks from that snapshot without rerunning
# this script, so the repositories' AGENTS.md also carry a self-contained start-of-session bootstrap.
# A cached container can hold stale checkouts (an OpenAI cloud session did), and a stale dots would not
# contain the scripts below, so bring clean checkouts up to origin/main first (fast-forward only).
log_file=
if [[ "${CLAUDE_CODE_REMOTE:-}" != true && -z "${CCR_AGENT_PROXY_ENABLED:-}" && ! -d /root/.ccr ]]; then
  for log_dir in /workspace "$PWD" /home/user "${HOME:-}"; do
    [[ -d "$log_dir" ]] || continue
    candidate="$log_dir/.cloud-environment-setup.log"
    [[ ! -L "$candidate" && ( ! -e "$candidate" || -f "$candidate" ) ]] || continue
    if (umask 077; : >> "$candidate") 2>/dev/null; then
      log_file=$candidate
      break
    fi
  done
  if [[ -z "$log_file" ]]; then
    log_file=$(mktemp "${TMPDIR:-/tmp}/cloud-environment-setup.XXXXXXXX") || log_file=
  fi
  [[ -z "$log_file" ]] || printf 'Cloud environment setup log: %s\n' "$log_file"
fi

log() {
  if [[ -n "$log_file" ]]; then
    { printf '%s\n' "$*" >> "$log_file"; } 2>/dev/null || :
  fi
}

run_setup() {
  if [[ -z "$log_file" ]]; then
    bash "$1/dots/bin/cloud-session-setup.sh" --llm "$1"
    return
  fi

  # Setup output can contain arbitrary data. Keep it in the provider console,
  # and persist only exact, known-safe diagnostics in the workspace log.
  bash "$1/dots/bin/cloud-session-setup.sh" --llm "$1" 2>&1 |
    tee /dev/stderr |
    awk '
      /^(HOME is not writable: using scratch mode|cloud-link-repos failed|llm setup failed)$/ ||
      /^cloud-scratch-setup: (akagent build failed|could not install Go; akagent not built)$/ ||
      /^(dots|notes|akagent-cli): (dirty; not updated|fetch failed; not updated|has commits not on origin\/main; not updated|fast-forwarded to [0-9a-f]+)$/
    ' |
    tail -n 10 |
    while IFS= read -r line; do log "setup output: $line"; done
  return "${PIPESTATUS[0]}"
}

log "setup started at $(date -u '+%Y-%m-%dT%H:%M:%SZ')"
log "user=$(id -un) HOME=${HOME:-} PWD=$PWD"
found_root=
for root in "$PWD" /workspace /home/user; do
  if [[ -d "$root/dots/.git" || -f "$root/dots/.git" ]]; then
    log "checking repositories in $root"
    for repo in dots notes akagent-cli; do
      if [[ ! -e "$root/$repo/.git" ]]; then
        log "$repo: checkout missing"
      elif [[ -n "$(git -C "$root/$repo" status --porcelain)" ]]; then
        log "$repo: skipped dirty checkout"
      elif ! git -C "$root/$repo" fetch -q origin main 2>/dev/null; then
        log "$repo: fetch failed"
      elif ! git -C "$root/$repo" merge-base --is-ancestor HEAD origin/main; then
        log "$repo: origin/main is not a fast-forward"
      elif git -C "$root/$repo" merge -q --ff-only origin/main; then
        log "$repo: fast-forward check and merge succeeded"
      else
        log "$repo: merge failed"
      fi
    done
  fi
  if [[ -f "$root/dots/bin/cloud-session-setup.sh" ]]; then
    found_root=$root
    log "setup root=$root"
    setup_status=0
    run_setup "$root" || setup_status=$?
    log "cloud-session-setup exit=$setup_status"
    [[ "$setup_status" == 0 ]] || echo "cloud-session-setup failed"
    break
  fi
done
[[ -n "$found_root" ]] || log "no setup root found"
true
