// Hide helpers at every level. The shipped list draws all of an agent's helpers as one flat tree but
// folds only the top row; this folds the subtree of any helper that has its own. Below the top level
// helpers show until the person hides them: the layout's `helpers: folded` is about top rows. As on
// a top row, a helper below that needs you keeps every row above it open.
import { terminals } from "herdr";
import { busiest, helperChoices, saveHelperChoices } from "./hosts.js";

/** For an agent's helpers in the order the list draws them (a helper's own follow it, with more
 *  `lines`): the fold of each that has helpers, and the addresses a fold hides. */
export function planFolds(members, choices) {
  const folds = new Map();
  const hidden = new Set();
  members.forEach((kid, i) => {
    let end = i + 1;
    while (members[end]?.lines?.length > kid.lines?.length) end++;
    const below = members.slice(i + 1, end);
    if (!below.length) return;
    const { address } = kid.terminal;
    const forced = below.some((k) => k.status === "blocked");
    const folded = choices[address] === true && !forced;
    folds.set(address, { folded, forced, count: below.length, status: busiest(below) });
    if (folded) for (const k of below) hidden.add(k.terminal.address);
  });
  return { folds, hidden };
}

// Call after addHosts and addStates: they see the statuses and rows this leaves.
export function addFolds(AgentList) {
  const proto = AgentList.prototype;
  const { row, subRow } = proto;
  // Kept for a reload, as addHosts keeps its own.
  const base = (proto.withoutFolds ??= { rows: proto.rows, track: proto.track });

  // The list draws a top row and then its helpers' rows, so the row's members plan theirs.
  proto.row = function (t, a, names, members, ...rest) {
    const { folds, hidden } = planFolds(members, helperChoices());
    this.helperFolds = folds;
    this.hiddenHelpers = hidden;
    return row.call(this, t, a, names, members, ...rest);
  };

  proto.subRow = function (t, parent, kid, ...rest) {
    return this.hiddenHelpers?.has(kid.terminal.address) ? null : subRow.call(this, t, parent, kid, ...rest);
  };

  proto.rows = function (...args) {
    const rows = base.rows.apply(this, args);
    return Array.isArray(rows) ? rows.filter(Boolean) : rows;
  };

  // The shipped list forgets the fold of an address that is not a listed agent, which a helper
  // without a pane is not. Keep those of terminals still live.
  if (base.track) proto.track = function (...args) {
    const before = helperChoices();
    base.track.apply(this, args);
    const after = helperChoices();
    const live = new Set(terminals().filter((k) => k.state === "live").map((k) => k.address));
    const lost = Object.keys(before).filter((address) => !(address in after) && live.has(address));
    if (lost.length) saveHelperChoices({ ...after, ...Object.fromEntries(lost.map((a) => [a, before[a]])) });
  };
}
