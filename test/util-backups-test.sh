#!/usr/bin/env bash

set -euo pipefail
shopt -s nullglob

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
test_root=$(mktemp -d)
trap 'rm -rf "$test_root"' EXIT

export HOME="$test_root/home"
export DOTS_REPO="$repo_root"
export DOTS_BACKUP_DIR="$test_root/backups"
export ENV_SETUP_COMPLETE=1
mkdir -p "$HOME/.agents/skills/example" "$test_root/source"
printf 'old\n' > "$HOME/.agents/skills/example/SKILL.md"
printf 'new\n' > "$test_root/source/SKILL.md"

# shellcheck source=setup/util.sh
source "$repo_root/setup/util.sh"
install_symlink "$test_root/source" "$HOME/.agents/skills/example"

[[ -L "$HOME/.agents/skills/example" ]] ||
  assertion_failed 'the old skill directory was not replaced with a symlink'
legacy_backups=("$HOME/.agents/skills/example.old."*)
[[ ${#legacy_backups[@]} -eq 0 ]] || assertion_failed 'a backup was left at the legacy path'

backup_prefix="$DOTS_BACKUP_DIR/${HOME#/}/.agents/skills/example.old."
backup_path=("$backup_prefix"*)
[[ ${#backup_path[@]} -eq 1 ]] || assertion_failed 'the backup store does not contain exactly one backup'
[[ -f "${backup_path[0]}/SKILL.md" ]] ||
  assertion_failed 'the backup store did not preserve the old skill file'

# A rewrite never goes through a symlinked destination, even once an earlier link to the same file is backed up.
printf 'mine\n' > "$test_root/mine"
printf 'managed\n' > "$test_root/template"
ln -s "$test_root/mine" "$HOME/.rc"
eval_template "$test_root/template" "$HOME/.rc" ''
rm "$HOME/.rc"
ln -s "$test_root/mine" "$HOME/.rc"
eval_template "$test_root/template" "$HOME/.rc" ''
[[ $(<"$test_root/mine") == mine ]] || assertion_failed 'a rewrite went through a symlink into its target'
[[ ! -L "$HOME/.rc" && $(<"$HOME/.rc") == managed ]] || assertion_failed 'the destination was not rendered'

# A backup that cannot be made stops the rewrite, even where the caller has turned errexit off.
printf 'keep me\n' > "$HOME/.profile-like"
printf 'not a directory\n' > "$test_root/blocked"
(
  DOTS_BACKUP_DIR="$test_root/blocked"
  eval_template "$test_root/template" "$HOME/.profile-like" ''
) >/dev/null 2>&1 || true
[[ $(<"$HOME/.profile-like") == 'keep me' ]] || assertion_failed 'a failed backup was followed by an overwrite'

# Seeding never replaces a link the operator made, even while its target is missing.
eval "$(sed -n '/^seed_pi_subagent_settings()/,/^}/p' "$repo_root/setup/llm.sh")"
mkdir -p "$HOME/.pi/agent"
ln -s "$test_root/absent" "$HOME/.pi/agent/subagents.json"
seed_pi_subagent_settings
[[ -L "$HOME/.pi/agent/subagents.json" ]] || assertion_failed 'seeding replaced a dangling settings link'

# Two backups in one second: the second takes the next name and the first is never replaced.
(
  date() { echo 260101000000; }
  for round in first second; do
    printf '%s\n' "$round" > "$HOME/.twice"
    eval_template "$test_root/template" "$HOME/.twice" ''
  done
  for round in third fourth; do
    rm -f "$HOME/.twice"
    printf '%s\n' "$round" > "$HOME/.twice"
    install_symlink "$test_root/template" "$HOME/.twice"
  done
)
for round in first second third fourth; do
  grep -qx "$round" "$DOTS_BACKUP_DIR/${HOME#/}/.twice.old."* 2>/dev/null ||
    assertion_failed "the $round backup was replaced"
done
# The names stay in the 12-digit form dots-backups.sh recognizes.
for backup in "$DOTS_BACKUP_DIR/${HOME#/}/.twice.old."*; do
  [[ ${backup##*.old.} =~ ^[0-9]{12}$ ]] || assertion_failed "unrecognized backup name: $backup"
done

printf 'util-backups-test: ok\n'
