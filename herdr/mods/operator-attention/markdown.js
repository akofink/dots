// The Markdown source for a selection in a rendered card. The app reports a selection as offsets into
// the source, from the first selected character to the last, so the markup just outside them (a list
// marker, `**`, a table's header) is added back here.

const BLOCK_PREFIX = /^(?:[ \t]*(?:>[ \t]?|(?:[-*+]|\d{1,9}[.)])[ \t]+(?:\[[ xX]\][ \t]+)?|#{1,6}[ \t]+))*[ \t]*/;
const FENCE = /^((?:[ \t]*>)*[ \t]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?)(`{3,}|~{3,})/;
const DELIMITER_ROW = /^(?:[ \t]*>)*[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$/;

function linesOf(source) {
  let at = 0;
  return source.split("\n").map((text) => {
    const line = { text, start: at, end: at + text.length };
    at = line.end + 1;
    return line;
  });
}

/** Fenced code blocks as `{open, close}` line numbers; an unclosed one runs to the end. */
function fencesOf(lines) {
  const fences = [];
  let fence = null;
  lines.forEach(({ text }, i) => {
    const mark = FENCE.exec(text)?.[2];
    if (!fence) {
      if (mark) fence = { open: i, mark };
    } else if (mark?.startsWith(fence.mark)) {
      fences.push({ ...fence, close: i });
      fence = null;
    }
  });
  if (fence) fences.push({ ...fence, close: lines.length });
  return fences;
}

/** Tables as `{head, last}` line numbers: a header row, a delimiter row and the rows under it. */
function tablesOf(lines, inFence) {
  const tables = [];
  for (let i = 1; i < lines.length; i++) {
    const delimiter = lines[i].text;
    if (inFence(i) || !delimiter.includes("|") || !DELIMITER_ROW.test(delimiter) || !lines[i - 1].text.includes("|")) continue;
    let last = i;
    while (lines[last + 1]?.text.includes("|")) last++;
    tables.push({ head: i - 1, last });
    i = last;
  }
  return tables;
}

/** Inline code, links and emphasis as `[start, contentStart, contentEnd, end]`, innermost first. */
function spansOf(source, lines, fences) {
  const chars = source.split("");
  const mask = (from, to) => chars.fill("x", from, to);
  for (const f of fences) mask(lines[f.open].start, lines[Math.min(f.close, lines.length - 1)].end);
  const spans = [];
  const find = (pattern, keepContent = true) => {
    for (const m of chars.join("").matchAll(pattern)) {
      if (/\n[ \t]*\n/.test(m[0])) continue;
      const [whole, open, content] = m;
      const span = [m.index, m.index + open.length, m.index + open.length + content.length, m.index + whole.length];
      spans.push(span);
      mask(span[0], span[1]);
      mask(span[2], span[3]);
      if (!keepContent) mask(span[1], span[2]);
    }
  };
  find(/(?<![\\`])(`+)(?!`)([\s\S]*?[^`])\1(?!`)/g, false);
  for (const m of chars.join("").matchAll(/\\[^\n]/g)) mask(m.index, m.index + 2);
  find(/(<)((?:https?|mailto):[^<>\s]*)>/g, false);
  find(/(!?\[)((?:[^[\]]|\[[^\]]*\])*)\](?:\((?:[^()\n]|\([^()\n]*\))*\)|\[[^\]\n]*\])/g);
  find(/(\*\*\*|___)(?=\S)([\s\S]*?\S)\1/g);
  find(/(\*\*|~~)(?=\S)([\s\S]*?\S)\1/g);
  find(/(?<!\w)(__)(?=\S)([\s\S]*?\S)__(?!\w)/g);
  find(/(\*)(?=[^\s*])([\s\S]*?[^\s*])\*/g);
  find(/(?<!\w)(_)(?=[^\s_])([\s\S]*?[^\s_])_(?!\w)/g);
  return spans.sort((a, b) => b[0] - a[0]);
}

const ITEM = /^[ \t]*(?:[-*+]|\d{1,9}[.)])[ \t]+/;
const OPENS = /^[ \t]*(?:#{1,6}[ \t]|>)/;

/** Inline Markdown as the words it shows. A link's destination is not shown, so it is left out. */
const inline = (text) => text.split(/(`+[^`]*`+)/).map((piece, i) => (i % 2 ? piece.replace(/^`+|`+$/g, "") : piece
  .replace(/!?\[((?:[^[\]]|\[[^\]]*\])*)\](?:\((?:[^()\n]|\([^()\n]*\))*\)|\[[^\]\n]*\])/g, "$1")
  .replace(/<((?:https?|mailto):[^<>\s]*)>/g, "$1")
  .replace(/(\*\*\*|___|\*\*|~~|__)(?=\S)([\s\S]*?\S)\1/g, "$2")
  .replace(/(?<!\\)\*(?=[^\s*])([^*]*[^\s*\\])\*/g, "$1")
  .replace(/(?<![\w\\])_(?=[^\s_])([^_]*[^\s_\\])_(?!\w)/g, "$1")
  .replace(/\\([!-/:-@[-`{-~])/g, "$1"))).join("");

/** The words a block of Markdown shows, to quote it. */
export function plainWords(source) {
  const out = [];
  let prose = [];
  let fence = null;
  const flush = () => {
    const bare = prose.map((line) => line.replace(/^[ \t]*(?:>[ \t]?)*[ \t]*(?:#{1,6}[ \t]+|[-*+][ \t]+(?:\[[ xX]\][ \t]+)?)?/, "")).join("\n");
    if (prose.length) out.push(inline(bare).replace(/[ \t]*\\?\n[ \t]*/g, " ").trim());
    prose = [];
  };
  for (const line of source.split("\n")) {
    const opened = FENCE.exec(line);
    if (fence) {
      if (opened?.[2].startsWith(fence.mark)) fence = null;
      else out.push(line.slice(Math.min(fence.indent, /^[ \t]*/.exec(line)[0].length)));
    } else if (opened) {
      flush();
      // A fence beside a list marker keeps the marker's number.
      prose = [opened[1]];
      if (opened[1].trim()) flush();
      prose = [];
      fence = { mark: opened[2], indent: opened[1].length };
    } else prose.push(line);
  }
  flush();
  return out.filter(Boolean).join("\n").trim();
}

const cells = (row) => row.replace(/^[ \t>]*\||\|[ \t]*$/g, "").split(/(?<!\\)\|/).map((cell) => plainWords(cell.trim())).join(" | ");

/**
 * The top-level blocks of `source` as `{start, end, points}`. A point is what can be picked for a
 * comment: a paragraph, heading, quote or code block as a whole, each item of a list and each row of
 * a table, with the Markdown to draw it (`source`) and the words to quote (`quote`).
 */
export function blocks(source) {
  const lines = linesOf(source);
  const fences = fencesOf(lines);
  const tables = tablesOf(lines, (i) => fences.some((f) => i > f.open && i < f.close));
  const blank = (i) => !lines[i]?.text.trim();
  const starts = (i) => fences.some((f) => f.open === i) || tables.some((t) => t.head === i) || ITEM.test(lines[i].text) || OPENS.test(lines[i].text);
  const slice = (from, to) => source.slice(lines[from].start, lines[to].end);
  const out = [];
  for (let i = 0; i < lines.length; i++) {
    if (blank(i)) continue;
    const fence = fences.find((f) => f.open === i);
    const table = tables.find((t) => t.head === i);
    let last = i;
    let points = null;
    let words = null;
    if (fence) last = Math.min(fence.close, lines.length - 1);
    else if (/^(?: {4}|\t)/.test(lines[i].text) && !ITEM.test(lines[i].text)) {
      while (last + 1 < lines.length && (blank(last + 1) || /^(?: {4}|\t)/.test(lines[last + 1].text))) last++;
      while (blank(last)) last--;
      words = slice(i, last).replace(/^(?: {4}|\t)/gm, "").trim();
    }
    else if (table) {
      last = table.last;
      const head = `${lines[i].text}\n${lines[i + 1].text}`;
      const rows = last > i + 1 ? Array.from({ length: last - i - 1 }, (_, n) => i + 2 + n) : [i];
      points = rows.map((n) => ({ source: n === i ? head : `${head}\n${lines[n].text}`, quote: cells(lines[n].text) }));
    } else if (ITEM.test(lines[i].text)) {
      const items = [i];
      for (let n = i + 1; n < lines.length; n++) {
        if (blank(n)) continue;
        const text = lines[n].text;
        if (fences.some((f) => n > f.open && n <= f.close)) {
          last = n;
          continue;
        }
        // After a blank line only another item or an indented line is still the list.
        if (!ITEM.test(text) && !/^[ \t]/.test(text) && (blank(n - 1) || starts(n))) break;
        if (ITEM.test(text)) items.push(n);
        last = n;
      }
      points = items.map((from, n) => {
        const indent = /^[ \t]*/.exec(lines[from].text)[0].length;
        const own = slice(from, (items[n + 1] ?? last + 1) - 1).trimEnd().split("\n")
          .map((line) => line.slice(Math.min(indent, /^[ \t]*/.exec(line)[0].length))).join("\n");
        return { source: own, quote: plainWords(own) };
      });
    } else if (/^[ \t]*>/.test(lines[i].text)) {
      while (last + 1 < lines.length && !blank(last + 1) && (/^[ \t]*>/.test(lines[last + 1].text) || !starts(last + 1))) last++;
    } else if (!/^[ \t]*#{1,6}[ \t]/.test(lines[i].text)) {
      while (last + 1 < lines.length && !blank(last + 1) && !starts(last + 1)) last++;
    }
    const own = slice(i, last);
    out.push({ start: lines[i].start, end: lines[last].end, points: points ?? [{ source: own, quote: words ?? plainWords(own) }] });
    i = last;
  }
  return out;
}

/**
 * `source` cut after each block that one of `entries` is about (`at` gives its offset), so that a
 * comment can be drawn under it: `{start, text, entries}` pieces. With no entries, one whole piece.
 */
export function segments(source, entries, at) {
  if (!entries.length) return [{ start: 0, text: source, entries: [] }];
  const all = blocks(source);
  const endOf = (entry) => (all.findLast((block) => block.start <= at(entry)) ?? all[0])?.end ?? source.length;
  const ends = [...new Set(entries.map(endOf))].sort((a, b) => a - b);
  if (ends.at(-1) < (all.at(-1)?.end ?? 0)) ends.push(source.length);
  let from = 0;
  return ends.map((end) => {
    const start = from + /^\n*/.exec(source.slice(from))[0].length;
    from = end;
    return { start, text: source.slice(start, end).replace(/\n+$/, ""), entries: entries.filter((entry) => endOf(entry) === end) };
  });
}

/** The source of `[start, end)` as Markdown that keeps the formatting of what was selected. */
export function markdownSlice(source, start, end) {
  let s = Math.max(0, start);
  let e = Math.min(source.length, end);
  while (s < e && /\s/.test(source[s])) s++;
  while (e > s && /\s/.test(source[e - 1])) e--;
  if (s >= e) return "";
  const lines = linesOf(source);
  const lineAt = (offset) => lines.findLastIndex((line) => line.start <= offset);
  const fences = fencesOf(lines);
  const first = lineAt(s);
  const last = lineAt(e - 1);
  const fenceAt = (i) => fences.find((f) => i > f.open && i < f.close);
  const startFence = fenceAt(first);
  const endFence = fenceAt(last);

  if (startFence && startFence === endFence) {
    const { open, close } = startFence;
    const lead = FENCE.exec(lines[open].text)[1];
    // A block in a list or a quote repeats that on every line.
    const bare = (text) => (text.startsWith(lead) ? text.slice(lead.length) : text.replace(/^(?:[ \t]*>)*[ \t]{0,3}/, ""));
    const whole = s <= lines[open + 1].start + lead.length && e >= lines[close - 1].end;
    if (whole) return source.slice(lines[open].start, lines[Math.min(close, lines.length - 1)].end);
    return source.slice(s, e).split("\n").map((text, i) => (i ? bare(text) : text)).join("\n");
  }

  const tables = tablesOf(lines, fenceAt);
  const tableAt = (i) => tables.find((t) => i >= t.head && i <= t.last);
  const startTable = tableAt(first);
  const endTable = tableAt(last);
  // A selection inside one cell is just words; past a cell it is rows, under their header.
  const oneCell = first === last && !/(?<!\\)\|/.test(source.slice(s, e));
  const rows = !oneCell;
  const spans = spansOf(source, lines, fences);
  let lead = "";
  let opening = "";
  let closing = "";

  if (rows && startTable) {
    const { head } = startTable;
    if (first >= head + 2) lead = `${lines[head].text}\n${lines[head + 1].text}\n`;
    s = lines[first >= head + 2 ? first : head].start;
  } else if (startFence) {
    lead = `${lines[startFence.open].text}\n`;
    s = lines[first].start;
  } else {
    for (const [open, from, to, close] of spans) {
      if (s <= open || s >= close) continue;
      if (s <= from) s = open;
      else if (s < to) opening = source.slice(open, from) + opening;
      else s = close;
    }
    const line = lines[lineAt(s)];
    const content = line.start + BLOCK_PREFIX.exec(line.text)[0].length;
    if (s <= content) {
      lead = source.slice(line.start, content);
      s = content;
    } else if (source.slice(s, e).includes("\n")) lead = source.slice(line.start, content);
  }

  if (rows && endTable) e = lines[Math.max(last, endTable.head + 1)].end;
  else if (endFence) {
    e = lines[last].end;
    const [, indent, mark] = FENCE.exec(lines[endFence.open].text);
    // A fence opened beside a list marker closes under it, not with a second marker.
    closing = `\n${indent.replace(/[^>\s]/g, " ")}${mark}`;
  } else {
    for (const [open, from, to, close] of spans) {
      if (e <= open || e >= close) continue;
      if (e <= from) e = open;
      else if (e < to) closing += source.slice(to, close);
      else e = close;
    }
  }
  return lead + opening + source.slice(s, e) + closing;
}
