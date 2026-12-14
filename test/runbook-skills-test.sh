#!/usr/bin/env bash
set -euo pipefail

# SCR-48: machine selection and local switches must govern the links setup and verification see.
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
home="$tmp/home" notes="$tmp/notes"
mkdir -p "$home" "$notes/agents/skills" "$notes/agents/guidance"
printf 'personal\n' > "$notes/agents/global-personal.md"
printf 'work\n' > "$notes/agents/global-work.md"
printf '# Standing directions\n\n## d-all123\n\n- scope: everywhere\n- text: Verify changes before delivery.\n' > "$notes/agents/directions.md"
for skill in akagent work-identity pr-review; do
  mkdir -p "$notes/agents/skills/$skill"
  printf '# %s\n' "$skill" > "$notes/agents/skills/$skill/SKILL.md"
done
printf '%s\n' '{"id":"akagent","name":"akagent","when":"using akagent","machines":["personal","work","agent"],"audience":"any","starts_off":false,"worker_sections":[]}' > "$notes/agents/skills/akagent/runbook.json"
printf '%s\n' '{"id":"work-identity","name":"work-identity","when":"working on company projects","machines":["work"],"audience":"any","starts_off":false,"worker_sections":[]}' > "$notes/agents/skills/work-identity/runbook.json"
printf '%s\n' '{"id":"pr-review","name":"pr-review","when":"reviewing a pull request","machines":["personal","work"],"audience":"any","starts_off":true,"worker_sections":[]}' > "$notes/agents/skills/pr-review/runbook.json"
run() {
  env HOME="$home" DOTS_REPO="$repo" NOTES_REPO="$notes" ENV_SETUP_COMPLETE=1 \
    MACHINE_CLASS="$1" LLM_LINK_ONLY=1 bash "$repo/setup/llm.sh" >/dev/null
}
verify() {
  env HOME="$home" DOTS_REPO="$repo" NOTES_REPO="$notes" ENV_SETUP_COMPLETE=1 \
    MACHINE_CLASS="$1" bash "$repo/bin/verify-llm-skills.sh" >/dev/null
}
run personal
verify personal
test -L "$home/.agents/skills/akagent"
test ! -L "$home/.agents/skills/work-identity"
test ! -L "$home/.agents/skills/pr-review"
mkdir -p "$home/.config/dots"
printf 'akagent=off\npr-review=on\nwork-identity=on\n' > "$home/.config/dots/runbooks.env"
if verify personal 2>/dev/null; then echo 'verification missed stale links' >&2; exit 1; fi
run personal
verify personal
test ! -L "$home/.agents/skills/akagent"
test -L "$home/.agents/skills/pr-review"
test ! -L "$home/.agents/skills/work-identity"
run work
verify work
test -L "$home/.rovodev/skills/work-identity"
test -L "$home/.rovodev/skills/pr-review"
test ! -L "$home/.rovodev/skills/akagent"
printf 'akagent=maybe\n' > "$home/.config/dots/runbooks.env"
if run work 2>/dev/null; then echo 'invalid override accepted' >&2; exit 1; fi
test -L "$home/.rovodev/skills/pr-review"
echo 'runbook selection, overrides, convergence and verification passed'
