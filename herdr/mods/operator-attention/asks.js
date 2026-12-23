// What the mod knows without Herdr: reading akagent's answers, ranking what needs the person,
// choosing what to alert about, and building the commands. No imports, so Node can test it.

/** Dispatched-agent variables make akagent refuse operator actions, so strip them. */
const AKAGENT = ["env", "-u", "AKAGENT_TASK_ID", "-u", "AKAGENT_EXECUTION_ID", "-u", "AGENT_INBOX_MODE", "akagent"];

export const askCommand = (...args) => [AKAGENT[0], [...AKAGENT.slice(1), ...args]];
export const listCommand = () => askCommand("operator", "list", "--format", "json");
export const threadsCommand = () => askCommand("operator", "threads", "--format", "json");
export const statusCommand = () => askCommand("operator", "status", "--format", "json");
export const stalledCommand = () => askCommand("task", "stalled", "--format", "json");
export const inboxArgv = () => [AKAGENT[0], ...AKAGENT.slice(1), "operator"];
/** `task inspect` behind a pager, so the terminal stays until the person quits it. Read-only. */
export const inspectArgv = (id) => ["sh", "-c", '"$@" 2>&1 | LESS= less', "sh", ...AKAGENT, "task", "inspect", id];

/** An unrevised ask has no revision; akagent wants 0 for it. */
const revision = (ask) => String(ask.revision ?? 0);

export const answerCommand = (ask, key) =>
  askCommand("operator", "answer", ask.id, "--choice", key, "--expected-revision", revision(ask), "--format", "json");
export const dismissCommand = (ask) =>
  askCommand("operator", "dismiss", ask.id, "--expected-revision", revision(ask), "--format", "json");
export const readCommand = (ask) =>
  askCommand("operator", "ack-fyi", "--expected-revision", `${ask.id}=${revision(ask)}`, "--format", "json");

const DURATION = { s: 1000, m: 60_000, h: 3_600_000, d: 86_400_000 };

/** When the ask was sent: `created_at` when akagent reports it, else worked back from `age`. */
function createdAt(row, now) {
  const at = Date.parse(row.created_at ?? "");
  if (!Number.isNaN(at)) return at;
  const age = /^(\d+)([smhd])$/.exec(row.age ?? "");
  return age ? now - Number(age[1]) * DURATION[age[2]] : null;
}

/** What akagent said when it failed, in its own words. */
export function errorText(result) {
  const text = `${result?.stdout ?? ""}\n${result?.stderr ?? ""}`;
  try {
    const parsed = JSON.parse(result.stdout);
    if (parsed?.error?.message) return parsed.error.message;
  } catch {
    // Not JSON: fall through to the text forms.
  }
  const quoted = /message:\s*"((?:[^"\\]|\\.)*)"/.exec(text);
  if (quoted) return quoted[1].replace(/\\(.)/g, "$1");
  const plain = /message:\s*(.+)/.exec(text);
  return plain ? plain[1].trim() : text.trim().split("\n")[0] || `exit ${result?.code}`;
}

const isDisabled = (result) => /category"?:\s*"?disabled\b/.test(`${result?.stdout ?? ""}`);

/** `operator list` → { asks, disabled, error }. */
export function parseList(result, now) {
  if (isDisabled(result)) return { asks: [], disabled: true, error: null };
  if (result.code !== 0) return { asks: [], disabled: false, error: errorText(result) };
  let body;
  try {
    body = JSON.parse(result.stdout);
  } catch {
    return { asks: [], disabled: false, error: "akagent did not answer with JSON" };
  }
  const asks = (body.asks ?? []).map((row) => ({
    id: row.id,
    revision: row.revision ?? 0,
    rank: row.rank ?? 0,
    type: row.type,
    kind: row.kind,
    urgency: row.urgency,
    blocking: Boolean(row.blocking),
    from: row.from ?? "",
    fromName: row.from_name || row.from || "",
    createdAt: createdAt(row, now),
    title: row.title ?? "",
    // Labels may hold commas, so the joined `options` string is never parsed.
    choices: Array.isArray(row.choices) ? row.choices.map((c) => ({ key: c.key, label: c.label })) : null,
    recommended: String(row.recommended ?? "").split(",").filter(Boolean),
    artifact: row.artifact ?? "",
    detail: row.detail ?? "",
    changed: row.changed ?? "",
    malformed: Boolean(row.malformed),
  }));
  return { asks, disabled: false, error: null };
}

export function parseJson(result, field, fallback) {
  if (result.code !== 0) return fallback;
  try {
    return JSON.parse(result.stdout)[field] ?? fallback;
  } catch {
    return fallback;
  }
}

/** A notice: nothing to decide, only to read. */
export const isNotice = (ask) => ask.type === "ack" && !ask.malformed;
/** Two clicks answer it here; anything else goes to the inbox program. */
export const answerable = (ask) =>
  !ask.malformed && (ask.type === "confirm" || ask.type === "poll") && Boolean(ask.choices?.length);
export const cardPath = (ask) => (/\.(md|markdown)$/i.test(ask.artifact) && ask.artifact.startsWith("/") ? ask.artifact : null);
/** A blocking approval with a card is not sent before the card was opened. */
export const needsCard = (ask) => ask.blocking && ask.kind === "approval" && cardPath(ask) !== null;
export const askKey = (ask) => `${ask.machine ?? ""}/${ask.id}@${ask.revision}`;

/** The terminal of the agent that asked: `dispatch-agent` labels it with its inbox hash. */
export function askTerminal(ask, terminals) {
  const launch = /^workflow:v1:([0-9a-f]+)$/.exec(ask.from)?.[1];
  if (!launch) return null;
  const found = terminals.find((t) => machineOf(t.address) === (ask.machine ?? null) && t.labels?.["dispatch.launch"] === launch);
  return found?.address ?? null;
}

export function taskTerminal(row, machine, terminals) {
  const marker = `AKAGENT_TASK_ID=${row.task_id} `;
  const found = terminals.find(
    (t) => t.state === "live" && machineOf(t.address) === (machine ?? null) && (t.argv ?? []).some((a) => String(a).includes(marker)),
  );
  return found?.address ?? null;
}

export const machineOf = (address) => (String(address).includes("/") ? String(address).split("/")[0] : null);

/** What a hidden stalled row is remembered by. An `idle` detail counts the days, so it is left out. */
export const stalledKey = (row) => `${row.machine ?? ""}/${row.task_id}/${row.kind}/${row.kind === "idle" ? "" : (row.detail ?? "")}`;
/** A row stays hidden while its task records nothing new. */
export const isHidden = (hidden, row) => hidden[stalledKey(row)] === (row.last_activity ?? "");
export const hideRow = (hidden, row) =>
  Object.fromEntries([...Object.entries(hidden).filter(([key]) => key !== stalledKey(row)), [stalledKey(row), row.last_activity ?? ""]].slice(-200));

const STALLED_WORDS = {
  agent_not_running: "Agent not running: the attempt is still recorded as open, but its terminal no longer runs the agent. It exited, or another program took its place.",
  execution_gone: "Terminal gone: the attempt is still recorded as open, but the terminal it ran in no longer exists.",
  no_open_execution: "No attempt open: the task is marked active, but every attempt at it is closed.",
  wait_cleared: "Ready, not started: everything this task was waiting for has succeeded.",
  wait_failed: "A prerequisite failed: work this task was waiting for did not succeed.",
  wait_unverified: "A prerequisite is unclear: work this task was waiting for has no recorded success.",
  watcher_dead: "Watcher stopped: something was watching a wait for this task and is no longer running.",
  idle: "Idle: nothing has been recorded on this task for a while.",
};

/** A stalled row in plain words, one line each. */
export function stalledText(row, now) {
  const at = Date.parse(row.last_activity ?? "");
  return [
    STALLED_WORDS[row.kind] ?? row.kind,
    Number.isNaN(at) ? "" : `Last recorded activity ${ageText(now - at)} ago.`,
    row.detail ? `akagent reports: ${row.detail}` : "",
    row.action ? `It suggests: ${row.action}` : "",
    `Task ${row.task_id}`,
  ].filter(Boolean);
}

/**
 * Everything waiting, ranked.
 * sources: [{ machine, asks, disabled, error, unread, stalled }]; agents and terminals as Herdr reports them.
 */
export function buildView(sources, agents, terminals, hidden = {}) {
  const decisions = [];
  const notes = [];
  const stalled = [];
  let hiddenStalled = 0;
  const problems = [];
  let unread = 0;
  for (const source of sources) {
    const machine = source.machine ?? null;
    if (source.error) problems.push({ machine, text: source.error });
    if (source.disabled) problems.push({ machine, text: "The operator inbox is off", off: true });
    unread += source.unread ?? 0;
    for (const ask of source.asks ?? []) {
      const row = { ...ask, machine };
      row.terminal = askTerminal(row, terminals);
      (isNotice(row) ? notes : decisions).push(row);
    }
    for (const row of source.stalled ?? []) {
      if (isHidden(hidden, { ...row, machine })) hiddenStalled += 1;
      else stalled.push({ ...row, machine, terminal: taskTerminal(row, machine, terminals) });
    }
  }
  decisions.sort((a, b) => Number(b.blocking) - Number(a.blocking) || a.rank - b.rank || (a.createdAt ?? 0) - (b.createdAt ?? 0));

  const byAddress = new Map(terminals.map((t) => [t.address, t]));
  const questions = terminals
    .filter((t) => t.state === "live" && t.labels?.["needs.question"])
    .map((t) => {
      const agent = agents.find((a) => a.address === t.address);
      return { terminal: t.address, name: agent?.pane_name || agent?.title || t.name || t.title || t.address, text: t.labels["needs.question"] };
    });
  const asked = new Set(questions.map((q) => q.terminal));
  const row = (agent) => ({
    terminal: agent.address,
    pane: agent.pane,
    name: agent.pane_name || agent.title || agent.program?.name || agent.address,
    where: `${agent.space_name} / ${agent.tab_name}`,
    message: byAddress.get(agent.address)?.report?.msg ?? "",
    since: agent.since,
  });
  const blocked = agents.filter((a) => a.status === "blocked").map(row);
  // A helper has no pane, so Herdr leaves it out of `agents`; a blocked one still needs the person.
  const listed = new Set(agents.map((a) => a.address));
  for (const t of terminals) {
    if (t.state !== "live" || t.status !== "blocked" || listed.has(t.address)) continue;
    blocked.push({
      terminal: t.address,
      pane: null,
      name: t.name || t.title || t.address,
      where: t.parent ? `helper of ${byAddress.get(t.parent)?.name || t.parent}` : "",
      message: t.report?.msg ?? "",
      since: null,
    });
  }
  // Helpers report to their parent, so only top-level agents count as unread work.
  const finished = agents
    .filter((a) => a.status === "done" && !byAddress.get(a.address)?.parent && !asked.has(a.address))
    .map(row);

  const urgent = decisions.filter((a) => a.blocking).length + blocked.length;
  const lesser = decisions.filter((a) => !a.blocking).length + questions.length + finished.length + notes.length + unread + stalled.length;
  return { decisions, questions, blocked, finished, notes, unread, stalled, hiddenStalled, problems, urgent, lesser };
}

/** Which blocking asks were not alerted before. A revision is a new key. */
export function chooseAlerts(seen, decisions) {
  const current = decisions.filter((a) => a.blocking);
  const known = new Set(seen);
  const fresh = current.filter((a) => !known.has(askKey(a)));
  // Keep earlier keys a while, so a machine dropping out and back does not alert again.
  const next = [...new Set([...current.map(askKey), ...seen])].slice(0, 200);
  return { fresh, next };
}

export function ageText(ms) {
  if (ms === null || Number.isNaN(ms)) return "";
  if (ms < DURATION.m) return `${Math.max(Math.floor(ms / 1000), 0)}s`;
  if (ms < DURATION.h) return `${Math.floor(ms / DURATION.m)}m`;
  if (ms < 2 * DURATION.d) return `${Math.floor(ms / DURATION.h)}h`;
  return `${Math.floor(ms / DURATION.d)}d`;
}
