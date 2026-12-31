// Puts the machine's name on the rows of the shipped Agents list. An address with a "/" names
// another machine; a bare one is this computer, named `list.host` once it is known.

const machineOf = (address, host) => (address.includes("/") ? address.split("/")[0] : host);

/** A terminal with its machine before the name it is shown by. */
export function named(k, host) {
  const machine = machineOf(k.address, host);
  if (!machine) return k;
  return { ...k, name: `${machine} · ${k.name || k.template || k.program?.name || k.address}` };
}

// `peek` is peek.js's withPeek: it takes a helper's row and gives it our window. It defaults to the
// row as it is, for a main.js from before the parameter that the app reloads beside this file.
export function addHosts(AgentList, peek = (row) => row) {
  const proto = AgentList.prototype;
  // Kept on the prototype: a reload must wrap the shipped methods again, not the last wrappers.
  const base = (proto.withoutHosts ??= { row: proto.row, subRow: proto.subRow });

  // A top row of another machine already shows its name; only this computer's rows lack one.
  proto.row = function (t, a, names, members, now, byPriority, ...rest) {
    if (this.host && !a.address.includes("/")) {
      const tag = (text) => (text ? `${this.host} · ${text}` : this.host);
      // As the shipped row picks its title.
      if (byPriority || a.pinned) a = { ...a, space_name: tag(a.space_name || names.label) };
      else {
        const title = names.detail ?? (/^\d+$/.test(names.label) ? a.program?.name || names.label : names.label);
        names = { ...names, detail: tag(title) };
      }
    }
    return base.row.call(this, t, a, names, members, now, byPriority, ...rest);
  };

  // Helper rows, detached ones included, show only a name. The machine goes first: a long name is
  // cut at its end.
  proto.subRow = function (t, parent, kid, shown, listed, ...rest) {
    const k = kid.terminal;
    const row = base.subRow.call(this, t, parent, { ...kid, terminal: named(k, this.host) }, shown, listed, ...rest);
    return peek(row, k.address, this.host, Boolean(listed?.has(k.address)));
  };
}

// The shipped list keeps ages and folds in its own mod's localStorage, which this mod cannot see
// through that API. Take them over once, so switching to this mod folds nothing and restarts no age.
// `stores` are the parsed files of the app's data/sheet-side.
export function carryOver(list, stores, storage) {
  const read = (text) => {
    try {
      const value = JSON.parse(text ?? "{}");
      return value && typeof value === "object" ? value : {};
    } catch { return {}; }
  };
  for (const store of stores) {
    Object.assign(list.changed, read(store["agents.changed"]));
    if (store["helpers.folded"]) {
      const mine = read(storage.getItem("helpers.folded"));
      storage.setItem("helpers.folded", JSON.stringify({ ...read(store["helpers.folded"]), ...mine }));
    }
    if (store["idle.open"] !== undefined) {
      storage.setItem("idle.open", store["idle.open"]);
      list.idleOpen = store["idle.open"] === "true";
    }
  }
  storage.setItem("agents.changed", JSON.stringify(list.changed));
}
