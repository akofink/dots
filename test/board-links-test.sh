#!/usr/bin/env bash
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo/test/assert.sh"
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
for command in agent-board card-open take-turn; do
  [[ $(readlink "$tmp/home/.local/bin/$command") == "$repo/bin/$command" ]] || assertion_failed "$command link target"
  [[ -x "$tmp/home/.local/bin/$command" ]] || assertion_failed "$command is not executable"
done
[[ $(readlink "$tmp/home/.local/bin/quota-axi") == "$repo/bin/quota-axi" ]] || assertion_failed 'quota-axi link target'
[[ $(readlink "$tmp/home/.local/bin/unrelated") == "$tmp/other" ]] || assertion_failed 'unrelated link changed'
rm "$tmp/home/.local/bin/agent-board" "$tmp/home/.local/bin/card-open"
ln -s "$tmp/other" "$tmp/home/.local/bin/agent-board"
if run_links >"$tmp/out" 2>&1; then
  assertion_failed 'a conflicting link must fail the pass'
fi
[[ $(readlink "$tmp/home/.local/bin/agent-board") == "$tmp/other" ]] || assertion_failed 'conflicting link changed'
[[ $(readlink "$tmp/home/.local/bin/card-open") == "$repo/bin/card-open" ]] || assertion_failed 'collision stopped the remaining links'
if env -i HOME="$tmp/home" PATH=/usr/bin:/bin DOTS_REPO="$repo" NOTES_REPO="$tmp/notes" \
  ENV_SETUP_COMPLETE=1 MACHINE_CLASS=personal LLM_LINK_ONLY=1 /bin/bash -c 'source "$DOTS_REPO/setup/llm.sh"' >"$tmp/sourced.out" 2>&1; then
  assertion_failed 'a sourced link pass must report a collision'
fi
mkdir -p "$tmp/warm-home"
env -i HOME="$tmp/warm-home" PATH="$PATH" DOTS_REPO="$repo" NOTES_REPO="$tmp/notes" \
  ENV_SETUP_COMPLETE=1 MACHINE_CLASS=personal LLM_LINK_ONLY=1 /bin/bash -c 'source "$DOTS_REPO/setup/llm.sh"' >"$tmp/warm.out" 2>&1 || assertion_failed 'sourced link pass failed'
[[ -f "$tmp/warm-home/.pi/agent/extensions/hide-cost-footer.ts" ]] || assertion_failed 'sourced setup did not render the Pi footer'
mkdir -p "$tmp/work-home"
env -i HOME="$tmp/work-home" PATH=/usr/bin:/bin DOTS_REPO="$repo" NOTES_REPO="$tmp/notes" \
  ENV_SETUP_COMPLETE=1 MACHINE_CLASS=work LLM_LINK_ONLY=1 /bin/bash "$repo/setup/llm.sh" >"$tmp/work.out" 2>&1 || assertion_failed 'work link pass failed'
[[ ! -e "$tmp/work-home/.local/bin/quota-axi" && ! -L "$tmp/work-home/.local/bin/quota-axi" ]] || assertion_failed 'a work machine got quota-axi'
