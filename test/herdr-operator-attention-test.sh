#!/usr/bin/env bash
# The operator-attention Herdr mod: parsing, ranking, alerts and the exact commands (asks.js, under
# Node), its install and layout nodes, and the setup switch. Nothing reaches a real app or akagent.
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo/test/assert.sh"
# A machine.env choice exported in this shell must not change what setup does here.
unset DOTS_HERDR_SYSTEM_TITLEBAR DOTS_HERDR_CHIP_SIDE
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
assert.equal(a.answerKind(fresh), "one");
assert.equal(a.answerKind(old), null, "no choices means Open inbox");
assert.equal(a.answerKind({ ...fresh, type: "ack" }), null);

// Exact commands, with dispatched-agent variables stripped and the revision on screen.
assert.deepEqual(a.answerCommand(fresh, "y"), ["env", ["-u", "AKAGENT_TASK_ID", "-u", "AKAGENT_EXECUTION_ID", "-u", "AGENT_INBOX_MODE",
  "akagent", "operator", "answer", "new", "--choice", "y", "--expected-revision", "2", "--format", "json"]]);
assert.deepEqual(a.answerCommand(old, "y")[1].slice(-4), ["--expected-revision", "0", "--format", "json"]);
assert.deepEqual([a.stepIndex(0, 3), a.stepIndex(2, 3), a.stepIndex(0, 3, true), a.stepIndex(0, 1, true)], [1, 0, 2, 0]);
// Why Send is off, in the order the person can act on it.
const hintFor = (value, extra) => a.sendHint(fresh, value, { sending: false, blocked: null, ...extra });
assert.equal(hintFor("y", { sending: true }), "Sending…");
assert.equal(hintFor(undefined), "Pick an answer or type a note first");
assert.equal(a.sendHint({ ...fresh, type: "text" }, " ", {}), "Type an answer first");
assert.equal(hintFor("y", { blocked: { text: "Too long" } }), "Too long");
assert.equal(hintFor("y"), undefined);
assert.equal(a.literal("  # a *b* [c](d) <e> \\ f\n  g\n"), "&#32;&#32;\\# a \\*b\\* \\[c\\]\\(d\\) \\<e\\> \\\\ f\\\n&#32;&#32;g");
assert.equal(a.literal("\n\ta\rb  \n"), "&#9;a\\\nb");
assert.deepEqual(a.dismissCommand(fresh)[1].slice(-6), ["dismiss", "new", "--expected-revision", "2", "--format", "json"]);
assert.deepEqual(a.readCommand(note)[1].slice(-5), ["ack-fyi", "--expected-revision", "note=0", "--format", "json"]);

{
// Telling the primary: one send for each newly stalled row, whatever akagent's wording does.
const dead = { task_id: "t1", kind: "execution_gone", detail: "t1-01 no_live_pane", last_activity: "a" };
const quiet = { task_id: "t2", kind: "idle", detail: "no recorded activity for 3d", last_activity: "a" };
let toTell = a.chooseTell([], [dead, quiet]);
assert.deepEqual(toTell.fresh, [dead, quiet]);
const sent = toTell.fresh.map(a.stallKey);
assert.deepEqual(a.chooseTell(sent, [{ ...dead, detail: "t1-01 hc_terminal_ended" }, { ...quiet, detail: "no recorded activity for 4d" }]).fresh, []);
toTell = a.chooseTell(sent, [quiet]);
assert.deepEqual(a.chooseTell(toTell.told, [dead, quiet]).fresh, [dead], "a stall that cleared and came back is new");
const [program, args] = a.stallNoticeCommand([{ ...dead, action: "x" }]);
assert.equal(program, "env");
assert.ok(args.includes('exec "$HOME/dev/repos/dots/bin/stall-notice" "$1"'));
assert.deepEqual(JSON.parse(args.at(-1)), [dead]);
}

// Every ask type: its flag, and what makes it ready to send.
const abc = ["a", "b", "c"].map((key) => ({ key, label: key.toUpperCase() }));
const many = { ...old, type: "multi", choices: abc, min: 0, max: 2 };
assert.equal(a.answerKind(many), "many");
assert.deepEqual(a.bounds(many), { min: 1, max: 2 });
assert.deepEqual(a.bounds({ ...many, max: 0, min: 2 }), { min: 2, max: 3 });
assert.deepEqual(a.toggle(many, ["c"], "a"), ["a", "c"], "option order");
assert.deepEqual(a.toggle(many, ["a", "c"], "b"), ["a", "c"], "nothing past the maximum");
assert.deepEqual(a.toggle(many, ["a", "c"], "a"), ["c"]);
assert.ok(!a.ready(many, []) && a.ready(many, ["a"]) && !a.ready(many, ["a", "b", "c"]));
assert.deepEqual(a.answerCommand(many, ["a", "c"])[1].slice(-7, -4), ["old", "--choices", "a,c"]);
for (const ask of [{ ...old, type: "text", choices: [] }, { ...old, type: "provide", choices: [] }, { ...old, malformed: true }]) {
  assert.equal(a.answerKind(ask), "text");
  assert.ok(!a.ready(ask, "  \n") && a.ready(ask, "yes, after CI"));
  assert.deepEqual(a.answerCommand(ask, "--yes, \"now\"")[1].slice(-6, -4), ["--text", "--yes, \"now\""]);
}
assert.equal(a.defaultText({ ...many, default: "a,b" }), "Default: A, B");
assert.equal(a.defaultText({ ...many, default: "none" }), "");
assert.match(a.defaultText({ ...fresh, default: "y", expires: "2026-01-02T00:00:00Z" }), /^Default: Yes, merge, then stop · expires /);
const bounded = a.parseList(ok({ asks: [row("m", { type: "multi", min: 1, max: 2, default: "a" })] }), now).asks[0];
assert.deepEqual([bounded.min, bounded.max, bounded.default], [1, 2, "a"]);

// Auto-close: only from something listed to nothing, at once, never while typing or sending.
const step = (state, extra) => a.autoClose(state, { open: true, count: 0, errors: [], holding: false, ...extra });
assert.ok(!step(null).close && !step(step(null).state).close, "opened while empty");
const s = step(null, { count: 2 }).state;
assert.ok(step(s).close && !step(step(s).state).close, "once, with no pause");
const held = step(s, { holding: true });
assert.ok(!held.close && step(held.state).close, "closes as soon as typing or sending ends");
assert.ok(!step(s, { count: 1 }).close);
assert.ok(!step(step(s, { errors: ["pc"] }).state, { errors: ["pc"] }).close, "a lost machine is not addressed");
assert.ok(step(step(null, { count: 1, errors: ["pc"] }).state, { errors: ["pc"] }).close);
assert.ok(!step(s, { open: false }).close && !step(step(s, { open: false }).state).close);

// One row per decision: an asker's chat question gives way to its card, found by listeners.
const chat = [{ address: "t9", state: "live", labels: { "needs.question": "ship it?" } }, { address: "pc/t9", state: "live", labels: { "needs.question": "other?" } }];
const attended = a.buildView([{ machine: null, asks: [{ ...old, from: "workflow:v1:fff" }], listeners: [{ address: "workflow:v1:fff", where: "hc t9 (s / 1)" }] }], [], chat);
assert.equal(attended.decisions[0].terminal, "t9");
assert.deepEqual(attended.questions.map((q) => q.terminal), ["pc/t9"]);
assert.equal(attended.lesser, 2);
assert.equal(a.askTerminal({ from: "workflow:v1:fff", machine: "pc" }, chat, [{ address: "workflow:v1:fff", where: "hc t9" }]), "pc/t9");
assert.equal(a.askTerminal({ from: "workflow:v1:fff" }, chat, [{ address: "workflow:v1:fff", where: "" }]), null);

assert.equal(a.cardBody("---\nid: x\noptions:\n  - y=Yes\n---\n\nBody.\n\n---\n\nMore."), "Body.\n\n---\n\nMore.");
assert.equal(a.cardBody("# No front matter\n---\nrule"), "# No front matter\n---\nrule");

// Refusals, the kill switch and an unreachable machine.
const off = a.parseList({ code: 1, stdout: 'error:\n  category: disabled\n  message: "off"\n', stderr: "" }, now);
assert.ok(off.disabled && !off.error);
assert.equal(a.errorText({ code: 1, stdout: 'error:\n  category: x\n  message: "Not answered: \\"it\\" changed"\n' }), 'Not answered: "it" changed');
assert.equal(a.errorText({ code: 1, stdout: '{"error":{"message":"stale revision"}}' }), "stale revision");
const down = a.parseList({ code: -1, stdout: "", stderr: "machine unreachable" }, now);
assert.equal(down.error, "machine unreachable");

// Merging machines, ranking and matching asks to terminals. Only blocked agents add rows.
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
assert.deepEqual(view.finished, [], "the previous panel can still read finished.length during refresh");
assert.equal(view.lesser, 6, "one nonblocking ask, chat, notice, two unread messages and one stalled task");
assert.equal(a.listed(view), 9, "unread messages share a row; completions and errors add none");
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

// A stalled row alone gives the quiet count, never the red one.
const stalledRow = { task_id: "task-9", kind: "agent_not_running", detail: "e1 foreground_changed", last_activity: "2025-12-31T01:00:00Z", action: "Inspect" };
const alone = a.buildView([{ machine: null, stalled: [stalledRow] }], [], []);
assert.deepEqual([alone.stalled.length, alone.lesser, alone.urgent], [1, 1, 0]);
const words = a.stalledText(stalledRow, now);
assert.match(words[0], /^Agent not running:/);
assert.equal(words[1], "Last recorded activity 24h ago.");
assert.equal(words.at(-1), "Task task-9");
const ended = a.stalledText({ task_id: "task-8", kind: "session_ended", detail: "e1 agent session ended", last_activity: "2025-12-31T01:00:00Z", action: "Resume that session" }, now);
assert.match(ended[0], /^Session ended: .*Resume it/);
assert.equal(ended.some((line) => line.includes("session_ended")), false);
assert.deepEqual(a.inspectArgv("task-9").slice(-4), ["akagent", "task", "inspect", "task-9"]);
// A note rides on an answer, is measured in bytes and never cut.
const noted = { id: "n", revision: 2, type: "confirm", choices: [{ key: "y", label: "yes" }] };
assert.deepEqual(a.answerCommand(noted, "y", "  only after CI\nand not Friday \n")[1].slice(-8), ["--choice", "y", "--note", "only after CI\nand not Friday", "--expected-revision", "2", "--format", "json"]);
for (const blank of [undefined, "", "  \n"]) assert.ok(!a.answerCommand(noted, "y", blank)[1].includes("--note"));
// With nothing picked, a note alone is the answer and names no choice.
assert.ok(a.ready(noted, undefined, "neither") && !a.ready(noted, undefined, " \n"));
assert.deepEqual(a.answerCommand(noted, undefined, " neither ")[1].slice(-8), ["answer", "n", "--note", "neither", "--expected-revision", "2", "--format", "json"]);
assert.ok(a.ready({ ...noted, type: "multi" }, [], "none of these"));
assert.ok(!a.answerCommand({ ...noted, type: "multi" }, [], "none of these")[1].includes("--choices"));
assert.ok(!a.ready({ ...many, min: 2 }, ["a"], "half"), "a pick below the minimum is not a note alone");
assert.match(a.sendHint({ ...many, min: 2 }, ["a"], { note: "half" }), /^Pick at least 2, or clear the picks/);
assert.equal(a.noteBlock(noted, "x".repeat(1024), 2), null);
assert.equal(a.noteBlock(noted, "x".repeat(1025), 2).kind, "long");
assert.equal(a.noteBlock(noted, "é".repeat(513), 2).text, "The note is 1026 bytes; the limit is 1024. Shorten it to send.");
assert.equal(a.noteBlock(noted, "€".repeat(341) + "a", 2), null, "exactly 1024 bytes");
assert.equal(a.noteBlock(noted, "😀".repeat(257), 2).kind, "long");
assert.equal(a.noteBlock(noted, "for the old one", 1).kind, "stale");
assert.equal(a.noteBlock(noted, " ", 1), null, "an empty note holds nothing up");

// Each decision opens the panel once: not again when revised, lost to a poll error or seen after a restart.
const ask = (id, extra) => ({ id, revision: 0, machine: null, ...extra });
const opening = a.chooseOpen([], [ask("one"), ask("two", { machine: "vps" })]);
assert.deepEqual(opening.fresh, ["/one", "vps/two"]);
assert.deepEqual(a.chooseOpen(opening.next, [ask("one", { revision: 3 }), ask("two", { machine: "vps" })]).fresh, []);
const gone = a.chooseOpen(opening.next, []);
assert.deepEqual(a.chooseOpen(gone.next, [ask("two", { machine: "vps" })]).fresh, []);
assert.deepEqual(a.chooseOpen(gone.next, [ask("one"), ask("three")]).fresh, ["/three"]);
const many500 = Array.from({ length: 600 }, (_, n) => ask(`m${n}`));
assert.deepEqual(a.chooseOpen(a.chooseOpen(opening.next, many500).next, many500).fresh, []);

// Low urgency opens nothing and makes no sound, but still counts in the bell. Raised later, it does both.
const low = ask("quiet", { urgency: "low", blocking: true });
assert.deepEqual(a.chooseOpen([], [low, ask("loud", { urgency: "normal" })]).fresh, ["/loud"]);
assert.deepEqual(a.chooseAlerts([], [low]).fresh, []);
const raised = { ...low, urgency: "high", revision: 1 };
assert.deepEqual(a.chooseOpen(a.chooseOpen([], [low]).next, [raised]).fresh, ["/quiet"]);
assert.deepEqual(a.chooseAlerts(a.chooseAlerts([], [low]).next, [raised]).fresh, [raised]);
const counted = (blocking) => a.buildView([{ machine: null, asks: a.parseList(ok({ asks: [row("q", { urgency: "low", blocking })] }), now).asks }], [], []);
assert.equal(counted(true).urgent, 1);
assert.equal(counted(false).lesser, 1);

JS
node "$tmp/run/test.js"

# The one start that reads everything, run by a real shell against a stand-in akagent.
cat > "$tmp/fake/akagent" <<'FAKE'
#!/usr/bin/env bash
[[ -z "${AKAGENT_TASK_ID-}" ]] || exit 9
[[ "$2" == threads ]] && { echo 'no threads' >&2; exit 2; }
printf '{"query":"%s %s","text":"a\\u001eb"}\n' "$1" "$2"
FAKE
chmod +x "$tmp/fake/akagent"
cat > "$tmp/run/command.js" <<'JS'
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import * as a from "./asks.js";

for (const stalled of [false, true]) {
  const [command, args] = a.pollCommand(stalled);
  const done = spawnSync(command, args, { encoding: "utf8", env: { ...process.env, AKAGENT_TASK_ID: "t" } });
  const got = a.pollResults({ code: done.status, stdout: done.stdout, stderr: done.stderr }, stalled);
  assert.deepEqual(Object.keys(got), ["list", "threads", "listeners", ...(stalled ? ["stalled"] : [])]);
  assert.equal(a.parseJson(got.list, "query"), "operator list");
  assert.equal(got.threads.code, 2);
  assert.equal(a.parseJson(got.listeners, "query"), "operator listeners");
  if (stalled) assert.equal(a.parseJson(got.stalled, "query"), "task stalled");
}
// Cut, or not started at all: every query failed, in the start's own words.
const cut = a.pollResults({ code: -1, stdout: "{}", stderr: "timed out" }, false);
assert.deepEqual(Object.values(cut).map((r) => r.stderr), ["timed out", "timed out", "timed out"]);
assert.equal(a.pollResults({ code: 0, stdout: "{}\u001e0\u001e", stderr: "" }, false).list.code, -1);

// An old reading is reported even with no error, and an error says how old the reading is.
const old = (extra) => a.buildView([{ machine: null, asks: [], good: 1000, since: 1, ...extra }], [], [], 1000 + 180_000).problems;
assert.deepEqual(old({}), [{ machine: null, text: "last good reading 3m ago: a question may be waiting", stale: true }]);
assert.equal(old({ error: "boom" })[0].text, "boom · last good reading 3m ago");
assert.match(old({ good: 0 })[0].text, /^no good reading for 3m/);
assert.deepEqual(old({ good: 1000 + 170_000 }), []);
JS
PATH="$tmp/fake:$PATH" node "$tmp/run/command.js"

# What copying a selection in the card puts on the clipboard. The app reports the source offsets of
# the first and last selected characters, so `from` and `to` are the words a selection starts and ends on.
cp "$repo/herdr/mods/operator-attention/markdown.js" "$tmp/run/"
cat > "$tmp/run/markdown.test.js" <<'JS'
import assert from "node:assert/strict";
import { markdownSlice } from "./markdown.js";

const card = `## Plan

- **Merge** the \`fix\` branch
- See [the run](https://example.com/run_1) first
  1. Open it
  2. Read *every* line

> Quoted **bold words** here

| Host | State |
|------|-------|
| alpha | up |
| beta | down |

\`\`\`sh
make verify
make install
\`\`\`

Keep snake_case_names and 2 * 3 * 4.`;
const copy = (from, to = from) => markdownSlice(card, card.indexOf(from), card.indexOf(to) + to.length);

// The whole card comes back as written.
assert.equal(markdownSlice(card, 0, card.length), card);
assert.equal(copy("Plan", "* 4."), card);
assert.equal(copy("Plan"), "## Plan");
// Inline markup, also when only part of its words is selected.
assert.equal(copy("Merge", "branch"), "- **Merge** the `fix` branch");
assert.equal(copy("erg"), "**erg**");
assert.equal(copy("fix"), "`fix`");
assert.equal(copy("the run"), "[the run](https://example.com/run_1)");
assert.equal(copy("run", "first"), "[run](https://example.com/run_1) first");
assert.equal(copy("bold"), "**bold**");
assert.equal(copy("snake_case_names", "4."), "snake_case_names and 2 * 3 * 4.");
assert.equal(copy("case"), "case");
// Lists, steps and quotes: starting or ending inside an item.
assert.equal(copy("rge", "See"), "- **rge** the `fix` branch\n- See");
assert.equal(copy("Open", "every"), "  1. Open it\n  2. Read *every*");
assert.equal(copy("it\n", "Read"), "  1. it\n  2. Read");
assert.equal(copy("Quoted", "words"), "> Quoted **bold words**");
assert.equal(copy("words** here"), "**words** here");
// Tables: one cell is its words; more is whole rows under the header.
assert.equal(copy("alp"), "alp");
assert.equal(copy("pha", "up"), "| Host | State |\n|------|-------|\n| alpha | up |");
assert.equal(copy("beta", "down"), "| Host | State |\n|------|-------|\n| beta | down |");
assert.equal(copy("State", "alpha"), "| Host | State |\n|------|-------|\n| alpha | up |");
assert.equal(copy("Host", "State"), "| Host | State |\n|------|-------|");
assert.equal(copy("words", "alpha"), "> **words** here\n\n| Host | State |\n|------|-------|\n| alpha | up |");
assert.equal(copy("down", "verify"), "| Host | State |\n|------|-------|\n| beta | down |\n\n```sh\nmake verify\n```");
// Code blocks: inside one it is the code; the whole of one or past it keeps the fences.
assert.equal(copy("verify"), "verify");
assert.equal(copy("verify", "make install"), "verify\nmake install");
assert.equal(copy("make verify", "make install"), "```sh\nmake verify\nmake install\n```");
assert.equal(copy("install", "Keep"), "```sh\nmake install\n```\n\nKeep");
assert.equal(markdownSlice("a  b", 1, 3), "");
const nested = "- Run:\n  ```\n  one\n  two\n  ```";
assert.equal(markdownSlice(nested, nested.indexOf("ne"), nested.indexOf("two") + 3), "ne\ntwo");
const listed = "x\n\n- ```sh\n  aaa\n  bbb\n  ```";
assert.equal(markdownSlice(listed, 0, listed.indexOf("aaa") + 3), "x\n\n- ```sh\n  aaa\n  ```");
const link = "See <https://example.com/a> now";
assert.equal(markdownSlice(link, link.indexOf("example"), link.length), "<example.com/a> now");
JS
node "$tmp/run/markdown.test.js"

# The row as main.js draws it, with stand-ins for the app's modules: no app or core is started.
cp "$repo/herdr/mods/operator-attention/main.js" "$repo/herdr/mods/operator-attention/markdown.js" "$tmp/run/"
for module in gpui-kit gpui-base herdr; do
  mkdir -p "$tmp/run/node_modules/$module"
  printf '{"type":"module","exports":"./index.js"}\n' > "$tmp/run/node_modules/$module/package.json"
done
cat > "$tmp/run/node_modules/gpui-kit/el.js" <<'JS'
// An element that keeps its children and accepts every other builder call.
export const el = () => {
  const node = { kids: [] };
  const self = new Proxy(node, { get: (target, name) => name in target ? target[name]
    : name === "child" ? (kid) => (target.kids.push(kid), self)
    : name === "children" ? (kids) => (target.kids.push(...kids), self)
    : name === "when" ? (on, build) => (on && build(self), self)
    : name === "on_click" ? (handler) => (target.click = handler, self)
    : name === "on_mouse_down" ? (_button, handler) => (target.down = handler, self)
    : name === "tooltip" ? (text) => (target.hint = text, self)
    : name === "border_dashed" ? () => (target.dashed = true, self)
    : name === "on_selection_change" ? (handler) => (target.select = handler, self)
    : name === "highlight_range" ? (start, end) => (target.marked = [start, end], self)
    : name === "on_action" ? (action, handler) => (target[action === "overlay.close" ? "esc" : action.endsWith("comment-selection") ? "comment" : "action"] = handler, self)
    : name === "selectable" ? (on) => (target.selects = on, self)
    : name === "on_mouse_move" ? (handler) => (target.move = handler, self)
    : name === "on_key_down" ? (handler) => (target.key = handler, self)
    : name === "track_focus" ? (handle) => (target.handle = handle, self)
    : () => self });
  return self;
};
JS
cat > "$tmp/run/node_modules/gpui-kit/index.js" <<'JS'
import { el } from "./el.js";
export class View {}
export const div = el, svg = el;
export const image = (path) => {
  const node = el();
  node.image = path;
  node.w = (width) => ((node.width = width), node);
  node.h = (height) => ((node.height = height), node);
  return node;
};
JS
cat > "$tmp/run/node_modules/gpui-base/index.js" <<'JS'
import { el } from "../gpui-kit/el.js";
export const v_flex = el, h_flex = el;
export const ScrollHandle = { new: () => { const shown = []; return { shown, scroll_to_item: (item) => shown.push(item) }; } };
// Text state as the app keeps it: every change, typed or set, emits "change".
export const TextareaState = { new: (options) => {
  let value = options?.value ?? "";
  const on = {};
  return { value: () => value, set_value: (next) => { value = next; on.change?.({}, { notify: () => {} }); },
    on: (event, handler) => { on[event] = handler; }, focus: () => on.focus?.(), blur: () => on.blur?.(), release: () => { value = undefined; } };
} };
// Shown as the app renders escaped Markdown: the words, without the escapes.
export const TextView = { markdown: (_id, body) => { const node = el(); node.markdown = body; node.child(body.replace(/\\([^\n])/g, "$1").replace(/\\\n/g, "\n")); return node; } };
export const Textarea = { new: (state) => { const node = el(); node.child(`box:${state.value()}`); return node; } };
JS
cat > "$tmp/run/node_modules/herdr/index.js" <<'JS'
const none = () => ({});
const host = (name, fallback) => (...args) => (globalThis.host?.[name] ?? fallback)(...args);
export const props = () => globalThis.host?.props, theme = none, checking = () => !globalThis.host;
export const exec = (...args) => globalThis.host.exec(...args), machines = () => globalThis.host?.machines ?? [];
export const agents = host("agents", () => []), terminals = host("terminals", () => []), hc = host("hc", none),
  watchFolder = none, run = host("run", none), shared = none, setShared = host("setShared", none), layout = host("layout", none), layoutOptions = none,
  window = none, settings = host("settings", none), notify = host("notify", none), playSound = none, setBadge = none;
export const focused = host("focused", () => null), nextCommand = host("nextCommand", () => new Promise(() => {}));
export const readTextFile = host("readTextFile", async () => null), openOverlay = host("openOverlay", none),
  closeOverlay = host("closeOverlay", none), appHome = host("appHome", () => "");
JS
cat > "$tmp/run/row.js" <<'JS'
import assert from "node:assert/strict";
import * as a from "./asks.js";
import Mod from "./main.js";

const view = new Mod();
view.init();
const text = (node) => typeof node === "string" ? [node] : (node?.kids ?? []).flatMap(text);
const row = (keys, type = "poll") => {
  const ask = { id: "q", type, kind: "decision", title: "Title", choices: keys?.map((key) => ({ key, label: key })) };
  const stdout = JSON.stringify({ asks: [ask] });
  return text(view.askRow({ ...a.parseList({ code: 0, stdout }, 0).asks[0], machine: null }, {}));
};
const label = "Action for you";
assert.deepEqual(row(["done", "later", "skip"]).slice(0, 2), [label, "Title"]);
assert.ok(row(["skip", "done", "later"]).includes(label), "option order does not matter");
for (const keys of [["done", "skip"], ["done", "later", "skip", "other"], ["y", "n"], null]) {
  assert.ok(!row(keys).includes(label), `${keys} is a decision`);
}

// Done on both machines: a pending ask still counts, but neither completion keeps the panel open.
const store = globalThis[Symbol.for("dots.operator-attention")];
const sources = store.sources;
store.connected = new Set(["pc"]);
const remote = { machine: "pc", polled: true, asks: [{ id: "q", type: "text", title: "Which build?", from: "workflow:v1:abc" }] };
sources.set("", { machine: null, polled: true });
sources.set("pc", remote);
const labels = { "dispatch.launch": "abc" };
const ran = [];
globalThis.host = {
  agents: () => [{ address: "t1", status: "done" }, { address: "pc/t1", status: "done" }],
  terminals: () => [{ address: "t1", state: "live" }, { address: "pc/t1", state: "live", labels }],
  layout: () => ({ id: "attention" }),
  run: (name, args) => ran.push([name, args]),
};
let now = 1000;
Date.now = () => now;
const bell = new Mod();
bell.part = "chip";
const pending = text(view.render({}));
assert.ok(pending.includes("Which build?") && pending.includes("Go to agent"));
assert.deepEqual(text(bell.render({})), ["1"]);
assert.deepEqual(ran, []);
// The app loses a machine before its asks are dropped, and may drop its rows before any read fails.
globalThis.host.machines = [{ name: "pc", layout: "unavailable" }];
bell.render({});
remote.asks = [];
assert.deepEqual(text(bell.render({})), []);
assert.deepEqual(ran, []);
globalThis.host.machines = [];
remote.asks = [{ id: "q", type: "text", title: "Which build?", from: "workflow:v1:abc" }];
bell.render({});
remote.asks = [];
const empty = text(view.render({}));
assert.ok(empty.includes("Nothing needs you.") && !empty.includes("FINISHED"));
// The redraw that shows nothing hides the panel: no tick, no pause.
assert.deepEqual(text(bell.render({})), []);
assert.deepEqual(ran, [["layout.hide", { id: "attention" }]]);

// Chat and a notice from the same done agent still appear, as does a failed reading elsewhere.
labels["needs.question"] = "Try again?";
remote.asks = [{ id: "n", type: "ack", title: "Build failed", from: "workflow:v1:abc" }];
sources.get("").error = "Timed out";
const shown = text(view.render({}));
assert.ok(shown.includes("Try again?") && shown.includes("Build failed"));
assert.ok(shown.some((line) => line.includes("Timed out")));
assert.deepEqual(text(bell.render({})), ["2", "?"]);
JS
node "$tmp/run/row.js"

# Keep the same cached Herdr records across core disconnects, including a blocked detached helper.
cat > "$tmp/run/reconnect.js" <<'JS'
import assert from "node:assert/strict";
import Mod from "./main.js";

const dev = "box";
const ask = { id: "q", revision: 1, type: "text", title: "Remote approval" };
const note = { id: "n", revision: 1, type: "ack", title: "Remote notice" };
const agent = { address: "box/t1", title: "Remote agent", status: "blocked", pane: "p1" };
const terminals = [
  { address: "t7", state: "live", name: "Local agent", labels: { "needs.question": "Local question" } },
  { address: "box/t2", state: "live", labels: { "needs.question": "Remote question" } },
  { address: "box/t3", state: "live", name: "Remote helper", status: "blocked", parent: "box/t1" },
];
const reply = (script, remote, asks = [ask, note]) => ({ code: 0, stdout: [
  JSON.stringify({ asks: remote ? asks : [] }), JSON.stringify({ unread: remote ? 2 : 0 }), '{"rows":[]}',
  ...(script.includes("task stalled") ? [JSON.stringify({ stalled: remote ? [{ task_id: "remote-task", kind: "agent_not_running" }] : [] })] : []),
].map((out) => `${out}\x1e0\x1e`).join("") });
let machineList = [{ name: dev, state: "connected" }], hold = false, failList = false, stale;
const timers = {}, calls = [], ran = [];
const host = globalThis.host = {
  props: { part: "chip" },
  layout: () => ({ id: "attention" }),
  machines: [{ name: dev, layout: "ready" }], // unchanged even when hc reports a disconnect
  agents: () => [agent],
  terminals: () => terminals,
  hc: async (args) => {
    assert.deepEqual(args, ["machine", "ls", "--json"]);
    return failList ? { code: 1, stdout: "" } : { code: 0, stdout: JSON.stringify({ machines: machineList }) };
  },
  exec: async (_command, args, { on }) => {
    const script = args.at(-1);
    if (!script.includes("operator list")) return { code: 1 };
    calls.push(on);
    if (on && hold) return new Promise((resolve) => { stale = () => resolve(reply(script, true, [{ ...ask, title: "Late reply" }])); });
    return reply(script, Boolean(on));
  },
  run: (...args) => ran.push(args),
};
globalThis.localStorage = { getItem: () => null, setItem() {} };
const cx = { spawn: (task) => task(cx), notify() {}, sleep: async () => {},
  timer: { every: (ms, task) => (timers[ms] ??= []).push(task) } };
const settle = () => new Promise((resolve) => setImmediate(resolve));
const bell = new Mod(); bell.init({}, cx);
const panel = new Mod();
Object.assign(panel, { part: "panel", drafts: {}, notes: {}, opens: {}, stalledOpen: true });
const text = (node) => typeof node === "string" ? [node] : (node?.kids ?? []).flatMap(text);
const read = async () => { timers[20_000][0](cx); await settle(); };
const shown = () => text(panel.render(cx));
const missing = () => {
  assert.ok(!shown().some((line) => /remote|on box/i.test(line)), shown().join(" | "));
  assert.deepEqual(text(bell.render(cx)), ["1"], "only the local question counts");
};
const back = () => {
  const lines = shown();
  for (const message of [ask.title, note.title, agent.title, "Remote question", "Remote helper", "remote-task", "2 unread messages on box", "Local question"])
    assert.ok(lines.some((line) => line.includes(message)), lines.join(" | "));
  assert.deepEqual(text(bell.render(cx)), ["2"], "the two blocked rows are urgent");
};
await settle();
back();
failList = true;
await read();
back(); // A failed query is not a disconnect.
failList = false;
hold = true;
await read();
assert.equal(typeof stale, "function");
hold = false;
for (const listed of [[{ name: dev, state: "unreachable" }], [{ name: dev, state: "needs_login" }], []]) {
  const before = calls.length;
  machineList = listed;
  await read();
  missing();
  assert.equal(calls.length, before, "no command on the disconnected machine");
}
machineList = [{ name: dev, state: "connected" }];
await read();
back();
stale();
await settle();
back();
assert.ok(!shown().includes("Late reply"), "a pre-disconnect poll cannot overwrite the new source");
// If the remote items are the only items, losing them still is not answering them.
terminals.shift();
bell.render(cx);
machineList = [];
await read();
assert.deepEqual(text(bell.render(cx)), []);
assert.ok(shown().includes("Nothing needs you."));
assert.deepEqual(ran, [], "the panel does not auto-close on machine removal");
JS
node "$tmp/run/reconnect.js"

# From the click to the hidden panel: only akagent's acceptance is waited for.
cat > "$tmp/run/accept.js" <<'JS'
import assert from "node:assert/strict";
import * as a from "./asks.js";
import Mod from "./main.js";

const ask = { id: "q", revision: 1, type: "confirm", title: "Ship?", choices: [{ key: "y", label: "Yes" }] };
let listed = [ask], unread = 0, threadsCode = 0, held = null, answer = null;
const reply = (asks, script) => ({ code: 0, stderr: "", stdout: [
  [JSON.stringify({ asks }), 0], [JSON.stringify({ unread }), threadsCode], ['{"rows":[]}', 0],
  ...(script.includes("task stalled") ? [['{"stalled":[]}', 0]] : []),
].map(([out, code]) => `${out}\x1e${code}\x1e`).join("") });
const ran = [], timers = {};
let hang = false;
globalThis.host = {
  props: { part: "chip" },
  layout: () => ({ id: "attention" }),
  run: (name) => ran.push(name),
  exec: (_command, args) => {
    if (args.includes("answer")) return new Promise((resolve) => (answer = resolve));
    const script = args.at(-1);
    if (!script.includes("operator list")) return Promise.resolve({ code: 1, stdout: "" });
    if (!hang) return Promise.resolve(reply(listed, script));
    return new Promise((resolve) => (held = (asks) => { held = null; resolve(reply(asks, script)); }));
  },
};
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
const settle = () => new Promise((resolve) => setImmediate(resolve));
const cx = { notify: () => {}, sleep: async () => {}, spawn: (task) => task(cx),
  timer: { every: (ms, task) => (timers[ms] ??= []).push(task) } };
const bell = new Mod();
bell.init(undefined, cx);
await settle();
const store = globalThis[Symbol.for("dots.operator-attention")];
const panel = new Mod();
Object.assign(panel, { part: "panel", drafts: {}, notes: {} });
const source = store.sources.get("");
const send = (row) => panel.act(row, a.answerCommand(row, "y"), cx);
const read = () => timers[10_000][0](cx);
bell.closeWhenDone();

// A read is on its way when the answer is clicked; no tick runs the answer.
hang = true;
read();
send(source.asks[0]);
await settle();
assert.ok(answer, "the click itself starts the send");
assert.deepEqual(ran, [], "not before akagent accepted");
answer({ code: 0, stdout: '{"id":"q"}' });
await settle();
assert.deepEqual(ran, ["layout.hide"], "hidden with the read still out");
// What that older read saw does not bring the ask back. The read after it is akagent's truth.
hang = false;
listed = [];
const seen = [];
globalThis.host.setShared = () => seen.push(source.asks.length);
held([ask]);
await settle();
assert.deepEqual(source.asks, []);
assert.ok(!seen.includes(1), "never listed again, not even between the two reads");
delete globalThis.host.setShared;

// A refused answer leaves the ask and the panel.
ran.length = 0;
listed = [{ ...ask, revision: 2 }];
read();
await settle();
bell.closeWhenDone();
answer = null;
send(source.asks[0]);
await settle();
answer({ code: 1, stdout: "", stderr: "stale revision" });
await settle();
assert.equal(source.asks.length, 1);
assert.deepEqual(ran, []);

// A query that failed is not an item that was addressed.
listed = [];
unread = 2;
read();
await settle();
assert.equal(source.unread, 2);
threadsCode = 1;
unread = 0;
ran.length = 0;
read();
await settle();
assert.equal(source.unread, 2);
assert.deepEqual(ran, []);
JS
node "$tmp/run/accept.js"

# A machine that does not answer: the answer is held, sent again once it is back, and never twice.
cat > "$tmp/run/held.js" <<'JS'
import assert from "node:assert/strict";
import Mod from "./main.js";

let now = 1_000_000;
Date.now = () => now;
const ask = { id: "q", type: "confirm", kind: "decision", title: "Merge?", from: "inbox:pr", revision: 2, choices: [{ key: "y", label: "Merge it" }] };
let connected = true, open = true, answer, stored = null;
const sent = [], notes = [];
const reply = (script) => ({ code: 0, stderr: "", stdout: [JSON.stringify({ asks: open ? [ask] : [] }), '{"unread":0}', '{"rows":[]}',
  ...(script.includes("task stalled") ? ['{"stalled":[]}'] : [])].map((out) => `${out}\x1e0\x1e`).join("") });
const gone = () => Promise.reject(new Error("pc is unreachable"));
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.host = {
  props: { part: "chip" },
  layout: () => ({ id: "attention" }),
  notify: (toast) => notes.push(toast.body),
  hc: async () => ({ code: 0, stdout: JSON.stringify({ machines: [{ name: "pc", state: connected ? "connected" : "unreachable" }] }) }),
  exec: async (_command, args, { on }) => {
    if (args.includes("answer")) { sent.push(args); return answer(); }
    if (args.includes("read")) {
      assert.deepEqual(args.slice(args.indexOf("message")), ["message", "read", "ans-q", "--inbox", "inbox:pr", "--format", "json"]);
      return connected ? { code: stored ? 0 : 1, stdout: stored ?? "" } : gone();
    }
    const script = args.at(-1);
    if (!script.includes("operator list")) return { code: 1, stdout: "" };
    return on && !connected ? gone() : on ? reply(script) : { code: 1, stdout: "" };
  },
};
const timers = {};
const cx = { notify() {}, stop_propagation() {}, sleep: async () => {}, spawn: (task) => task(cx), timer: { every: (ms, task) => (timers[ms] ??= []).push(task) } };
const settle = async () => { for (let i = 0; i < 3; i++) await new Promise((done) => setImmediate(done)); };
const text = (node) => typeof node === "string" ? [node] : (node?.kids ?? []).flatMap(text);
// The deepest element showing `label`: a wrapper of one button shows the same words.
const find = (node, label) => (node?.kids ?? []).map((kid) => typeof kid === "string" ? null : find(kid, label)).find(Boolean)
  ?? (node?.kids?.length && text(node).join("") === label ? node : undefined);

const bell = new Mod(); bell.init({}, cx);
await settle();
const panel = new Mod();
Object.assign(panel, { part: "panel", drafts: {}, notes: {}, opens: {} });
const store = globalThis[Symbol.for("dots.operator-attention")];
const row = () => ({ ...store.sources.get("pc").asks[0], machine: "pc" });
const shown = () => text(panel.render(cx)).join(" | ");
const wait = async (ms) => { now += ms; timers[300].forEach((work) => work(cx)); await settle(); };
const reconnect = async (up) => { connected = up; timers[20_000].at(-1)(cx); await settle(); };
const begin = async () => {
  open = true; stored = null; sent.length = 0; notes.length = 0;
  store.ui.held.clear();
  now += 300_000;
  await reconnect(true);
  store.ui.picks["pc/q@2"] = "y";
  return row();
};
const click = (card) => find(panel.askRow(card, cx), "Send").click({}, cx);
const body = (choice) => JSON.stringify({ message: { text: `akagent.answer/v1 {"ask":"q","choice":"${choice}"}` } });
const closed = () => ({ code: 1, stdout: "", stderr: 'message: "That ask is already answered or expired"' });
const accepted = () => ({ code: 0, stdout: JSON.stringify({ id: ask.id }) });

// Gone before the send: held at once, nothing run, the words kept, sent when it is back.
let card = await begin();
store.ui.texts["note:pc/q"] = { value: "after CI", revision: 2 };
await reconnect(false);
click(card);
await settle();
assert.equal(sent.length, 0);
assert.match(shown(), /pc cannot be reached; your answer is kept/);
assert.match(shown(), /Your answer: Merge it/);
assert.equal(store.ui.texts["note:pc/q"].value, "after CI");
await wait(60_000);
assert.equal(sent.length, 0, "not tried while disconnected");
answer = accepted;
await reconnect(true);
await wait(60_000);
assert.equal(sent.length, 1);
assert.equal(store.ui.held.size, 0);
assert.equal(store.ui.texts["note:pc/q"], undefined);
assert.match(notes.at(-1), /held answer was sent to pc/);

// Gone in the middle, stored without a reply: the retry finds this very answer and does not send another.
card = await begin();
answer = gone;
click(card);
await settle();
assert.equal(sent.length, 1);
assert.match(shown(), /It may already have arrived/);
const again = find(panel.askRow(card, cx), "Send");
assert.equal(again.dashed, true, "Send is off while held");
again.click({}, cx);
assert.equal(find(panel.askRow(card, cx), "Dismiss").dashed, true);
assert.equal(sent.length, 1);
open = false; stored = body("y"); answer = closed;
await wait(3000);
assert.deepEqual(sent[1], sent[0], "the same answer to the same revision");
assert.equal(store.ui.held.size, 0);
await wait(60_000);
assert.equal(sent.length, 2);

// Back again without having stored it: a second failure waits longer.
card = await begin();
answer = gone;
click(card);
await settle();
await wait(3000);
assert.equal(sent.length, 2);
await wait(3000);
assert.equal(sent.length, 2, "the wait doubles");
answer = accepted;
await wait(3000);
assert.equal(sent.length, 3);
assert.equal(store.ui.held.size, 0);

// Answered, revised or withdrawn meanwhile: say so, keep the words, send no more.
for (const [refusal, other] of [[closed, body("n")], [() => ({ code: 1, stdout: '{"error":{"message":"The ask changed since it was displayed"}}' }), null],
  [() => ({ code: 1, stdout: '{"error":{"message":"The agent withdrew that ask"}}' }), null]]) {
  card = await begin();
  answer = gone;
  click(card);
  await settle();
  open = false; stored = other; answer = refusal;
  await wait(3000);
  await reconnect(true);
  await wait(3000);
  assert.equal(sent.length, 2);
  assert.match(shown(), /Your answer was not sent: /);
  assert.match(shown(), /Your answer: Merge it/);
  assert.equal(store.ui.picks["pc/q@2"], "y");
  await wait(60_000);
  assert.equal(sent.length, 2);
  find(panel.render(cx), "Close notice").click({}, cx);
  assert.equal(store.ui.held.size, 0);
}

// Stop sending takes it out, and the pick stays.
card = await begin();
answer = gone;
click(card);
await settle();
find(panel.askRow(card, cx), "Stop sending").click({}, cx);
answer = accepted;
await wait(60_000);
assert.equal(sent.length, 1);
assert.equal(store.ui.picks["pc/q@2"], "y");
assert.notEqual(find(panel.askRow(card, cx), "Send").dashed, true);
JS
node "$tmp/run/held.js"

# A card's figure is read beside it on its machine, copied where the app draws from, and removed on close.
cat > "$tmp/run/picture.js" <<'JS'
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import * as a from "./asks.js";
import Mod from "./main.js";

assert.deepEqual(a.cardParts("Look\n\n![The page](shot.png)\n\n```\n![quoted](no.png)\n```\n![out](../up.png)"), [
  { text: "Look" }, { name: "shot.png", alt: "The page" }, { text: "```\n![quoted](no.png)\n```" },
  { name: "../up.png", alt: "out", why: "not a PNG, JPEG, WebP, GIF or SVG file beside the card" },
]);
// An image Markdown would drop is said in words; code is left alone.
assert.deepEqual(a.cardParts("See ![here](a.svg) and `![code](b.png)`"),
  [{ text: "See (Picture not shown: a.svg is not on its own line. here) and `![code](b.png)`" }]);
assert.equal(a.cardParts("![a](b.bmp)")[0].why, "not a PNG, JPEG, WebP, GIF or SVG file beside the card");

// Each type is drawn only with its own content, in proportion, no larger than its own size or the box.
const raw = (...parts) => Buffer.concat(parts.map((p) => (typeof p === "string" ? Buffer.from(p, "latin1") : Buffer.from(p)))).toString("latin1");
const u32 = (n) => [n >>> 24, (n >> 16) & 255, (n >> 8) & 255, n & 255];
const png = (w, h, ...more) => raw("\x89PNG\r\n\x1a\n", u32(13), "IHDR", u32(w), u32(h), [8, 6, 0, 0, 0], u32(0), ...more);
const gif = (w, h) => raw("GIF89a", [w & 255, w >> 8, h & 255, h >> 8]);
const jpg = (w, h) => raw([0xff, 0xd8, 0xff, 0xe0, 0, 4, 0, 0, 0xff, 0xc0, 0, 11, 8, h >> 8, h & 255, w >> 8, w & 255, 1, 1, 0x11, 0]);
const webp = raw("RIFF", u32(0), "WEBPVP8X", [10, 0, 0, 0], [0, 0, 0, 0], [99, 0, 0], [49, 0, 0]);
const svgOf = (inner, root = 'viewBox="0 0 750 140"') => `<svg xmlns="http://www.w3.org/2000/svg" ${root}>${inner}</svg>`;
for (const [name, bytes, box] of [
  ["a.png", png(1520, 660), [720, 313]],
  ["a.png", png(1200, 600, u32(9), "pHYs", u32(5669), u32(5669), [1]), [600, 300]],
  ["a.png", png(300, 1200), [90, 360]],
  ["a.gif", gif(40, 30), [40, 30]],
  ["a.jpg", jpg(200, 100), [200, 100]],
  ["a.jpeg", jpg(200, 100), [200, 100]],
  ["a.webp", webp, [100, 50]],
  ["a.webp", raw("RIFF", u32(0), "WEBPVP8 ", u32(0), [0, 0, 0, 0x9d, 1, 0x2a, 100, 0, 50, 0]), [100, 50]],
  ["a.webp", raw("RIFF", u32(0), "WEBPVP8L", u32(0), [0x2f, 99, 0x40, 12, 0]), [100, 50]],
  ["a.svg", svgOf("", 'aria-label="a > b" viewBox="0 0 700 320"'), [700, 320]],
  ["a.svg", svgOf(""), [720, 134]],
  ["a.svg", svgOf("", 'width="200px" height="100" viewBox="0 0 20 10"'), [200, 100]],
]) {
  assert.equal(a.figureProblem(name, bytes), null, name);
  assert.deepEqual(a.figureBox(name, bytes), box, name);
}
for (const name of ["a.png", "a.jpg", "a.webp", "a.gif"]) assert.match(a.figureProblem(name, svgOf("")), /^it is not a /, name);
assert.equal(a.figureProblem("a.gif", "GIF89a" + "x".repeat(2 * 1024 * 1024)), "the file is too large");
assert.equal(a.figureProblem("a.svg", svgOf(" ".repeat(512 * 1024))), "the file is too large");
for (const inner of ['<text x="1">a &amp; &#8594; b</text>', "<!-- <script> -->", '<rect fill="url(#g)"/>',
  '<style>rect { fill: url( "#g") }</style>', '<linearGradient href="#g"/>']) {
  assert.equal(a.svgProblem(svgOf(inner)), null, inner);
}
assert.equal(a.svgProblem(`<?xml version="1.0" encoding="UTF-8"?>\n${svgOf("")}\n`), null);
for (const bad of [
  ...["<script>alert(1)</script>", '<image href="/etc/passwd"/>', "<foreignObject/>", '<use href="#a"/>',
    '<a href="https://example.com"/>', '<rect onload="x"/>', '<linearGradient href="other.svg#g"/>',
    '<linearGradient xlink:href="&#47;etc"/>', '<rect fill="url(https://example.com/x)"/>',
    '<rect fill="URL(&#34;file:///x&#34;)"/>', '<style>@import "x.css";</style>',
    "<style>rect { fill: u\\72l(x) }</style>", "<style>a { fill: url(<!---->x) }</style>",
    '<marker id="m"/>', '<clipPath id="c"/>', "<![CDATA[x]]>", '<?xml-stylesheet href="x"?>', "<text>&nope;</text>", "<g>", "<rect a=1/>"].map((inner) => svgOf(inner)),
  `<!DOCTYPE svg [<!ENTITY a "aaaa">]>${svgOf("<text>&a;</text>")}`,
  svgOf("", 'viewBox="0 0 100000 10"'), svgOf("", 'width="100cm" height="10"'), svgOf("", ""),
  '<svg viewBox="nan 0 10 10"/>', '<svg viewBox="0 inf 10 10"/>', '<svg viewBox="0 0 1_0 10"/>', "<html></html>", svgOf("") + svgOf(""), "\x1f\x8b",
]) assert.equal(typeof a.svgProblem(bad), "string", bad);

const bytes = Buffer.from(png(1520, 660), "latin1");
const files = { "shot.png": bytes, "plan.svg": Buffer.from(svgOf("<rect/>")), "bad.svg": Buffer.from(svgOf("<script/>")) };
const calls = [];
globalThis.host = { appHome: () => process.argv[2], exec: async (command, args, options) => {
  calls.push([command, args, options.on]);
  const file = files[args[1].slice(args[1].lastIndexOf("/") + 1)];
  return file ? { code: 0, stdout: `${file.toString("base64")}\n`, stderr: "" } : { code: 1, stdout: "", stderr: "" };
} };
const view = new Mod();
view.props = null;
view.cards = {};
view.pictures = {};
view.pictureProblems = {};
view.pictureBoxes = {};
view.part = "card";
view.slot = "vps/q";
const ask = { id: "q", revision: 1, machine: "vps", artifact: "/c/d/card.md" };
const body = "![The page](shot.png)\n![Lost](gone.png)\n![Plan](plan.svg)\n![Bad](bad.svg)\n![Old](old.bmp)";
await view.loadPictures(ask, body, { notify: () => {} });
assert.deepEqual(calls[0], ["base64", ["-i", "/c/d/shot.png"], "vps"]);
const drawn = (node) => typeof node === "string" ? [node] : [...(node?.image ? [`image:${node.image}`] : []), ...(node?.kids ?? []).flatMap(drawn)];
const shown = drawn(view.cardView(ask, body));
const copy = "data/operator-attention-pictures/vps-q-1-shot.png";
assert.ok(shown.includes(`image:${copy}`), shown.join("|"));
for (const words of ["Picture not shown: gone.png (the file cannot be read). Lost",
  "Picture not shown: bad.svg (it has a <script> element). Bad",
  "Picture not shown: old.bmp (not a PNG, JPEG, WebP, GIF or SVG file beside the card). Old"]) {
  assert.ok(shown.some((text) => text.replace(/&#60;|\\/g, "").includes(words.replace(/[\\]/g, ""))), `${words}\n${shown.join("|")}`);
}
assert.ok(shown.includes("image:data/operator-attention-pictures/vps-q-1-plan.svg"), shown.join("|"));
assert.ok(!shown.some((text) => text.startsWith("image:") && text.includes("bad.svg")));
const sizes = (node) => [...(typeof node?.image === "string" ? [[node.width, node.height]] : []), ...(node?.kids ?? []).flatMap(sizes)];
assert.deepEqual(sizes(view.cardView(ask, body)), [[720, 313], [720, 134]]);
assert.deepEqual(readFileSync(`${process.argv[2]}/${copy}`), bytes);
await view.close();
assert.equal(existsSync(`${process.argv[2]}/${copy}`), false);
JS
node "$tmp/run/picture.js" "$tmp/run/apphome"

# The large view is sized to its text, never past 0.85, and repeats the detail only where it must.
cat > "$tmp/run/fit.js" <<'JS'
import assert from "node:assert/strict";
import * as a from "./asks.js";
import Mod from "./main.js";

const ask = { id: "c", revision: 1, kind: "decision", title: "T", detail: "Short version", artifact: "/c/card.md", choices: null };
const plain = { ...ask, artifact: "" };
const act = { ...ask, choices: ["done", "later", "skip"].map((key) => ({ key, label: key })) };
assert.equal(a.showsDetail(ask, "Body"), false);
assert.equal(a.showsDetail(ask, "Loading…"), false);
for (const [row, card] of [[ask, a.UNREADABLE], [ask, ""], [plain, undefined], [act, "Body"], [{ ...ask, kind: "approval" }, "Body"]]) {
  assert.equal(a.showsDetail(row, card), true);
}
assert.equal(a.showsDetail({ ...ask, detail: "" }, a.UNREADABLE), false);

const screen = { width: 1600, height: 1000 };
const full = { width: 0.85, height: 0.85 };
assert.deepEqual(a.dialogSize(ask, "Body", null), full, "no window size");
assert.deepEqual(a.dialogSize(ask, undefined, screen), full, "a card not read yet");
const short = a.dialogSize(ask, "One line.", screen);
assert.deepEqual(short, { width: 600 / 1600, height: 0.5 });
const longer = a.dialogSize(ask, "word ".repeat(300), screen);
assert.ok(longer.height > short.height && longer.height < 0.85, `${longer.height}`);
assert.equal(a.dialogSize(ask, "line\n".repeat(200), screen).height, 0.85);
for (const body of ["| a | b |\n| --- | --- |\n| 1 | 2 |", "```\ncode\n```", "![x](a.svg)"]) {
  assert.equal(a.dialogSize(ask, body, screen).width, 760 / 1600, body);
}
assert.deepEqual(a.dialogSize(ask, "![x](a.svg)", { width: 500, height: 300 }), full, "a small window");

// The panel reads the window and each card ahead, so that Open can size the view.
const card = "---\nid: c\n---\nOne line.";
const opened = [], tasks = [];
globalThis.host = { appHome: () => "/app", settings: () => ({ zoom: 2 }), openOverlay: (spec) => (opened.push(spec), "o1"),
  readTextFile: async (path) => (path === "/app/window.json" ? '{"bounds":[0,0,3200,2000]}' : card) };
const cx = { spawn: (work) => tasks.push(work(cx)), notify: () => {} };
const view = new Mod();
view.measure(cx);
const store = globalThis[Symbol.for("dots.operator-attention")];
const [row] = a.parseList({ code: 0, stdout: JSON.stringify({ asks: [{ id: "c", type: "confirm", kind: "decision", title: "T",
  choices: [{ key: "y", label: "Yes" }], detail: "Short version", artifact: "/c/card.md" }] }) }, 0).asks;
store.sources.set("", { machine: null, asks: [row], polled: true });
host.agents = () => [];
view.readAhead(cx);
await Promise.all(tasks);
view.openLarge(row);
assert.deepEqual([opened[0].width, opened[0].height], [600 / 1600, 0.5]);
JS
node "$tmp/run/fit.js"

# Polling against a stand-in host and clock: one try at a time, waiting longer after each failure.
cat > "$tmp/run/poll.js" <<'JS'
import assert from "node:assert/strict";
import * as a from "./asks.js";
import Mod from "./main.js";

let now = 1_000_000;
Date.now = () => now;
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
const calls = [];
const timers = [];
globalThis.host = {
  props: { part: "chip" },
  hc: async () => ({ code: 0, stdout: '{"machines":[]}' }),
  exec: (command, args) => {
    const script = args.at(-1);
    if (!script.includes("akagent operator list")) return Promise.resolve({ code: 1, stdout: "", stderr: "" });
    return new Promise((resolve) => calls.push({ at: now, stalled: script.includes("task stalled"), resolve }));
  },
};
const cx = { spawn: (work) => work(cx), timer: { every: (ms, work) => timers.push({ ms, work }) } };
const settle = () => new Promise((done) => setImmediate(done));
new Mod().init({}, cx);
const local = timers.find((t) => t.ms === 10_000);
assert.equal(timers.filter((t) => t.ms === 300_000).length, 0, "stalled rows ride on the one start");

const source = () => globalThis[Symbol.for("dots.operator-attention")].sources.get("");
const tick = async (ms = 10_000) => { now += ms; local.work(cx); await settle(); };
const answer = async (result) => { calls.at(-1).resolve(result); await settle(); };
const good = (stalled) => ({ code: 0, stderr: "", stdout: ['{"asks":[]}', '{"unread":0}', '{"rows":[]}',
  ...(stalled ? ['{"stalled":[{"task_id":"s"}]}'] : [])].map((out) => `${out}\u001e0\u001e`).join("") });
const bad = { code: -1, stdout: "", stderr: "timed out" };
const problems = () => a.buildView([source()], [], [], now).problems.map((p) => p.text);

// A start that hangs: ticks and change notices add none, and its end does not rerun it at once.
await settle();
assert.equal(calls.length, 1);
assert.ok(calls[0].stalled);
await tick();
await tick();
assert.equal(calls.length, 1, "one try in flight");
source().again = true;
await answer(bad);
assert.equal(calls.length, 1, "no immediate rerun after a failure");
assert.deepEqual(problems(), ["timed out"]);

// Failed starts: 10 s, then double, up to 2 min.
const gaps = [];
for (let failures = 1; failures <= 6; failures++) {
  const from = now;
  const before = calls.length;
  while (calls.length === before) await tick();
  gaps.push(now - from);
  await answer(bad);
}
assert.deepEqual(gaps, [10_000, 20_000, 40_000, 80_000, 120_000, 120_000]);
assert.match(problems()[0], /^timed out · no good reading for \d+m$/);

// Stalled rows are not retried with a failed reading, so a slow one cannot fail every reading.
const asked = calls.filter((c) => c.stalled).map((c) => c.at);
assert.ok(asked.length === 2 && asked[1] - asked[0] >= 299_000, `stalled asked at ${asked}`);

// Recovery resets the wait and clears the problem.
await tick(120_000);
assert.ok(!calls.at(-1).stalled);
await answer(good(false));
assert.deepEqual([source().delay, source().error, problems().length], [0, null, 0]);
await tick(300_000);
assert.ok(calls.at(-1).stalled);
await answer(good(true));
assert.equal(source().stalled.length, 1);
let before = calls.length;
await tick();
assert.equal(calls.length, before + 1);
assert.ok(!calls.at(-1).stalled, "stalled rows are read every five minutes");
await answer(good(false));
assert.equal(source().stalled.length, 1);
await tick();
await answer(bad);
assert.equal(source().delay, 10_000, "the wait starts over");

// A try cancelled midway never answers: another may start after a minute, and only it reports.
await tick();
before = calls.length;
const lost = calls.at(-1);
await tick(50_000);
assert.equal(calls.length, before);
await tick();
assert.equal(calls.length, before + 1);
lost.resolve(bad);
await settle();
assert.ok(source().busy > 0, "the replaced try leaves the lock alone");
await answer(good(calls.at(-1).stalled));
assert.deepEqual([source().busy, source().error], [0, null]);

// A change noticed during a try is read once more after it.
await tick();
source().again = true;
before = calls.length;
await answer(good(calls.at(-1).stalled));
assert.equal(calls.length, before + 1);
await answer(good(calls.at(-1).stalled));
assert.equal(source().busy, 0);

// A machine removed from Herdr is forgotten, not warned about.
const sources = globalThis[Symbol.for("dots.operator-attention")].sources;
sources.set("gone", { machine: "gone" });
timers.find((t) => t.ms === 20_000).work(cx);
await settle();
assert.ok(!sources.has("gone"));
JS
node "$tmp/run/poll.js"

# The note box and the card dialog against a stand-in host; the answer is run by a stand-in akagent.
cat > "$tmp/fake/answer" <<'FAKE'
#!/usr/bin/env bash
printf '%s\0' "$@" > "$ANSWER_ARGS"
FAKE
mkdir "$tmp/answer"
mv "$tmp/fake/answer" "$tmp/answer/akagent"
chmod +x "$tmp/answer/akagent"
cat > "$tmp/run/card.js" <<'JS'
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import * as a from "./asks.js";
import Mod from "./main.js";

const sent = [], overlays = [], closed = [], tasks = [];
// What has the keyboard, among the handles the mod made.
let keys = null;
let listening = false;
const host = (globalThis.host = {
  exec: async (command, args) => {
    if (args.includes("answer")) sent.push([command, args]);
    return { code: 0, stdout: JSON.stringify({ id: args[args.indexOf("operator") + 2] }), stderr: "" };
  },
  openOverlay: (spec) => (overlays.push(spec), "o1"),
  closeOverlay: (id) => closed.push(id),
  readTextFile: async (path) => `---\nid: x\n---\nThe whole card of ${path}`,
  nextCommand: () => (listening = true, new Promise(() => {})),
});
// Each view has its own timers and tasks; the bell's run the sends.
const views = new Map();
const context = () => {
  // The panel's wait for a palette command never ends, so it is not one of the tasks to settle.
  const own = { timers: [], notify: () => {}, spawn: (work) => {
    listening = false;
    const task = work(own);
    if (!listening) tasks.push(task);
  } };
  own.timer = { every: (ms, work) => own.timers.push(work) };
  own.focus_handle = () => {
    const handle = { focus: () => { keys = handle; }, is_focused: () => keys === handle, release: () => {} };
    return handle;
  };
  return own;
};
const cx = context();
const tick = (mod) => views.get(mod).timers.forEach((work) => work(views.get(mod)));
const settle = async () => {
  if (bell) tick(bell);
  await new Promise((done) => setImmediate(done));
  await Promise.all(tasks);
};
let bell;

const choices = [{ key: "y", label: "Yes" }, { key: "n", label: "No" }];
const asks = (rows) => a.parseList({ code: 0, stdout: JSON.stringify({ asks: rows }) }, 0).asks;
const raw = [
  { id: "q", type: "confirm", kind: "decision", title: "Ship it?", choices, detail: "The full detail", revision: 1 },
  { id: "c", type: "poll", kind: "decision", title: "With card", choices, artifact: "/c/card.md" },
];
let view = new Mod();
const source = { machine: null, asks: asks(raw), polled: true };
const publishAsks = (rows) => { source.asks = asks(rows); };
const store = globalThis[Symbol.for("dots.operator-attention")];
store.sources.set("", source);
const start = (props) => {
  host.props = props;
  const mod = new Mod(), own = context();
  views.set(mod, own);
  mod.init({}, own);
  return mod;
};

const text = (node) => typeof node === "string" ? [node] : (node?.kids ?? []).flatMap(text);
const find = (node, label) => text(node).join("") === label && node.click ? node
  : (node?.kids ?? []).map((kid) => find(kid, label)).find(Boolean);
const click = (node, label) => { const hit = find(node, label); assert.ok(hit, `no ${label}`); hit.click({}, cx); };
cx.stop_propagation = () => {};
// A press on the deepest thing showing `label`, delivered from it outwards as the app does.
const path = (node, label) => {
  for (const kid of node?.kids ?? []) {
    const found = path(kid, label);
    if (found) return [...found, node];
  }
  return (typeof node === "string" ? node : text(node).join("")) === label ? [node] : null;
};
const press = (node, label, { to } = {}) => {
  const chain = path(node, label);
  assert.ok(chain, `no ${label}`);
  let stopped = false;
  const own = { notify: () => {}, stop_propagation: () => { stopped = true; } };
  const at = { x: 10, y: 10 };
  for (const hit of chain) hit.down?.({ position: at }, own);
  if (to) for (const hit of chain) hit.move?.({ position: to, pressed_button: "left" }, own);
  for (const hit of chain) if (!stopped) hit.click?.({ click_count: 1 }, own);
};
const row = (mod, id) => mod.askRow(source.asks.find((x) => x.id === id), cx);
const boxOf = (mod, slot) => mod.notes[slot].input;
// Typing is a change of the box's own text.
const type = (mod, slot, words) => boxOf(mod, slot).set_value(words);

// Every choice row has its note box without a click.
const panel = start({ part: "panel" });
for (const id of ["q", "c"]) assert.ok(text(row(panel, id)).includes("box:"), `${id} has no note box`);
assert.ok(!find(row(panel, "q"), "Add note"));

// A half-typed note survives a refresh, a revision and a new copy of the view.
const words = `He said "no", it's $(rm -rf x) \`id\`; a && b | c > d \\ é 日本 😀 %s\nsecond line\t*`;
type(panel, "/q", words);
publishAsks([raw[1]]);
panel.syncBoxes(cx);
publishAsks(raw);
panel.syncBoxes(cx);
assert.equal(boxOf(panel, "/q").value(), words);
assert.equal(boxOf(start({ part: "panel" }), "/q").value(), words);

// A click on an ask opens it large; one on something that acts, or one that ends a drag, does not.
const opens = (label, how, id = "q") => {
  const before = overlays.length;
  press(row(panel, id), label, how);
  return overlays.length - before;
};
for (const label of ["Ship it?", "The full detail", "Note (optional with a pick; sends alone without one)"]) assert.equal(opens(label), 1, label);
assert.equal(opens("The full detail", { to: { x: 12, y: 11 } }), 1, "a shaky click is a click");
assert.equal(opens("The full detail", { to: { x: 90, y: 10 } }), 0, "a text selection");
for (const label of ["yYes", `box:${words}`, "Send", "Dismiss with note"]) assert.equal(opens(label), 0, label);
assert.equal(opens("Send", {}, "c"), 0, "a disabled button");
assert.equal(opens("Open"), 1, "Open opens once");
assert.ok(!find(row(panel, "c"), "Read card"));
panel.confirming = null;
assert.equal(store.ui.jobs.length, 1, "Send acted");
store.ui.picks = {};
store.ui.jobs.length = 0;
store.ui.busy = null;
overlays.length = 0;

// Open makes a large dialog of the same ask, which shows the same note and the detail.
click(row(panel, "q"), "Open");
assert.deepEqual([overlays[0].kind, overlays[0].mod, overlays[0].props], ["dialog", "operator-attention", { part: "card", slot: "/q" }]);
assert.ok(overlays[0].width >= 0.8 && overlays[0].height >= 0.8);
const modal = start({ ...overlays[0].props, overlay: "o1" });
let page = modal.render(cx);
for (const part of ["Ship it?", "The full detail", `box:${words}`]) assert.ok(text(page).includes(part), part);

// An ask with a card shows its snapshot.
const carded = start({ part: "card", slot: "/c" });
await settle();
assert.ok(text(carded.render(cx)).includes("The whole card of /c/card.md"));
// Behind a readable card the detail is left out; an approval keeps it.
for (const [kind, shown] of [["decision", false], ["approval", true]]) {
  publishAsks([raw[0], { ...raw[1], kind, detail: "Short version" }]);
  assert.equal(text(carded.render(cx)).includes("Short version"), shown, kind);
}
publishAsks(raw);

// The note survives the dialog opening and closing, typed on either side of it.
type(modal, "/q", `${words} from the dialog`);
click(modal.render(cx), "Close");
panel.syncBoxes(cx);
assert.equal(boxOf(panel, "/q").value(), `${words} from the dialog`);
type(panel, "/q", words);
assert.equal(boxOf(start({ part: "card", slot: "/q" }), "/q").value(), words);
assert.equal(boxOf(panel, "/q").value(), words);
closed.length = 0;

// Send without a choice is off and says why, also after the large view was opened and closed.
const sendOf = (node) => find(node, "Send");
store.ui.picks = {};
const offSend = (node, hint) => assert.deepEqual([sendOf(node).hint, sendOf(node).dashed], [hint, true]);
type(panel, "/q", "");
offSend(row(panel, "q"), "Pick an answer or type a note first");
click(start({ part: "card", slot: "/q" }).render(cx), "Close");
assert.deepEqual(store.ui.picks, {}, "opening and closing picks nothing");
offSend(row(panel, "q"), "Pick an answer or type a note first");
click(row(panel, "q"), "Send");
assert.equal(store.ui.jobs.length, 0);
closed.length = 0;
// A typed note turns Send on, and goes alone once a pick is taken back.
type(panel, "/q", "ask me tomorrow");
assert.ok(!("dashed" in sendOf(row(panel, "q"))));
click(row(panel, "q"), "yYes");
click(row(panel, "q"), "yYes");
click(row(panel, "q"), "Send");
assert.ok(store.ui.jobs[0].command[1].join(" ").includes("answer q --note ask me tomorrow --expected-revision"));
store.ui.jobs.length = 0;
store.ui.busy = null;
store.ui.picks = {};
type(panel, "/q", words);
closed.length = 0;

// Every word of the large view can be selected.
const selectable = (node, words, inside = false) => typeof node === "string" ? inside && node === words
  : (node?.kids ?? []).some((kid) => selectable(kid, words, inside || node.selects === true));
page = modal.render(cx);
const about = view.about(source.asks[0]);
for (const words of ["Ship it?", "The full detail", about]) assert.ok(selectable(page, words), words);
// An agent's words reach Markdown only escaped, so none of them turn into markup or a link.
const markup = "See [here](https://example.com) <b>now</b>";
publishAsks([{ ...raw[0], detail: markup, default: "y" }, raw[1]]);
const bodies = (node) => [...(node?.markdown ? [node.markdown] : []), ...(node?.kids ?? []).flatMap(bodies)];
page = modal.render(cx);
assert.ok(bodies(page).includes(a.literal(markup)) && !bodies(page).includes(markup));
assert.ok(selectable(page, "Default: Yes"));
publishAsks(raw);
assert.ok(selectable(carded.render(cx), "The whole card of /c/card.md"));
// Copy over the card body: bound once, and it writes the selected part's source.
{
  const nodes = (node, key) => [...(typeof node === "object" && node && key in node ? [node] : []), ...(node?.kids ?? []).flatMap((kid) => nodes(kid, key))];
  const bound = [], written = [];
  const events = { ...cx, bind_keys: (keys) => bound.push(...keys), write_to_clipboard: (text) => written.push(text) };
  const tree = carded.render(cx);
  const [body] = nodes(tree, "select"), [wrap] = nodes(tree, "action");
  const copy = () => wrap.action({}, events);
  copy();
  body.select(null, events);
  assert.deepEqual([bound, written], [[], []]);
  const at = body.markdown.indexOf("whole");
  body.select({ text: "whole", range: { start: at, end: at + 5 } }, events);
  copy();
  body.select({ text: "as shown" }, events);
  copy();
  assert.deepEqual(written, ["whole", "as shown"]);
  assert.deepEqual(bound.map((k) => [k.keystroke, k.context]), [
    ["ctrl-c", "NeedsYouCard > TextView"], ["cmd-c", "NeedsYouCard > TextView"],
    ["ctrl-alt-m", "NeedsYouCard > TextView"], ["cmd-alt-m", "NeedsYouCard > TextView"],
  ]);
}

// A blocking approval with a card sends without the card being opened; its row says it was not.
const gate = { id: "g", type: "confirm", kind: "approval", blocking: true, title: "Approve", choices, artifact: "/g/card.md" };
const unopened = (id) => text(row(panel, id)).includes("Card not opened yet");
publishAsks([...raw, gate]);
panel.syncBoxes(cx);
assert.ok(unopened("g") && !unopened("q"), "only an ask with a card says so");
offSend(row(panel, "g"), "Pick an answer or type a note first");
click(row(panel, "g"), "yYes");
assert.ok(!("hint" in sendOf(row(panel, "g"))) && !("dashed" in sendOf(row(panel, "g"))));
click(row(panel, "g"), "Send");
assert.equal(store.ui.jobs.length, 1, "sent without opening the card");
assert.ok(store.ui.jobs[0].command[1].join(" ").includes("answer g --choice y --expected-revision 0"));
assert.equal(find(row(panel, "g"), "Sending…").hint, "Sending…");
store.ui.jobs.length = 0;
store.ui.busy = null;
store.ui.picks = {};
// Reading the card takes the line away, and the panel is told to draw again.
start({ part: "card", slot: "/g" });
let redraws = 0;
host.setShared = () => redraws++;
await settle();
assert.ok(redraws > 0 && !unopened("g"));
delete host.setShared;
// A revision is a card not read yet, and nothing picked or drawn for the old one is sent for it.
click(row(panel, "g"), "yYes");
const drawnBefore = row(panel, "g");
publishAsks([...raw, { ...gate, revision: 2 }]);
assert.ok(unopened("g"));
offSend(row(panel, "g"), "Pick an answer or type a note first");
click(drawnBefore, "Send");
assert.equal(store.ui.jobs.length, 0, "the old Send sends nothing");
assert.equal(store.ui.failures["/g"], "This ask closed or changed; nothing was sent.");
store.ui.failures = {};
store.ui.picks = {};
publishAsks(raw);
panel.syncBoxes(cx);

// What is typed in the dialog shows in the panel.
type(modal, "/q", `${words}!`);
panel.syncBoxes(cx);
assert.equal(boxOf(panel, "/q").value(), `${words}!`);
type(panel, "/q", words);
modal.syncBoxes(cx);

// A revision holds the note until the person keeps it.
publishAsks([{ ...raw[0], revision: 2 }, raw[1]]);
modal.syncBoxes(cx);
click(modal.render(cx), "nNo");
assert.match(find(modal.render(cx), "Send").hint, /earlier version/);
click(modal.render(cx), "Keep note");

// An ask that closes while its dialog is open is not answered, even by a button drawn before.
page = modal.render(cx);
publishAsks([raw[1]]);
click(page, "Send");
await settle();
assert.equal(sent.length, 0);
assert.ok(text(modal.render(cx)).some((line) => line.startsWith("This ask is no longer waiting")));
assert.ok(!find(modal.render(cx), "Send"));
assert.ok(selectable(modal.render(cx), `Your unsent note: ${words}`));

// A machine that cannot be read is not reported as a closed ask.
Object.assign(source, { asks: [], error: "Unreachable" });
assert.ok(text(modal.render(cx)).some((line) => line.includes("cannot be read right now")));
delete source.error;

// The bell, which nothing closes, runs what a view sends.
bell = new Mod();
bell.part = "chip";
views.set(bell, context());
views.get(bell).timer.every(0, (own) => bell.runJobs(own));

// Sent from the dialog, the note arrives exactly as typed, and the dialog closes.
publishAsks([{ ...raw[0], revision: 2 }, raw[1]]);
modal.syncBoxes(cx);
click(modal.render(cx), "Send");
assert.equal(sent.length, 0, "the dialog runs nothing itself, so closing it now loses nothing");
await settle();
assert.equal(sent.length, 1);
const done = spawnSync(...sent[0], { env: process.env });
assert.equal(done.status, 0, String(done.stderr));
const got = readFileSync(process.env.ANSWER_ARGS, "utf8").split("\0").slice(0, -1);
assert.deepEqual(got, ["operator", "answer", "q", "--choice", "n", "--note", words, "--expected-revision", "2", "--format", "json"]);
assert.deepEqual(closed, ["o1"]);
assert.equal(store.ui.texts["note:/q"], undefined);

// Sending without a note is one click after the choice.
publishAsks(raw);
panel.syncBoxes(cx);
click(row(panel, "q"), "yYes");
click(row(panel, "q"), "Send");
await settle();
assert.ok(!sent[1][1].includes("--note"));

// A text answer survives a revision, and is held until the person keeps it.
const t = { id: "t", type: "text", kind: "decision", title: "Say", revision: 1 };
publishAsks([t]);
click(row(panel, "t"), "Write answer");
panel.drafts["/t"].input.set_value("half");
publishAsks([{ ...t, revision: 2 }]);
panel.syncBoxes(cx);
assert.equal(panel.drafts["/t"].input.value(), "half");
click(row(panel, "t"), "Send");
await settle();
assert.equal(sent.length, 2);
click(row(panel, "t"), "Keep answer");
click(row(panel, "t"), "Send");
await settle();
assert.equal(sent.length, 3);

publishAsks([{ ...t, revision: 2 }]);
panel.syncBoxes(cx);
// A text answer started in the dialog is in the panel after it closes, and the other way round.
const said = start({ part: "card", slot: "/t" });
said.drafts["/t"].input.set_value("from the dialog");
click(said.render(cx), "Close");
panel.syncBoxes(cx);
assert.equal(panel.drafts["/t"].input.value(), "from the dialog");
panel.drafts["/t"].input.set_value("half");
assert.equal(start({ part: "card", slot: "/t" }).drafts["/t"].input.value(), "half");

// A notice opens large from a click too, and "Mark read" keeps its own click.
publishAsks([{ id: "n", type: "ack", kind: "fyi", title: "A fact" }]);
const noteRow = () => panel.panel(a.buildView([source], [], []), cx);
const before = overlays.length;
press(noteRow(), "A fact");
assert.equal(overlays.length, before + 1);
press(noteRow(), "Mark read");
assert.equal(overlays.length, before + 1);
assert.equal(store.ui.jobs.length, 1);
store.ui.jobs.length = 0;
store.ui.busy = null;

// The keyboard: the palette command puts it on the first Open, Tab and Shift+Tab walk every Open,
// Esc gives it back to the pane, and closing the large view returns it to the Open it came from.
{
  const ran = [], commands = [];
  host.run = (name, args) => ran.push([name, args]);
  host.focused = () => ({ pane: "p1" });
  const idle = host.nextCommand;
  host.nextCommand = () => (listening = true, new Promise((resolve) => commands.push(resolve)));
  publishAsks([raw[0], raw[1], { id: "n", type: "ack", kind: "fyi", title: "A fact" }]);
  host.props = { part: "panel" };
  const keyed = new Mod(), own = context();
  views.set(keyed, own);
  keyed.init({}, own);
  const tree = keyed.render(own);
  assert.equal(keyed.order.length, 3);
  const handles = keyed.order.map((r) => keyed.opens[r.key]);
  const nodes = (node, test) => [...(node && typeof node === "object" && test(node) ? [node] : []), ...(node?.kids ?? []).flatMap((kid) => nodes(kid, test))];
  const buttons = nodes(tree, (n) => "handle" in n);
  assert.deepEqual(buttons.map((b) => [text(b).join(""), handles.indexOf(b.handle)]), [["Open", 0], ["Open", 1], ["Open", 2]]);
  // The index used for scrolling is that card's place among the scrolled element's children.
  const [body] = nodes(tree, (n) => n.kids.length > 2 && n.kids.some((k) => text(k).join("").startsWith("DECISIONS")));
  assert.deepEqual(keyed.order.map((r) => text(body.kids[r.item]).includes("Open")), [true, true, true]);

  commands.at(-1)("focus");
  await new Promise((done) => setImmediate(done));
  assert.equal(keys, null, "not before the palette has closed");
  tick(keyed);
  assert.equal(keys, handles[0]);
  const [{ key }] = nodes(tree, (n) => "key" in n);
  const stroke = (name, shift = false) => key({ key: name, modifiers: { shift } }, { notify: () => {}, stop_propagation: () => {} });
  const at = () => handles.indexOf(keys);
  assert.deepEqual([stroke("tab"), at(), stroke("tab"), at(), stroke("tab"), at(), stroke("tab", true), at()].filter((v) => v !== undefined), [1, 2, 0, 2]);
  assert.equal(keyed.scroll.shown.at(-1), keyed.order[2].item);

  // Enter and Space are the button's click: no mouse press, so the keyboard comes back to it.
  const before = overlays.length;
  buttons[2].click({}, cx);
  assert.equal(overlays.length, before + 1);
  const large = start({ ...overlays.at(-1).props, overlay: "o1" });
  keys = null;
  tick(keyed);
  assert.equal(keys, null, "not while the large view is open");
  await large.close();
  tick(keyed);
  assert.equal(keys, handles[2]);

  // A click leaves the keyboard with the pane it was in.
  ran.length = 0;
  press(keyed.askRow(source.asks[0], cx), "Open");
  await start({ ...overlays.at(-1).props, overlay: "o1" }).close();
  keys = null;
  tick(keyed);
  assert.deepEqual([keys, ran], [null, [["pane.focus", { pane: "p1" }]]]);

  // Esc on an Open returns to the pane; other keys and unfocused Esc are left alone.
  ran.length = 0;
  stroke("escape");
  assert.equal(ran.length, 0);
  handles[0].focus();
  stroke("a");
  stroke("escape");
  assert.deepEqual(ran, [["pane.focus", { pane: "p1" }]]);
  // A card that goes while its Open has the keyboard gives it back to the pane.
  ran.length = 0;
  handles[0].focus();
  publishAsks([raw[1]]);
  tick(keyed);
  assert.deepEqual(ran, [["pane.focus", { pane: "p1" }]]);
  keys = null;

  // Esc in a note box leaves it, in the panel and in the large view, and keeps what was typed. The
  // large view takes Esc as the app's close action, so only the next one closes it.
  publishAsks(raw);
  keyed.syncBoxes(cx);
  const note = keyed.notes["/q"];
  note.input.set_value("typed");
  note.input.focus();
  ran.length = 0;
  let stopped = 0;
  const esc = () => key({ key: "escape", modifiers: {} }, { notify: () => {}, stop_propagation: () => { stopped++; } });
  esc();
  assert.deepEqual([note.focused, note.input.value(), stopped, ran], [false, "typed", 1, []]);
  esc();
  assert.equal(stopped, 1, "no box and no Open: Esc is left alone");
  const shut = [];
  const savedCloseOverlay = host.closeOverlay;
  host.closeOverlay = (id) => shut.push(id);
  const reading = start({ part: "card", slot: "/q", overlay: "o2" });
  reading.notes["/q"].input.focus();
  const [page] = nodes(reading.render(cx), (n) => "esc" in n);
  page.esc({}, cx);
  assert.deepEqual([reading.notes["/q"].focused, reading.notes["/q"].input.value(), shut], [false, "typed", []]);
  page.esc({}, cx);
  assert.deepEqual(shut, ["o2"]);
  host.closeOverlay = savedCloseOverlay;

  // "Go to agent" from the large view keeps the keyboard with the agent.
  host.terminals = () => [{ address: "t9", state: "live", labels: { "dispatch.launch": "abc" } }];
  publishAsks([{ ...raw[0], from: "workflow:v1:abc" }]);
  tick(keyed);
  keyed.render(own);
  store.ui.back = { slot: "/q", byMouse: false, box: null, closed: false };
  const going = start({ part: "card", slot: "/q", overlay: "o1" });
  click(going.render(cx), "Go to agent");
  await going.close();
  tick(keyed);
  assert.equal(keys, null);
  assert.deepEqual(ran.at(-1), ["agent.focus", { terminal: "t9" }]);
  delete host.terminals;
  delete host.run;
  delete host.focused;
  host.nextCommand = idle;
}

// Native selection events lead to local drafts, not commands. One answer carries all the kept
// comments, while a revised card can never use comments from its predecessor.
{
  const passage = "First **bold** passage";
  const reviewed = { ...raw[1], kind: "approval", revision: 1, detail: "Another passage" };
  const cardDrafts = [reviewed, raw[0]];
  const readFile = host.readTextFile;
  host.readTextFile = async () => `# Review\n\n${passage}\n\nThird passage`;
  const execute = host.exec;
  let failing = true, acceptedResponse;
  host.exec = async (command, args) => {
    if (!args.includes("answer")) return execute(command, args);
    sent.push([command, args]);
    return failing ? { code: 1, stdout: '{"error":{"message":"Try again"}}', stderr: "" }
      : acceptedResponse ?? { code: 0, stdout: JSON.stringify({ id: args[args.indexOf("operator") + 2] }), stderr: "" };
  };
  const initialSends = sent.length;
  publishAsks(cardDrafts);
  panel.syncBoxes(cx);
  const reader = start({ part: "card", slot: "/c", overlay: "quoted-card" });
  await settle();
  const copied = [];
  const events = { ...cx, bind_keys: () => {}, write_to_clipboard: (text) => copied.push(text) };
  const nodes = (node, test) => [...(node && typeof node === "object" && test(node) ? [node] : []), ...(node?.kids ?? []).flatMap((kid) => nodes(kid, test))];
  const select = (reader, from, text, range) => {
    const tree = reader.render(cx);
    const node = nodes(tree, (n) => "select" in n && n.markdown.includes(from))[0];
    assert.ok(node, `the passage must be a selectable text view: ${from}`);
    node.select({ text, range }, events);
    return tree;
  };
  const add = () => click(reader.render(cx), "Comment on selection");
  const inputs = () => [...reader.commentBoxes.values()].map((b) => b.input);
  const take = () => click(reader.render(cx), "Send");
  type(reader, "/c", "A general note");

  select(reader, passage, "é".repeat(513));
  assert.match(find(reader.render(cx), "Comment on selection").hint, /takes 1024/);
  add();
  assert.equal(inputs().length, 0, "an overlong quote is rejected, not silently cut");

  select(reader, "Another passage", "Another passage");
  const redrawn = reader.render(cx);
  click(redrawn, "Clear");
  find(redrawn, "Comment on selection").click({}, events);
  assert.equal(inputs().length, 0, "cleared quotes cannot queue through the old button");

  select(reader, "Another passage", "Another passage");
  const beforeDetailEdit = find(reader.render(cx), "Comment on selection");
  publishAsks([{ ...reviewed, detail: "New detail, same revision" }, raw[0]]);
  beforeDetailEdit.click({}, events);
  assert.equal(inputs().length, 0, "a callback cannot move a pinned quote onto changed detail");
  assert.match(find(reader.render(cx), "Comment on selection").hint, /Select text/);
  reader.syncBoxes(cx);
  publishAsks(cardDrafts);

  const keyboardSource = select(reader, passage, "First bold passage");
  const wrapper = nodes(keyboardSource, (n) => "comment" in n && n.kids[0].markdown.includes(passage))[0];
  wrapper.comment({}, events);
  inputs()[0].set_value("First draft");
  const pointerSource = select(reader, "Another passage", "Another passage\n<plain tag>");
  const detailView = nodes(pointerSource, (n) => "select" in n && n.markdown.includes("Another passage"))[0];
  const pressedAdd = find(reader.render(cx), "Comment on selection");
  assert.ok(!("dashed" in pressedAdd), "the settled selection enables the button");
  detailView.select(null, events); // Native focus or pointer-down can clear before click and redraw.
  assert.ok(!("dashed" in find(reader.render(cx), "Comment on selection")), "clearing the native highlight does not lose the pending quote");
  add();
  pressedAdd.click({}, events); // An older click callback must not queue it again.
  assert.equal(inputs().length, 2, "the pending quote is consumed once");
  inputs()[1].set_value("Second comment");

  const third = "Third passage";
  const bodyView = nodes(reader.render(cx), (n) => "select" in n && n.markdown.includes(third))[0];
  const startOfThird = bodyView.markdown.indexOf(third);
  const endOfThird = startOfThird + third.length;
  const withBody = select(reader, third, third, { start: startOfThird, end: endOfThird });
  const bodyCopy = nodes(withBody, (n) => "action" in n && n.kids[0]?.markdown?.includes?.(third))[0];
  const tabToAdd = find(reader.render(cx), "Comment on selection");
  tabToAdd.handle.focus();
  bodyView.select(null, events);
  bodyCopy.action({}, events);
  assert.deepEqual(copied, [], "pending quote must not re-enable Markdown copy after native focus loss");
  const afterFocus = reader.render(cx);
  assert.ok(text(afterFocus).includes(`Selected quote: ${third}`));
  assert.ok(text(afterFocus).includes("Focus Comment and press Enter"));
  const quoteStops = nodes(afterFocus, (n) => "handle" in n && "key" in n).map((n) => text(n).join(""));
  assert.deepEqual(quoteStops.filter((label) => ["Clear", "Comment on selection"].includes(label)), ["Comment on selection", "Clear"]);
  assert.deepEqual(nodes(afterFocus, (n) => "marked" in n)[0].marked, [startOfThird, endOfThird]);
  tabToAdd.key({ key: "enter" }, events);
  assert.equal(inputs().length, 3);
  assert.equal(nodes(reader.render(cx), (n) => "marked" in n).length, 0, "queued comments no longer mark a pending quote");
  inputs()[2].set_value("Do not send this");
  const queued = reader.render(cx);
  assert.ok(bodies(queued).includes(a.literal("Another passage\n<plain tag>")));
  const remove = nodes(queued, (n) => "click" in n && text(n).join("") === "Remove").at(-1);
  remove.handle.focus();
  remove.key({ key: "enter" }, events);
  assert.equal(inputs().length, 2);
  inputs()[0].set_value("First edited comment");
  inputs()[1].set_value("");
  assert.match(sendOf(reader.render(cx)).hint, /Write or remove/);
  inputs()[1].set_value("é".repeat(520));
  assert.match(sendOf(reader.render(cx)).hint, /takes 1024/);
  inputs()[1].set_value("Second comment");
  assert.match(sendOf(row(panel, "c")).hint, /Open this card/);
  click(row(panel, "c"), "Send");
  assert.equal(store.ui.jobs.length, 0);
  assert.equal(sent.length, initialSends);
  assert.ok(find(reader.render(cx), "Dismiss with note"), "dismissing takes the queued comments along");

  click(reader.render(cx), "yYes");
  const changedDetail = { ...reviewed, detail: "New detail, same revision" };
  const staleSend = sendOf(reader.render(cx));
  const notClosed = closed.length;
  publishAsks([changedDetail, raw[0]]);
  staleSend.click({}, cx);
  await settle();
  assert.equal(sent.length, initialSends, "an older Send cannot attach a quote of replaced detail");
  assert.equal(closed.length, notClosed);
  assert.equal(store.ui.comments.get("/c").length, 2);

  // The detail can also change during the worker's file check, even if the file did not change.
  publishAsks(cardDrafts);
  const previousRead = host.readTextFile;
  let finishRead;
  host.readTextFile = () => new Promise((resolve) => (finishRead = resolve));
  take();
  bell.runJobs(views.get(bell));
  assert.equal(typeof finishRead, "function");
  publishAsks([changedDetail, raw[0]]);
  finishRead(await previousRead());
  await settle();
  assert.equal(sent.length, initialSends);
  assert.equal(closed.length, notClosed);
  assert.equal(store.ui.comments.get("/c").length, 2);
  assert.equal(boxOf(reader, "/c").value(), "A general note");
  host.readTextFile = previousRead;
  publishAsks(cardDrafts);

  const sendTwice = sendOf(reader.render(cx));
  sendTwice.click({}, cx);
  sendTwice.click({}, cx);
  assert.equal(store.ui.jobs.length, 1);
  await settle();
  assert.equal(sent.length, initialSends + 1);
  assert.ok(text(reader.render(cx)).includes("Try again"));
  assert.deepEqual(inputs().map((input) => input.value()), ["First edited comment", "Second comment"]);
  assert.equal(boxOf(reader, "/c").value(), "A general note");
  // When the commented card is the last item, the same acceptance closes both views without a tick.
  const hidden = [];
  const closedBefore = closed.length;
  host.layout = () => ({ id: "attention" });
  host.run = (name, args) => hidden.push([name, args]);
  store.wake = () => bell.runJobs(views.get(bell));
  store.check = () => bell.closeWhenDone();
  bell.autoCloses = true;
  publishAsks([reviewed]);
  store.check();
  let acknowledge;
  acceptedResponse = new Promise((resolve) => (acknowledge = resolve));
  failing = false;
  assert.notEqual(sendOf(reader.render(cx)).dashed, true, "a refused answer keeps its pick");
  const acceptOnce = sendOf(reader.render(cx));
  acceptOnce.click({}, cx);
  acceptOnce.click({}, cx);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(sent.length, initialSends + 2, "one commented send starts at the click");
  assert.deepEqual(hidden, [], "the panel stays open while the commented send awaits acceptance");
  assert.equal(closed.length, closedBefore);
  assert.equal(inputs().length, 2);
  assert.deepEqual(sent.at(-1)[1].slice(-10), ["answer", "c", "--choice", "y", "--note",
    "A general note\n\n> First bold passage\nComment: First edited comment\n\n> Another passage\n> <plain tag>\nComment: Second comment",
    "--expected-revision", "1", "--format", "json"]);
  acknowledge({ code: 0, stdout: '{"id":"c"}', stderr: "" });
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(hidden, [["layout.hide", { id: "attention" }]]);
  assert.deepEqual(closed.slice(closedBefore), ["quoted-card"]);
  assert.equal(store.ui.texts["note:/c"], undefined);
  assert.equal(store.ui.comments.has("/c"), false);
  acceptedResponse = undefined;
  delete store.wake;
  delete store.check;
  delete host.layout;
  delete host.run;
  publishAsks(cardDrafts);
  reader.syncBoxes(cx);
  assert.equal(inputs().length, 0);
  assert.equal(boxOf(reader, "/c").value(), "");

  select(reader, passage, "A previous version");
  add();
  inputs()[0].set_value("Old quoted comment");
  select(reader, passage, "Selection before the revision");
  const oldAdd = find(reader.render(cx), "Comment on selection");
  click(reader.render(cx), "yYes");
  const oldSend = sendOf(reader.render(cx));
  publishAsks([{ ...reviewed, revision: 2 }, raw[0]]);
  oldAdd.click({}, cx);
  oldSend.click({}, cx);
  assert.equal(store.ui.jobs.length, 0);
  reader.syncBoxes(cx);
  await settle();
  assert.ok(text(reader.render(cx)).includes("Comment 1 · earlier card, not sent"));
  assert.ok(text(reader.render(cx)).includes("Old quoted comment"));
  assert.equal(inputs()[0], null, "older revision is reviewable but not editable or sendable");
  assert.match(find(reader.render(cx), "Comment on selection").hint, /Select text/);
  assert.ok(!text(start({ part: "card", slot: "/q" }).render(cx)).includes("Old quoted comment"));
  click(reader.render(cx), "nNo");
  take();
  await settle();
  assert.equal(sent.length, initialSends + 3);
  assert.deepEqual(sent.at(-1)[1].slice(-8), ["answer", "c", "--choice", "n", "--expected-revision", "2", "--format", "json"]);

  // An older ask may list only a card path. If that file changes without a
  // revision, the bell refuses before calling answer. Reopening shows the
  // prior quote, but never silently attaches it to the replacement text.
  publishAsks([{ ...reviewed, revision: 3 }]);
  const legacy = start({ part: "card", slot: "/c" });
  await settle();
  select(legacy, passage, "First bold passage");
  click(legacy.render(cx), "Comment on selection");
  [...legacy.commentBoxes.values()][0].input.set_value("From the first file");
  click(legacy.render(cx), "yYes");
  host.readTextFile = async () => "Replacement passage";
  click(legacy.render(cx), "Send");
  await settle();
  assert.equal(sent.length, initialSends + 3);
  assert.ok(text(legacy.render(cx)).some((line) => line.includes("Nothing was sent. Close and reopen")));
  assert.equal([...legacy.commentBoxes.values()][0].input.value(), "From the first file");
  const reread = start({ part: "card", slot: "/c" });
  assert.match(sendOf(reread.render(cx)).hint, /Read the card to check/);
  await settle();
  reread.syncBoxes(cx);
  assert.ok(text(reread.render(cx)).includes("Comment 1 · earlier card, not sent"));
  click(reread.render(cx), "Send");
  await settle();
  assert.equal(sent.length, initialSends + 4);
  assert.deepEqual(sent.at(-1)[1].slice(-8), ["answer", "c", "--choice", "y", "--expected-revision", "3", "--format", "json"]);
  host.readTextFile = readFile;
  host.exec = execute;
}

// The terminal dialogs name the machine they run on, this computer included.
{
  overlays.length = 0;
  host.exec = async (command) => ({ code: 0, stdout: command === "hostname" ? "box\n" : "", stderr: "" });
  host.hc = async (args) => ({ code: 0, stdout: args[0] === "get" ? '{"state":"live","address":"t8"}' : '{"address":"t9"}', stderr: "" });
  for (const machine of [null, "pi"]) {
    view.openInbox(machine, context());
    view.inspect({ task_id: "task-9", machine }, context());
    await settle();
  }
  assert.deepEqual(overlays.map((o) => o.layout.children[0].content.props.title).sort(), [
    "Operator inbox on box", "Operator inbox on pi", "akagent task inspect task-9 on box", "akagent task inspect task-9 on pi"]);
}
JS
PATH="$tmp/answer:$PATH" ANSWER_ARGS="$tmp/answer/args" node "$tmp/run/card.js"

# A note and comments on every card: what is sent, to an akagent that takes comments and to an older
# one, and what the large view draws and lets the operator pick.
cp "$repo/herdr/mods/operator-attention/markdown.js" "$tmp/run/"
cat > "$tmp/run/words.js" <<'JS'
import assert from "node:assert/strict";
import * as a from "./asks.js";
import { blocks, plainWords, segments } from "./markdown.js";

const now = 0;
const parse = (rows, extra) => a.parseList({ code: 0, stdout: JSON.stringify({ asks: rows, ...extra }) }, now).asks;
const ok = (body) => ({ code: 0, stdout: JSON.stringify(body), stderr: "" });
const choices = [{ key: "y", label: "Yes" }];
const rows = [{ id: "f", type: "ack", kind: "fyi", title: "Done", from: "a" }, { id: "t", type: "text", title: "Which?", from: "a" },
  { id: "c", type: "confirm", title: "Ship?", choices, from: "a" }];
const [fyi, typed, confirm] = parse(rows, { answer_comments: true });
const [oldFyi, oldText] = parse(rows);
const words = [{ quote: "first line\nsecond", text: " why? " }];
const tail = (command, from) => command[1].slice(command[1].indexOf(from));

assert.ok(a.commentable(fyi) && a.commentable(typed) && a.commentable(confirm));
assert.deepEqual(tail(a.answerCommand(fyi, undefined, " seen ", words), "answer"), ["answer", "f", "--note", "seen",
  "--comment", '{"quote":"first line\\nsecond","text":"why?"}', "--expected-revision", "0", "--format", "json"]);
assert.deepEqual(tail(a.answerCommand(typed, "", "no idea"), "answer").slice(0, 4), ["answer", "t", "--note", "no idea"]);
assert.deepEqual(tail(a.answerCommand(typed, "this", "", words), "answer").slice(0, 5), ["answer", "t", "--text", "this", "--comment"]);
assert.ok(a.ready(fyi, undefined, "x") && a.ready(typed, "", "x") && !a.ready(oldText, "", "x") && !a.ready(oldFyi, undefined, "x"));
assert.equal(a.dismissCommand(confirm).includes("--note"), false);
const dismissed = a.dismissCommand(confirm, "not now", words);
assert.ok(a.carriesWords(dismissed) && !a.carriesWords(a.dismissCommand(confirm)) && !a.carriesWords(a.readCommand(fyi)));
assert.equal(a.storedAnswerCommand(confirm, dismissed)[1].includes("dis-c"), true);
assert.equal(a.storedAnswerCommand(confirm)[1].includes("ans-c"), true);
assert.equal(a.answerWords(confirm, dismissed), "Dismissed · Note: not now · Comment: why?");

// What akagent stores for those words counts as the same answer; anything else does not.
const rendered = "not now\n\n> first line\n> second\nComment: why?";
const stored = (body) => ok({ message: { text: `akagent.answer/v1 ${JSON.stringify(body)}` } });
const kept = { ask: "c", note: rendered, comments: [{ quote: "first line\nsecond", text: "why?" }], dismissed: true };
assert.ok(a.sameAnswer(stored(kept), dismissed));
assert.ok(!a.sameAnswer(stored({ ...kept, comments: [{ quote: "first line\nsecond", text: "other" }] }), dismissed));
assert.ok(!a.sameAnswer(stored({ ...kept, dismissed: false }), dismissed));
// A note that looks like a flag is still a note.
assert.equal(a.answerWords(confirm, a.answerCommand(confirm, "y", "--text")), "Yes · Note: --text");

// An older akagent: the comments ride in the note, and a notice takes neither.
assert.deepEqual(tail(a.dismissCommand(oldText, "not now", words), "dismiss").slice(0, 4), ["dismiss", "t", "--note", rendered]);
assert.match(a.noteBlock(oldFyi, "x", 0).text, /too old to take a note on a notice/);
assert.equal(a.noteBlock(oldFyi, "", 0), null);

// Every limit says its size; nothing is cut.
const many = (n, quote, text) => Array.from({ length: n }, () => ({ quote, text }));
assert.equal(a.noteBlock(fyi, "", 0, many(1, "q".repeat(2048), "t".repeat(1024))), null);
assert.match(a.noteBlock(fyi, "n".repeat(1025), 0).text, /1025 bytes; the limit is 1024/);
assert.match(a.noteBlock(fyi, "", 0, many(21, "q", "t")).text, /21 comments; the limit is 20/);
assert.match(a.noteBlock(fyi, "", 0, many(1, "q".repeat(2049), "t")).text, /2049 bytes; the limit is 2048/);
assert.match(a.noteBlock(fyi, "", 0, many(1, "q", "é".repeat(513))).text, /1026 bytes; the limit is 1024/);
assert.match(a.noteBlock(fyi, "", 0, many(3, "q".repeat(2000), "t")).text, /6003 bytes; the limit is 5120/);

// The blocks of a card, what can be picked in each and the words it shows.
const body = "# Head **bold**\n\nA [link](http://x/y) and `a_b`,\nwrapped.\n\n- one\n- two\n  more\n\n  still two\n- three\n\n| A | B |\n|---|---|\n| 1 | *2* |\n| 3 | 4 |\n\n```\ncode **kept**\n```\n> quoted";
assert.deepEqual(blocks(body).flatMap((b) => b.points.map((p) => p.quote)),
  ["Head bold", "A link and a_b, wrapped.", "one", "two more  still two", "three", "1 | 2", "3 | 4", "code **kept**", "quoted"]);
assert.equal(plainWords("1. keep \\*this\\* <b>tag</b>"), "1. keep *this* <b>tag</b>");
// A comment in the middle of a list is drawn after the whole list, so the list is never cut.
const list = "Intro\n\n1. a\n\n2. b\n\nAfter";
const cut = segments(list, [{ at: list.indexOf("a") }], (e) => e.at);
assert.deepEqual(cut.map((p) => [p.text, p.entries.length]), [["Intro\n\n1. a\n\n2. b", 1], ["After", 0]]);
assert.equal(list.slice(cut[1].start), "After");
assert.deepEqual(segments(list, [], () => 0), [{ start: 0, text: list, entries: [] }]);
// Code is quoted as written, a fence in a list adds no items, and nothing empty can be picked.
const quotes = (source) => blocks(source).flatMap((b) => b.points.map((p) => p.quote));
assert.deepEqual(quotes("Run:\n\n    rm -rf *tmp* __pycache__"), ["Run:", "rm -rf *tmp* __pycache__"]);
assert.deepEqual(quotes("1. Run:\n\n   ```yaml\n   - drop: all\n     - keep: *none*\n   ```\n2. Then"),
  ["1. Run:\n- drop: all\n  - keep: *none*", "2. Then"]);
// A quote is sent trimmed, as akagent stores it, so a delivered reply is recognized.
const cell = a.answerCommand(fyi, undefined, "", [{ quote: " | yes ", text: "ok" }]);
assert.ok(a.sameAnswer(stored({ ask: "f", note: "> | yes\nComment: ok", comments: [{ quote: "| yes", text: "ok" }] }), cell));
JS
node "$tmp/run/words.js"

cat > "$tmp/run/every.js" <<'JS'
import assert from "node:assert/strict";
import * as a from "./asks.js";
import Mod from "./main.js";

const sent = [];
let down = false;
const host = (globalThis.host = {
  exec: async (command, args) => {
    if (args[0] !== "true" && (args.includes("operator") || args.includes("message"))) sent.push(args.slice(args.indexOf("akagent") + 1));
    if (down) throw new Error("timed out");
    return { code: 0, stdout: JSON.stringify({ id: args[args.indexOf("operator") + 2] }), stderr: "" };
  },
  readTextFile: async () => "First paragraph.\n\n- item one\n- item two\n\nLast.",
  openOverlay: () => "o", closeOverlay: () => {},
  // The panel's wait for a palette command never ends, so it is not one of the tasks to settle.
  nextCommand: () => (listening = true, new Promise(() => {})),
});
let listening = false;
let keys = null;
const cx = { notify: () => {}, stop_propagation: () => {}, timer: { every: () => {} },
  spawn: (work) => { listening = false; const task = work(cx); if (!listening) tasks.push(task); },
  bind_keys: () => {},
  focus_handle: () => { const handle = { focus: () => { keys = handle; }, is_focused: () => keys === handle, release: () => {} }; return handle; } };
const tasks = [];
const settle = async () => { bell.runJobs(cx); await new Promise((done) => setImmediate(done)); await Promise.all(tasks); };

const store = globalThis[Symbol.for("dots.operator-attention")];
const rows = [{ id: "f", type: "ack", kind: "fyi", title: "Finding", from: "w", artifact: "/c/card.md", revision: 1 },
  { id: "p", type: "ack", kind: "fyi", title: "Plain", from: "w", detail: "Step one\nStep two" }];
const asks = () => a.parseList({ code: 0, stdout: JSON.stringify({ asks: rows, answer_comments: true }) }, 0).asks;
const source = { machine: null, asks: asks(), polled: true, answered: [] };
store.sources.set("", source);
const start = (props) => { host.props = props; const mod = new Mod(); mod.init({}, cx); return mod; };
const bell = new Mod();
const text = (node) => typeof node === "string" ? [node] : (node?.kids ?? []).flatMap(text);
const nodes = (node, test) => [...(node && typeof node === "object" && test(node) ? [node] : []), ...(node?.kids ?? []).flatMap((kid) => nodes(kid, test))];
const find = (node, label) => nodes(node, (n) => "click" in n && text(n).join("") === label)[0];
const click = (node, label) => { const hit = find(node, label); assert.ok(hit, `no ${label}`); hit.click({}, cx); };

// A notice in the panel has a note box; plain reading stays silent, a note is sent.
const panel = start({ part: "panel" });
const notice = (id) => panel.answerParts(source.asks.find((x) => x.id === id), cx, "note");
const drawn = (id) => ({ kids: [...notice(id).fields, ...notice(id).buttons] });
assert.ok(text(drawn("f")).includes("box:"));
click(drawn("f"), "Mark read");
await settle();
assert.deepEqual(sent.at(-1).slice(0, 2), ["operator", "ack-fyi"]);
source.asks = asks();
panel.notes["/f"].input.set_value("good to know");
click(drawn("f"), "Send and mark read");
await settle();
assert.deepEqual(sent.at(-1).slice(0, 5), ["operator", "answer", "f", "--note", "good to know"]);

// The large view: pick a list item by keyboard, comment on it, and send it alone.
source.asks = asks();
const reader = start({ part: "card", slot: "/f" });
await Promise.all(tasks);
click(reader.render(cx), "Comment on a block");
const picks = () => nodes(reader.render(cx), (n) => "key" in n && "click" in n && "handle" in n);
const points = () => reader.picking.points.map((p) => p.quote);
assert.deepEqual(points(), ["First paragraph.", "item one", "item two", "Last."]);
const press = (i, key) => picks().filter((n) => reader.picking.handles.includes(n.handle))[i].key({ key }, cx);
press(0, "down");
press(1, "down");
assert.ok(reader.picking.handles[2].is_focused(), "arrows move the pick");
press(2, "enter");
assert.equal(reader.picking, null);
const entry = store.ui.comments.get("/f")[0];
assert.equal(entry.quote, "item two");
reader.commentBoxes.get(entry).input.set_value("why two?");
const markdown = () => nodes(reader.render(cx), (n) => "select" in n && typeof n.markdown === "string").map((n) => n.markdown);
assert.deepEqual(markdown(), ["First paragraph.\n\n- item one\n- item two", "Last."], "the comment sits under its list");
assert.ok(text(reader.render(cx)).includes("Comment 1"));
// The machine does not answer: the words are kept, and a comment edited meanwhile stays after the send.
down = true;
click(reader.render(cx), "Send and mark read");
await settle();
assert.ok(store.ui.held.has("/f"));
assert.deepEqual(sent.at(-1).slice(0, 5), ["operator", "answer", "f", "--comment", '{"quote":"item two","text":"why two?"}']);
Object.assign(source, { asks: asks(), error: null });
reader.commentBoxes.get(entry).input.set_value("why two, really?");
down = false;
store.ui.held.get("/f").next = 0;
bell.retryHeld(cx);
await new Promise((done) => setImmediate(done));
await Promise.all(tasks);
assert.equal(store.ui.held.size, 0);
assert.deepEqual(store.ui.comments.get("/f").map((c) => c.text), ["why two, really?"]);
store.ui.comments.clear();

// A panel row sends nothing while a comment of any version waits, and what is typed after Send stays.
const old = { key: "/p@0", path: null, body: null, id: 99, quote: "Step one", text: "about the old one", where: { part: "detail", at: 0 } };
store.ui.comments.set("/p", [old]);
Object.assign(source, { asks: asks(), error: null });
const row = () => ({ kids: panel.answerParts(source.asks[1], cx, "note").buttons });
assert.ok(find(row(), "Send and mark read").dashed);
store.ui.comments.delete("/p");
panel.syncBoxes(cx);
panel.notes["/p"].input.set_value("sent words");
click(row(), "Send and mark read");
panel.notes["/p"].input.set_value("sent words, and more");
store.ui.texts["note:/p"] = { value: "sent words, and more", revision: 0 };
await settle();
assert.equal(store.ui.texts["note:/p"].value, "sent words, and more");
delete store.ui.texts["note:/p"];

// Without a card the detail lines take comments, and a line comment sits under its line.
Object.assign(source, { asks: asks(), error: null });
const plain = start({ part: "card", slot: "/p" });
click(plain.render(cx), "Comment on a block");
assert.deepEqual(plain.picking.points.map((p) => p.quote), ["Step one", "Step two"]);
plain.pick(plain.picking.points[0], cx);
const detail = nodes(plain.render(cx), (n) => "select" in n && typeof n.markdown === "string").map((n) => n.markdown);
assert.deepEqual(detail, [a.literal("Step one"), a.literal("Step two")]);
assert.ok(find(plain.render(cx), "Send and mark read").dashed, "an empty comment holds the send");
click(plain.render(cx), "Remove");
assert.ok(find(plain.render(cx), "Mark read"));
JS
node "$tmp/run/every.js"

# The mod is complete: every relative import is a file the installer copies.
app=$tmp/app
mkdir -p "$app/layouts"
HERDR_APP_HOME="$app" "$repo/herdr/install-mod.sh" operator-attention >/dev/null
for file in mod.json main.js asks.js markdown.js bell.svg; do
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
layout() { PATH="$tmp/fake:$PATH" FAKE_APP="$app" DOTS_HERDR_CHIP_SIDE="${side-right}" python3 "$repo/herdr/ensure-layout.py" "$app" "$@"; }

original='{"id":"root","cloned_from":{"name":"main"},"type":"column","children":[{"id":"tabs","type":"block","size":{"px":46},"window_drag":true},{"id":"sheet","type":"row","children":[{"id":"main","type":"block"},{"id":"panel","type":"block","hidden":true}]}]}'
printf '%s\n' "$original" > "$app/layouts/personal.json"
printf '{"id":"root","type":"row","children":[]}\n' > "$app/layouts/main.json"
same() { [[ "$(jq -S -c . "$app/layouts/personal.json")" == "$(jq -S -c . <<<"$1")" ]]; }
bar() { jq -c '.children[0] | [.id, .type, .size.px, [.children[] | [.id, .size]]]' "$app/layouts/personal.json"; }
placed='["attention-bar","row",46,[["tabs",{"weight":1}],["attention-chip",{"px":56}]]]'

# Not running, or a shipped layout shown: nothing changes.
layout --attention >/dev/null
printf main > "$app/.shown"
layout --attention >/dev/null
same "$original" || assertion_failed 'changed a layout that is not shown'

printf personal > "$app/.shown"
layout --attention >/dev/null
[[ "$(bar)" == "$placed" ]] || assertion_failed "indicator not in the top bar: $(bar)"
[[ "$(jq -c '[.children[1].children[].id]' "$app/layouts/personal.json")" == '["main","panel","attention"]' ]] || assertion_failed 'panel not after panel'
[[ "$(jq -c '.children[1].children[2].hidden' "$app/layouts/personal.json")" == true ]] || assertion_failed 'panel not hidden'
before=$(cksum "$app/layouts/personal.json")
out=$(layout --attention)
[[ -z "$out" && "$before" == "$(cksum "$app/layouts/personal.json")" ]] || assertion_failed "second run changed the layout: $out"

[[ "$(jq -c .options.attention_auto_close.default "$app/layouts/personal.json")" == true ]] || assertion_failed 'auto-close option not on by default'
[[ "$(jq -c .options.attention_auto_open.default "$app/layouts/personal.json")" == true ]] || assertion_failed 'auto-open option not on by default'
[[ "$(jq -c .options.attention_stall_notice.default "$app/layouts/personal.json")" == true ]] || assertion_failed 'stall notice not on by default'
jq 'del(.options.attention_auto_open) | .options.attention_auto_close.default = false' "$app/layouts/personal.json" > "$tmp/upgraded"
cp "$tmp/upgraded" "$app/layouts/personal.json"
layout --attention >/dev/null
[[ "$(jq -c '[.options.attention_auto_close.default, .options.attention_auto_open.default]' "$app/layouts/personal.json")" == '[false,true]' ]] || assertion_failed 'upgrade did not add only the new option'
jq '.options.attention_auto_close.default = true' "$app/layouts/personal.json" > "$tmp/upgraded"
cp "$tmp/upgraded" "$app/layouts/personal.json"

# Off macOS the chip sits left of the tab bar, clear of its window buttons.
cp "$app/layouts/personal.json" "$tmp/kept"
printf '%s\n' "$original" > "$app/layouts/personal.json"
side=left layout --attention >/dev/null
[[ "$(jq -c '[.children[0].children[].id]' "$app/layouts/personal.json")" == '["attention-chip","tabs"]' ]] || assertion_failed 'indicator not left of the tabs'
side=left layout --remove-attention >/dev/null
same "$original" || assertion_failed 'left-side removal changed more than our nodes'
cp "$tmp/kept" "$app/layouts/personal.json"

# Windows (the platform faked, so this also runs on macOS): the side follows the title bar.
on() {
  local platform=$1
  shift
  PATH="$tmp/fake:$PATH" FAKE_APP="$app" python3 -c 'import runpy, shutil, subprocess, sys, tempfile
sys.platform, script = sys.argv[1], sys.argv[2]
sys.argv = sys.argv[2:]
runpy.run_path(script, run_name="__main__")' "$platform" "$repo/herdr/ensure-layout.py" "$app" "$@"
}
order() { jq -c '[.. | objects | select(.id == "attention-bar") | .children[].id]' "$app/layouts/personal.json"; }
titlebar() { jq -r '.titlebar // "system"' "$app/layouts/personal.json"; }
frameless=$(jq -c '.titlebar = "none"' <<<"$original")
printf '%s\n' "$original" > "$app/layouts/personal.json"
on win32 --attention >/dev/null
[[ "$(order)" == '["tabs","attention-chip"]' ]] || assertion_failed "with a title bar: $(order)"
printf '%s\n' "$frameless" > "$app/layouts/personal.json"
on linux --attention >/dev/null
[[ "$(order)" == '["attention-chip","tabs"]' && "$(titlebar)" == none ]] || assertion_failed "without a title bar: $(order)"
# Opted in: the title bar comes on and our old placement moves, once.
jq '.children[0].children |= [{"id":"nav-history","type":"block","content":{"mod":"nav-history"}}] + .' \
  "$app/layouts/personal.json" > "$tmp/old"
cp "$tmp/old" "$app/layouts/personal.json"
DOTS_HERDR_SYSTEM_TITLEBAR=1 on darwin --attention >/dev/null
cmp -s "$tmp/old" "$app/layouts/personal.json" || assertion_failed 'changed the macOS layout'
DOTS_HERDR_SYSTEM_TITLEBAR=1 on linux --attention >/dev/null
[[ "$(order)" == '["nav-history","tabs","attention-chip"]' && "$(titlebar)" == system ]] || assertion_failed "opt-in: $(order)"
[[ "$(jq -c '.children[0].window_drag' "$app/layouts/personal.json")" == true ]] || assertion_failed 'lost the drag area'
cp "$app/layouts/personal.json" "$tmp/moved"
for opt in 1 ''; do
  out=$(DOTS_HERDR_SYSTEM_TITLEBAR=$opt on linux --attention)
  [[ -z "$out" ]] && cmp -s "$tmp/moved" "$app/layouts/personal.json" || assertion_failed "a later run changed it: $out"
done
# A forced side and a chip the person moved stay.
cp "$tmp/old" "$app/layouts/personal.json"
DOTS_HERDR_CHIP_SIDE=left DOTS_HERDR_SYSTEM_TITLEBAR=1 on linux --attention >/dev/null
[[ "$(order)" == '["nav-history","attention-chip","tabs"]' ]] || assertion_failed "forced left: $(order)"
jq 'del(.titlebar) | .children[0].children |= [.[1], .[0], .[2]]' "$tmp/old" > "$tmp/user"
cp "$tmp/user" "$app/layouts/personal.json"
on linux --attention >/dev/null
cmp -s "$tmp/user" "$app/layouts/personal.json" || assertion_failed "moved the person's chip"
on linux --remove-attention >/dev/null
[[ "$(order)" == '["nav-history","tabs"]' ]] || assertion_failed "not removed from the title bar layout: $(order)"
cp "$tmp/kept" "$app/layouts/personal.json"

# Moved or edited nodes are kept.
jq '.children[0].children[1].size.px = 80 | .children[1].children[2].size.px = 500' "$app/layouts/personal.json" > "$tmp/edited"
cp "$tmp/edited" "$app/layouts/personal.json"
layout --attention >/dev/null
cmp -s "$tmp/edited" "$app/layouts/personal.json" || assertion_failed 'overwrote moved or edited nodes'

# Removal takes the nodes out, then the mod, and leaves the rest equal.
HERDR_APP_HOME="$app" "$repo/herdr/install-mod.sh" operator-attention remove >/dev/null
[[ ! -e "$app/mods/operator-attention" ]] || assertion_failed 'mod not removed'
same "$original" || assertion_failed "removal changed more than our nodes: $(<"$app/layouts/personal.json")"

# An install with the floating pill, even a moved one, moves to the bar.
jq '.children[1].floating = [{"id":"attention-pill","content":{"mod":"operator-attention","props":{"part":"pill"}},"edge":"top"},{"id":"other","content":{"mod":"board"}}]' \
  <<<"$original" > "$app/layouts/personal.json"
layout --attention >/dev/null
[[ "$(bar)" == "$placed" ]] || assertion_failed "old install not migrated: $(bar)"
[[ "$(jq -c '[.children[1].floating[].id]' "$app/layouts/personal.json")" == '["other"]' ]] || assertion_failed 'old pill left, or another float lost'

# Without a tab bar to sit in, the old pill stays rather than nothing.
jq 'del(.children[0]) | .children[0].floating = [{"id":"attention-pill","content":{"mod":"operator-attention"}}]' <<<"$original" > "$app/layouts/personal.json"
layout --attention >/dev/null
[[ "$(jq -c '.children[0].floating[0].id' "$app/layouts/personal.json")" == '"attention-pill"' ]] || assertion_failed 'dropped the pill with nowhere to put the indicator'
printf '%s\n' "$original" > "$app/layouts/personal.json"

# Setup: mod, nodes and hook by default; nothing with the opt-out or without the app.
# On macOS, stand in for an already installed font cask instead of calling real Homebrew.
printf '#!/usr/bin/env bash\n[[ "$*" == "list --cask font-hack-nerd-font" ]]\n' > "$tmp/fake/brew"
chmod +x "$tmp/fake/brew"
setup() {
  env -i DOTS_HERDR_CHIP_SIDE=right PATH="$tmp/fake:$PATH" HOME="$tmp/home" DOTS_REPO="$repo" HERDR_APP_HOME="$app" FAKE_APP="$app" "$@" \
    bash -c 'source "$DOTS_REPO/setup/herdr.sh"' >/dev/null 2>&1
}
printf '{}\n' > "$app/settings.json"
setup DOTS_HERDR_ATTENTION=0
[[ ! -e "$app/mods/operator-attention" ]] || assertion_failed 'installed despite the opt-out'
[[ ! -e "$tmp/home/.claude" ]] || assertion_failed 'question hook installed despite the opt-out'
! grep -q attention "$app/layouts/personal.json" || assertion_failed 'layout nodes despite the opt-out'
setup HERDR_APP_HOME="$tmp/no-app"
[[ ! -e "$tmp/no-app" && ! -e "$tmp/home/.claude" ]] || assertion_failed 'installed something without the app'
setup
[[ -f "$app/mods/operator-attention/mod.json" ]] || assertion_failed 'not installed by default'
[[ -L "$tmp/home/.claude/hooks/herdr-question.py" ]] || assertion_failed 'no question hook by default'
# The title bar opt-in comes from machine.env, on any platform but macOS.
if [[ "$(uname)" != Darwin ]]; then
  cp "$app/layouts/personal.json" "$tmp/before-optin"
  jq '.titlebar = "none"' "$tmp/before-optin" > "$app/layouts/personal.json"
  setup
  [[ "$(jq -r .titlebar "$app/layouts/personal.json")" == none ]] || assertion_failed 'title bar on without the opt-in'
  mkdir -p "$tmp/home/.config/dots"
  printf 'export DOTS_HERDR_SYSTEM_TITLEBAR=1\n' > "$tmp/home/.config/dots/machine.env"
  setup
  [[ "$(jq -r .titlebar "$app/layouts/personal.json")" == null ]] || assertion_failed 'machine.env opt-in not applied'
  rm "$tmp/home/.config/dots/machine.env"
fi
# Setup also places the back and forward buttons, first in the row the earlier opted-out run made, which
# already held the resources button.
with_nav='["nav-bar","row",46,[["nav-history",{"px":64}],["tabs",{"weight":1}],["attention-chip",{"px":56}],["resources-chip",{"px":40}]]]'
[[ "$(bar)" == "$with_nav" ]] || assertion_failed "no nodes by default: $(bar)"
