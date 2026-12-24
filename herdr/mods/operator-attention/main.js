// The "Needs you" indicator and panel. `part: "chip"` (a block in the top bar, always in the layout)
// polls, alerts and shows a count; `part: "panel"` lists what waits and answers cards. `part: "bar"` is the
// title of the inbox dialog. It runs `akagent` here and on connected machines, and reads card
// files. Answering is by click only: there is deliberately no mod command for it. A new decision
// opens the panel without taking the keyboard. `syncdots` refreshes an installed copy of this mod.

import { View, div, svg } from "gpui-kit";
import { v_flex, h_flex, TextView, TextareaState, Textarea } from "gpui-base";
import {
  agents, terminals, machines, exec, hc, readTextFile, watchFolder, run, props, theme, shared, setShared,
  layout, layoutOptions, window, checking, notify, playSound, setBadge, openOverlay, closeOverlay,
} from "herdr";
import {
  pollCommand, pollResults, STALE_MS, statusCommand, inboxArgv, inspectArgv, stalledText, machineOf, answerCommand, dismissCommand, readCommand, isAction,
  parseList, parseJson, errorText, answerKind, bounds, toggle, ready, defaultText, cardPath, needsCard, askKey,
  buildView, chooseAlerts, chooseOpen, ageText, listed, autoClose, cardBody, noteBlock, slotKey,
} from "./asks.js";

const PANEL = "attention";
const CHIP = "attention-chip";
const CHIP_PX = 56;
const CLOSE_CHECK_MS = 500;
const REMOTE_MS = 20_000;
// The folder watch never fires for a WSL folder watched from the Windows app, so this is all it has.
const LOCAL_MS = 10_000;
const STALLED_MS = 300_000;
// A failed read is tried again after LOCAL_MS, then after twice as long each time, up to this. No
// longer: this panel is how the operator sees questions.
const MAX_WAIT_MS = 120_000;
// A timer tick can land just before a wait ends; without this it would cost a whole further tick.
const EARLY_MS = 1000;
// A reload or a closed copy cancels a poll midway. Longer than `call`'s timeout, so never a live try.
const BUSY_MS = 60_000;

// One data set for every copy of this mod. Only a revision number goes to shared state.
const store = (globalThis[Symbol.for("dots.operator-attention")] ??= { sources: new Map(), rev: 0 });

function source(machine) {
  const key = machine ?? "";
  const fresh = { machine, asks: [], disabled: false, error: null, unread: 0, stalled: [], listeners: [],
    polled: false, busy: 0, again: false, delay: 0, retryAt: 0, good: 0, since: 0, stalledRead: 0 };
  const kept = store.sources.get(key);
  if (!kept) store.sources.set(key, fresh);
  // The store outlives a reload, so a source made by an older version may lack newer fields.
  else for (const field in fresh) if (kept[field] === undefined) kept[field] = fresh[field];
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

/** The next try waits longer, and nothing runs it again at once. */
function backOff(s) {
  s.delay = Math.min(s.delay * 2 || LOCAL_MS, MAX_WAIT_MS);
  s.retryAt = Date.now() + s.delay;
  s.again = false;
}

/**
 * Reads one machine's asks, one try at a time. `changed` says something changed, so a try already
 * running is followed by another; a timer tick is just dropped. `force` skips the wait after a failure.
 */
async function poll(machine, { changed = false, force = false } = {}) {
  const s = source(machine);
  if (Date.now() - s.busy < BUSY_MS) {
    if (changed) s.again = true;
    return;
  }
  if (!force && Date.now() < s.retryAt - EARLY_MS) return;
  let turn = 0;
  try {
    do {
      s.again = false;
      turn = s.busy = Date.now();
      s.since ||= turn;
      // A try that was never cut ends without a word, so the next one redraws the late warning.
      if (turn - (s.good || s.since) > STALE_MS) publish();
      const wantStalled = turn - s.stalledRead >= STALLED_MS - EARLY_MS;
      const got = pollResults(await call(pollCommand(wantStalled), machine), wantStalled);
      // Taken for cancelled and replaced: the newer try reports.
      if (s.busy !== turn) return;
      const list = parseList(got.list, Date.now());
      const unread = list.disabled || list.error ? 0 : parseJson(got.threads, "unread", 0);
      // Which terminal each asker sits in; an older akagent answers nothing and costs no row.
      const listeners = list.asks.length ? parseJson(got.listeners, "rows", [])
        .map((r) => ({ address: r.address, where: r.where })) : [];
      const state = () => JSON.stringify([s.asks, s.disabled, s.error, s.unread, s.polled, s.stalled,
        s.listeners.filter((r) => s.asks.some((a) => a.from === r.address)).map((r) => [r.address, /^hc \S+/.exec(r.where)?.[0]])]);
      const before = state();
      const wasLate = s.good > 0 && Date.now() - s.good > STALE_MS;
      // An unreachable machine keeps no asks: it is shown as unreachable, never as zero or stale.
      Object.assign(s, { asks: list.asks, disabled: list.disabled, error: list.error, unread, listeners, polled: true });
      if (list.error) {
        backOff(s);
      } else {
        Object.assign(s, { delay: 0, retryAt: 0, good: Date.now() });
        if (wantStalled) s.stalled = parseJson(got.stalled, "stalled", []);
      }
      // Asked for at most every five minutes, answered or not: a slow one must not fail every reading.
      if (wantStalled) s.stalledRead = turn;
      // `createdAt` worked back from a coarse age moves on every poll; that is not news.
      const stable = (json) => json.replace(/"createdAt":\d+/g, "");
      if (stable(before) !== stable(state()) || (wasLate && !list.error)) publish();
    } while (s.again);
  } catch (error) {
    // Shown as a problem: a refresh that fails silently leaves rows that no longer exist.
    Object.assign(s, { asks: [], unread: 0, listeners: [], error: `Could not refresh: ${error?.message ?? error}`, polled: true });
    backOff(s);
    publish();
  } finally {
    if (s.busy === turn) s.busy = 0;
  }
}

/** This computer, then each connected machine. An unavailable one is marked, not dropped. */
function liveMachines() {
  const names = [null];
  const known = machines();
  // A machine removed from Herdr is not read again, so it must not be reported as late.
  for (const key of store.sources.keys()) {
    if (key && !known.some((m) => m.name === key)) {
      store.sources.delete(key);
      publish();
    }
  }
  for (const m of known) {
    if (m.name === null) continue;
    if (m.layout === "ready") names.push(m.name);
    else if (m.layout === "unavailable") {
      const s = source(m.name);
      if (s.error !== "Unreachable") {
        // Read at once when it is back.
        Object.assign(s, { asks: [], unread: 0, stalled: [], error: "Unreachable", polled: true, delay: 0, retryAt: 0, stalledRead: 0 });
        publish();
      }
    }
  }
  return names;
}

const view = () => buildView([...store.sources.values()], agents(), terminals());

function findNode(id, node = layout()) {
  return node?.id === id ? node : (node?.children ?? []).map((child) => findNode(id, child)).find(Boolean);
}

function remembered(key) {
  try {
    return JSON.parse(localStorage.getItem(key)) ?? [];
  } catch {
    // Unreadable: treat as a first poll.
    return [];
  }
}

function panelShown() {
  const node = findNode(PANEL);
  return Boolean(node) && !node.hidden;
}

export default class OperatorAttention extends View {
  init(_props, cx) {
    this.part = props()?.part ?? "panel";
    this.picks = {};
    this.drafts = {};
    this.notes = {};
    this.closing = null;
    this.autoCloses = true;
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
    if (this.part === "panel") {
      store.panel = this;
      cx.timer.every(15_000, (cx) => window()?.visible !== false && cx.notify());
    }
    // "pill" is what an older layout calls the chip.
    if (this.part !== "chip" && this.part !== "pill") return;

    const read = async (names) => {
      await Promise.all(names.map((name) => poll(name)));
      this.alert();
    };
    const local = () => [null];
    const remote = () => liveMachines().filter(Boolean);
    cx.spawn(async () => read(remote()));
    cx.timer.every(LOCAL_MS, (cx) => cx.spawn(async () => read(local())));
    cx.timer.every(REMOTE_MS, (cx) => cx.spawn(async () => read(remote())));
    cx.timer.every(CLOSE_CHECK_MS, () => this.closeWhenDone());
    // The watch starts after the first read, so this computer never has two starts at once.
    cx.spawn(async (cx) => {
      await read(local());
      await this.watch(cx);
    });
  }

  /** The chip decides, since it always runs and sees every row go. */
  closeWhenDone() {
    const open = panelShown() && this.autoCloses;
    let count = 0;
    let errors = [];
    if (open) {
      const v = view();
      count = listed(v);
      errors = v.problems.filter((p) => !p.off).map((p) => p.machine ?? "");
    }
    const next = autoClose(this.closing, { now: Date.now(), open, count, errors, holding: Boolean(store.panel?.holding()) });
    this.closing = next.state;
    if (next.close) run("layout.hide", { id: PANEL });
  }

  /** An answer is being sent, or typed: a box has the keyboard, or a listed ask's box has text. */
  holding() {
    if (this.busy) return true;
    const decisions = view().decisions;
    const keys = new Set(decisions.map(askKey));
    const slots = new Set(decisions.map(slotKey));
    const typed = (boxes, listedKeys) =>
      Object.entries(boxes).some(([key, d]) => d.focused || (listedKeys.has(key) && d.input.value().trim() !== ""));
    return typed(this.drafts, keys) || typed(this.notes, slots);
  }

  /** Text boxes are made by a click, never in `render`. */
  textBox(placeholder, rows, onEdit) {
    const box = { input: TextareaState.new({ placeholder, rows }), focused: false };
    box.input.on("change", (_e, cx) => { onEdit?.(box); cx.notify(); });
    box.input.on("focus", () => { box.focused = true; });
    box.input.on("blur", () => { box.focused = false; });
    return box;
  }

  write(ask, cx) {
    const draft = (this.drafts[askKey(ask)] ??= this.textBox("Your answer", 4));
    draft.input.focus();
    cx.notify();
  }

  /** Kept by ask, not revision, so a revision does not lose what was typed. */
  addNote(ask, cx) {
    const note = (this.notes[slotKey(ask)] ??= Object.assign(
      // An edit makes the note one for the revision then on screen.
      this.textBox("Optional note, sent with your answer", 2, (box) => { box.revision = box.drawn; }),
      { revision: ask.revision, drawn: ask.revision },
    ));
    note.input.focus();
    cx.notify();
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
      await poll(null, { changed: true });
      this.alert();
    }
  }

  /** Opens the closed panel once for each new decision. It takes no keyboard focus. */
  openForNew(decisions) {
    const { fresh, next } = chooseOpen(remembered("opened"), decisions);
    localStorage.setItem("opened", JSON.stringify(next));
    // Recorded even while switched off, so switching it on opens nothing old.
    if (!fresh.length || layoutOptions()?.attention_auto_open === false) return false;
    if (panelShown() || !findNode(PANEL)) return false;
    run("layout.show", { id: PANEL });
    return true;
  }

  alert() {
    // The first poll of each machine after a start only records what is already there.
    const decisions = view().decisions;
    const opened = this.openForNew(decisions);
    const { fresh, next } = chooseAlerts(remembered("alerted"), decisions);
    const unseen = fresh.filter((a) => this.known.has(a.machine ?? ""));
    for (const s of store.sources.values()) if (s.polled) this.known.add(s.machine ?? "");
    localStorage.setItem("alerted", JSON.stringify(next));
    if (!unseen.length) return;
    playSound("blocked");
    // An opened panel already shows what a toast would say.
    if (window()?.active && !opened && !panelShown()) {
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
    this.autoCloses = layoutOptions()?.attention_auto_close !== false;
    const badge = v.urgent ? String(v.urgent) : null;
    if (!checking() && badge !== this.badge) {
      this.badge = badge;
      setBadge(badge);
    }
    const unknown = v.problems.some((p) => !p.off);
    // Nothing waiting: the bell stays, dimmed and without a count.
    const waiting = v.urgent > 0 || v.lesser > 0 || unknown;
    // An earlier version narrowed the chip to 1px, and that size is remembered.
    if (!checking() && findNode(CHIP)?.size?.px === 1) run("layout.resize", { id: CHIP, px: CHIP_PX });
    const open = panelShown();
    const ink = open ? t.foreground : waiting ? t.muted : t.dim;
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
        .text_color(ink)
        .hover((s) => s.bg(t.hover))
        .tooltip("Needs you: open or close the panel")
        .accessibility_label("Needs you")
        .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
        .on_click(() => run("layout.toggle", { id: PANEL }))
        .child(svg("mods/operator-attention/bell.svg").size(14).flex_none().text_color(ink))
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
    const slot = slotKey(ask);
    delete this.failures[slot];
    cx.spawn(async (cx) => {
      try {
        const done = await call(command, ask.machine);
        if (done.code !== 0) this.failures[slot] = errorText(done);
        // An answer that went through shows that a start works, so do not wait to re-read.
        await poll(ask.machine, { changed: true, force: done.code === 0 });
        delete this.picks[key];
        // A refused answer keeps its text for another try.
        if (done.code === 0) {
          for (const [boxes, id] of [[this.drafts, key], [this.notes, slot]]) {
            boxes[id]?.input.release();
            delete boxes[id];
          }
        }
      } finally {
        // Whatever went wrong, the buttons must come back.
        this.busy = null;
        cx.notify();
      }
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
        this.cards[key] = cardBody(text);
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
    const kind = answerKind(ask);
    const draft = this.drafts[key];
    const picked = this.picks[key] ?? (kind === "many" ? [] : undefined);
    const value = kind === "text" ? draft?.input.value() : picked;
    const chosen = (k) => (kind === "many" ? picked.includes(k) : picked === k);
    const { min, max } = kind === "many" ? bounds(ask) : {};
    const fallback = defaultText(ask);
    const sending = this.busy === key;
    const gated = needsCard(ask) && !this.opened.has(key);
    const card = this.cards[key];
    const failure = this.failures[slotKey(ask)];
    const note = this.notes[slotKey(ask)];
    if (note) note.drawn = ask.revision;
    const blocked = note ? noteBlock(ask, note.input.value(), note.revision) : null;
    const age = ask.createdAt === null ? "" : ageText(Date.now() - ask.createdAt);
    const who = [ask.fromName, ask.machine ?? "this computer", age].filter(Boolean).join(" · ");
    return v_flex().mx(8).my(4).p(8).gap(5).rounded(7).border(1).border_color(ask.blocking ? t.blocked : t.border).text_size(12)
      .when(isAction(ask), (el) => el.child(div().text_size(11).font_semibold().text_color(t.accent).child("Action for you")))
      .child(div().font_semibold().text_size(13).text_color(t.foreground).child(ask.title))
      .child(div().text_color(t.dim).child(who + (ask.blocking ? " · blocking" : "") + (ask.changed ? ` · changed: ${ask.changed}` : "")))
      .when(Boolean(ask.detail), (el) => el.child(div().text_color(t.muted).child(ask.detail)))
      .when(Boolean(fallback), (el) => el.child(div().text_color(t.dim).child(fallback)))
      .when(kind === "many", (el) => el.child(div().text_color(t.dim)
        .child(`${min === max ? `Pick ${min}` : `Pick ${min} to ${max}`} · ${picked.length} picked`)))
      .when(kind === "one" || kind === "many", (el) => el.child(v_flex().gap(3).children(ask.choices.map((c) =>
        h_flex().id(`${id}-${c.key}`).px(8).py(4).gap(6).rounded(5).cursor_pointer().border(1)
          .border_color(chosen(c.key) ? t.accent : t.border)
          .when(chosen(c.key), (row) => row.bg(t.selected))
          .hover((s) => s.bg(t.hover))
          .on_click((_e, cx) => { this.picks[key] = kind === "many" ? toggle(ask, picked, c.key) : c.key; cx.notify(); })
          .child(div().flex_none().text_color(t.dim).child(kind === "many" ? (chosen(c.key) ? "☑" : "☐") : c.key))
          .child(div().flex_1().min_w(0).text_color(t.foreground).child(c.label))
          .when(ask.recommended.includes(c.key), (row) => row.child(div().flex_none().text_color(t.accent).child("recommended")))))))
      .when(Boolean(draft), (el) => el.child(div().w_full().p(4).rounded(5).border(1).border_color(t.input).text_color(t.foreground)
        .child(Textarea.new(draft.input))))
      .when(Boolean(note), (el) => el.child(div().w_full().p(4).rounded(5).border(1).border_color(t.input).text_color(t.foreground)
        .child(Textarea.new(note.input))))
      .when(Boolean(blocked), (el) => el.child(div().text_color(t.blocked).child(blocked.text)))
      .when(card !== undefined, (el) => el.child(div().p(6).rounded(5).bg(t.surface).text_color(t.foreground)
        .child(TextView.markdown(`${id}-card`, card).selectable(true))))
      .when(Boolean(failure), (el) => el.child(div().text_color(t.blocked).child(failure)))
      .child(h_flex().gap(6).flex_wrap()
        .when(kind === "text" && !draft, (row) => row.child(this.button(`${id}-write`, "Write answer", (cx) => this.write(ask, cx), { primary: true })))
        .when(kind === "one" || kind === "many" || Boolean(draft), (row) => row.child(this.button(`${id}-send`, sending ? "Sending…" : "Send",
          // Read the box at the click: it may have changed since this was drawn.
          (cx) => {
            const answer = kind === "text" ? draft.input.value() : value;
            const words = note?.input.value();
            if (!ready(ask, answer)) return;
            if (note && noteBlock(ask, words, note.revision)) cx.notify();
            else this.act(ask, answerCommand(ask, answer, words), cx);
          },
          { primary: true, disabled: !ready(ask, value) || gated || Boolean(blocked) || Boolean(this.busy), tooltip: gated ? "Open the card first" : undefined })))
        .when((kind === "one" || kind === "many") && !note, (row) => row.child(this.button(`${id}-note`, "Add note", (cx) => this.addNote(ask, cx))))
        .when(blocked?.kind === "stale", (row) => row.child(this.button(`${id}-keep`, "Keep note", (cx) => { note.revision = ask.revision; cx.notify(); })))
        .when(kind === null, (row) => row.child(this.button(`${id}-inbox`, "Open inbox", (cx) => this.openInbox(ask.machine, cx), { primary: true })))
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
          .when(Boolean(s.terminal), (row) => row.child(this.goButton(`${id}-go`, s.terminal)))));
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
        .child(`${p.machine ?? "This computer"}: ${p.off || p.stale ? p.text : `not reachable: ${p.text}`}`)));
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
