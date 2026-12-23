// The "Needs you" indicator and panel. `part: "chip"` (a block in the top bar, always in the layout)
// polls, alerts and shows a count; `part: "panel"` lists what waits and answers cards. `part: "bar"` is the
// title of the inbox dialog. It runs `akagent` here and on connected machines, and reads card
// files. Answering is by click only: there is deliberately no mod command for it.

import { View, div, svg } from "gpui-kit";
import { v_flex, h_flex, TextView } from "gpui-base";
import {
  agents, terminals, machines, exec, hc, readTextFile, watchFolder, run, props, theme, shared, setShared,
  layout, window, checking, notify, playSound, setBadge, openOverlay, closeOverlay,
} from "herdr";
import {
  listCommand, threadsCommand, statusCommand, stalledCommand, inboxArgv, inspectArgv, stalledText, hideRow, machineOf, answerCommand, dismissCommand, readCommand,
  parseList, parseJson, errorText, answerable, cardPath, needsCard, askKey, buildView, chooseAlerts, ageText,
} from "./asks.js";

const PANEL = "attention";
const CHIP = "attention-chip";
const CHIP_PX = 56;
// Narrow enough to read as no room at all; a hidden block would stop polling.
const EMPTY_PX = 1;
const REMOTE_MS = 20_000;
const LOCAL_MS = 30_000;
const STALLED_MS = 300_000;
const BUSY_MS = 60_000;

// One data set for every copy of this mod. Only a revision number goes to shared state.
const store = (globalThis[Symbol.for("dots.operator-attention")] ??= { sources: new Map(), rev: 0 });

function source(machine) {
  const key = machine ?? "";
  if (!store.sources.has(key)) store.sources.set(key, { machine, asks: [], disabled: false, error: null, unread: 0, stalled: [], polled: false, busy: 0, again: false });
  return store.sources.get(key);
}

function publish() {
  setShared("operator-attention.rev", ++store.rev);
}

async function call([command, args], on) {
  try {
    return await exec(command, args, { on, timeout: 20_000 });
  } catch (error) {
    return { code: -1, stdout: "", stderr: String(error?.message ?? error) };
  }
}

/** Reads one machine's asks. A poll asked for during a poll runs once more after it. */
async function poll(machine) {
  const s = source(machine);
  // A reload or a closed copy cancels a poll midway, so a lock that old is stale.
  if (Date.now() - s.busy < BUSY_MS) {
    s.again = true;
    return;
  }
  s.busy = Date.now();
  try {
    do {
      s.again = false;
      const list = parseList(await call(listCommand(), machine), Date.now());
      const unread = list.disabled || list.error ? 0 : parseJson(await call(threadsCommand(), machine), "unread", 0);
      const before = JSON.stringify([s.asks, s.disabled, s.error, s.unread, s.polled]);
      // An unreachable machine keeps no asks: it is shown as unreachable, never as zero or stale.
      Object.assign(s, { asks: list.asks, disabled: list.disabled, error: list.error, unread, polled: true });
      // `createdAt` worked back from a coarse age moves on every poll; that is not news.
      const stable = (json) => json.replace(/"createdAt":\d+/g, "");
      if (stable(before) !== stable(JSON.stringify([s.asks, s.disabled, s.error, s.unread, s.polled]))) publish();
    } while (s.again);
  } finally {
    s.busy = 0;
  }
}

async function pollStalled(machine) {
  const s = source(machine);
  const next = parseJson(await call(stalledCommand(), machine), "stalled", []);
  if (JSON.stringify(next) !== JSON.stringify(s.stalled)) {
    s.stalled = next;
    publish();
  }
}

/** This computer, then each connected machine. An unavailable one is marked, not dropped. */
function liveMachines() {
  const names = [null];
  for (const m of machines()) {
    if (m.name === null) continue;
    if (m.layout === "ready") names.push(m.name);
    else if (m.layout === "unavailable") {
      const s = source(m.name);
      if (s.error !== "Unreachable") {
        Object.assign(s, { asks: [], unread: 0, stalled: [], error: "Unreachable", polled: true });
        publish();
      }
    }
  }
  return names;
}

function hiddenRows() {
  try {
    return JSON.parse(localStorage.getItem("hidden-stalled")) ?? {};
  } catch {
    return {};
  }
}

const view = () => buildView([...store.sources.values()], agents(), terminals(), hiddenRows());

function findNode(id, node = layout()) {
  return node?.id === id ? node : (node?.children ?? []).map((child) => findNode(id, child)).find(Boolean);
}

function panelShown() {
  const node = findNode(PANEL);
  return Boolean(node) && !node.hidden;
}

export default class OperatorAttention extends View {
  init(_props, cx) {
    this.part = props()?.part ?? "panel";
    this.picks = {};
    this.cards = {};
    this.opened = new Set();
    this.confirming = null;
    this.busy = null;
    this.failures = {};
    this.stalledOpen = false;
    this.expanded = null;
    this.badge = undefined;
    this.known = new Set();
    if (checking()) return;
    if (this.part === "panel") cx.timer.every(15_000, (cx) => window()?.visible !== false && cx.notify());
    // "pill" is what an older layout calls the chip.
    if (this.part !== "chip" && this.part !== "pill") return;

    const each = (work) => (cx) => cx.spawn(async () => {
      await Promise.all(liveMachines().map(work));
      this.alert();
    });
    each(poll)(cx);
    each(pollStalled)(cx);
    cx.timer.every(LOCAL_MS, (cx) => cx.spawn(async () => {
      await poll(null);
      this.alert();
    }));
    cx.timer.every(REMOTE_MS, (cx) => cx.spawn(async () => {
      await Promise.all(liveMachines().filter(Boolean).map(poll));
      this.alert();
    }));
    cx.timer.every(STALLED_MS, each(pollStalled));
    cx.spawn(async (cx) => this.watch(cx));
  }

  /** New asks land as files under akagent's message folder; the timer covers a lost watch. */
  async watch(cx) {
    const status = await call(statusCommand(), null);
    const marker = parseJson(status, "operator", {}).marker;
    if (!marker) return;
    const folder = `${marker.slice(0, marker.lastIndexOf("/"))}/messages`;
    for (;;) {
      try {
        await watchFolder(folder);
      } catch {
        return;
      }
      await cx.sleep(1000);
      await poll(null);
      this.alert();
    }
  }

  alert() {
    let seen = null;
    try {
      seen = JSON.parse(localStorage.getItem("alerted"));
    } catch {
      // Unreadable: treat as a first poll.
    }
    // The first poll of each machine after a start only records what is already there.
    const decisions = view().decisions;
    const { fresh, next } = chooseAlerts(seen ?? [], decisions);
    const unseen = fresh.filter((a) => this.known.has(a.machine ?? ""));
    for (const s of store.sources.values()) if (s.polled) this.known.add(s.machine ?? "");
    localStorage.setItem("alerted", JSON.stringify(next));
    if (!unseen.length) return;
    playSound("blocked");
    if (window()?.active && !panelShown()) {
      for (const ask of unseen.slice(0, 3)) {
        notify({
          title: ask.title,
          body: `${ask.fromName}${ask.machine ? ` on ${ask.machine}` : ""} needs a decision`,
          level: "warning",
          action: { name: "layout.show", args: { id: PANEL } },
        });
      }
    }
  }

  render(cx) {
    shared("operator-attention.rev");
    if (this.part === "bar") return this.bar();
    const v = view();
    return this.part === "panel" ? this.panel(v, cx) : this.chip(v);
  }

  chip(v) {
    const t = theme();
    const badge = v.urgent ? String(v.urgent) : null;
    if (!checking() && badge !== this.badge) {
      this.badge = badge;
      setBadge(badge);
    }
    const unknown = v.problems.some((p) => !p.off);
    const waiting = v.urgent > 0 || v.lesser > 0 || unknown;
    const px = waiting ? CHIP_PX : EMPTY_PX;
    const node = findNode(CHIP);
    if (!checking() && node && node.size?.px !== px) run("layout.resize", { id: CHIP, px });
    if (!waiting) return div();
    const open = panelShown();
    // The tab bar's own buttons sit in a 35px row along its bottom edge.
    return h_flex().size_full().items_end().justify_center().child(h_flex().h(35).items_center().child(
      h_flex()
        .id("attention-chip")
        .h(28)
        .px(8)
        .gap(6)
        .flex_none()
        .items_center()
        .rounded(7)
        .cursor_pointer()
        .text_size(12.5)
        .when(open, (el) => el.bg(t.selected))
        .text_color(open ? t.foreground : t.muted)
        .hover((s) => s.bg(t.hover))
        .tooltip("Needs you: open or close the panel")
        .accessibility_label("Needs you")
        .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
        .on_click(() => run("layout.toggle", { id: PANEL }))
        .child(svg("mods/operator-attention/bell.svg").size(14).flex_none().text_color(open ? t.foreground : t.muted))
        .when(v.urgent > 0, (el) => el.child(div().px(5).rounded(8).bg(t.blocked).text_color(t.background).font_semibold().child(String(v.urgent))))
        .when(v.urgent === 0 && v.lesser > 0, (el) => el.child(div().child(String(v.lesser))))
        .when(unknown, (el) => el.child(div().text_color(t.dim).child("?")))));
  }

  bar() {
    const t = theme();
    return h_flex().size_full().px(12).gap(8).items_center().bg(t.surface).border_b(1).border_color(t.border).text_size(12)
      .child(div().flex_1().truncate().font_semibold().text_color(t.foreground).child(props()?.title ?? "Operator inbox"))
      .child(div().flex_none().text_color(t.dim).child("click outside to hide · q quits"))
      .child(this.button("close-inbox", "Close", () => closeOverlay(props().overlay)));
  }

  button(id, label, onClick, { primary = false, disabled = false, tooltip } = {}) {
    const t = theme();
    return div()
      .id(id)
      .flex_none()
      .px(8)
      .py(3)
      .rounded(5)
      .text_size(12)
      .border(1)
      .border_color(primary ? t.accent : t.border)
      .text_color(disabled ? t.dim : t.foreground)
      .when(Boolean(tooltip), (el) => el.tooltip(tooltip))
      .when(!disabled, (el) => el.cursor_pointer().hover((s) => s.bg(t.hover)).on_click((_e, cx) => onClick(cx)))
      .child(label);
  }

  heading(title, count) {
    const t = theme();
    return h_flex().px(10).pt(10).pb(2).gap(6).text_size(11).font_semibold().text_color(t.muted)
      .child(div().child(title.toUpperCase()))
      .child(div().text_color(t.dim).child(String(count)));
  }

  /** A click that acts on an ask, then re-reads that machine. */
  act(ask, command, cx) {
    const key = askKey(ask);
    if (this.busy) return;
    this.busy = key;
    this.confirming = null;
    // Kept by ask, not revision: the refusal of a revised ask must show on its new row.
    const slot = `${ask.machine ?? ""}/${ask.id}`;
    delete this.failures[slot];
    cx.spawn(async (cx) => {
      const done = await call(command, ask.machine);
      if (done.code !== 0) this.failures[slot] = errorText(done);
      await poll(ask.machine);
      delete this.picks[key];
      this.busy = null;
      cx.notify();
    });
    cx.notify();
  }

  openCard(ask, cx) {
    const key = askKey(ask);
    if (this.cards[key] !== undefined) {
      delete this.cards[key];
      cx.notify();
      return;
    }
    this.cards[key] = "Loading…";
    cx.spawn(async (cx) => {
      let text = null;
      try {
        text = await readTextFile(cardPath(ask), { on: ask.machine });
      } catch (error) {
        this.failures[`${ask.machine ?? ""}/${ask.id}`] = String(error?.message ?? error);
      }
      if (text === null) this.cards[key] = "The card file cannot be read.";
      else {
        this.cards[key] = text;
        this.opened.add(key);
      }
      cx.notify();
    });
    cx.notify();
  }

  openDialog(address, title) {
    openOverlay({
      kind: "dialog",
      width: 0.8,
      height: 0.85,
      layout: {
        type: "column",
        children: [
          { type: "block", size: { px: 28 }, content: { mod: "operator-attention", props: { part: "bar", title } } },
          { type: "block", content: { terminal: address } },
        ],
      },
    });
  }

  inspect(row, cx) {
    cx.spawn(async () => {
      let address = terminals().find((t) => t.state === "live" && machineOf(t.address) === row.machine && t.labels?.inspect === row.task_id)?.address;
      if (!address) {
        const started = await hc([
          "run", "--bg", "--rm", "--no-notify", "--no-parent", "--json",
          "--label", "mod=operator-attention", "--label", `inspect=${row.task_id}`,
          ...(row.machine ? ["--on", row.machine] : []), "--", ...inspectArgv(row.task_id),
        ]);
        if (started.code !== 0) {
          notify({ title: "Inspect did not start", body: errorText(started), level: "error" });
          return;
        }
        address = JSON.parse(started.stdout).address;
      }
      this.openDialog(address, `akagent task inspect ${row.task_id}${row.machine ? ` on ${row.machine}` : ""}`);
    });
  }

  openInbox(machine, cx) {
    cx.spawn(async () => {
      const name = "operator-inbox";
      const got = await hc(["get", machine ? `${machine}/${name}` : name]);
      let address = null;
      if (got.code === 0) {
        const t = JSON.parse(got.stdout);
        if (t.state === "live") address = t.address;
      }
      if (!address) {
        const started = await hc([
          "run", "--bg", "--rm", "--no-notify", "--no-parent", "--json", "--name", name,
          "--label", "mod=operator-attention", ...(machine ? ["--on", machine] : []), "--", ...inboxArgv(),
        ]);
        if (started.code !== 0) {
          notify({ title: "The operator inbox did not start", body: errorText(started), level: "error" });
          return;
        }
        address = JSON.parse(started.stdout).address;
      }
      this.openDialog(address, machine ? `Operator inbox on ${machine}` : "Operator inbox");
    });
  }

  goButton(id, terminal, pane) {
    return this.button(id, "Go to agent", () => (pane ? run("pane.focus", { pane }) : run("agent.focus", { terminal })));
  }

  askRow(ask, cx) {
    const t = theme();
    const key = askKey(ask);
    const id = `ask-${ask.machine ?? "here"}-${ask.id}`;
    const pick = this.picks[key];
    const sending = this.busy === key;
    const gated = needsCard(ask) && !this.opened.has(key);
    const card = this.cards[key];
    const failure = this.failures[`${ask.machine ?? ""}/${ask.id}`];
    const age = ask.createdAt === null ? "" : ageText(Date.now() - ask.createdAt);
    const who = [ask.fromName, ask.machine ?? "this computer", age].filter(Boolean).join(" · ");
    return v_flex().mx(8).my(4).p(8).gap(5).rounded(7).border(1).border_color(ask.blocking ? t.blocked : t.border).text_size(12)
      .child(div().font_semibold().text_size(13).text_color(t.foreground).child(ask.title))
      .child(div().text_color(t.dim).child(who + (ask.blocking ? " · blocking" : "") + (ask.changed ? ` · changed: ${ask.changed}` : "")))
      .when(Boolean(ask.detail), (el) => el.child(div().text_color(t.muted).child(ask.detail)))
      .when(answerable(ask), (el) => el.child(v_flex().gap(3).children(ask.choices.map((c) =>
        h_flex().id(`${id}-${c.key}`).px(8).py(4).gap(6).rounded(5).cursor_pointer().border(1)
          .border_color(pick === c.key ? t.accent : t.border)
          .when(pick === c.key, (row) => row.bg(t.selected))
          .hover((s) => s.bg(t.hover))
          .on_click((_e, cx) => { this.picks[key] = c.key; cx.notify(); })
          .child(div().flex_none().text_color(t.dim).child(c.key))
          .child(div().flex_1().min_w(0).text_color(t.foreground).child(c.label))
          .when(ask.recommended.includes(c.key), (row) => row.child(div().flex_none().text_color(t.accent).child("recommended")))))))
      .when(card !== undefined, (el) => el.child(div().p(6).rounded(5).bg(t.surface).text_color(t.foreground)
        .child(TextView.markdown(`${id}-card`, card).selectable(true))))
      .when(Boolean(failure), (el) => el.child(div().text_color(t.blocked).child(failure)))
      .child(h_flex().gap(6).flex_wrap()
        .when(answerable(ask), (row) => row.child(this.button(`${id}-send`, sending ? "Sending…" : "Send",
          (cx) => this.act(ask, answerCommand(ask, pick), cx),
          { primary: true, disabled: !pick || gated || Boolean(this.busy), tooltip: gated ? "Open the card first" : undefined })))
        .when(!answerable(ask), (row) => row.child(this.button(`${id}-inbox`, "Open inbox", (cx) => this.openInbox(ask.machine, cx), { primary: true })))
        .when(cardPath(ask) !== null, (row) => row.child(this.button(`${id}-read`, card === undefined ? "Read card" : "Hide card", (cx) => this.openCard(ask, cx))))
        .when(Boolean(ask.terminal), (row) => row.child(this.goButton(`${id}-go`, ask.terminal)))
        .child(this.button(`${id}-dismiss`, this.confirming === key ? "Confirm dismiss" : "Dismiss", (cx) => {
          if (this.confirming !== key) {
            this.confirming = key;
            cx.notify();
          } else this.act(ask, dismissCommand(ask), cx);
        }, { disabled: Boolean(this.busy) })));
  }

  agentRow(kind, a) {
    const t = theme();
    const age = a.since ? ageText(Date.now() - a.since) : "";
    return h_flex().mx(8).my(2).px(8).py(5).gap(8).items_center().rounded(7).border(1).border_color(t.border).text_size(12)
      .child(v_flex().flex_1().min_w(0).gap(1)
        .child(div().truncate().text_color(t.foreground).child(a.name))
        .child(div().truncate().text_color(t.dim).child([a.where, age].filter(Boolean).join(" · ")))
        .when(Boolean(a.message), (el) => el.child(div().text_color(t.muted).child(a.message))))
      .child(this.goButton(`${kind}-${a.terminal}`, a.terminal, a.pane));
  }

  setHidden(hidden, cx) {
    localStorage.setItem("hidden-stalled", JSON.stringify(hidden));
    publish();
    cx.notify();
  }

  stalledRow(s, cx) {
    const t = theme();
    const id = `stalled-${s.machine ?? "here"}-${s.task_id}-${s.kind}-${s.detail}`;
    const open = this.expanded === id;
    return v_flex().mx(8).my(2).px(8).py(5).gap(5).rounded(7).border(1).border_color(t.border).text_size(12)
      .child(v_flex().id(id).gap(1).cursor_pointer()
        .on_click((_e, cx) => { this.expanded = open ? null : id; cx.notify(); })
        .child(div().truncate().text_color(t.foreground).child(`${open ? "▾" : "▸"} ${s.task_id}`))
        .child(div().truncate().text_color(t.dim).child([s.kind.replaceAll("_", " "), s.machine ?? "this computer"].join(" · "))))
      .when(open, (el) => el
        .children(stalledText(s, Date.now()).map((line) => div().text_color(t.muted).child(line)))
        .child(h_flex().gap(6).flex_wrap()
          .child(this.button(`${id}-inspect`, "Inspect", (cx) => this.inspect(s, cx), { primary: true }))
          .when(Boolean(s.terminal), (row) => row.child(this.goButton(`${id}-go`, s.terminal)))
          .child(this.button(`${id}-hide`, "Hide", (cx) => this.setHidden(hideRow(hiddenRows(), s), cx), { tooltip: "Hide here until this task changes" }))));
  }

  panel(v, cx) {
    const t = theme();
    const decisions = v.decisions.length + v.questions.length;
    const notes = v.notes.length + (v.unread ? 1 : 0);
    const empty = !decisions && !v.blocked.length && !v.finished.length && !notes && !v.stalled.length;
    const waiting = store.sources.size === 0 || [...store.sources.values()].some((s) => !s.polled);
    const body = v_flex().pb(12);
    body.children(v.problems.map((p) =>
      div().mx(8).mt(8).p(8).rounded(7).border(1).border_color(t.border).text_size(12).text_color(p.off ? t.muted : t.blocked)
        .child(`${p.machine ?? "This computer"}: ${p.off ? p.text : `not reachable: ${p.text}`}`)));
    if (decisions) {
      body.child(this.heading("Decisions", decisions));
      body.children(v.decisions.map((a) => this.askRow(a, cx)));
      body.children(v.questions.map((q) =>
        h_flex().mx(8).my(2).px(8).py(5).gap(8).items_center().rounded(7).border(1).border_color(t.border).text_size(12)
          .child(v_flex().flex_1().min_w(0)
            .child(div().truncate().text_color(t.dim).child(`${q.name} asks in chat`))
            .child(div().text_color(t.foreground).child(q.text)))
          .child(this.goButton(`question-${q.terminal}`, q.terminal))));
    }
    if (v.blocked.length) {
      body.child(this.heading("Blocked", v.blocked.length));
      body.children(v.blocked.map((a) => this.agentRow("blocked", a)));
    }
    if (v.finished.length) {
      body.child(this.heading("Finished", v.finished.length));
      body.children(v.finished.map((a) => this.agentRow("finished", a)));
    }
    if (notes) {
      body.child(this.heading("Notes", notes));
      body.children(v.notes.map((ask) => {
        const key = askKey(ask);
        const failure = this.failures[`${ask.machine ?? ""}/${ask.id}`];
        return v_flex().mx(8).my(2).px(8).py(5).gap(3).rounded(7).border(1).border_color(t.border).text_size(12)
          .child(div().text_color(t.foreground).child(ask.title))
          .child(div().text_color(t.dim).child([ask.fromName, ask.machine ?? "this computer"].join(" · ")))
          .when(Boolean(ask.detail), (el) => el.child(div().text_color(t.muted).child(ask.detail)))
          .when(Boolean(failure), (el) => el.child(div().text_color(t.blocked).child(failure)))
          .child(h_flex().gap(6).child(this.button(`read-${key}`, "Mark read", (cx) => this.act(ask, readCommand(ask), cx), { disabled: Boolean(this.busy) })));
      }));
      body.children([...store.sources.values()].filter((s) => s.unread).map((s) =>
        h_flex().mx(8).my(2).px(8).py(5).gap(8).items_center().text_size(12)
          .child(div().flex_1().text_color(t.muted).child(`${s.unread} unread message${s.unread === 1 ? "" : "s"}${s.machine ? ` on ${s.machine}` : ""}`))
          .child(this.button(`unread-${s.machine ?? "here"}`, "Open inbox", (cx) => this.openInbox(s.machine, cx)))));
    }
    if (v.stalled.length) {
      body.child(div().id("stalled-fold").cursor_pointer().on_click((_e, cx) => { this.stalledOpen = !this.stalledOpen; cx.notify(); })
        .child(this.heading(`${this.stalledOpen ? "▾" : "▸"} Stalled`, v.stalled.length)));
      if (this.stalledOpen) body.children(v.stalled.map((row) => this.stalledRow(row, cx)));
    }
    if (v.hiddenStalled) {
      body.child(h_flex().mx(8).my(2).px(8).gap(8).items_center().text_size(12)
        .child(div().flex_1().text_color(t.dim).child(`${v.hiddenStalled} stalled row${v.hiddenStalled === 1 ? "" : "s"} hidden`))
        .child(this.button("show-hidden", "Show", (cx) => this.setHidden({}, cx))));
    }
    if (empty) {
      body.child(div().p(12).text_size(12).text_color(t.dim).child(waiting ? "Checking…" : v.problems.length ? "Nothing else is waiting." : "Nothing needs you."));
    }
    return v_flex().size_full().bg(t.surface)
      .child(h_flex().flex_none().h(34).px(10).gap(8).items_center().border_b(1).border_color(t.border)
        .child(div().flex_1().text_size(13).font_semibold().text_color(t.foreground).child("Needs you"))
        .child(this.button("hide-panel", "✕", () => run("layout.hide", { id: PANEL }), { tooltip: "Hide the panel" })))
      .child(div().id("attention-scroll").flex_1().min_h(0).overflow_y_scrollbar().child(body));
  }
}
