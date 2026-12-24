// Back and forward through the panes you visited, like a browser: two buttons beside the tab
// bar, the same on a mouse's side buttons and a macOS three-finger swipe, a right-click list, and
// two palette commands. History is in memory. A jump only moves focus: nothing is sent to any
// terminal. `syncdots` refreshes an installed copy of this mod.
//
// Only terminals with a pane take part. One without (a helper) is shown in a peek dialog, which
// covers these buttons, so a jump into it could not be undone from them.

import { View, div, svg } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import {
  focused, terminals, machines, agents, panes, spaces, run, props, theme, layout, settings, window,
  checking, openOverlay, closeOverlay, nextCommand,
} from "herdr";
import {
  DWELL_MS, empty, visit, prune, targets, moveTo, machineOf, describe, findNode, lightsPadding,
} from "./history.js";

const NODE = "nav-history";
const WIDTH = 64;
const ROW = 40;
const MENU_WIDTH = 300;
const MENU_HEIGHT = 420;

// One history per window, shared by the buttons and the menu, and kept across a reload.
const store = (globalThis[Symbol.for("dots.nav-history")] ??= { history: empty(), current: null });

/** Drops closed terminals and returns what to leave out of a list right now. */
function tidy() {
  const paned = new Set(panes().map((p) => p.terminal));
  const live = new Set(terminals().filter((t) => !t.state || t.state === "live").map((t) => t.address));
  // A machine that cannot be read lists nothing: hide its entries, but keep them.
  const readable = new Set(machines().filter((m) => m.layout === "ready").map((m) => m.name ?? null));
  store.history = prune(store.history, (a) => !live.has(a) && readable.has(machineOf(a)));
  return (address) => !live.has(address) || !paned.has(address);
}

const towards = (direction) => targets(store.history, store.current, direction, tidy());

function jump({ address, index }) {
  // A menu's indices are from when it was drawn; the history may have grown or been cut since.
  const { entries } = store.history;
  const at = entries[index] === address ? index : entries.lastIndexOf(address);
  if (at < 0) return;
  store.history = moveTo(store.history, at);
  store.current = address;
  // A side button works while a dialog is open; close it, or the jump happens behind it. With the
  // keyboard in one (a peek, vim-peek), that is the top one; a peek under the palette is by name.
  const here = focused();
  run("overlay.close", here && here.pane === null ? undefined : { id: "terminal-peek" });
  run("pane.focus", { terminal: address });
}

function step(direction) {
  const [next] = towards(direction);
  if (next) jump(next);
}

export default class NavHistory extends View {
  init(_props, cx) {
    this.part = props()?.part ?? "bar";
    if (this.part !== "bar") return;
    cx.spawn(async (cx) => {
      for (;;) {
        const command = await nextCommand();
        if (command === "back" || command === "forward") step(command);
        cx.notify();
      }
    });
  }

  render(cx) {
    return this.part === "menu" ? this.menu() : this.bar(cx);
  }

  /** Every focus change re-renders; a pane still in focus half a second later counts. */
  observe(cx) {
    const here = focused();
    // No pane: a peek or window has the keyboard. `shown`: a helper borrowing a pane for now.
    const address = (here?.pane && !here.shown && here.terminal) || null;
    if (address === this.seen) return;
    this.seen = address;
    this.timer?.cancel();
    this.timer = null;
    // Nowhere countable (a mod pane, a peek): Back then returns to the last place counted.
    store.current = address;
    if (!address) return;
    this.timer = cx.timer.after(DWELL_MS, (cx) => {
      if (store.current !== address) return;
      store.history = visit(store.history, address);
      cx.notify();
    });
  }

  fitLights() {
    const root = layout();
    const width = WIDTH + lightsPadding(root, window(), settings().zoom);
    const node = findNode(root, NODE);
    if (!checking() && node?.size?.px && node.size.px !== width) run("layout.resize", { id: NODE, px: width });
    return width - WIDTH;
  }

  button(direction) {
    const t = theme();
    const list = towards(direction);
    const enabled = list.length > 0;
    const label = direction === "back" ? "Back" : "Forward";
    const icon = `mods/nav-history/chevron-${direction === "back" ? "left" : "right"}.svg`;
    return div()
      .id(`nav-${direction}`)
      .size(28)
      .flex_none()
      .flex()
      .items_center()
      .justify_center()
      .rounded(7)
      .accessibility_label(label)
      .tooltip(enabled ? `${label} (right-click for history)` : `${label}: no history`)
      // The bar drags the window; a press on a button must not.
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .when(enabled, (el) => el
        .cursor_pointer()
        .hover((s) => s.bg(t.hover))
        .on_click((_e, cx) => { step(direction); cx.notify(); })
        .on_mouse_down("right", (_e, cx) => {
          cx.stop_propagation();
          const rows = towards(direction).length;
          if (rows) {
            openOverlay({ mod: NODE, kind: "popup", props: { part: "menu", direction },
              width: MENU_WIDTH, height: Math.min(MENU_HEIGHT, rows * ROW + 10) });
          }
        }))
      .child(svg(icon).size(17).text_color(enabled ? t.foreground : t.dim))
      .when(!enabled, (el) => el.opacity(0.4));
  }

  bar(cx) {
    this.observe(cx);
    const left = this.fitLights();
    // A mouse's side buttons and the macOS swipe arrive as these two, anywhere in the window.
    // Stopping the press here keeps it from the pane and the terminal under the pointer.
    const side = (event, cx) => {
      if (event.button !== "back" && event.button !== "forward") return;
      cx.stop_propagation();
      step(event.button);
      cx.notify();
    };
    // The tab bar's own buttons sit in a 35px row along its bottom edge.
    return h_flex().size_full().items_end().pl(left)
      .on_mouse_down("back", side)
      .on_mouse_down("forward", side)
      .on_mouse_down_out(side)
      .child(h_flex().h(35).w_full().items_center().justify_center().gap(2)
        .child(this.button("back"))
        .child(this.button("forward")));
  }

  menu() {
    const t = theme();
    const { direction, overlay } = props();
    const list = towards(direction);
    // Newest visit first: backward that is nearest first, forward it is the farthest.
    if (direction === "forward") list.reverse();
    const live = { agents: agents(), panes: panes(), terminals: terminals(), spaces: spaces() };
    return v_flex().id("nav-menu").size_full().p(5).bg(t.popover).text_size(12.8).overflow_y_scrollbar()
      .children(list.map((entry) => {
        const { name, detail } = describe(entry.address, live);
        return v_flex().id(`nav-entry-${entry.index}`).h(ROW).flex_none().px(8).justify_center().rounded(7)
          .cursor_pointer()
          .hover((s) => s.bg(t.hover))
          .on_click(() => { closeOverlay(overlay); jump(entry); })
          .child(div().w_full().truncate().text_color(t.foreground).child(name))
          .child(div().w_full().truncate().text_size(11).text_color(t.dim).child(detail));
      }));
  }
}
