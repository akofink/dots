#!/usr/bin/env bash
# The resources Herdr mod: the collector script against made-up /proc files and macOS tools and once
# on this computer, the rules (stats.js), the button and panel against a fake app under Node, and its
# install and layout nodes. Nothing reaches a real app or another machine.
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/run/node_modules/herdr" "$tmp/run/node_modules/gpui-kit" "$tmp/run/node_modules/gpui-base" \
  "$tmp/fake" "$tmp/proc/sys/kernel" "$tmp/proc/sys/fs/binfmt_misc" "$tmp/mac" "$tmp/c/Windows/System32/WindowsPowerShell/v1.0"

cp "$repo"/herdr/mods/resources/*.js "$tmp/run/"
printf '{"type":"module"}\n' > "$tmp/run/package.json"
for name in herdr gpui-kit gpui-base; do
  printf '{"type":"module","main":"index.js"}\n' > "$tmp/run/node_modules/$name/package.json"
done

# A Linux machine under WSL, and a Mac.
echo lin > "$tmp/proc/sys/kernel/hostname"
echo '6.6.1-microsoft-standard-WSL2' > "$tmp/proc/sys/kernel/osrelease"
printf 'cpu  100 0 50 800 50 0 0 0 7 0\ncpu0 1 0 0 0\ncpu1 1 0 0 0\nintr 1\n' > "$tmp/proc/stat"
echo '0.50 0.40 0.30 1/100 42' > "$tmp/proc/loadavg"
printf 'MemTotal:  8000 kB\nMemFree:  1000 kB\nMemAvailable:  6000 kB\nCached: 4000 kB\nSwapTotal: 100 kB\nSwapFree: 40 kB\n' > "$tmp/proc/meminfo"
cat > "$tmp/mac/uname" <<'SH'
#!/bin/sh
[ "$1" = -s ] && echo Darwin || echo mac.local
SH
cat > "$tmp/mac/sysctl" <<'SH'
#!/bin/sh
printf 'hw.ncpu: 8\nhw.memsize: 17179869184\nvm.loadavg: { 1.50 1.25 1.00 }\n'
printf 'vm.swapusage: total = 2048.00M  used = 512.00M  free = 1536.00M  (encrypted)\n'
SH
cat > "$tmp/mac/vm_stat" <<'SH'
#!/bin/sh
cat <<'OUT'
Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                    1000.
Pages wired down:                               300.
Pages purgeable:                                100.
File-backed pages:                             5000.
Anonymous pages:                                600.
Pages stored in compressor:                    9000.
Pages occupied by compressor:                   200.
OUT
SH
cat > "$tmp/mac/iostat" <<'SH'
#!/bin/sh
printf '      cpu    load average\n us sy id   1m   5m   15m\n 50 10 40  1.50 1.25 1.00\n  9  4 87  1.50 1.25 1.00\n'
SH
chmod +x "$tmp/mac"/*

# Windows as WSL shows it: interop registered, C: mounted, and made-up PowerShell and typeperf that
# log each start. A German Windows: other counter names and a decimal comma.
echo enabled > "$tmp/proc/sys/fs/binfmt_misc/WSLInterop"
printf 'rootfs / ext4 rw 0 0\nC:\\134 %s 9p rw 0 0\n' "$tmp/c" > "$tmp/proc/mounts"
cat > "$tmp/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe" <<'SH'
#!/bin/sh
echo powershell >> "$WINLOG"
printf 'win_total 1000000\r\nwin_cores 12\r\nwin_cpu \\Prozessor(_Total)\\Prozessorzeit (%%)\r\nwin_mem \\Arbeitsspeicher\\Verfügbare Bytes\r\n'
SH
cat > "$tmp/c/Windows/System32/typeperf.exe" <<'SH'
#!/bin/sh
echo "typeperf $*" >> "$WINLOG"
printf '\r\n"(PDH-CSV 4.0)","\\\\PC\\cpu","\\\\PC\\mem"\r\n"12/30/2026 22:39:28.099","9,5","250000,000000"\r\nDer Befehl wurde erfolgreich ausgefuehrt.\r\n'
SH
chmod +x "$tmp/c/Windows/System32/typeperf.exe" "$tmp/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"

cat > "$tmp/run/node_modules/gpui-kit/index.js" <<'JS'
export class View {}
export function element(kind, ...first) {
  const node = { kind, first, calls: [] };
  const proxy = new Proxy(node, {
    get(target, name) {
      if (name in target) return target[name];
      if (name === "then") return undefined;
      return (...args) => {
        if (name === "when") return args[0] ? args[1](proxy) : proxy;
        target.calls.push([name, args]);
        return proxy;
      };
    },
  });
  return proxy;
}
export const div = () => element("div");
export const svg = (path) => element("svg", path);
export const PathBuilder = { stroke: (width) => element("path", width) };
JS
cat > "$tmp/run/node_modules/gpui-base/index.js" <<'JS'
import { element } from "gpui-kit";
export const v_flex = () => element("v_flex");
export const h_flex = () => element("h_flex");
JS
cat > "$tmp/run/node_modules/herdr/index.js" <<'JS'
export const app = { machines: [], layout: null, props: null, shared: {}, execs: [], runs: [], commands: [],
  visible: true, checking: false };
export const machines = () => app.machines;
export const layout = () => app.layout;
export const props = () => app.props;
export const theme = () => ({});
export const window = () => (app.checking ? null : { visible: app.visible });
export const checking = () => app.checking;
export const shared = (key) => app.shared[key] ?? null;
export const setShared = (key, value) => { app.shared[key] = value; };
export const run = (name, args) => app.runs.push([name, args]);
export const exec = (command, args, options) =>
  new Promise((resolve, reject) => app.execs.push({ command, args, options, resolve, reject }));
export const nextCommand = () => new Promise((resolve) => app.commands.push(resolve));
JS

cat > "$tmp/run/test.js" <<'JS'
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { app } from "herdr";
import * as s from "./stats.js";
import Resources from "./main.js";

const sh = (script, path, ...args) =>
  execFileSync("sh", ["-c", script, "sh", ...args], { encoding: "utf8", env: { ...process.env, PATH: path ?? process.env.PATH } });

// The script: Linux from made-up /proc files.
const fake = s.SCRIPT.replaceAll("/proc/", `${process.env.PROC}/`);
const linux = s.parse(sh(fake));
assert.deepEqual(linux, {
  os: "linux", host: "lin", wsl: true, cores: 2, load: [0.5, 0.4, 0.3], ticks: { busy: 150, total: 1000 }, cpu: null,
  memory: { used: 2000 * 1024, total: 8000 * 1024 }, cache: 5000 * 1024, swap: { used: 60 * 1024, total: 100 * 1024 }, win: null, info: null,
});

// Windows, through made-up PowerShell and typeperf.
const starts = () => { const got = existsSync(process.env.WINLOG) ? readFileSync(process.env.WINLOG, "utf8").trim().split("\n") : []; rmSync(process.env.WINLOG, { force: true }); return got; };
assert.deepEqual(starts(), [], "no mode, no Windows program");
sh(fake, undefined, "off");
assert.deepEqual(starts(), []);
const names = ["\\Prozessor(_Total)\\Prozessorzeit (%)", "\\Arbeitsspeicher\\Verfügbare Bytes"];
const first = s.parse(sh(fake, undefined, "info"));
assert.deepEqual(first.info, { total: 1000000, cores: 12, cpuName: names[0], memName: names[1] });
assert.deepEqual(first.win, { cpu: 9.5, available: 250000 });
assert.deepEqual(starts(), ["powershell", `typeperf ${names.join(" ")} -sc 1`]);
const next = s.parse(sh(fake, undefined, "read", ...names));
assert.deepEqual([next.win, next.info], [first.win, null]);
assert.deepEqual(starts(), [`typeperf ${names.join(" ")} -sc 1`], "PowerShell only once");
// No interop, a Windows program that fails or hangs: the WSL reading still comes, without an error.
const bare = (script) => { const r = s.parse(sh(script, undefined, "info")); assert.ok(r.memory && !r.win && !r.info); starts(); };
bare(fake.replaceAll("WSLInterop", "NoInterop"));
bare(fake.replaceAll("-qx enabled", "-qx disabled"));
bare(fake.replaceAll("powershell.exe", "gone.exe"));
const ps = `${process.env.WIN}/Windows/System32/WindowsPowerShell/v1.0/powershell.exe`;
writeFileSync(ps.replace("powershell.exe", "hang.exe"), "#!/bin/sh\nexec sleep 30\n", { mode: 0o755 });
const before = Date.now();
bare(fake.replaceAll("powershell.exe", "hang.exe").replace("-s KILL 4", "-s KILL 0.5"));
assert.ok(Date.now() - before < 3000, "a hung program is ended");
const limits = [...s.SCRIPT.matchAll(/timeout -s KILL (\d+)/g)].map((x) => Number(x[1]));
assert.ok(limits.length === 2 && (limits[0] + limits[1]) * 1000 < s.TIMEOUT_MS, "Windows cannot outlast the whole reading");
// macOS from made-up tools: anonymous - purgeable + wired + compressor, and iostat's second sample.
const mac = s.parse(sh(s.SCRIPT.replace("[ -r /proc/meminfo ]", "false"), `${process.env.MAC}:${process.env.PATH}`));
assert.deepEqual(mac, {
  os: "darwin", host: "mac", wsl: false, cores: 8, load: [1.5, 1.25, 1], ticks: null, cpu: 13,
  memory: { used: 1000 * 16384, total: 17179869184 }, cache: null, swap: { used: 512 * 2 ** 20, total: 2048 * 2 ** 20 }, win: null, info: null,
});
// And once for real, on whatever runs the test.
const here = s.parse(sh(s.SCRIPT));
assert.ok(here && here.cores > 0 && here.memory.used > 0 && here.memory.used < here.memory.total, JSON.stringify(here));
assert.ok(here.cpu !== null || here.ticks, "a CPU reading or counters");
assert.ok(!/\brm\b|sudo|>[^&=]|\bkill\b/.test(s.SCRIPT.replace(/>&2|2>\/dev\/null|\$n = @\{[^}]*\}/g, "")), "the script only reads");

assert.equal(s.parse(""), null);
assert.equal(s.parse("os linux\ncpu_ticks 1 2\n"), null, "no memory figure, no reading");

// CPU is the difference between two readings; the first asks again soon.
const m = s.machine("box");
const reading = (busy, total) => ({ ...linux, ticks: { busy, total } });
s.succeeded(m, reading(100, 1000), 0, 100);
assert.deepEqual([m.cpu, m.cpuHistory, m.nextAt], [null, [], 100 + s.TICK_MS]);
s.succeeded(m, reading(150, 1200), 1100, 1200);
assert.deepEqual([m.cpu, m.cpuHistory, m.memory, m.nextAt], [25, [25], 25, 1100 + s.INTERVAL_MS]);
s.succeeded(m, reading(150, 1200), 6100, 6200);
assert.deepEqual([m.cpu, m.nextAt], [25, 6100 + s.INTERVAL_MS], "no time passed on the machine: keep it, no rush");
// After a long gap the old counters and history are dropped, not averaged over.
s.succeeded(m, reading(900, 9000), 500000, 500100);
assert.deepEqual([m.cpu, m.cpuHistory, m.memoryHistory.length], [null, [], 1]);
for (let i = 1; i <= s.HISTORY + 5; i++) s.succeeded(m, reading(900 + i, 9000 + 10 * i), 500000 + i, 500100 + i);
assert.equal(m.cpuHistory.length, s.HISTORY);

// A slow machine is not asked twice; a failing one less and less often.
const slow = s.machine("slow");
assert.ok(s.due(slow, 10));
s.started(slow, 10);
assert.ok(!s.due(slow, 10 + s.TIMEOUT_MS), "still out");
assert.ok(s.due(slow, 10 + s.TIMEOUT_MS + 2000), "a cancelled try expires");
const waits = [];
for (let i = 0; i < 6; i++) { s.failed(slow, "x\nssh: no route\n", 0); waits.push(slow.nextAt); }
assert.deepEqual(waits, [5000, 10000, 20000, 40000, 60000, 60000]);
assert.equal(slow.error, "ssh: no route");

const known = new Map();
const list = (layout) => [{ name: null, layout: "ready" }, { name: "zed", layout: "ready" }, { name: "ab", layout }];
assert.deepEqual(s.follow(known, list("unavailable")).map((x) => [x.name, x.state]),
  [[null, "ready"], ["ab", "unavailable"], ["zed", "ready"]]);
assert.ok(!s.due(known.get("ab"), 1e9), "an unreachable machine is not asked");
s.failed(known.get("ab"), "gone", 1000);
s.follow(known, list("ready"));
assert.ok(s.due(known.get("ab"), 0) && known.get("ab").error === null, "back: asked at once");
s.follow(known, [{ name: "zed", layout: "ready" }]);
assert.deepEqual([...known.keys()], ["", "zed"], "a removed machine goes; this computer stays unlisted or not");

const tree = (panel, extra = {}) => ({ id: "root", children: [{ id: "sheet", ...extra, children: [{ id: "resources", ...panel }] }] });
assert.ok(s.visible(tree({}), "resources"));
assert.ok(!s.visible(tree({ hidden: true }), "resources"));
assert.ok(!s.visible(tree({}, { hidden: true }), "resources"));
assert.ok(!s.visible(tree({}, { type: "stack", active: "other" }), "resources"));
assert.ok(!s.visible(null, "resources"));

assert.deepEqual([null, 79, 80, 95].map(s.level), [null, null, "high", "very high"]);
assert.equal(s.sizeText({ used: 12.34 * 2 ** 30, total: 16 * 2 ** 30 }), "12.3 / 16 GB");
const line = s.points([0, 100]);
assert.deepEqual([line[1][0], line[0][1], line[1][1]], [100, 96, 4]);

const shown = s.card(Object.assign(s.machine(null), { reading: linux, at: 1000, cpu: 12, memory: 25 }), 2000);
assert.deepEqual([shown.label, shown.tags, shown.problem, shown.cpu, shown.memory], ["lin", ["this computer", "WSL VM"], null, 12, 25]);
assert.ok(shown.detail.some((d) => d.includes("not Windows'")) && shown.detail.some((d) => d.startsWith("2 cores · load 0.50")));
const old = s.card(Object.assign(s.machine("box"), { reading: linux, at: 0, cpu: 12, memory: 25 }), 10 * s.STALE_MS);
assert.deepEqual([old.cpu, old.memory, old.problem.title], [null, null, "Reading…"], "no stale figures");
const lost = s.card(Object.assign(s.machine("box"), { reading: linux, at: 0, cpu: 12, state: "unavailable" }), 120000);
assert.deepEqual([lost.cpu, lost.problem], [null, { title: "Unreachable", detail: "Last reading 2m ago" }]);

// A WSL card says how much is cache; MemAvailable below MemFree is no cache, not a negative one.
const meminfo = readFileSync(`${process.env.PROC}/meminfo`, "utf8");
writeFileSync(`${process.env.PROC}/meminfo`, meminfo.replace(/MemFree: +1000/, "MemFree: 7000"));
assert.equal(s.parse(sh(fake)).cache, 0);
writeFileSync(`${process.env.PROC}/meminfo`, meminfo.replace(/MemFree:.*\n/, ""));
const uncached = s.parse(sh(fake));
assert.deepEqual([uncached.cache, uncached.memory], [null, linux.memory]);
writeFileSync(`${process.env.PROC}/meminfo`, meminfo);
const gb = 2 ** 30;
const sized = { ...linux, memory: { used: 1.7 * gb, total: 31.2 * gb }, cache: 18 * gb };
const carded = (reading, at = 1000) => s.card(Object.assign(s.machine("box"), { reading, at, cpu: 12, memory: 25 }), 2000);
assert.equal(carded(sized).cache, "WSL: 1.7 GB used + 18 GB cache");
assert.equal(carded(sized, -s.STALE_MS).cache, null, "no stale figure");
const missing = carded(uncached);
assert.deepEqual([missing.cache, missing.memory, missing.size === null], [null, 25, false]);
const { cache: _, ...kept } = sized;
assert.equal(carded(kept).cache, null, "a reading kept from before this version");
assert.equal(carded({ ...sized, wsl: false }).cache, null, "plain Linux");
assert.deepEqual(carded({ ...sized, wsl: false }), carded({ ...uncached, wsl: false, memory: sized.memory }), "plain Linux unchanged");

// A WSL machine: Windows takes the main figures, the VM's go below, and each is told apart.
const pc = s.machine("winbox");
assert.deepEqual(s.windowsArgs(pc, 0), ["info"]);
s.succeeded(pc, { ...first, ticks: { busy: 100, total: 1000 } }, 0, 100, "info");
assert.deepEqual(s.windowsArgs(pc, 200), ["read", ...names]);
let both = s.card(pc, 200);
assert.deepEqual([both.tags, both.cpu, both.memory, both.size], [["Windows"], 9.5, 75, "0 / 0 GB"]);
assert.deepEqual(both.vm, { cpu: null, memory: 25, total: 8000 * 1024 });
assert.equal(both.cache, s.cacheText(2000 * 1024, 5000 * 1024), "shown below the VM's figures too");
assert.deepEqual([both.cpuHistory, both.memoryHistory], [[9.5], [75]]);
assert.ok(both.detail[0] === "Windows: 12 logical processors" && both.detail[1].startsWith("WSL VM: 2 cores"), both.detail.join("|"));
// One missed answer keeps the figures while they are fresh; Windows is asked less and less often.
s.succeeded(pc, linux, 5000, 5100, "read");
assert.deepEqual([s.card(pc, 5200).cpu, pc.winNextAt, s.windowsArgs(pc, 5200)], [9.5, 5100 + s.INTERVAL_MS, ["off"]]);
s.succeeded(pc, linux, 7000, 7100, "off");
assert.equal(pc.winFails, 1, "not asked, not a failure");
const waited = [];
for (let i = 0; i < 8; i++) { s.succeeded(pc, linux, 0, 0, "read"); waited.push(pc.winNextAt); }
assert.equal(waited.at(-1), s.WINDOWS_MAX_WAIT_MS);
// Old Windows figures are dropped: the card is the WSL one again, under its old label.
s.succeeded(pc, linux, s.STALE_MS + 1000, s.STALE_MS + 1000, "off");
both = s.card(pc, s.STALE_MS + 1100);
assert.deepEqual([both.tags, both.vm, both.memory], [["WSL VM"], null, 25]);
assert.ok(both.detail.some((d) => d.includes("not Windows'")));
s.succeeded(pc, next, 100000, 100100, "read");
assert.deepEqual([pc.winFails, pc.winNextAt, pc.winCpuHistory], [0, 0, [9.5]], "back, with a new history");
// A machine that vanishes and returns: nothing shown meanwhile, then everything is asked again.
const listed = (layout) => [{ name: "winbox", layout }];
const around = new Map([["winbox", pc]]);
pc.winNextAt = 1e12;
s.follow(around, listed("unavailable"));
assert.deepEqual([s.card(pc, 100200).cpu, s.card(pc, 100200).vm, s.card(pc, 100200).problem.title], [null, null, "Unreachable"]);
s.follow(around, listed("ready"));
assert.deepEqual([pc.info, pc.win, pc.winCpuHistory, s.windowsArgs(pc, 100300)], [null, null, [], ["info"]]);

// A record kept from before this version, as a reload leaves it.
const older = s.machine("winbox");
for (const key of ["info", "win", "winCpuHistory", "winMemoryHistory", "winFails", "winNextAt"]) delete older[key];
older.at = 50;
const [, upgraded] = s.follow(new Map([["winbox", older]]), listed("ready"));
assert.deepEqual([upgraded === older, upgraded.at, upgraded.winCpuHistory, s.windowsArgs(upgraded, 100)], [true, 50, [], ["info"]]);
s.succeeded(upgraded, first, 0, 100, "info");
assert.equal(upgraded.win.cpu, 9.5);

// The mod. Timers run only when the test ticks them.
const timers = new Set();
const cx = {
  notify() {},
  spawn(body) { body(cx); },
  timer: { every(ms, handler) { assert.equal(ms, s.TICK_MS); const t = { handler, cancel: () => timers.delete(t) }; timers.add(t); return t; } },
};
const tick = () => { for (const t of [...timers]) t.handler(cx); };
const painted = [];
globalThis.window = { paint_path: (path, color) => { painted.push(path); return { calls: [], absolute() { return this; }, top() { return this; }, left() { return this; }, size_full() { return this; } }; } };
const settle = () => new Promise((resolve) => setImmediate(resolve));
const text = (node) => {
  if (typeof node === "string") return node;
  if (!node?.calls) return "";
  return node.calls.filter(([n]) => n === "child" || n === "children").flatMap(([, a]) => [a[0]].flat()).map(text).join(" ");
};
const find = (node, id) => {
  if (!node?.calls) return null;
  if (node.calls.some(([n, a]) => n === "id" && a[0] === id)) return node;
  for (const [n, a] of node.calls) {
    if (n !== "child" && n !== "children") continue;
    for (const child of [a[0]].flat()) { const found = find(child, id); if (found) return found; }
  }
  return null;
};
const handler = (node, name) => node.calls.find(([n]) => n === name)[1][0];
const view = (part) => { app.props = { part }; const v = new Resources(); v.init(undefined, cx); return v; };

const block = { id: "resources", hidden: true };
app.layout = { id: "root", children: [block] };
app.machines = [{ name: null, layout: "ready" }, { name: "pi", layout: "ready" }, { name: "off", layout: "unavailable" }];

// `herdr-app check`: nothing starts and nothing is changed.
app.checking = true;
for (const part of ["chip", "panel"]) view(part).render(cx);
assert.deepEqual([app.execs.length, timers.size, app.commands.length, app.shared], [0, 0, 0, {}]);
app.checking = false;

// The button takes over the tab row's two buttons once, and gives them back on request.
app.shared["workspace.panels"] = ["files"];
const chip = view("chip");
assert.deepEqual(app.shared, { "workspace.panels": [], "resources.replaced-panels": { before: ["files"] } });
app.shared["workspace.panels"] = ["changes"]; // chosen again by hand: left alone
view("chip");
assert.deepEqual(app.shared["workspace.panels"], ["changes"]);
app.commands[0]("restore-panels");
await settle();
assert.deepEqual([app.shared["workspace.panels"], app.shared["resources.replaced-panels"]], [["files"], null]);
const button = chip.render(cx);
// Opening also changes shared state, which is what draws the panel again; so does the palette's command.
handler(find(button, "resources-toggle"), "on_click")();
assert.deepEqual(app.runs.splice(0), [["layout.toggle", { id: "resources" }]]);
assert.equal(app.shared["resources.toggled"], 1);
app.commands.at(-1)("toggle");
await settle();
assert.deepEqual([app.runs.splice(0).length, app.shared["resources.toggled"]], [1, 2]);
assert.equal(JSON.parse(readFileSync(process.env.MOD, "utf8")).palette[0].command, "resources.toggle");
// A layout that kept a changed Files panel keeps its buttons.
app.shared = {};
app.layout = { id: "root", children: [{ id: "panel" }] };
view("chip");
assert.deepEqual(app.shared, {});
app.layout = { id: "root", children: [block] };

// Closed: drawing and time pass, nothing runs.
const panel = view("panel");
panel.render(cx);
tick();
assert.deepEqual([app.execs.length, timers.size], [0, 0]);

// Open: one read for each reachable machine, none for the unreachable one, none twice.
block.hidden = false;
let drawn = panel.render(cx);
assert.equal(timers.size, 1);
assert.deepEqual(app.execs.map((e) => e.options.on), [null, "pi"]);
assert.ok(app.execs.every((e) => e.command === "sh" && e.args[1] === s.SCRIPT && e.options.timeout === s.TIMEOUT_MS));
assert.deepEqual(app.execs.map((e) => e.args.slice(2)), [["sh", "info"], ["sh", "info"]]);
panel.render(cx);
tick();
assert.deepEqual([app.execs.length, timers.size], [2, 1], "a slow read is not repeated, one timer");
assert.match(text(drawn), /Unreachable/);

const [local, pi] = app.execs.splice(0);
local.resolve({ code: 0, stdout: "os darwin\nhost here\ncores 8\ncpu_percent 96\nmem 9 10\n", stderr: "" });
pi.reject(new Error("machine unreachable"));
await settle();
drawn = panel.render(cx);
assert.match(text(drawn), /here .*CPU .*▲ very high .*96% .*Memory .*▲ high .*90%/s);
assert.match(text(drawn), /No reading .*machine unreachable/s);
tick();
assert.equal(app.execs.length, 0, "not due yet");

// A card opens and closes its detail.
const click = () => handler(find(panel.render(cx), "resources-card-local"), "on_click")({}, cx);
assert.doesNotMatch(text(panel.render(cx)), /cores/);
click();
assert.match(text(panel.render(cx)), /8 cores/);
click();
assert.doesNotMatch(text(panel.render(cx)), /cores/);

const realNow = Date.now;
Date.now = () => realNow() + 2 * s.INTERVAL_MS;
tick();
assert.equal(app.execs.length, 2, "due again after the interval");
Date.now = realNow;
app.execs.length = 0;

// A window off screen: the timer waits, nothing is asked; it goes on by itself when it is back.
Date.now = () => realNow() + 120000;
app.visible = false;
tick();
assert.deepEqual([app.execs.length, timers.size], [0, 1]);
app.visible = true;
tick();
assert.equal(app.execs.length, 2, "back on screen");
app.execs.length = 0;

// Closing it: the next tick ends the timer and starts nothing.
block.hidden = true;
Date.now = () => realNow() + 240000;
tick();
assert.deepEqual([app.execs.length, timers.size], [0, 0]);
panel.render(cx);
assert.deepEqual([app.execs.length, timers.size], [0, 0], "drawing it hidden starts nothing");
block.hidden = false;
panel.render(cx);
assert.deepEqual([app.execs.length, timers.size], [2, 1], "open again");
Date.now = realNow;

// The card draws the cache line.
assert.match(text(panel.card(carded(sized), {})), /WSL: 1\.7 GB used \+ 18 GB cache/);

// A card of a WSL machine says both.
app.execs.length = 0;
Date.now = () => realNow() + 500000;
tick();
const [wsl, other] = app.execs.splice(0);
wsl.resolve({ code: 0, stdout: "os linux\nwsl 1\nhost here\nmem 1 4\nwin_total 100\nwin_cpu \\a\nwin_mem \\b\nwin 97 4\n", stderr: "" });
other.reject(new Error("machine unreachable"));
await settle();
assert.match(text(panel.render(cx)), /this computer · Windows .*▲ very high .*97% .*WSL CPU .*WSL memory .*25% .*of /s);
Date.now = realNow;
JS
PROC="$tmp/proc" WIN="$tmp/c" WINLOG="$tmp/winlog" MAC="$tmp/mac" MOD="$repo/herdr/mods/resources/mod.json" node "$tmp/run/test.js" || assertion_failed 'mod behavior'
! grep -nE 'focus_handle|track_focus|InputState|setInterval|setTimeout' "$repo"/herdr/mods/resources/{main.js,stats.js} ||
  assertion_failed 'something that takes the keyboard or a timer the app does not stop'

# Install and the layout nodes, with the app faked; both are taken out again.
printf '#!/usr/bin/env bash\necho "$*" >> %q\n[[ "$1" != status ]] || echo %s\n' "$tmp/calls" "'{\"layout\":\"personal\"}'" > "$tmp/fake/herdr-app"
chmod +x "$tmp/fake/herdr-app"
app=$tmp/app
mkdir -p "$app/layouts"
cat > "$tmp/shipped.json" <<'JSON'
{ "id": "root", "cloned_from": { "name": "main" }, "type": "row",
  "options": { "pane_gaps": { "kind": "choice", "set": { "4": { "panel": { "padding": 0, "corners": { "radii": [11, 11, 11, 11], "outside": "chrome" } }, "files": { "padding": 1 }, "main": { "gap": 4 } } } } },
  "children": [ { "id": "work", "type": "column", "children": [
    { "id": "tabs", "type": "block", "size": { "px": 46 }, "content": { "mod": "sheet-tabs" } },
    { "id": "sheet", "type": "row", "children": [
      { "id": "main", "type": "block", "content": { "tab": "active" } },
      { "id": "panel", "type": "column", "size": { "px": 368 }, "hidden": true, "children": [
        { "id": "panel-body", "type": "stack", "active": "files", "children": [
          { "id": "files", "type": "block", "content": { "mod": "files" } },
          { "id": "changes", "type": "block", "content": { "mod": "changes" } } ] } ] } ] } ] } ] }
JSON
original=$(jq -S -c . "$tmp/shipped.json")
reset() { cp "$tmp/shipped.json" "$app/layouts/personal.json"; }
layout() { PATH="$tmp/fake:$PATH" DOTS_HERDR_CHIP_SIDE="${side:-left}" python3 "$repo/herdr/ensure-layout.py" "$app" "$1" >/dev/null; }
q() { jq -c "$1" "$app/layouts/personal.json"; }
reset
HERDR_APP_HOME="$app" "$repo/herdr/install-mod.sh" resources >/dev/null
for file in mod.json main.js stats.js gauge.svg; do
  cmp -s "$repo/herdr/mods/resources/$file" "$app/mods/resources/$file" || assertion_failed "$file not installed"
done
layout --resources
[[ "$(q '[.. | objects | select(.id == "resources-bar") | .children[].id]')" == '["resources-chip","tabs"]' ]] || assertion_failed 'button left of tabs'
[[ "$(q '[.. | objects | select(.id == "sheet") | .children[].id]')" == '["main","resources"]' ]] || assertion_failed 'panel not replaced'
[[ "$(q '[.. | objects | select(.id == "files" or .id == "changes" or .id == "panel")] | length')" == 0 ]] || assertion_failed 'Files or Changes left'
[[ "$(q '.options.pane_gaps.set["4"]')" == '{"main":{"gap":4},"resources":{"padding":0}}' ]] || assertion_failed "option sets: $(q .options)"
[[ "$(q '[.. | objects | select(.id == "resources") | .hidden]')" == '[true]' ]] || assertion_failed 'panel not closed at first'
before=$(cksum "$app/layouts/personal.json")
layout --resources
[[ "$(cksum "$app/layouts/personal.json")" == "$before" ]] || assertion_failed 'added twice'
layout --remove-resources
[[ "$(jq -S -c . "$app/layouts/personal.json")" == "$original" ]] || assertion_failed "not restored: $(q .)"
[[ ! -e "$app/.resources-replaced.json" ]] || assertion_failed 'record kept'

# Beside the other buttons: after the tabs on the right, outside the attention chip on the left.
reset
side=right layout --attention
side=right layout --resources
[[ "$(q '[.. | objects | select(.id == "attention-bar") | .children[].id]')" == '["tabs","resources-chip","attention-chip"]' ]] ||
  assertion_failed "right: $(q .)"
[[ "$(q '[.. | objects | select(.id == "sheet") | .children[].id]')" == '["main","resources","attention"]' ]] || assertion_failed 'attention panel moved'
side=right layout --remove-resources
[[ "$(q '[.. | objects | select(.id == "sheet") | .children[].id]')" == '["main","panel","attention"]' ]] || assertion_failed 'panel not back'
reset
layout --attention
layout --resources
[[ "$(q '[.. | objects | select(.id == "attention-bar") | .children[].id]')" == '["resources-chip","attention-chip","tabs"]' ]] ||
  assertion_failed "left: $(q .)"
# The attention panel still finds its place when added after the Files panel is gone.
reset
layout --resources
layout --attention
[[ "$(q '[.. | objects | select(.id == "sheet") | .children[].id]')" == '["main","resources","attention"]' ]] || assertion_failed 'no place for attention'
# A panel holding something else is the person's: it stays.
reset
jq '(.. | objects | select(.id == "changes") | .content.mod) = "my-board"' "$app/layouts/personal.json" > "$tmp/own.json"
cp "$tmp/own.json" "$app/layouts/personal.json"
layout --resources
[[ "$(q '[.. | objects | select(.id == "sheet") | .children[].id]')" == '["main","panel","resources"]' ]] || assertion_failed 'took a changed panel'
layout --remove-resources
[[ "$(jq -S -c . "$app/layouts/personal.json")" == "$(jq -S -c . "$tmp/own.json")" ]] || assertion_failed 'changed panel not as before'
# A layout that never had a Files panel gets none when the resources panel is taken out.
jq '(.. | objects | select(.id == "sheet") | .children) |= map(select(.id != "panel")) | del(.options)' \
  "$tmp/shipped.json" > "$app/layouts/personal.json"
none=$(jq -S -c . "$app/layouts/personal.json")
printf '%s' "$original" > "$app/layouts/main.json"
layout --resources
[[ "$(q '[.. | objects | select(.id == "sheet") | .children[].id]')" == '["main","resources"]' ]] || assertion_failed 'no panel beside main'
layout --remove-resources
[[ "$(jq -S -c . "$app/layouts/personal.json")" == "$none" ]] || assertion_failed "invented a panel: $(q .)"
# No tab row, so no button: Files and Changes stay.
jq '(.. | objects | select(.id == "tabs") | .id) = "other"' "$tmp/shipped.json" > "$app/layouts/personal.json"
layout --resources
[[ "$(q '[.. | objects | select(.id == "sheet") | .children[].id]')" == '["main","panel"]' ]] || assertion_failed 'took the panel without a button'
# Back and forward added afterwards still go first.
jq 'del(.options)' "$tmp/shipped.json" > "$app/layouts/personal.json"
layout --resources
layout --nav
[[ "$(q '[.. | objects | select(.id == "resources-bar") | .children[].id]')" == '["nav-history","resources-chip","tabs"]' ]] ||
  assertion_failed "nav order: $(q .)"
# Without the record, the shipped layout's panel comes back.
reset
reset
printf '%s' "$original" > "$app/layouts/main.json"
layout --resources
rm "$app/.resources-replaced.json"
layout --remove-resources
[[ "$(q '[.. | objects | select(.id == "panel-body") | .children[].id]')" == '["files","changes"]' ]] || assertion_failed 'no fallback panel'
rm "$app/layouts/main.json"

# `add` places it after saving a copy; `remove` asks the running button to give the tab buttons back.
reset
add() { PATH="$tmp/fake:$PATH" DOTS_HERDR_CHIP_SIDE=left HERDR_APP_HOME="$app" XDG_STATE_HOME="$tmp/state" \
  "$repo/herdr/install-mod.sh" resources "$1" 2>&1; }
out=$(add add) || assertion_failed "add failed: $out"
grep -q 'To put it back: cp ' <<<"$out" && grep -q 'To undo: .*install-mod.sh resources remove' <<<"$out" || assertion_failed "no undo: $out"
: > "$tmp/calls"
out=$(add remove) || assertion_failed "remove failed: $out"
grep -qx 'do resources.restore-panels' "$tmp/calls" || assertion_failed 'tab buttons not asked back'
[[ "$(jq -S -c . "$app/layouts/personal.json")" == "$original" && ! -e "$app/mods/resources" && -e "$app/.removed-resources" ]] ||
  assertion_failed "remove: $out"
grep -q '\.removed-resources' "$repo/setup/herdr.sh" || assertion_failed 'setup would put a removed panel back'
