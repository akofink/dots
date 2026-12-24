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
