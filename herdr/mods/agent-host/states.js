// Tells apart the agent rows the shipped list draws alike: a turn still running (the shipped
// spinner), background work left running (a box with its count), idle and going to wake by itself (a
// ring with a dot), and stopped (a square). Anything not known keeps the shipped look, as do
// "Needs you" and a done nobody has seen. Pi is drawn only as waiting. See herdr/README.md.
//
// Three sources, none of them polled:
// - the message reported while only background work runs: "1 shell still running" from Claude Code
//   itself, "1 monitor still running" from Pi's monitor extension (pi-event-monitor.ts);
// - the terminal's `agent.bg` and `agent.wake` labels, which the agent's inbox hook writes.
import { div } from "gpui-kit";
import { terminals } from "herdr";

// Programs whose "still running" message means the turn is over.
const APPS = new Set(["claude-code", "pi"]);
const STILL = /^(\d+ [^,]+(?:, \d+ [^,]+)*) still running$/;
// A model may be generating in these, so a row that has one is left as the shipped list draws it.
const INFERRING = /agent|teammate|workflow/;
const NAMES = { "mcp-task": "MCP task", "cloud-session": "cloud session" };

const plural = (count, kind) => {
  const name = NAMES[kind] ?? kind;
  return `${count} ${name}${count === 1 ? "" : "s"}`;
};

const waiting = (count, what) => ({ kind: "waiting", count, text: `Waiting on background work: ${what}` });

/** The look of a terminal whose row the list would draw as `status`, or null for the shipped one.
 *  `now` is in seconds. */
export function lookOf(status, terminal, now) {
  if (!APPS.has(terminal?.report?.app)) return null;
  if (status === "working") {
    // Mid-turn the message is absent or names the tool running; so is it while a subagent runs.
    const [, list] = STILL.exec(terminal.report.msg ?? "") ?? [];
    if (!list || INFERRING.test(list)) return null;
    return waiting(list.split(", ").reduce((sum, part) => sum + parseInt(part, 10), 0), list);
  }
  // Only Claude Code's hook writes the labels.
  if (status !== "idle" || terminal.report.app !== "claude-code") return null;
  const { "agent.bg": bg, "agent.wake": wake } = terminal.labels ?? {};
  if (!bg) return null;
  const left = bg === "none" ? [] : bg.split(",").map((part) => part.split(":"))
    .map(([kind, count]) => [kind, Number(count)]).filter(([, count]) => count > 0);
  if (left.some(([kind]) => INFERRING.test(kind))) return null;
  const tasks = left.filter(([kind]) => kind !== "cron");
  if (tasks.length) {
    return waiting(tasks.reduce((sum, [, count]) => sum + count, 0),
      tasks.map(([kind, count]) => plural(count, kind)).join(", "));
  }
  // A scheduled prompt wakes the session with or without an inbox.
  if (left.length) return { kind: "wake", text: "Idle. A scheduled prompt will wake it" };
  if (wake === "off") return { kind: "stopped", text: "Stopped. Nothing will wake it" };
  // A lapsed time means the waiter stopped renewing it: not known.
  const until = Number(/^on:(\d+)$/.exec(wake ?? "")?.[1]);
  return until > now ? { kind: "wake", text: "Idle. A message will wake it" } : null;
}

function glyph(t, { kind, count }) {
  if (kind === "waiting") {
    return div().size(14).flex().items_center().justify_center().rounded(4).border(1).border_color(t.working)
      .text_color(t.working).text_size(9).font_semibold().child(count > 9 ? "9+" : String(count));
  }
  if (kind === "stopped") return div().size(7).rounded(1).bg(t.idle ?? t.dim);
  return div().size(11).flex().items_center().justify_center().rounded_full().border(1.5).border_color(t.idle ?? t.dim)
    .child(div().size(3).rounded_full().bg(t.idle ?? t.dim));
}

// The shipped row ends with a 14px slot for its mark, inside 8px of padding. A status it does not
// know leaves the slot empty and an idle ring can be drawn clear, so the glyph goes over it.
const CLEAR = "#00000000";
const under = (t, status) => (status === "idle" ? { theme: { ...t, idle: CLEAR }, status } : { theme: t, status: "background" });

function over(row, t, address, look) {
  return row.relative().child(div().id(`state-${address}`).absolute().top(0).bottom(0).right(8).w(14)
    .flex().items_center().justify_center().tooltip(look.text).child(glyph(t, look)));
}

const find = (address) => terminals().find((k) => k.address === address);

// Call after addHosts, which puts the shipped methods back before wrapping them.
export function addStates(AgentList, clock = () => Date.now() / 1000) {
  const proto = AgentList.prototype;
  const base = { row: proto.row, subRow: proto.subRow };

  proto.row = function (t, a, names, members, ...rest) {
    const look = lookOf(a.status, find(a.address), clock());
    if (!look) return base.row.call(this, t, a, names, members, ...rest);
    const as = under(t, a.status);
    // The folded helper count takes its color from the busiest helper; an idle one must not turn it clear.
    const kids = as.status === "idle" ? members.map((k) => (k.status === "idle" ? { ...k, status: null } : k)) : members;
    return over(base.row.call(this, as.theme, { ...a, status: as.status }, names, kids, ...rest), t, a.address, look);
  };

  proto.subRow = function (t, parent, kid, ...rest) {
    const look = lookOf(kid.status, find(kid.terminal.address), clock());
    if (!look) return base.subRow.call(this, t, parent, kid, ...rest);
    const as = under(t, kid.status);
    return over(base.subRow.call(this, as.theme, parent, { ...kid, status: as.status }, ...rest), t,
      kid.terminal.address, look);
  };
}
