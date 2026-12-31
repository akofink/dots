// Machine resources: a button in the tab row (`part: "chip"`) and a side panel (`part: "panel"`)
// with CPU and memory of this computer and every machine Herdr reaches. Only the panel runs
// commands, only while it is open and the window is on screen: a closed panel has no timer.
//
// The button also takes the place of the tab row's Files and Changes buttons: once, where the layout
// no longer has their `panel`, it empties the app's `workspace.panels` choice and remembers what it
// was. `resources.restore-panels` puts it back.
//
// The app need not draw a hidden block again when it is shown, so opening and closing goes through
// `toggle`, which also changes shared state: that draws the panel, and drawing starts its timer.
import { View, div, svg, PathBuilder } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import { exec, machines, layout, run, props, theme, shared, setShared, window, checking, nextCommand } from "herdr";
import {
  SCRIPT, TICK_MS, TIMEOUT_MS, INTERVAL_MS, parse, follow, due, started, succeeded, failed, visible, hasNode, card,
  level, percentText, points, windowsArgs, totalText,
} from "./stats.js";

const PANEL = "resources";
const PANELS = "workspace.panels";
const KEPT = "resources.replaced-panels";
const TOGGLED = "resources.toggled";
/** The tab bar's own buttons sit in a row of this height along its bottom edge. */
const TAB_HEIGHT = 35;

// Readings and open cards outlive a reload and a closed panel.
const store = (globalThis[Symbol.for("dots.resources")] ??= { machines: new Map(), open: new Set() });

const stop = (_e, cx) => cx.stop_propagation();

const iconButton = (id, label, icon, size, t, action) =>
  div()
    .id(id)
    .size(28)
    .flex_none()
    .flex()
    .items_center()
    .justify_center()
    .rounded(7)
    .cursor_pointer()
    .hover((s) => s.bg(t.hover).text_color(t.foreground))
    .accessibility_label(label)
    .tooltip(label)
    .on_mouse_down("left", stop)
    .on_click(action)
    .child(svg(icon).size(size));

const open = () => visible(layout(), PANEL);
const stateColor = (state, t) => (state === "very high" ? t.ansi1 : state === "high" ? t.ansi3 : t.accent);

function toggle() {
  run("layout.toggle", { id: PANEL });
  setShared(TOGGLED, (shared(TOGGLED) ?? 0) + 1);
}

/** One read on one machine; `redraw` when it ends. */
async function read(m, redraw) {
  const start = Date.now();
  const args = windowsArgs(m, start);
  try {
    const result = await exec("sh", ["-c", SCRIPT, "sh", ...args], { on: m.name, timeout: TIMEOUT_MS });
    const reading = result.code === 0 ? parse(result.stdout) : null;
    if (reading) succeeded(m, reading, start, Date.now(), args[0]);
    else failed(m, result.stderr || `The reading ended with code ${result.code}`, Date.now());
  } catch (error) {
    failed(m, error?.message ?? error, Date.now());
  }
  redraw();
}

export default class Resources extends View {
  init(_props, cx) {
    this.part = props()?.part ?? "panel";
    this.timer = null;
    this.drawn = 0;
    if (checking() || this.part !== "chip") return;
    // A panel the person changed stays in the layout, and then so do its buttons.
    if (!shared(KEPT) && !hasNode(layout(), "panel")) {
      setShared(KEPT, { before: shared(PANELS) ?? null });
      setShared(PANELS, []);
    }
    cx.spawn(async () => {
      for (;;) {
        const command = await nextCommand();
        if (command === "toggle") toggle();
        if (command !== "restore-panels") continue;
        const kept = shared(KEPT);
        if (kept) setShared(PANELS, kept.before);
        setShared(KEPT, null);
      }
    });
  }

  /** The timer starts when the panel is drawn and ends itself at the first tick that finds it closed. */
  start(cx) {
    if (this.timer || checking() || !open()) return;
    this.timer = cx.timer.every(TICK_MS, (cx) => this.tick(cx));
    cx.spawn(async (cx) => this.tick(cx));
  }

  tick(cx) {
    if (!open()) {
      this.timer?.cancel();
      this.timer = null;
      return;
    }
    // Minimized, covered or on a sleeping display: ask nothing until it is back. The timer stays, since
    // nothing says the window will be drawn again then.
    if (window()?.visible === false) return;
    const now = Date.now();
    for (const m of follow(store.machines, machines())) {
      if (!due(m, now)) continue;
      // Marked before the task starts, so no other tick asks this machine too.
      started(m, now);
      cx.spawn(async (cx) => read(m, () => cx.notify()));
    }
    // Keeps ages and unreachable machines current when no answer arrives.
    if (now - this.drawn >= INTERVAL_MS) cx.notify();
  }

  render(cx) {
    const t = theme();
    if (this.part === "chip") return this.chip(t);
    shared(TOGGLED);
    this.start(cx);
    const now = (this.drawn = Date.now());
    const cards = follow(store.machines, machines()).map((m) => this.card(card(m, now), t));
    return v_flex()
      .id("resources-panel")
      .size_full()
      .min_h(0)
      .child(
        h_flex()
          .h(36)
          .flex_none()
          .pl(14)
          .pr(8)
          .items_center()
          .child(div().flex_1().text_size(12.5).font_semibold().text_color(t.foreground).child("Machines"))
          .child(div().text_color(t.muted)
            .child(iconButton("resources-close", "Close", "mods/pane/close.svg", 12, t, () => run("layout.hide", { id: PANEL })))),
      )
      .child(v_flex().id("resources-list").flex_1().min_h(0).px(8).pb(8).gap(8).overflow_y_scroll().children(cards));
  }

  card(c, t) {
    const open = store.open.has(c.key) && c.detail.length > 0;
    const problem = c.problem && !c.problem.quiet;
    return v_flex()
      .id(`resources-card-${c.key || "local"}`)
      .flex_none()
      .px(11)
      .py(9)
      .gap(7)
      .rounded(10)
      .bg(t.surface)
      .border_1()
      .border_color(t.border)
      .accessibility_label(
        [
          c.label, ...c.tags, c.problem?.title ?? `CPU ${percentText(c.cpu)}, memory ${percentText(c.memory)}`,
          ...(c.vm && !c.problem ? [`WSL VM CPU ${percentText(c.vm.cpu)}, memory ${percentText(c.vm.memory)}`] : []),
          ...(c.cache && !c.problem ? [c.cache] : []),
        ].join(", "),
      )
      .when(c.detail.length > 0, (el) =>
        el.cursor_pointer().hover((s) => s.border_color(t.accent)).on_click((_e, cx) => {
          if (!store.open.delete(c.key)) store.open.add(c.key);
          cx.notify();
        }),
      )
      .child(
        h_flex()
          .gap(8)
          .items_center()
          .child(div().flex_1().min_w(0).truncate().text_size(13).font_semibold().text_color(t.foreground).child(c.label))
          .child(div().flex_none().text_size(11).text_color(t.muted).child(c.tags.join(" · "))),
      )
      .when(Boolean(c.problem), (el) =>
        el.child(
          v_flex()
            .gap(2)
            .child(div().text_size(12.5).when(problem, (d) => d.font_semibold()).text_color(problem ? t.ansi1 : t.muted)
              .child(problem ? `✕ ${c.problem.title}` : c.problem.title))
            .when(Boolean(c.problem.detail), (d) => d.child(div().text_size(11).text_color(t.muted).child(c.problem.detail))),
        ),
      )
      .when(!c.problem, (el) =>
        el.child(
          h_flex()
            .gap(14)
            .items_start()
            .child(this.metric("CPU", c.cpu, c.cpuHistory, null, t))
            .child(this.metric("Memory", c.memory, c.memoryHistory, c.size, t)),
        ),
      )
      .when(Boolean(c.vm) && !c.problem, (el) =>
        el.child(
          h_flex()
            .gap(14)
            .pt(6)
            .border_t_1()
            .border_color(t.border)
            .child(this.vmFigure("WSL CPU", c.vm.cpu, null, t))
            .child(this.vmFigure("WSL memory", c.vm.memory, `of ${totalText(c.vm.total)}`, t)),
        ),
      )
      // On its own line, so a narrow panel wraps it and cuts no figure above.
      .when(Boolean(c.cache) && !c.problem, (el) => el.child(div().text_size(11.5).text_color(t.muted).child(c.cache)))
      .when(open, (el) =>
        el.child(v_flex().pt(6).gap(2).border_t_1().border_color(t.border).text_size(11).text_color(t.muted)
          .children(c.detail.map((line) => div().child(line)))),
      );
  }

  vmFigure(name, percent, of, t) {
    const state = level(percent);
    return h_flex()
      .flex_1()
      .min_w(0)
      .flex_wrap()
      .gap(4)
      .items_center()
      .text_size(11.5)
      .child(div().text_color(t.muted).whitespace_nowrap().child(name))
      .child(div().font_semibold().text_color(t.foreground).child(percentText(percent)))
      .when(Boolean(of), (el) => el.child(div().text_color(t.muted).whitespace_nowrap().child(of)))
      .when(Boolean(state), (el) => el.child(div().font_semibold().text_color(stateColor(state, t)).whitespace_nowrap().child(`▲ ${state}`)));
  }

  metric(name, percent, history, size, t) {
    const state = level(percent);
    const color = stateColor(state, t);
    const line = points(history);
    const spark = () => {
      const [[x, y], ...rest] = line;
      return rest.reduce((path, [x, y]) => path.line_to(`${x}%`, `${y}%`), PathBuilder.stroke(1.2).move_to(`${x}%`, `${y}%`)).build();
    };
    return v_flex()
      .flex_1()
      .min_w(0)
      .gap(3)
      .child(
        h_flex()
          .gap(5)
          .items_center()
          .text_size(11)
          .child(div().text_color(t.muted).child(name))
          .when(Boolean(state), (el) => el.child(div().font_semibold().text_color(color).whitespace_nowrap().child(`▲ ${state}`))),
      )
      .child(div().text_size(22).font_semibold().text_color(t.foreground).child(percentText(percent)))
      .child(
        div().h(5).w_full().rounded(3).bg(t.border)
          .when(percent !== null, (el) => el.child(div().h_full().rounded(3).bg(color).w(`${Math.max(2, Math.round(percent))}%`))),
      )
      .child(
        div().relative().h(18).w_full()
          .when(line.length > 1, (el) => el.child(globalThis.window.paint_path(spark(), color).absolute().top(0).left(0).size_full())),
      )
      // Both columns keep this line, so the two stay level.
      .child(div().h(14).text_size(11).text_color(t.muted).whitespace_nowrap().child(size ?? ""));
  }

  chip(t) {
    const on = open();
    return h_flex()
      .size_full()
      .items_end()
      .justify_center()
      .child(
        h_flex().h(TAB_HEIGHT).items_center().child(
          iconButton("resources-toggle", "Machines: CPU and memory", "mods/resources/gauge.svg", 16, t, toggle)
            .text_color(on ? t.foreground : t.muted)
            .when(on, (el) => el.bg(t.selected)),
        ),
      );
  }
}
