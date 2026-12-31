// A detached helper opens in the app's own peek window, whose header names no machine, and the app
// lets no layout or mod change it. So its row here opens the same window with our header on top: a
// copy of the shipped one (shipped-peek.js) with the machine before the name (main.js).

import { div } from "gpui-kit";
import { openOverlay, panes, setShared } from "herdr";

// The size of the app's peek and of its header.
export function openPeek(terminal, host) {
  const id = openOverlay({
    kind: "dialog",
    width: 0.8,
    height: 0.8,
    layout: {
      type: "column",
      children: [
        { type: "block", size: { px: 34 }, content: { mod: "agent-host", props: { part: "peek", terminal, host } } },
        { type: "block", content: { terminal } },
      ],
    },
  });
  // nav-history closes it by this id before it moves the focus behind it.
  setShared("agent-host.peek", id);
}

// Lays a hit area over a helper row that would open the app's peek. The shipped row goes to the pane
// of an agent that has one; every other helper row opens a peek.
export function withPeek(row, terminal, host, agent, tooltip) {
  if (agent && panes().some((p) => p.terminal === terminal)) return row;
  return row.relative().child(
    div()
      .id(`peek-${terminal}`)
      .absolute()
      .top(0)
      .left(0)
      .size_full()
      .cursor_pointer()
      .when(Boolean(tooltip), el => el.tooltip(tooltip))
      .on_click((_e, cx) => {
        cx.stop_propagation();
        openPeek(terminal, host);
      }),
  );
}
