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
for module in gpui-kit gpui-base herdr; do
  mkdir -p "$tmp/run/node_modules/$module"
  printf '{"type":"module","main":"index.js"}\n' > "$tmp/run/node_modules/$module/package.json"
done
cat > "$tmp/run/node_modules/gpui-kit/index.js" <<'JS'
export function element() {
  const node = { kids: [], set: {} };
  const proxy = new Proxy(node, {
    get: (target, name) => name in target ? target[name] : (...args) => {
      if (name === "child") target.kids.push(args[0]);
      else if (name === "when") { if (args[0]) args[1](proxy); }
      else target.set[name] = args.length ? args[0] : true;
      return proxy;
    },
  });
  return proxy;
}
export const div = element;
export const svg = (path) => element().asset(path);
export const image = svg;
JS
cat > "$tmp/run/node_modules/gpui-base/index.js" <<'JS'
export { element as h_flex } from "gpui-kit";
JS
cat > "$tmp/run/node_modules/herdr/index.js" <<'JS'
export const app = { panes: [], overlays: [], calls: [], props: null };
export const run = (...args) => app.calls.push(args);
export const panes = () => app.panes;
export const terminals = () => app.terminals ?? [];
export const openOverlay = (spec) => (app.overlays.push(spec), "o1");
export const shared = {};
export const setShared = (key, value) => { shared[key] = value; };
export const props = () => app.props;
export const appHome = () => "/app", checking = () => !app.live;
export const exec = async (...args) => {
  app.calls.push(args);
  return { code: 0, stdout: "box.synthetic.example\n" };
};
JS
# The shipped modules the installer copies in.
cat > "$tmp/run/agents.js" <<'JS'
import { element } from "gpui-kit";
import { app } from "herdr";

// Stand in for the shipped helper renderer and rail. Top rows render through the mod.
export class ShippedList {
  row() { throw new Error("old renderer would show a full-width hostname"); }
  subRow(t, parent, { terminal: k, status }, shown) {
    return element().id(`helper-${parent}-${k.address}`).pr(8).pl(28).when(k.address === shown, el => el.bg(t.selected))
      .on_click(() => app.calls.push(["pane.focus", { terminal: k.address }]))
      .child(element().flex_1().min_w(0).truncate().child(k.name || k.template || k.program?.name || k.address))
      .child(element().w(14).flex_none().when(status === "idle", el => el.border_color(t.idle)));
  }
  rows(t, rail) { return rail ? "shipped rail" : null; }
}
export class AgentList extends ShippedList {}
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
import { addStates, lookOf } from "./states.js";
import { addFolds } from "./folds.js";
import { AgentList as LoadedList, ShippedList } from "./agents.js";

class AgentList extends ShippedList {}
const covered = [];
const peek = (row, address, host, agent) => (covered.push([address, host, agent]), row);
const base = { row: AgentList.prototype.row, subRow: AgentList.prototype.subRow };
AgentList.prototype.withoutHosts = base; // the old version left this cache on the prototype
addHosts(AgentList, peek);
addHosts(AgentList, peek); // a reload wraps the shipped methods, not the wrappers
const list = new AgentList();
const theme = { dim: "dim", muted: "muted", selected: "selected", foreground: "foreground", blocked: "#ff0000",
  idle: "#111111", working: "#333333" };
const sub = (terminal, shown = null, listed = new Map()) => list.subRow(theme, "t1", { terminal }, shown, listed);
const host = "local-machine-with-a-long-name.synthetic.example";
const remote = "remote-machine-with-a-long-name.synthetic.example";
const helper = { address: "t2", name: "Long helper title with important words" };
const assetOf = (el) => el.set.asset ?? el.kids.map(assetOf).find(Boolean);
const unknown = sub(helper);
assert.equal(unknown.set.tooltip, helper.name, "full helper title even before hostname lookup");
assert.equal(unknown.kids.length, 2, "no empty host slot");
const remoteHelper = sub({ address: `${remote}/t5`, program: { name: "zsh" } });
assert.equal(remoteHelper.set.tooltip, `zsh · ${remote}`);
assert.match(assetOf(remoteHelper.kids.at(-1)), /server\.svg$/);
list.host = host;
const selected = sub(helper, "t2", new Map([["t2", "idle"]]));
assert.equal(selected.set.id, "helper-t1-t2");
assert.equal(selected.set.bg, theme.selected);
assert.deepEqual(selected.kids[0].kids, [helper.name]);
assert.equal(selected.set.tooltip, `${helper.name} · ${host}`);
assert.match(assetOf(selected.kids.at(-1)), /monitor\.svg$/);
selected.set.on_click();
assert.deepEqual(app.calls.at(-1), ["pane.focus", { terminal: "t2" }]);
assert.deepEqual(covered.at(-1), ["t2", host, true]);
assert.equal(covered.length, 3, "once each, also after mixed-version reload");
assert.equal(list.rows(theme, true), "shipped rail");
assert.equal(AgentList.prototype.withoutHosts, base);
addHosts(AgentList); // older callers do not have to pass a peek function
assert.equal(sub({ address: "t3" }).set.tooltip, `t3 · ${host}`);

// Where the shipped row would open a peek, a press opens our window and the row's own never runs.
app.panes = [{ terminal: "t4" }];
const paned = element();
assert.equal(withPeek(paned, "t4", "box", true), paned);
assert.equal(paned.kids.length, 0, "an agent with a pane is left to go to it");
assert.equal(withPeek(element(), "t4", "box", false).kids.length, 1, "a shell with a pane would be peeked");
assert.equal(withPeek(element(), "t5", "box", true).kids.length, 1, "an agent without a pane would be too");
const rowElement = withPeek(element(), "pi/t5", "box", false, "Long helper title · pi");
const [hit] = rowElement.kids;
assert.ok(rowElement.set.relative && hit.set.absolute && hit.set.size_full, "the hit area covers the row");
assert.equal(hit.set.tooltip, "Long helper title · pi", "the detached hit area keeps the hover label");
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
const active = new AgentHost();
const kept = new Map();
const storage = { getItem: (k) => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, v) };
globalThis.localStorage = storage;
storage.setItem("carried", "1");
let init;
active.init({}, { spawn: (fn) => { init = fn({ notify() {} }); } });
await init;
assert.equal(active.agents.host, "box.synthetic.example");
assert.deepEqual(app.calls.at(-1), ["hostname", []], "do not ask for a short hostname");
assert.equal(shared["agent-host.peek"], undefined);

const space = "A space title with meaningful information at the end";
const agent = { address: "t1", pane: "p1", space_name: space, status: "blocked", program: { name: "Claude Code" } };
const names = { label: "Tab name", detail: "Secondary tab title" };
list.changed = { t1: { at: 60000 }, [`${remote}/t1`]: { at: 0 } };
const top = (a, labels, byPriority, members = [], folded = false, forced = false) =>
  list.row(theme, a, labels, members, 180000, byPriority, folded, forced);
const textNodes = el => typeof el === "string" ? [el] : el.kids.flatMap(textNodes);
const priority = top(agent, names, true);
const pinned = top({ ...agent, pinned: true, focused: true }, names, false);
for (const row of [priority, pinned]) {
  const [titles, icon] = row.kids;
  assert.equal(row.set.id, "agent-t1");
  assert.equal(row.set.tooltip, `${space} · ${names.detail} · ${host}`);
  assert.ok(titles.set.flex_1 && titles.set.min_w === 0);
  const [primary, detail] = titles.kids;
  assert.ok(primary.set.truncate && primary.set.min_w === 0 && !primary.set.max_w,
    "narrow fixture: title can use its intrinsic width before shrinking, without the old 112px cap");
  assert.deepEqual(primary.kids, [space]);
  assert.ok(detail.set.flex_1 && detail.set.min_w === 0 && detail.set.truncate,
    "secondary detail takes only leftover width and can collapse to zero");
  assert.ok(icon.set.flex_none && icon.set.size === 14, "only an icon-sized host slot, independent of hostname length");
  assert.equal(icon.set.accessibility_label, `Local machine: ${host}`);
  assert.ok(!textNodes(row).some(text => text.includes(host)));
  assert.ok(textNodes(row).includes("2m"));
}
assert.equal(pinned.set.bg, theme.selected);
assert.ok(textNodes(priority).includes("!"));
assert.ok(textNodes(pinned).includes("Needs you"));
assert.deepEqual(top(agent, names, false).kids[0].kids[0].kids, [names.detail]);
const numeric = top(agent, { label: "2", detail: null }, false);
assert.deepEqual(numeric.kids[0].kids[0].kids, ["Claude Code"]);
assert.equal(numeric.set.tooltip, `${space} · Claude Code · ${host}`);
const remoteRow = top({ ...agent, address: `${remote}/t1` }, names, true);
assert.equal(remoteRow.set.id, `agent-${remote}/t1`);
assert.equal(remoteRow.kids[1].set.size, priority.kids[1].set.size);
assert.match(remoteRow.kids[1].kids[0].set.asset, /server\.svg$/);
assert.equal(remoteRow.set.tooltip, `${space} · ${names.detail} · ${remote}`);
assert.ok(!textNodes(remoteRow).some(text => text.includes(remote)));
remoteRow.set.on_click();
assert.deepEqual(app.calls.at(-1), ["pane.focus", { pane: "p1" }]);

const eventContext = { stop_propagation() {}, notify() {} };
const folded = top(agent, names, true, [{ status: "working" }], true);
assert.equal(folded.kids[2].set.id, "helper-fold-t1");
assert.equal(folded.kids[2].set.tooltip, "Show helpers");
assert.ok(textNodes(folded.kids[2]).includes("1"));
folded.kids[2].set.on_click({}, eventContext);
assert.deepEqual(JSON.parse(kept.get("helpers.folded")), { t1: false });
const forced = top(agent, names, true, [{ status: "blocked" }], false, true);
assert.equal(forced.kids[2].set.on_click, undefined);
priority.set.on_hover(true, eventContext);
const pin = top(agent, names, true).kids.find(k => k.set.id === "pin-t1");
list.togglePin = (a) => assert.equal(a, agent, "pinning uses the original agent");
pin.set.on_click({}, eventContext);
priority.set.on_hover(false, eventContext);
assert.equal(list.hovered, null);

// A Raspberry Pi has its own mark in the same slot, remote or this computer; other names do not.
const markOf = (row) => row.kids[1].kids[0].set.asset;
for (const pi of ["akpi4", "akpi5"]) {
  list.changed[`${pi}/t1`] = { at: 0 };
  const row = top({ ...agent, address: `${pi}/t1` }, names, true);
  assert.equal(markOf(row), "mods/agent-host/raspberry.svg", pi);
  assert.equal(row.kids[1].set.size, 14);
  assert.equal(row.kids[1].set.text_color, theme.dim);
  assert.equal(row.kids[1].set.accessibility_label, `Remote machine: ${pi}`);
  assert.equal(assetOf(sub({ address: `${pi}/t5` }).kids.at(-1)), "mods/agent-host/raspberry.svg");
}
list.host = "akpi5.home.synthetic.example";
assert.equal(markOf(top(agent, names, true)), "mods/agent-host/raspberry.svg", "Herdr running on a Pi");
for (const other of ["akpihole", "api5", "akmacbook", "akwinter"]) {
  list.changed[`${other}/t1`] = { at: 0 };
  assert.match(markOf(top({ ...agent, address: `${other}/t1` }, names, true)), /server\.svg$/, other);
}
// akmac is a laptop and akwin a monitor wherever they are seen from.
for (const [name, icon] of [["akmac", "mods/agent-host/laptop.svg"], ["akwin", "mods/workspace-chrome/monitor.svg"]]) {
  list.host = host;
  list.changed[`${name}/t1`] = { at: 0 };
  const row = top({ ...agent, address: `${name}/t1` }, names, true);
  assert.equal(markOf(row), icon, `remote ${name}`);
  assert.equal(row.kids[1].set.accessibility_label, `Remote machine: ${name}`);
  assert.equal(assetOf(sub({ address: `${name}/t5` }).kids.at(-1)), icon);
  for (const local of [name, `${name}.home.synthetic.example`]) {
    list.host = local;
    const here = top(agent, names, true);
    assert.equal(markOf(here), icon, `local ${local}`);
    assert.equal(here.kids[1].set.accessibility_label, `Local machine: ${local}`);
  }
}
list.host = "unknown.synthetic.example";
assert.match(markOf(top(agent, names, true)), /monitor\.svg$/, "unknown local machine");
list.host = host;

storage.setItem("helpers.folded", '{"t9":true}');
list.changed = { t1: { s: "working", at: 9 }, t2: { s: "idle", at: 9 } };
list.idleOpen = false;
carryOver(list, [{ "machines.folded": "[]" },
  { "agents.changed": '{"t1":{"s":"working","at":1}}', "helpers.folded": '{"t1":false,"t9":false}', "idle.open": "true" }], storage);
assert.deepEqual(list.changed, { t1: { s: "working", at: 1 }, t2: { s: "idle", at: 9 } });
assert.deepEqual(JSON.parse(kept.get("helpers.folded")), { t1: false, t9: true });
assert.equal(list.idleOpen, true);
assert.equal(kept.get("idle.open"), "true");

// How each agent is waiting.
const claude = (labels, msg) => ({ address: "t1", report: { app: "claude-code", msg }, labels });
const look = (status, terminal) => lookOf(status, terminal, 1000)?.kind ?? null;
const text = (status, terminal) => lookOf(status, terminal, 1000)?.text;
// A turn that only left background work running is named by Claude Code itself.
assert.deepEqual(lookOf("working", claude({}, "1 shell still running"), 1000),
  { kind: "waiting", count: 1, text: "Waiting on background work: 1 shell" });
assert.equal(lookOf("working", claude({}, "2 shells, 1 monitor still running"), 1000).count, 3);
for (const msg of ["1 shell, 1 background agent still running", "1 background dynamic workflow still running"]) {
  assert.equal(look("working", claude({}, msg)), null, msg);
}
for (const bg of ["subagent:1", "shell:1,workflow:1", "teammate:2"]) {
  assert.equal(look("idle", claude({ "agent.bg": bg, "agent.wake": "off" })), null, bg);
}
// Mid-turn, and while a subagent runs, the spinner stays, whatever the labels still say.
assert.equal(look("working", claude({ "agent.bg": "shell:1" })), null);
assert.equal(look("working", claude({ "agent.wake": "off", "agent.bg": "none" }, "Running tests")), null);
// Idle: background work first, then a scheduled or message wake, then nothing.
assert.equal(text("idle", claude({ "agent.bg": "shell:2,monitor:1,mcp-task:1,cron:1", "agent.wake": "off" })),
  "Waiting on background work: 2 shells, 1 monitor, 1 MCP task");
assert.equal(text("idle", claude({ "agent.bg": "cron:1", "agent.wake": "off" })), "Idle. A scheduled prompt will wake it");
assert.equal(text("idle", claude({ "agent.bg": "none", "agent.wake": "on:1001" })), "Idle. A message will wake it");
assert.equal(look("idle", claude({ "agent.bg": "none", "agent.wake": "off" })), "stopped");
// Unknown keeps the shipped look: no labels, a lapsed wake, a garbled one, another program.
for (const labels of [undefined, {}, { "agent.wake": "off" }, { "agent.bg": "none" },
  { "agent.bg": "none", "agent.wake": "on:999" }, { "agent.bg": "none", "agent.wake": "soon" }]) {
  assert.equal(look("idle", claude(labels)), null, JSON.stringify(labels));
}
assert.equal(look("idle", { address: "t1", report: { app: "codex" }, labels: { "agent.bg": "none", "agent.wake": "off" } }), null);
assert.equal(look("idle", undefined), null);
for (const status of ["blocked", "done", "error"]) {
  assert.equal(look(status, claude({ "agent.bg": "shell:1", "agent.wake": "off" }, "1 shell still running")), null, status);
}

// Pi reports a running monitor as working, and its usual finish once it ends or is stopped.
const pi = (msg) => ({ address: "t1", report: { app: "pi", msg }, labels: {} });
assert.deepEqual(lookOf("working", pi("1 monitor still running"), 1000),
  { kind: "waiting", count: 1, text: "Waiting on background work: 1 monitor" });
assert.equal(lookOf("working", pi("2 monitors still running"), 1000).count, 2);
assert.equal(look("working", pi("session name")), null, "a running turn keeps the spinner");
for (const status of ["done", "idle"]) assert.equal(look(status, pi("session name")), null, status);
assert.equal(look("idle", { ...pi(), labels: { "agent.bg": "none", "agent.wake": "off" } }), null);

// The wrapped rows: the shipped slot is emptied and the glyph goes over it, with its words.
class Drawn {
  row(t, a, names, members) { const row = element(); row.drew = { t, status: a.status, members }; return row; }
  subRow(t, parent, kid) { const row = element(); row.drew = { t, status: kid.status }; return row; }
}
addStates(Drawn, () => 1000);
const drawn = new Drawn();
const row = (status, terminal, members = []) => {
  app.terminals = [terminal];
  return drawn.row(theme, { address: "t1", status }, {}, members);
};
const tooltip = (r) => r.kids[0]?.set.tooltip;
let r = row("working", claude({}, "1 shell still running"));
assert.equal(r.drew.status, "background", "no spinner");
assert.ok(r.set.relative && r.kids[0].set.absolute);
assert.equal(tooltip(r), "Waiting on background work: 1 shell");
r = row("idle", claude({ "agent.bg": "none", "agent.wake": "off" }), [{ status: "idle" }, { status: "working" }]);
assert.equal(r.drew.status, "idle", "the title stays muted");
assert.equal(r.drew.t.idle, "#00000000", "the shipped ring is drawn clear");
assert.deepEqual(r.drew.members.map((k) => k.status), [null, "working"]);
assert.equal(tooltip(r), "Stopped. Nothing will wake it");
r = row("working", claude({}));
assert.deepEqual([r.drew.status, r.kids.length, r.drew.t], ["working", 0, theme], "the shipped row");
app.terminals = [{ ...claude({ "agent.bg": "none", "agent.wake": "on:2000" }), address: "pi/t5" }];
const stateHelper = drawn.subRow(theme, "t1", { terminal: { address: "pi/t5" }, status: "idle" });
assert.equal(tooltip(stateHelper), "Idle. A message will wake it");

// main.js layers states over the host rows. The shipped mark, host and peek all have room.
const loaded = new LoadedList();
loaded.host = host;
loaded.changed = { t1: { at: 60000 }, [`${remote}/t1`]: { at: 60000 } };
const stateOn = (row, address) => row.kids.find(k => k.set.id === `state-${address}`);
const localIdle = { ...agent, status: "idle", pinned: true };
const idleRow = () => loaded.row(theme, localIdle, names, [{ status: "idle" }], 180000, false, true, false);
app.terminals = [claude({ "agent.bg": "none", "agent.wake": "off" })];
const inactive = idleRow();
assert.equal(inactive.set.tooltip, `${space} · ${names.detail} · ${host}`);
assert.equal(inactive.kids[0].kids[0].set.text_color, theme.muted);
assert.deepEqual(inactive.kids[0].kids[0].kids, [space], "an inactive pinned row still uses the space title");
assert.match(inactive.kids[1].kids[0].set.asset, /monitor\.svg$/);
assert.equal(inactive.kids[2].set.text_color, theme.dim, "the clear idle mark cannot hide the helper count");
assert.ok(textNodes(inactive.kids[2]).includes("1") && textNodes(inactive).includes("2m"));
assert.equal(inactive.kids.at(-2).kids[0].set.border_color, "#00000000");
assert.equal(stateOn(inactive, "t1").set.tooltip, "Stopped. Nothing will wake it");
assert.equal(loaded.rows(theme, true), "shipped rail");

const remoteAgent = { ...agent, address: `${remote}/t1`, status: "working" };
const workingRow = msg => {
  app.terminals = [{ ...claude({}, msg), address: remoteAgent.address }];
  return loaded.row(theme, remoteAgent, names, [], 180000, true, false, false);
};
const background = workingRow("2 shells still running");
assert.equal(background.set.tooltip, `${space} · ${names.detail} · ${remote}`);
assert.match(background.kids[1].kids[0].set.asset, /server\.svg$/);
assert.equal(background.kids.at(-2).kids.length, 0, "a waiting glyph replaces the spinner");
assert.equal(stateOn(background, remoteAgent.address).set.tooltip, "Waiting on background work: 2 shells");
for (const msg of ["1 background agent still running", "1 background dynamic workflow still running"]) {
  const running = workingRow(msg);
  assert.equal(stateOn(running, remoteAgent.address), undefined, msg);
  assert.match(running.kids.at(-1).kids[0].set.asset, /spinner\.svg$/, msg);
}

const detached = { address: `${remote}/t5`, name: helper.name };
app.terminals = [{ ...claude({ "agent.bg": "cron:1" }), address: detached.address }];
const nested = loaded.subRow(theme, "t1", { terminal: detached, status: "idle" }, null, new Map(), true);
const [title, oldMark, hostGlyph, peekHit, state] = nested.kids;
assert.deepEqual(title.kids, [detached.name]);
assert.equal(oldMark.set.border_color, "#00000000");
assert.ok(hostGlyph.set.absolute && hostGlyph.set.left === 8, "host stays in the left indent, away from the state mark");
assert.match(assetOf(hostGlyph), /server\.svg$/);
assert.equal(peekHit.set.tooltip, `${detached.name} · ${remote}`);
assert.equal(state.set.right, 8);
assert.equal(state.set.tooltip, "Idle. A scheduled prompt will wake it");
peekHit.set.on_click({}, eventContext);
assert.equal(app.overlays.at(-1).layout.children[0].content.props.terminal, detached.address);

// A prototype carrying the old wrappers must still render one host and one state mark after reload.
addHosts(LoadedList, withPeek);
addStates(LoadedList, () => 1000);
app.terminals = [claude({ "agent.bg": "none", "agent.wake": "off" })];
const reloaded = idleRow();
const slots = row => row.kids.map(k => [k.set.id, k.set.size, k.set.w]);
assert.deepEqual(slots(reloaded), slots(inactive), "reload does not add duplicate slots");
assert.equal(stateOn(reloaded, "t1").set.tooltip, stateOn(inactive, "t1").set.tooltip);

// Folds at every level. The list draws every descendant in one flat tree, three levels here:
// h1 > (h2 > h3 > h4), h5; h2 and h5 are h1's, and h6 is another helper of the agent.
class Tree extends ShippedList {
  row() {}
  rows(t, rail) {
    if (rail) return "shipped rail";
    const forced = this.kids.some(k => k.status === "blocked");
    const folded = Boolean(JSON.parse(storage.getItem("helpers.folded") ?? "{}").t1) && !forced;
    return [this.row(theme, { ...agent }, names, this.kids, 180000, true, folded, forced),
      ...(folded ? [] : this.kids.map(k => this.subRow(theme, "t1", k, null, this.listed, true)))];
  }
  track() { storage.setItem("helpers.folded", "{}"); } // as if every address had gone
}
addHosts(Tree, withPeek);
addStates(Tree, () => 1000);
addFolds(Tree);
addHosts(Tree, withPeek); // a reload
addStates(Tree, () => 1000);
addFolds(Tree);
const tree = new Tree();
tree.host = host;
tree.changed = { t1: { at: 60000 } };
tree.listed = new Map();
const kid = (address, lines, status = "working") => ({ terminal: { address, name: address }, status, lines });
tree.kids = [kid("h1", ["├"]), kid("h2", ["│", "├"]), kid("h3", ["│", "│", "└"]), kid("h4", ["│", "│", "", "└"]),
  kid("h5", ["│", "└"]), kid("h6", ["└"])];
app.terminals = [];
app.panes = [];
const find = (el, id) => el?.set?.id === id ? el : el?.kids?.map(k => find(k, id)).find(Boolean);
const draw = () => tree.rows(theme);
const shownIds = () => draw().slice(1).map(row => row.set.id.replace("helper-t1-", ""));
const control = address => draw().map(row => find(row, `helper-fold-${address}`)).find(Boolean);
const press = address => control(address).set.on_click({}, eventContext);
const all = ["h1", "h2", "h3", "h4", "h5", "h6"];
storage.setItem("helpers.folded", "{}");
assert.deepEqual(shownIds(), all, "below the top level helpers show until hidden");
assert.deepEqual(all.filter(a => control(a)), ["h1", "h2", "h3"], "a control on each helper with helpers");
assert.equal(control("h1").set.tooltip, "Hide helpers");
press("h3");
assert.deepEqual(shownIds(), ["h1", "h2", "h3", "h5", "h6"], "the third level folds its own");
press("h1");
assert.deepEqual(shownIds(), ["h1", "h6"]);
assert.ok(textNodes(control("h1")).includes("4"), "a folded row counts all below it");
assert.equal(control("h1").set.text_color, theme.working);
assert.equal(control("h1").set.tooltip, "Show helpers");
press("h1");
assert.deepEqual(shownIds(), ["h1", "h2", "h3", "h5", "h6"], "the choice further down is kept");
press("t1");
assert.deepEqual(shownIds(), []);
press("t1");
assert.deepEqual(JSON.parse(kept.get("helpers.folded")), { h3: true, h1: false, t1: false });
// A helper that needs you, four levels down, opens every row above it, with nothing to press.
storage.setItem("helpers.folded", '{"t1":true,"h1":true,"h2":true,"h3":true}');
tree.kids[3].status = "blocked";
assert.deepEqual(shownIds(), all);
for (const a of ["t1", "h1", "h2", "h3"]) assert.equal(control(a).set.on_click, undefined, a);
tree.kids[3].status = "working";
assert.deepEqual(shownIds(), [], "and they fold again once it no longer does");
// The control is drawn after the peek's hit area, so it is over it, and the mark stays last.
storage.setItem("helpers.folded", "{}");
const parentOf = draw()[1];
const ids = parentOf.kids.map(k => k.set?.id);
assert.ok(ids.indexOf("peek-h1") >= 0 && ids.indexOf("peek-h1") < ids.indexOf("helper-fold-h1"));
assert.equal(ids.filter(id => id === "peek-h1").length, 1);
assert.equal(parentOf.kids.at(-2).set.w, 14, "before only the absolute machine icon");
assert.equal(parentOf.set.tooltip, `h1 · ${host}`);
assert.equal(tree.rows(theme, true), "shipped rail");
// A live helper keeps its choice when the shipped list forgets it; one that is gone does not.
storage.setItem("helpers.folded", '{"h1":true,"gone":true}');
app.terminals = [{ address: "h1", state: "live" }];
tree.track([], 0);
assert.deepEqual(JSON.parse(kept.get("helpers.folded")), { h1: true });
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
for file in mod.json main.js hosts.js peek.js states.js folds.js raspberry.svg laptop.svg; do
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
