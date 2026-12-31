#!/usr/bin/env bash
# The agent-host Herdr mod: the machine names on agent rows (hosts.js, under Node, against a fake
# list), and its install and layout block. Nothing reaches a real app.
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/run" "$tmp/fake"
cp "$repo/herdr/mods/agent-host/hosts.js" "$tmp/run/"
printf '{"type":"module"}\n' > "$tmp/run/package.json"

cat > "$tmp/run/test.js" <<'JS'
import assert from "node:assert/strict";
import { addHosts, carryOver } from "./hosts.js";

// Stands for the shipped list: records what a row was asked to draw.
class AgentList {
  row(t, a, { label, detail }, members, now, byPriority) {
    const full = byPriority || a.pinned;
    return full ? a.space_name || label : detail ?? (/^\d+$/.test(label) ? a.program?.name || label : label);
  }
  subRow(t, parent, { terminal: k }) {
    return [k.name || k.template || k.program?.name || k.address, k.address];
  }
}
addHosts(AgentList);
addHosts(AgentList); // a reload wraps the shipped methods, not the wrappers
const list = new AgentList();
const top = (a, names, byPriority) => list.row({}, a, names, [], 0, byPriority);
const sub = (terminal) => list.subRow({}, "t1", { terminal });

// Before this computer's name is known, only other machines can be named.
assert.deepEqual(sub({ address: "t2", name: "lead" }), ["lead", "t2"]);
assert.deepEqual(sub({ address: "pi/t5", name: "lead" }), ["pi · lead", "pi/t5"]);
list.host = "box";
assert.deepEqual(sub({ address: "t2", name: "lead" }), ["box · lead", "t2"], "the address stays, for clicks");
assert.deepEqual(sub({ address: "pi/t5", program: { name: "zsh" } }), ["pi · zsh", "pi/t5"]);
assert.deepEqual(sub({ address: "t3" }), ["box · t3", "t3"]);

const agent = { address: "t1", space_name: "work", program: { name: "Claude Code" } };
assert.equal(top(agent, { label: "fix", detail: "fix" }, true), "box · work");
assert.equal(top({ ...agent, pinned: true }, { label: "fix", detail: "fix" }, false), "box · work");
assert.equal(top(agent, { label: "fix", detail: "fix" }, false), "box · fix");
assert.equal(top(agent, { label: "2", detail: null }, false), "box · Claude Code");
assert.equal(top({ ...agent, address: "pi/t1" }, { label: "fix", detail: "fix" }, true), "work",
  "the shipped tag names another machine's top row");

const kept = new Map();
const storage = { getItem: (k) => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, v) };
storage.setItem("helpers.folded", '{"t9":true}');
list.changed = { t1: { s: "working", at: 9 }, t2: { s: "idle", at: 9 } };
list.idleOpen = false;
carryOver(list, [{ "machines.folded": "[]" },
  { "agents.changed": '{"t1":{"s":"working","at":1}}', "helpers.folded": '{"t1":false,"t9":false}', "idle.open": "true" }], storage);
assert.deepEqual(list.changed, { t1: { s: "working", at: 1 }, t2: { s: "idle", at: 9 } });
assert.deepEqual(JSON.parse(kept.get("helpers.folded")), { t1: false, t9: true });
assert.equal(list.idleOpen, true);
assert.equal(kept.get("idle.open"), "true");
JS
node "$tmp/run/test.js" || assertion_failed 'mod behavior'

# Install and the layout block, with the app faked; removal gives the shipped list back.
printf '#!/usr/bin/env bash\necho %s\n' "'{\"layout\":\"personal\"}'" > "$tmp/fake/herdr-app"
chmod +x "$tmp/fake/herdr-app"
app=$tmp/app
mkdir -p "$app/layouts" "$app/mods/sheet-side"
for file in main.js agents.js spaces.js; do echo "// shipped $file" > "$app/mods/sheet-side/$file"; done
cat > "$app/layouts/personal.json" <<'JSON'
{ "id": "root", "cloned_from": { "name": "main" }, "type": "row", "children": [
  { "id": "spaces", "type": "block", "content": { "mod": "sheet-side", "props": { "part": "spaces" } } },
  { "id": "agents", "type": "block", "content": { "mod": "sheet-side", "props": { "part": "agents" } } }
] }
JSON
original=$(jq -S -c . "$app/layouts/personal.json")
mods() { jq -c '[.children[].content | .mod]' "$app/layouts/personal.json"; }
add() { PATH="$tmp/fake:$PATH" HERDR_APP_HOME="$app" XDG_STATE_HOME="$tmp/state" \
  "$repo/herdr/install-mod.sh" agent-host add 2>&1; }

out=$(add) || assertion_failed "add failed: $out"
for file in mod.json main.js hosts.js; do
  cmp -s "$repo/herdr/mods/agent-host/$file" "$app/mods/agent-host/$file" || assertion_failed "$file not installed"
done
cmp -s "$app/mods/sheet-side/main.js" "$app/mods/agent-host/shipped.js" &&
  cmp -s "$app/mods/sheet-side/agents.js" "$app/mods/agent-host/agents.js" || assertion_failed 'shipped modules not copied'
[[ "$(mods)" == '["sheet-side","agent-host"]' ]] || assertion_failed "add: $out"
grep -q 'To put it back: cp ' <<<"$out" || assertion_failed "no layout copy: $out"
before=$(cksum "$app/layouts/personal.json")
out=$(add) && [[ "$(cksum "$app/layouts/personal.json")" == "$before" ]] || assertion_failed "second add: $out"
HERDR_APP_HOME="$app" "$repo/herdr/install-mod.sh" agent-host remove >/dev/null
[[ "$(jq -S -c . "$app/layouts/personal.json")" == "$original" ]] || assertion_failed 'layout not restored'
[[ ! -e "$app/mods/agent-host" ]] || assertion_failed 'mod not removed'

# Without the shipped mod there is nothing to run: nothing is installed.
mv "$app/mods/sheet-side" "$tmp/shipped"
! out=$(add) || assertion_failed "installed without the shipped mod: $out"
[[ ! -e "$app/mods/agent-host" && ! -e "$app/mods/.installing-agent-host" ]] || assertion_failed 'left a partial mod'
mv "$tmp/shipped" "$app/mods/sheet-side"

# A layout without the shipped list is left as it is, and `add` says it is not done.
printf '{"id":"root","cloned_from":{"name":"main"},"children":[]}\n' > "$app/layouts/personal.json"
! out=$(add) || assertion_failed "nothing placed but reported done: $out"
[[ -e "$app/.unplaced-agent-host" ]] || assertion_failed 'unfinished add not recorded'
