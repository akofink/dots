#!/usr/bin/env bash
# The nav-history Herdr mod: the history rules (history.js), the buttons, side buttons and menu
# (main.js against a fake app, under Node), and its install and layout nodes. Nothing reaches a real
# app.
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/run/node_modules/herdr" "$tmp/run/node_modules/gpui-kit" "$tmp/run/node_modules/gpui-base" "$tmp/fake"

cp "$repo"/herdr/mods/nav-history/*.js "$tmp/run/"
printf '{"type":"module"}\n' > "$tmp/run/package.json"
for name in herdr gpui-kit gpui-base; do
  printf '{"type":"module","main":"index.js"}\n' > "$tmp/run/node_modules/$name/package.json"
done

# Elements record what was called on them; `when` applies, so a test sees what would be drawn.
cat > "$tmp/run/node_modules/gpui-kit/index.js" <<'JS'
export class View {}
export function element(kind, ...first) {
  const node = { kind, first, calls: [] };
  const proxy = new Proxy(node, {
    get(target, name) {
      if (name in target) return target[name];
      if (name === "then") return undefined;
      return (...args) => {
        if (name === "when") return args[0] ? args[1](proxy) : proxy;
        target.calls.push([name, args]);
        return proxy;
      };
    },
  });
  return proxy;
}
export const div = () => element("div");
export const svg = (path) => element("svg", path);
JS
cat > "$tmp/run/node_modules/gpui-base/index.js" <<'JS'
import { element } from "gpui-kit";
export const v_flex = () => element("v_flex");
export const h_flex = () => element("h_flex");
JS
cat > "$tmp/run/node_modules/herdr/index.js" <<'JS'
export const app = { focused: null, terminals: [], machines: [{ name: null, layout: "ready" }], agents: [],
  panes: [], spaces: [], props: null, layout: null, window: { platform: "windows" }, runs: [], overlays: [],
  closed: [], commands: [], shared: {} };
export const focused = () => app.focused;
export const terminals = () => app.terminals;
export const machines = () => app.machines;
export const agents = () => app.agents;
export const panes = () => app.panes;
export const spaces = () => app.spaces;
export const props = () => app.props;
export const layout = () => app.layout;
export const window = () => app.window;
export const theme = () => ({});
export const settings = () => ({ zoom: 1 });
export const checking = () => false;
export const shared = (key) => app.shared[key];
export const run = (name, args) => app.runs.push([name, args]);
export const openOverlay = (spec) => `o${app.overlays.push(spec)}`;
export const closeOverlay = (id) => app.closed.push(id);
export const nextCommand = () => new Promise((resolve) => app.commands.push(resolve));
JS

cat > "$tmp/run/test.js" <<'JS'
import assert from "node:assert/strict";
import { app } from "herdr";
import * as h from "./history.js";
import Nav from "./main.js";

// The rules.
const at = (list, ...addresses) => assert.deepEqual(list.map((t) => t.address), addresses);
let history = h.empty();
for (const a of ["a", "b", "b", "c"]) history = h.visit(history, a);
assert.deepEqual(history, { entries: ["a", "b", "c"], at: 2 });
at(h.targets(history, "c", "back"), "b", "a");
at(h.targets(history, "c", "forward"));
at(h.targets({ entries: ["b", "p", "b", "c"], at: 3 }, "c", "back", (a) => a === "p"), "b");
at(h.targets(history, "d", "back"), "c", "b", "a");
history = h.moveTo(history, 0);
at(h.targets(history, "a", "forward"), "b", "c");
at(h.targets(history, "a", "back"));
assert.deepEqual(h.visit(history, "d"), { entries: ["a", "d"], at: 1 }, "a new visit drops forward");
assert.equal(h.visit(history, "a"), history, "staying put keeps forward");
assert.deepEqual(h.prune({ entries: ["a", "x", "a", "b"], at: 2 }, (a) => a === "x"), { entries: ["a", "b"], at: 0 });
assert.deepEqual(h.prune({ entries: ["a", "x", "b"], at: 1 }, (a) => a === "x"), { entries: ["a", "b"], at: 0 });
let long = h.empty();
for (let i = 0; i < 70; i++) long = h.visit(long, `t${i}`);
assert.deepEqual([long.entries.length, long.at, long.entries[0]], [h.LIMIT, h.LIMIT - 1, "t20"]);
const lights = { traffic_lights: [12, 16], children: [{ id: "sidebar", size: { px: 268 } }] };
const mac = { platform: "macos", titlebar: "none" };
assert.equal(h.lightsPadding(lights, mac, 1), 0);
lights.children[0].hidden = true;
assert.equal(h.lightsPadding(lights, mac, 1), 76);
assert.equal(h.lightsPadding(lights, { platform: "windows", titlebar: "none" }, 1), 0);
assert.equal(h.describe("t1", { agents: [{ address: "t1", tab_name: "2", title: "✳ Fix it", space_name: "s" }] }).name, "Fix it");

// The mod. Timers are held until a test says the terminal stayed.
let pending = null;
const cx = {
  notify() {},
  spawn(body) { body(cx); },
  timer: { after(ms, handler) { assert.equal(ms, 500); const t = { handler, cancel() { if (pending === t) pending = null; } }; return (pending = t); } },
};
const view = new Nav();
view.init(undefined, cx);
let tree;
const render = () => (tree = view.render(cx));
const stay = () => { const t = pending; pending = null; t?.handler(cx); render(); };
const focus = (terminal, extra) => { app.focused = terminal === null ? null : { terminal, pane: `p-${terminal}`, ...extra }; render(); };
const find = (node, id) => {
  if (!node || typeof node !== "object") return null;
  if (node.calls?.some(([n, a]) => n === "id" && a[0] === id)) return node;
  for (const [n, a] of node.calls ?? []) {
    if (n !== "child" && n !== "children") continue;
    for (const child of [a[0]].flat()) { const found = find(child, id); if (found) return found; }
  }
  return null;
};
const handlers = (node, name) => node.calls.filter(([n]) => n === name).map(([, a]) => a);
const enabled = (direction) => handlers(find(tree, `nav-${direction}`), "on_click").length === 1;
const press = (button) => {
  let stopped = false;
  const [handler] = handlers(tree, "on_mouse_down_out")[0];
  handler({ button }, { notify() {}, stop_propagation() { stopped = true; } });
  return stopped;
};

app.terminals = ["t1", "t2", "t3", "t4"].map((address) => ({ address, state: "live" }));
app.panes = app.terminals.map((t) => ({ terminal: t.address, pane: `p-${t.address}`, tab: "c1" }));
focus("t1");
assert.ok(!enabled("back") && !enabled("forward"), "greyed out with no history");
stay();
focus("t2");
assert.ok(enabled("back"), "back to the last counted terminal at once");
focus("t3"); // passed through t2
stay();
focus(null); // a mod pane
assert.equal(pending, null);
press("back");
assert.deepEqual(app.runs.splice(0), [["overlay.close", { id: "terminal-peek" }], ["pane.focus", { terminal: "t3" }]],
  "back from a mod pane returns to the terminal before it");
focus("t3");
stay();

assert.ok(!press("left") && !press("right"), "ordinary presses pass");
assert.deepEqual(app.runs, []);
assert.ok(press("back"), "a side button or swipe is stopped before the terminal");
assert.deepEqual(app.runs.splice(0), [["overlay.close", { id: "terminal-peek" }], ["pane.focus", { terminal: "t1" }]], "a jump only moves focus");
focus("t1");
stay();
assert.ok(!enabled("back") && enabled("forward"));
assert.ok(press("forward"));
assert.deepEqual(app.runs.splice(0), [["overlay.close", { id: "terminal-peek" }], ["pane.focus", { terminal: "t3" }]]);
focus("t3");
stay();

// Going somewhere new after going back drops forward; passing through does not.
press("back");
focus("t1");
focus("t4");
focus("t1");
stay();
assert.ok(enabled("forward"));
focus("t4");
stay();
assert.ok(!enabled("forward"));

// Right-click lists; the popup jumps to the row picked.
const [, right] = handlers(find(tree, "nav-back"), "on_mouse_down").find(([b]) => b === "right");
right({ position: { x: 5, y: 9 } }, { stop_propagation() {} });
assert.deepEqual(app.overlays[0].props, { part: "menu", direction: "back" });
assert.deepEqual([app.overlays[0].kind, app.overlays[0].at], ["window", { x: 5, y: 9 }],
  "a popup or dialog would take the keyboard");

// Every press on the buttons (greyed ones too) and the list is stopped, so none moves the keyboard.
const stops = (node, button) => handlers(node, "on_mouse_down").some(([b, handler]) => {
  if (b !== button) return false;
  let stopped = false;
  handler({ button, position: { x: 0, y: 0 } }, { notify() {}, stop_propagation() { stopped = true; } });
  return stopped;
});
for (const button of ["left", "right", "middle"]) assert.ok(stops(tree, button), `bar ${button}`);
const openMenu = () => {
  app.props = { part: "menu", direction: "back", overlay: "o1" };
  const menu = new Nav();
  menu.init(undefined, cx);
  const rows = menu.render(cx);
  app.props = null;
  for (const button of ["left", "right", "middle", "back", "forward"]) assert.ok(stops(rows, button), `menu ${button}`);
  return rows;
};
app.runs.length = 0;
const listed = openMenu();
app.closed.length = 0;
handlers(find(listed, "nav-entry-0"), "on_click")[0][0]();
assert.deepEqual(app.closed, ["o1"], "picking a row closes the list");
assert.deepEqual(app.runs.splice(0), [["overlay.close", { id: "terminal-peek" }], ["pane.focus", { terminal: "t1" }]]);
focus("t1");
stay();

// Both lists are nearest first, as in a browser.
for (const a of ["t1", "t2", "t3", "t4"]) { focus(a); stay(); }
const rowsOf = (direction) => {
  app.props = { part: "menu", direction, overlay: "o1" };
  const menu = new Nav();
  menu.init(undefined, cx);
  const drawn = menu.render(cx);
  app.props = null;
  const ids = [];
  const walk = (node) => {
    for (const [n, a] of node?.calls ?? []) {
      if (n === "id" && a[0].startsWith("nav-entry-")) ids.push(node);
      if (n === "child" || n === "children") [a[0]].flat().forEach(walk);
    }
  };
  walk(drawn);
  return ids.map((row) => { app.runs.length = 0; handlers(row, "on_click")[0][0](); return app.runs.at(-1)[1].terminal; });
};
const back = rowsOf("back");
assert.deepEqual(back.slice(0, 3), ["t3", "t2", "t1"], "back list nearest first");
// The clicks above moved the history; visit the four again, go back to t1, then list forward.
for (const a of ["t1", "t2", "t3", "t4"]) { focus(a); stay(); }
for (let i = 0; i < 3; i++) { press("back"); focus(app.runs.at(-1)[1].terminal); stay(); }
assert.equal(app.focused.terminal, "t1");
assert.deepEqual(rowsOf("forward").slice(0, 3), ["t2", "t3", "t4"], "forward list nearest first");
app.runs.length = 0;

// From a dialog that holds the keyboard (a peek, vim-peek), a side button closes the top one.
focus("t2");
stay();
app.focused = { terminal: "h1", pane: null };
render();
app.runs.length = 0;
press("back");
assert.deepEqual(app.runs.splice(0)[0], ["overlay.close", undefined]);

// agent-host's window is closed by the id it recorded when the keyboard is not in it.
app.shared["agent-host.peek"] = "o7";
focus("t2");
stay();
app.runs.length = 0;
press("back");
assert.deepEqual(app.runs.splice(0).slice(0, 2), [["overlay.close", { id: "terminal-peek" }], ["overlay.close", { id: "o7" }]]);
delete app.shared["agent-host.peek"];

// A helper in a peek (no pane) or borrowing a pane is never counted, listed or jumped to.
focus("t2");
stay();
app.focused = { terminal: "h1", pane: null };
render();
assert.equal(pending, null);
focus("t2", { shown: "h1" });
assert.equal(pending, null);
focus("t2");
stay();
// A parked terminal is skipped while it has no pane.
const paned = app.panes;
app.panes = paned.filter((p) => p.terminal !== "t1");
render();
app.runs.length = 0;
press("back");
assert.ok(!app.runs.some(([, args]) => args?.terminal === "t1"), "no jump into a peek");
app.panes = paned;

// A menu drawn before the history moved still jumps to what its row names.
app.runs.length = 0;
focus("t4");
stay();
const drawn = openMenu();
const picked = find(drawn, "nav-entry-0") ?? assert.fail("a row for the oldest entry");
focus("t3");
stay();
handlers(picked, "on_click")[0][0]();
assert.equal(app.runs.at(-1)[0], "pane.focus");

// Closed terminals leave the list; an unreadable machine's are only hidden.
const fresh = () => { for (const a of ["t2", "box/t1", "t3"]) { focus(a); stay(); } };
app.terminals.push({ address: "box/t1", state: "live" });
app.panes = [...app.panes, { terminal: "box/t1", pane: "p-box/t1", tab: "c1" }];
fresh();
app.terminals = app.terminals.filter((t) => t.address !== "box/t1");
app.machines = [{ name: null, layout: "ready" }, { name: "box", layout: "unavailable" }];
render();
app.runs.length = 0;
press("back");
assert.equal(app.runs.at(-1)[1].terminal, "t2", "the unreachable one is skipped");
app.terminals.push({ address: "box/t1", state: "live" });
focus("t2");
press("forward");
assert.equal(app.runs.at(-1)[1].terminal, "box/t1", "and comes back");
app.terminals = app.terminals.filter((t) => t.address !== "box/t1");
app.machines = [{ name: null, layout: "ready" }, { name: "box", layout: "ready" }];
focus("t3");
render();
app.terminals.push({ address: "box/t1", state: "live" });
render();
app.runs.length = 0;
press("back");
assert.notEqual(app.runs.at(-1)[1].terminal, "box/t1", "a closed one is gone for good");
JS
node "$tmp/run/test.js" || assertion_failed 'mod behavior'
! grep -nE 'focus_handle|track_focus|tab_stop|focusable|InputState|TextareaState|kind: "(popup|dialog)"|\bButton\b' \
  "$repo"/herdr/mods/nav-history/{main.js,history.js,mod.json} || assertion_failed 'something that could take the keyboard'

# Install, then the layout nodes, with the app faked; both are taken out again.
printf '#!/usr/bin/env bash\necho %s\n' "'{\"layout\":\"personal\"}'" > "$tmp/fake/herdr-app"
chmod +x "$tmp/fake/herdr-app"
app=$tmp/app
mkdir -p "$app/layouts"
cat > "$app/layouts/personal.json" <<'JSON'
{ "id": "root", "cloned_from": { "name": "main" }, "type": "row", "children": [
  { "id": "work", "type": "column", "children": [
    { "id": "tabs", "type": "block", "size": { "px": 46 }, "content": { "mod": "sheet-tabs" } }
  ] }
] }
JSON
original=$(jq -S -c . "$app/layouts/personal.json")
shape() { jq -c '.children[0].children[0] | [.id, .size.px, [.children[].id]]' "$app/layouts/personal.json"; }
layout() { PATH="$tmp/fake:$PATH" DOTS_HERDR_CHIP_SIDE=left python3 "$repo/herdr/ensure-layout.py" "$app" "$1" >/dev/null; }

HERDR_APP_HOME="$app" "$repo/herdr/install-mod.sh" nav-history >/dev/null
for file in mod.json main.js history.js chevron-left.svg chevron-right.svg; do
  cmp -s "$repo/herdr/mods/nav-history/$file" "$app/mods/nav-history/$file" || assertion_failed "$file not installed"
done
layout --nav
[[ "$(shape)" == '["nav-bar",46,["nav-history","tabs"]]' ]] || assertion_failed "nav alone: $(shape)"
before=$(cksum "$app/layouts/personal.json")
layout --nav
[[ "$(cksum "$app/layouts/personal.json")" == "$before" ]] || assertion_failed 'nav added twice'
layout --attention
[[ "$(jq -c '[.. | objects | select(.id == "nav-bar") | .children[].id]' "$app/layouts/personal.json")" == '["nav-history","attention-chip","tabs"]' ]] ||
  assertion_failed 'chip beside nav'
layout --remove-attention
[[ "$(shape)" == '["nav-bar",46,["nav-history","tabs"]]' ]] || assertion_failed "after removing attention: $(shape)"
HERDR_APP_HOME="$app" "$repo/herdr/install-mod.sh" nav-history remove >/dev/null
[[ "$(jq -S -c . "$app/layouts/personal.json")" == "$original" ]] || assertion_failed 'layout not restored'
[[ ! -e "$app/mods/nav-history" ]] || assertion_failed 'mod not removed'

# With the attention bar already there, the buttons go first in it.
printf '%s' "$original" > "$app/layouts/personal.json"
layout --attention
layout --nav
[[ "$(jq -c '[.. | objects | select(.id == "attention-bar") | .children[].id]' "$app/layouts/personal.json")" == '["nav-history","attention-chip","tabs"]' ]] ||
  assertion_failed 'nav first in the attention bar'

# `add` is the whole install: files and layout block, after a copy of the layout.
printf '%s' "$original" > "$app/layouts/personal.json"
add() { PATH="$tmp/fake:$PATH" DOTS_HERDR_CHIP_SIDE=left HERDR_APP_HOME="$app" XDG_STATE_HOME="$tmp/state" \
  "$repo/herdr/install-mod.sh" "$1" add 2>&1; }
copies() { find "$tmp/state/dots-herdr/layout-backups" -type f 2>/dev/null | wc -l | tr -d ' '; }
[[ -e "$app/.removed-nav-history" ]] || assertion_failed 'removal not remembered'
out=$(add nav-history) || assertion_failed "add failed: $out"
[[ -f "$app/mods/nav-history/mod.json" && "$(shape)" == '["nav-bar",46,["nav-history","tabs"]]' ]] || assertion_failed "add: $out"
[[ ! -e "$app/.removed-nav-history" ]] || assertion_failed 'add kept the removal record'
[[ "$(copies)" == 1 && "$(jq -S -c . "$tmp"/state/dots-herdr/layout-backups/personal-*.json)" == "$original" ]] || assertion_failed 'no copy of the layout'
grep -q 'To undo: .*install-mod.sh nav-history remove' <<<"$out" && grep -q 'To put it back: cp ' <<<"$out" || assertion_failed "no undo: $out"
out=$(add nav-history) && [[ "$(copies)" == 1 ]] || assertion_failed "second add: $out"
jq '.children += [{"id":"panel","type":"block"}]' "$app/layouts/personal.json" > "$tmp/with-panel.json"
cp "$tmp/with-panel.json" "$app/layouts/personal.json"
out=$(add operator-attention) || assertion_failed "add attention failed: $out"
[[ "$(jq -c '[.. | objects | select(.id == "attention-chip")] | length' "$app/layouts/personal.json")" == 1 && "$(copies)" == 2 ]] ||
  assertion_failed "attention: $out"
! add vim-peek >/dev/null || assertion_failed 'add accepted vim-peek'
# Without the app answering, the block is not placed and the command says so.
printf '#!/usr/bin/env bash\nexit 1\n' > "$tmp/fake/herdr-app"
for mod in nav-history operator-attention; do
  ! out=$(add "$mod") || assertion_failed "unplaced $mod reported done: $out"
  grep -q "rerun: .*install-mod.sh $mod add" <<<"$out" || assertion_failed "no rerun hint: $out"
  [[ -e "$app/.unplaced-$mod" ]] || assertion_failed "unfinished $mod not recorded"
done
# A shipped layout on screen: the command to get a personal one, and nothing cloned or switched.
printf '#!/usr/bin/env bash\n[[ "$1" == status ]] || exit 9\necho %s\n' "'{\"layout\":\"main\"}'" > "$tmp/fake/herdr-app"
printf '{"id":"root"}\n' > "$app/layouts/main.json"
rm "$app/layouts/personal.json"
! out=$(add nav-history) || assertion_failed "shipped layout reported done: $out"
grep -qF 'First run: herdr-app do layout.clone' <<<"$out" || assertion_failed "no clone command: $out"

# The setup fingerprint sees both mods and the installer, and not what `herdr-app check` writes.
cp -R "$repo/herdr" "$repo/setup" "$repo/bin" "$repo/templates" "$tmp/" 2>/dev/null
cp "$repo/setup.sh" "$tmp/"
print_of() { python3 "$repo/bin/dots-setup-state.py" herdr "$tmp" "$tmp/notes"; }
for file in mods/nav-history/main.js mods/operator-attention/asks.js install-mod.sh; do
  before=$(print_of)
  echo '// changed' >> "$tmp/herdr/$file"
  [[ "$(print_of)" != "$before" ]] || assertion_failed "fingerprint misses $file"
done
before=$(print_of)
echo x > "$tmp/herdr/mods/nav-history/gpui-kit.d.ts"
[[ "$(print_of)" == "$before" ]] || assertion_failed 'fingerprint counts generated files'
