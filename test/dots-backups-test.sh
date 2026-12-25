#!/usr/bin/env bash

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
script="$repo_root/bin/dots-backups.sh"

tmp_root=$(mktemp -d)
tmp_root=$(cd -- "$tmp_root" && pwd -P)
cleanup() {
  rm -rf "$tmp_root"
}
trap cleanup EXIT

fail() {
  printf 'FAIL: %s\n' "$*" >&2
  exit 1
}

assert_exists() {
  [[ -e "$1" || -L "$1" ]] || fail "expected $1 to exist"
}

assert_missing() {
  [[ ! -e "$1" && ! -L "$1" ]] || fail "expected $1 to be removed"
}

home_one="$tmp_root/home-one"
backup_root="$tmp_root/dots/.backups"
# Glow's config lives in a platform-specific directory (see setup/glow.sh).
case "$(uname -s)" in
  Darwin) config_scope=Library; glow_dir=Library/Preferences/glow ;;
  *) config_scope=.config; glow_dir=.config/glow ;;
esac
mkdir -p "$tmp_root/dots" "$home_one/.config" "$home_one/$glow_dir" "$home_one/.agents" "$home_one/.pi/agent"
printf 'current\n' > "$home_one/.zshrc"
printf 'config\n' > "$home_one/$glow_dir/glow.yml"
printf 'agents\n' > "$home_one/.agents/AGENTS.md"
printf 'pi agents\n' > "$home_one/.pi/agent/AGENTS.md"
# Keep recognizing backups made by older dots versions that lived beside the destination.
printf 'current\n' > "$home_one/.zshrc.old.240103000000"
printf 'private\n' > "$home_one/private.old.240101000000"
printf 'private\n' > "$home_one/$config_scope/private.old.240101000000"

write_backup() {
  local destination=$1
  local timestamp=$2
  local contents=$3
  local backup="$backup_root/${destination#/}.old.$timestamp"
  mkdir -p "$(dirname -- "$backup")"
  printf '%s\n' "$contents" > "$backup"
}

write_backup "$home_one/.zshrc" 240101000000 current
write_backup "$home_one/.zshrc" 240102000000 current
write_backup "$home_one/$glow_dir/glow.yml" 240101000000 config
write_backup "$home_one/$glow_dir/glow.yml" 240102000000 config
write_backup "$home_one/.agents/AGENTS.md" 240101000000 agents
write_backup "$home_one/.agents/AGENTS.md" 240102000000 agents
write_backup "$home_one/.pi/agent/AGENTS.md" 240101000000 'pi agents'
write_backup "$home_one/.pi/agent/AGENTS.md" 240102000000 'pi agents'

audit_output=$(HOME="$home_one" DOTS_REPO="$tmp_root/dots" "$script" --root "$home_one")
[[ "$audit_output" == *"WOULD DELETE $backup_root/${home_one#/}/.zshrc.old.240101000000"* ]] || fail "audit did not report older redundant backup"
[[ "$audit_output" == *"WOULD DELETE $backup_root/${home_one#/}/.pi/agent/AGENTS.md.old.240101000000"* ]] || fail "audit did not report current Pi guidance backup"
[[ "$audit_output" == *"KEEP newest: $home_one/.zshrc.old.240103000000"* ]] || fail "audit did not preserve newest legacy backup"
[[ "$audit_output" != *"private.old"* ]] || fail "audit reported an unrelated backup"

config_output=$(HOME="$home_one" DOTS_REPO="$tmp_root/dots" "$script" --root "$home_one/$config_scope")
[[ "$config_output" == *"WOULD DELETE $backup_root/${home_one#/}/$glow_dir/glow.yml.old.240101000000"* ]] || fail "scoped glow config audit did not report known backup"
[[ "$config_output" != *".zshrc.old"* ]] || fail "scoped glow config audit reported top-level backup"
[[ "$config_output" != *"private.old"* ]] || fail "scoped glow config audit reported unrelated backup"

agents_output=$(HOME="$home_one" DOTS_REPO="$tmp_root/dots" "$script" --root "$home_one/.agents")
[[ "$agents_output" == *"WOULD DELETE $backup_root/${home_one#/}/.agents/AGENTS.md.old.240101000000"* ]] || fail "scoped .agents audit did not report known backup"
[[ "$agents_output" != *".zshrc.old"* ]] || fail "scoped .agents audit reported top-level backup"

home_two="$tmp_root/home-two"
mkdir -p "$home_two"
printf 'current\n' > "$home_two/.zshrc"
mkdir -p "$tmp_root/backups-two/$home_two"
printf 'current\n' > "$tmp_root/backups-two/$home_two/.zshrc.old.240102000000"
HOME="$home_two" DOTS_BACKUP_DIR="$tmp_root/backups-two" "$script" --root "$home_two" --prune --delete-newest >/dev/null
assert_missing "$tmp_root/backups-two/$home_two/.zshrc.old.240102000000"
assert_exists "$home_two/.zshrc"

home_three="$tmp_root/home-three"
mkdir -p "$home_three"
mkdir -p "$tmp_root/backups-three/$home_three"
printf 'unique\n' > "$tmp_root/backups-three/$home_three/.zshrc.old.240102000000"
printf 'private\n' > "$home_three/private.old.240102000000"
HOME="$home_three" DOTS_BACKUP_DIR="$tmp_root/backups-three" "$script" --root "$home_three" --prune --all >/dev/null
assert_missing "$tmp_root/backups-three/$home_three/.zshrc.old.240102000000"
assert_exists "$home_three/private.old.240102000000"

# A newer backup that is only a link preserves nothing: the older file stays.
home_four="$tmp_root/home-four"
backups_four="$tmp_root/backups-four/$home_four"
mkdir -p "$home_four" "$backups_four"
printf 'different\n' > "$home_four/.zshrc"
printf 'only copy\n' > "$backups_four/.zshrc.old.240101000000"
printf 'only copy\n' > "$home_four/elsewhere"
ln -s "$home_four/elsewhere" "$backups_four/.zshrc.old.240102000000"
HOME="$home_four" DOTS_BACKUP_DIR="$tmp_root/backups-four" "$script" --root "$home_four" --prune >/dev/null
assert_exists "$backups_four/.zshrc.old.240101000000"

# A newer backup directory holding only links preserves nothing either.
home_five="$tmp_root/home-five"
backups_five="$tmp_root/backups-five/$home_five"
older="$backups_five/.zshrc.old.240101000000"
mkdir -p "$home_five" "$older" "$backups_five/.zshrc.old.240102000000"
printf 'current\n' > "$home_five/.zshrc"
printf 'only copy\n' > "$older/file"
printf 'only copy\n' > "$home_five/elsewhere"
ln -s "$home_five/elsewhere" "$backups_five/.zshrc.old.240102000000/file"
HOME="$home_five" DOTS_BACKUP_DIR="$tmp_root/backups-five" "$script" --root "$home_five" --prune >/dev/null
assert_exists "$older/file"

printf 'dots-backups-test: ok\n'
