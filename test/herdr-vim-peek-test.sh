#!/usr/bin/env bash
# The vim-peek Herdr link mod: which files a click means, what it runs, and the install script.
# The herdr module is faked; the existence check runs in a real shell against scratch files.
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

mkdir -p "$tmp/app/mods" "$tmp/run/node_modules/herdr" "$tmp/files/src dir" "$tmp/home"
HERDR_APP_HOME="$tmp/app" "$repo/herdr/install-vim-peek.sh" >/dev/null
for file in mod.json link.js main.js path.js; do
  cmp -s "$repo/herdr/mods/vim-peek/$file" "$tmp/app/mods/vim-peek/$file" || assertion_failed "$file not installed"
done

cp "$tmp/app/mods/vim-peek/"*.js "$tmp/run/"
printf '{"type":"module"}\n' > "$tmp/run/package.json"
printf '{"type":"module","main":"index.js"}\n' > "$tmp/run/node_modules/herdr/package.json"
cat > "$tmp/run/node_modules/herdr/index.js" <<'JS'
import { spawnSync } from "node:child_process";
export const calls = { exec: [], hc: [], overlays: [] };
export const live = {};
export async function exec(command, args, options) {
  calls.exec.push({ command, args, options });
  const done = spawnSync(command, args, { encoding: "utf8" });
  return { code: done.status, stdout: done.stdout, stderr: done.stderr };
}
export async function hc(args) {
  if (args[0] === "get") {
    const found = live[args[1]];
    return found ? { code: 0, stdout: JSON.stringify(found), stderr: "" } : { code: 3, stdout: "", stderr: "" };
  }
  calls.hc.push(args);
  return { code: 0, stdout: '{"address":"t9"}', stderr: "" };
}
export function openOverlay(spec) {
  calls.overlays.push(spec);
  return "o1";
}
JS
cat > "$tmp/run/test.js" <<'JS'
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { writeFileSync } from "node:fs";
import { calls, live } from "herdr";
import { candidates, dirname, peekName, vimArgv } from "./path.js";
import { handleLink } from "./link.js";

const file = (path, extra) => ({ kind: "file", raw: path, path, ...extra });
const remote = (raw, extra) => ({ kind: "file", raw, path: null, ...extra });
const paths = (link, cwd = "/w") => candidates(link, cwd).map((c) => [c.path, c.line, c.column]);

assert.deepEqual(paths({ kind: "url", raw: "https://x.test/a.js", url: "https://x.test/a.js" }), []);
assert.deepEqual(paths(remote("https://x.test/a.js")), []);
assert.deepEqual(paths(file("/a/b.json", { line: 3, column: 7 })), [["/a/b.json", 3, 7]]);
assert.deepEqual(paths(file("src/a.rs")), [["/w/src/a.rs", null, null]]);
assert.deepEqual(paths(remote("./src/a.rs:12:3")), [
  ["/w/src/a.rs:12:3", null, null],
  ["/w/src/a.rs", 12, 3],
]);
assert.deepEqual(paths(remote("/a.py:5-12")).at(-1), ["/a.py", 5, null]);
assert.deepEqual(paths(remote("/a.py#L5-L12")).at(-1), ["/a.py", 5, null]);
assert.deepEqual(paths(remote("~/a.md")), [["~/a.md", null, null]]);
assert.deepEqual(paths(remote("src/a.rs"), null), []);
assert.deepEqual(paths(remote("file://akmac/Users/a/My%20Notes.md#L4")), [["/Users/a/My Notes.md", 4, null]]);
for (const image of ["/a/shot.PNG", "/a/b.svg", "/a/c.jpeg", "/a/d.pdf"]) {
  assert.deepEqual(paths(file(image)), [], image);
  assert.deepEqual(paths(remote(`${image}:3`)), [], `${image}:3`);
}
assert.equal(dirname("/a"), "/");
assert.equal(dirname("/a/b c/d"), "/a/b c");
assert.deepEqual(vimArgv({ path: "/a", line: null, column: null }), ["vim", "--", "/a"]);
assert.deepEqual(vimArgv({ path: "/a", line: 4, column: null }), ["vim", "+call cursor(4,1)", "+normal! zz", "--", "/a"]);

for (const path of ["/a/README.md", "/a/$(x) y", `/a/${"long".repeat(20)}.rs`, "/a/---"]) {
  assert.match(peekName(path), /^[a-z0-9_-]{1,32}$/, path);
}
assert.notEqual(peekName("/a/x.js"), peekName("/b/x.js"));

const dir = process.argv[2];
const name = `${dir}/src dir/$(touch nope) 'q'.txt`;
writeFileSync(name, "x\n");
const source = { terminal: "t1", machine: null, cwd: `${dir}/src dir` };

assert.equal(await handleLink({ link: remote("gone.txt:2"), source }), "pass");
assert.equal(await handleLink({ link: remote("/a/shot.png"), source }), "pass");
assert.equal(await handleLink({ link: file(dir), source }), "pass", "a folder is not a file");
assert.equal(calls.hc.length, 0);
assert.equal(calls.overlays.length, 0);

assert.equal(await handleLink({ link: remote("$(touch nope) 'q'.txt:2:1"), source }), "handled");
const run = calls.hc[0];
assert.equal(run[run.indexOf("--cwd") + 1], `${dir}/src dir`);
assert.ok(run.includes("--rm") && run.includes("--outlive-parent") && !run.includes("--on"));
assert.equal(run[run.indexOf("--parent") + 1], "t1");
assert.deepEqual(run.slice(run.indexOf("--") + 1), ["vim", "+call cursor(2,1)", "+normal! zz", "--", name]);
assert.deepEqual(calls.overlays[0].layout.children[1].content, { terminal: "t9" });
assert.ok(!calls.overlays[0].modal, "a click outside hides it");
// The title names the machine the file is on, this computer included.
const titleOf = () => calls.overlays.at(-1).layout.children[0].content.props.title;
const here = spawnSync("hostname", ["-s"], { encoding: "utf8" }).stdout.trim();
assert.equal(titleOf(), `${here}: ${name}:2`);

// A second click shows the running vim instead of starting another.
live[peekName(name)] = { address: "t7", state: "live", argv: ["vim", "--", name] };
assert.equal(await handleLink({ link: remote("$(touch nope) 'q'.txt"), source }), "handled");
assert.equal(calls.hc.length, 1);
assert.deepEqual(calls.overlays.at(-1).layout.children[1].content, { terminal: "t7" });

process.env.HOME = dir;
writeFileSync(`${dir}/h.txt`, "x\n");
assert.equal(await handleLink({ link: remote("~/h.txt"), source: { ...source, machine: "akmac" } }), "handled");
assert.equal(calls.exec.at(-1).options.on, "akmac");
assert.equal(calls.hc[1][calls.hc[1].indexOf("--on") + 1], "akmac");
assert.equal(calls.hc[1].at(-1), `${dir}/h.txt`);
assert.equal(titleOf(), `akmac: ${dir}/h.txt`);
JS
(cd "$tmp/files" && node "$tmp/run/test.js" "$tmp/files")
[[ -z "$(find "$tmp/files" -name nope)" ]] || assertion_failed 'a path was run as shell text'

HERDR_APP_HOME="$tmp/app" "$repo/herdr/install-vim-peek.sh" remove >/dev/null
[[ ! -e "$tmp/app/mods/vim-peek" ]] || assertion_failed 'mod not removed'
if HERDR_APP_HOME="$tmp/none" "$repo/herdr/install-vim-peek.sh" 2>/dev/null; then
  assertion_failed 'installed into a missing app home'
fi
