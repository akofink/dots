// What the mod knows without Herdr: the one read-only command run on a machine, reading its answer,
// when to run it next, and how to say the numbers. No imports, so Node can test it.

export const INTERVAL_MS = 5000;
export const TICK_MS = 1000;
/** herdr-core ends the command, and everything it started, after this. */
export const TIMEOUT_MS = 8000;
export const MAX_WAIT_MS = 60_000;
/** A reading older than this is not shown, and the history and CPU counters before it are dropped. */
export const STALE_MS = 3 * INTERVAL_MS + TIMEOUT_MS;
/** The longest wait before Windows is asked again after it did not answer. */
export const WINDOWS_MAX_WAIT_MS = 5 * 60_000;
export const HISTORY = 30;
export const HIGH = 80;
export const VERY_HIGH = 95;

// Run as `sh -c SCRIPT sh <mode>`. It reads and prints, nothing else. Linux answers with one `awk` over /proc, whose
// CPU counters are totals since boot, so the mod takes the difference between two readings. macOS
// has no such counters in a shell, so `iostat` watches for one second.
//
// Memory "used" leaves out cache the system can take back, on both:
//   Linux  MemTotal - MemAvailable
//   macOS  anonymous - purgeable + wired + compressor (Activity Monitor's "Memory Used")
// Linux also prints that cache, MemAvailable - MemFree (never below 0), so used + cache + free is the
// total. A WSL card shows it: Windows counts it as used by the virtual machine.
//
// Under WSL those are the virtual machine's figures, so unless the mode is `off` the script also asks
// Windows for the whole PC, through the programs in its System32:
//   `read <cpu counter> <memory counter>`  one `typeperf.exe` sample (about 1.3 s).
//   `info`  first PowerShell, once: total memory, processors, and the two counter names in Windows'
//           own language, which typeperf needs; then the same sample.
// Without interop or an answer it prints no Windows lines and still succeeds. The time limits keep a
// stuck Windows program inside TIMEOUT_MS; ending it ends the program on Windows too.
//
// Output is `key values` lines. A later reading, such as network, adds lines.
export const SCRIPT = `export LC_ALL=C
if [ -r /proc/meminfo ]; then
  awk '
    FILENAME == "/proc/sys/kernel/hostname" { print "host " $0; next }
    FILENAME == "/proc/sys/kernel/osrelease" { if (tolower($0) ~ /microsoft/) print "wsl 1"; next }
    FILENAME == "/proc/stat" {
      if ($1 == "cpu") { t = 0; for (i = 2; i <= 9; i++) t += $i; printf "cpu_ticks %.0f %.0f\\n", t - $5 - $6, t }
      else if ($1 ~ /^cpu[0-9]/) cores++
      next
    }
    FILENAME == "/proc/loadavg" { print "load " $1 " " $2 " " $3; next }
    /^(MemTotal|MemFree|MemAvailable|SwapTotal|SwapFree):/ { kb[$1] = $2 }
    END {
      print "os linux"
      print "cores " cores
      if (("MemTotal:" in kb) && ("MemAvailable:" in kb))
        printf "mem %.0f %.0f\\n", (kb["MemTotal:"] - kb["MemAvailable:"]) * 1024, kb["MemTotal:"] * 1024
      if (("MemFree:" in kb) && ("MemAvailable:" in kb)) {
        cache = kb["MemAvailable:"] - kb["MemFree:"]
        printf "cache %.0f\\n", (cache < 0 ? 0 : cache) * 1024
      }
      printf "swap %.0f %.0f\\n", (kb["SwapTotal:"] - kb["SwapFree:"]) * 1024, kb["SwapTotal:"] * 1024
    }' /proc/sys/kernel/hostname /proc/sys/kernel/osrelease /proc/stat /proc/loadavg /proc/meminfo || exit
  [ "\${1:-off}" != off ] || exit 0
  grep -qi microsoft /proc/sys/kernel/osrelease || exit 0
  # Without this registration, on, a Windows program would be run as a shell script.
  grep -qx enabled /proc/sys/fs/binfmt_misc/WSLInterop /proc/sys/fs/binfmt_misc/WSLInterop-late 2>/dev/null || exit 0
  sys=$(awk '$1 ~ /^C:/ { print $2; exit }' /proc/mounts)/Windows/System32
  [ -x "$sys/typeperf.exe" ] || exit 0
  cpu=$2 mem=$3
  if [ "$1" = info ]; then
    ps='[Console]::OutputEncoding = [Text.Encoding]::UTF8
      $n = @{"4" = "Memory"; "6" = "% Processor Time"; "24" = "Available Bytes"; "238" = "Processor"}
      $c = (Get-ItemProperty "HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Perflib\\CurrentLanguage").Counter
      for ($i = 0; $i -lt $c.Count - 1; $i += 2) { if ($n.ContainsKey($c[$i])) { $n[$c[$i]] = $c[$i + 1] } }
      "win_total $((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory)"
      "win_cores $([Environment]::ProcessorCount)"
      "win_cpu \\$($n["238"])(_Total)\\$($n["6"])"
      "win_mem \\$($n["4"])\\$($n["24"])"'
    info=$(timeout -s KILL 4 "$sys/WindowsPowerShell/v1.0/powershell.exe" -NoProfile -NonInteractive -Command "$ps" </dev/null 2>/dev/null | tr -d '\\r')
    case $info in *"win_mem "*) ;; *) exit 0 ;; esac
    printf '%s\\n' "$info"
    cpu=$(printf '%s\\n' "$info" | sed -n 's/^win_cpu //p')
    mem=$(printf '%s\\n' "$info" | sed -n 's/^win_mem //p')
  fi
  # The data row is the one that starts with a date. Some languages write a decimal comma.
  timeout -s KILL 3 "$sys/typeperf.exe" "$cpu" "$mem" -sc 1 </dev/null 2>/dev/null |
    awk -F'","' '/^"[0-9]/ && NF == 3 { sub(/"\\r?$/, "", $3); sub(/,/, ".", $2); sub(/,/, ".", $3); print "win " $2 " " $3 }'
  exit 0
fi
[ "$(uname -s)" = Darwin ] || { echo "no /proc/meminfo and not macOS" >&2; exit 3; }
PATH="$PATH:/usr/sbin:/sbin"
echo "host $(uname -n)"
{ sysctl hw.ncpu hw.memsize vm.loadavg vm.swapusage; vm_stat; iostat -n 0 -c 2 -w 1; } | awk '
  $1 == "hw.ncpu:" { print "cores " $2 }
  $1 == "hw.memsize:" { total = $2 }
  $1 == "vm.loadavg:" { print "load " $3 " " $4 " " $5 }
  $1 == "vm.swapusage:" { printf "swap %.0f %.0f\\n", $7 * 1048576, $4 * 1048576 }
  /page size of/ { for (i = 1; i < NF; i++) if ($i == "of") page = $(i + 1) }
  /^Anonymous pages:/ { anon = $NF + 0; seen++ }
  /^Pages purgeable:/ { purgeable = $NF + 0 }
  /^Pages wired down:/ { wired = $NF + 0; seen++ }
  /^Pages occupied by compressor:/ { compressor = $NF + 0; seen++ }
  NF == 6 && $1 ~ /^[0-9]+$/ && $3 ~ /^[0-9]+$/ { idle = $3; sampled = 1 }
  END {
    print "os darwin"
    if (sampled) print "cpu_percent " 100 - idle
    if (seen == 3 && page && total) printf "mem %.0f %.0f\\n", (anon - purgeable + wired + compressor) * page, total
  }'
`;

const clamp = (value) => Math.max(0, Math.min(100, value));
const numbers = (values) => (values ?? []).map(Number).filter(Number.isFinite);
/** A pair of finite numbers, else null. */
const pair = (values) => {
  const got = numbers(values);
  return got.length === 2 ? got : null;
};

/** The script's output, or null when it does not hold a memory reading. */
export function parse(text) {
  const rows = new Map();
  // The whole rest of a line, for counter names with spaces of any kind.
  const rest = new Map();
  for (const line of String(text ?? "").split("\n")) {
    const [key, ...values] = line.trim().split(/\s+/);
    if (!key) continue;
    rows.set(key, values);
    rest.set(key, line.slice(line.indexOf(key) + key.length + 1).replace(/\r$/, ""));
  }
  const memory = pair(rows.get("mem"));
  if (!rows.has("os") || !memory || !(memory[1] > 0)) return null;
  const ticks = pair(rows.get("cpu_ticks"));
  const swap = pair(rows.get("swap"));
  const percent = numbers(rows.get("cpu_percent"))[0];
  const cache = numbers(rows.get("cache"))[0];
  const win = pair(rows.get("win"));
  const total = numbers(rows.get("win_total"))[0];
  const info = total > 0 && rest.get("win_cpu") && rest.get("win_mem")
    ? { total, cores: numbers(rows.get("win_cores"))[0] ?? null, cpuName: rest.get("win_cpu"), memName: rest.get("win_mem") }
    : null;
  return {
    os: rows.get("os")[0],
    host: rows.get("host")?.[0]?.split(".")[0] ?? null,
    wsl: rows.has("wsl"),
    cores: numbers(rows.get("cores"))[0] ?? null,
    load: numbers(rows.get("load")),
    ticks: ticks ? { busy: ticks[0], total: ticks[1] } : null,
    cpu: percent === undefined ? null : clamp(percent),
    memory: { used: Math.max(0, memory[0]), total: memory[1] },
    cache: cache === undefined ? null : Math.max(0, cache),
    swap: swap ? { used: swap[0], total: swap[1] } : null,
    win: win ? { cpu: clamp(win[0]), available: Math.max(0, win[1]) } : null,
    info,
  };
}

export const machine = (name) => ({
  name, reading: null, at: 0, ticks: null, cpu: null, memory: null, cpuHistory: [], memoryHistory: [],
  error: null, fails: 0, nextAt: 0, busyUntil: 0, state: "ready", ...noWindows(),
});

/** What is known of the Windows PC around a WSL machine: what was read once, and the latest figures. */
function noWindows() {
  return { info: null, win: null, winCpuHistory: [], winMemoryHistory: [], winFails: 0, winNextAt: 0 };
}

/** The script's arguments: leave Windows alone for now, ask everything, or take one sample. */
export function windowsArgs(m, now) {
  if (now < m.winNextAt) return ["off"];
  return m.info ? ["read", m.info.cpuName, m.info.memName] : ["info"];
}

/** One command per machine at a time. A try that a reload cancelled expires with its timeout. */
export const due = (m, now) => m.state === "ready" && now >= m.nextAt && now >= m.busyUntil;

export function started(m, now) {
  m.busyUntil = now + TIMEOUT_MS + 2000;
}

function succeededWindows(m, reading, now) {
  m.info = reading.info ?? m.info;
  if (!reading.win || !m.info) {
    m.winFails += 1;
    m.winNextAt = now + Math.min(INTERVAL_MS * 2 ** (m.winFails - 1), WINDOWS_MAX_WAIT_MS);
    return;
  }
  if (m.win && now - m.win.at > STALE_MS) Object.assign(m, { winCpuHistory: [], winMemoryHistory: [] });
  const { total } = m.info;
  const used = Math.max(0, total - reading.win.available);
  const memory = clamp((100 * used) / total);
  m.win = { cpu: reading.win.cpu, memory, size: { used, total }, at: now };
  m.winCpuHistory = [...m.winCpuHistory, reading.win.cpu].slice(-HISTORY);
  m.winMemoryHistory = [...m.winMemoryHistory, memory].slice(-HISTORY);
  Object.assign(m, { winFails: 0, winNextAt: 0 });
}

export function succeeded(m, reading, start, now, asked = "off") {
  if (reading.wsl && asked !== "off") succeededWindows(m, reading, now);
  if (now - m.at > STALE_MS) Object.assign(m, { ticks: null, cpu: null, cpuHistory: [], memoryHistory: [] });
  let cpu = reading.cpu;
  let first = false;
  if (reading.ticks) {
    const total = m.ticks ? reading.ticks.total - m.ticks.total : 0;
    if (total > 0) cpu = clamp((100 * (reading.ticks.busy - m.ticks.busy)) / total);
    else {
      first = !m.ticks;
      cpu = m.cpu;
    }
    m.ticks = reading.ticks;
  }
  const memory = clamp((100 * reading.memory.used) / reading.memory.total);
  Object.assign(m, { reading, at: now, cpu, memory, error: null, fails: 0, busyUntil: 0 });
  if (cpu !== null && !first) m.cpuHistory = [...m.cpuHistory, cpu].slice(-HISTORY);
  m.memoryHistory = [...m.memoryHistory, memory].slice(-HISTORY);
  // The first counters give no CPU figure; ask again soon for the difference.
  m.nextAt = first ? now + TICK_MS : start + INTERVAL_MS;
}

export function failed(m, message, now) {
  m.fails += 1;
  Object.assign(m, {
    error: String(message ?? "").trim().split("\n").pop().slice(0, 120) || "No answer",
    busyUntil: 0,
    nextAt: now + Math.min(INTERVAL_MS * 2 ** (m.fails - 1), MAX_WAIT_MS),
  });
}

/** Keeps `known` (name → machine) in step with Herdr's list: this computer, then the others by name. */
export function follow(known, listed) {
  const states = new Map(listed.filter((m) => m.name).map((m) => [m.name, m.layout]));
  const names = [null, ...[...states.keys()].sort()];
  for (const key of known.keys()) if (key && !states.has(key)) known.delete(key);
  return names.map((name) => {
    const key = name ?? "";
    if (!known.has(key)) known.set(key, machine(name));
    const m = known.get(key);
    // Kept over a reload, so a record an earlier version made gets the fields it lacks.
    Object.assign(m, { ...machine(name), ...m });
    // This computer is asked whatever its layout document says.
    const state = name === null ? "ready" : states.get(name);
    // Back again: ask at once.
    // Windows may have restarted too, so what was read once is read again.
    if (state === "ready" && m.state !== "ready") Object.assign(m, { nextAt: 0, fails: 0, error: null }, noWindows());
    m.state = state;
    return m;
  });
}

/** Whether the block `id` is drawn: nothing above it hidden, and on top in any stack. */
export function visible(node, id) {
  if (!node || node.hidden) return false;
  if (node.id === id) return true;
  const children = node.children ?? [];
  const drawn = node.type === "stack" ? children.filter((c) => c.id === (node.active ?? children[0]?.id)) : children;
  return drawn.some((c) => visible(c, id));
}

export const hasNode = (node, id) => node?.id === id || (node?.children ?? []).some((c) => hasNode(c, id));

export const level = (percent) =>
  percent === null || percent === undefined ? null : percent >= VERY_HIGH ? "very high" : percent >= HIGH ? "high" : null;

export const percentText = (percent) =>
  percent === null || percent === undefined ? "–" : `${Math.round(percent)}%`;

const gib = (bytes) => bytes / 2 ** 30;
const short = (value) => String(Math.round(value * 10) / 10);
export const sizeText = ({ used, total }) => `${short(gib(used))} / ${short(gib(total))} GB`;
export const totalText = (total) => `${short(gib(total))} GB`;
export const cacheText = (used, cache) => `WSL: ${short(gib(used))} GB used + ${short(gib(cache))} GB cache`;

export function agoText(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  return s < 90 ? `${s}s ago` : s < 5400 ? `${Math.round(s / 60)}m ago` : `${Math.round(s / 3600)}h ago`;
}

/** What a card says: the figures only while they are fresh and the machine answers. */
export function card(m, now) {
  const r = m.reading;
  const label = m.name ?? r?.host ?? "This computer";
  const fresh = Boolean(r) && now - m.at <= STALE_MS && m.state === "ready" && !m.error;
  const last = r ? `Last reading ${agoText(now - m.at)}` : null;
  let problem = null;
  if (m.state === "unavailable") problem = { title: "Unreachable", detail: last };
  else if (m.state === "loading") problem = { title: "Connecting…", detail: last, quiet: true };
  else if (m.error) problem = { title: "No reading", detail: [m.error, last].filter(Boolean).join(" · ") };
  else if (!fresh) problem = { title: "Reading…", detail: null, quiet: true };
  // The whole PC, where Windows answers: it takes the main figures and the VM's go below them.
  const win = fresh && r.wsl && m.win && now - m.win.at <= STALE_MS ? m.win : null;
  const tags = [m.name === null ? "this computer" : null, win ? "Windows" : r?.wsl ? "WSL VM" : null].filter(Boolean);
  const own = fresh
    ? [
        [r.cores ? `${r.cores} cores` : null, r.load.length === 3 ? `load ${r.load.map((v) => v.toFixed(2)).join(" ")}` : null]
          .filter(Boolean).join(" · "),
        r.swap ? (r.swap.total > 0 ? `swap ${sizeText(r.swap)}` : "no swap in use") : "",
      ].filter(Boolean)
    : [];
  let detail = own;
  if (win) {
    detail = [
      m.info.cores ? `Windows: ${m.info.cores} logical processors` : "",
      own.length > 0 ? `WSL VM: ${own.join(" · ")}` : "",
      "Windows' figures include the WSL VM.",
    ].filter(Boolean);
  } else if (fresh && r.wsl) detail = [...own, "Figures are the WSL virtual machine's, not Windows'."];
  return {
    key: m.name ?? "",
    label,
    tags,
    problem,
    cpu: win ? win.cpu : fresh ? m.cpu : null,
    memory: win ? win.memory : fresh ? m.memory : null,
    size: win ? sizeText(win.size) : fresh ? sizeText(r.memory) : null,
    cpuHistory: win ? m.winCpuHistory : fresh ? m.cpuHistory : [],
    memoryHistory: win ? m.winMemoryHistory : fresh ? m.memoryHistory : [],
    vm: win ? { cpu: m.cpu, memory: m.memory, total: r.memory.total } : null,
    // A record kept over a reload has no cache figure until its next reading.
    cache: fresh && r.wsl && Number.isFinite(r.cache) ? cacheText(r.memory.used, r.cache) : null,
    detail,
  };
}

/** The history as points in percent of its box, newest at the right edge, 0 at the bottom. */
export function points(history) {
  const step = 100 / (HISTORY - 1);
  const start = 100 - (history.length - 1) * step;
  return history.map((value, i) => [Math.round((start + i * step) * 100) / 100, Math.round((96 - clamp(value) * 0.92) * 100) / 100]);
}
