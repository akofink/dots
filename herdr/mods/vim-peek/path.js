// Which files a clicked link may mean. No Herdr imports, so node can test it
// (test/herdr-vim-peek-test.sh). Whether a candidate exists is checked on its own machine.

// Left to the next handler and the usual opener: images, and documents vim cannot show.
const NOT_TEXT = /\.(png|jpe?g|gif|webp|bmp|tiff?|ico|icns|heic|heif|avif|svg|pdf|docx?|xlsx?|pptx?|zip|gz|tgz|xz|bz2|zst|7z|dmg|mp3|wav|mp4|mov|webm|mkv)$/i;
const FILE_URI = /^file:(?:\/\/[^/]*)?(\/[^?#]*)(?:#L(\d+)[-L\d]*)?/i;
// path:12, path:12:3, path:5-12, path#L5, path#L5-L12
const SUFFIX = /^(.+?)(?::(\d+)(?:-\d+|:(\d+))?|#L(\d+)(?:-L?\d+)?):?$/;

function decode(text) {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
}

/** [{path, line, column}] in the order to try them. path is absolute or starts with "~/". */
export function candidates(link, cwd) {
  if (link?.kind !== "file") return [];
  const found = [];
  const add = (path, line, column) => {
    if (!path || NOT_TEXT.test(path)) return;
    if (!path.startsWith("/") && !path.startsWith("~/")) {
      if (!cwd) return;
      path = `${cwd.replace(/\/$/, "")}/${path.replace(/^(\.\/)+/, "")}`;
    }
    found.push({ path, line: Number(line) || null, column: Number(column) || null });
  };

  // Herdr resolved and verified it (this machine only), with any suffix already split off.
  if (link.path) {
    add(link.path, link.line, link.column);
    return found;
  }

  // A remote or unresolved path: work from the text that was clicked.
  const raw = link.raw ?? "";
  const uri = raw.match(FILE_URI);
  if (uri) {
    add(decode(uri[1]), uri[2], null);
  } else if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(raw)) {
    // The literal text first: a file may really be named "log:12".
    const suffix = raw.match(SUFFIX);
    if (suffix && NOT_TEXT.test(suffix[1])) return found;
    add(raw, link.line, link.column);
    if (suffix) add(suffix[1], suffix[2] ?? suffix[4], suffix[3]);
  }
  return found;
}

/** A terminal name for the vim on a file, so a second click finds it. 1-32 of a-z 0-9 - _. */
export function peekName(path) {
  let hash = 0x811c9dc5;
  for (let i = 0; i < path.length; i++) hash = Math.imul(hash ^ path.charCodeAt(i), 0x01000193);
  const base = path.slice(path.lastIndexOf("/") + 1).toLowerCase().replace(/[^a-z0-9_]+/g, "-");
  return `peek-${base.replace(/^-+|-+$/g, "").slice(0, 18)}-${(hash >>> 0).toString(36)}`;
}

export function dirname(path) {
  return path.slice(0, path.lastIndexOf("/")) || "/";
}

export function vimArgv({ path, line, column }) {
  const jump = line ? [`+call cursor(${line},${column ?? 1})`, "+normal! zz"] : [];
  return ["vim", ...jump, "--", path];
}
