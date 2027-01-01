// What the mod knows without Herdr: reading akagent's answers, ranking what needs the person,
// choosing what to alert about, and building the commands. No imports, so Node can test it.

/** Dispatched-agent variables make akagent refuse operator actions, so strip them. */
const AKAGENT = ["env", "-u", "AKAGENT_TASK_ID", "-u", "AKAGENT_EXECUTION_ID", "-u", "AGENT_INBOX_MODE", "akagent"];

export const askCommand = (...args) => [AKAGENT[0], [...AKAGENT.slice(1), ...args]];
export const statusCommand = () => askCommand("operator", "status", "--format", "json");

const QUERIES = { list: "operator list", threads: "operator threads", listeners: "operator listeners", stalled: "task stalled" };
/** Ends each query's output, and again its exit code. JSON never holds it unescaped. */
const SEPARATOR = "\x1e";
const queryNames = (stalled) => Object.keys(QUERIES).filter((name) => stalled || name !== "stalled");

/** One program start for a whole reading, since each start on WSL launches `wsl.exe`. */
export function pollCommand(stalled) {
  const script = queryNames(stalled).map((name) => `akagent ${QUERIES[name]} --format json; printf '\\036%d\\036' $?`).join("; ");
  return [AKAGENT[0], [...AKAGENT.slice(1, -1), "sh", "-c", script]];
}

/** `pollCommand`'s answer → one result per query. A start that failed or was cut fails them all. */
export function pollResults(result, stalled) {
  const names = queryNames(stalled);
  const parts = String(result.stdout ?? "").split(SEPARATOR);
  const whole = result.code === 0 && parts.length === names.length * 2 + 1;
  const failed = result.code !== 0 ? result : { code: -1, stdout: "", stderr: result.stderr || "akagent's answer was incomplete" };
  return Object.fromEntries(names.map((name, i) =>
    [name, whole ? { code: Number(parts[i * 2 + 1]), stdout: parts[i * 2], stderr: result.stderr ?? "" } : failed]));
}
/** `bin/stall-notice` on the rows' machine, which tells that machine's primary. */
export const stallNoticeCommand = (rows) => [AKAGENT[0], [...AKAGENT.slice(1, -1), "sh", "-c",
  'exec "$HOME/dev/repos/dots/bin/stall-notice" "$1"', "sh",
  JSON.stringify(rows.map(({ task_id, kind, detail, last_activity }) => ({ task_id, kind, detail, last_activity })))]];

/** One stall, however akagent words it today: the task, the reason and the attempt or watcher. */
export function stallKey(row) {
  const named = ["agent_not_running", "execution_gone", "session_ended", "watcher_dead"].includes(row.kind);
  return `${row.task_id} ${row.kind} ${named ? String(row.detail ?? "").split(" ")[0] : ""}`;
}

/** Which rows the primary was not told of. A stall that cleared is forgotten, so its return is new. */
export function chooseTell(told, rows) {
  const current = new Set(rows.map(stallKey));
  const kept = told.filter((key) => current.has(key));
  return { fresh: rows.filter((row) => !kept.includes(stallKey(row))), told: kept };
}
export const inboxArgv = () => [AKAGENT[0], ...AKAGENT.slice(1), "operator"];
/** `task inspect` behind a pager, so the terminal stays until the person quits it. Read-only. */
export const inspectArgv = (id) => ["sh", "-c", '"$@" 2>&1 | LESS= less', "sh", ...AKAGENT, "task", "inspect", id];

/** An unrevised ask has no revision; akagent wants 0 for it. */
const revision = (ask) => String(ask.revision ?? 0);

/**
 * How the panel takes this ask's answer: "one" choice, "many" choices, free "text", or null when it
 * cannot (a notice, or a choice ask from an akagent that lists no `choices`). A malformed ask
 * takes text only.
 */
export function answerKind(ask) {
  if (ask.malformed || ask.type === "text" || ask.type === "provide") return "text";
  if (!ask.choices?.length) return null;
  if (ask.type === "confirm" || ask.type === "poll") return "one";
  return ask.type === "multi" ? "many" : null;
}

/** How many choices a multi ask takes. akagent never accepts none. */
export function bounds(ask) {
  const max = ask.max || (ask.choices?.length ?? 0);
  return { min: Math.min(Math.max(ask.min || 1, 1), max), max };
}

/** A multi pick with `key` added or removed, in option order. Nothing is added past the maximum. */
export function toggle(ask, picked, key) {
  const has = picked.includes(key);
  if (!has && picked.length >= bounds(ask).max) return picked;
  return (ask.choices ?? []).map((c) => c.key).filter((k) => (k === key ? !has : picked.includes(k)));
}

/**
 * Whether nothing is picked or typed as the answer and there is a note or a comment: those words are
 * then sent alone. An older akagent takes that only on a choice ask.
 */
export function noteOnly(ask, value, note, comments = []) {
  const kind = answerKind(ask);
  const choice = kind === "one" || kind === "many";
  const empty = kind === "text" ? !String(value ?? "").trim() : !value?.length;
  if (!empty || (noteText(note) === "" && !comments.length)) return false;
  return choice || (Boolean(ask.takesComments) && (kind === "text" || isNotice(ask)));
}

/** `value` is a key for "one", a list of keys for "many", a string for "text". */
export function ready(ask, value, note, comments = []) {
  const kind = answerKind(ask);
  if (noteOnly(ask, value, note, comments)) return true;
  if (kind === "one") return Boolean(value);
  if (kind === "many") {
    const { min, max } = bounds(ask);
    return Array.isArray(value) && value.length >= min && value.length <= max;
  }
  return kind === "text" && typeof value === "string" && value.trim() !== "";
}

/** Why Send is off, for its tooltip, or undefined when it can send. */
export function sendHint(ask, value, { sending, blocked, note, comments = [] }) {
  if (sending) return "Sending…";
  if (blocked) return blocked.text;
  if (!ready(ask, value, note, comments)) {
    if (answerKind(ask) === "text") return "Type an answer first";
    // Some picks, but too few: a note does not go alone beside them.
    if (value?.length && answerKind(ask) === "many") return `Pick at least ${bounds(ask).min}, or clear the picks to send a note alone`;
    return "Pick an answer or type a note first";
  }
}

/** `text` as Markdown that shows it unchanged: punctuation escaped, line breaks and indents kept. */
export const literal = (text) => String(text).replace(/^(\s*\n)+/, "").trimEnd()
  .replace(/[!-/:-@[-`{-~]/g, "\\$&")
  // As references, leading blanks are kept and are still real blanks when copied.
  .replace(/^[ \t]+/gm, (indent) => indent.replace(/./g, (blank) => `&#${blank.charCodeAt(0)};`))
  .replace(/\r\n?|\n/g, "\\\n");

const FLAG = { one: "--choice", many: "--choices", text: "--text" };

/** akagent's limits, in UTF-8 bytes: the note, and what one answer's comments may hold. */
export const NOTE_MAX_BYTES = 1024;
export const COMMENTS_MAX = 20;
export const QUOTE_MAX_BYTES = 2048;
export const COMMENT_MAX_BYTES = 1024;
export const COMMENTS_MAX_BYTES = 5120;

/** The note as it is sent; "" sends none. */
export const noteText = (note) => String(note ?? "").trim();

/** The quote as it is sent: akagent trims it and reads every line break as one newline. */
const quoteText = (quote) => String(quote).replace(/\r\n?/g, "\n").trim();

/** Serialize displayed quotes, not the Markdown source or its hidden link destinations. */
export function commentNote(note, comments) {
  return [noteText(note), ...comments.map(({ quote, text }) => {
    const lines = quoteText(quote).split("\n").map((line) => `> ${line}`).join("\n");
    return `${lines}\nComment: ${noteText(text)}`;
  })].filter(Boolean).join("\n\n");
}

/** Whether the panel takes a note and comments for this ask: every ask it can answer or close. */
export const commentable = (ask) => !ask.secret && (answerKind(ask) !== null || isNotice(ask));

function utf8Bytes(text) {
  let bytes = 0;
  for (const char of text) {
    const code = char.codePointAt(0);
    bytes += code < 0x80 ? 1 : code < 0x800 ? 2 : code < 0x10000 ? 3 : 4;
  }
  return bytes;
}

/**
 * Why a typed note and comments cannot be sent with this ask yet, or null. `written` is the ask
 * revision the note was typed or confirmed for. Nothing typed never holds anything up. Nothing is
 * ever cut to fit.
 */
export function noteBlock(ask, note, written, comments = []) {
  const text = noteText(note);
  if (!text && !comments.length) return null;
  const long = (what) => ({ kind: "long", text: what });
  if (comments.some((comment) => !noteText(comment.text))) return { kind: "empty", text: "Write or remove each quoted comment before sending." };
  if (!ask.takesComments) {
    // An older akagent: the comments ride in the note.
    const machine = ask.machine ?? "this computer";
    if (isNotice(ask)) {
      return { kind: "old", text: `akagent on ${machine} is too old to take a note on a notice. Update it, or clear what you wrote to mark it read.` };
    }
    const bytes = utf8Bytes(commentNote(note, comments));
    if (bytes > NOTE_MAX_BYTES) {
      return long(comments.length
        ? `The note and comments are ${bytes} bytes; akagent on ${machine} takes ${NOTE_MAX_BYTES}. Shorten them to send.`
        : `The note is ${bytes} bytes; the limit is ${NOTE_MAX_BYTES}. Shorten it to send.`);
    }
  } else {
    const bytes = utf8Bytes(text);
    if (bytes > NOTE_MAX_BYTES) return long(`The note is ${bytes} bytes; the limit is ${NOTE_MAX_BYTES}. Shorten it to send.`);
    if (comments.length > COMMENTS_MAX) return long(`There are ${comments.length} comments; the limit is ${COMMENTS_MAX}. Remove some to send.`);
    let total = 0;
    for (const [i, comment] of comments.entries()) {
      const words = utf8Bytes(noteText(comment.text));
      const quote = utf8Bytes(comment.quote);
      if (words > COMMENT_MAX_BYTES) return long(`Comment ${i + 1} is ${words} bytes; the limit is ${COMMENT_MAX_BYTES}. Shorten it to send.`);
      if (quote > QUOTE_MAX_BYTES) return long(`The passage of comment ${i + 1} is ${quote} bytes; the limit is ${QUOTE_MAX_BYTES}. Remove it and select less.`);
      total += words + quote;
    }
    if (total > COMMENTS_MAX_BYTES) {
      return long(`The comments and their passages are ${total} bytes; the limit is ${COMMENTS_MAX_BYTES}. Shorten or remove some to send.`);
    }
  }
  if (text && written !== ask.revision) {
    return { kind: "stale", text: "You typed this note for an earlier version of this ask. Read it again, then edit, keep or clear the note." };
  }
  return null;
}

/** A note and comments as akagent takes them; an older one gets the comments inside the note. */
function wordArgs(ask, note, comments) {
  if (!ask.takesComments) {
    const all = commentNote(note, comments);
    return all ? ["--note", all] : [];
  }
  const text = noteText(note);
  return [...(text ? ["--note", text] : []),
    ...comments.flatMap((c) => ["--comment", JSON.stringify({ quote: quoteText(c.quote), text: noteText(c.text) })])];
}

/** A note or comments ride on a pick; with nothing picked or typed they are the whole answer. */
export function answerCommand(ask, value, note, comments = []) {
  const kind = answerKind(ask);
  const picked = noteOnly(ask, value, note, comments) ? [] : [FLAG[kind], kind === "many" ? value.join(",") : value];
  return askCommand("operator", "answer", ask.id, ...picked,
    ...wordArgs(ask, note, comments), "--expected-revision", revision(ask), "--format", "json");
}

/** What follows `operator` in a command: the subcommand, then its flags and values. */
const operatorArgs = ([, args]) => args.slice(args.indexOf("operator") + 1);

/**
 * Whether a command takes the operator's words to the asker: an answer, or a dismissal with a note
 * or a comment. Such a command is held and sent again when its machine does not answer.
 */
export function carriesWords(command) {
  const [sub, , ...rest] = operatorArgs(command);
  return sub === "answer" || (sub === "dismiss" && rest.some((arg, i) => i % 2 === 0 && (arg === "--note" || arg === "--comment")));
}

/** Reads the reply akagent stored for this ask, from the asker's inbox. Acknowledges nothing. */
export function storedAnswerCommand(ask, command) {
  const prefix = command && operatorArgs(command)[0] === "dismiss" ? "dis" : "ans";
  return askCommand("message", "read", `${prefix}-${ask.id}`, "--inbox", ask.from, "--format", "json");
}

/** What a command sends, in the shape of akagent's answer body. */
function sentBody(command) {
  const [sub, , ...rest] = operatorArgs(command);
  const body = { choice: "", choices: [], text: "", note: "", comments: [], dismissed: sub === "dismiss" };
  for (let i = 0; i < rest.length; i += 2) {
    const value = rest[i + 1];
    if (rest[i] === "--choice") body.choice = value;
    else if (rest[i] === "--choices") body.choices = value.split(",").filter(Boolean);
    else if (rest[i] === "--text") body.text = value;
    else if (rest[i] === "--note") body.note = value;
    else if (rest[i] === "--comment") body.comments.push(JSON.parse(value));
  }
  return body;
}

/** Whether `storedAnswerCommand` found exactly what `command` sends. */
export function sameAnswer(result, command) {
  try {
    const text = JSON.parse(result.stdout).message.text;
    const stored = JSON.parse(text.slice(text.indexOf(" ") + 1));
    const words = (b, note) => JSON.stringify([b.choice ?? "", [...(b.choices ?? [])].sort(), b.text ?? "", note,
      (b.comments ?? []).map((c) => [c.quote, c.text]), Boolean(b.dismissed)]);
    const sent = sentBody(command);
    // akagent also writes the comments into the note, for a reader of the note alone.
    return words(stored, stored.note ?? "") === words(sent, sent.comments.length ? commentNote(sent.note, sent.comments) : sent.note);
  } catch {
    return false;
  }
}

/** A held answer in the operator's words. */
export function answerWords(ask, command) {
  const { choice, choices, text, note, comments, dismissed } = sentBody(command);
  const label = (key) => ask.choices?.find((c) => c.key === key)?.label ?? key;
  return [dismissed && "Dismissed", [choice, ...choices].filter(Boolean).map(label).join(", "), text, note && `Note: ${note}`,
    ...comments.map((c) => `Comment: ${c.text}`)].filter(Boolean).join(" · ");
}

/** Why an answer is still here, and what became of it. */
export function heldText(held) {
  const name = held.ask.machine ?? "This computer";
  if (held.refused) return `Your answer was not sent: ${held.refused}`;
  const lost = held.ask.machine ? `${name} cannot be reached` : `${name} did not answer`;
  return `${lost}; your answer is kept and is sent when it is back.` +
    (held.tried ? " It may already have arrived; it cannot be stored twice." : "");
}

/** What happens if the person does nothing, or "" when the ask has no default or expiry. */
export function defaultText(ask) {
  const label = (key) => ask.choices?.find((c) => c.key === key)?.label ?? key;
  const value = !ask.default || ask.default === "none" ? "" : ask.default.split(",").map(label).join(", ");
  const at = Date.parse(ask.expires ?? "");
  const when = Number.isNaN(at) ? "" : new Date(at).toLocaleString();
  return [value && `Default: ${value}`, when && `expires ${when}`].filter(Boolean).join(" · ");
}
export const dismissCommand = (ask, note = "", comments = []) =>
  askCommand("operator", "dismiss", ask.id, ...wordArgs(ask, note, comments), "--expected-revision", revision(ask), "--format", "json");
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
    secret: Boolean(row.secret),
    default: row.default ?? "",
    expires: row.expires ?? "",
    min: row.min ?? 0,
    max: row.max ?? 0,
    // An older akagent takes no comments, nor a note on a notice.
    takesComments: body.answer_comments === true,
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

/** A step only the person can take. It is sent as a poll offering exactly done, later and skip. */
export const isAction = (ask) => ask.choices?.map((c) => c.key).sort().join() === "done,later,skip";
/** A notice: nothing to decide, only to read. */
export const isNotice = (ask) => ask.type === "ack" && !ask.malformed;
export const cardPath = (ask) => (/\.(md|markdown)$/i.test(ask.artifact) && ask.artifact.startsWith("/") ? ask.artifact : null);
/** A card's text without its YAML front matter, which the row already shows. */
export const cardBody = (text) => text.replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n\s*/, "");
// A figure on its own line. The panel draws these types, named by a plain file name beside the card.
const PICTURE = /^!\[([^\]]*)\]\(([^)]*)\)[ \t]*$/;
const PICTURE_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]*\.(png|jpe?g|webp|gif|svg)$/;
// An image anywhere else in a line, which the app's Markdown would drop without a word. Code is kept.
const INLINE = /(`+[^`]*`+)|!\[([^\]]*)\](?:\(([^)]*)\)|\[[^\]]*\])/g;
const inlineWords = (line) => line.replace(INLINE, (all, code, alt, target) => code
  ?? `(Picture not shown: ${target || "image"} is not on its own line. ${alt})`);

/** A card body as `{text}` and `{name, alt, why?}` parts: the app's Markdown draws no pictures. */
export function cardParts(body) {
  const parts = [];
  let lines = [];
  let fence = null;
  const flush = () => {
    const text = lines.join("\n").replace(/^\n+|\n+$/g, "");
    if (text) parts.push({ text });
    lines = [];
  };
  for (const line of body.split(/\r?\n/)) {
    const mark = /^[ \t]*(```|~~~)/.exec(line)?.[1];
    if (mark && (!fence || mark === fence)) fence = fence ? null : mark;
    const picture = !fence && PICTURE.exec(line);
    if (!picture) {
      lines.push(fence || mark ? line : inlineWords(line));
      continue;
    }
    flush();
    const [, alt, name] = picture;
    parts.push(PICTURE_NAME.test(name) ? { name, alt }
      : { name, alt, why: "not a PNG, JPEG, WebP, GIF or SVG file beside the card" });
  }
  flush();
  return parts;
}

// The same types and limits as `card-snapshot.py stage` in the operator-cards skill.
const RASTER_MAX = 2 * 1024 * 1024;
const SVG_MAX = 512 * 1024;
const RASTERS = {
  png: /^\x89PNG\r\n\x1a\n/,
  jpg: /^\xFF\xD8\xFF/,
  jpeg: /^\xFF\xD8\xFF/,
  webp: /^RIFF[\s\S]{4}WEBP/,
  gif: /^GIF8[79]a/,
};
const SVG_SIDE_MAX = 4096;
const SVG_NUMBER = /^[-+]?(\d+(\.\d*)?|\.\d+)([eE][-+]?\d+)?$/;
// No markers or clip paths: the renderer copies one per use, so a short chain of them grows without bound.
const SVG_ELEMENTS = new Set(("svg g defs title desc style path rect circle ellipse line polyline polygon "
  + "text tspan linearGradient radialGradient stop").split(" "));
const NAME = "[A-Za-z_][A-Za-z0-9_.:-]*";
const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: "\"", apos: "'" };

/** Why an attribute value or style text is refused, or null. */
function svgValueProblem(value, css) {
  if (css && /[\\@]/.test(value)) return "its style uses @ or a backslash";
  if (/url\((?!\s*["']?#)/i.test(value)) return "it refers to something outside the file";
  return null;
}

/** XML text with its references resolved, or null for any but the predefined and numeric ones. */
function svgText(raw) {
  let bad = false;
  const text = raw.replace(/&([^&;]*;)?/g, (all, ref) => {
    const name = ref?.slice(0, -1) ?? "";
    const number = /^#(x[0-9a-fA-F]{1,6}|\d{1,7})$/.exec(name)?.[1];
    const code = number === undefined ? NaN : Number(number.startsWith("x") ? `0${number}` : number);
    if (code <= 0x10ffff) return String.fromCodePoint(code);
    if (Object.hasOwn(ENTITIES, name)) return ENTITIES[name];
    bad = true;
    return all;
  });
  return bad ? null : text;
}

function svgSizeProblem(attrs) {
  const fits = (n) => n > 0 && n <= SVG_SIDE_MAX;
  const box = attrs.viewBox?.trim().split(/[\s,]+/).map((part) => (SVG_NUMBER.test(part) ? Number(part) : NaN));
  if (box && !(box.length === 4 && box.every(Number.isFinite) && fits(box[2]) && fits(box[3]))) return "its viewBox is too large or invalid";
  const sides = [attrs.width, attrs.height].filter((v) => v !== undefined && v !== "100%");
  if (!sides.every((v) => /^\d+(\.\d+)?(px)?$/.test(v) && fits(parseFloat(v)))) return `its width and height must be at most ${SVG_SIDE_MAX} pixels`;
  return box || sides.length === 2 ? null : "it has no viewBox";
}

/**
 * Why an SVG is not drawn, or null. It is untrusted input, so this reads a small plain subset of XML
 * and refuses the rest: no DOCTYPE, scripts, images, links or anything that names another file.
 */
export function svgProblem(source) {
  const text = source.replace(/^(\xEF\xBB\xBF|\uFEFF)/, "");
  if (text.includes("\0")) return "it is not a text SVG";
  const open = [];
  let roots = 0;
  let at = /^<\?xml\s[^<>]*\?>/.exec(text)?.[0].length ?? 0;
  const next = (pattern) => {
    pattern.lastIndex = at;
    const found = pattern.exec(text);
    if (found) at = pattern.lastIndex;
    return found;
  };
  const opening = new RegExp(`<(${NAME})`, "y");
  const closing = new RegExp(`</(${NAME})\\s*>`, "y");
  const attribute = new RegExp(`\\s+(${NAME})\\s*=\\s*(?:"([^"<]*)"|'([^'<]*)')`, "y");
  const end = /\s*(\/?)>/y;
  const plain = /[^<]+/y;
  while (at < text.length) {
    let found;
    if (text.startsWith("<!--", at)) {
      const close = text.indexOf("-->", at + 4);
      if (close < 0) return "it is not well-formed";
      at = close + 3;
    } else if ((found = next(closing))) {
      if (open.pop() !== found[1]) return "it is not well-formed";
    } else if ((found = next(opening))) {
      const tag = found[1];
      if (!SVG_ELEMENTS.has(tag)) return `it has a <${tag}> element`;
      if (!open.length && (roots++ || tag !== "svg")) return "it is not one <svg> element";
      const attrs = {};
      while ((found = next(attribute))) {
        const key = found[1];
        const value = svgText(found[2] ?? found[3]);
        if (value === null) return "it uses an unknown entity";
        if (Object.hasOwn(attrs, key)) return "it is not well-formed";
        attrs[key] = value;
        if (/^on/i.test(key)) return "it has a script attribute";
        if (/(^|:)(href|src|base)$/i.test(key) && !value.startsWith("#")) return "it refers to something outside the file";
        const bad = svgValueProblem(value, key === "style");
        if (bad) return bad;
      }
      if (!open.length) {
        const bad = svgSizeProblem(attrs);
        if (bad) return bad;
      }
      if (!(found = next(end))) return "it is not well-formed";
      if (!found[1]) open.push(tag);
    } else if ((found = next(plain))) {
      const words = svgText(found[0]);
      if (words === null) return "it uses an unknown entity";
      if (!open.length && words.trim()) return "it is not one <svg> element";
      if (open.at(-1) === "style") {
        const bad = svgValueProblem(words, true);
        if (bad) return bad;
      }
    } else {
      return text.startsWith("<!", at) ? "it has a DOCTYPE or CDATA section" : "it is not well-formed";
    }
  }
  return open.length || !roots ? "it is not well-formed" : null;
}

/** Why a figure's bytes (one character each) are not drawn, or null. */
export function figureProblem(name, bytes) {
  const kind = name.slice(name.lastIndexOf(".") + 1);
  if (bytes.length > (kind === "svg" ? SVG_MAX : RASTER_MAX)) return "the file is too large";
  // The app picks the decoder from the content, so a file must be what its name says.
  if (kind !== "svg") return RASTERS[kind].test(bytes) ? null : `it is not a ${kind.toUpperCase()} file`;
  return svgProblem(bytes);
}

// The largest a figure is drawn. A larger one shrinks to fit; a smaller one is left at its own size.
export const FIGURE_BOX = { width: 720, height: 360 };

/** A figure's own size from its header, in layout pixels, or null. Takes bytes `figureProblem` passed. */
function figureSize(name, bytes) {
  const byte = (at) => bytes.charCodeAt(at);
  const le = (at, n) => Array.from({ length: n }, (_, i) => byte(at + i) * 256 ** i).reduce((sum, v) => sum + v, 0);
  const be = (at, n) => Array.from({ length: n }, (_, i) => byte(at + i) * 256 ** (n - 1 - i)).reduce((sum, v) => sum + v, 0);
  const kind = name.slice(name.lastIndexOf(".") + 1);
  if (kind === "svg") {
    const root = /<svg(?=\s)(?:[^>"']|"[^"]*"|'[^']*')*>/.exec(bytes.replace(/<!--[\s\S]*?-->/g, ""))?.[0] ?? "";
    const attr = (key) => new RegExp(`\\s${key}\\s*=\\s*["']([^"']*)["']`).exec(root)?.[1];
    const sides = [attr("width"), attr("height")].map((v) => (/^\d+(\.\d+)?(px)?$/.test(v) ? parseFloat(v) : 0));
    if (sides.every(Boolean)) return sides;
    return attr("viewBox")?.trim().split(/[\s,]+/).slice(2).map(Number) ?? null;
  }
  if (kind === "png") {
    // A capture marked 144 dpi or more (pHYs, in pixels per metre) is a double-density one.
    const at = bytes.indexOf("pHYs");
    const scale = at > 0 && byte(at + 12) === 1 && be(at + 4, 4) >= 5600 ? 2 : 1;
    return [be(16, 4) / scale, be(20, 4) / scale];
  }
  if (kind === "gif") return [le(6, 2), le(8, 2)];
  if (kind === "webp") {
    const chunk = bytes.slice(12, 16);
    if (chunk === "VP8 ") return [le(26, 2) % 16384, le(28, 2) % 16384];
    if (chunk === "VP8L") return [le(21, 4) % 16384 + 1, Math.floor(le(21, 4) / 16384) % 16384 + 1];
    return chunk === "VP8X" ? [le(24, 3) + 1, le(27, 3) + 1] : null;
  }
  // JPEG: walk the segments to the start of frame.
  for (let at = 2; at + 9 < bytes.length && byte(at) === 0xff;) {
    const mark = byte(at + 1);
    if (mark >= 0xc0 && mark <= 0xcf && ![0xc4, 0xc8, 0xcc].includes(mark)) return [be(at + 7, 2), be(at + 5, 2)];
    at += mark === 0xff ? 1 : 2 + be(at + 2, 2);
  }
  return null;
}

/** The size to draw a figure at, in proportion and inside `FIGURE_BOX`, or null when it cannot be told. */
export function figureBox(name, bytes) {
  const size = figureSize(name, bytes);
  if (!size || size.length !== 2 || !size.every((side) => side > 0)) return null;
  const scale = Math.min(1, FIGURE_BOX.width / size[0], FIGURE_BOX.height / size[1]);
  return size.map((side) => Math.max(1, Math.round(side * scale)));
}

export const UNREADABLE = "The card file cannot be read.";

/**
 * Whether the large view shows an ask's detail. A readable card says the same at more length, so the
 * detail is left to approvals and actions, where it is what was agreed to, and to a missing card.
 */
export const showsDetail = (ask, card) => Boolean(ask.detail) && (cardPath(ask) === null
  || ask.kind === "approval" || isAction(ask) || card === UNREADABLE || card?.trim() === "");

// The large view's widths in the px the mod writes, and the widest its running text gets: about 80
// characters. A picture or a table needs the wider one.
export const TEXT_WIDTH = 560;
const VIEW_WIDTH = { text: 600, wide: 760 };
const VIEW_SHARE = 0.85;
/** Whether Markdown holds a table or a code block, which may run wider than the text. */
export const isWide = (text) => /^[ \t]*(```|~~~)|^[ \t]*\|?[ \t]*:?-+:?[ \t]*\|/m.test(text);

/**
 * The large view's size as shares of the window, never above today's 0.85. The app cannot size a
 * dialog to what is in it, so the height is estimated from the length of the text, and what does not
 * fit scrolls. `card` is the body when it has been read; `screen` is the window in written px.
 */
export function dialogSize(ask, card, screen) {
  const full = { width: VIEW_SHARE, height: VIEW_SHARE };
  if (!screen || (cardPath(ask) !== null && card === undefined)) return full;
  const parts = card === undefined ? [] : cardParts(card);
  const pictures = parts.filter((part) => part.name).length;
  const texts = [showsDetail(ask, card) ? ask.detail : "", ...parts.map((part) => part.text ?? part.alt)];
  const lines = texts.filter(Boolean).join("\n").split("\n")
    .reduce((sum, line) => sum + Math.max(1, Math.ceil(line.length / 70)), 0);
  // The title, the line about the asker, the note box and the buttons; then a row for each choice.
  const height = 240 + lines * 21 + (ask.choices?.length ?? 0) * 36 + pictures * 340;
  const width = pictures || parts.some((part) => part.text && isWide(part.text)) ? VIEW_WIDTH.wide : VIEW_WIDTH.text;
  return {
    width: Math.min(VIEW_SHARE, width / screen.width),
    height: Math.min(VIEW_SHARE, Math.max(0.5, height / screen.height)),
  };
}

/** An ask whatever its revision. */
export const slotKey = (ask) => `${ask.machine ?? ""}/${ask.id}`;
export const askKey = (ask) => `${slotKey(ask)}@${ask.revision}`;
/** The next place for Tab (or Shift+Tab) among `length` controls, wrapping around. */
export const stepIndex = (at, length, back) => (at + (back ? length - 1 : 1)) % length;

/**
 * The terminal of the agent that asked. `dispatch-agent` labels it with its inbox hash; an attended
 * session has no label, so `operator listeners` rows ("hc t1 (…)" per address) cover it.
 */
export function askTerminal(ask, terminals, listeners = []) {
  const here = (t) => machineOf(t.address) === (ask.machine ?? null);
  const launch = /^workflow:v1:([0-9a-f]+)$/.exec(ask.from)?.[1];
  const labelled = launch && terminals.find((t) => here(t) && t.labels?.["dispatch.launch"] === launch);
  if (labelled) return labelled.address;
  const local = /^hc (\S+)/.exec(listeners.find((r) => r.address === ask.from)?.where ?? "")?.[1];
  if (!local) return null;
  const address = ask.machine ? `${ask.machine}/${local}` : local;
  return terminals.find((t) => t.state === "live" && t.address === address)?.address ?? null;
}

export function taskTerminal(row, machine, terminals) {
  const marker = `AKAGENT_TASK_ID=${row.task_id} `;
  const found = terminals.find(
    (t) => t.state === "live" && machineOf(t.address) === (machine ?? null) && (t.argv ?? []).some((a) => String(a).includes(marker)),
  );
  return found?.address ?? null;
}

export const machineOf = (address) => (String(address).includes("/") ? String(address).split("/")[0] : null);

const STALLED_WORDS = {
  agent_not_running: "Agent not running: the attempt is still recorded as open, but its terminal no longer runs the agent. It exited, or another program took its place.",
  execution_gone: "Terminal gone: the attempt is still recorded as open, but the terminal it ran in no longer exists.",
  no_open_execution: "No attempt open: the task is marked active, but every attempt at it is closed.",
  session_ended: "Session ended: the agent session on this attempt was quit without closeout. Resume it, or verify it ended and close the attempt.",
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

/** A reading older than this is reported. */
export const STALE_MS = 120_000;

/**
 * Everything waiting, ranked.
 * sources: [{ machine, asks, disabled, error, unread, stalled, good, since }]; agents and terminals as
 * Herdr reports them. `good` is when a source was last read, `since` when reading it was first tried.
 */
export function buildView(sources, agents, terminals, now = Date.now()) {
  const decisions = [];
  const notes = [];
  const stalled = [];
  const problems = [];
  let unread = 0;
  for (const source of sources) {
    const machine = source.machine ?? null;
    // Said aloud, so that waiting between retries cannot hide a question.
    const from = source.good || source.since;
    const late = from && !source.disabled && now - from > STALE_MS
      ? `${source.good ? `last good reading ${ageText(now - from)} ago` : `no good reading for ${ageText(now - from)}`}` : "";
    if (source.error) problems.push({ machine, text: [source.error, late].filter(Boolean).join(" · ") });
    else if (late) problems.push({ machine, text: `${late}: a question may be waiting`, stale: true });
    if (source.disabled) problems.push({ machine, text: "The operator inbox is off", off: true });
    unread += source.unread ?? 0;
    for (const ask of source.asks ?? []) {
      const row = { ...ask, machine };
      row.terminal = askTerminal(row, terminals, source.listeners);
      (isNotice(row) ? notes : decisions).push(row);
    }
    for (const row of source.stalled ?? []) {
      stalled.push({ ...row, machine, terminal: taskTerminal(row, machine, terminals) });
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
  // A decision asked in chat and sent as an ask shows once, as the card.
  const carded = new Set(decisions.map((d) => d.terminal).filter(Boolean));
  const chat = questions.filter((q) => !carded.has(q.terminal));

  // Completion alone needs no attention. Asks and questions above are independent of agent status.
  const blocked = agents.filter((a) => a.status === "blocked").map((agent) => ({
    terminal: agent.address,
    pane: agent.pane,
    name: agent.pane_name || agent.title || agent.program?.name || agent.address,
    where: `${agent.space_name} / ${agent.tab_name}`,
    message: byAddress.get(agent.address)?.report?.msg ?? "",
    since: agent.since,
  }));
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

  const urgent = decisions.filter((a) => a.blocking).length + blocked.length;
  const lesser = decisions.filter((a) => !a.blocking).length + chat.length + notes.length + unread + stalled.length;
  // Refresh writes asks.js first. The previous panel still reads finished.length until main.js lands.
  return { decisions, questions: chat, blocked, finished: [], notes, unread, stalled, problems, urgent, lesser };
}

/** A low-urgency ask waits in the bell and the panel: it opens nothing and makes no sound. */
const isQuiet = (ask) => ask.urgency === "low";

/** Which blocking asks were not alerted before. A revision is a new key. */
export function chooseAlerts(seen, decisions) {
  const current = decisions.filter((a) => a.blocking && !isQuiet(a));
  const known = new Set(seen);
  const fresh = current.filter((a) => !known.has(askKey(a)));
  // Keep earlier keys a while, so a machine dropping out and back does not alert again.
  const next = [...new Set([...current.map(askKey), ...seen])].slice(0, 200);
  return { fresh, next };
}

/**
 * Which decisions have not had their chance to open the panel. Keyed without the revision, and
 * remembered after they leave, so a revision, a failed poll or a machine coming back opens nothing.
 * A quiet one is not recorded, so raising its urgency later opens the panel.
 */
export function chooseOpen(seen, decisions) {
  const current = decisions.filter((a) => !isQuiet(a)).map(slotKey);
  const known = new Set(seen);
  const fresh = current.filter((key) => !known.has(key));
  const next = [...new Set([...current, ...seen])].slice(0, Math.max(500, current.length));
  return { fresh, next };
}

export function ageText(ms) {
  if (ms === null || Number.isNaN(ms)) return "";
  if (ms < DURATION.m) return `${Math.max(Math.floor(ms / 1000), 0)}s`;
  if (ms < DURATION.h) return `${Math.floor(ms / DURATION.m)}m`;
  if (ms < 2 * DURATION.d) return `${Math.floor(ms / DURATION.h)}h`;
  return `${Math.floor(ms / DURATION.d)}d`;
}

/** How many rows the panel lists; unreachable and switched-off machines are not items. */
export const listed = (v) =>
  v.decisions.length + v.questions.length + v.blocked.length + v.notes.length +
  (v.unread ? 1 : 0) + v.stalled.length;

/**
 * Whether the open panel should close itself: only after it listed something and now lists nothing,
 * at once. Items lost because a machine stopped answering were not addressed. `state` is what the
 * last call returned; `errors` names the machines whose reading failed, `away` those the app has
 * lost, whose items may not have been dropped yet; `holding` is true while an answer is being sent,
 * and the panel then closes on the first call after that ends.
 */
export function autoClose(state, { open, count, errors, away = [], holding }) {
  const idle = { had: false, errors: [] };
  if (!open) return { state: idle, close: false };
  if (count > 0) return { state: { had: true, errors }, close: false };
  if (!state?.had || [...errors, ...away].some((machine) => !state.errors.includes(machine))) return { state: idle, close: false };
  if (holding) return { state, close: false };
  return { state: idle, close: true };
}
