// The "Needs you" indicator and panel. `part: "chip"` (a block in the top bar, always in the layout)
// polls, alerts and shows a count; `part: "panel"` lists what waits and answers cards; `part: "card"` is
// one ask in a large dialog. `part: "bar"` is the title of the inbox dialog. It runs `akagent` here and on connected machines, and reads card
// files. Answering is by click only: there is deliberately no mod command for it. A new decision
// opens the panel without taking the keyboard. `syncdots` refreshes an installed copy of this mod.

import { View, div, svg, image } from "gpui-kit";
import { v_flex, h_flex, TextView, TextareaState, Textarea, ScrollHandle } from "gpui-base";
import {
  agents, terminals, machines, exec, hc, readTextFile, watchFolder, run, props, theme, shared, setShared,
  layout, layoutOptions, window, checking, notify, playSound, setBadge, openOverlay, closeOverlay,
  focused, nextCommand, appHome, settings,
} from "herdr";
import { writeFile, mkdir, unlink } from "fs/promises";
import {
  pollCommand, pollResults, STALE_MS, statusCommand, inboxArgv, inspectArgv, stalledText, machineOf, answerCommand, dismissCommand, readCommand, isAction,
  parseList, parseJson, errorText, answerKind, bounds, toggle, ready, defaultText, cardPath, askKey,
  buildView, chooseAlerts, chooseOpen, ageText, listed, autoClose, cardBody, cardParts, figureProblem, figureBox, FIGURE_BOX, dialogSize, showsDetail, isWide, TEXT_WIDTH, UNREADABLE, noteBlock, slotKey, stepIndex, isNotice, literal, sendHint,
  commentable, stallNoticeCommand, stallKey, chooseTell,
  noteText, carriesWords, storedAnswerCommand, sameAnswer, answerWords, heldText,
} from "./asks.js";
import { markdownSlice, blocks, segments } from "./markdown.js";

// Pictures the large view draws are copied here, since the app only draws from its own folder.
const PICTURES = "data/operator-attention-pictures";
const PANEL = "attention";
const CHIP = "attention-chip";
const CHIP_PX = 56;
// A change closes the panel itself. This notices it being opened, which redraws nothing.
const CLOSE_CHECK_MS = 500;
const SYNC_MS = 300;
// How far a press may move and still be a click.
const DRAG_PX = 4;
const REMOTE_MS = 20_000;
// The folder watch never fires for a WSL folder watched from the Windows app, so this is all it has.
const LOCAL_MS = 10_000;
const STALLED_MS = 300_000;
// An answer not accepted by now is held and tried again: long enough for a busy machine, short
// enough to say so while the operator is still looking.
const SEND_MS = 8000;
const RETRY_MS = 3000;
const MAX_RETRY_MS = 30_000;
// Copy over the card body, taken from the app's own TextView binding so it gives the Markdown source.
// A binding at the same depth that is added later wins.
const COPY_ACTION = "operator-attention.copy-markdown";
const COPY_CONTEXT = "NeedsYouCard";
const COPY_KEYS = ["ctrl-c", "cmd-c"];
let copyBound = false;
const COMMENT_ACTION = "operator-attention.comment-selection";
const COMMENT_KEYS = ["ctrl-alt-m", "cmd-alt-m"];
let commentBound = false;
// A failed read is tried again after LOCAL_MS, then after twice as long each time, up to this. No
// longer: this panel is how the operator sees questions.
const MAX_WAIT_MS = 120_000;
// A timer tick can land just before a wait ends; without this it would cost a whole further tick.
const EARLY_MS = 1000;
// A reload or a closed copy cancels a poll midway. Longer than `call`'s timeout, so never a live try.
const BUSY_MS = 60_000;

/** " on <machine>" for a dialog's title. This computer (null) goes by the Agents list's name. */
async function onMachine(machine) {
  let name = machine;
  try {
    const result = name ? null : await exec("hostname", ["-s"]);
    if (result?.code === 0) name = result.stdout.trim();
  } catch {}
  return name ? ` on ${name}` : "";
}

// One data set for every copy of this mod. Only a revision number goes to shared state.
const store = (globalThis[Symbol.for("dots.operator-attention")] ??= { sources: new Map(), rev: 0 });
// What the person picked and typed, shared by the panel and the card dialog. Text boxes belong to one
// view each and copy from here, so a half-typed note outlives a refresh, a closed dialog and a reload.
const ui = (store.ui ??= { picks: {}, texts: {}, cards: {}, opened: new Set(), failures: {}, busy: null, jobs: [] });

// A reload keeps the store an older copy made.
ui.cards ??= {};
// Answers whose machine did not answer, by ask. Each is sent again until akagent accepts or refuses it.
ui.held ??= new Map();

const noteId = (ask) => `note:${slotKey(ask)}`;
const draftId = (ask) => `draft:${slotKey(ask)}`;
const textOf = (id) => ui.texts[id]?.value ?? "";
// Keep quoted drafts only in memory, across copies of the mod, not in shared app state.
const comments = (ui.comments ??= new Map());
const commentsAt = (ask) => comments.get(slotKey(ask)) ?? [];
const currentComments = (ask) => commentsAt(ask).filter((comment) => comment.key === askKey(ask));
// A reload cancels a task midway, so a send is not believed to be running for ever.
const sending = () => (ui.busy && Date.now() - ui.busy.at < BUSY_MS ? ui.busy.key : null);

/** Takes up what was typed into this box since it last agreed with the shared text. */
function commit(box) {
  const value = box.input.value();
  if (value === box.synced) return;
  box.synced = value;
  ui.texts[box.id] = { value, revision: box.drawn };
}

/** `commit`, then shows what was typed in another view. */
function sync(box) {
  commit(box);
  const value = textOf(box.id);
  if (value === box.synced) return false;
  box.synced = value;
  box.input.set_value(value);
  return true;
}

/** An ask that still waits, whatever its revision. */
const waitingAsk = (slot) => {
  const v = view();
  return [...v.decisions, ...v.notes].find((ask) => slotKey(ask) === slot);
};

function source(machine) {
  const key = machine ?? "";
  const fresh = { machine, asks: [], disabled: false, error: null, unread: 0, stalled: [], listeners: [],
    polled: false, busy: 0, again: false, answered: [], delay: 0, retryAt: 0, good: 0, since: 0, stalledRead: 0, told: [] };
  const kept = store.sources.get(key);
  if (!kept) store.sources.set(key, fresh);
  // The store outlives a reload, so a source made by an older version may lack newer fields.
  else for (const field in fresh) if (kept[field] === undefined) kept[field] = fresh[field];
  return store.sources.get(key);
}

function publish() {
  setShared("operator-attention.rev", ++store.rev);
  store.check?.();
}

async function call([command, args], on, timeout = 20_000) {
  try {
    return await exec(command, args, { on, timeout });
  } catch (error) {
    // The program never answered: it may or may not have run.
    return { code: -1, stdout: "", stderr: String(error?.message ?? error), unreached: true };
  }
}

/** The next try waits longer, and nothing runs it again at once. */
function backOff(s) {
  s.delay = Math.min(s.delay * 2 || LOCAL_MS, MAX_WAIT_MS);
  s.retryAt = Date.now() + s.delay;
  s.again = false;
}

/**
 * Sends each newly stalled row to the primary of its machine. One that could not be sent, also for
 * want of a primary, is tried again with the next reading of stalled tasks.
 */
async function tellPrimary(s, machine) {
  if (layoutOptions()?.attention_stall_notice === false) return;
  const { fresh, told } = chooseTell(s.told, s.stalled);
  s.told = told;
  if (!fresh.length) return;
  const result = await call(stallNoticeCommand(fresh), machine, 120_000);
  if (result.code === 0) s.told.push(...fresh.map(stallKey));
  // The command logs its own reasons; this is for a run that never got that far.
  else console.log(`stall-notice on ${machine ?? "here"}: exit ${result.code}: ${result.stderr}`);
}

/**
 * Reads one machine's asks, one try at a time. `changed` says something changed, so a try already
 * running is followed by another; a timer tick is just dropped. `force` skips the wait after a failure.
 */
async function poll(machine, { changed = false, force = false } = {}) {
  if (!isConnected(machine)) return;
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
      // A disconnected machine's old read cannot repopulate it, even after it reconnects.
      if (s.busy !== turn || store.sources.get(machine ?? "") !== s) return;
      const list = parseList(got.list, Date.now());
      // A read that started before an answer was accepted may still list that ask.
      s.answered = s.answered.filter((done) => done.at >= turn);
      list.asks = list.asks.filter((ask) => !s.answered.some((done) => done.id === ask.id && done.revision === ask.revision));
      // A failed query is not an answer. Keep showing the error while connected.
      const unread = list.disabled || list.error ? 0 : parseJson(got.threads, "unread", s.unread);
      // Which terminal each asker sits in; an older akagent answers nothing and costs no row.
      const listeners = list.asks.length ? parseJson(got.listeners, "rows", [])
        .map((r) => ({ address: r.address, where: r.where })) : [];
      const state = () => JSON.stringify([s.asks, s.disabled, s.error, s.unread, s.polled, s.stalled,
        s.listeners.filter((r) => s.asks.some((a) => a.from === r.address)).map((r) => [r.address, /^hc \S+/.exec(r.where)?.[0]])]);
      const before = state();
      const wasLate = s.good > 0 && Date.now() - s.good > STALE_MS;
      Object.assign(s, { asks: list.asks, disabled: list.disabled, error: list.error, unread, listeners, polled: true });
      if (list.error) {
        backOff(s);
      } else {
        Object.assign(s, { delay: 0, retryAt: 0, good: Date.now() });
        if (wantStalled) {
          s.stalled = parseJson(got.stalled, "stalled", s.stalled);
          // Not awaited: sending must not hold back the next reading.
          if (got.stalled.code === 0) tellPrimary(s, machine);
        }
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

const connected = () => (store.connected ??= new Set());
const isConnected = (machine) => machine === null || connected().has(machine);
const visibleSources = () => [...store.sources.values()].filter((s) => isConnected(s.machine));
const unreadable = (machine) => !isConnected(machine) || Boolean(store.sources.get(machine ?? "")?.error);

/** What was written for an ask when a send of it was started. */
const written = (ask) => ({ draft: textOf(draftId(ask)), note: textOf(noteId(ask)),
  comments: new Map(commentsAt(ask).map((c) => [c, c.text])) });

/** Keeps an answer to send later. `tried` says it was started, so it may have arrived. */
function hold({ ask, command, snapshot, sent }, tried) {
  ui.held.set(slotKey(ask), { ask, command, snapshot, sent: sent ?? written(ask), tried, refused: null, flying: 0,
    wait: RETRY_MS, next: Date.now() + RETRY_MS });
}

/** False when the files the quotes came from differ; null when the machine does not answer. */
async function fileMatches(ask, snapshot) {
  // Older asks can name files without recording a digest, so the file is read again.
  if (!snapshot?.path) return true;
  try {
    const fresh = await readTextFile(snapshot.path, { on: ask.machine });
    if (typeof fresh === "string") return cardBody(fresh) === snapshot.body;
  } catch {}
  return (await call(["true", []], ask.machine, SEND_MS)).unreached ? null : false;
}

const CHANGED = "This card changed or could not be checked. Nothing was sent. Close and reopen it to read it again.";

/**
 * One try. akagent stores one answer per ask and refuses a revised, withdrawn or closed one, so a
 * repeat is safe. `tried` says an earlier try may have stored this answer.
 */
async function deliver({ ask, command, snapshot }, tried, stillDrawn = () => true) {
  const arrived = async () => {
    const stored = await call(storedAnswerCommand(ask, command), ask.machine, SEND_MS);
    return stored.unreached ? null : stored.code === 0 && sameAnswer(stored, command);
  };
  const matches = await fileMatches(ask, snapshot);
  if (matches === null) return { unreached: true, started: tried };
  if (!matches || !stillDrawn()) {
    // An earlier try may have stored it, and the card may have changed since because of that.
    const found = tried && carriesWords(command) ? await arrived() : false;
    if (found === null) return { unreached: true, started: tried };
    return found ? { sent: true } : { refused: CHANGED };
  }
  const done = await call(command, ask.machine, carriesWords(command) ? SEND_MS : undefined);
  if (done.code === 0) {
    // Words are only thrown away once akagent names the ask it stored them for.
    if (!carriesWords(command) || confirms(done.stdout, ask)) return { sent: true };
    return { refused: "akagent did not confirm that it stored this" };
  }
  if (done.unreached) return { unreached: true, started: true, refused: errorText(done) };
  if (carriesWords(command) && (tried || /already answered/.test(errorText(done)))) {
    const found = await arrived();
    if (found === null) return { unreached: true, started: tried };
    if (found) return { sent: true };
  }
  return { refused: errorText(done) };
}

/** Whether akagent's answer to a send names this ask. */
function confirms(stdout, ask) {
  try {
    return JSON.parse(stdout).id === ask.id;
  } catch {
    return false;
  }
}

/** What an accepted send leaves behind: words written or edited since it was started stay, and are said. */
function accept(ask, sent) {
  const slot = slotKey(ask);
  const later = [];
  for (const [id, was] of [[draftId(ask), sent.draft], [noteId(ask), sent.note]]) {
    if (textOf(id) === was) delete ui.texts[id];
    else if (textOf(id).trim()) later.push(textOf(id));
  }
  const left = commentsAt(ask).filter((c) => sent.comments.get(c) !== c.text);
  later.push(...left.map((c) => c.text).filter((words) => words.trim()));
  if (left.length) comments.set(slot, left);
  else comments.delete(slot);
  if (later.length) notify({ title: ask.title, body: `Not sent, because you wrote it after Send: ${later.join(" · ")}`, level: "warning" });
  delete ui.picks[askKey(ask)];
  ui.held.delete(slot);
  delete ui.failures[slot];
  // Accepted is closed: the ask leaves the list now, not after the next read.
  const s = source(ask.machine);
  s.answered.push({ id: ask.id, revision: ask.revision, at: Date.now() });
  s.asks = s.asks.filter((a) => a.id !== ask.id || a.revision !== ask.revision);
}

/** A cached layout and its terminals can outlive the core connection. Ask the core instead. */
async function refreshConnections() {
  let listed;
  try {
    const result = await hc(["machine", "ls", "--json"]);
    if (result.code !== 0) return;
    listed = JSON.parse(result.stdout).machines;
    if (!Array.isArray(listed) || !listed.every((m) => typeof m?.name === "string" && typeof m.state === "string")) return;
  } catch { return; } // A failed read is not an empty list.
  const before = connected();
  const next = new Set(listed.filter((m) => m.state === "connected" && m.name && !m.temporary).map((m) => m.name));
  const lost = [...before].filter((name) => !next.has(name));
  store.connected = next;
  // Forget the poll state, not the user's drafts. Reconnect starts a fresh read without backoff.
  for (const key of store.sources.keys()) if (key && !next.has(key)) store.sources.delete(key);
  if (lost.length || [...next].some((name) => !before.has(name))) {
    // Losing the last item is not answering it, even when the machine was removed altogether.
    store.away = lost;
    publish();
  }
}

const view = () => buildView(
  visibleSources(),
  agents().filter((a) => isConnected(machineOf(a.address))),
  terminals().filter((t) => isConnected(machineOf(t.address))),
);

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
    this.drafts = {};
    this.notes = {};
    this.commentBoxes = new Map();
    // The list of blocks to pick a comment's passage from, while it is shown.
    this.picking = null;
    this.closing = null;
    this.autoCloses = true;
    this.cards = {};
    this.readCards = new Set();
    // The open cards' pictures by ask and file name: the copy's path, or "" when it failed.
    this.pictures = {};
    this.pictureProblems = {};
    this.pictureBoxes = {};
    this.confirming = null;
    this.stalledOpen = false;
    this.expanded = null;
    this.badge = undefined;
    this.known = new Set();
    // One focus handle for each card's Open, and the cards in the order they are drawn.
    this.opens = {};
    this.order = [];
    this.scroll = this.part === "panel" ? ScrollHandle.new() : null;
    this.wantsKeys = false;
    if (checking()) return;
    if (this.part === "panel") {
      // The palette entry in mod.json: the one way to get the keyboard here from a terminal.
      cx.spawn(async () => {
        for (;;) {
          if ((await nextCommand()) === "focus") this.wantsKeys = true;
        }
      });
      cx.timer.every(15_000, (cx) => {
        if (window()?.visible === false) return;
        this.measure(cx);
        cx.notify();
      });
      this.measure(cx);
    }
    // Read once, here: a timer or task must not depend on which copy `props()` answers for later.
    this.slot = props()?.slot;
    this.overlay = props()?.overlay;
    if (this.part === "card") {
      this.addCommentFocus = cx.focus_handle();
      this.pickFocus = cx.focus_handle();
      this.sendFocus = cx.focus_handle();
      this.cardScroll = ScrollHandle.new();
      this.clearQuoteFocus = cx.focus_handle();
    }
    // Text boxes cannot be made while drawing, so they are made here and on a short timer.
    if (this.part === "panel" || this.part === "card") {
      const tick = (cx) => {
        const boxes = this.syncBoxes(cx);
        const opens = this.part === "panel" && this.syncOpens(cx);
        if (boxes || opens) cx.notify();
        if (this.part === "panel") {
          this.moveKeys();
          this.readAhead(cx);
        }
      };
      cx.timer.every(SYNC_MS, tick);
      tick(cx);
    }
    // "pill" is what an older layout calls the chip.
    if (this.part !== "chip" && this.part !== "pill") return;

    const read = async (names) => {
      await Promise.all(names.map((name) => poll(name)));
      this.alert();
    };
    let refreshing = false;
    const readRemote = async () => {
      if (refreshing) return;
      refreshing = true;
      try { await refreshConnections(); }
      finally { refreshing = false; }
      await read([...connected()]);
    };
    cx.spawn(readRemote);
    cx.timer.every(LOCAL_MS, (cx) => cx.spawn(async () => read([null])));
    cx.timer.every(REMOTE_MS, (cx) => cx.spawn(readRemote));
    store.check = () => this.closeWhenDone();
    cx.timer.every(CLOSE_CHECK_MS, store.check);
    // A click wakes this copy at once; the timer covers a wake that never arrives.
    cx.spawn(async (cx) => {
      for (;;) {
        this.runJobs(cx);
        await new Promise((resolve) => (store.wake = resolve));
      }
    });
    cx.timer.every(SYNC_MS, (cx) => {
      this.runJobs(cx);
      this.retryHeld(cx);
    });
    // The watch starts after the first read, so this computer never has two starts at once.
    cx.spawn(async (cx) => {
      await read([null]);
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
    // The native layout can report a loss before the next core snapshot.
    const away = open ? [...(store.away ?? []), ...machines()
      .filter((m) => m.name !== null && m.layout !== "ready").map((m) => m.name)] : [];
    const next = autoClose(this.closing, { open, count, errors, away, holding: Boolean(sending()) || ui.held.size > 0 });
    store.away = [];
    this.closing = next.state;
    if (next.close) run("layout.hide", { id: PANEL });
  }

  /** Never called from `render`, where a text box cannot be made. */
  textBox(id, placeholder, rows, revision) {
    const box = { id, input: TextareaState.new({ placeholder, rows }), focused: false, synced: "",
      drawn: ui.texts[id]?.revision ?? revision };
    box.input.on("change", (_e, cx) => { commit(box); cx.notify(); });
    box.input.on("focus", () => { box.focused = true; });
    box.input.on("blur", () => { box.focused = false; });
    return box;
  }

  /**
   * Gives every listed choice ask its note box, and a text ask its box once it has text (the dialog
   * gives one at once), and brings the boxes up to date. True when the view must be drawn again.
   */
  syncBoxes(cx) {
    const card = this.part === "card";
    const only = card ? waitingAsk(this.slot) : null;
    const waiting = card ? null : view();
    const asks = card ? (only ? [only] : []) : [...waiting.decisions, ...waiting.notes];
    let changed = false;
    const wanted = { drafts: new Set(), notes: new Set() };
    const give = (boxes, key, id, ask, placeholder, rows) => {
      if (boxes[key]) return;
      boxes[key] = this.textBox(id, placeholder, rows, ask.revision);
      changed = true;
    };
    for (const ask of asks) {
      if (answerKind(ask) === "text") {
        wanted.drafts.add(slotKey(ask));
        if (card || textOf(draftId(ask))) give(this.drafts, slotKey(ask), draftId(ask), ask, "Your answer", 4);
      }
      if (commentable(ask)) {
        wanted.notes.add(slotKey(ask));
        give(this.notes, slotKey(ask), noteId(ask), ask, "Note for the agent (optional)", isNotice(ask) ? 1 : 2);
      }
    }
    for (const [name, boxes] of [["drafts", this.drafts], ["notes", this.notes]]) {
      for (const [key, box] of Object.entries(boxes)) {
        if (sync(box)) changed = true;
        // Focused or not: a box that is no longer drawn may never hear that it lost the keyboard.
        if (wanted[name].has(key)) continue;
        box.input.release();
        delete boxes[key];
        changed = true;
      }
    }
    if (card && this.pendingQuote && !this.quotedThisCard(only, this.pendingQuote)) {
      this.pendingQuote = null;
      changed = true;
    }
    if (card && this.picking && (!only || askKey(only) !== this.picking.key)) {
      this.stopPicking();
      changed = true;
    }
    if (card && this.syncCommentBoxes(only, cx)) changed = true;
    // The dialog reads its card without being asked.
    if (only && cardPath(only) !== null && this.cards[askKey(only)] === undefined) this.loadCard(only, cx);
    return changed;
  }

  /** The window's size, from the file the app keeps it in, in the px this mod writes. */
  measure(cx) {
    cx.spawn(async () => {
      try {
        const [, , width, height] = JSON.parse(await readTextFile(`${appHome()}/window.json`)).bounds;
        const zoom = settings()?.zoom || 1;
        if (width > 0 && height > 0) ui.screen = { width: width / zoom, height: height / zoom };
      } catch {
        // The large view then opens at its largest.
      }
    });
  }

  /** Reads each waiting card once, so that Open knows how large to make the view. */
  readAhead(cx) {
    const v = view();
    for (const ask of [...v.decisions, ...v.notes]) {
      const key = askKey(ask);
      if (cardPath(ask) === null || key in ui.cards) continue;
      ui.cards[key] = undefined;
      cx.spawn(async () => {
        try {
          const text = await readTextFile(cardPath(ask), { on: ask.machine });
          if (text !== null) ui.cards[key] = cardBody(text);
        } catch {
          // The large view says so when it reads the card.
        }
      });
    }
  }

  /** Handles cannot be made while drawing either. True when the panel must be drawn again. */
  syncOpens(cx) {
    const v = view();
    const wanted = new Set([...v.decisions, ...v.notes].map(slotKey));
    let changed = false;
    let lost = false;
    for (const key of wanted) {
      if (this.opens[key]) continue;
      this.opens[key] = cx.focus_handle();
      changed = true;
    }
    for (const [key, handle] of Object.entries(this.opens)) {
      if (wanted.has(key)) continue;
      // A card that goes while its Open has the keyboard must not take it along.
      lost ||= handle.is_focused();
      handle.release();
      delete this.opens[key];
    }
    if (lost) this.leaveKeys();
    return changed;
  }

  /**
   * Moves the keyboard on a timer, after the app has done its own focus work for a palette or a
   * dialog that just closed.
   */
  moveKeys() {
    if (this.wantsKeys) {
      this.wantsKeys = false;
      const first = this.order.find((row) => this.opens[row.key]);
      if (first) this.focusOpen(first);
    }
    const back = ui.back;
    if (!back?.closed) return;
    ui.back = null;
    const row = this.order.find((r) => r.key === back.slot);
    if (!back.byMouse && row && this.opens[row.key]) return this.focusOpen(row);
    // A click leaves the keyboard where it was before, and so does a card that is gone.
    const box = back.box && Object.values({ ...this.notes, ...this.drafts }).find((b) => b.id === back.box);
    if (box) box.input.focus();
    else this.leaveKeys();
  }

  focusOpen(row) {
    // A press that never became a click says nothing about a later Enter.
    this.openPress = null;
    this.opens[row.key].focus();
    this.scroll.scroll_to_item(row.item);
  }

  /** Hands the keyboard back to the focused pane. */
  leaveKeys() {
    const at = focused();
    if (at?.pane) run("pane.focus", { pane: at.pane });
    else if (at?.terminal) run("pane.focus", { terminal: at.terminal });
  }

  /**
   * Takes the keyboard out of the text box that has it, keeping the text; the app then gives it to the
   * pane, or to the large view when that is open. False when no box has it.
   */
  leaveBox() {
    const box = [...Object.values(this.notes), ...Object.values(this.drafts), ...this.commentBoxes.values()].find((b) => b.focused);
    box?.input.blur();
    return Boolean(box);
  }

  /**
   * Esc in a text box, which passes it on, and Tab, Shift+Tab and Esc while an Open has the keyboard.
   * Enter and Space are its click.
   */
  panelKeys(event, cx) {
    if (event.key === "escape" && this.leaveBox()) {
      cx.stop_propagation();
      cx.notify();
      return;
    }
    const at = this.order.findIndex((row) => this.opens[row.key]?.is_focused());
    if (at < 0) return;
    if (event.key === "tab") {
      const next = this.order[stepIndex(at, this.order.length, event.modifiers.shift)];
      if (this.opens[next.key]) this.focusOpen(next);
    } else if (event.key === "escape") this.leaveKeys();
    else return;
    cx.stop_propagation();
    cx.notify();
  }

  /** A card's Open: a tab stop with a focus mark. */
  openButton(id, ask) {
    const key = slotKey(ask);
    const handle = this.opens[key];
    return this.button(id, "Open", () => {
      // The press is kept on the view: a redraw between it and the click makes a new button.
      const press = this.openPress?.key === key ? this.openPress : null;
      this.openPress = null;
      ui.back = { slot: key, byMouse: Boolean(press), box: press?.box ?? null, closed: false };
      this.openLarge(ask);
    }, {
      handle,
      onPress: () => {
        // Its own field: the press goes on to the row, which keeps `press` for drags.
        this.openPress = { key, box: Object.values({ ...this.notes, ...this.drafts }).find((b) => b.focused)?.id ?? null };
      },
    });
  }

  /** The large view closed, by Esc, its button, a click outside or a sent answer. */
  async close() {
    this.gone = true;
    if (this.part === "card" && ui.back?.slot === this.slot) ui.back.closed = true;
    const copies = Object.values(this.pictures).flatMap((byName) => Object.values(byName)).filter(Boolean);
    this.pictures = {};
    this.pictureProblems = {};
    this.pictureBoxes = {};
    await Promise.all(copies.map((copy) => unlink(`${appHome()}/${copy}`).catch(() => {})));
  }

  /** Copies each picture the card shows from beside it, on its machine, to where `image()` reads. */
  async loadPictures(ask, body, cx) {
    const key = askKey(ask);
    const folder = cardPath(ask).replace(/[^/]*$/, "");
    for (const { name } of cardParts(body).filter((part) => part.name && !part.why)) {
      const copy = `${PICTURES}/${`${ask.machine ?? "here"}-${ask.id}-${ask.revision}-${name}`.replace(/[^A-Za-z0-9._-]/g, "_")}`;
      let path = "";
      let why = "the file cannot be read";
      try {
        // `-i` reads a file on macOS, and GNU base64 ignores it.
        const read = await exec("base64", ["-i", folder + name], { on: ask.machine, timeout: 20_000 });
        if (read.code === 0) {
          const binary = atob(read.stdout.replace(/\s+/g, ""));
          why = figureProblem(name, binary);
          if (!why) {
            why = "the copy cannot be written";
            await mkdir(`${appHome()}/${PICTURES}`, { recursive: true });
            await writeFile(`${appHome()}/${copy}`, Uint8Array.from(binary, (c) => c.charCodeAt(0)));
            path = copy;
            (this.pictureBoxes[key] ??= {})[name] = figureBox(name, binary);
          }
        }
      } catch {
        // `why` says which step failed, and is drawn below.
      }
      (this.pictures[key] ??= {})[name] = path;
      (this.pictureProblems[key] ??= {})[name] = why;
      cx.notify();
    }
  }

  write(ask, cx) {
    const draft = (this.drafts[slotKey(ask)] ??= this.textBox(draftId(ask), "Your answer", 4, ask.revision));
    sync(draft);
    draft.input.focus();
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
    if (this.part === "card") return this.large(cx);
    const v = view();
    return this.part === "panel" ? this.panel(v, cx) : this.chip(v);
  }

  chip(v) {
    const t = theme();
    this.autoCloses = layoutOptions()?.attention_auto_close !== false;
    // Drawn again on every change to what is listed, Herdr's own agents and terminals included.
    if (!checking()) this.closeWhenDone();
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

  button(id, label, onClick, { primary = false, disabled = false, tooltip, handle, onPress } = {}) {
    const t = theme();
    return div()
      .id(id)
      .flex_none()
      .px(8)
      .py(3)
      .rounded(5)
      .text_size(12)
      .border(1)
      .border_color(primary && !disabled ? t.accent : t.border)
      .text_color(disabled ? t.dim : t.foreground)
      // Off must look off at a glance: dimmer text alone read as a button that would send.
      .when(disabled, (el) => el.border_dashed().opacity(0.5).cursor_not_allowed())
      .when(Boolean(tooltip), (el) => el.tooltip(tooltip))
      .when(!disabled, (el) => el.cursor_pointer().hover((s) => s.bg(t.hover)))
      .when(Boolean(handle), (el) => el.track_focus(handle).tab_stop(true).focus((s) => s.border_color(t.accent).bg(t.selected)))
      .when(Boolean(onPress), (el) => el.on_mouse_down("left", onPress))
      .on_click((_e, cx) => {
        cx.stop_propagation();
        if (!disabled) onClick(cx);
      })
      .child(label);
  }

  heading(title, count) {
    const t = theme();
    return h_flex().px(10).pt(10).pb(2).gap(6).text_size(11).font_semibold().text_color(t.muted)
      .child(div().child(title.toUpperCase()))
      .child(div().text_color(t.dim).child(String(count)));
  }

  /**
   * A click that acts on an ask. An ask that closed or changed since it was drawn gets nothing.
   * The bell runs the command: closing a dialog cancels its tasks, and the bell is never closed.
   */
  act(ask, command, cx, snapshot = null) {
    const key = askKey(ask);
    // Kept by ask, not revision: the refusal of a revised ask must show on its new row.
    const slot = slotKey(ask);
    if (sending() || (ui.held.has(slot) && !ui.held.get(slot).refused)) return;
    ui.held.delete(slot);
    const current = waitingAsk(slot);
    // A machine that cannot be read lists nothing, which says nothing about the ask.
    if (!current && carriesWords(command) && unreadable(ask.machine)) {
      hold({ ask, command, snapshot }, false);
      this.confirming = null;
      delete ui.failures[slot];
      publish();
      cx.notify();
      return;
    }
    if (!current || askKey(current) !== key) {
      ui.failures[slot] = "This ask closed or changed; nothing was sent.";
      cx.notify();
      return;
    }
    const mine = (ui.busy = { key, at: Date.now() });
    this.confirming = null;
    delete ui.failures[slot];
    // The dialog closes once akagent accepted what was sent from it.
    const done = this.part === "card" ? () => this.gone || closeOverlay(this.overlay) : null;
    ui.jobs.push({ ask, command, mine, done, snapshot, sent: written(ask) });
    publish();
    store.wake?.();
    cx.notify();
  }

  runJobs(cx) {
    while (ui.jobs.length) {
      const { ask, command, mine, done: accepted, snapshot, sent } = ui.jobs[0];
      const slot = slotKey(ask);
      cx.spawn(async () => {
        try {
          const job = { ask, command, snapshot, sent };
          // The card as drawn is compared before a first try; akagent checks the revision itself.
          const result = await deliver(job, false, () => {
            if (!snapshot) return true;
            const current = waitingAsk(slot);
            if (!current) return unreadable(ask.machine);
            return askKey(current) === mine.key && cardPath(current) === snapshot.path &&
              (snapshot.detail === undefined || current.detail === snapshot.detail);
          });
          if (result.sent) {
            accept(ask, sent);
            delete ui.picks[mine.key];
            if (ui.busy === mine) ui.busy = null;
            accepted?.();
          } else if (result.unreached && carriesWords(command)) {
            hold(job, result.started);
          } else {
            // A refused answer keeps its pick and text for another try.
            ui.failures[slot] = result.refused ?? errorText({ code: -1, stderr: "The machine did not answer" });
          }
          // The buttons come back now: a slow read must not look like a send.
          if (ui.busy === mine) ui.busy = null;
          publish();
          // An answer that went through shows that a start works, so do not wait to re-read.
          await poll(ask.machine, { changed: true, force: Boolean(result.sent) });
        } finally {
          // Whatever went wrong, the buttons must come back.
          if (ui.busy === mine) ui.busy = null;
          publish();
        }
      });
      // Taken off only once started: a closed copy's `spawn` throws, and another copy runs the job.
      ui.jobs.shift();
    }
  }

  /** Sends what is held once its machine is connected, waiting longer after each try. */
  retryHeld(cx) {
    for (const [slot, held] of ui.held) {
      if (held.refused || Date.now() < held.next || Date.now() - held.flying < BUSY_MS || !isConnected(held.ask.machine)) continue;
      cx.spawn(async () => {
        held.flying = Date.now();
        try {
          const result = await deliver(held, held.tried);
          // Stopped or replaced while it ran.
          if (ui.held.get(slot) !== held) {
            if (result.sent) notify({ title: held.ask.title, body: "Your answer had already arrived", level: "warning" });
            return;
          }
          if (result.sent) {
            accept(held.ask, held.sent);
            notify({ title: held.ask.title, body: `Your held answer was sent${held.ask.machine ? ` to ${held.ask.machine}` : ""}`, level: "info" });
            publish();
            await poll(held.ask.machine, { changed: true, force: true });
          } else if (result.unreached) {
            held.tried ||= result.started;
            held.wait = Math.min(held.wait * 2, MAX_RETRY_MS);
            held.next = Date.now() + held.wait;
          } else {
            held.refused = result.refused;
            notify({ title: held.ask.title, body: heldText(held), level: "warning" });
            publish();
          }
        } finally {
          held.flying = 0;
        }
      });
    }
  }

  stopHeld(held, cx) {
    if (ui.held.get(slotKey(held.ask)) !== held) return;
    ui.held.delete(slotKey(held.ask));
    publish();
    cx.notify();
  }

  /** What is held for one ask, for where its row or card is gone. */
  heldBlock(held, id) {
    const t = theme();
    return v_flex().mx(8).my(4).p(8).gap(5).rounded(7).border(1).border_color(t.blocked).text_size(12)
      .child(div().font_semibold().text_color(t.foreground).child(held.ask.title))
      .child(div().text_color(t.blocked).child(heldText(held)))
      .child(div().text_color(t.dim).child(`Your answer: ${answerWords(held.ask, held.command)}`))
      .child(h_flex().gap(6).child(this.button(id, held.refused ? "Close notice" : "Stop sending", (cx) => this.stopHeld(held, cx))));
  }

  loadCard(ask, cx) {
    const key = askKey(ask);
    this.cards[key] = "Loading…";
    cx.spawn(async (cx) => {
      let text = null;
      try {
        text = await readTextFile(cardPath(ask), { on: ask.machine });
      } catch (error) {
        ui.failures[slotKey(ask)] = String(error?.message ?? error);
      }
      if (text === null) this.cards[key] = UNREADABLE;
      else {
        this.cards[key] = ui.cards[key] = cardBody(text);
        this.readCards.add(key);
        ui.opened.add(key);
        cx.spawn(async (cx) => this.loadPictures(ask, cardBody(text), cx));
      }
      // The panel says which cards were not opened, so it has to draw again too.
      publish();
      cx.notify();
    });
    cx.notify();
  }

  /** The ask in a large dialog, like a vim peek: a click outside or Esc closes it. */
  openLarge(ask) {
    openOverlay({ kind: "dialog", ...dialogSize(ask, ui.cards[askKey(ask)], ui.screen), mod: "operator-attention", props: { part: "card", slot: slotKey(ask) } });
  }

  /**
   * Makes a whole ask open large on a click. What acts on a click keeps it to itself, and a press that
   * moved is a text selection or a drag, not a click.
   */
  clickable(el, ask) {
    const key = slotKey(ask);
    const moved = (e) => Math.hypot(e.position.x - this.press.at.x, e.position.y - this.press.at.y) > DRAG_PX;
    return el.id(`row-${key}`).cursor_pointer()
      .on_mouse_down("left", (e) => { this.press = { key, at: e.position, dragged: false }; })
      .on_mouse_move((e) => {
        if (e.pressed_button === "left" && this.press?.key === key && moved(e)) this.press.dragged = true;
      })
      .on_click(() => {
        const press = this.press;
        this.press = null;
        if (press?.key === key && !press.dragged) this.openLarge(ask);
      });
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
      this.openDialog(address, `akagent task inspect ${row.task_id}${await onMachine(row.machine)}`);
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
      this.openDialog(address, `Operator inbox${await onMachine(machine)}`);
    });
  }

  goButton(id, terminal, pane) {
    return this.button(id, "Go to agent", () => (pane ? run("pane.focus", { pane }) : run("agent.focus", { terminal })));
  }

  /** Plain words that can be selected: a `div`'s text cannot. */
  words(id, text) {
    return TextView.markdown(id, literal(text)).selectable(true);
  }

  /** The card body with its pictures where the Markdown names them, and each comment under its block. */
  cardView(ask, card, color, placed = []) {
    const t = theme();
    const key = askKey(ask);
    const pictures = this.pictures[key] ?? {};
    const owner = this.quoteSource(ask) && this.readCards.has(key) ? ask : null;
    return v_flex().gap(8).children(cardParts(card).map((part, i) => {
      const own = placed.filter((entry) => entry.where?.part === i);
      if (part.text !== undefined) {
        const pieces = segments(part.text, own, (entry) => entry.where.at ?? part.text.length);
        return v_flex().gap(8).children(pieces.flatMap((piece) => {
          const id = `card-body-${key}-${i}${piece.start ? `-${piece.start}` : ""}`;
          const text = this.cardText(piece.text, id, owner, false, { part: i, start: piece.start }).text_color(color);
          return [isWide(piece.text) ? text : text.max_w(TEXT_WIDTH), ...piece.entries.map((entry) => this.commentBox(ask, entry))];
        }));
      }
      return v_flex().gap(4).child(this.figure(ask, part, pictures, `card-picture-${i}`, t))
        .children(own.map((entry) => this.commentBox(ask, entry)));
    }));
  }

  /** One picture and its caption, or why it is not shown. */
  figure(ask, part, pictures, id, t) {
    const key = askKey(ask);
    const path = pictures[part.name];
    const why = part.why ?? (path === "" ? this.pictureProblems[key]?.[part.name] : null);
    return v_flex().gap(4)
      .when(Boolean(path), (el) => el.child(this.picture(path, this.pictureBoxes[key]?.[part.name])))
      .child(div().text_color(t.dim).child(this.words(id,
        why ? `Picture not shown: ${part.name} (${why}). ${part.alt}` : path ? part.alt : `Loading ${part.name}…`)));
  }

  /** The detail, cut under each line that has a comment. */
  detailView(ask, quotable, placed) {
    const key = askKey(ask);
    const own = placed.filter((entry) => entry.where?.part === "detail");
    if (!quotable) return this.words("card-detail", ask.detail);
    const lines = ask.detail.split(/\r\n?|\n/);
    const line = (entry) => Math.min(entry.where.at ?? lines.length - 1, lines.length - 1);
    const cuts = [...new Set([...own.map(line), lines.length - 1])].sort((a, b) => a - b);
    let from = 0;
    return v_flex().gap(4).children(cuts.flatMap((cut) => {
      const chunk = lines.slice(from, cut + 1);
      // `literal` drops leading blank lines, so the first line drawn is counted past them.
      const start = from + Math.max(0, chunk.findIndex((text) => text.trim()));
      from = cut + 1;
      const id = `card-detail-${key}${start ? `-${start}` : ""}`;
      return [
        ...(chunk.some((text) => text.trim()) ? [this.cardText(literal(chunk.join("\n")), id, ask, true, { part: "detail", start })] : []),
        ...own.filter((entry) => line(entry) === cut).map((entry) => this.commentBox(ask, entry)),
      ];
    }));
  }

  /** A figure no wider than the text, at its own size or smaller. */
  picture(path, box) {
    const el = image(path).max_w_full();
    return box ? el.w(box[0]).h(box[1]) : el.max_h(FIGURE_BOX.height);
  }

  /** Keep native selection and Markdown copy; comments quote the words actually displayed. */
  cardText(card, id, ask, plain = false, where = { part: 0, start: 0 }) {
    const source = this.quoteSource(ask);
    const body = TextView.markdown(id, card).selectable(true).on_selection_change((selection, cx) => {
      // Native selection governs copy. A press or focus move can clear it before Comment's click.
      // Keep the pending quote separate, visible, and attached to the exact source we drew.
      if (selection) {
        this.selected = { ...selection, card, id };
        const quote = selection.text.trim();
        // The last selected character says which block, or which line of the detail, it is about.
        const end = Number.isInteger(selection.range?.end) ? Math.max(0, selection.range.end - 1) : null;
        const at = end === null ? null : where.start + (plain ? (card.slice(0, end).match(/\\\n/g)?.length ?? 0) : end);
        this.pendingQuote = source && quote ? { ...source, id, range: selection.range, quote, where: { part: where.part, at },
          ...(plain ? { detail: ask.detail } : {}) } : null;
      } else if (this.selected?.id === id) this.selected = null;
      if (selection && !copyBound) {
        copyBound = true;
        cx.bind_keys(COPY_KEYS.map((keystroke) => ({ keystroke, action: COPY_ACTION, context: `${COPY_CONTEXT} > TextView` })));
      }
      if (selection && ask && !commentBound) {
        commentBound = true;
        cx.bind_keys(COMMENT_KEYS.map((keystroke) => ({ keystroke, action: COMMENT_ACTION, context: `${COPY_CONTEXT} > TextView` })));
      }
      cx.notify();
    });
    // If the host reports Markdown offsets, keep a visible mark after the native selection clears.
    const pending = this.pendingQuote, range = pending?.range;
    if (this.selected?.id !== id && pending?.id === id && this.quotedThisCard(ask, pending) &&
        Number.isInteger(range?.start) && Number.isInteger(range?.end) &&
        range.start >= 0 && range.start < range.end && range.end <= card.length) {
      body.highlight_range?.(range.start, range.end, theme().selected);
    }
    return div().key_context(COPY_CONTEXT)
      .on_action(COPY_ACTION, (_event, cx) => {
        if (this.selected?.id !== id) return;
        const { card, range, text } = this.selected;
        cx.write_to_clipboard((!plain && range && markdownSlice(card, range.start, range.end)) || text);
      })
      .when(Boolean(ask), (el) => el.on_action(COMMENT_ACTION, (_event, cx) => {
        if (this.selected?.id !== id || this.pendingQuote?.id !== id) return;
        this.queueComment(ask, this.pendingQuote, cx);
      })).child(body);
  }

  quoteSource(ask) {
    if (!ask || !commentable(ask)) return null;
    const key = askKey(ask), path = cardPath(ask);
    if (path && !this.readCards.has(key)) return null;
    return { key, path, body: path ? this.cards[key] : null };
  }

  quotedThisCard(ask, entry) {
    const source = this.quoteSource(ask);
    return source && entry && entry.key === source.key && entry.path === source.path && entry.body === source.body &&
      (entry.detail === undefined || entry.detail === ask.detail);
  }

  syncCommentBoxes(ask, cx) {
    const entries = comments.get(this.slot) ?? [];
    let changed = false;
    for (const [entry, box] of this.commentBoxes) {
      if (entries.includes(entry)) continue;
      box.input?.release();
      box.remove.release();
      this.commentBoxes.delete(entry);
      changed = true;
    }
    for (const entry of entries) {
      let box = this.commentBoxes.get(entry);
      if (!box) {
        box = { remove: cx.focus_handle(), input: null, focused: false };
        this.commentBoxes.set(entry, box);
        changed = true;
      }
      const current = this.quotedThisCard(ask, entry);
      if (!current && box.input) {
        box.input.release();
        box.input = null;
        box.focused = false;
        changed = true;
      }
      if (!current) continue;
      if (box.input) {
        if (box.input.value() !== entry.text) {
          box.input.set_value(entry.text);
          changed = true;
        }
        continue;
      }
      box.input = TextareaState.new({ value: entry.text, placeholder: "Your comment", rows: 2 });
      box.input.on("change", (_e, cx) => {
        const current = waitingAsk(this.slot);
        if (!sending() && this.quotedThisCard(current, entry) && commentsAt(ask).includes(entry)) {
          const words = box.input.value();
          if (entry.text === words) return;
          entry.text = words;
          cx.notify();
        }
      });
      box.input.on("focus", () => { box.focused = true; });
      box.input.on("blur", () => { box.focused = false; });
      changed = true;
    }
    return changed;
  }

  commentGate(ask, pending) {
    if (sending()) return "Wait for the answer to finish sending";
    if (!this.quotedThisCard(ask, pending)) return "Select text in the card body or detail";
    // A new comment needs room for at least one byte of text.
    const current = currentComments(ask).filter((entry) => this.quotedThisCard(ask, entry));
    const blocked = noteBlock(ask, textOf(noteId(ask)), ask.revision,
      [...current, { quote: pending.quote, text: "" }].map((entry) => ({ ...entry, text: entry.text || "x" })));
    return blocked ? `No room for this comment. ${blocked.text}` : null;
  }

  addComment(ask, { key, path, body, detail, quote, where }, cx) {
    const entry = { key, path, body, detail, quote: quote.trim(), where, id: (ui.commentSequence = (ui.commentSequence ?? 0) + 1), text: "" };
    comments.set(this.slot, [...commentsAt(ask), entry]);
    this.pendingQuote = null;
    this.syncCommentBoxes(ask, cx);
    this.commentBoxes.get(entry).input.focus();
    publish();
    cx.notify();
  }

  queueComment(ask, pending, cx) {
    const current = waitingAsk(this.slot);
    if (!current || askKey(ask) !== askKey(current) || pending !== this.pendingQuote || this.commentGate(current, pending)) return;
    this.addComment(current, pending, cx);
  }

  removeComment(entry, cx) {
    if (sending()) return;
    const rest = (comments.get(this.slot) ?? []).filter((comment) => comment !== entry);
    if (rest.length) comments.set(this.slot, rest);
    else comments.delete(this.slot);
    this.addCommentFocus.focus();
    this.syncCommentBoxes(waitingAsk(this.slot), cx);
    publish();
    cx.notify();
  }

  /** What can be picked for a comment: lines of the detail, blocks of the card, pictures, else the title. */
  pointsOf(ask, card) {
    const points = [];
    if (showsDetail(ask, card)) {
      ask.detail.split(/\r\n?|\n/).forEach((line, at) => {
        if (line.trim()) points.push({ where: { part: "detail", at }, quote: line.trim(), markdown: literal(line), detail: ask.detail });
      });
    }
    if (this.readCards.has(askKey(ask)) && card !== undefined) {
      cardParts(card).forEach((part, i) => {
        if (part.text === undefined) points.push({ where: { part: i }, quote: `Picture: ${part.alt || part.name}`, picture: part });
        else {
          for (const block of blocks(part.text)) {
            for (const point of block.points) points.push({ where: { part: i, at: block.start }, quote: point.quote, markdown: point.source });
          }
        }
      });
    }
    const quotable = points.filter((point) => point.quote.trim());
    return quotable.length ? quotable : [{ where: { part: "title" }, quote: ask.title, markdown: literal(ask.title) }];
  }

  startPicking(ask, card, cx) {
    const points = this.pointsOf(ask, card);
    this.picking = { key: askKey(ask), points, handles: points.map(() => cx.focus_handle()), refused: null };
    this.pendingQuote = null;
    this.focusPoint(0);
    cx.notify();
  }

  focusPoint(i) {
    this.picking.handles[i].focus();
    // The first child of the list is its instruction.
    this.cardScroll.scroll_to_item(i + 1);
  }

  stopPicking() {
    for (const handle of this.picking?.handles ?? []) handle.release();
    this.picking = null;
    this.pickFocus.focus();
  }

  pick(point, cx) {
    const ask = waitingAsk(this.slot);
    if (!ask || !this.picking || askKey(ask) !== this.picking.key) return;
    const source = this.quoteSource(ask);
    if (!source) return;
    const pending = { ...source, quote: point.quote, where: point.where, ...(point.detail === undefined ? {} : { detail: point.detail }) };
    const refused = this.commentGate(ask, pending);
    if (refused) {
      this.picking.refused = refused;
      cx.notify();
      return;
    }
    this.stopPicking();
    this.addComment(ask, pending, cx);
  }

  /** The list to pick a comment's passage from, by click or by arrows and Enter. */
  pickList(ask) {
    const t = theme();
    const { points, handles, refused } = this.picking;
    const pictures = this.pictures[askKey(ask)] ?? {};
    const move = (i) => this.focusPoint((i + points.length) % points.length);
    return v_flex().id("card-scroll").flex_1().min_h(0).overflow_y_scrollbar().track_scroll(this.cardScroll).p(12).gap(4).text_size(13)
      .child(div().text_color(refused ? t.blocked : t.dim).child(refused ?? "Pick what to comment on: click it, or use the arrows and Enter."))
      .children(points.map((point, i) => div().id(`pick-${i}`).p(4).rounded(5).border(1).border_color(t.border).max_w(TEXT_WIDTH)
        .text_color(t.foreground).cursor_pointer().hover((s) => s.bg(t.hover))
        .track_focus(handles[i]).tab_stop(true).focus((s) => s.border_color(t.accent).bg(t.selected))
        .on_click((_e, cx) => this.pick(point, cx))
        .on_key_down((e, cx) => {
          if (e.key === "enter" || e.key === "space") this.pick(point, cx);
          else if (e.key === "down") move(i + 1);
          else if (e.key === "up") move(i - 1);
          else if (e.key === "tab") move(i + (e.modifiers?.shift ? -1 : 1));
          else return;
          cx.stop_propagation();
          cx.notify();
        })
        .child(point.picture ? this.figure(ask, point.picture, pictures, `pick-picture-${i}`, t)
          : TextView.markdown(`pick-${this.picking.key}-${i}`, point.markdown).on_link_click((_url, cx) => this.pick(point, cx)))));
  }

  /** One comment: its passage and the words, which can be edited and removed. */
  commentBox(ask, entry) {
    const t = theme(), busy = Boolean(sending());
    const id = `card-comment-${entry.id}`, box = this.commentBoxes.get(entry), current = this.quotedThisCard(ask, entry);
    const number = (comments.get(this.slot) ?? []).indexOf(entry) + 1;
    const unchecked = ask && entry.key === askKey(ask) && !this.quoteSource(ask);
    return v_flex().gap(4).p(6).rounded(5).border(1).border_color(current ? t.accent : t.border).max_w(TEXT_WIDTH).text_color(t.foreground)
      .child(h_flex().gap(6).items_center()
        .child(div().flex_1().text_color(current ? t.dim : t.blocked)
          .child(`Comment ${number}` + (current ? "" : unchecked ? " · card not checked, not sent" : " · earlier card, not sent")))
        .child(this.commentButton(`${id}-remove`, "Remove", (cx) => this.removeComment(entry, cx), box?.remove,
          busy ? "Sending…" : null, `Remove comment ${number}`)))
      .child(div().pl(6).border_l(2).border_color(t.border).child(this.words(`${id}-quote`, entry.quote)))
      .child(current && box?.input && !busy
        ? div().w_full().p(4).rounded(5).border(1).border_color(t.input).child(Textarea.new(box.input).accessibility_label(`Your comment ${number}`))
        : this.words(`${id}-text`, entry.text));
  }

  commentButton(id, label, act, handle, hint, description = label) {
    return this.button(id, label, act, { handle, disabled: Boolean(hint), tooltip: hint })
      .role("button").accessibility_label(description)
      .on_key_down((e, cx) => {
        if (!handle?.is_focused() || !["enter", "space"].includes(e.key)) return;
        cx.stop_propagation();
        if (!hint) act(cx);
      });
  }

  /** Comments that are not drawn by their passage, and how many are. */
  commentFields(ask) {
    const entries = comments.get(this.slot) ?? [];
    const apart = entries.filter((entry) => !ask || !this.quotedThisCard(ask, entry));
    const placed = entries.length - apart.length;
    const t = theme();
    return [
      ...(placed ? [div().text_color(t.dim).child(`${placed} comment${placed === 1 ? "" : "s"} on the card above, sent with what you send`)] : []),
      ...(apart.length ? [div().font_semibold().child("Quoted comments"), ...apart.map((entry) => this.commentBox(ask, entry))] : []),
    ];
  }

  /** What answering an ask takes: its choices, text boxes and buttons. `prefix` keeps ids apart. */
  answerParts(ask, cx, prefix) {
    const t = theme();
    const key = askKey(ask);
    const id = `${prefix}-${ask.machine ?? "here"}-${ask.id}`;
    const kind = answerKind(ask);
    const draft = this.drafts[slotKey(ask)];
    const picked = ui.picks[key] ?? (kind === "many" ? [] : undefined);
    const value = kind === "text" ? textOf(draftId(ask)) : picked;
    const chosen = (k) => (kind === "many" ? picked.includes(k) : picked === k);
    const { min, max } = kind === "many" ? bounds(ask) : {};
    const busy = sending();
    const failure = ui.failures[slotKey(ask)];
    const note = this.notes[slotKey(ask)];
    if (note) note.drawn = ask.revision;
    if (draft) draft.drawn = ask.revision;
    const notice = isNotice(ask);
    const allowedNote = commentable(ask);
    // The panel has not drawn the file, so it sends no comments. It still
    // knows to hold Send until the operator opens any draft for this revision.
    const queued = () => currentComments(ask).filter((entry) => prefix !== "card" || this.quotedThisCard(ask, entry));
    const unchecked = () => prefix === "card" && !this.quoteSource(ask) && currentComments(ask).length;
    const typed = () => (allowedNote ? textOf(noteId(ask)) : "");
    const check = () => {
      const answer = textOf(draftId(ask));
      if (kind === "text" && answer.trim() && ui.texts[draftId(ask)].revision !== ask.revision) {
        return { kind: "stale", id: draftId(ask), text: "You typed this answer for an earlier version of this ask. Read it again, then edit or keep it." };
      }
      return checkWords();
    };
    const checkWords = () => {
      if (!allowedNote) return null;
      const kept = queued();
      if (unshown()) return { text: "Open this card to review and send its quoted comments." };
      if (unchecked()) return { text: "Read the card to check the queued quotes. If it cannot be read, remove the quotes to send without them." };
      const problem = noteBlock(ask, typed(), ui.texts[noteId(ask)]?.revision ?? ask.revision, kept);
      return problem && { ...problem, id: noteId(ask) };
    };
    // Comments of any version of the card, which a panel row does not draw.
    const unshown = () => prefix !== "card" && commentsAt(ask).length > 0;
    const blocked = check();
    const held = ui.held.get(slotKey(ask));
    const waits = Boolean(held && !held.refused);
    const worded = () => noteText(typed()) !== "" || queued().length > 0 || unshown();
    const heldHint = "Held: it is sent when the machine is back";
    // A notice with nothing written is only marked read, which is always possible.
    const hint = waits ? heldHint
      : notice ? (busy ? "Sending…" : worded() || unchecked() ? blocked?.text : undefined)
        : sendHint(ask, value, { sending: Boolean(busy), blocked, note: typed(), comments: queued() });
    // Dismissing takes what was written along, so the same things can hold it back.
    const dismissHint = (worded() || unchecked() ? checkWords()?.text : null) ?? null;
    /** What a send with comments was drawn from, to check again before it goes. */
    const drawn = (kept) => {
      const detail = kept.find((entry) => entry.detail !== undefined)?.detail;
      return kept.length ? { ...this.quoteSource(ask), detail } : null;
    };
    const box = (name, state) => div().id(`${id}-${name}`).w_full().p(4).rounded(5).border(1).border_color(t.input)
      .text_color(t.foreground).on_click((_e, cx) => cx.stop_propagation()).child(Textarea.new(state.input));
    const fields = [
      kind === "many" && div().text_color(t.dim).child(`${min === max ? `Pick ${min}` : `Pick ${min} to ${max}`} · ${picked.length} picked`),
      (kind === "one" || kind === "many") && v_flex().gap(3).children(ask.choices.map((c) =>
        h_flex().id(`${id}-${c.key}`).px(8).py(4).gap(6).rounded(5).cursor_pointer().border(1)
          .border_color(chosen(c.key) ? t.accent : t.border)
          .when(chosen(c.key), (row) => row.bg(t.selected))
          .hover((s) => s.bg(t.hover))
          .on_click((_e, cx) => {
            cx.stop_propagation();
            // A second click takes a single pick back, so a note can go alone.
            ui.picks[key] = kind === "many" ? toggle(ask, picked, c.key) : picked === c.key ? undefined : c.key;
            publish();
            cx.notify();
          })
          .child(div().flex_none().text_color(t.dim).child(kind === "many" ? (chosen(c.key) ? "☑" : "☐") : c.key))
          .child(div().flex_1().min_w(0).text_color(t.foreground).child(c.label))
          .when(ask.recommended.includes(c.key), (row) => row.child(div().flex_none().text_color(t.accent).child("recommended"))))),
      draft && box("draft", draft),
      note && !notice && div().text_color(t.dim).child(kind === "text" ? "Note (optional; can be sent without an answer)" : "Note (optional with a pick; sends alone without one)"),
      note && box("note", note),
      ...(prefix === "card" ? this.commentFields(ask) : []),
      blocked && div().text_color(t.blocked).child(blocked.text),
      failure && div().text_color(t.blocked).child(failure),
      held && div().text_color(t.blocked).child(heldText(held)),
      held && div().text_color(t.dim).child(`Your answer: ${answerWords(held.ask, held.command)}`),
    ].filter(Boolean);
    const buttons = [
      held && this.button(`${id}-stop`, waits ? "Stop sending" : "Close notice", (cx) => this.stopHeld(held, cx),
        { tooltip: waits ? "An answer that already arrived is not taken back" : undefined }),
      kind === "text" && !draft && this.button(`${id}-write`, "Write answer", (cx) => this.write(ask, cx), { primary: true }),
      notice && this.button(`${id}-read`, busy === key ? "Sending…" : worded() ? "Send and mark read" : "Mark read",
        (cx) => {
          if (note) commit(note);
          if (!worded() && !unchecked()) return this.act(ask, readCommand(ask), cx);
          if (check()) return cx.notify();
          const kept = queued();
          this.act(ask, answerCommand(ask, undefined, typed(), kept), cx, drawn(kept));
        },
        { disabled: Boolean(hint), tooltip: hint, handle: prefix === "card" ? this.sendFocus : undefined }),
      !notice && (kind === "one" || kind === "many" || note) && this.button(`${id}-send`, busy === key ? "Sending…" : "Send",
        // Read the boxes at the click: they may have changed since this was drawn.
        (cx) => {
          if (draft) commit(draft);
          if (note) commit(note);
          const answer = kind === "text" ? textOf(draftId(ask)) : ui.picks[key] ?? (kind === "many" ? [] : undefined);
          const kept = queued();
          if (check()) return cx.notify();
          if (ready(ask, answer, typed(), kept)) this.act(ask, answerCommand(ask, answer, typed(), kept), cx, drawn(kept));
        },
        { primary: true, disabled: Boolean(hint), tooltip: hint, handle: prefix === "card" ? this.sendFocus : undefined }),
      blocked?.kind === "stale" && this.button(`${id}-keep`, blocked.id === draftId(ask) ? "Keep answer" : "Keep note",
        (cx) => { ui.texts[blocked.id].revision = ask.revision; publish(); cx.notify(); }),
      kind === null && !notice && this.button(`${id}-inbox`, "Open inbox", (cx) => this.openInbox(ask.machine, cx), { primary: true }),
      ask.terminal && this.button(`${id}-go`, "Go to agent", () => {
        if (prefix === "card") {
          // The keyboard goes to the agent, not back to an Open.
          ui.back = null;
          closeOverlay(this.overlay);
        }
        run("agent.focus", { terminal: ask.terminal });
      }),
      !notice && this.button(`${id}-dismiss`,
        `${this.confirming === key ? "Confirm dismiss" : "Dismiss"}${worded() ? " with note" : ""}`, (cx) => {
          if (note) commit(note);
          if ((worded() || unchecked()) && checkWords()) return cx.notify();
          if (this.confirming !== key) {
            this.confirming = key;
            cx.notify();
          } else {
            const kept = queued();
            this.act(ask, dismissCommand(ask, typed(), kept), cx, drawn(kept));
          }
        }, { disabled: Boolean(busy || waits || dismissHint), tooltip: dismissHint ?? undefined }),
    ].filter(Boolean);
    return { fields, buttons };
  }

  about(ask) {
    const age = ask.createdAt === null ? "" : ageText(Date.now() - ask.createdAt);
    const who = [ask.fromName, ask.machine ?? "this computer", age].filter(Boolean).join(" · ");
    return who + (ask.blocking ? " · blocking" : "") + (ask.changed ? ` · changed: ${ask.changed}` : "");
  }

  askRow(ask, cx) {
    const t = theme();
    const id = `ask-${ask.machine ?? "here"}-${ask.id}`;
    const fallback = defaultText(ask);
    const { fields, buttons } = this.answerParts(ask, cx, "ask");
    return this.clickable(v_flex(), ask).mx(8).my(4).p(8).gap(5).rounded(7).border(1).border_color(ask.blocking ? t.blocked : t.border).text_size(12)
      .when(isAction(ask), (el) => el.child(div().text_size(11).font_semibold().text_color(t.accent).child("Action for you")))
      .child(div().font_semibold().text_size(13).text_color(t.foreground).child(ask.title))
      .child(div().text_color(t.dim).child(this.about(ask)))
      .when(Boolean(ask.detail), (el) => el.child(div().text_color(t.muted).child(ask.detail)))
      .when(Boolean(fallback), (el) => el.child(div().text_color(t.dim).child(fallback)))
      .when(cardPath(ask) !== null && !ui.opened.has(askKey(ask)), (el) => el.child(div().text_color(t.dim).child("Card not opened yet")))
      .children(fields)
      .child(h_flex().gap(6).flex_wrap()
        .children(buttons)
        .child(this.openButton(`${id}-open`, ask)));
  }

  /** `part: "card"`: one ask, large. The card (or the detail) scrolls above the answer. */
  large(cx) {
    const t = theme();
    const ask = waitingAsk(this.slot);
    if (ask) this.last = ask;
    const shown = ask ?? this.last;
    const close = () => closeOverlay(this.overlay);
    // The app binds Esc to this action for the whole dialog, text boxes included.
    const page = v_flex().size_full().bg(t.surface)
      .on_action("overlay.close", (_e, cx) => {
        if (this.picking) {
          this.stopPicking();
          cx.notify();
        } else if (this.leaveBox()) cx.notify();
        else close();
      })
      .child(h_flex().flex_none().px(12).py(6).gap(8).items_center().border_b(1).border_color(t.border).text_size(12)
        .child(div().flex_1().min_w(0).font_semibold().text_size(14).text_color(t.foreground).child(this.words("card-title", shown?.title ?? "Ask")))
        .child(div().flex_none().text_color(t.dim).child("click outside or Esc to close"))
        .child(this.button("card-close", "Close", close)));
    if (!ask) {
      // Missing is not the same as closed: a machine that cannot be read lists nothing.
      const key = this.slot.slice(0, this.slot.indexOf("/"));
      const source = store.sources.get(key);
      const why = sending()?.startsWith(`${this.slot}@`) ? "Sending…"
        : !isConnected(key || null) || source?.error ? "This machine cannot be read right now, so whether the ask still waits is unknown."
        : !source?.polled ? "Checking…"
        : "This ask is no longer waiting. Nothing more can be sent from here.";
      const unsent = [["note", textOf(`note:${this.slot}`)], ["answer", textOf(`draft:${this.slot}`)]];
      return page.child(v_flex().p(12).gap(8).text_size(13).text_color(t.muted)
        .child(div().child(why))
        .children(ui.held.has(this.slot) ? [this.heldBlock(ui.held.get(this.slot), "card-held")] : [])
        .children(unsent.filter(([, words]) => words).map(([kind, words]) =>
          div().text_color(t.dim).child(this.words(`card-unsent-${kind}`, `Your unsent ${kind}: ${words}`))))
        .children(this.commentFields(null)));
    }
    const card = cardPath(ask) === null ? undefined : this.cards[askKey(ask)] ?? "Loading…";
    const fallback = defaultText(ask);
    const { fields, buttons } = this.answerParts(ask, cx, "card");
    const canQuote = Boolean(this.quoteSource(ask));
    const placed = (comments.get(this.slot) ?? []).filter((entry) => this.quotedThisCard(ask, entry));
    const picking = canQuote && this.picking?.key === askKey(ask);
    const pending = this.quotedThisCard(ask, this.pendingQuote) ? this.pendingQuote : null;
    const quoteHint = canQuote ? this.commentGate(ask, pending) : null;
    const quoteKeys = pending && this.selected?.id !== pending.id ? "Focus Comment and press Enter" : "Ctrl/Cmd+Alt+M · sent with your answer";
    return page
      .child(picking ? this.pickList(ask) : div().id("card-scroll").flex_1().min_h(0).overflow_y_scrollbar().child(v_flex().p(12).gap(8).text_size(13)
        .when(isAction(ask), (el) => el.child(div().font_semibold().text_color(t.accent).child("Action for you")))
        .child(div().max_w(TEXT_WIDTH).text_color(t.dim).child(this.words("card-about", this.about(ask))))
        .children(placed.filter((entry) => entry.where?.part === "title").map((entry) => this.commentBox(ask, entry)))
        .when(showsDetail(ask, card), (el) => el.child(div().max_w(TEXT_WIDTH).text_color(t.muted).child(this.detailView(ask, canQuote, placed))))
        .when(card !== undefined, (el) => el.child(this.cardView(ask, card, t.foreground, placed)))))
      .when(canQuote, (el) => el.child(v_flex().flex_none().px(12).py(4).gap(4).border_t(1).border_color(t.border)
        .child(h_flex().gap(8).items_center().flex_wrap()
          .child(this.commentButton("card-pick", picking ? "Back to the card" : "Comment on a block", (cx) => {
            if (this.picking) this.stopPicking();
            else this.startPicking(ask, card, cx);
            cx.notify();
          }, this.pickFocus, sending() ? "Sending…" : null))
          .when(!picking, (el) => el.child(this.commentButton("card-add-comment", "Comment on selection", (cx) => this.queueComment(ask, pending, cx), this.addCommentFocus, quoteHint)))
          .when(!picking && Boolean(pending), (el) => el.child(this.commentButton("card-clear-quote", "Clear", (cx) => {
            if (this.pendingQuote !== pending) return;
            this.pendingQuote = null;
            this.addCommentFocus.focus();
            cx.notify();
          }, this.clearQuoteFocus, null, "Clear selected quote")))
          .when(!picking && Boolean(pending), (el) => el.child(div().text_size(12).text_color(t.dim).child(quoteHint ?? quoteKeys))))
        .when(!picking && Boolean(pending), (el) => el.child(div().min_w(0).truncate().text_size(12).text_color(t.dim)
          .tooltip(pending.quote).child(`Selected quote: ${pending.quote.replace(/\s+/g, " ")}`)))))
      .child(v_flex().id("card-answer").flex_none().max_h(420).overflow_y_scroll().p(12).gap(5).border_t(1).border_color(t.border).text_size(13)
        .when(Boolean(fallback), (el) => el.child(div().text_color(t.dim).child(this.words("card-default", fallback))))
        .children(fields)
        .child(h_flex().gap(6).flex_wrap().children(buttons)));
  }

  blockedRow(a) {
    const t = theme();
    const age = a.since ? ageText(Date.now() - a.since) : "";
    return h_flex().mx(8).my(2).px(8).py(5).gap(8).items_center().rounded(7).border(1).border_color(t.border).text_size(12)
      .child(v_flex().flex_1().min_w(0).gap(1)
        .child(div().truncate().text_color(t.foreground).child(a.name))
        .child(div().truncate().text_color(t.dim).child([a.where, age].filter(Boolean).join(" · ")))
        .when(Boolean(a.message), (el) => el.child(div().text_color(t.muted).child(a.message))))
      .child(this.goButton(`blocked-${a.terminal}`, a.terminal, a.pane));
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
    const empty = listed(v) === 0;
    const sources = visibleSources();
    const waiting = sources.length === 0 || sources.some((s) => !s.polled);
    const body = v_flex().pb(12);
    // Each Open's card and its place among the body's children, for Tab and for scrolling to it.
    let item = v.problems.length;
    this.order = [];
    const place = (ask) => this.order.push({ key: slotKey(ask), item: item++ });
    body.children(v.problems.map((p) =>
      div().mx(8).mt(8).p(8).rounded(7).border(1).border_color(t.border).text_size(12).text_color(p.off ? t.muted : t.blocked)
        .child(`${p.machine ?? "This computer"}: ${p.off || p.stale ? p.text : `not reachable: ${p.text}`}`)));
    const listedAsks = new Set([...v.decisions, ...v.notes].map(slotKey));
    const apart = [...ui.held].filter(([slot]) => !listedAsks.has(slot));
    item += apart.length;
    body.children(apart.map(([slot, held]) => this.heldBlock(held, `held-${slot}`)));
    if (decisions) {
      body.child(this.heading("Decisions", decisions));
      item++;
      v.decisions.forEach(place);
      item += v.questions.length;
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
      item += 1 + v.blocked.length;
      body.children(v.blocked.map((a) => this.blockedRow(a)));
    }
    if (notes) {
      body.child(this.heading("Notes", notes));
      item++;
      v.notes.forEach(place);
      body.children(v.notes.map((ask) => {
        const key = askKey(ask);
        const { fields, buttons } = this.answerParts(ask, cx, "note");
        return this.clickable(v_flex(), ask).mx(8).my(2).px(8).py(5).gap(3).rounded(7).border(1).border_color(t.border).text_size(12)
          .child(div().text_color(t.foreground).child(ask.title))
          .child(div().text_color(t.dim).child([ask.fromName, ask.machine ?? "this computer"].join(" · ")))
          .when(Boolean(ask.detail), (el) => el.child(div().text_color(t.muted).child(ask.detail)))
          .children(fields)
          .child(h_flex().gap(6).flex_wrap()
            .children(buttons)
            .child(this.openButton(`open-${key}`, ask)));
      }));
      body.children(sources.filter((s) => s.unread).map((s) =>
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
      .on_key_down((e, cx) => this.panelKeys(e, cx))
      .child(h_flex().flex_none().h(34).px(10).gap(8).items_center().border_b(1).border_color(t.border)
        .child(div().flex_1().text_size(13).font_semibold().text_color(t.foreground).child("Needs you"))
        .child(this.button("hide-panel", "✕", () => run("layout.hide", { id: PANEL }), { tooltip: "Hide the panel" })))
      // The body itself scrolls, so a card is its direct child and the handle can reveal it.
      .child(div().flex_1().min_h(0).child(body.id("attention-scroll").size_full().overflow_y_scrollbar().track_scroll(this.scroll)));
  }
}
