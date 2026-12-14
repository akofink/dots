#!/usr/bin/env bash
set -euo pipefail

# Approved board-link scope: the non-installing pass supplies both commands.
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/home/.local/bin" "$tmp/notes/agents"
printf 'unrelated\n' > "$tmp/other"
ln -s "$tmp/other" "$tmp/home/.local/bin/unrelated"
run_links() {
  env -i HOME="$tmp/home" PATH=/usr/bin:/bin DOTS_REPO="$repo" NOTES_REPO="$tmp/notes" \
    ENV_SETUP_COMPLETE=1 MACHINE_CLASS=personal LLM_LINK_ONLY=1 /bin/bash "$repo/setup/llm.sh"
}
run_links >/dev/null
run_links >/dev/null
for command in agent-board card-open; do
  [[ $(readlink "$tmp/home/.local/bin/$command") == "$repo/bin/$command" ]]
  [[ -x "$tmp/home/.local/bin/$command" ]]
done
[[ $(readlink "$tmp/home/.local/bin/unrelated") == "$tmp/other" ]]
rm "$tmp/home/.local/bin/card-open"
ln -s "$tmp/other" "$tmp/home/.local/bin/card-open"
if run_links >"$tmp/out" 2>&1; then
  echo 'Expected a conflict to fail the link pass' >&2
  exit 1
fi
[[ $(readlink "$tmp/home/.local/bin/card-open") == "$tmp/other" ]]
