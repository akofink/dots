#!/usr/bin/env bash
# The operator-attention Herdr mod: parsing, ranking, alerts and the exact commands (asks.js, under
# Node), its install and layout nodes, and the setup switch. Nothing reaches a real app or akagent.
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/home" "$tmp/fake" "$tmp/run"

cp "$repo/herdr/mods/operator-attention/asks.js" "$tmp/run/"
printf '{"type":"module"}\n' > "$tmp/run/package.json"
cat > "$tmp/run/test.js" <<'JS'
import assert from "node:assert/strict";
import * as a from "./asks.js";

const now = Date.parse("2026-01-01T01:00:00Z");
const ok = (body) => ({ code: 0, stdout: JSON.stringify(body), stderr: "" });
const row = (id, extra) => ({ id, type: "confirm", kind: "decision", title: id, age: "5m", from: "workflow:v1:abc", from_name: "agent", blocking: false, ...extra });

const list = a.parseList(ok({ asks: [
  row("new", { choices: [{ key: "y", label: "Yes, merge, then stop" }], options: "y=Yes, merge, then stop", created_at: "2026-01-01T00:00:00Z", blocking: true, kind: "approval", artifact: "/c/card.md", revision: 2 }),
  row("old", { options: "y=yes,n=no" }),
  row("note", { type: "ack", kind: "fyi" }),
] }), now);
const [fresh, old, note] = list.asks;
assert.deepEqual(fresh.choices, [{ key: "y", label: "Yes, merge, then stop" }]);
assert.equal(fresh.createdAt, Date.parse("2026-01-01T00:00:00Z"));
assert.equal(old.choices, null, "joined options are never split");
assert.equal(old.createdAt, now - 300_000);
assert.ok(a.answerable(fresh) && !a.answerable(old), "no choices means Open inbox");
assert.ok(!a.answerable({ ...fresh, type: "multi" }) && !a.answerable({ ...fresh, malformed: true }));
assert.ok(a.needsCard(fresh) && !a.needsCard({ ...fresh, blocking: false }) && !a.needsCard({ ...fresh, artifact: "/c/x.png" }));

// Exact commands, with dispatched-agent variables stripped and the revision on screen.
assert.deepEqual(a.answerCommand(fresh, "y"), ["env", ["-u", "AKAGENT_TASK_ID", "-u", "AKAGENT_EXECUTION_ID", "-u", "AGENT_INBOX_MODE",
  "akagent", "operator", "answer", "new", "--choice", "y", "--expected-revision", "2", "--format", "json"]]);
assert.deepEqual(a.answerCommand(old, "y")[1].slice(-4), ["--expected-revision", "0", "--format", "json"]);
assert.deepEqual(a.dismissCommand(fresh)[1].slice(-6), ["dismiss", "new", "--expected-revision", "2", "--format", "json"]);
assert.deepEqual(a.readCommand(note)[1].slice(-5), ["ack-fyi", "--expected-revision", "note=0", "--format", "json"]);

// Refusals, the kill switch and an unreachable machine.
const off = a.parseList({ code: 1, stdout: 'error:\n  category: disabled\n  message: "off"\n', stderr: "" }, now);
assert.ok(off.disabled && !off.error);
assert.equal(a.errorText({ code: 1, stdout: 'error:\n  category: x\n  message: "Not answered: \\"it\\" changed"\n' }), 'Not answered: "it" changed');
assert.equal(a.errorText({ code: 1, stdout: '{"error":{"message":"stale revision"}}' }), "stale revision");
const down = a.parseList({ code: -1, stdout: "", stderr: "machine unreachable" }, now);
assert.equal(down.error, "machine unreachable");

// Merging machines, ranking, matching asks to terminals, leaving helpers out of Finished.
const terminals = [
  { address: "t1", state: "live", labels: { "dispatch.launch": "abc" }, argv: ["sh", "AKAGENT_TASK_ID=task-1 x"], report: { msg: "which?" } },
  { address: "t2", state: "live", parent: "t1", labels: {} },
  { address: "t4", state: "live", parent: "t1", status: "blocked", name: "helper-4", report: { msg: "allow?" }, labels: {} },
  { address: "pc/t1", state: "live", labels: { "needs.question": "ship it?" } },
];
const agents = [
  { address: "t1", pane: "p1", status: "blocked", space_name: "s", tab_name: "1", title: "one" },
  { address: "t2", pane: "p2", status: "done", space_name: "s", tab_name: "1", title: "helper" },
  { address: "t3", pane: "p3", status: "done", space_name: "s", tab_name: "1", title: "three" },
];
const view = a.buildView([
  { machine: null, asks: list.asks, unread: 2, stalled: [{ task_id: "task-1", kind: "agent_not_running" }] },
  { machine: "pc", asks: [], error: "Unreachable" },
  { machine: "pd", asks: [{ ...old, id: "remote", blocking: true, rank: 0 }] },
], agents, terminals);
assert.deepEqual(view.decisions.map((d) => [d.id, d.machine]), [["new", null], ["remote", "pd"], ["old", null]], "blocking first, then rank, then oldest");
assert.equal(view.decisions.find((d) => d.id === "new").terminal, "t1");
assert.equal(view.decisions.find((d) => d.id === "remote").terminal, null, "a label only matches on the same machine");
assert.deepEqual(view.finished.map((f) => f.terminal), ["t3"]);
assert.equal(view.blocked[0].message, "which?");
assert.equal(view.stalled[0].terminal, "t1");
assert.deepEqual(view.questions, [{ terminal: "pc/t1", name: "pc/t1", text: "ship it?" }]);
assert.deepEqual(view.blocked.map((b) => [b.terminal, b.message]), [["t1", "which?"], ["t4", "allow?"]]);
assert.equal(view.urgent, 4);
assert.deepEqual(view.problems, [{ machine: "pc", text: "Unreachable" }]);
assert.equal(view.notes.length, 1);
assert.ok(a.buildView([{ machine: null, asks: [], disabled: true }], [], []).problems[0].off);

// One alert per ask and revision.
const first = a.chooseAlerts([], view.decisions);
assert.equal(first.fresh.length, 2);
assert.equal(a.chooseAlerts(first.next, view.decisions).fresh.length, 0);
const revised = view.decisions.map((d) => (d.id === "new" ? { ...d, revision: 3 } : d));
assert.deepEqual(a.chooseAlerts(first.next, revised).fresh.map((d) => d.id), ["new"]);
assert.equal(a.ageText(90_000), "1m");
JS
node "$tmp/run/test.js"

# The mod is complete: every relative import is a file the installer copies.
app=$tmp/app
mkdir -p "$app/layouts"
HERDR_APP_HOME="$app" "$repo/herdr/install-mod.sh" operator-attention >/dev/null
for file in mod.json main.js asks.js; do
  cmp -s "$repo/herdr/mods/operator-attention/$file" "$app/mods/operator-attention/$file" || assertion_failed "$file not installed"
done
node --check "$app/mods/operator-attention/main.js" 2>/dev/null ||
  node --input-type=module --check < "$app/mods/operator-attention/main.js" || assertion_failed 'main.js does not parse'

cat > "$tmp/fake/herdr-app" <<'FAKE'
#!/usr/bin/env bash
[[ "$1" == status && -e "$FAKE_APP/.shown" ]] || exit 1
printf '{"layout":"%s"}\n' "$(<"$FAKE_APP/.shown")"
FAKE
chmod +x "$tmp/fake/herdr-app"
layout() { PATH="$tmp/fake:$PATH" FAKE_APP="$app" python3 "$repo/herdr/ensure-layout.py" "$app" "$@"; }

original='{"id":"root","cloned_from":{"name":"main"},"type":"row","children":[{"id":"sheet","type":"row","children":[{"id":"main","type":"block"},{"id":"panel","type":"block","hidden":true}]}]}'
printf '%s\n' "$original" > "$app/layouts/personal.json"
printf '{"id":"root","type":"row","children":[]}\n' > "$app/layouts/main.json"

# Not running, or a shipped layout shown: nothing changes.
layout --attention >/dev/null
printf main > "$app/.shown"
layout --attention >/dev/null
[[ "$(jq -S -c . "$app/layouts/personal.json")" == "$(jq -S -c . <<<"$original")" ]] || assertion_failed 'changed a layout that is not shown'

printf personal > "$app/.shown"
layout --attention >/dev/null
[[ "$(jq -c '[.children[0].children[].id]' "$app/layouts/personal.json")" == '["main","panel","attention"]' ]] || assertion_failed 'panel not after panel'
[[ "$(jq -c '.children[0].floating[0] | [.id, .edge, .content.props.part]' "$app/layouts/personal.json")" == '["attention-pill","right","pill"]' ]] || assertion_failed 'no pill'
[[ "$(jq -c '.children[0].children[2].hidden' "$app/layouts/personal.json")" == true ]] || assertion_failed 'panel not hidden'
before=$(cksum "$app/layouts/personal.json")
out=$(layout --attention)
[[ -z "$out" && "$before" == "$(cksum "$app/layouts/personal.json")" ]] || assertion_failed "second run changed the layout: $out"

# Moved or edited nodes are kept.
jq '.floating = [.children[0].floating[0] + {edge: "top"}] | del(.children[0].floating) | .children[0].children[2].size.px = 500' \
  "$app/layouts/personal.json" > "$tmp/edited"
cp "$tmp/edited" "$app/layouts/personal.json"
layout --attention >/dev/null
cmp -s "$tmp/edited" "$app/layouts/personal.json" || assertion_failed 'overwrote moved or edited nodes'

# Removal takes the nodes out, then the mod, and leaves the rest equal.
HERDR_APP_HOME="$app" "$repo/herdr/install-mod.sh" operator-attention remove >/dev/null
[[ ! -e "$app/mods/operator-attention" ]] || assertion_failed 'mod not removed'
[[ "$(jq -S -c . "$app/layouts/personal.json")" == "$(jq -S -c . <<<"$original")" ]] ||
  assertion_failed "removal changed more than our nodes: $(<"$app/layouts/personal.json")"

# Setup: nothing without the switch; mod and nodes with it.
setup() {
  env -i PATH="$tmp/fake:$PATH" HOME="$tmp/home" DOTS_REPO="$repo" HERDR_APP_HOME="$app" FAKE_APP="$app" "$@" \
    bash -c 'source "$DOTS_REPO/setup/herdr.sh"' >/dev/null 2>&1
}
printf '{}\n' > "$app/settings.json"
setup
[[ ! -e "$app/mods/operator-attention" ]] || assertion_failed 'installed without the switch'
[[ ! -e "$tmp/home/.claude" ]] || assertion_failed 'question hook installed without the switch'
! grep -q attention "$app/layouts/personal.json" || assertion_failed 'layout nodes without the switch'
setup DOTS_HERDR_ATTENTION=1
[[ -f "$app/mods/operator-attention/mod.json" ]] || assertion_failed 'not installed with the switch'
[[ -L "$tmp/home/.claude/hooks/herdr-question.py" ]] || assertion_failed 'no question hook with the switch'
[[ "$(jq -c '.children[0].floating[0].id' "$app/layouts/personal.json")" == '"attention-pill"' ]] || assertion_failed 'no nodes with the switch'
