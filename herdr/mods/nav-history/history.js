// The visit history as plain data: `entries` are terminal addresses, oldest first, and `at` is the
// one the last visit or jump landed on. Nothing here touches the app.

export const DWELL_MS = 500;
export const LIMIT = 50;

export const empty = () => ({ entries: [], at: -1 });

/** A terminal stayed in focus: it becomes the newest entry and the forward ones are dropped. */
export function visit(history, address) {
  if (history.entries[history.at] === address) return history;
  const entries = [...history.entries.slice(0, history.at + 1), address].slice(-LIMIT);
  return { entries, at: entries.length - 1 };
}

/** Takes closed terminals out and collapses the duplicates that leaves side by side. */
export function prune(history, closed) {
  if (!history.entries.some(closed)) return history;
  const entries = [];
  let at = -1;
  history.entries.forEach((address, index) => {
    if (!closed(address) && entries[entries.length - 1] !== address) entries.push(address);
    if (index === history.at) at = entries.length - 1;
  });
  return { entries, at };
}

/**
 * Where one direction can go, nearest first. `current` is the terminal in focus, which is never a
 * target; while it has not been counted yet, the entry at `at` is still behind it.
 */
export function targets(history, current, direction, skip = () => false) {
  const { entries, at } = history;
  const all = entries.map((address, index) => ({ address, index }));
  const side = direction === "forward"
    ? all.slice(at + 1)
    : all.slice(0, entries[at] === current ? Math.max(at, 0) : at + 1).reverse();
  // Skipped entries stay in the history, so the same terminal can end up side by side here.
  return side.filter((t) => t.address !== current && !skip(t.address))
    .filter((t, i, list) => t.address !== list[i - 1]?.address);
}

export const moveTo = (history, index) => ({ entries: history.entries, at: index });

export const machineOf = (address) => (address.includes("/") ? address.slice(0, address.indexOf("/")) : null);

const clean = (title) => (title ?? "").replace(/^[^\p{L}\p{N}~/]+/u, "").trim();

/** What a menu row calls a terminal: an agent's pane or tab name, else its title, and its space. */
export function describe(address, { agents, panes, terminals, spaces }) {
  const agent = agents.find((a) => a.address === address);
  if (agent) {
    const tab = /^\d*$/.test(agent.tab_name ?? "") ? "" : agent.tab_name;
    const title = clean(agent.title);
    const name = agent.pane_name || tab || title || agent.program?.name || address;
    return { name, detail: [agent.space_name, title === name ? "" : title].filter(Boolean).join(" · ") };
  }
  const terminal = terminals.find((t) => t.address === address);
  const pane = panes.find((p) => p.terminal === address);
  const space = spaces.find((s) => (s.tabs ?? []).some((c) => c.id === pane?.tab));
  const name = pane?.name || terminal?.name || clean(pane?.title) || terminal?.program?.name || address;
  return { name, detail: space?.name ?? "" };
}

export function findNode(node, id) {
  if (!node || node.id === id) return node ?? null;
  for (const child of node.children ?? []) {
    const found = findNode(child, id);
    if (found) return found;
  }
  return null;
}

/** Room for the macOS window buttons when the sidebar leaves them over this block. */
export function lightsPadding(root, window, zoom) {
  if (window?.platform !== "macos" || window.titlebar !== "none" || window.fullscreen || !root?.traffic_lights) return 0;
  const sidebar = findNode(root, "sidebar");
  const covered = !sidebar || sidebar.hidden ? 0 : sidebar.size?.px ?? 0;
  return Math.max(0, Math.ceil((root.traffic_lights[0] + 64) / (zoom || 1) - covered));
}
