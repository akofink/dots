#!/usr/bin/env python3
"""bin/claude-resume.py, with a fake core on a pseudo-terminal, a fake claude and a fake hc."""
import base64
from contextlib import redirect_stderr
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import pty
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bin/claude-resume.py"
spec = importlib.util.spec_from_file_location("claude_resume", SCRIPT)
resume = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resume)

SESSION = "11111111-2222-3333-4444-555555555555"
NEXT = "99999999-2222-3333-4444-555555555555"
TOKEN = "dummy-token-replace-me"

# Stands for the long-lived claude process: registers itself, runs the hook as Claude Code would, and waits.
FAKE_CLAUDE = r'''
import json, os, subprocess, sys
home, script, events = os.environ["HOME"], os.environ["HOOK"], os.environ["EVENTS"]
def register(session):
    with open(f"{home}/.claude/sessions/{os.getpid()}.json", "w") as out:
        json.dump({"pid": os.getpid(), "sessionId": session, "cwd": os.getcwd(), "kind": "interactive",
                   "startedAt": 1}, out)
for line in open(events):
    event = json.loads(line)
    register(event["session_id"])
    subprocess.run([sys.executable, script, "hook"], input=json.dumps(event), text=True, check=True,
                   env=dict(os.environ, CLAUDE_PID=str(os.getpid()), CLAUDE_PROJECT_DIR=os.getcwd()))
print("HOOKED", flush=True)
sys.stdin.readline()
'''


class Fixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "home"
        self.cwd = self.root / "work dir"
        self.bin = self.root / "bin"
        for folder in (self.home / ".claude/sessions", self.cwd, self.bin):
            folder.mkdir(parents=True)
        self.transcripts = self.home / ".claude/projects" / resume.project_name(self.cwd)
        self.transcripts.mkdir(parents=True)
        hc = self.bin / "hc"
        hc.write_text(f'#!/bin/sh\necho "$*" >>"{self.root}/hc.log"\n')
        hc.chmod(0o755)
        self.env = {"HOME": str(self.home), "PATH": f"{self.bin}:{os.environ['PATH']}", "HC_TERMINAL_ID": "t7",
                    "OSC7577_TOKEN": TOKEN}

    def talk(self, session=SESSION, extra=()):
        records = [{"type": "user", "message": {"content": "hello"}}, *extra]
        (self.transcripts / f"{session}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))

    def event(self, name="Stop", session=SESSION, **more):
        return {"hook_event_name": name, "session_id": session, "cwd": str(self.cwd),
                "transcript_path": str(self.transcripts / f"{session}.jsonl"), **more}


def reports(data, token=TOKEN):
    """What herdr-core reads: each correctly signed report, as a dict with decoded argv and cwd."""
    found = []
    for piece in data.split(b"\x1b]7577;")[1:]:
        body, _, mac = piece.split(b"\x1b\\")[0].decode().rpartition(":mac=")
        if hashlib.sha256(f"{body}:{token}".encode()).hexdigest() != mac:
            continue
        fields = dict(pair.split("=", 1) for pair in body.split(":"))
        decode = lambda text: base64.b64decode(text).decode()
        found.append({"pid": int(fields["pid"]), "time": int(fields["time"]),
                      "argv": [decode(a) for a in fields["argv"].split(",")], "cwd": decode(fields["cwd"])})
    return found


class FakeCore(Fixture):
    """The whole path: a claude on a real pseudo-terminal, the hook, the detached reporter, the report."""

    def start(self, events, flags=(), env=()):
        script = self.root / "claude"
        script.write_text(FAKE_CLAUDE)
        lines = self.root / "events"
        lines.write_text("".join(json.dumps(event) + "\n" for event in events))
        environment = dict(self.env, HOOK=str(SCRIPT), EVENTS=str(lines), **dict(env))
        pid, master = pty.fork()
        if not pid:
            os.chdir(self.cwd)
            os.execve(sys.executable, [sys.executable, str(script), *flags], environment)
        self.addCleanup(self.stop, pid, master)
        return pid, master

    def stop(self, pid, master):
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        os.close(master)

    def read(self, master, done, seconds=20):
        data, deadline = b"", time.monotonic() + seconds
        while time.monotonic() < deadline and not done(data):
            if select.select([master], [], [], .2)[0]:
                data += os.read(master, 65536)
        return data

    def test_the_session_reports_its_resume_command_and_turns_keep_on(self):
        self.talk()
        pid, master = self.start([self.event()], flags=("--model", "haiku", "do not carry this prompt"))
        found = reports(self.read(master, lambda data: reports(data)))[0]
        self.assertEqual((pid, ["claude", "--model", "haiku", "--resume", SESSION], str(self.cwd)),
                         (found["pid"], found["argv"], found["cwd"]))
        self.assertLess(abs(found["time"] - time.time()), 30)
        deadline = time.monotonic() + 10
        while not (self.root / "hc.log").exists() and time.monotonic() < deadline:
            time.sleep(.1)
        self.assertEqual("keep t7\n", (self.root / "hc.log").read_text())

    def test_it_repeats_the_report(self):
        self.talk()
        _, master = self.start([self.event()])
        self.assertGreaterEqual(len(reports(self.read(master, lambda data: len(reports(data)) > 1))), 2)

    def test_after_clear_the_new_session_is_the_one_reported(self):
        self.talk()
        _, master = self.start([self.event(), self.event("SessionStart", NEXT, source="clear")])
        found = reports(self.read(master, lambda data: len(reports(data)) > 1))
        self.assertEqual(["claude"], found[-1]["argv"], "nothing said yet, so there is nothing to resume")

    def test_a_subagent_and_a_print_run_report_nothing(self):
        self.talk()
        for events, env in (([self.event(agent_id="a1")], ()),
                            ([self.event()], (("CLAUDE_CODE_ENTRYPOINT", "sdk-cli"),)),
                            ([self.event()], (("DOTS_CLAUDE_RESUME", "0"),))):
            _, master = self.start(events, env=env)
            self.assertEqual([], reports(self.read(master, lambda data: b"\x1b]7577" in data, seconds=3)))


class Launch(Fixture):
    """What the reported command runs, with a launcher link a reboot may have left dead."""

    def setUp(self):
        super().setUp()
        self.link = self.home / ".local/bin/claude"
        self.link.parent.mkdir(parents=True)
        self.versions = self.home / ".local/share/claude/versions"
        self.versions.mkdir(parents=True)
        self.env["PATH"] = f"{self.link.parent}:/usr/bin:/bin"

    def version(self, name, status=0):
        path = self.versions / name
        path.write_text(f"#!/bin/sh\nexit {status}\n")
        path.chmod(0o755)
        return path

    def launch(self):
        started, said = [], io.StringIO()
        with redirect_stderr(said):
            resume.launch(self.env, ["--resume", SESSION], execute=lambda *call: started.append(call[:2]))
        return started, said.getvalue()

    def test_a_good_link_is_started_without_a_word(self):
        self.link.symlink_to(self.version("2.1.9"))
        self.version("2.1.10")
        self.assertEqual(([(str(self.link), ["claude", "--resume", SESSION])], ""), self.launch())

    def test_a_dead_link_starts_the_newest_version_that_runs_and_says_so(self):
        self.version("2.1.9")
        good = self.version("2.1.10")
        self.version("2.1.11", status=1)
        self.link.symlink_to(self.root / "cleared/2.1.12")
        started, said = self.launch()
        [(path, argv)] = started
        self.assertEqual(("claude", good, ["claude", "--resume", SESSION]),
                         (Path(path).name, Path(path).resolve(), argv), "hc names the process after the file")
        self.assertEqual(started, self.launch()[0], "a second start reuses the name")
        self.assertIn("which is gone", said)
        self.assertIn("which is gone", (self.home / ".local/state/claude-resume/log").read_text())
        self.assertEqual(str(self.root / "cleared/2.1.12"), os.readlink(self.link), "the link is not repaired")

    def test_an_unwritable_state_folder_still_starts_claude(self):
        good = self.version("2.1.10")
        self.link.symlink_to(self.root / "cleared")
        (self.home / ".local/state").write_text("a file where the folder belongs")
        started, said = self.launch()
        self.assertEqual([(str(good), ["claude", "--resume", SESSION])], started)
        self.assertIn("which is gone", said)

    def test_with_no_version_another_claude_on_path_is_started(self):
        self.link.symlink_to(self.root / "cleared")
        other = self.bin / "claude"
        other.write_text("#!/bin/sh\n")
        other.chmod(0o755)
        self.env["PATH"] += f":{self.bin}"
        started, said = self.launch()
        self.assertEqual([(str(other), ["claude", "--resume", SESSION])], started)
        self.assertIn("which is gone", said)

    def test_with_nothing_that_runs_it_says_so_and_fails(self):
        self.link.symlink_to(self.root / "cleared")
        with self.assertRaises(SystemExit) as stopped:
            self.launch()
        self.assertEqual(127, stopped.exception.code)

    def test_the_report_starts_through_the_installed_hook(self):
        self.talk()
        script = self.home / ".claude/hooks/claude-resume.py"
        script.parent.mkdir(parents=True)
        script.symlink_to(SCRIPT)
        job = {"transcripts": str(self.transcripts), "cwd": str(self.cwd), "project": str(self.cwd), "env": {}}
        argv, _ = resume.command(self.env, job, {"sessionId": SESSION}, ["claude", "--model", "haiku"], print)
        self.assertEqual(["sh", "-c", resume.START, str(script), "--model", "haiku", "--resume", SESSION], argv)

    def test_the_reported_command_runs_the_hook_or_else_plain_claude(self):
        claude = self.bin / "claude"
        claude.write_text('#!/bin/sh\necho "plain $*"\n')
        claude.chmod(0o755)
        path = f"{self.bin}:{os.environ['PATH']}"

        def run(script):
            return subprocess.run(["sh", "-c", resume.START, str(script), "--resume", "a b"], capture_output=True,
                                  text=True, env={"HOME": str(self.home), "PATH": path}, timeout=60).stdout

        self.assertEqual("plain --resume a b\n", run(self.root / "removed"))
        hook = self.root / "hook.py"
        hook.write_text("import sys\nprint(sys.argv[1:])\n")
        self.assertEqual("['launch', '--resume', 'a b']\n", run(hook))


class Command(Fixture):
    def command(self, argv, job=None, entry=None):
        job = job or {"transcripts": str(self.transcripts), "cwd": str(self.cwd), "project": str(self.cwd), "env": {}}
        entry = entry or {"sessionId": SESSION, "cwd": str(self.cwd)}
        return resume.command(self.env, job, entry, argv, lambda message: None)

    def carried(self, *words):
        return [word for group in resume.carried_flags(["claude", *words]) for word in group]

    def test_launch_flags_are_carried(self):
        words = ["--model", "opus", "--effort=high", "--permission-mode", "auto", "--dangerously-skip-permissions",
                 "--add-dir", "/a", "/b", "-n", "name", "--settings", "/s.json", "--remote-control"]
        self.assertEqual(["--model", "opus", "--effort", "high", "--permission-mode", "auto",
                          "--dangerously-skip-permissions", "--add-dir", "/a", "/b", "-n", "name",
                          "--settings", "/s.json", "--remote-control"], self.carried(*words))

    def test_old_session_flags_and_prompts_are_dropped(self):
        for words in (["--resume", SESSION], ["-r"], ["--continue"], ["-c"], ["--session-id", SESSION],
                      ["--session-id=" + SESSION], ["--fork-session"], ["-w", "tree"], ["--from-pr", "12"],
                      ["fix the bug"], ["--unknown", "value"], ["--", "--model", "opus"], ["-p", "question"]):
            self.assertEqual([], self.carried(*words), words)
        self.assertEqual(["--verbose"], self.carried("-r", "--verbose", "a prompt"))

    def test_inline_json_and_text_with_newlines_are_not_reported(self):
        words = ["--settings", '{"env":{"KEY":"x"}}', "--mcp-config", '{"mcpServers":{}}', "/m.json",
                 "--append-system-prompt", "two\nlines"]
        self.assertEqual(["--mcp-config", "/m.json"], self.carried(*words))

    def test_dropping_a_restriction_drops_the_bypass_too(self):
        for dropped in (["--settings", '{"permissions":{}}'], ["--disallowedTools", "Bash\nWrite"]):
            self.assertEqual(["--verbose"], self.carried("--dangerously-skip-permissions", "--permission-mode",
                                                         "bypassPermissions", "--verbose", *dropped)[-1:])
            self.assertNotIn("--dangerously-skip-permissions",
                             self.carried("--dangerously-skip-permissions", *dropped))
        self.assertEqual([], self.carried("--allowedTools", "Bash", "--settings", '{"permissions":{}}'))
        self.assertEqual([], self.carried("--strict-mcp-config", "--mcp-config", "{}"))
        self.assertEqual(["--dangerously-skip-permissions"],
                         self.carried("--dangerously-skip-permissions", "--agents", "{}"))
        groups = resume.carried_flags(["claude", "--dangerously-skip-permissions", "--disallowedTools", "a", "b"],
                                      limit=3)
        self.assertEqual([], groups)

    def test_a_session_without_messages_starts_afresh(self):
        self.assertEqual((["claude", "--model", "haiku"], str(self.cwd)),
                         self.command(["claude", "--model", "haiku", "--resume", NEXT]))
        (self.transcripts / f"{SESSION}.jsonl").write_text(
            '{"type":"user","isMeta":true,"message":{"content":"caveat"}}\n'
            '{"type":"user","message":{"content":"<command-name>/clear</command-name>"}}\n')
        self.assertEqual(["claude"], self.command(["claude"])[0])
        self.talk()
        self.assertEqual(["claude", "--resume", SESSION], self.command(["claude"])[0])

    def test_identity_variables_come_back(self):
        self.talk()
        job = {"transcripts": str(self.transcripts), "cwd": "/elsewhere", "project": str(self.cwd),
               "env": {"CLAUDE_CONFIG_DIR": "/cfg", "AKAGENT_TASK_ID": "t"}}
        self.assertEqual((["env", "CLAUDE_CONFIG_DIR=/cfg", "AKAGENT_TASK_ID=t", "claude", "--resume", SESSION],
                          str(self.cwd)), self.command(["claude"], job=job))

    def test_the_folder_is_the_one_the_transcript_is_filed_under(self):
        self.talk()
        job = {"transcripts": str(self.transcripts), "cwd": str(self.root), "project": str(self.home), "env": {}}
        self.assertEqual(str(self.cwd), self.command(["claude"], job=job,
                                                     entry={"sessionId": SESSION, "cwd": str(self.cwd)})[1])

    def test_no_report_for_a_session_id_that_is_not_one(self):
        self.assertIsNone(self.command(["claude"], entry={"sessionId": "../../x"}))

    def child(self):
        script = self.home / ".claude/skills/agent-orchestrator/scripts/dispatch-agent"
        script.parent.mkdir(parents=True)
        script.write_text("#!/bin/sh\n")
        script.chmod(0o755)
        launches = self.home / ".local/state/agent-workflow/launches/task-1"
        launches.mkdir(parents=True)
        (launches / "task-1-01.json").write_text(json.dumps({"terminal": "t7", "cwd": "/dev-root"}))
        return script, {"transcripts": str(self.transcripts), "cwd": str(self.cwd), "project": str(self.cwd),
                        "env": {"AKAGENT_TASK_ID": "task-1"},
                        "child": {"task": "task-1", "execution": "task-1-01"}}

    def test_a_dispatched_child_reports_its_saved_launch(self):
        script, job = self.child()
        self.assertEqual(([], "/dev-root"), self.command(["claude"], job=job), "takes an older report back")
        self.assertIn(b":clear=1:mac=", resume.frame(TOKEN, 5, [], "/dev-root", 1))
        self.talk()
        self.assertEqual(([str(script), "--resume-self", "task-1", "task-1-01", SESSION], "/dev-root"),
                         self.command(["claude"], job=job))

    def test_a_child_without_a_saved_launch_here_reports_nothing(self):
        _, job = self.child()
        self.talk()
        self.env["HC_TERMINAL_ID"] = "t8"
        self.assertIsNone(self.command(["claude"], job=job))
        job["child"] = {"task": "../task-1", "execution": "task-1-01"}
        self.assertIsNone(self.command(["claude"], job=job))

    def session(self, pid, **fields):
        (self.home / f".claude/sessions/{pid}.json").write_text(json.dumps({"pid": pid, **fields}))

    def test_a_parked_window_reports_the_background_session(self):
        entry = {"sessionId": SESSION, "cwd": str(self.cwd), "parkedJobId": "job1"}
        job = {"transcripts": str(self.transcripts), "cwd": str(self.cwd), "project": str(self.cwd)}
        self.assertIsNone(resume.command(self.env, job, entry, ["claude"], print), "keeps the last report")
        self.session(os.getpid(), sessionId=NEXT, kind="bg", jobId="job1")
        self.assertIsNone(resume.command(self.env, job, entry, ["claude"], print), "no transcript yet")
        self.talk(NEXT)
        self.assertEqual((["claude", "--resume", NEXT], str(self.cwd)),
                         resume.command(self.env, job, entry, ["claude"], print))

    def test_a_parked_child_keeps_its_saved_launch_until_the_new_transcript_exists(self):
        _, job = self.child()
        entry = {"sessionId": SESSION, "parkedJobId": "job1"}
        self.session(os.getpid(), sessionId=NEXT, kind="bg", jobId="job1")
        self.assertIsNone(self.command(["claude"], job=job, entry=entry))

    def test_the_watcher_sees_the_background_session_change(self):
        reporter = resume.Reporter(self.env, 5, {})
        self.session(5, sessionId=SESSION)
        self.assertIsNone(reporter.parked())
        self.session(5, sessionId=SESSION, parkedJobId="job1")
        seen = []
        for moved in (NEXT, SESSION):  # /clear in the background session
            self.session(os.getpid(), sessionId=moved, kind="bg", jobId="job1")
            seen.append(reporter.parked())
        self.assertEqual([("job1", NEXT), ("job1", SESSION)], seen)

    def test_the_background_session_corrects_the_parked_windows_record(self):
        self.talk(NEXT)
        window, background = os.getpid(), os.getppid()
        self.session(window, sessionId=SESSION, kind="interactive", parkedJobId="job1")
        self.session(background, sessionId=NEXT, kind="bg", jobId="job1")
        state = self.home / ".local/state/herdr-core/default"
        state.mkdir(parents=True)
        record = {"argv": ["claude", "--model", "haiku", "--resume", SESSION], "reported_cwd": str(self.cwd)}
        (state / "terminals.json").write_text(json.dumps(
            {"terminals": {"t7": {"state": "live", "resume": {"words": {str(window): {"record": record}}}}}}))
        written = []
        env = dict(self.env, CLAUDE_PID=str(background))
        resume.correct_window(env, self.event(session=NEXT), tty=lambda pid: "tty",
                              write=lambda device, data: written.append(data))
        self.assertEqual([(window, ["claude", "--model", "haiku", "--resume", NEXT])],
                         [(found["pid"], found["argv"]) for found in reports(written[0])])
        self.session(window, sessionId=SESSION, kind="interactive")
        resume.correct_window(env, self.event(session=NEXT), tty=lambda pid: "tty",
                              write=lambda device, data: written.append(data))
        self.assertEqual(1, len(written), "a window that is not parked is left alone")

    def test_the_frame_matches_herdr_cores_published_vector(self):
        frame = resume.frame(TOKEN, 74877, ["lazygit"], "/home/user/src/project", 1795543200)
        self.assertEqual(b"\x1b]7577;pid=74877:time=1795543200:argv=bGF6eWdpdA==:cwd=L2hvbWUvdXNlci9zcmMvcHJvamVj"
                         b"dA==:mac=35cb909805c380336efd3689a125acc774a9dec8422a1d21492ebec06ca758e1\x1b\\", frame)


class Keep(Fixture):
    def test_once_per_process_so_keep_off_stands(self):
        for pid, started in ((5, 1), (5, 1), (5, 2)):
            resume.keep(self.env, pid, {"startedAt": started})
        self.assertEqual("keep t7\nkeep t7\n", (self.root / "hc.log").read_text())


class Hook(Fixture):
    def test_a_failure_is_silent_and_logged(self):
        with redirect_stderr(io.StringIO()) as said:
            resume.hook(self.env, io.StringIO("not json"))
        self.assertEqual("", said.getvalue())
        self.assertIn("hook failed", (self.home / ".local/state/claude-resume/log").read_text())

    def test_outside_hc_nothing_is_read(self):
        resume.hook({"HOME": str(self.home)}, None)
        self.assertFalse((self.home / ".local/state/claude-resume").exists())


class Install(Fixture):
    def settings(self):
        return json.loads((self.home / ".claude/settings.json").read_text())

    def test_install_and_remove_leave_other_hooks_alone(self):
        other = {"hooks": [{"type": "command", "command": "other"}]}
        before = {"model": "x", "hooks": {"Stop": [other], "SessionEnd": [other]}}
        (self.home / ".claude/settings.json").write_text(json.dumps(before))
        resume.manage(self.env, True, files=[])
        resume.manage(self.env, True, files=[])
        after = self.settings()
        self.assertEqual([other, {"hooks": [{"type": "command", "command": resume.COMMAND, "timeout": 10}]}],
                         after["hooks"]["Stop"])
        self.assertEqual({"SessionStart", "UserPromptSubmit", "Stop", "SessionEnd"}, set(after["hooks"]))
        self.assertEqual(SCRIPT, (self.home / ".claude/hooks/claude-resume.py").resolve())
        resume.manage(self.env, False)
        self.assertEqual(before, self.settings())
        self.assertFalse((self.home / ".claude/hooks/claude-resume.py").exists())

    def test_a_policy_without_user_hooks_is_said_once_and_removes(self):
        policy = self.root / "managed-settings.json"
        policy.write_text('{"allowManagedHooksOnly": true}')
        resume.manage(self.env, True, files=[])
        said = io.StringIO()
        with redirect_stderr(said):
            resume.manage(self.env, True, files=[policy])
            resume.manage(self.env, True, files=[policy])
        self.assertEqual(1, said.getvalue().count("allows no user hooks"))
        self.assertNotIn("hooks", self.settings())

    def test_the_command_succeeds_outside_hc_and_when_the_script_fails(self):
        import subprocess
        hooks = self.home / ".claude/hooks"
        hooks.mkdir()
        (self.home / ".local/state/claude-resume").mkdir(parents=True)
        (hooks / "claude-resume.py").write_text("raise SystemExit(2)\n")
        for env in (self.env, {"HOME": str(self.home), "PATH": os.environ["PATH"]}):
            done = subprocess.run(["sh", "-c", resume.COMMAND], env=env, capture_output=True, input="")
            self.assertEqual((0, b"", b""), (done.returncode, done.stdout, done.stderr))


if __name__ == "__main__":
    unittest.main()
