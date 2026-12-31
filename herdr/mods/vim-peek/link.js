// Ctrl/Cmd-click a file link: vim on the machine that has the file, as a child of the terminal
// that showed the link, in a dialog. A click outside hides the dialog and vim keeps running:
// the same link, or the agent's helper list, brings it back. When vim exits the dialog closes
// itself and --rm removes the terminal.

import { exec, hc, openOverlay } from "herdr";
import { candidates, dirname, peekName, vimArgv } from "./path.js";

// Prints the index and full path of the first argument that is a file. Paths are
// arguments, never shell text.
const FIND = `i=0
for p; do
  case $p in "~/"*) p=$HOME/\${p#??} ;; esac
  if [ -f "$p" ]; then printf '%s\\n%s' "$i" "$p"; exit 0; fi
  i=$((i + 1))
done
exit 1`;

/** The address of a vim this mod already runs on the file, or null. */
async function running(name, path) {
  const got = await hc(["get", name]);
  if (got.code !== 0) return null;
  const t = JSON.parse(got.stdout);
  return t.state === "live" && t.argv?.at(-1) === path ? t.address : null;
}

/** This computer's name, as the Agents list gives it, or null. */
async function thisComputer() {
  try {
    const result = await exec("hostname", ["-s"]);
    return result.code === 0 ? result.stdout.trim() || null : null;
  } catch {
    return null;
  }
}

async function start(name, target, { machine, terminal }) {
  const started = await hc([
    "run", "--bg", "--rm", "--no-notify", "--json",
    // Listed under that terminal, but unsaved text must not die with it.
    "--parent", terminal, "--outlive-parent",
    "--name", name,
    "--label", "mod=vim-peek",
    ...(machine ? ["--on", machine] : []),
    "--cwd", dirname(target.path),
    "--", ...vimArgv(target),
  ]);
  if (started.code !== 0) throw new Error(`vim-peek: hc run failed: ${started.stderr || started.stdout}`);
  return JSON.parse(started.stdout).address;
}

export async function handleLink({ link, source }) {
  const targets = candidates(link, source.cwd);
  if (!targets.length) return "pass";

  const on = source.machine;
  const found = await exec("sh", ["-c", FIND, "sh", ...targets.map((t) => t.path)], { on });
  if (found.code !== 0) return "pass";
  const newline = found.stdout.indexOf("\n");
  const target = { ...targets[Number(found.stdout.slice(0, newline))], path: found.stdout.slice(newline + 1) };

  const name = peekName(target.path);
  const terminal =
    (await running(on ? `${on}/${name}` : name, target.path)) ?? (await start(name, target, source));

  const host = on ?? (await thisComputer());
  const title = `${host ? `${host}: ` : ""}${target.path}${target.line ? `:${target.line}` : ""}`;
  // A dialog, not a window: only a dialog takes the keyboard when it opens. A window
  // would be draggable, but typing would still reach the terminal that was clicked.
  openOverlay({
    kind: "dialog",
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
