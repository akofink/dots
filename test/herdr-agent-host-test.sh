#!/usr/bin/env bash
# The agent-host Herdr mod: the machine names on agent rows and on a detached helper's window
# (under Node, against a fake app, list and shipped modules), and its install and layout block.
# Nothing reaches a real app.
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/run" "$tmp/fake"
cp "$repo"/herdr/mods/agent-host/*.js "$tmp/run/"
printf '{"type":"module"}\n' > "$tmp/run/package.json"

# The app: elements record what was set on them.
for module in gpui-kit herdr; do
  mkdir -p "$tmp/run/node_modules/$module"
  printf '{"type":"module","main":"index.js"}\n' > "$tmp/run/node_modules/$module/package.json"
done
cat > "$tmp/run/node_modules/gpui-kit/index.js" <<'JS'
export function element() {
  const node = { kids: [], set: {} };
  const proxy = new Proxy(node, {
    get: (target, name) => name in target ? target[name] : (...args) => {
      if (name === "child") target.kids.push(args[0]);
      else target.set[name] = args.length ? args[0] : true;
      return proxy;
    },
  });
  return proxy;
}
export const div = element;
JS
cat > "$tmp/run/node_modules/herdr/index.js" <<'JS'
export const app = { panes: [], overlays: [], props: null };
export const panes = () => app.panes;
export const openOverlay = (spec) => (app.overlays.push(spec), "o1");
export const shared = {};
export const setShared = (key, value) => { shared[key] = value; };
export const props = () => app.props;
export const appHome = () => "/app", checking = () => !app.live;
export const exec = async () => ({ code: 0, stdout: "box\n" });
JS
# The shipped modules the installer copies in.
cat > "$tmp/run/agents.js" <<'JS'
export class AgentList { row() {} subRow() {} }
JS
cat > "$tmp/run/shipped.js" <<'JS'
export default class SheetSide { init() { this.shippedInit = true; } render() { return "sidebar"; } }
JS
cat > "$tmp/run/shipped-peek.js" <<'JS'
import { app } from "herdr";
export default class Peek {
  term() { return app.terminal; }
  render() { return this.term()?.name; }
}
JS

cat > "$tmp/run/test.js" <<'JS'
import assert from "node:assert/strict";
import { app, shared } from "herdr";
import { element } from "gpui-kit";
import { addHosts, carryOver } from "./hosts.js";
import { withPeek } from "./peek.js";
import AgentHost from "./main.js";
import SheetSide from "./shipped.js";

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
const covered = [];
const peek = (row, address, host, agent) => (covered.push([address, host, agent]), row);
addHosts(AgentList, peek);
addHosts(AgentList, peek); // a reload wraps the shipped methods, not the wrappers
const list = new AgentList();
const top = (a, names, byPriority) => list.row({}, a, names, [], 0, byPriority);
const sub = (terminal, listed) => list.subRow({}, "t1", { terminal }, null, listed);

// Before this computer's name is known, only other machines can be named.
assert.deepEqual(sub({ address: "t2", name: "lead" }), ["lead", "t2"]);
assert.deepEqual(sub({ address: "pi/t5", name: "lead" }), ["pi · lead", "pi/t5"]);
list.host = "box";
assert.deepEqual(sub({ address: "t2", name: "lead" }), ["box · lead", "t2"], "the address stays, for clicks");
assert.deepEqual(sub({ address: "pi/t5", program: { name: "zsh" } }), ["pi · zsh", "pi/t5"]);
assert.deepEqual(sub({ address: "t3" }), ["box · t3", "t3"]);
assert.deepEqual(covered.at(-1), ["t3", "box", false], "each helper row is offered our window");
assert.equal(covered.length, 5, "once each, also after a reload");
sub({ address: "t3" }, new Map([["t3", "idle"]]));
assert.deepEqual(covered.at(-1), ["t3", "box", true], "an agent is told apart");

// Where the shipped row would open a peek, a press opens our window and the row's own never runs.
app.panes = [{ terminal: "t4" }];
const paned = element();
assert.equal(withPeek(paned, "t4", "box", true), paned);
assert.equal(paned.kids.length, 0, "an agent with a pane is left to go to it");
assert.equal(withPeek(element(), "t4", "box", false).kids.length, 1, "a shell with a pane would be peeked");
assert.equal(withPeek(element(), "t5", "box", true).kids.length, 1, "an agent without a pane would be too");
const rowElement = withPeek(element(), "pi/t5", "box", false);
const [hit] = rowElement.kids;
assert.ok(rowElement.set.relative && hit.set.absolute && hit.set.size_full, "the hit area covers the row");
let stopped = false;
hit.set.on_click({}, { stop_propagation: () => { stopped = true; } });
assert.ok(stopped);
assert.equal(shared["agent-host.peek"], "o1", "nav-history finds the window by its id");
const [{ kind, width, height, layout }] = app.overlays;
assert.deepEqual([kind, width, height], ["dialog", 0.8, 0.8]);
assert.deepEqual(layout.children.map((c) => c.content), [
  { mod: "agent-host", props: { part: "peek", terminal: "pi/t5", host: "box" } }, { terminal: "pi/t5" }]);

// Its header is the shipped one with the machine before the name, this computer's too.
const header = (terminal) => {
  app.props = { part: "peek", terminal: terminal.address, host: "box" };
  app.terminal = terminal;
  const view = new AgentHost();
  view.init({}, {});
  assert.ok(!view.shippedInit, "the header starts no sidebar");
  return view.render({});
};
assert.equal(header({ address: "t2", name: "lead" }), "box · lead");
assert.equal(header({ address: "pi/t5", program: { name: "zsh" } }), "pi · zsh");
assert.equal(header({ address: "pi/t5", template: "reviewer" }), "pi · reviewer");
app.props = { part: "agents" };
const sidebar = new AgentHost();
sidebar.init({}, { spawn: () => {} });
assert.ok(sidebar.shippedInit);
assert.equal(sidebar.render({}), "sidebar");
// A starting list forgets the window of an earlier run of the app.
app.live = true;
SheetSide.prototype.init = function () { this.agents = {}; };
new AgentHost().init({}, { spawn: () => {} });
assert.equal(shared["agent-host.peek"], undefined);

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
mkdir -p "$app/layouts" "$app/mods/sheet-side" "$app/mods/peek"
for file in main.js agents.js spaces.js; do echo "// shipped $file" > "$app/mods/sheet-side/$file"; done
echo '// shipped peek' > "$app/mods/peek/main.js"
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
for file in mod.json main.js hosts.js peek.js; do
  cmp -s "$repo/herdr/mods/agent-host/$file" "$app/mods/agent-host/$file" || assertion_failed "$file not installed"
done
cmp -s "$app/mods/sheet-side/main.js" "$app/mods/agent-host/shipped.js" &&
  cmp -s "$app/mods/sheet-side/agents.js" "$app/mods/agent-host/agents.js" &&
  cmp -s "$app/mods/peek/main.js" "$app/mods/agent-host/shipped-peek.js" || assertion_failed 'shipped modules not copied'
[[ "$(mods)" == '["sheet-side","agent-host"]' ]] || assertion_failed "add: $out"
grep -q 'To put it back: cp ' <<<"$out" || assertion_failed "no layout copy: $out"
before=$(cksum "$app/layouts/personal.json")
out=$(add) && [[ "$(cksum "$app/layouts/personal.json")" == "$before" ]] || assertion_failed "second add: $out"
HERDR_APP_HOME="$app" "$repo/herdr/install-mod.sh" agent-host remove >/dev/null
[[ "$(jq -S -c . "$app/layouts/personal.json")" == "$original" ]] || assertion_failed 'layout not restored'
[[ ! -e "$app/mods/agent-host" ]] || assertion_failed 'mod not removed'

# Without a shipped mod there is nothing to run: nothing is installed.
for needed in sheet-side peek; do
  mv "$app/mods/$needed" "$tmp/shipped"
  ! out=$(add) || assertion_failed "installed without the shipped $needed mod: $out"
  [[ ! -e "$app/mods/agent-host" && ! -e "$app/mods/.installing-agent-host" ]] || assertion_failed 'left a partial mod'
  mv "$tmp/shipped" "$app/mods/$needed"
done

# A layout without the shipped list is left as it is, and `add` says it is not done.
printf '{"id":"root","cloned_from":{"name":"main"},"children":[]}\n' > "$app/layouts/personal.json"
! out=$(add) || assertion_failed "nothing placed but reported done: $out"
[[ -e "$app/.unplaced-agent-host" ]] || assertion_failed 'unfinished add not recorded'
