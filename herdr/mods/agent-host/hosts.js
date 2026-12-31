// An address with a "/" names another machine; a bare one is this computer, named
// `list.host` once it is known. Keep the address itself unchanged for navigation and folds.
import { div, image, svg } from "gpui-kit";
import { h_flex } from "gpui-base";
import { run } from "herdr";

const machineOf = (address, host) => (address.includes("/") ? address.split("/")[0] : host);
const terminalTitle = k => k.name || k.template || k.program?.name || k.address;
const chrome = "mods/workspace-chrome";
const urgency = status => ({ blocked: 4, done: 3, working: 2, idle: 1 })[status] ?? 0;

function machineIcon(address, machine, t) {
  const remote = address.includes("/");
  // No hostname text in the layout: even a very long host costs only one small slot.
  return div().size(14).flex_none().text_color(t.dim)
    .accessibility_label(`${remote ? "Remote" : "Local"} machine: ${machine}`)
    .child(svg(`${chrome}/${remote ? "server" : "monitor"}.svg`).size(14));
}

// Like the shipped row. Its native element has no way to replace one of its children,
// so render the top row here to replace the shipped remote hostname without changing the model.
function topRow(t, a, { label, detail }, members, now, byPriority, folded, forced) {
  const { address } = a;
  const machine = machineOf(address, this.host);
  const full = byPriority || a.pinned;
  const title = full ? a.space_name || label : detail ?? (/^\d+$/.test(label) ? a.program?.name || label : label);
  const tooltip = [...new Set([a.space_name, title, detail, machine].filter(Boolean))].join(" · ");
  const minutes = Math.floor((now - this.changed[address].at) / 60000);
  const duration = minutes < 1 ? "<1m" : minutes < 60 ? `${minutes}m`
    : minutes < 1440 ? `${Math.floor(minutes / 60)}h` : `${Math.floor(minutes / 1440)}d`;
  const pic = a.program?.icon && (a.program.tint
    ? svg(a.program.icon).size(15).flex_none().text_color(t.foreground)
    : image(a.program.icon).size(15).flex_none());
  const helperStatus = members.reduce((top, kid) => urgency(kid.status) > urgency(top) ? kid.status : top, null);
  const toggle = (_e, cx) => {
    cx.stop_propagation();
    let choices = {};
    try {
      const saved = JSON.parse(localStorage.getItem("helpers.folded") ?? "{}");
      if (saved && typeof saved === "object" && !Array.isArray(saved)) choices = saved;
    } catch {}
    localStorage.setItem("helpers.folded", JSON.stringify({ ...choices, [address]: !folded }));
    cx.notify();
  };
  return h_flex().id(`agent-${address}`).h(30).px(8).gap(7).rounded(7).flex_none().items_center()
    .when(a.focused, el => el.bg(t.selected))
    .hover(s => s.bg(t.hover)).cursor_pointer().tooltip(tooltip)
    .on_hover((over, cx) => {
      if (over) this.hovered = address;
      else if (this.hovered === address) this.hovered = null;
      cx.notify();
    })
    .on_click(() => run("pane.focus", { pane: a.pane }))
    .when(Boolean(pic), el => el.child(div().id(`agent-icon-${address}`).flex_none().child(pic)
      .when(members.length > 0 && !forced, icon => icon.on_click(toggle))))
    .child(h_flex().flex_1().min_w(0).items_center()
      .child(div().min_w(0).truncate().text_color(a.status === "idle" && !a.focused ? t.muted : t.foreground).child(title))
      .when(full && Boolean(detail) && detail !== title, el => el.child(
        div().flex_1().min_w(0).truncate().text_color(t.dim).child(` · ${detail}`))))
    .when(Boolean(machine), el => el.child(machineIcon(address, machine, t)))
    .when(members.length > 0, el => el.child(h_flex().id(`helper-fold-${address}`).gap(2).flex_none().items_center()
      .text_size(11.5).text_color(folded ? t[helperStatus] ?? t.dim : t.dim)
      .when(!forced, btn => btn.h(18).px(3).rounded(4).cursor_pointer()
        .hover(s => s.bg(t.hover).text_color(t.foreground))
        .on_click(toggle).tooltip(folded ? "Show helpers" : "Hide helpers"))
      .child(svg(`${chrome}/chevron-${folded ? "right" : "down"}.svg`).size(11))
      .when(folded, btn => btn.child(String(members.length)))))
    .when(this.hovered === address, el => el.child(
      div().id(`pin-${address}`).p(2).rounded(4).flex_none().text_color(t.dim).cursor_pointer()
        .hover(s => s.bg(t.hover).text_color(t.foreground)).tooltip(a.pinned ? "Unpin" : "Pin to the top")
        .on_click((_e, cx) => {
          cx.stop_propagation();
          this.togglePin(a, cx);
        }).child(svg(`${chrome}/${a.pinned ? "pin-off" : "pin"}.svg`).size(13))))
    .when(this.hovered !== address, el => el.child(div().flex_none().text_size(11.5).text_color(t.dim).child(duration)))
    .child(statusMark(t, a.status, byPriority && !a.pinned));
}

// Match the shipped list and rail's status styling; the rail still renders via the shipped list.
function statusMark(t, status, compact) {
  if (status === "blocked") return h_flex().h(18).px(compact ? 4 : 6).flex_none().items_center().justify_center().rounded(5)
    .bg(t.blocked + "26").text_color(t.blocked).text_size(10.5).font_semibold().child(compact ? "!" : "Needs you");
  const slot = h_flex().w(14).flex_none().items_center().justify_center();
  if (status === "working") return slot.child(svg(`${chrome}/spinner.svg`).size(12).text_color(t.working).spin(900));
  const dot = div().size(7).rounded_full();
  if (status === "idle") return slot.child(dot.border(1.5).border_color(t.idle ?? t.dim));
  return status === "done" ? slot.child(dot.bg(t.done)) : slot;
}

/** A terminal with its machine before the name it is shown by. */
export function named(k, host) {
  const machine = machineOf(k.address, host);
  if (!machine) return k;
  return { ...k, name: `${machine} · ${terminalTitle(k)}` };
}

// `peek` is peek.js's withPeek: it takes a helper's row and gives it our window. It defaults to the
// row as it is, for a main.js from before the parameter that the app reloads beside this file.
export function addHosts(AgentList, peek = (row) => row) {
  const proto = AgentList.prototype;
  // Kept on the prototype: a reload must wrap the shipped methods again, not the last wrappers.
  const base = (proto.withoutHosts ??= { row: proto.row, subRow: proto.subRow }); // same shape as older wrappers

  proto.row = topRow;
  proto.subRow = function (t, parent, kid, shown, listed, ...rest) {
    const k = kid.terminal;
    const machine = machineOf(k.address, this.host);
    const tooltip = [terminalTitle(k), machine].filter(Boolean).join(" · ");
    const row = base.subRow.call(this, t, parent, kid, shown, listed, ...rest).tooltip(tooltip);
    // Use the shipped helper's left indent. Its right edge is the slot for the state mark.
    if (machine) row.relative().child(div().absolute().left(8).top(0).bottom(0).flex().items_center()
      .child(machineIcon(k.address, machine, t)));
    return peek(row, k.address, this.host, Boolean(listed?.has(k.address)), tooltip);
  };
}

// The shipped list keeps ages and folds in its own mod's localStorage, which this mod cannot see
// through that API. Take them over once, so switching to this mod folds nothing and restarts no age.
// `stores` are the parsed files of the app's data/sheet-side.
export function carryOver(list, stores, storage) {
  const read = (text) => {
    try {
      const value = JSON.parse(text ?? "{}");
      return value && typeof value === "object" ? value : {};
    } catch { return {}; }
  };
  for (const store of stores) {
    Object.assign(list.changed, read(store["agents.changed"]));
    if (store["helpers.folded"]) {
      const mine = read(storage.getItem("helpers.folded"));
      storage.setItem("helpers.folded", JSON.stringify({ ...read(store["helpers.folded"]), ...mine }));
    }
    if (store["idle.open"] !== undefined) {
      storage.setItem("idle.open", store["idle.open"]);
      list.idleOpen = store["idle.open"] === "true";
    }
  }
  storage.setItem("agents.changed", JSON.stringify(list.changed));
}
