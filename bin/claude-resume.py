#!/usr/bin/env python3
"""Claude Code hook: tell herdr-core how to start this session again after its terminal is lost.

A terminal kept by `hc keep` reruns the command its program reported over OSC 7577, and Claude Code reports
none (herdrdev/herdr-core issue 510, anthropics/claude-code issue 112408). This reports one for the main
interactive session of an hc terminal: `claude <launch flags> --resume <session>`, or, for a child of
`dispatch-agent`, `dispatch-agent --resume-self`, which reruns its saved launch. Nothing is sent to the model.
A conversation moved to the background (/bg, left arrow) goes on under another session ID, which is the one to
report: the parked window's reporter watches for that, and the background session's hook corrects the record.

The reported command starts Claude through `launch`, so a session still comes back when a reboot left
~/.local/bin/claude pointing at a file that is gone.

A session brought back in another terminal also keeps its akagent execution, which still names the ended one and
would read as stalled. The reporter remembers the terminals a session ran in, and each terminal's last session.
Once hc reports an earlier one finished, the one open execution bound to it, which names this session or was
left there by it last, is moved here with `akagent task execution session resume`. That keeps its ID and records
no outcome. Anything uncertain changes nothing and is logged. One limit: an execution naming no session, begun by
another program in a terminal where Claude ran earlier, is taken for that Claude session's.

A workaround to delete once Claude Code reports by itself. To tell: start `DOTS_CLAUDE_RESUME=0 claude` in a
terminal under hc, then run `! python3 ~/.claude/hooks/claude-resume.py status` in it. A recorded command
there is Claude Code's own.

    hook            run by Claude Code; returns at once and never fails the session
    report <pid>    the detached reporter the hook starts
    status [pid]    what the core has recorded for a Claude process
    launch [flag...]  run by the reported command: start `claude`, or with a dead launcher link the newest
                    installed version that runs
    install|remove  the entries in ~/.claude/settings.json
"""
import base64
import ctypes
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time

EVENTS = ("SessionStart", "UserPromptSubmit", "Stop")
# Seconds after an event. Repeats cover a report lost when many sessions start at once, and a transcript or a
# saved launch that did not exist yet.
DELAYS = (0, 3, 15, 45, 90)
# Then how often it looks for a move to the background, which fires no hook in the window it parks.
WATCH = 15
# A missing script or interpreter must not fail the hook: exit status 2 would block a prompt or a stop.
COMMAND = ('f="$HOME/.claude/hooks/claude-resume.py"; [ -n "${OSC7577_TOKEN:-}" ] && [ -f "$f" ] || exit 0; '
           'python3 "$f" hook >/dev/null 2>&1 || echo "claude-resume: the hook did not run" '
           '2>/dev/null >>"$HOME/.local/state/claude-resume/log"; exit 0')
SESSION = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
# The launch flags a resume carries. Anything not named here is dropped, so a prompt never is carried.
SWITCHES = {"--dangerously-skip-permissions", "--allow-dangerously-skip-permissions", "--ide", "--chrome",
            "--no-chrome", "--strict-mcp-config", "--verbose", "--bare", "--brief", "--safe-mode", "--restricted",
            "--ax-screen-reader", "--disable-slash-commands", "--exclude-dynamic-system-prompt-sections"}
VALUES = {"--model", "--effort", "--permission-mode", "--agent", "--agents", "--name", "-n", "--settings",
          "--setting-sources", "--append-system-prompt", "--append-system-prompt-file", "--system-prompt",
          "--system-prompt-file", "--system-prompt-snapshot", "--fallback-model", "--autocompact", "--plugin-dir"}
LISTS = {"--add-dir", "--allowedTools", "--allowed-tools", "--disallowedTools", "--disallowed-tools", "--tools",
         "--mcp-config", "--betas"}
MAYBE_VALUE = {"--remote-control", "--debug", "-d"}
# Their value, if any, belongs to them and goes with them.
DROPPED = {"--resume", "-r", "--from-pr", "--teleport", "--worktree", "-w", "--cloud", "--session-id"}
# Inline JSON can hold a token, and the reported command is saved in the core's state.
JSON_FLAGS = {"--settings", "--mcp-config", "--agents"}
# A session never comes back with fewer restrictions than it had: when a flag that may restrict it is not
# carried, neither is one that lifts restrictions.
RESTRICTING = {"--settings", "--setting-sources", "--disallowedTools", "--disallowed-tools", "--tools",
               "--permission-mode"}
BYPASS = {"--dangerously-skip-permissions", "--allow-dangerously-skip-permissions", "--allowedTools",
          "--allowed-tools"}
# Variables that decide who the session is; none holds a secret.
CARRIED = ("CLAUDE_CONFIG_DIR", "AKAGENT_TASK_ID", "AKAGENT_EXECUTION_ID", "AGENT_INBOX_MODE",
           "AGENT_INBOX_PARENT_ADDRESS", "AGENT_INBOX_PARENT_TASK_ID", "AGENT_INBOX_PARENT_EXECUTION_ID")
LIMIT = 8192  # herdr-core's limit on one report, in bytes
ARGUMENTS = 64  # and on the arguments in it
LOG_LIMIT = 256 * 1024
# How many terminals are remembered for one session.
HISTORY = 8
# The reported command: start through `launch` when the hook and a Python that runs are there, else plain claude, so
# that a hook removed since the report never stops a resume. $0 is the hook.
START = ('[ -f "$0" ] && python3 -c "" 2>/dev/null && exec python3 "$0" launch "$@"; '
         'exec claude "$@"')


def state_dir(env):
    return Path(env.get("XDG_STATE_HOME") or Path(env.get("HOME") or Path.home()) / ".local/state")


def own_dir(env):
    path = state_dir(env) / "claude-resume"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def log(env, message):
    try:
        path = own_dir(env) / "log"
        if path.exists() and path.stat().st_size > LOG_LIMIT:
            os.replace(path, path.with_name("log.1"))
        with open(path, "a") as out:
            out.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} {env.get('HC_TERMINAL_ID', '-')} {message}\n")
    except OSError:
        pass


def config_dir(env):
    return Path(env.get("CLAUDE_CONFIG_DIR") or Path(env.get("HOME") or Path.home()) / ".claude")


def registry(env, pid):
    """Claude Code's live-session entry of a process, or None."""
    try:
        entry = json.loads((config_dir(env) / "sessions" / f"{pid}.json").read_text())
    except (OSError, ValueError):
        return None
    return entry if isinstance(entry, dict) else None


def sessions(env):
    """(pid, entry) of every live-session entry."""
    for path in (config_dir(env) / "sessions").glob("*.json"):
        if path.stem.isdigit():
            entry = registry(env, int(path.stem))
            if entry:
                yield int(path.stem), entry


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def process_argv(pid):
    """The exact argument list of a process; `ps` would lose the boundaries."""
    if sys.platform != "darwin":
        words = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[:-1]
    else:
        libc = ctypes.CDLL(None, use_errno=True)
        buffer = ctypes.create_string_buffer(1 << 20)
        size = ctypes.c_size_t(len(buffer))
        name = (ctypes.c_int * 3)(1, 49, pid)  # CTL_KERN, KERN_PROCARGS2
        if libc.sysctl(name, 3, buffer, ctypes.byref(size), None, 0):
            raise OSError(ctypes.get_errno(), "sysctl KERN_PROCARGS2 failed")
        raw = buffer.raw[:size.value]
        count, rest = int.from_bytes(raw[:4], sys.byteorder), raw[4:]
        words = rest[rest.index(b"\0"):].lstrip(b"\0").split(b"\0")[:count]
    return [word.decode("utf-8", "replace") for word in words]


def carried_flags(argv, note=lambda message: None, limit=ARGUMENTS):
    """The flags of a launch command that a resume repeats, as [flag, value...] groups of at most `limit` words."""
    groups, lost, index = [], set(), 1
    while index < len(argv):
        word = argv[index]
        index += 1
        if word == "--":
            break
        if not word.startswith("-"):
            continue
        flag, equals, inline = word.partition("=") if word.startswith("--") else (word, "", "")

        def following(many):
            nonlocal index
            found = []
            while index < len(argv) and not argv[index].startswith("-") and (many or not found):
                found.append(argv[index])
                index += 1
            return found

        if flag in SWITCHES and not equals:
            groups.append([flag])
            continue
        if flag in VALUES:
            values = [inline] if equals else argv[index:index + 1]
            index += 0 if equals else 1
        elif flag in LISTS:
            values = [inline] if equals else following(many=True)
        elif flag in MAYBE_VALUE:
            values = [inline] if equals else following(many=False)
            groups.append([flag, *values])
            continue
        else:
            if flag in DROPPED and not equals:
                following(many=False)
            continue
        if flag in JSON_FLAGS and any(value.lstrip().startswith("{") for value in values):
            note(f"not carried: {flag} with inline JSON")
            lost.add(flag)
            values = [value for value in values if not value.lstrip().startswith("{")]
        if any(not value.isprintable() for value in values):
            note(f"not carried: {flag} with a value the report cannot hold")
            lost.add(flag)
            continue
        if values:
            groups.append([flag, *values])
    while groups and sum(map(len, groups)) > limit:
        flag = groups.pop()[0]
        note(f"not carried: {flag}, too many arguments")
        lost.add(flag)
    if lost & RESTRICTING:
        groups = [group for group in groups
                  if group[0] not in BYPASS and group != ["--permission-mode", "bypassPermissions"]]
    if "--mcp-config" in lost and not any(group[0] == "--mcp-config" for group in groups):
        groups = [group for group in groups if group[0] != "--strict-mcp-config"]
    return groups


def has_messages(transcript):
    """Whether `claude --resume` finds a conversation there; /clear leaves only command records."""
    try:
        with open(transcript, encoding="utf-8", errors="replace") as lines:
            for line in lines:
                if '"type"' not in line:
                    continue
                try:
                    record = json.loads(line)
                    kind = record.get("type")
                    content = (record.get("message") or {}).get("content")
                except (ValueError, AttributeError):
                    continue
                if kind == "assistant":
                    return True
                if kind == "user" and not record.get("isMeta") and not (
                        isinstance(content, str) and content.startswith(("<command-", "<local-command"))):
                    return True
    except OSError:
        pass
    return False


def project_name(folder):
    return re.sub(r"[^A-Za-z0-9]", "-", str(folder))


def launch_folder(job, entry):
    """`claude --resume` looks only under the folder the session started in, which names its transcript folder."""
    wanted = Path(job["transcripts"]).name
    folders = [job.get("project"), entry.get("cwd"), job.get("cwd")]
    for folder in folders:
        if folder and project_name(folder) == wanted and Path(folder).is_dir():
            return folder
    return next((folder for folder in folders if folder and Path(folder).is_dir()), None)


def saved_launch(env, child, terminal):
    """The launch `dispatch-agent` saved for this child in this terminal, or None."""
    task, execution = child["task"], child["execution"]
    if not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", word) for word in (task, execution)):
        return None
    try:
        record = json.loads((state_dir(env) / "agent-workflow" / "launches" / task /
                             f"{execution}.json").read_text())
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) and record.get("terminal") == terminal else None


def installed_versions(home):
    """Claude Code's installed version files, newest first."""
    found = [path for path in (home / ".local/share/claude/versions").glob("*")
             if re.fullmatch(r"\d+(\.\d+)*", path.name)]
    return sorted(found, key=lambda path: [int(part) for part in path.name.split(".")], reverse=True)


def runs(path):
    try:
        return subprocess.run([str(path), "--version"], stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def named_claude(env, version):
    """A path to this version file whose name is `claude`: hc and ps name a process after the file it ran."""
    try:
        path = own_dir(env) / "bin" / version.name / "claude"
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_symlink():
            path.symlink_to(version)
        return str(path if path.exists() else version)
    except OSError:
        return str(version)


def launch(env, words, execute=os.execve):
    """Start Claude with these words. The link is left as it is: it belongs to Claude Code's installer, whose
    updater points it back by itself once an interactive session runs."""
    home = Path(env.get("HOME") or Path.home())
    link = home / ".local/bin/claude"
    dead = link.is_symlink() and not link.exists()
    on_path = shutil.which("claude", path=env.get("PATH"))  # skips a dead link
    found = None if dead else on_path
    if not found:
        why = f"{link} points at {os.readlink(link)}, which is gone" if dead else "claude is not on PATH"
        version = next((path for path in installed_versions(home) if runs(path)), None)
        if version:
            found = named_claude(env, version)
            message = f"claude-resume: {why}; started {version} instead."
            if dead:
                message += f" If the link stays broken: ln -sfn {shlex.quote(str(version))} {shlex.quote(str(link))}"
        elif on_path:
            found = on_path
            message = f"claude-resume: {why}; started {on_path} instead."
        else:
            message = f"claude-resume: {why}, and no version under ~/.local/share/claude/versions runs."
        print(message, file=sys.stderr, flush=True)
        log(env, message)
        if not found:
            sys.exit(127)
    # Python ignores these two, and exec would hand that on to Claude and every command it runs.
    for number in (signal.SIGPIPE, signal.SIGXFSZ):
        signal.signal(number, signal.SIG_DFL)
    execute(found, ["claude", *words], dict(env))


def resolved_session(env, entry):
    """The session ID of the conversation a Claude process shows, or None."""
    session = entry.get("sessionId")
    moved = entry.get("parkedJobId")
    if moved:
        # The window is parked: its conversation goes on in that background job.
        session = next((other.get("sessionId") for pid, other in sessions(env)
                        if other.get("kind") == "bg" and other.get("jobId") == moved and alive(pid)), None)
    return session if isinstance(session, str) and SESSION.fullmatch(session) else None


def tool(env, name, *words):
    """Run an installed command line tool, without a terminal or input."""
    path = shutil.which(name, path=env.get("PATH")) or str(Path(env.get("HOME") or Path.home()) / ".local/bin" / name)
    return subprocess.run([path, *words], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)


def answer(env, name, *words):
    done = tool(env, name, *words)
    if done.returncode:
        raise OSError(f"{name} {' '.join(words[:3])} failed: {(done.stderr or done.stdout).strip()[:200]}")
    return done.stdout


def terminal_record(env, address):
    """hc's record of a terminal, or None when hc says there is none."""
    done = tool(env, "hc", "get", "--json", address)
    if done.returncode and '"not_found"' in done.stdout + done.stderr:
        return None
    if done.returncode:
        raise OSError(f"hc get {address} failed: {(done.stderr or done.stdout).strip()[:200]}")
    return json.loads(done.stdout)


def inspect(env, task):
    return json.loads(answer(env, "akagent", "task", "inspect", task, "--format", "json")).get("executions") or []


def bound_executions(env, terminals):
    """(task, execution record) of each open managed execution of this host bound to one of these terminals."""
    for row in json.loads(answer(env, "akagent", "task", "list", "--format", "json"))["tasks"]:
        for execution in inspect(env, row["id"]):
            bound = execution.get("hc") or {}
            if (bound.get("terminal"), bound.get("created_ms")) in terminals and not execution.get("tmux_pane") \
                    and execution.get("status") in ("active", "waiting", "blocked") \
                    and execution.get("activity") != "handed off" and execution.get("provenance") == "managed" \
                    and execution.get("host") == socket.gethostname():
                yield row["id"], execution


def session_ended(execution):
    states = [seen.get("process_state") for seen in execution.get("external_observations") or []
              if seen.get("process_state") in ("session_ended", "session_resumed")]
    return states[-1:] == ["session_ended"]


def save_history(path, terminals):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}")
    temporary.write_text(json.dumps(terminals[-HISTORY:]))
    os.replace(temporary, path)


def read_history(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return []


def terminals_of(path):
    try:
        return [(str(terminal), born) for terminal, born in read_history(path)]
    except (ValueError, TypeError):
        return []


def last_session_path(env, terminal, born):
    return own_dir(env) / "terminals" / f"{terminal}-{born}.json"


def follow_execution(env, session, own, note):
    """Remember that this session runs in this terminal, and move here the akagent execution it left bound to an
    earlier one that hc reports finished. `own` is the (task, execution) a launched session was given."""
    if env.get("TMUX") or env.get("TMUX_PANE"):
        return  # HC_TERMINAL_ID is then the terminal the tmux server started in, not this session's
    address = env["HC_TERMINAL_ID"]
    record = terminal_record(env, address)
    if not record or record.get("state") != "live":
        return
    here = (address, record.get("created_ms"))
    path = own_dir(env) / "sessions" / f"{session}.json"
    earlier = [item for item in terminals_of(path) if item != here]
    save_history(path, [*earlier, here])
    save_history(last_session_path(env, *here), [session])
    ended, settled = set(), set()
    for was in earlier:
        old = terminal_record(env, was[0])
        if not old or old.get("created_ms") != was[1]:
            note(f"cannot tell whether terminal {was[0]} of session {session} finished, hc has no record of it; "
                 "no execution changed")
            settled.add(was)
        elif old.get("state") == "finished":
            ended.add(was)
    found = list(bound_executions(env, ended)) if ended else []
    if own:
        found = [(task, execution) for task, execution in found if (task, execution["id"]) == own]
    moving = []
    for task, execution in found:
        referenced = any(ref.get("session_id") == session for ref in execution.get("session_references") or [])
        command = (f"akagent task execution session resume --tool claude --session-id {session} "
                   f"--task-id {task} --execution-id {execution['id']}")
        bound = execution["hc"]
        tools = {ref.get("tool") for ref in execution.get("session_references") or []}
        last = read_history(last_session_path(env, bound["terminal"], bound["created_ms"])) == [session]
        # Another tool's session is not seen here, so it would not replace this one as the terminal's last.
        if not referenced and (session_ended(execution) or tools - {"claude"} or not last):
            why = "a session that ended" if session_ended(execution) else \
                "another session" if tools else "a terminal this session was not the last in"
            note(f"execution {execution['id']} belongs to {why}; not moved. If it is this one's: {command}")
        else:
            moving.append((task, execution["id"], command))
    if len(moving) > 1:
        note("several executions are bound to finished terminals of this session; none moved. For each that is "
             f"this session's: {'; '.join(command for _, _, command in moving)}")
    elif moving:
        task, identity, command = moving[0]
        answer(env, "akagent", *command.split()[1:])
        now = next((row.get("hc") or {} for row in inspect(env, task) if row.get("id") == identity), {})
        if (now.get("terminal"), now.get("created_ms")) != here:
            note(f"execution {identity} was not moved to terminal {address}; to retry, run there: {command}")
            return
        note(f"moved execution {identity} of task {task} to terminal {address}")
    settled |= ended
    if settled:  # read again: another reporter of this session may have added a terminal
        save_history(path, [item for item in terminals_of(path) if item not in settled])


def command(env, job, entry, argv, note):
    """(the argument list to report, its folder), with an empty list to take the last report back, or None to
    leave things as they are."""
    moved = entry.get("parkedJobId")
    session = resolved_session(env, entry)
    if not session:
        return None
    resumable = has_messages(Path(job["transcripts"]) / f"{session}.jsonl")
    if moved and not resumable:
        return None  # the background session's transcript is not written yet; the last report stands
    child = job.get("child")
    if child:
        record = saved_launch(env, child, env.get("HC_TERMINAL_ID"))
        script = Path(env.get("HOME") or Path.home()) / ".claude/skills/agent-orchestrator/scripts/dispatch-agent"
        if not record or not os.access(script, os.X_OK):
            note(f"child {child['task']} has no saved launch or no dispatch-agent; its terminal will come back "
                 "as a shell")
            return None
        if not resumable:
            # After /clear: the conversation the last report named is one the session has left.
            return [], record.get("cwd")
        return [str(script), "--resume-self", child["task"], child["execution"], session], record.get("cwd")
    folder = launch_folder(job, entry)
    if not folder:
        return None
    variables = [f"{name}={value}" for name, value in job.get("env", {}).items() if value.isprintable()]
    script = Path(env.get("HOME") or Path.home()) / ".claude/hooks/claude-resume.py"
    # Without the installed hook (a run from a checkout) there is nothing to start through.
    start = ["sh", "-c", START, str(script)] if script.is_file() else ["claude"]
    head = (["env", *variables] if variables else []) + start
    tail = ["--resume", session] if resumable else []
    groups = carried_flags(argv, note, ARGUMENTS - len(head) - len(tail))
    return [*head, *(word for group in groups for word in group), *tail], folder


def encode(text):
    return base64.b64encode(text.encode()).decode()


def frame(token, pid, argv, cwd, now):
    """The signed OSC 7577 report; no arguments clears the command reported before."""
    words = f"argv={','.join(map(encode, argv))}:cwd={encode(cwd)}" if argv else "clear=1"
    body = f"pid={pid}:time={int(now)}:{words}"
    mac = hashlib.sha256(f"{body}:{token}".encode()).hexdigest()
    return f"\x1b]7577;{body}:mac={mac}\x1b\\".encode()


def tty_of(pid):
    name = subprocess.run(["ps", "-o", "tty=", "-p", str(pid)], capture_output=True, text=True,
                          timeout=10).stdout.strip()
    return f"/dev/{name}" if name and not name.startswith(("?", "-")) else None


def write_tty(device, data):
    """Hooks have no controlling terminal, so the report goes to the Claude process's own."""
    descriptor = os.open(device, os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        if not stat.S_ISCHR(os.fstat(descriptor).st_mode):
            raise OSError(f"{device} is not a terminal")
        deadline = time.monotonic() + 2
        while data:
            try:
                data = data[os.write(descriptor, data):]
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(.05)
    finally:
        os.close(descriptor)


def keep(env, pid, entry):
    """Turn `hc keep` on, once per Claude process so a later `hc keep --off` stands."""
    marker = own_dir(env) / f"{pid}.kept"
    born = str(entry.get("startedAt"))
    try:
        if marker.read_text() == born:
            return
    except OSError:
        pass
    hc = shutil.which("hc", path=env.get("PATH")) or str(Path(env.get("HOME") or Path.home()) / ".local/bin/hc")
    result = subprocess.run([hc, "keep", env["HC_TERMINAL_ID"]], env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=10)
    if result.returncode:
        log(env, f"hc keep failed: {result.stderr.strip()[:300]}")
    else:
        marker.write_text(born)


class Reporter:
    def __init__(self, env, pid, job, clock=time.monotonic, sleep=time.sleep, argv=process_argv, tty=tty_of,
                 write=write_tty, live=alive):
        self.env, self.pid, self.job = env, pid, job
        self.clock, self.sleep, self.argv, self.tty, self.write, self.live = clock, sleep, argv, tty, write, live
        self.noted = set()

    def note(self, message):
        if message not in self.noted:
            self.noted.add(message)
            log(self.env, f"claude {self.pid}: {message}")

    def current(self):
        """Whether this is still the newest reporter of a running process."""
        try:
            newest = (own_dir(self.env) / f"{self.pid}.gen").read_text()
        except OSError:
            return False
        return newest == self.job["generation"] and self.live(self.pid)

    def parked(self):
        """What a parked window's conversation is now: (job, its session, which /clear changes), else None."""
        job = (registry(self.env, self.pid) or {}).get("parkedJobId")
        if not job:
            return None
        return job, next((other.get("sessionId") for pid, other in sessions(self.env)
                          if other.get("kind") == "bg" and other.get("jobId") == job and alive(pid)), None)

    def send(self):
        """Whether a report was written."""
        entry = registry(self.env, self.pid)
        if not entry:
            return False
        found = command(self.env, self.job, entry, self.argv(self.pid), self.note)
        if not found:
            return False
        argv, folder = found
        device = self.tty(self.pid)
        if not device:
            self.note("the process has no terminal")
            return False
        data = frame(self.env["OSC7577_TOKEN"], self.pid, argv, folder, time.time())
        if len(data) > LIMIT:
            self.note("the resume command is too long to report")
            return False
        self.write(device, data)
        return True

    def follow(self):
        """Keep the akagent execution on this terminal. A failure here changes nothing else."""
        try:
            entry = registry(self.env, self.pid)
            session = entry and resolved_session(self.env, entry)
            if session:
                launched = self.job.get("env", {})
                own = (launched.get("AKAGENT_TASK_ID"), launched.get("AKAGENT_EXECUTION_ID"))
                follow_execution(self.env, session, own if all(own) else None, self.note)
        except Exception as error:
            self.note(f"execution not checked: {type(error).__name__}: {str(error)[:200]}")

    def attempt(self):
        """Report once; the parked() state the report answers, or False when nothing was written."""
        try:
            parked = self.parked()
            sent = self.send()
            entry = registry(self.env, self.pid)
            if entry:
                keep(self.env, self.pid, entry)
            return parked if sent else False
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            self.note(f"report failed: {type(error).__name__}: {str(error)[:200]}")
            return False

    def run(self):
        started, reported = self.clock(), None
        for delay in DELAYS:
            while self.clock() < started + delay:
                if not self.current():
                    return
                self.sleep(min(1, started + delay - self.clock()))
            if not self.current():
                return
            answered = self.attempt()
            if answered is not False:
                reported = answered
            self.follow()
        while self.current():
            self.sleep(WATCH)
            if self.current() and self.parked() != reported:
                answered = self.attempt()
                if answered is not False:
                    reported = answered
                self.follow()


def job_for(env, data):
    """What the reporter needs, or None for a session that must not report."""
    if not env.get("OSC7577_TOKEN") or not env.get("HC_TERMINAL_ID") or env.get("DOTS_CLAUDE_RESUME") == "0":
        return None
    # `claude -p` and SDK runs inherit the terminal of whatever started them.
    if env.get("CLAUDE_CODE_ENTRYPOINT", "cli") != "cli" or env.get("CLAUDE_CODE_REMOTE") == "true":
        return None
    # agent_id marks a subagent, which shares its parent's terminal.
    if not isinstance(data, dict) or data.get("agent_id") or data.get("hook_event_name") not in EVENTS:
        return None
    pid = env.get("CLAUDE_PID", "")
    if not pid.isdigit():
        log(env, "no CLAUDE_PID in the hook's environment; this Claude Code is not supported")
        return None
    entry = registry(env, int(pid))
    transcript = data.get("transcript_path")
    if not entry or entry.get("kind") != "interactive" or entry.get("sessionId") != data.get("session_id") \
            or not transcript:
        return None
    job = {"pid": int(pid), "transcripts": str(Path(transcript).parent), "cwd": data.get("cwd"),
           "project": env.get("CLAUDE_PROJECT_DIR"), "generation": f"{time.time_ns()}-{os.getpid()}",
           "env": {name: env[name] for name in CARRIED if env.get(name)}}
    task, execution = env.get("AKAGENT_TASK_ID"), env.get("AKAGENT_EXECUTION_ID")
    if task and execution and env.get("AGENT_INBOX_MODE") == "unattended":
        job["child"] = {"task": task, "execution": execution}
    return job


def correct_window(env, data, tty=tty_of, write=write_tty):
    """From the background session a conversation moved to: fix the command reported for the window it left.

    That window may have no reporter left. Only the session ID in its recorded command changes. The report is
    signed with this session's inherited token, so the core takes it only if that is the window's own terminal."""
    if not env.get("OSC7577_TOKEN") or env.get("DOTS_CLAUDE_RESUME") == "0" \
            or env.get("CLAUDE_CODE_ENTRYPOINT", "cli") != "cli" or not isinstance(data, dict) \
            or data.get("agent_id") or data.get("hook_event_name") not in EVENTS:
        return
    pid = env.get("CLAUDE_PID", "")
    entry = registry(env, int(pid)) if pid.isdigit() else None
    if not entry or entry.get("kind") != "bg" or not entry.get("jobId") \
            or entry.get("sessionId") != data.get("session_id") or not SESSION.fullmatch(entry["sessionId"]) \
            or not has_messages(data.get("transcript_path")):
        return
    for window, other in sessions(env):
        left = other.get("sessionId")
        if other.get("kind") != "interactive" or other.get("parkedJobId") != entry["jobId"] or not alive(window):
            continue
        for _, argv, folder in status(env, str(window)):
            device = tty(window) if left in argv else None
            if device:
                words = [entry["sessionId"] if word == left else word for word in argv]
                write(device, frame(env["OSC7577_TOKEN"], window, words, folder, time.time()))
                return


def start_reporter(env, job):
    (own_dir(env) / f"{job['pid']}.gen").write_text(job["generation"])
    # A process that still carries a child's marks would read as that child still running when it is resumed.
    clean = {name: value for name, value in env.items()
             if not name.startswith(("AKAGENT_", "AGENT_INBOX_"))}
    reporter = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "report", str(job["pid"])],
                                env=clean, cwd="/", stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
    reporter.stdin.write(json.dumps(job).encode())
    reporter.stdin.close()


def hook(env=os.environ, stdin=sys.stdin):
    try:
        if not env.get("OSC7577_TOKEN"):
            return
        data = json.load(stdin)
        job = job_for(env, data)
        if job:
            start_reporter(env, job)
        else:
            correct_window(env, data)
    except Exception as error:  # a hook of ours must never break a session
        log(env, f"hook failed: {type(error).__name__}: {str(error)[:200]}")


def status(env, pid):
    """The commands the core holds for a process, without the signing tokens."""
    found = []
    for path in (state_dir(env) / "herdr-core").glob("*/terminals.json"):
        try:
            terminals = json.loads(path.read_text())["terminals"].values()
        except (OSError, ValueError, KeyError, AttributeError):
            continue
        for terminal in terminals:
            record = (((terminal.get("resume") or {}).get("words") or {}).get(str(pid)) or {}).get("record")
            if record and terminal.get("state") == "live":
                found.append((path.parent.name, record["argv"], record.get("reported_cwd")))
    return found


def managed_files(env):
    """Where Claude Code's managed policy can live."""
    home = Path(env.get("HOME") or Path.home())
    files = [config_dir(env) / "remote-settings.json"]
    for folder in (Path("/etc/claude-code"), Path("/Library/Application Support/ClaudeCode")):
        files += [folder / "managed-settings.json", *sorted((folder / "managed-settings.d").glob("*.json"))]
    managed = Path("/Library/Managed Preferences")
    files += [managed / "com.anthropic.claudecode.plist",
              managed / (env.get("USER") or home.name) / "com.anthropic.claudecode.plist"]
    return files


def blocked_by_policy(files):
    """The managed file that lets no user hook run, or None."""
    for path in files:
        try:
            raw = path.read_bytes()
            data = plistlib.loads(raw) if path.suffix == ".plist" else json.loads(raw)
            if data.get("disableAllHooks") or data.get("allowManagedHooksOnly"):
                return path
        except (OSError, ValueError, AttributeError, plistlib.InvalidFileException):
            continue
    return None


def edit_settings(settings, install):
    """Add or drop this hook's entries, leaving every other hook and key as it is."""
    target = settings.resolve()
    if not target.exists() and not install:
        return
    data = json.loads(target.read_text()) if target.exists() else {}
    before = json.dumps(data)
    hooks = data.setdefault("hooks", {})
    ours = "/.claude/hooks/claude-resume.py"
    for event in sorted(set(hooks) | set(EVENTS)):
        kept = []
        for entry in hooks.get(event, []):
            rest = [h for h in entry.get("hooks", []) if ours not in h.get("command", "")
                    or (install and event in EVENTS and h.get("command") == COMMAND)]
            if rest or not entry.get("hooks"):
                kept.append({**entry, "hooks": rest})
        if install and event in EVENTS and not any(
                h.get("command") == COMMAND for e in kept for h in e.get("hooks", [])):
            kept.append({"hooks": [{"type": "command", "command": COMMAND, "timeout": 10}]})
        if kept:
            hooks[event] = kept
        else:
            hooks.pop(event, None)
    if not hooks:
        del data["hooks"]
    if json.dumps(data) == before:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = target.stat().st_mode & 0o777 if target.exists() else 0o600
    with tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False) as temporary:
        temporary.write(json.dumps(data, indent=2) + "\n")
    os.chmod(temporary.name, mode)
    os.replace(temporary.name, target)


def manage(env, install, files=None):
    claude = Path(env.get("HOME") or Path.home()) / ".claude"
    link = claude / "hooks/claude-resume.py"
    said = own_dir(env) / "policy-notice"
    if install:
        policy = blocked_by_policy(managed_files(env) if files is None else files)
        if policy:
            message = f"Claude resume hook not installed: the managed policy in {policy} allows no user hooks."
            if not said.exists() or said.read_text() != message:
                print(message, file=sys.stderr)
                said.write_text(message)
            install = False
    if link.exists() and not link.is_symlink():
        raise ValueError(f"keeping the existing file {link}")
    if link.is_symlink():
        link.unlink()
    if install:
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(Path(__file__).resolve())
        said.unlink(missing_ok=True)
    edit_settings(claude / "settings.json", install)


def main(argv):
    action = argv[0] if argv else ""
    if action == "hook":
        hook()
    elif action == "report" and len(argv) == 2 and argv[1].isdigit():
        try:
            Reporter(dict(os.environ), int(argv[1]), json.load(sys.stdin)).run()
        except Exception as error:  # detached: the log is the only place to say it
            log(os.environ, f"reporter failed: {type(error).__name__}: {str(error)[:200]}")
    elif action == "launch":
        launch(os.environ, argv[1:])
    elif action == "status":
        pid = argv[1] if len(argv) > 1 else os.environ.get("CLAUDE_PID", "")
        for session, words, folder in status(os.environ, pid):
            print(f"core {session}: {json.dumps(words)} in {folder}")
    elif action in ("install", "remove"):
        try:
            manage(os.environ, action == "install")
        except (OSError, ValueError, TypeError, AttributeError) as error:
            sys.exit(f"Claude resume hook {action} failed: {error}")
    else:
        sys.exit("usage: claude-resume.py hook|report <pid>|status [pid]|launch [flag...]|install|remove")


if __name__ == "__main__":
    main(sys.argv[1:])
