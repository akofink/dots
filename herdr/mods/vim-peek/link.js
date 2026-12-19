// Ctrl/Cmd-click a file link: vim on the machine that has the file, in a modal dialog.
// The dialog closes itself when vim exits, and --rm then removes the terminal.

import { exec, hc, openOverlay } from "herdr";
import { candidates, dirname, vimArgv } from "./path.js";

// Prints the index and full path of the first argument that is a file. Paths are
// arguments, never shell text.
const FIND = `i=0
for p; do
  case $p in "~/"*) p=$HOME/\${p#??} ;; esac
  if [ -f "$p" ]; then printf '%s\\n%s' "$i" "$p"; exit 0; fi
  i=$((i + 1))
done
exit 1`;

export async function handleLink({ link, source }) {
  const targets = candidates(link, source.cwd);
  if (!targets.length) return "pass";

  const on = source.machine;
  const found = await exec("sh", ["-c", FIND, "sh", ...targets.map((t) => t.path)], { on });
  if (found.code !== 0) return "pass";
  const newline = found.stdout.indexOf("\n");
  const target = { ...targets[Number(found.stdout.slice(0, newline))], path: found.stdout.slice(newline + 1) };

  const started = await hc([
    "run", "--bg", "--rm", "--no-parent", "--no-notify", "--json",
    "--label", "mod=vim-peek",
    ...(on ? ["--on", on] : []),
    "--cwd", dirname(target.path),
    "--", ...vimArgv(target),
  ]);
  if (started.code !== 0) throw new Error(`vim-peek: hc run failed: ${started.stderr || started.stdout}`);
  const terminal = JSON.parse(started.stdout).address;

  const title = `${on ? `${on}: ` : ""}${target.path}${target.line ? `:${target.line}` : ""}`;
  // A dialog, not a window: only a dialog takes the keyboard when it opens. A window
  // would be draggable, but typing would still reach the terminal that was clicked.
  openOverlay({
    kind: "dialog",
    modal: true, // a click beside it must not hide a running vim
    width: 0.85,
    height: 0.85,
    layout: {
      type: "column",
      children: [
        { type: "block", size: { px: 28 }, content: { mod: "vim-peek", props: { terminal, title } } },
        { type: "block", content: { terminal } },
      ],
    },
  });
  return "handled";
}
