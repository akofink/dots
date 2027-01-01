#!/usr/bin/env python3
"""notes-task lifecycle against disposable signed clones and fake akagent/tmux."""
import ast
import contextlib
import errno
import fcntl
import json
import os
from pathlib import Path
import queue
import runpy
import select
import shlex
import shutil
import signal
import struct
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

TOOL = Path(__file__).resolve().parents[1] / "bin/notes-task.py"
# Hermetic: settings in the caller's shell must not steer the tool or Git under test.
for key in [k for k in os.environ if k.startswith(("NOTES_", "GIT_", "AKAGENT_"))]:
    del os.environ[key]

# An extended attribute that neither Git nor the archive copy restores. Python has no xattr calls on macOS,
# so there it goes through the xattr command. Reclaim drivers that tag a file run this same code.
TAG = """
import os, subprocess, sys
def tag(file):
    if sys.platform == "darwin":
        subprocess.run(["xattr", "-w", "user.note", "only copy", str(file)], check=True)
    else:
        os.setxattr(file, "user.note", b"only copy")
def tag_of(file):
    if sys.platform == "darwin":
        return subprocess.run(["xattr", "-p", "user.note", str(file)], check=True, capture_output=True).stdout.rstrip(b"\\n")
    return os.getxattr(file, "user.note")
"""
exec(TAG)


class Running:
    """A started command whose combined output is read as it arrives."""
    def __init__(self, command, env):
        self.command = command
        self.process = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, text=True,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.lines, self.seen = queue.Queue(), []
        threading.Thread(target=self.pump, daemon=True).start()

    def pump(self):
        with self.process.stdout:
            for line in self.process.stdout:
                self.lines.put(line)
        self.lines.put(None)

    def line_containing(self, text, timeout=60):
        """The next output line containing `text` (with None, read to the end); None at the end of the output or
        after `timeout` seconds."""
        deadline = time.monotonic() + timeout
        while True:
            try:
                line = self.lines.get(timeout=max(deadline - time.monotonic(), 0))
            except queue.Empty:
                return None
            if line is None:
                self.lines.put(None)
                return None
            self.seen.append(line)
            if text is not None and text in line:
                return line

    def read_rest(self, timeout=10):
        self.line_containing(None, timeout)
        return "".join(self.seen)

    def finish(self, timeout=60):
        """Exit status and whole output, stopping the command if it outlives `timeout` seconds."""
        try:
            status = self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.process.kill()
            status = self.process.wait()
        return status, self.read_rest()


class NotesTaskTest(unittest.TestCase):
    deletes = unittest.skipUnless(sys.platform.startswith("linux") or sys.platform == "darwin",
                                  "reclaim deletes only on Linux and macOS")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.operator_notes = self.root / "operator-notes"
        self.notes = self.root / "agent-notes"
        self.wt_root = self.root / "worktrees"
        self.tasks = self.root / "tasks.json"
        self.ended = self.root / "ended-tasks"
        self.panes = self.root / "panes.txt"
        self.sync_calls = self.root / "sync-calls"
        self.sync_args = self.root / "sync-args"
        self.tasks.write_text(json.dumps({"tasks": []}))
        self.panes.write_text("")
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        self.fake(bin_dir / "akagent", f"""
import json, os, sys
data = json.load(open({str(self.tasks)!r}))
args = sys.argv[1:]
# Like the real store, this one keeps every task it was ever told of: one that a test drops from tasks.json has ended.
ended = {str(self.ended)!r}
if os.path.exists(ended):
    listed = {{t.get("id") for t in data["tasks"]}}
    data["tasks"] += [{{"id": tid, "status": "finished", "disposition": "terminal", "resources": []}}
                      for tid in dict.fromkeys(open(ended).read().split()) if tid not in listed]
if args[:3] == ["task", "resource", "create"]:
    open(ended, "a").write(args[3] + "\\n")
if args[:2] == ["task", "list"]:
    print(json.dumps(data))
elif args[:2] == ["task", "inspect"]:
    task = next((t for t in data["tasks"] if t["id"] == args[2]), None)
    if task is None:
        sys.exit(1)
    detail = {{"task": task, "resources": task.get("resources", [])}}
    if task.get("executions"):
        # Like the real akagent, the key is absent for a task with no execution.
        detail["executions"] = task["executions"]
    print(json.dumps(detail))
elif args[:2] == ["task", "create"]:
    tid = args[args.index("--task-id") + 1]
    data["tasks"].append({{"id": tid, "status": "finished", "disposition": "terminal", "resources": []}})
    open({str(self.tasks)!r}, "w").write(json.dumps(data))
elif args[:3] == ["task", "resource", "create"]:
    open({str(self.root / "registered")!r}, "a").write(" ".join(args) + "\\n")
""")
        self.fake(bin_dir / "tmux", f"print(open({str(self.panes)!r}).read(), end='')")
        # Stand-in for syncdots: integrate the selected checkout by rebase, then push.
        self.fake(bin_dir / "syncdots", f"""
import json, os, subprocess, sys
if sys.argv[1:] == ["--help"]:
    print("Usage: syncdots [--quiet] [--no-prune]")
    sys.exit(0)
open({str(self.sync_args)!r}, "a").write(json.dumps(sys.argv[1:]) + "\\n")
repo = os.environ["NOTES_REPO"]
open({str(self.sync_calls)!r}, "a").write(repo + "\\t" + os.environ.get("DOTS_SYNC_NOTES_ONLY", "0") + "\\t" + os.environ.get("DOTS_SYNC_GUIDANCE_MARKER", "0") + "\\n")
fail_once = os.environ.get("FAKE_SYNCDOTS_FAIL_ONCE")
if fail_once and not os.path.exists(fail_once):
    open(fail_once, "w").close()
    sys.exit(1)
subprocess.check_call(["git", "-C", repo, "pull", "--quiet", "--rebase"])
subprocess.check_call(["git", "-C", repo, "push", "--quiet"])
""")
        self.env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                    "NOTES_REPO": str(self.operator_notes), "NOTES_AGENT_REPO": str(self.notes),
                    "NOTES_WORKTREE_ROOT": str(self.wt_root), "XDG_STATE_HOME": str(self.root / "state"),
                    "NOTES_REPO_URL": "", "FAKE_SYNCDOTS_FAIL_ONCE": "",
                    "HC_TERMINAL_ID": "", "HC_BIN": str(bin_dir / "hc"),
                    "AKAGENT_BIN": str(bin_dir / "akagent"), "TMUX_BIN": str(bin_dir / "tmux"),
                    "SYNCDOTS_BIN": str(bin_dir / "syncdots")}
        self.env.pop("NOTES_TASK_ENABLE_PRUNE", None)
        remote = self.root / "remote.git"
        self.remote = remote
        self.git(self.root, "init", "--quiet", "--bare", "--initial-branch=main", str(remote))
        self.git(self.root, "clone", "--quiet", str(remote), str(self.operator_notes))
        self.configure(self.operator_notes)
        (self.operator_notes / ".gitignore").write_text("tmp/\n")
        (self.operator_notes / "README.md").write_text("notes\n")
        self.git(self.operator_notes, "add", "--all")
        self.git(self.operator_notes, "commit", "--quiet", "-m", "initial")
        self.git(self.operator_notes, "push", "--quiet", "-u", "origin", "main")
        self.git(self.root, "clone", "--quiet", str(remote), str(self.notes))
        self.configure(self.notes)
        self.env["NOTES_REPO_URL"] = str(remote)

    def fake(self, path, body):
        path.write_text("#!/usr/bin/env python3\n" + body)
        path.chmod(0o755)

    def git(self, repo, *args):
        return subprocess.run(["git", "-C", str(repo), *args], env=getattr(self, "env", None),
                              check=True, text=True, capture_output=True).stdout.strip()

    def configure(self, repo):
        # Detached auto maintenance writes in .git/objects after commit returns, racing metadata snapshots.
        for key, value in {"user.name": "test", "user.email": "test@example.com",
                           "commit.gpgsign": "false", "maintenance.auto": "false", "gc.auto": "0"}.items():
            self.git(repo, "config", key, value)

    def tool(self, *args, ok=True, enable_prune=True):
        env = dict(self.env)
        if args and args[0] in ("prune", "reclaim", "expire"):
            env["NOTES_REPO"] = str(self.notes)
            if not enable_prune and "--dry-run" not in args:
                env["NOTES_TASK_ENABLE_PRUNE"] = "0"
        result = subprocess.run(["python3", str(TOOL), *args], env=env, text=True, capture_output=True)
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def test_inventory_read_only_scoped_and_all_holds(self):
        path = self.open_and_commit("inventory-one")
        self.open_and_commit("inventory-other")
        (path / "dirty.txt").write_text("preserve me")
        self.tasks.write_text(json.dumps({"tasks": [{"id": "inventory-one", "status": "active"}]}))
        self.panes.write_text(str(path) + "\n")
        before = self.git(path, "status", "--porcelain")
        value = json.loads(self.tool("inventory", "--task-id", "inventory-one").stdout)
        self.assertTrue(value["complete"])
        self.assertEqual(len(value["items"]), 1)
        self.assertEqual(set(value["items"][0]["holds"]), {"live_owner", "pane", "dirty", "unpublished"})
        self.assertEqual(self.git(path, "status", "--porcelain"), before)
        self.assertTrue(path.exists())

    def test_inventory_complete_under_hc_without_tmux(self):
        path = self.open_and_commit("inventory-hc")
        self.tasks.write_text(json.dumps({"tasks": []}))
        self.fake(Path(self.env["TMUX_BIN"]), "raise SystemExit(1)")
        terminals = {"terminals": [{"address": "t1", "cwd": str(path) + "/sub"}, {"address": "t2"}]}
        self.fake(Path(self.env["HC_BIN"]), f"import json; print(json.dumps({terminals!r}))")
        self.env["HC_TERMINAL_ID"] = "t9"
        value = json.loads(self.tool("inventory", "--task-id", "inventory-hc").stdout)
        self.assertTrue(value["complete"])
        self.assertIn("pane", value["items"][0]["holds"])
        self.env["HC_TERMINAL_ID"] = ""
        self.assertTrue(json.loads(self.tool("inventory").stdout)["complete"], "hc is asked without HC_TERMINAL_ID")
        self.env["HC_BIN"] = str(self.root / "missing-hc")
        self.assertFalse(json.loads(self.tool("inventory", ok=False).stdout)["complete"])

    def test_pane_hold_sees_hc_foreground_cwd(self):
        path = self.open_and_commit("inventory-fg")
        self.tasks.write_text(json.dumps({"tasks": []}))
        self.fake(Path(self.env["TMUX_BIN"]), "raise SystemExit(1)")
        self.fake(Path(self.env["HC_BIN"]), """import json, sys
if sys.argv[1] == "get":
    print(json.dumps({"cwd": "/elsewhere", "foreground": {"cwd": %r}}))
else:
    print(json.dumps({"terminals": [{"address": "t1", "cwd": "/elsewhere"}]}))
""" % (str(path) + "/sub"))
        self.env["HC_TERMINAL_ID"] = "t9"
        item = json.loads(self.tool("inventory", "--task-id", "inventory-fg").stdout)["items"][0]
        self.assertIn("pane", item["holds"])

    def test_inventory_ownership_failure_explicit(self):
        self.fake(Path(self.env["AKAGENT_BIN"]), "import sys; sys.exit(1)")
        result = self.tool("inventory", ok=False)
        self.assertEqual(result.returncode, 1)
        value = json.loads(result.stdout)
        self.assertFalse(value["complete"])
        self.assertTrue(value["errors"])

    def test_inventory_runs_on_python_3_9(self):
        """macOS /usr/bin/python3 is 3.9, and a terminal host can put it first on PATH for the check-in's
        retention scan. The source is checked everywhere and run for real wherever a 3.9 exists."""
        tree = ast.parse(TOOL.read_text(), feature_version=(3, 9))
        deferred = any(isinstance(node, ast.ImportFrom) and node.module == "__future__"
                       and any(name.name == "annotations" for name in node.names) for node in tree.body)
        if not deferred:
            annotations = [value for node in ast.walk(tree)
                           for value in (getattr(node, "annotation", None), getattr(node, "returns", None)) if value]
            unions = [node.lineno for value in annotations for node in ast.walk(value)
                      if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr)]
            self.assertEqual(unions, [], "3.9 evaluates these annotations and has no X | Y for types")
        probe = "import sys; raise SystemExit(sys.version_info[:2] != (3, 9))"
        python = next((found for found in (shutil.which("python3.9"), "/usr/bin/python3")
                       if found and os.access(found, os.X_OK)
                       and subprocess.run([found, "-c", probe], capture_output=True).returncode == 0), None)
        if python:
            self.open_and_commit("inventory-39")
            result = subprocess.run([python, str(TOOL), "inventory", "--task-id", "inventory-39"],
                                    env=self.env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            value = json.loads(result.stdout)
            self.assertTrue(value["complete"])
            self.assertEqual([item["task_id"] for item in value["items"]], ["inventory-39"])

    def open_and_commit(self, task_id, text="report\n", name=None):
        path = Path(self.tool("open", task_id).stdout.strip())
        target = path / (name or f"{task_id}.md")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        self.git(path, "add", "--all")
        self.git(path, "commit", "--quiet", "-m", f"docs: {task_id}")
        return path

    def branches(self):
        return self.git(self.notes, "for-each-ref", "--format=%(refname:short)", "refs/heads/docs/").split()

    def operator_snapshot(self):
        index = Path(self.git(self.operator_notes, "rev-parse", "--path-format=absolute", "--git-path", "index"))
        untracked = self.operator_notes / "operator-untracked.md"
        readme = self.operator_notes / "README.md"
        return {
            "branch": self.git(self.operator_notes, "branch", "--show-current"),
            "head": self.git(self.operator_notes, "rev-parse", "HEAD"),
            "refs": self.git(self.operator_notes, "for-each-ref", "--format=%(refname) %(objectname)"),
            "status": self.git(self.operator_notes, "status", "--porcelain=v2", "--untracked-files=all"),
            "index": index.read_bytes(),
            "readme": readme.read_bytes(),
            "untracked": untracked.read_bytes(),
            "cached_diff": self.git(self.operator_notes, "diff", "--cached", "--binary"),
            "worktree_diff": self.git(self.operator_notes, "diff", "--binary"),
        }

    def test_open_creates_and_reuses_worktree(self):
        path = Path(self.tool("open", "t1").stdout.strip())
        self.assertEqual(path, (self.wt_root / "t1").resolve())
        self.assertEqual(self.git(path, "branch", "--show-current"), "docs/t1")
        self.assertEqual(Path(self.git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")),
                         (self.notes / ".git").resolve())
        self.assertEqual(Path(self.tool("open", "t1").stdout.strip()), path)

    def test_open_says_whether_it_resumed_or_created_the_branch(self):
        def short(ref):
            return self.git(self.notes, "rev-parse", "--short", ref)

        def said(line):
            result = self.tool("open", "said")
            self.assertEqual(result.stdout, f"{(self.wt_root / 'said').resolve()}\n", "stdout stays the path alone")
            self.assertEqual(result.stderr, line + "\n")

        base = short("origin/main")
        said(f"notes-task: created docs/said new from origin/main at {base} (no existing branch in this clone)")
        said(f"notes-task: resumed existing docs/said at {base} (no commits of its own)")
        path = self.wt_root / "said"
        (path / "said.md").write_text("work\n")
        self.git(path, "add", "--all")
        self.git(path, "commit", "--quiet", "-m", "docs: said")
        tip = short("docs/said")
        said(f"notes-task: resumed existing docs/said at {tip} (1 commit not on origin/main)")
        self.git(self.notes, "worktree", "remove", str(path))
        said(f"notes-task: resumed existing docs/said at {tip} (1 commit not on origin/main)")
        self.git(self.notes, "worktree", "remove", str(path))
        self.git(self.notes, "branch", "-f", "docs/said", "origin/main")
        self.git(self.operator_notes, "commit", "--quiet", "--allow-empty", "-m", "main moved on")
        self.git(self.operator_notes, "push", "--quiet")
        base = self.git(self.operator_notes, "rev-parse", "--short", "HEAD")
        said(f"notes-task: restarted existing docs/said from origin/main at {base} (it had no unpublished commits)")

    def test_open_says_it_resumed_a_parked_checkout(self):
        path = self.open_and_commit("said-parked")
        tip = self.git(path, "rev-parse", "--short", "HEAD")
        self.park("said-parked")
        self.assertIn(f"notes-task: restored docs/said-parked from origin's refs/notes-task/parked/said-parked "
                      f"at {tip} (1 commit not on origin/main)\n",
                      self.tool("open", "said-parked").stderr)

    def test_publish_says_when_the_branch_has_no_commits_of_its_own(self):
        self.tool("open", "empty")
        base = self.git(self.notes, "rev-parse", "--short", "origin/main")
        result = self.tool("publish", "empty")
        self.assertEqual(result.stdout,
                         f"notes-task: docs/empty has no commits of its own beyond origin/main at {base}; "
                         "nothing to publish\n")
        self.open_and_commit("full")
        result = self.tool("publish", "full")
        self.assertIn("published docs/full at ", result.stdout)
        self.assertNotIn("no commits of its own", result.stdout)

    def test_open_and_publish_reject_task_ids_with_path_separators(self):
        for command in ("open", "publish"):
            for bad in ("docs/t1", "a/b", "../t1", ".."):
                result = self.tool(command, bad, ok=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("invalid task id", result.stderr)
        self.assertFalse((self.wt_root / "docs").exists())

    def test_open_creates_missing_akagent_task_before_registering(self):
        path = Path(self.tool("open", "fresh-task-akwin-20261115").stdout.strip())
        tasks = json.loads(self.tasks.read_text())["tasks"]
        self.assertIn("fresh-task-akwin-20261115", [t["id"] for t in tasks])
        registered = (self.root / "registered").read_text()
        self.assertIn("--worktree " + str(path), registered)

    def test_new_registration_declares_local_publication_contract(self):
        self.tasks.write_text(json.dumps({"tasks": [{"id": "contract", "resources": []}]}))
        path = Path(self.tool("open", "contract").stdout.strip())
        registered = (self.root / "registered").read_text()
        self.assertIn("--metadata delivery_contract=local_publication", registered)
        self.assertIn("--worktree " + str(path), registered)
        self.tool("open", "contract")
        self.assertEqual((self.root / "registered").read_text(), registered)

    def test_registration_records_where_the_branch_left_main_as_its_base(self):
        self.tasks.write_text(json.dumps({"tasks": [{"id": "base", "resources": []}]}))
        path = Path(self.tool("open", "base").stdout.strip())
        head = lambda: subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
        opened = head()
        self.assertIn(f"--base {opened} ", (self.root / "registered").read_text())
        # A branch with its own commits, registered on a later open, keeps the fork point rather than its tip.
        subprocess.run(["git", "-C", str(path), "commit", "-q", "--allow-empty", "-m", "work"], env=self.env, check=True)
        tip = head()
        subprocess.run(["git", "-C", str(self.notes), "worktree", "remove", str(path)], env=self.env, check=True)
        (self.root / "registered").unlink()
        self.tool("open", "base")
        self.assertEqual(head(), tip)
        self.assertNotEqual(tip, opened)
        self.assertIn(f"--base {opened} ", (self.root / "registered").read_text())

    def test_open_initializes_agent_clone_from_operator_remote(self):
        shutil.rmtree(self.notes)
        path = Path(self.tool("open", "bootstrap").stdout.strip())
        self.assertTrue((self.notes / ".git").is_dir())
        self.assertEqual(self.git(self.notes, "remote", "get-url", "origin"), str(self.remote))
        self.assertEqual(Path(self.git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")),
                         (self.notes / ".git").resolve())
        self.assertEqual(self.git(self.operator_notes, "status", "--porcelain"), "")

    def test_open_recovers_empty_agent_clone_with_unborn_invalid_head(self):
        head = Path(self.git(self.notes, "rev-parse", "--path-format=absolute", "--git-path", "HEAD"))
        self.git(self.notes, "update-ref", "-d", "refs/heads/main")
        head.write_text("ref: refs/heads/.invalid\n")
        self.git(self.notes, "read-tree", "--empty")
        for child in self.notes.iterdir():
            if child.name != ".git":
                shutil.rmtree(child) if child.is_dir() else child.unlink()
        self.assertNotEqual(subprocess.run(["git", "-C", str(self.notes), "rev-parse", "--verify", "HEAD^{commit}"],
                                          capture_output=True).returncode, 0)
        self.git(self.operator_notes, "checkout", "-b", "operator-local")
        with (self.operator_notes / "README.md").open("a") as readme:
            readme.write(" staged operator edit\\n")
        self.git(self.operator_notes, "add", "README.md")
        with (self.operator_notes / "README.md").open("a") as readme:
            readme.write(" unstaged operator edit\\n")
        (self.operator_notes / "operator-untracked.md").write_text("untracked operator data\\n")
        operator_before = self.operator_snapshot()

        path = Path(self.tool("open", "first-use").stdout.strip())

        self.assertEqual(self.git(self.notes, "branch", "--show-current"), "main")
        self.assertEqual(self.git(self.notes, "rev-parse", "HEAD"), self.git(self.notes, "rev-parse", "origin/main"))
        self.assertEqual(self.git(self.notes, "status", "--porcelain", "--untracked-files=all"), "")
        self.assertEqual(self.git(path, "branch", "--show-current"), "docs/first-use")
        self.assertEqual(Path(self.tool("open", "first-use").stdout.strip()), path)
        self.assertEqual(self.operator_snapshot(), operator_before)

    def test_open_refuses_to_initialize_unborn_agent_clone_with_checkout_files(self):
        head = Path(self.git(self.notes, "rev-parse", "--path-format=absolute", "--git-path", "HEAD"))
        self.git(self.notes, "update-ref", "-d", "refs/heads/main")
        head.write_text("ref: refs/heads/.invalid\n")
        self.git(self.notes, "read-tree", "--empty")
        for child in self.notes.iterdir():
            if child.name != ".git":
                shutil.rmtree(child) if child.is_dir() else child.unlink()
        protected = self.notes / "keep-me.txt"
        protected.write_text("preserve this file\n")
        self.git(self.operator_notes, "checkout", "-b", "operator-local")
        with (self.operator_notes / "README.md").open("a") as readme:
            readme.write(" staged operator edit\\n")
        self.git(self.operator_notes, "add", "README.md")
        with (self.operator_notes / "README.md").open("a") as readme:
            readme.write(" unstaged operator edit\\n")
        (self.operator_notes / "operator-untracked.md").write_text("untracked operator data\\n")
        operator_before = self.operator_snapshot()

        result = self.tool("open", "unsafe", ok=False)

        self.assertIn("checkout/index state is not clean", result.stderr)
        self.assertEqual(protected.read_text(), "preserve this file\n")
        self.assertFalse((self.wt_root / "unsafe").exists())
        self.assertEqual(self.operator_snapshot(), operator_before)

    def test_open_preserves_existing_legacy_branch_binding(self):
        self.git(self.operator_notes, "branch", "docs/legacy")
        path = Path(self.tool("open", "legacy").stdout.strip())
        common = Path(self.git(path, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        self.assertEqual(common, (self.operator_notes / ".git").resolve())
        self.assertEqual(self.git(path, "branch", "--show-current"), "docs/legacy")
        self.assertNotIn("docs/legacy", self.branches())

    def test_open_rejects_existing_path_on_wrong_branch_without_mutation(self):
        path = Path(self.tool("open", "t1").stdout.strip())
        before = self.git(self.notes, "rev-parse", "refs/heads/docs/t1")
        self.git(path, "checkout", "--detach")
        result = self.tool("open", "t1", ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("expected docs/t1", result.stderr)
        self.assertEqual(self.git(path, "branch", "--show-current"), "")
        self.assertEqual(self.git(self.notes, "rev-parse", "refs/heads/docs/t1"), before)

    def test_open_and_publish_refuse_named_wrong_branch_without_mutation(self):
        path = Path(self.tool("open", "t1").stdout.strip())
        self.git(path, "checkout", "-b", "docs/other")
        (path / "unpublished.md").write_text("unpublished\n")
        self.git(path, "add", "unpublished.md")
        self.git(path, "commit", "--quiet", "-m", "unpublished other branch")

        before_wrong = self.git(path, "rev-parse", "HEAD")
        before_expected = self.git(self.notes, "rev-parse", "refs/heads/docs/t1")
        before_main = self.git(self.notes, "rev-parse", "main")
        before_branches = self.branches()
        for command in ("open", "publish"):
            result = self.tool(command, "t1", ok=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("expected docs/t1", result.stderr)
            self.assertEqual(self.git(path, "branch", "--show-current"), "docs/other")
            self.assertEqual(self.git(path, "rev-parse", "HEAD"), before_wrong)
            self.assertEqual(self.git(self.notes, "rev-parse", "refs/heads/docs/t1"), before_expected)
            self.assertEqual(self.git(self.notes, "rev-parse", "main"), before_main)
            self.assertEqual(self.branches(), before_branches)
            self.assertFalse(self.sync_calls.exists())

    def commits_on_main(self, repo, base):
        return self.git(repo, "rev-list", "--min-parents=2", f"{base}..main").splitlines()

    # Credential-shaped values are assembled here so this public file never contains one.
    TOKEN = "gh" + "p_" + "Qz7Lm2Xc9Vb4Nk6Jh3Gf8Ds5Pw1RtYu0EaIo"
    KEY = "-----BEGIN OPENSSH " + "PRIVATE KEY-----\n" + "b3BlbnNzaC1rZXktdjEA" * 3 + "\n"

    def assert_publish_stopped(self, task_id, *expected):
        main, remote = self.git(self.notes, "rev-parse", "main"), self.git(self.remote, "rev-parse", "main")
        result = self.tool("publish", task_id, ok=False)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("nothing was published", result.stderr)
        for text in expected:
            self.assertIn(text, result.stderr)
        self.assertEqual(self.git(self.notes, "rev-parse", "main"), main)
        self.assertEqual(self.git(self.remote, "rev-parse", "main"), remote)
        self.assertFalse(self.sync_calls.exists())
        return result

    def test_publish_stops_on_a_token_without_printing_it(self):
        self.open_and_commit("tok", f"token: {self.TOKEN}\n", name="dated/report.md")
        result = self.assert_publish_stopped("tok", "dated/report.md", "GitHub token", "Publish-Allow:")
        self.assertNotIn(self.TOKEN, result.stdout + result.stderr)
        self.assertNotIn(self.TOKEN[-12:], result.stdout + result.stderr)

    def test_publish_stops_on_a_private_key(self):
        self.open_and_commit("key", self.KEY, name="evidence.txt")
        self.assert_publish_stopped("key", "evidence.txt", "private key")

    def test_publish_stops_on_a_file_an_earlier_commit_added_and_a_later_one_deleted(self):
        path = self.open_and_commit("gone", "harmless\n", name="scratch-export.env")
        added = self.git(path, "rev-parse", "--short", "HEAD")
        self.git(path, "rm", "--quiet", "scratch-export.env")
        (path / "gone.md").write_text("report\n")
        self.git(path, "add", "gone.md")
        self.git(path, "commit", "--quiet", "-m", "docs: drop export")
        self.assert_publish_stopped("gone", "scratch-export.env", f"credential file name, added in {added}")

    def commit_paths(self, path, message, *names):
        self.git(path, "add", "--", *names)
        self.git(path, "commit", "--quiet", "-m", message)

    def test_parked_uncommitted_files_reopen_uncommitted_and_never_reach_main(self):
        path = self.open_and_commit("foo")
        own = self.git(path, "rev-parse", "HEAD")
        (path / "foo.md").write_text("unfinished edit\n")
        (path / "scratch-export.txt").write_text("nobody chose to publish this\n")
        checkpoint = json.loads(self.park("foo", "--checkpoint-dirty").stdout)["parked"]["checkpoint"]
        result = self.tool("open", "foo")
        self.assertIn("are uncommitted again", result.stderr)
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), own)
        self.assertEqual(self.git(path, "status", "--porcelain"), "M foo.md\n?? scratch-export.txt")
        self.assertEqual((path / "foo.md").read_text(), "unfinished edit\n")
        (path / "follow-up.md").write_text("intended\n")
        self.commit_paths(path, "docs: intended follow-up", "follow-up.md")
        self.assertIn("uncommitted changes", self.tool("publish", "foo", ok=False).stderr)
        self.git(path, "restore", "foo.md")
        (path / "tmp").mkdir()
        (path / "scratch-export.txt").rename(path / "tmp" / "scratch-export.txt")
        self.assertIn("published docs/foo", self.tool("publish", "foo").stdout)
        files = self.git(self.remote, "ls-tree", "-r", "--name-only", "main").splitlines()
        self.assertIn("follow-up.md", files)
        self.assertNotIn("scratch-export.txt", files)
        subjects = self.git(self.remote, "log", "--format=%s", "main")
        self.assertNotIn("checkpoint", subjects)
        self.assertNotIn(checkpoint, self.git(self.remote, "rev-list", "main"))

    def test_parking_and_reopening_twice_loses_nothing_when_main_moved_on(self):
        path = self.open_and_commit("twice")
        own = self.git(path, "rev-parse", "HEAD")
        (path / "first.txt").write_text("first\n")
        (path / "twice.md").write_text("edited once\n")
        self.park("twice", "--checkpoint-dirty")
        self.publish_from_elsewhere("refs/heads/main", "moved", "main moved on\n")
        self.tool("open", "twice")
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), own)
        (path / "second.txt").write_text("second\n")
        second = json.loads(self.park("twice", "--checkpoint-dirty").stdout)["parked"]["checkpoint"]
        self.assertEqual(self.parked_remotely("twice"), second)
        self.assertEqual(self.git(self.remote, "rev-parse", f"{second}^"), own)
        self.publish_from_elsewhere("refs/heads/main", "moved-again", "and again\n")
        self.tool("open", "twice")
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), own)
        self.assertEqual(self.git(path, "status", "--porcelain"), "M twice.md\n?? first.txt\n?? second.txt")
        self.assertEqual((path / "twice.md").read_text(), "edited once\n")
        self.git(path, "add", "--all")
        self.git(path, "commit", "--quiet", "-m", "docs: all of it")
        self.assertIn("published docs/twice", self.tool("publish", "twice").stdout)
        self.assertEqual(self.git(self.remote, "show", "main:second.txt"), "second")
        self.assertEqual(self.git(self.remote, "show", "main:moved-again.md"), "and again")
        self.assertEqual(self.parked_remotely("twice"), "")

    def test_parked_deletion_reopens_as_an_uncommitted_deletion(self):
        path = self.open_and_commit("deleted")
        (path / "deleted.md").unlink()
        self.park("deleted", "--checkpoint-dirty")
        self.tool("open", "deleted")
        self.assertEqual(self.git(path, "status", "--porcelain"), "D deleted.md")

    def test_open_unpacks_a_checkpoint_left_at_the_tip_of_an_existing_worktree(self):
        path = self.open_and_commit("left")
        own = self.git(path, "rev-parse", "HEAD")
        (path / "scratch.txt").write_text("scratch\n")
        self.commit_paths(path, "chore: checkpoint uncommitted work before notes-task park", "scratch.txt")
        checkpoint = self.git(path, "rev-parse", "HEAD")
        self.tool("open", "left")
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), own)
        self.assertEqual(self.git(path, "status", "--porcelain"), "?? scratch.txt")
        self.assertEqual(self.git(path, "config", "branch.docs/left.notesTaskParked"), checkpoint)

    def test_open_leaves_a_checkpoint_alone_when_the_worktree_has_other_changes(self):
        path = self.open_and_commit("mixed")
        (path / "scratch.txt").write_text("scratch\n")
        self.commit_paths(path, "chore: checkpoint uncommitted work before notes-task park", "scratch.txt")
        checkpoint = self.git(path, "rev-parse", "HEAD")
        (path / "newer.txt").write_text("newer\n")
        self.assertIn("left as it is", self.tool("open", "mixed").stderr)
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), checkpoint)
        self.assertEqual(self.git(path, "status", "--porcelain"), "?? newer.txt")

    def test_publish_refuses_a_checkpoint_with_work_committed_on_top(self):
        path = self.open_and_commit("buried")
        (path / "scratch.txt").write_text("scratch\n")
        self.commit_paths(path, "chore: checkpoint uncommitted work before notes-task park", "scratch.txt")
        checkpoint = self.git(path, "rev-parse", "HEAD")
        (path / "later.md").write_text("later\n")
        self.commit_paths(path, "docs: later", "later.md")
        result = self.assert_publish_stopped("buried", "is a park checkpoint",
                                             f"git reset --mixed {checkpoint[:12]}^")
        self.git(path, "reset", "--quiet", "--mixed", f"{checkpoint[:12]}^")
        self.commit_paths(path, "docs: later", "later.md")
        (path / "scratch.txt").unlink()
        self.assertIn("published docs/buried", self.tool("publish", "buried").stdout)
        self.assertNotIn("scratch.txt", self.git(self.remote, "log", "--name-only", "--format=", "main"))

    def test_publish_stops_on_a_token_committed_from_restored_files(self):
        path = self.open_and_commit("carried")
        (path / "notes.md").write_text(f"export TOKEN={self.TOKEN}\n")
        self.park("carried", "--checkpoint-dirty")
        path = Path(self.tool("open", "carried").stdout.strip())
        self.git(path, "add", "--all")
        self.git(path, "commit", "--quiet", "-m", "docs: follow-up")
        self.assert_publish_stopped("carried", "notes.md", "GitHub token")

    def test_publish_stops_on_raw_dumps_by_type_and_size(self):
        path = self.open_and_commit("dumps", "{}\n", name="evidence/session.har")
        (path / "big.txt").write_bytes(b"x\n" * ((5 << 19) + 1))
        self.git(path, "add", "big.txt")
        self.git(path, "commit", "--quiet", "-m", "docs: big")
        self.assert_publish_stopped("dumps", "evidence/session.har", "capture or database file", "big.txt", "over 5 MiB")

    def test_publish_stops_on_an_unpushed_commit_already_on_main(self):
        self.tool("open", "bystander")
        (self.notes / "direct.env").write_text("A=1\n")
        self.git(self.notes, "add", "direct.env")
        self.git(self.notes, "commit", "--quiet", "-m", "direct")
        self.assert_publish_stopped("bystander", "direct.env", "unpushed on main")

    def test_publish_allow_passes_only_the_named_path_and_keeps_the_reason(self):
        path = self.open_and_commit("allow", f"{self.TOKEN}\n", name="fixtures/a b.txt")
        self.git(path, "commit", "--quiet", "--allow-empty", "-m", "chore: allow",
                 "-m", "Publish-Allow: fixtures/a b.txt -- synthetic detector fixture")
        (path / "other.env").write_text("A=1\n")
        self.git(path, "add", "other.env")
        self.git(path, "commit", "--quiet", "-m", "docs: other")
        result = self.assert_publish_stopped("allow", "other.env")
        self.assertNotIn("fixtures/a b.txt", result.stderr)
        self.git(path, "commit", "--quiet", "--allow-empty", "-m", "chore: allow",
                 "-m", "Publish-Allow: other.env -- holds no secret")
        self.assertIn("published docs/allow", self.tool("publish", "allow").stdout)
        self.assertIn("Publish-Allow: fixtures/a b.txt -- synthetic detector fixture",
                      self.git(self.remote, "log", "--format=%B", "main"))

    def test_publish_allow_needs_a_reason(self):
        path = self.open_and_commit("noreason", "A=1\n", name="x.env")
        self.git(path, "commit", "--quiet", "--allow-empty", "-m", "chore: allow", "-m", "Publish-Allow: x.env -- ")
        self.assert_publish_stopped("noreason", "x.env")

    def test_publish_passes_prose_placeholders_and_templates(self):
        path = self.open_and_commit("prose", "\n".join([
            "Tokens start with ghp_ and keys with sk-ant- or AKIA.",
            "-----BEGIN OPENSSH " + "PRIVATE KEY----- is the header to look for.",
            "docs value: AK" + "IAIOSFODNN7EXAMPLE",
            "fixture: AK" + "IAABCDEFGHIJKLMNOP",
            "masked: gh" + "p_" + "x" * 36,
            "password = hunter2",
        ]))
        (path / ".env.example").write_text("TOKEN=\n")
        self.git(path, "add", ".env.example")
        self.git(path, "commit", "--quiet", "-m", "docs: template")
        self.assertIn("published docs/prose", self.tool("publish", "prose").stdout)

    def test_publish_passes_an_edit_to_a_file_that_already_held_the_value(self):
        (self.operator_notes / "old.md").write_text(f"{self.TOKEN}\n")
        self.git(self.operator_notes, "add", "old.md")
        self.git(self.operator_notes, "commit", "--quiet", "-m", "already published")
        self.git(self.operator_notes, "push", "--quiet")
        self.git(self.notes, "pull", "--quiet")
        self.open_and_commit("edit-old", f"{self.TOKEN}\nan unrelated line\n", name="old.md")
        self.assertIn("published docs/edit-old", self.tool("publish", "edit-old").stdout)

    def dispatched(self, task_id, *paths, parent="lead-1", key="supervision"):
        """A task worktree holding one commit of `paths`, plus the output check the integration clone carries."""
        check = self.notes / "agents/skills/agent-orchestrator/scripts/check-output-paths"
        if not check.exists():
            check.parent.mkdir(parents=True)
            # Stand-in with the real check's contract: JSON, exit 1 on a hold, paths under dispatches/<host>/<task>.
            check.write_text("""import json, subprocess, sys
args = sys.argv[1:]
values = lambda flag: [args[i + 1] for i, arg in enumerate(args) if arg == flag]
names = subprocess.check_output(["git", "diff", "--name-only", values("--base")[0] + "...HEAD"], text=True).split()
held = [n for n in names if n not in values("--allow-path") and n.split("/")[5:6] != values("--task")]
print(json.dumps({"unassigned_paths": held}))
sys.exit(1 if held else 0)
""")
            self.git(self.notes, "add", "--all")
            self.git(self.notes, "commit", "--quiet", "-m", "add the output check")
            self.git(self.notes, "push", "--quiet")
        self.tool("open", task_id)
        value = json.dumps({"parent_task": parent})
        self.tasks.write_text(json.dumps({"tasks": [{"id": task_id, "status": "active", "resources": [],
                                                     "metadata": {f"{key}.{task_id}-01": value}}]}))
        worktree = self.wt_root / task_id
        for name in paths:
            (worktree / name).parent.mkdir(parents=True, exist_ok=True)
            (worktree / name).write_text("text\n")
        self.git(worktree, "add", "--all")
        self.git(worktree, "commit", "--quiet", "-m", "work")
        return worktree

    REPORT = "dated/2026/12/dispatches/akwin/child-1/report.md"

    def remote_files(self):
        return self.git(self.remote, "ls-tree", "-r", "--name-only", "main").splitlines()

    def test_publish_holds_a_dispatched_task_even_when_chained_after_the_check(self):
        worktree = self.dispatched("child-1", self.REPORT, "shared.md")
        before = self.git(self.notes, "rev-parse", "main")
        chained = f"false; python3 {shlex.quote(str(TOOL))} publish child-1"
        result = subprocess.run(["sh", "-c", chained], env=self.env, cwd=worktree.parent, text=True,
                                capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("\n  shared.md\n", result.stderr)
        self.assertNotIn(self.REPORT, result.stderr)
        self.assertIn("--allow-path", result.stderr)
        self.assertIn("lead-1", result.stderr)
        self.assertEqual(self.git(self.notes, "rev-parse", "main"), before)
        self.assertNotIn("shared.md", self.remote_files())

    def test_publish_holds_a_child_dispatched_from_another_machine(self):
        self.dispatched("child-1", self.REPORT, "shared.md", key="remote-parent")
        result = self.tool("publish", "child-1", ok=False)
        self.assertIn("\n  shared.md\n", result.stderr)
        self.assertIn("lead-1", result.stderr)
        self.assertNotIn("shared.md", self.remote_files())

    def test_publish_passes_an_allowed_path_for_a_dispatched_task(self):
        self.dispatched("child-1", self.REPORT, "shared.md", "other.md")
        self.assertIn("other.md", self.tool("publish", "child-1", "--allow-path", "shared.md", ok=False).stderr)
        self.tool("publish", "child-1", "--allow-path", "shared.md", "--allow-path", "other.md")
        self.assertIn("shared.md", self.remote_files())

    def test_publish_holds_a_child_that_opens_a_second_task_id(self):
        self.dispatched("child-1", self.REPORT)
        self.tool("publish", "child-1")
        worktree = self.wt_root / "child-1-fix"
        self.tool("open", "child-1-fix")
        # Opening rewrote nothing about the child: only its own task records the parent.
        (worktree / "shared.md").write_text("text\n")
        self.git(worktree, "add", "--all")
        self.git(worktree, "commit", "--quiet", "-m", "work")
        self.env["AKAGENT_TASK_ID"] = "child-1"
        self.assertIn("\n  shared.md\n", self.tool("publish", "child-1-fix", ok=False).stderr)
        self.assertNotIn("shared.md", self.remote_files())

    def test_publish_does_not_count_other_commits_on_either_main_as_the_tasks(self):
        for task_id, clone, push in (("child-1", self.operator_notes, True), ("child-2", self.notes, False)):
            report = self.REPORT.replace("child-1", task_id)
            worktree = self.dispatched(task_id, report)
            self.git(clone, "pull", "--quiet", "--rebase")
            (clone / f"other-{task_id}.md").write_text("text\n")
            self.git(clone, "add", "--all")
            self.git(clone, "commit", "--quiet", "-m", "another task")
            if push:  # origin/main is ahead of local main, and the branch is rebased onto it
                self.git(clone, "push", "--quiet")
                self.git(worktree, "fetch", "--quiet", "origin")
                self.git(worktree, "rebase", "--quiet", "origin/main")
            else:  # local main holds an unsynced commit, and the branch is rebased onto it
                self.git(worktree, "rebase", "--quiet", "main")
            self.tool("publish", task_id)
            self.assertIn(report, self.remote_files())

    def commit_all(self, worktree, message="more work"):
        self.git(worktree, "add", "--all")
        self.git(worktree, "commit", "--quiet", "-m", message)

    def push_from_operator(self, name, content="theirs\n"):
        self.git(self.operator_notes, "pull", "--quiet", "--rebase")
        (self.operator_notes / name).write_text(content)
        self.commit_all(self.operator_notes, "another task")
        self.git(self.operator_notes, "push", "--quiet")

    def test_publish_holds_an_outside_path_that_a_later_commit_removed(self):
        worktree = self.dispatched("child-1", self.REPORT)
        (worktree / "added then removed.md").write_text("text\n")
        self.commit_all(worktree)
        (worktree / "added then removed.md").unlink()
        self.commit_all(worktree)
        before = self.git(self.notes, "rev-parse", "main")
        result = self.tool("publish", "child-1", ok=False)
        self.assertIn("\n  added then removed.md\n", result.stderr)
        self.assertNotIn(self.REPORT, result.stderr)
        self.assertEqual(self.git(self.notes, "rev-parse", "main"), before)
        self.tool("publish", "child-1", "--allow-path", "added then removed.md")
        self.assertIn(self.REPORT, self.remote_files())

    def test_publish_passes_a_file_moved_within_the_tasks_folder(self):
        worktree = self.dispatched("child-1", self.REPORT)
        self.git(worktree, "mv", self.REPORT, self.REPORT.replace("report", "final"))
        self.commit_all(worktree)
        self.tool("publish", "child-1")
        self.assertIn(self.REPORT.replace("report", "final"), self.remote_files())

    def test_publish_does_not_hold_paths_that_a_merge_from_main_brought_in(self):
        worktree = self.dispatched("child-1", self.REPORT)
        self.push_from_operator("theirs.md")
        self.git(worktree, "fetch", "--quiet", "origin")
        self.git(worktree, "merge", "--quiet", "--no-edit", "origin/main")
        # The merge itself stays refused; only the path check must not count main's files against the task.
        result = self.tool("publish", "child-1", ok=False)
        self.assertIn("contains an unpublished merge", result.stderr)
        self.assertNotIn("theirs.md", result.stderr)

    def test_publish_holds_an_outside_path_that_a_merge_resolution_changed_and_a_later_commit_restored(self):
        worktree = self.dispatched("child-1", self.REPORT)
        self.push_from_operator("theirs.md")
        self.git(worktree, "fetch", "--quiet", "origin")
        self.git(worktree, "merge", "--quiet", "--no-commit", "origin/main")
        (worktree / "theirs.md").write_text("resolved differently\n")
        self.commit_all(worktree, "merge")
        (worktree / "theirs.md").write_text("theirs\n")
        self.commit_all(worktree)
        self.assertIn("\n  theirs.md\n", self.tool("publish", "child-1", ok=False).stderr)

    def test_publish_does_not_check_a_task_without_a_dispatch_directory(self):
        self.dispatched("child-1", "shared.md")
        self.tool("publish", "child-1")
        self.assertIn("shared.md", self.remote_files())

    def test_publish_does_not_check_a_task_without_a_parent(self):
        self.dispatched("child-1", self.REPORT, "shared.md", parent=None)
        self.tool("publish", "child-1")
        self.assertIn("shared.md", self.remote_files())

    def test_publish_fast_forwards_without_merge_commit(self):
        path = self.open_and_commit("ff")
        tip = self.git(path, "rev-parse", "HEAD")
        initial = self.git(self.notes, "rev-parse", "main")
        result = self.tool("publish", "ff")
        self.assertIn("published docs/ff", result.stdout)
        self.assertEqual(self.git(self.notes, "rev-parse", "main"), tip)
        self.assertEqual(self.commits_on_main(self.notes, initial), [])
        self.assertEqual(self.git(self.remote, "rev-parse", "main"), tip)

    def add_publish_check(self, path, body):
        (path / ".publish-check").write_text(body)
        self.git(path, "add", ".publish-check")
        self.git(path, "commit", "--quiet", "-m", "check")

    def test_publish_runs_the_notes_check_on_the_rebased_branch_and_holds_on_failure(self):
        path = self.open_and_commit("checked")
        # Green only once the branch is rebased onto the other publisher's file and `fixed` is committed.
        self.add_publish_check(path, "import pathlib, sys\nprint('check ran')\n"
                               "sys.exit(0 if pathlib.Path('other.md').exists() and pathlib.Path('fixed').exists() else 3)\n")
        racer = self.root / "racer-checked"
        self.git(self.root, "clone", "--quiet", str(self.remote), str(racer))
        self.configure(racer)
        (racer / "other.md").write_text("other\n")
        self.git(racer, "add", "other.md")
        self.git(racer, "commit", "--quiet", "-m", "other")
        self.git(racer, "push", "--quiet")
        before = self.git(self.remote, "rev-parse", "main")
        local = self.git(self.notes, "rev-parse", "main")

        held = self.tool("publish", "checked", ok=False)
        self.assertNotEqual(held.returncode, 0)
        self.assertIn("nothing was published. .publish-check failed (exit 3)", held.stderr)
        self.assertIn("check ran", held.stderr)
        self.assertNotIn("check ran", held.stdout)
        self.assertEqual(self.git(self.remote, "rev-parse", "main"), before)
        self.assertEqual(self.git(self.notes, "rev-parse", "main"), local)

        (path / "fixed").write_text("\n")
        self.git(path, "add", "fixed")
        self.git(path, "commit", "--quiet", "-m", "fix")
        self.assertIn("published docs/checked", self.tool("publish", "checked").stdout)
        self.assertEqual(self.git(self.remote, "rev-parse", "main"), self.git(path, "rev-parse", "HEAD"))

    def test_publish_holds_when_the_notes_check_outlives_its_limit(self):
        path = self.open_and_commit("hung")
        self.add_publish_check(path, "import time\ntime.sleep(60)\n")
        before = self.git(self.remote, "rev-parse", "main")
        self.env["NOTES_TASK_GIT_TIMEOUT"] = "5"
        held = self.tool("publish", "hung", ok=False)
        self.assertNotEqual(held.returncode, 0)
        self.assertIn("nothing was published. .publish-check ran longer than 5s", held.stderr)
        self.assertEqual(self.git(self.remote, "rev-parse", "main"), before)

    def test_publish_raises_the_clones_post_buffer_before_the_sync_pushes(self):
        self.open_and_commit("buffer")
        self.tool("publish", "buffer")
        self.assertEqual(self.git(self.notes, "config", "--local", "http.postBuffer"), "52428800")
        self.git(self.notes, "config", "http.postBuffer", "104857600")
        self.open_and_commit("buffer-kept")
        self.tool("publish", "buffer-kept")
        self.assertEqual(self.git(self.notes, "config", "--local", "http.postBuffer"), "104857600")

    def test_publish_rebases_diverged_branch_then_fast_forwards(self):
        path = self.open_and_commit("div")
        original = self.git(path, "rev-parse", "HEAD")
        initial = self.git(self.notes, "rev-parse", "main")
        racer = self.root / "racer-div"
        self.git(self.root, "clone", "--quiet", str(self.remote), str(racer))
        self.configure(racer)
        (racer / "other.md").write_text("other\n")
        self.git(racer, "add", "other.md")
        self.git(racer, "commit", "--quiet", "-m", "other")
        self.git(racer, "push", "--quiet")
        other = self.git(racer, "rev-parse", "HEAD")
        self.tool("publish", "div")
        remote_head = self.git(self.remote, "rev-parse", "main")
        self.assertEqual(self.git(self.remote, "rev-list", "--min-parents=2", f"{initial}..{remote_head}"), "")
        self.assertEqual(self.git(self.remote, "rev-parse", f"{remote_head}~1"), other)
        self.assertNotEqual(self.git(path, "rev-parse", "HEAD"), original)
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), remote_head)
        self.assertEqual((self.notes / "div.md").exists(), True)
        self.assertEqual((self.notes / "other.md").read_text(), "other\n")

    def test_publish_guidance_conflict_aborts_and_preserves_both_sides(self):
        self.git(self.notes, "pull", "--quiet")
        path = self.open_and_commit("guide", "task side\n", name="agents/x.md")
        task_tip = self.git(path, "rev-parse", "HEAD")
        racer = self.root / "racer-guide"
        self.git(self.root, "clone", "--quiet", str(self.remote), str(racer))
        self.configure(racer)
        (racer / "agents").mkdir()
        (racer / "agents/x.md").write_text("main side\n")
        self.git(racer, "add", "agents/x.md")
        self.git(racer, "commit", "--quiet", "-m", "main guidance")
        self.git(racer, "push", "--quiet")
        main_before = self.git(self.notes, "rev-parse", "main")
        result = self.tool("publish", "guide", ok=False)
        self.assertIn("shared agent guidance", result.stderr)
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), task_tip)
        self.assertEqual(self.git(self.notes, "rev-parse", "main"), main_before)
        self.assertEqual(self.git(path, "status", "--porcelain"), "")
        self.assertEqual(self.git(path, "show", "HEAD:agents/x.md"), "task side")
        self.assertEqual(self.git(self.remote, "show", "main:agents/x.md"), "main side")
        self.assertFalse(self.sync_calls.exists())

    def test_publish_merges_and_keeps_branch_an_ancestor(self):
        path = self.open_and_commit("t1")
        self.tool("publish", "t1")
        self.git(self.notes, "fetch", "--quiet")
        self.git(self.notes, "merge-base", "--is-ancestor", "docs/t1", "origin/main")
        self.assertTrue((self.notes / "t1.md").exists())
        # Later edits on the same branch publish cleanly without replaying history.
        (path / "t1.md").write_text("report v2\n")
        self.git(path, "commit", "--quiet", "-am", "docs: update")
        self.tool("publish", "t1")
        self.assertEqual((self.notes / "t1.md").read_text(), "report v2\n")

    def test_publish_no_prune_forwards_only_when_requested_in_both_lanes(self):
        for legacy in (False, True):
            task = "legacy-preserve" if legacy else "agent-preserve"
            if legacy:
                self.git(self.operator_notes, "branch", f"docs/{task}")
            self.open_and_commit(task)
            self.tool("publish", task, "--no-prune")
            self.assertEqual(json.loads(self.sync_args.read_text().splitlines()[-1]),
                             ["--quiet", "--no-prune"])
            self.tool("publish", task)
            self.assertEqual(json.loads(self.sync_args.read_text().splitlines()[-1]), ["--quiet"])
            # Both lanes are notes-only; only the canonical lane records guidance changes.
            repo = self.operator_notes if legacy else self.notes
            self.assertEqual(self.sync_calls.read_text().splitlines()[-1],
                             f"{repo.resolve()}\t1\t{int(legacy)}")

    def test_publish_no_prune_refuses_old_sync_before_integration(self):
        self.open_and_commit("old-sync")
        before = self.git(self.notes, "rev-parse", "HEAD")
        old_sync = self.root / "bin/old-sync"
        self.fake(old_sync, 'import sys\nprint("Usage: syncdots [--quiet]")\nsys.exit(0)\n')
        self.env["SYNCDOTS_BIN"] = str(old_sync)
        result = self.tool("publish", "old-sync", "--no-prune", ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("refusing before integration", result.stderr)
        self.assertEqual(self.git(self.notes, "rev-parse", "HEAD"), before)
        self.assertFalse(self.sync_calls.exists())

    def test_publish_no_prune_with_real_sync_skips_prune_hook(self):
        self.open_and_commit("real-sync-preserve")
        dots = self.root / "dots-tools"
        (dots / "bin").mkdir(parents=True)
        marker = self.root / "prune-was-called"
        (dots / "bin/notes-task.py").write_text(
            f"from pathlib import Path\nPath({str(marker)!r}).write_text('pruned')\n")
        self.env["DOTS_REPO"] = str(dots)
        self.env["SYNCDOTS_BIN"] = str(TOOL.parent / "dots-sync.sh")
        self.env["NOTES_TASK_ENABLE_PRUNE"] = "1"
        result = self.tool("publish", "real-sync-preserve", "--no-prune")
        self.assertIn("pruning skipped (--no-prune)", result.stderr)
        self.assertFalse(marker.exists())
        self.git(self.notes, "merge-base", "--is-ancestor", "docs/real-sync-preserve", "origin/main")
        self.env["NOTES_TASK_ENABLE_PRUNE"] = "0"
        result = self.tool("publish", "real-sync-preserve")
        self.assertIn("pruning off (NOTES_TASK_ENABLE_PRUNE=0)", result.stderr)
        self.assertFalse(marker.exists())
        self.assertTrue((self.wt_root / "real-sync-preserve").is_dir())

    def test_notes_sync_refreshes_scoped_guidance_while_retiring_only_unclaimed_work(self):
        # Exercise the real sync -> prune -> render path against disposable repositories.
        idle = self.open_and_commit("idle")
        self.tool("publish", "idle")
        held = self.open_and_commit("held")
        self.tool("publish", "held")
        self.tasks.write_text(json.dumps({"tasks": [
            {"id": "owner", "status": "waiting", "resources": [
                {"repository": "notes", "branch": "docs/held", "worktree_path": str(held)}]}]}))
        agents = self.notes / "agents"
        agents.mkdir()
        (agents / "global-work.md").write_text("Work guidance\n")
        (agents / "directions.md").write_text(
            "# Directions\n\n## d-abc123\n\n- scope: work\n- text: Read this.\n\n"
            "## d-def456\n\n- scope: personal\n- text: Other scope.\n")
        self.git(self.notes, "add", "agents")
        self.git(self.notes, "commit", "-qm", "Update guidance")
        self.git(self.notes, "push", "--quiet")
        home = self.root / "home"
        home.mkdir()
        env = {**self.env, "DOTS_REPO": str(TOOL.parents[1]), "HOME": str(home), "MACHINE_CLASS": "work",
               "DOTS_SYNC_NOTES_ONLY": "1", "DOTS_SYNC_GUIDANCE_MARKER": "1", "NOTES_TASK_ENABLE_PRUNE": "1"}
        # The sync leaves an expiry running, in a process group of its own, that writes below self.root: let it end
        # before the cleanup. What the sync starts inherits this pipe, which ends when the last of them has exited.
        ended, running = os.pipe()
        self.addCleanup(os.close, ended)
        sync = subprocess.Popen([str(TOOL.parent / "dots-sync.sh"), "--quiet"], env=env, pass_fds=(running,),
                                text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        os.close(running)
        stdout, stderr = sync.communicate(timeout=60)
        self.assertTrue(select.select([ended], [], [], 60)[0], "the sync's expiry is still running")
        self.assertEqual(sync.returncode, 0, stdout + stderr)
        self.assertNotIn("prune incomplete", stderr)
        self.assertTrue(held.is_dir())
        self.assertFalse(idle.exists())
        self.assertIn("docs/held", self.branches())
        rendered = (home / ".config/dots/agents/global-work.md").read_text()
        self.assertIn("Read this.", rendered)
        self.assertNotIn("Other scope.", rendered)
        marker = self.root / "state/dots-sync/guidance-changed"
        self.assertEqual(marker.read_text().strip(), "commit=" + self.git(self.notes, "rev-parse", "HEAD"))

    def test_prune_switched_off_preserves_eligible_worktree_branch_and_evidence(self):
        path = self.open_and_commit("held")
        self.tool("publish", "held")
        evidence = path / "tmp/evidence"
        evidence.parent.mkdir()
        evidence.write_text("keep in place")
        preview = self.tool("prune", "--dry-run", "--idle-hours", "0")
        self.assertIn("would retire worktree held", preview.stdout)
        before = self.git_metadata()
        # A value that is neither 0 nor 1, such as a mistyped opt-out, holds it too.
        for value, said in (("0", "off (NOTES_TASK_ENABLE_PRUNE=0)"),
                            ("true", "held (NOTES_TASK_ENABLE_PRUNE must be 0 or 1)")):
            self.env["NOTES_TASK_ENABLE_PRUNE"] = value
            result = self.tool("prune", "--idle-hours", "0")
            self.assertEqual(result.stdout.splitlines(), [f"notes-task: pruning {said}"])
            self.assertEqual(self.git_metadata(), before)
            self.assertEqual(evidence.read_text(), "keep in place")

    def prune_scoped(self, scope, *args):
        env = dict(self.env, NOTES_TASK_ENABLE_PRUNE="1")
        if scope is not None:
            env["NOTES_TASK_PRUNE_REPOS"] = scope
        return subprocess.run(["python3", str(TOOL), "prune", "--idle-hours", "0", *args],
                              env=env, text=True, capture_output=True)

    def record_ended_task(self, name):
        """What `open` left in the store for a checkout that a test makes by hand."""
        with self.ended.open("a") as file:
            file.write(name + "\n")

    def operator_worktree(self, name):
        self.record_ended_task(name)
        path = self.wt_root / name
        self.git(self.operator_notes, "worktree", "add", "--quiet", "-b", f"docs/{name}", str(path), "origin/main")
        return path

    def test_prune_scope_agent_leaves_operator_clone_untouched(self):
        agent = self.open_and_commit("scope-agent")
        self.tool("publish", "scope-agent")
        operator = self.operator_worktree("scope-operator")
        dry = self.prune_scoped("agent", "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("would retire worktree scope-agent", dry.stdout)
        self.assertNotIn("scope-operator", dry.stdout)
        self.assertIn("scanned 1 repository (agent-notes)", dry.stdout)
        result = self.prune_scoped("agent")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(agent.exists())
        self.assertTrue(operator.is_dir())
        self.assertIn("docs/scope-operator", self.git(self.operator_notes, "branch", "--list", "docs/scope-operator"))

    def test_prune_without_scope_still_walks_both_clones(self):
        agent = self.open_and_commit("scope-both")
        self.tool("publish", "scope-both")
        operator = self.operator_worktree("scope-both-operator")
        result = self.prune_scoped(None)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("scanned 2 repositories", result.stdout)
        self.assertFalse(agent.exists())
        self.assertFalse(operator.exists())

    def test_prune_unknown_scope_is_held(self):
        agent = self.open_and_commit("scope-bad")
        self.tool("publish", "scope-bad")
        result = self.prune_scoped("operator")
        self.assertEqual(result.returncode, 1)
        self.assertIn("pruning held", result.stderr)
        self.assertTrue(agent.is_dir())

    def test_publish_no_prune_still_refuses_dirty_task(self):
        path = self.open_and_commit("dirty-preserve")
        (path / "dirty-preserve.md").write_text("uncommitted\n")
        result = self.tool("publish", "dirty-preserve", "--no-prune", ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("uncommitted changes", result.stderr)
        self.assertFalse(self.sync_calls.exists())

    def test_agent_publish_preserves_dirty_operator_checkout_and_only_pushes_agent_history(self):
        path = self.open_and_commit("t1")
        self.git(self.operator_notes, "checkout", "-b", "operator-local")
        with (self.operator_notes / "README.md").open("a") as readme:
            readme.write(" staged operator edit\n")
        self.git(self.operator_notes, "add", "README.md")
        with (self.operator_notes / "README.md").open("a") as readme:
            readme.write(" unstaged operator edit\n")
        (self.operator_notes / "operator-untracked.md").write_text("untracked operator data\n")
        before = self.operator_snapshot()
        initial = self.git(self.remote, "rev-parse", "refs/heads/main")
        task_commit = self.git(path, "rev-parse", "HEAD")

        result = self.tool("publish", "t1")

        self.assertIn("published docs/t1", result.stdout)
        self.assertEqual(self.operator_snapshot(), before)
        remote_head = self.git(self.remote, "rev-parse", "refs/heads/main")
        self.git(self.remote, "merge-base", "--is-ancestor", task_commit, remote_head)
        self.assertEqual(self.git(self.remote, "rev-list", "--count", f"{initial}..{remote_head}"), "1")
        self.assertNotIn("operator-untracked.md", self.git(self.remote, "ls-tree", "-r", "--name-only", remote_head))
        calls = self.sync_calls.read_text().splitlines()
        self.assertEqual(calls, [f"{self.notes.resolve()}\t1\t0"])

    def publish_one(self, task):
        """Publish a task through the agent clone; returns the result and the published short commit."""
        self.open_and_commit(task)
        result = self.tool("publish", task)
        return result, self.git(self.remote, "rev-parse", "--short", "main")

    def primary_head(self):
        return self.git(self.operator_notes, "rev-parse", "--short", "HEAD")

    def refresh_lines(self, result):
        return [line for line in (result.stdout + result.stderr).splitlines() if "primary notes clone" in line]

    def test_publish_fast_forwards_a_clean_primary_clone(self):
        untracked = self.operator_notes / "operator-untracked.md"
        untracked.write_text("untracked operator data\n")
        result, tip = self.publish_one("refresh")
        self.assertEqual(self.primary_head(), tip)
        self.assertEqual(self.git(self.operator_notes, "branch", "--show-current"), "main")
        self.assertEqual((self.operator_notes / "refresh.md").read_text(), "report\n")
        self.assertEqual(untracked.read_text(), "untracked operator data\n")
        self.assertEqual(self.refresh_lines(result),
                         [f"notes-task: primary notes clone {self.operator_notes.resolve()} is at {tip}"])

    def assert_primary_left_alone(self, task, reason):
        (self.operator_notes / "operator-untracked.md").write_text("untracked operator data\n")
        before = self.operator_snapshot()
        result, tip = self.publish_one(task)
        self.assertIn(f"published docs/{task} at {tip}", result.stdout)
        after = self.operator_snapshot()
        # Finding out that the clone diverged takes a fetch, which moves only remote-tracking refs.
        for snapshot in (before, after):
            snapshot["refs"] = [ref for ref in snapshot["refs"].splitlines() if not ref.startswith("refs/remotes/")]
        self.assertEqual(after, before)
        lines = self.refresh_lines(result)
        self.assertEqual(len(lines), 1, result.stdout + result.stderr)
        self.assertIn(f"left at {before['head'][:len(tip)]}", lines[0])
        self.assertIn(reason, lines[0])
        self.assertIn("`syncdots --quiet`", lines[0])

    def test_publish_leaves_a_dirty_primary_clone_alone(self):
        (self.operator_notes / "README.md").write_text("operator edit\n")
        self.assert_primary_left_alone("dirty-primary", "local changes")

    def test_publish_leaves_a_diverged_primary_clone_alone(self):
        self.git(self.operator_notes, "commit", "--quiet", "--allow-empty", "-m", "operator only")
        self.assert_primary_left_alone("diverged-primary", "commits that origin/main does not")

    def test_publish_leaves_a_non_main_primary_clone_alone(self):
        self.git(self.operator_notes, "checkout", "--quiet", "-b", "operator-local")
        self.assert_primary_left_alone("branch-primary", "not on main")

    def test_publish_leaves_a_primary_clone_mid_operation_alone(self):
        git_dir = self.operator_notes / ".git"
        for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "index.lock"):
            with self.subTest(marker=marker):
                head = self.git(self.operator_notes, "rev-parse", "HEAD")
                (git_dir / marker).write_text(head + "\n" if marker != "index.lock" else "")
                self.assert_primary_left_alone(f"busy-{marker.split('_')[0].split('.')[0].lower()}", f"{marker} is present")
                (git_dir / marker).unlink()

    def test_publish_does_not_overwrite_an_ignored_file_in_the_primary_clone(self):
        (self.operator_notes / ".git/info/exclude").write_text("clash.md\n")
        (self.operator_notes / "clash.md").write_text("only copy\n")
        before = self.primary_head()
        result, _ = self.publish_one("clash")
        self.assertEqual(self.primary_head(), before)
        self.assertEqual((self.operator_notes / "clash.md").read_text(), "only copy\n")
        self.assertIn(f"left at {before}", self.refresh_lines(result)[0])

    def test_publish_does_not_wait_long_for_a_held_fetch_lock_to_refresh(self):
        # The sync stand-in leaves a process holding fetch.lock, as a syncdots started meanwhile would.
        self.open_and_commit("contended")
        before = self.primary_head()
        ready, stop = self.root / "lock-held", self.root / "lock-release"
        keeper = self.root / "bin/keep-lock"
        self.fake(keeper, f"""
import fcntl, pathlib, time
held = open({str(self.root / "state/notes-task/fetch.lock")!r}, "a")
fcntl.flock(held, fcntl.LOCK_EX)
pathlib.Path({str(ready)!r}).touch()
end = time.monotonic() + 60
while not pathlib.Path({str(stop)!r}).exists() and time.monotonic() < end:
    time.sleep(0.05)
""")
        holding_sync = self.root / "bin/holding-sync"
        self.fake(holding_sync, f"""
import os, subprocess, sys, time
subprocess.check_call([{str(self.root / "bin/syncdots")!r}, *sys.argv[1:]])
if sys.argv[1:] != ["--help"]:
    subprocess.Popen([{str(keeper)!r}], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    while not os.path.exists({str(ready)!r}):
        time.sleep(0.01)
""")
        self.addCleanup(stop.touch)
        self.env["SYNCDOTS_BIN"] = str(holding_sync)
        started = time.monotonic()
        result = self.tool("publish", "contended")
        self.assertLess(time.monotonic() - started, 30, "it must not wait out the holder")
        self.assertIn("published docs/contended", result.stdout)
        self.assertEqual(self.primary_head(), before)
        lines = self.refresh_lines(result)
        self.assertEqual(len(lines), 1, result.stdout + result.stderr)
        self.assertIn("fetch.lock is held", lines[0])

    def test_publish_waits_out_another_commands_short_fetch_to_refresh(self):
        # The sync stand-in leaves a process holding fetch.lock for a moment, as the expiry it starts would.
        self.open_and_commit("brief")
        before = self.primary_head()
        ready = self.root / "lock-held"
        keeper = self.root / "bin/keep-lock"
        self.fake(keeper, f"""
import fcntl, pathlib, time
held = open({str(self.root / "state/notes-task/fetch.lock")!r}, "a")
fcntl.flock(held, fcntl.LOCK_EX)
pathlib.Path({str(ready)!r}).touch()
time.sleep(1)
""")
        holding_sync = self.root / "bin/holding-sync"
        self.fake(holding_sync, f"""
import os, subprocess, sys, time
subprocess.check_call([{str(self.root / "bin/syncdots")!r}, *sys.argv[1:]])
if sys.argv[1:] != ["--help"]:
    subprocess.Popen([{str(keeper)!r}], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    while not os.path.exists({str(ready)!r}):
        time.sleep(0.01)
""")
        self.env["SYNCDOTS_BIN"] = str(holding_sync)
        result = self.tool("publish", "brief")
        self.assertNotEqual(self.primary_head(), before, result.stderr)

    @deletes
    def test_a_leftover_expiry_folder_does_not_hold_up_looking(self):
        self.retention_setup([self.finished("due")], reports=["due"])
        folder = self.leftovers_of("due")
        (self.notes / "tmp" / ".notes-task-expiring").mkdir()
        self.env["NOTES_TASK_FETCH_WAIT"] = "0"
        state = self.root / "state" / "notes-task"
        with open(state / "retirement.lock", "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            self.assertIn("1 listed to go next run", self.tool("expire").stdout)
            (self.notes / "tmp" / ".notes-task-expiring" / "stopped.verified").mkdir()
            waits = self.tool("expire")
            self.assertIn("files wait for the next run", waits.stderr)
            self.assertIn("expiry stopped, the rest wait", waits.stderr)
        self.assertTrue(folder.exists())

    def meddling_git(self, when, script):
        """Put a git on PATH that runs shell `script` in the primary clone just before Git's `when` command there."""
        bin_dir = self.root / "meddling-bin"
        bin_dir.mkdir()
        git = shlex.quote(shutil.which("git"))
        repo = shlex.quote(str(self.operator_notes.resolve()))
        (bin_dir / "git").write_text(f"""#!/usr/bin/env bash
if [ "$1" = -C ] && [ "$2" = {repo} ] && [ "$3" = {when} ]; then
  cd {repo} && git() {{ {git} "$@"; }} && {script}
fi
exec {git} "$@"
""")
        (bin_dir / "git").chmod(0o755)
        self.env["PATH"] = f"{bin_dir}{os.pathsep}{self.env['PATH']}"

    def test_publish_leaves_a_primary_clone_that_changed_branch_during_the_fetch(self):
        before = self.git(self.operator_notes, "rev-parse", "HEAD")
        self.meddling_git("fetch", "git checkout --quiet -b operator-work")
        result, _ = self.publish_one("switched")
        self.assertEqual(self.git(self.operator_notes, "rev-parse", "operator-work", "main").split(), [before, before])
        self.assertIn("not on main", self.refresh_lines(result)[0])

    def test_publish_refresh_never_autostashes(self):
        self.git(self.operator_notes, "config", "merge.autostash", "true")
        self.meddling_git("merge", "echo operator edit > README.md")
        before = self.primary_head()
        self.open_and_commit("stash", name="README.md")
        result = self.tool("publish", "stash")
        self.assertEqual(self.primary_head(), before)
        self.assertEqual((self.operator_notes / "README.md").read_text(), "operator edit\n")
        self.assertEqual(self.git(self.operator_notes, "stash", "list"), "")
        self.assertIn(f"left at {before}", self.refresh_lines(result)[0])

    def test_publish_result_is_out_before_the_refresh_runs(self):
        self.open_and_commit("unbuffered")
        env, ready, release = self.blocking_git("fetch")
        # Block only the primary clone's fetch, not the publication's own.
        stand_in = self.root / "blocking-bin/git"
        stand_in.write_text(stand_in.read_text().replace(
            '[ "$arg" = "$FAKE_GIT_BLOCK" ]',
            '[ "$arg" = "$FAKE_GIT_BLOCK" ] && [ "$2" = ' + shlex.quote(str(self.operator_notes.resolve())) + ' ]'))
        publish = self.start("python3", str(TOOL), "publish", "unbuffered", **env)
        try:
            self.wait_until_blocked(ready, publish)
            self.assertIsNotNone(publish.line_containing("published docs/unbuffered", timeout=20),
                                 "a caller that gives up during the refresh must still have the result")
        finally:
            release.touch()
        status, output = publish.finish()
        self.assertEqual(status, 0, output)

    def test_publish_says_the_clone_advanced_when_only_the_guidance_notice_fails(self):
        (self.root / "state").mkdir()
        (self.root / "state/dots-sync").write_text("not a directory\n")
        agents = self.notes / "agents"
        agents.mkdir()
        (agents / "guidance.md").write_text("changed guidance\n")
        self.git(self.notes, "add", "agents")
        self.git(self.notes, "commit", "--quiet", "-m", "Update guidance")
        result, tip = self.publish_one("notice-fails")
        self.assertEqual(self.primary_head(), tip)
        lines = self.refresh_lines(result)
        self.assertEqual(len(lines), 1, result.stdout + result.stderr)
        self.assertIn(f"is at {tip}, but its guidance notice or render failed", lines[0])
        self.assertNotIn("Traceback", lines[0])
        self.assertNotIn("left at", lines[0])

    def test_publish_succeeds_when_the_refresh_cannot_fetch(self):
        self.git(self.operator_notes, "remote", "set-url", "origin", str(self.root / "gone.git"))
        before = self.primary_head()
        result, tip = self.publish_one("no-fetch")
        self.assertIn(f"published docs/no-fetch at {tip}", result.stdout)
        self.assertEqual(self.primary_head(), before)
        lines = self.refresh_lines(result)
        self.assertEqual(len(lines), 1, result.stdout + result.stderr)
        self.assertIn("fetch", lines[0])

    def guidance_publish(self, home):
        """Publish a change to shared guidance with HOME as the home directory holding the primary clone."""
        agents = self.notes / "agents"
        agents.mkdir()
        (agents / "global-work.md").write_text("Work guidance\n")
        (agents / "directions.md").write_text(
            "# Directions\n\n## d-abc123\n\n- scope: work\n- text: Read this.\n")
        self.git(self.notes, "add", "agents")
        self.git(self.notes, "commit", "--quiet", "-m", "Update guidance")
        self.env.update(HOME=str(home), MACHINE_CLASS="work")
        return self.publish_one("guidance")

    def test_publish_refresh_marks_and_renders_changed_guidance(self):
        home = self.root / "home"
        primary = home / "dev/repos/notes"
        primary.parent.mkdir(parents=True)
        self.operator_notes.rename(primary)
        self.operator_notes = primary
        self.env["NOTES_REPO"] = str(primary)
        _, tip = self.guidance_publish(home)
        self.assertEqual(self.primary_head(), tip)
        marker = self.root / "state/dots-sync/guidance-changed"
        self.assertEqual(marker.read_text().strip(), "commit=" + self.git(primary, "rev-parse", "HEAD"))
        self.assertIn("Read this.", (home / ".config/dots/agents/global-work.md").read_text())

    def test_publish_refresh_renders_no_guidance_from_a_clone_outside_home(self):
        home = self.root / "home"
        home.mkdir()
        _, tip = self.guidance_publish(home)
        self.assertEqual(self.primary_head(), tip)
        self.assertTrue((self.root / "state/dots-sync/guidance-changed").exists())
        self.assertFalse((home / ".config").exists())

    def test_publish_lock_refuses_without_merging_and_can_be_retried(self):
        self.open_and_commit("locked")
        lock = self.root / "state/notes-task/publish.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        self.env["NOTES_TASK_LOCK_WAIT"] = "0.5"
        holder = {"pid": os.getpid(), "phase": "sync", "since": time.time() - 40}
        lock.with_name("publish.lock.holder").write_text(json.dumps(holder))
        with lock.open("a+") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            before_main = self.git(self.notes, "rev-parse", "main")
            result = self.tool("publish", "locked", ok=False)
            self.assertIn("another notes publication is running", result.stderr)
            self.assertIn(f"waiting for publish.lock (holder pid {os.getpid()}, phase sync, age 4", result.stderr)
            self.assertIn(f"holder pid {os.getpid()}, phase sync, age 4", result.stderr.splitlines()[-1])
            self.assertEqual(self.git(self.notes, "rev-parse", "main"), before_main)
            self.assertFalse(self.sync_calls.exists())
            fcntl.flock(held, fcntl.LOCK_UN)
        self.tool("publish", "locked")

    def hold_retirement_lock(self):
        lock = self.root / "state/notes-task/retirement.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        held = lock.open("a+")
        self.addCleanup(held.close)
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return held

    def test_held_retirement_lock_times_out_open_and_publish_without_mutation(self):
        self.open_and_commit("busy")
        held = self.hold_retirement_lock()
        self.env["NOTES_TASK_LOCK_WAIT"] = "0.5"
        before_main = self.git(self.notes, "rev-parse", "main")
        for command in (("open", "other"), ("publish", "busy")):
            started = time.monotonic()
            result = self.tool(*command, ok=False)
            self.assertGreaterEqual(time.monotonic() - started, 0.4, "it waits before giving up")
            self.assertIn("still held retirement.lock after 0.5s", result.stderr)
        self.assertFalse((self.wt_root / "other").exists())
        self.assertEqual(self.git(self.notes, "rev-parse", "main"), before_main)
        self.assertFalse(self.sync_calls.exists())
        fcntl.flock(held, fcntl.LOCK_UN)
        self.tool("publish", "busy")

    def test_open_and_publish_wait_for_a_lock_released_within_the_window(self):
        self.open_and_commit("patient")
        self.env["NOTES_TASK_LOCK_WAIT"] = "30"
        held = self.hold_retirement_lock()
        waiting = [subprocess.Popen(["python3", str(TOOL), *command], env=self.env, text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                   for command in (("open", "later"), ("publish", "patient"))]
        time.sleep(1)
        self.assertTrue(all(process.poll() is None for process in waiting), "both are still waiting")
        fcntl.flock(held, fcntl.LOCK_UN)
        for process in waiting:
            out, err = process.communicate(timeout=60)
            self.assertEqual(process.returncode, 0, out + err)
        self.assertTrue((self.wt_root / "later").is_dir())
        self.assertTrue(self.sync_calls.exists())

    def test_publish_waits_for_a_publication_lock_released_within_the_window(self):
        self.open_and_commit("queued")
        self.env["NOTES_TASK_LOCK_WAIT"] = "30"
        lock = self.root / "state/notes-task/publish.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        with lock.open("a+") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            waiting = subprocess.Popen(["python3", str(TOOL), "publish", "queued"], env=self.env, text=True,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            # Release only once it reports waiting: under load its start can outlast any fixed sleep.
            reported = waiting.stderr.readline()
            self.assertIsNone(waiting.poll(), "it is still waiting")
            fcntl.flock(held, fcntl.LOCK_UN)
        out, err = waiting.communicate(timeout=60)
        self.assertEqual(waiting.returncode, 0, out + reported + err)
        self.assertIn("waiting for publish.lock (holder pid unknown", reported)
        self.assertFalse(lock.with_name("publish.lock.holder").exists())

    def blocking_git(self, block):
        """Environment for a git that, at its first argument equal to `block`, touches `ready` and then waits for
        `release` to exist (at most about a minute) before running; returns (environment, ready, release)."""
        bin_dir = self.root / "blocking-bin"
        if not bin_dir.exists():
            bin_dir.mkdir()
            # bash, not sh: dash clears the signal mask it starts with, and Git keeps it, so a stop a sync holds
            # back must stay held in this stand-in too.
            (bin_dir / "git").write_text(f"""#!/usr/bin/env bash
for arg in "$@"; do
  if [ -n "$FAKE_GIT_BLOCK" ] && [ "$arg" = "$FAKE_GIT_BLOCK" ]; then
    : > "$FAKE_GIT_READY"
    n=0
    while [ ! -e "$FAKE_GIT_RELEASE" ] && [ "$n" -lt 1200 ]; do sleep 0.05; n=$((n + 1)); done
    break
  fi
done
exec {shlex.quote(shutil.which("git"))} "$@"
""")
            (bin_dir / "git").chmod(0o755)
        self.blocks = getattr(self, "blocks", 0) + 1
        ready, release = self.root / f"git-ready-{self.blocks}", self.root / f"git-release-{self.blocks}"
        self.addCleanup(release.touch)
        return ({"PATH": f"{bin_dir}{os.pathsep}{self.env['PATH']}", "FAKE_GIT_BLOCK": block,
                 "FAKE_GIT_READY": str(ready), "FAKE_GIT_RELEASE": str(release)}, ready, release)

    def start(self, *command, **extra_env):
        running = Running(command, {**self.env, **extra_env})
        self.addCleanup(running.finish, 0)
        return running

    def start_in_foreground(self, *command, **extra_env):
        """Start `command` as a terminal's foreground job would be: Ctrl-C not ignored, and a process group of
        its own for the test to send it to, as the terminal does."""
        launch = ("import os, signal, sys\nos.setsid()\nsignal.signal(signal.SIGINT, signal.SIG_DFL)\n"
                  "os.execvp(sys.argv[1], sys.argv[1:])\n")
        return self.start(sys.executable, "-c", launch, *command, **extra_env)

    def reap_group(self, process):
        """At cleanup, kill `process`'s own process group if a failed test left it running, then reap it."""
        def reap():
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        self.addCleanup(reap)

    def wait_until_blocked(self, ready, running):
        deadline = time.monotonic() + 60
        while not ready.exists():
            if running.process.poll() is not None or time.monotonic() > deadline:
                self.fail(f"{running.command} never reached its blocked git: {running.read_rest()}")
            time.sleep(0.05)

    def use_real_syncdots(self):
        """Publish and the tests run the real syncdots, with a dots checkout that has nothing to sync or prune."""
        self.env["SYNCDOTS_BIN"] = str(TOOL.parent / "dots-sync.sh")
        self.env["DOTS_REPO"] = str(self.root / "dots-empty")
        (self.root / "dots-empty").mkdir()
        return {"NOTES_REPO": str(self.notes), "DOTS_SYNC_NOTES_ONLY": "1"}

    # Git keeps one FETCH_HEAD and one origin/main per clone, so a notes-task fetch, or publish moving main,
    # during a syncdots notes pull fails that pull. The two take one lock; these tests hold each side inside it.
    def test_open_publish_and_prune_wait_for_a_running_syncdots_notes_pull(self):
        sync_env = self.use_real_syncdots()
        self.open_and_commit("queued-publish")
        prune_env = {"NOTES_REPO": str(self.notes), "NOTES_TASK_ENABLE_PRUNE": "1"}
        for command, extra, effect in ((("open", "queued-open"), {}, str(self.wt_root / "queued-open")),
                                       (("publish", "queued-publish"), {}, "published docs/queued-publish"),
                                       (("prune", "--idle-hours", "0"), prune_env, "retire worktree queued-open")):
            with self.subTest(command=command[0]):
                git_env, ready, release = self.blocking_git("fetch")
                syncdots = self.start(self.env["SYNCDOTS_BIN"], "--quiet", **sync_env, **git_env)
                waiting = None
                try:
                    self.wait_until_blocked(ready, syncdots)
                    waiting = self.start("python3", str(TOOL), *command, **extra)
                    reported = waiting.line_containing("waiting for fetch.lock")
                    if reported is None:
                        self.fail(f"it ran during the pull: {waiting.read_rest()}")
                    self.assertIn("phase syncdots", reported)
                    self.assertIsNone(waiting.process.poll(), "it is still waiting")
                finally:
                    release.touch()
                    sync_status, sync_output = syncdots.finish()
                    status, output = waiting.finish() if waiting else (None, "")
                self.assertEqual(sync_status, 0, sync_output)
                self.assertEqual(status, 0, output)
                self.assertIn(effect, output)

    def test_syncdots_notes_pull_waits_for_open_publish_and_prune(self):
        sync_env = self.use_real_syncdots()
        self.open_and_commit("first-publish")
        prune_env = {"NOTES_REPO": str(self.notes), "NOTES_TASK_ENABLE_PRUNE": "1"}
        # publish holds the lock from its fetch through its fast-forward of main, so it is blocked at the latter.
        for block, command, extra, effect in (
                ("fetch", ("open", "first-open"), {}, str(self.wt_root / "first-open")),
                ("merge", ("publish", "first-publish"), {}, "published docs/first-publish"),
                ("fetch", ("prune", "--idle-hours", "0"), prune_env, "retire worktree first-open")):
            with self.subTest(command=command[0]):
                git_env, ready, release = self.blocking_git(block)
                holder = self.start("python3", str(TOOL), *command, **extra, **git_env)
                syncdots = None
                try:
                    self.wait_until_blocked(ready, holder)
                    syncdots = self.start(self.env["SYNCDOTS_BIN"], "--verbose", **sync_env)
                    reported = syncdots.line_containing("waiting for fetch.lock")
                    if reported is None:
                        self.fail(f"it pulled during {command[0]}: {syncdots.read_rest()}")
                    self.assertIn(f"phase {command[0]}", reported)
                    self.assertIsNone(syncdots.process.poll(), "it is still waiting")
                finally:
                    release.touch()
                    status, output = holder.finish()
                    sync_status, sync_output = syncdots.finish() if syncdots else (None, "")
                self.assertEqual(status, 0, output)
                self.assertIn(effect, output)
                self.assertEqual(sync_status, 0, sync_output)
                self.assertIn("result: ok", sync_output)

    # Held where a fast-forward of main has written main's new index but not yet moved main.
    FAST_FORWARD_OF_MAIN = ('[ "$hook" = reference-transaction ] && [ "$state" = prepared ] && '
                            '[[ $refs == *" refs/heads/main"* ]]')

    def install_pause_hooks(self, repo):
        """Hooks in `repo` that pause, once, the git of a process started with FAKE_PAUSE_WHEN when that condition
        holds in the hook: touch FAKE_PAUSE_READY, then wait for FAKE_PAUSE_RELEASE (at most about a minute)."""
        hooks = Path(self.git(repo, "rev-parse", "--path-format=absolute", "--git-path", "hooks"))
        hooks.mkdir(exist_ok=True)
        for hook in ("reference-transaction", "post-rewrite"):
            (hooks / hook).write_text("""#!/usr/bin/env bash
hook=${0##*/} state=$1 refs=$(cat)
[ -n "$FAKE_PAUSE_WHEN" ] && [ ! -e "$FAKE_PAUSE_READY" ] || exit 0
eval "$FAKE_PAUSE_WHEN" || exit 0
: > "$FAKE_PAUSE_READY"
n=0
while [ ! -e "$FAKE_PAUSE_RELEASE" ] && [ "$n" -lt 1200 ]; do sleep 0.05; n=$((n + 1)); done
""")
            (hooks / hook).chmod(0o755)

    def test_legacy_publish_waits_for_a_syncdots_pull_part_way_through_instead_of_refusing(self):
        # The bug fixed: publish checked the integration clone before taking fetch.lock, so a syncdots pull
        # part-way through read as local changes or a rebase in progress there, and publish refused.
        sync_env = {**self.use_real_syncdots(), "NOTES_REPO": str(self.operator_notes)}
        self.install_pause_hooks(self.operator_notes)
        racer = self.root / "pull-racer"
        self.git(self.root, "clone", "--quiet", str(self.remote), str(racer))
        self.configure(racer)
        rebase_merge = Path(self.git(self.operator_notes, "rev-parse", "--path-format=absolute", "--git-path",
                                     "rebase-merge"))
        # Where each pull is held: part-way through a fast-forward of main, and a rebase that has put HEAD back on
        # main (post-rewrite runs then) but not yet removed rebase-merge.
        for task, local_commit, pause_when, held in (
                ("pull-fast-forward", False, self.FAST_FORWARD_OF_MAIN,
                 lambda: self.git(self.operator_notes, "status", "--porcelain", "--untracked-files=no") != ""),
                ("pull-rebase", True, '[ "$hook" = post-rewrite ]', rebase_merge.is_dir)):
            with self.subTest(pull=task):
                self.git(self.operator_notes, "branch", f"docs/{task}")
                path = Path(self.tool("open", task).stdout.strip())
                (path / f"{task}.md").write_text("legacy\n")
                self.git(path, "add", "--all")
                self.git(path, "commit", "--quiet", "-m", f"docs: {task}")
                if local_commit:
                    (self.operator_notes / "unsynced.md").write_text("committed, not yet pushed\n")
                    self.git(self.operator_notes, "add", "unsynced.md")
                    self.git(self.operator_notes, "commit", "--quiet", "-m", "unsynced")
                (racer / f"{task}-elsewhere.md").write_text("from another machine\n")
                self.git(racer, "add", "--all")
                self.git(racer, "commit", "--quiet", "-m", f"elsewhere before {task}")
                self.git(racer, "pull", "--quiet", "--rebase")
                self.git(racer, "push", "--quiet")
                ready, release = self.root / f"pause-ready-{task}", self.root / f"pause-release-{task}"
                self.addCleanup(release.touch)
                syncdots = self.start(self.env["SYNCDOTS_BIN"], "--quiet", **sync_env,
                                      FAKE_PAUSE_WHEN=pause_when, FAKE_PAUSE_READY=str(ready),
                                      FAKE_PAUSE_RELEASE=str(release))
                publish = None
                try:
                    self.wait_until_blocked(ready, syncdots)
                    self.assertTrue(held(), "the pull is held part-way through")
                    publish = self.start("python3", str(TOOL), "publish", task)
                    reported = publish.line_containing("waiting for fetch.lock")
                    if reported is None:
                        self.fail(f"it checked the clone during the pull: {publish.read_rest()}")
                    self.assertIn("phase syncdots", reported)
                    self.assertIsNone(publish.process.poll(), "it is still waiting")
                finally:
                    release.touch()
                    sync_status, sync_output = syncdots.finish()
                    status, output = publish.finish() if publish else (None, "")
                self.assertEqual(sync_status, 0, sync_output)
                self.assertEqual(status, 0, output)
                self.assertIn(f"published docs/{task}", output)

    def test_syncdots_waits_for_a_legacy_publish_part_way_through_its_fast_forward_instead_of_a_dirty_sync(self):
        # The bug fixed: syncdots checked the notes clone for tracked edits before taking fetch.lock, so publish's
        # fast-forward of main, part-way through, read as staged changes there, and syncdots took its
        # dirty-checkout sync instead of the pull.
        sync_env = {**self.use_real_syncdots(), "NOTES_REPO": str(self.operator_notes)}
        self.install_pause_hooks(self.operator_notes)
        self.git(self.operator_notes, "branch", "docs/legacy")
        path = Path(self.tool("open", "legacy").stdout.strip())
        (path / "legacy.md").write_text("legacy\n")
        self.git(path, "add", "--all")
        self.git(path, "commit", "--quiet", "-m", "docs: legacy")
        ready, release = self.root / "pause-ready", self.root / "pause-release"
        self.addCleanup(release.touch)
        publish = self.start("python3", str(TOOL), "publish", "legacy", FAKE_PAUSE_WHEN=self.FAST_FORWARD_OF_MAIN,
                             FAKE_PAUSE_READY=str(ready), FAKE_PAUSE_RELEASE=str(release))
        syncdots = None
        try:
            self.wait_until_blocked(ready, publish)
            self.assertNotEqual(self.git(self.operator_notes, "status", "--porcelain", "--untracked-files=no"), "",
                                "the fast-forward is held part-way through")
            # --verbose shows the wait for fetch.lock, which syncdots otherwise shows only on failure.
            syncdots = self.start(self.env["SYNCDOTS_BIN"], "--verbose", **sync_env)
            reported = syncdots.line_containing("waiting for fetch.lock")
            if reported is None:
                self.fail(f"it never waited for fetch.lock: {syncdots.read_rest()}")
            self.assertIn("phase publish", reported)
        finally:
            release.touch()
            sync_status, sync_output = syncdots.finish() if syncdots else (None, "")
            status, output = publish.finish()
        self.assertEqual(sync_status, 0, sync_output)
        self.assertIn("  notes_pull,ok,", sync_output)
        self.assertNotIn("notes_dirty_sync", sync_output)
        self.assertEqual(status, 0, output)
        self.assertIn("published docs/legacy", output)

    def stop_at_first_commit_editor(self):
        editor = self.root / "stop-editor.sh"
        editor.write_text("#!/bin/sh\nsed 's/^pick/edit/' \"$1\" > \"$1.new\" && mv \"$1.new\" \"$1\"\n")
        editor.chmod(0o755)
        return str(editor)

    def test_syncdots_keeps_a_notes_rebase_it_did_not_start(self):
        sync_env = self.use_real_syncdots()
        # Stopped at its first commit, as a person's own rebase would be when a pull finds it.
        self.git(self.notes, "-c", f"sequence.editor={self.stop_at_first_commit_editor()}", "rebase", "-i", "--root")
        stopped = Path(self.git(self.notes, "rev-parse", "--path-format=absolute", "--git-path", "rebase-merge"))
        self.assertTrue(stopped.is_dir())
        syncdots = self.start(self.env["SYNCDOTS_BIN"], "--quiet", **sync_env)
        status, output = syncdots.finish()
        self.assertNotEqual(status, 0, output)
        self.assertTrue(stopped.is_dir(), f"syncdots aborted a rebase it did not start: {output}")

    def test_syncdots_rolls_back_the_notes_rebase_its_own_pull_started(self):
        sync_env = self.use_real_syncdots()
        racer = self.root / "rollback-racer"
        self.git(self.root, "clone", "--quiet", str(self.remote), str(racer))
        self.configure(racer)
        for clone, text in ((racer, "remote side\n"), (self.notes, "local side\n")):
            (clone / "same.md").write_text(text)
            self.git(clone, "add", "same.md")
            self.git(clone, "commit", "-q", "-m", "same file")
        self.git(racer, "push", "-q", "origin", "HEAD:main")
        syncdots = self.start(self.env["SYNCDOTS_BIN"], "--quiet", **sync_env)
        status, output = syncdots.finish()
        self.assertNotEqual(status, 0, output)
        rebase = Path(self.git(self.notes, "rev-parse", "--path-format=absolute", "--git-path", "rebase-merge"))
        self.assertFalse(rebase.exists(), f"the failed pull left its rebase behind: {output}")
        self.assertEqual((self.notes / "same.md").read_text(), "local side\n")

    def test_with_fetch_lock_keeps_the_lock_until_what_a_killed_command_started_has_stopped(self):
        # The bug fixed: killing a sync freed the notes fetch lock while the Git it started still wrote.
        lock = [sys.executable, str(TOOL), "with-fetch-lock", "--wait", "0", "--"]
        ready, finished = self.root / "writer-ready", self.root / "writer-finish"
        self.addCleanup(finished.touch)
        # It also ends once this test's folder is gone, so a failed run leaves no writer behind.
        writer = (f"import pathlib, time\nfinished = pathlib.Path({str(finished)!r})\n"
                  f"pathlib.Path({str(ready)!r}).touch()\n"
                  f"while finished.parent.exists() and not finished.exists(): time.sleep(0.05)\n")
        # The writer stands in for Git under timeout(1): a process group of its own, which a stop sent to the
        # sync's group does not reach. Like a shell's, its parent passes on the descriptors it inherited.
        command = ("import subprocess, sys\n"
                   f"subprocess.Popen([sys.executable, '-c', {writer!r}], start_new_session=True, close_fds=False)"
                   ".wait()\n")
        wrapper = subprocess.Popen([*lock, sys.executable, "-c", command], env=self.env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        self.reap_group(wrapper)
        deadline = time.monotonic() + 30
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(ready.exists(), "the writer started")
        os.killpg(wrapper.pid, signal.SIGKILL)  # the wrapper and its command; nothing can unwind
        self.assertEqual(wrapper.wait(timeout=30), -signal.SIGKILL)
        contender = subprocess.run([*lock, "true"], env=self.env, capture_output=True, text=True)
        self.assertNotEqual(contender.returncode, 0, "the lock was freed while the writer still ran")
        self.assertIn("still held fetch.lock", contender.stderr)
        finished.touch()
        after = subprocess.run([sys.executable, str(TOOL), "with-fetch-lock", "--wait", "30", "--", "true"],
                               env=self.env, capture_output=True, text=True)
        self.assertEqual(after.returncode, 0, f"the lock is freed once the writer exits: {after.stderr}")

    @unittest.skipUnless(shutil.which("timeout") or shutil.which("gtimeout"), "needs timeout(1) or gtimeout, which runs the fetch in its own group")
    def test_a_killed_dirty_sync_keeps_the_fetch_lock_until_its_fetch_exits(self):
        # The bug fixed: killing a sync freed the notes fetch lock while the Git it started still wrote. The Git a
        # dirty-checkout sync starts must hold the lock too.
        helper = TOOL.with_name("dots-sync-dirty.py")
        (self.notes / "README.md").write_text("an uncommitted edit\n")
        git_env, ready, release = self.blocking_git("fetch")
        lock = [sys.executable, str(TOOL), "with-fetch-lock", "--wait", "0", "--"]
        sync = subprocess.Popen([*lock, sys.executable, str(helper), str(self.notes), str(self.root / "dirty-scratch")],
                                env={**self.env, **git_env, "DOTS_SYNC_NET_TIMEOUT": "60"}, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        self.reap_group(sync)
        deadline = time.monotonic() + 30
        while not ready.exists() and sync.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(ready.exists(), "the sync reached its fetch")
        os.killpg(sync.pid, signal.SIGKILL)  # the lock wrapper and the helper; not the fetch, in timeout's group
        self.assertEqual(sync.wait(timeout=30), -signal.SIGKILL)
        contender = subprocess.run([*lock, "true"], env=self.env, capture_output=True, text=True)
        self.assertNotEqual(contender.returncode, 0, "the lock was freed while the fetch still ran")
        self.assertIn("still held fetch.lock", contender.stderr)
        release.touch()
        after = subprocess.run([sys.executable, str(TOOL), "with-fetch-lock", "--wait", "30", "--", "true"],
                               env=self.env, capture_output=True, text=True)
        self.assertEqual(after.returncode, 0, f"the lock is freed once the fetch exits: {after.stderr}")

    def test_a_cancelled_dirty_sync_unwinds_and_removes_its_scratch_checkout(self):
        helper = TOOL.with_name("dots-sync-dirty.py")
        (self.notes / "local.md").write_text("committed locally\n")
        self.git(self.notes, "add", "local.md")
        self.git(self.notes, "commit", "-q", "-m", "local")
        (self.notes / "README.md").write_text("an uncommitted edit\n")
        git_env, ready, release = self.blocking_git("rebase")
        scratch = self.root / "dirty-scratch"
        sync = self.start("python3", str(helper), str(self.notes), str(scratch), "rebase", **git_env)
        self.wait_until_blocked(ready, sync)
        sync.process.terminate()
        status, output = sync.finish()
        release.touch()
        self.assertEqual(status, 128 + 15, output)
        self.assertFalse(Path(self.git(self.notes, "rev-parse", "--path-format=absolute",
                                       "--git-path", "index.lock")).exists(), "an index lock was stranded")
        self.assertEqual(list(scratch.glob("*")), [], "the scratch checkout was left behind")

    def test_a_dirty_sync_stopped_while_removing_its_scratch_checkout_still_removes_it(self):
        # The bug fixed: a Ctrl-C during that cleanup cut it short and left the scratch checkout registered.
        helper = TOOL.with_name("dots-sync-dirty.py")
        (self.notes / "README.md").write_text("an uncommitted edit\n")
        git_env, ready, release = self.blocking_git("remove")
        scratch = self.root / "dirty-scratch"
        sync = self.start_in_foreground("python3", str(helper), str(self.notes), str(scratch), "rebase", **git_env)
        self.wait_until_blocked(ready, sync)
        os.killpg(sync.process.pid, signal.SIGINT)  # Ctrl-C reaches the sync and the Git it runs
        release.touch()
        status, output = sync.finish()
        self.assertEqual(status, 128 + signal.SIGINT, output)
        self.assertEqual(list(scratch.glob("*")), [], "the scratch checkout was left behind")
        self.assertEqual(self.git(self.notes, "worktree", "list", "--porcelain").count("worktree "), 1,
                         "the scratch checkout is still registered")
        self.assertEqual((self.notes / "README.md").read_text(), "an uncommitted edit\n")

    def test_a_dirty_sync_cancelled_while_it_holds_the_index_lock_releases_it(self):
        # The bugs fixed: a stop during the push, or a second stop (Ctrl-C) while the sync released the index
        # lock, left that lock behind.
        helper = TOOL.with_name("dots-sync-dirty.py")
        branch = self.git(self.notes, "symbolic-ref", "HEAD")
        index_lock = Path(self.git(self.notes, "rev-parse", "--path-format=absolute", "--git-path", "index.lock"))
        second_stop = ("import os, signal, subprocess\n"
                       "class SecondStop(subprocess.Popen):\n"
                       "    def wait(self, timeout=None):\n"
                       "        if 'update-ref' in self.args and not getattr(self, 'stopped', False):\n"
                       "            self.stopped = True  # the sync waits for its ref transaction as it unlocks\n"
                       "            os.kill(os.getpid(), signal.SIGINT)\n"
                       "        return super().wait(timeout)\n"
                       "subprocess.Popen = SecondStop\n")
        for stops in ("one stop", "a second stop while it unlocks"):
            with self.subTest(stops=stops):
                old = self.git(self.notes, "rev-parse", "HEAD")
                (self.notes / "next.md").write_text(f"next after {stops}\n")
                self.git(self.notes, "add", "next.md")
                self.git(self.notes, "commit", "-q", "-m", "next")
                new = self.git(self.notes, "rev-parse", "HEAD")
                self.git(self.notes, "reset", "-q", "--hard", old)
                driver = (f"import importlib.util, sys\n"
                          f"spec = importlib.util.spec_from_file_location('dirty', {str(helper)!r})\n"
                          f"dirty = importlib.util.module_from_spec(spec); spec.loader.exec_module(dirty)\n"
                          f"{second_stop if stops != 'one stop' else ''}"
                          f"dirty.unwind_on_cancel()\n"
                          f"dirty.advance(dirty.Path({str(self.notes)!r}), {branch!r}, {old!r}, {new!r}, 'origin', "
                          f"'refs/heads/main')\n")
                git_env, ready, release = self.blocking_git("push")
                sync = self.start_in_foreground("python3", "-c", driver, **git_env)
                self.wait_until_blocked(ready, sync)
                self.assertTrue(index_lock.exists(), "the push runs while the sync owns the index lock")
                sync.process.terminate()
                status, output = sync.finish()
                release.touch()
                self.assertEqual(status, 128 + signal.SIGTERM, output)
                self.assertFalse(index_lock.exists(), "the index lock was stranded")
                self.assertEqual(self.git(self.notes, "rev-parse", branch), old)

    @unittest.skipUnless(sys.platform != "win32", "needs a terminal")
    def test_with_fetch_lock_command_can_still_read_the_terminal(self):
        import pty
        command = [sys.executable, str(TOOL), "with-fetch-lock", "--", "sh", "-c",
                   'printf "Password: "; read answer < /dev/tty; echo "got $answer"']
        pid, master = pty.fork()
        if pid == 0:
            os.execve(command[0], command, self.env)
        import select
        deadline, seen = time.monotonic() + 30, b""

        def read_until(text):
            nonlocal seen
            while text not in seen and time.monotonic() < deadline:
                if select.select([master], [], [], 0.2)[0]:
                    try:
                        seen += os.read(master, 1024)
                    except OSError:
                        return

        read_until(b"Password:")
        os.write(master, b"hunter\n")
        read_until(b"got hunter")
        try:
            end = time.monotonic() + 10
            while not (done := os.waitpid(pid, os.WNOHANG))[0] and time.monotonic() < end:
                time.sleep(0.05)
            if not done[0]:
                os.kill(pid, 9)
                done = os.waitpid(pid, 0)
            status = done[1]
        finally:
            os.close(master)
        self.assertIn(b"got hunter", seen)
        self.assertEqual(os.waitstatus_to_exitcode(status), 0)

    def test_non_fast_forward_sync_failure_is_retryable(self):
        path = self.open_and_commit("retry")
        initial = self.git(self.remote, "rev-parse", "refs/heads/main")
        fail_once = self.root / "sync-fail-once"
        self.env["FAKE_SYNCDOTS_FAIL_ONCE"] = str(fail_once)
        first = self.tool("publish", "retry", ok=False)
        self.assertIn("keeps the local fast-forward for retry", first.stderr)
        local_merge = self.git(self.notes, "rev-parse", "main")
        self.assertNotEqual(local_merge, initial)
        self.assertEqual(self.git(self.remote, "rev-parse", "refs/heads/main"), initial)

        racer = self.root / "racer"
        self.git(self.root, "clone", "--quiet", str(self.remote), str(racer))
        self.configure(racer)
        (racer / "concurrent.md").write_text("concurrent remote change\n")
        self.git(racer, "add", "concurrent.md")
        self.git(racer, "commit", "--quiet", "-m", "concurrent remote change")
        self.git(racer, "push", "--quiet")

        self.tool("publish", "retry")
        remote_head = self.git(self.remote, "rev-parse", "refs/heads/main")
        self.git(self.notes, "fetch", "--quiet")
        # The sync rebases the unpushed local fast-forward, so the commit is patch-equivalent, not an ancestor.
        self.assertNotIn("+", self.git(self.notes, "cherry", "origin/main", "docs/retry"))
        self.assertEqual(self.git(self.remote, "rev-list", "--min-parents=2", "--count", remote_head), "0")
        self.assertEqual(self.git(self.remote, "show", f"{remote_head}:concurrent.md"), "concurrent remote change")

    def test_publish_conflict_restores_canonical_main(self):
        path = self.open_and_commit("t1", "task side\n")
        (self.notes / "t1.md").write_text("main side\n")
        self.git(self.notes, "add", "t1.md")
        self.git(self.notes, "commit", "--quiet", "-m", "main edit")
        result = self.tool("publish", "t1", ok=False)
        self.assertIn("conflicts with main", result.stderr)
        self.assertEqual(self.git(self.notes, "status", "--porcelain"), "")
        self.assertEqual(self.git(path, "status", "--porcelain"), "")
        self.assertEqual(self.git(path, "branch", "--show-current"), "docs/t1")
        self.assertFalse(Path(self.git(path, "rev-parse", "--path-format=absolute", "--git-path", "rebase-merge")).exists())
        self.assertTrue(path.exists())

    def test_publish_reports_nonconflict_rebase_failure(self):
        self.open_and_commit("signing")
        bin_dir = Path(self.env["AKAGENT_BIN"]).parent
        wrapper = bin_dir / "git"
        real_git = shutil.which("git")
        self.fake(wrapper, f"""
import os, subprocess, sys
args = sys.argv[1:]
if "rebase" in args and "--abort" not in args:
    print("configured signer failed", file=sys.stderr)
    sys.exit(1)
os.execv({real_git!r}, [{real_git!r}, *args])
""")
        self.env["PATH"] = f"{bin_dir}:{self.env['PATH']}"

        result = self.tool("publish", "signing", ok=False)

        self.assertIn("rebase failed without content conflicts", result.stderr)
        self.assertIn("configured signer failed", result.stderr)
        self.assertEqual(self.git(self.notes, "status", "--porcelain"), "")
        self.assertFalse(self.sync_calls.exists())

    def test_shared_guidance_conflict_aborts_without_preference_resolution(self):
        path = Path(self.tool("open", "guidance").stdout.strip())
        guidance = path / "agents/skills/example/SKILL.md"
        guidance.parent.mkdir(parents=True)
        guidance.write_text("agent side\n")
        self.git(path, "add", "agents/skills/example/SKILL.md")
        self.git(path, "commit", "--quiet", "-m", "agent guidance edit")
        main_guidance = self.notes / "agents/skills/example/SKILL.md"
        main_guidance.parent.mkdir(parents=True)
        main_guidance.write_text("existing shared guidance\n")
        self.git(self.notes, "add", "agents/skills/example/SKILL.md")
        self.git(self.notes, "commit", "--quiet", "-m", "main guidance edit")
        before = self.git(self.notes, "rev-parse", "main")

        result = self.tool("publish", "guidance", ok=False)

        self.assertIn("conflicts in shared agent guidance", result.stderr)
        self.assertIn("Preserve both sides", result.stderr)
        self.assertEqual(self.git(self.notes, "rev-parse", "main"), before)
        self.assertEqual(self.git(self.notes, "status", "--porcelain"), "")
        self.assertTrue(path.exists())
        self.assertFalse(self.sync_calls.exists())

    def conflict_stderr(self, task, names):
        """Publish a task whose files were added differently on main; return what publish said."""
        path = Path(self.tool("open", task).stdout.strip())
        for tree, side in ((path, "task side\n"), (self.notes, "main side\n")):
            for name in names:
                (tree / name).parent.mkdir(parents=True, exist_ok=True)
                (tree / name).write_text(side)
                self.git(tree, "add", name)
            self.git(tree, "commit", "--quiet", "-m", side.strip())
        before = self.git(self.notes, "rev-parse", "main")
        result = self.tool("publish", task, ok=False)
        self.assertEqual(self.git(self.notes, "rev-parse", "main"), before)
        self.assertEqual(self.git(self.notes, "status", "--porcelain"), "")
        return result.stderr

    def test_eval_code_conflict_prints_the_normal_steps(self):
        stderr = self.conflict_stderr("evalcode", ["agents/evals/floor/arms.py", "agents/evals/x/wake.mjs",
                                                   "agents/evals/x/fixture.c"])
        self.assertIn("git rebase --continue", stderr)
        self.assertNotIn("shared agent guidance", stderr)

    def test_other_agents_conflicts_still_stop_for_the_operator(self):
        names = ["AGENTS.md", "agents/directions.md", "agents/global-personal.md", "agents/guidance/x.md",
                 "agents/skills/x/scripts/x.py", "agents/unknown/x.py", "agents/evals/README.md",
                 "agents/evals/x/prompt.md", "agents/evals/x/cases.json", "agents/evals/x/containment.sb",
                 "agents/evals/x/no-suffix", "agents/evals/skills/deny_bash_hook.py",
                 "agents/evals/x/trial_guard.py", "agents/evals/hooks/x.py", "agents/evals/x/settings.py",
                 "agents/evals/x/policy.py"]
        for number, name in enumerate(names):
            with self.subTest(name=name):
                self.assertIn("conflicts in shared agent guidance", self.conflict_stderr(f"strict{number}", [name]))

    def test_eval_code_beside_guidance_still_stops(self):
        stderr = self.conflict_stderr("mixed", ["agents/evals/floor/arms.py", "agents/skills/x/SKILL.md"])
        self.assertIn("conflicts in shared agent guidance", stderr)

    def test_guidance_conflict_with_a_name_git_would_quote_still_stops(self):
        self.git(self.notes, "config", "core.quotePath", "true")
        stderr = self.conflict_stderr("quoted", ["agents/skills/x/\u00e9.md"])
        self.assertIn("conflicts in shared agent guidance", stderr)

    def test_guidance_conflict_with_a_non_utf8_name_aborts_and_stops(self):
        # Only origin has the name, so publish reaches the rebase: a task edit of a file origin renamed.
        old, new = "agents/skills/x/a.md", os.fsdecode(b"agents/skills/x/\xff.md")
        try:
            (self.root / os.path.basename(new)).touch()
        except OSError as error:
            if error.errno != errno.EILSEQ:
                raise
            self.skipTest("this filesystem (macOS APFS) refuses a name that is not UTF-8")
        body = "".join(f"line {number}\n" for number in range(10))
        (self.notes / old).parent.mkdir(parents=True)
        (self.notes / old).write_text(body)
        self.git(self.notes, "add", old)
        self.git(self.notes, "commit", "--quiet", "-m", "base")
        self.git(self.notes, "push", "--quiet", "origin", "main")
        path = Path(self.tool("open", "bytes").stdout.strip())
        (path / old).write_text(body + "task side\n")
        self.git(path, "commit", "--quiet", "-am", "task side")
        self.git(self.notes, "mv", old, new)
        (self.notes / new).write_text(body + "main side\n")
        self.git(self.notes, "commit", "--quiet", "-am", "main side")
        self.git(self.notes, "push", "--quiet", "origin", "main")

        result = self.tool("publish", "bytes", ok=False)

        self.assertIn("conflicts in shared agent guidance", result.stderr)
        self.assertEqual(self.git(path, "symbolic-ref", "--short", "HEAD"), "docs/bytes")

    def test_publish_refuses_uncommitted_worktree(self):
        path = self.open_and_commit("t1")
        (path / "t1.md").write_text("unsaved\n")
        result = self.tool("publish", "t1", ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("uncommitted", result.stderr)

    def test_publish_rejects_wrong_branch_and_missing_expected_branch_without_sync(self):
        path = Path(self.tool("open", "t1").stdout.strip())
        self.git(path, "checkout", "--detach")
        self.git(path, "branch", "-D", "docs/t1")
        before_main = self.git(self.notes, "rev-parse", "main")
        result = self.tool("publish", "t1", ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("expected docs/t1", result.stderr)
        self.assertFalse(self.sync_calls.exists())
        self.assertEqual(self.git(self.notes, "rev-parse", "main"), before_main)
        self.assertNotIn("docs/t1", self.branches())
        self.assertEqual(self.git(path, "branch", "--show-current"), "")

    def test_prune_removes_published_worktree_and_keeps_evidence(self):
        path = self.open_and_commit("t1")
        self.tool("publish", "t1")
        (path / "tmp").mkdir()
        (path / "tmp" / "shot.png").write_text("evidence")
        self.tool("prune", "--idle-hours", "0")
        self.assertFalse(path.exists())
        self.assertEqual(next((self.notes / "tmp" / "t1").glob("*/tmp/shot.png")).read_text(), "evidence")

    def test_prune_keeps_unpublished_dirty_live_and_occupied_worktrees(self):
        self.open_and_commit("unpublished")
        dirty = self.open_and_commit("dirty")
        self.tool("publish", "dirty")
        (dirty / "dirty.md").write_text("edit\n")
        live = self.open_and_commit("live")
        self.tool("publish", "live")
        occupied = self.open_and_commit("occupied")
        self.tool("publish", "occupied")
        self.tasks.write_text(json.dumps({"tasks": [{"id": "live", "status": "waiting"}]}))
        self.panes.write_text(f"{occupied}/sub\n")
        self.tool("prune", "--idle-hours", "0")
        for name in ("unpublished", "dirty", "live", "occupied"):
            self.assertTrue((self.wt_root / name).exists(), name)
            self.assertIn(f"docs/{name}", self.branches())

    def test_prune_sees_hc_terminal_without_hc_terminal_id(self):
        path = self.open_and_commit("blind")
        self.tool("publish", "blind")
        self.fake(Path(self.env["TMUX_BIN"]), "raise SystemExit(1)")
        self.fake(Path(self.env["HC_BIN"]), """import json, sys
if sys.argv[1] == "get":
    print(json.dumps({"foreground": {"cwd": %r}}))
else:
    print(json.dumps({"terminals": [{"address": "t1", "cwd": "/elsewhere"}]}))
""" % (str(path) + "/sub"))
        self.assertEqual(self.env["HC_TERMINAL_ID"], "")
        self.tool("prune", "--idle-hours", "0")
        self.assertTrue(path.exists(), "a live hc agent inside the worktree must hold it")
        self.assertIn("docs/blind", self.branches())

    def test_prune_refuses_when_no_pane_source_answers(self):
        path = self.open_and_commit("nodata")
        self.tool("publish", "nodata")
        self.fake(Path(self.env["TMUX_BIN"]), "raise SystemExit(1)")
        self.env["HC_BIN"] = str(self.root / "missing-hc")
        result = self.tool("prune", "--idle-hours", "0", ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no tmux or hc source answered", result.stderr)
        self.assertTrue(path.exists())
        self.assertIn("docs/nodata", self.branches())

    def test_prune_preserves_hidden_tracked_edits_in_both_clones(self):
        agent = Path(self.tool("open", "hidden-agent").stdout.strip())
        legacy = self.open_legacy("hidden-legacy")
        for path, flag in ((agent, "--assume-unchanged"), (legacy, "--skip-worktree")):
            self.git(path, "update-index", flag, "README.md")
        for path in (agent, legacy):
            (path / "README.md").write_bytes(b"only copy")
            tip = self.git(path, "rev-parse", "HEAD")
            index = self.git(path, "ls-files", "--stage", "-v")
            self.prune_all("--idle-hours", "0")
            self.assertIn("index flags", self.park(path.name, "--checkpoint-dirty", ok=False).stderr)
            self.assertEqual((path / "README.md").read_bytes(), b"only copy")
            self.assertEqual(self.git(path, "ls-files", "--stage", "-v"), index)
            self.assertEqual(self.git(path, "rev-parse", "HEAD"), tip)

    def test_merge_only_resolution_stays_reachable(self):
        path = Path(self.tool("open", "resolution").stdout.strip())
        base = self.git(path, "rev-parse", "HEAD")
        self.git(self.notes, "commit", "--allow-empty", "-m", "published parent")
        self.git(self.notes, "push")
        self.git(path, "merge", "--no-ff", "--no-commit", "main")
        (path / "resolution").write_text("merge-only")
        self.git(path, "add", "resolution")
        self.git(path, "commit", "-m", "custom resolution")
        merge = self.git(path, "rev-parse", "HEAD")
        self.assertEqual(self.git(path, "rev-parse", "HEAD^1"), base)
        self.assertEqual(self.git(path, "cherry", "origin/main", merge), "")
        self.tool("prune", "--idle-hours", "0")
        self.assertEqual(self.git(path, "show", ":resolution"), "merge-only")
        self.git(self.notes, "worktree", "remove", str(path))
        self.tool("open", "resolution")
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), merge)
        self.assertIn("unpublished merge", self.tool("publish", "resolution", ok=False).stderr)
        self.assertEqual(self.git(path, "show", "HEAD:resolution"), "merge-only")
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), merge)

    def test_prune_recognizes_rebased_patch_and_preserves_original_branch(self):
        path = self.open_and_commit("t1")
        # Simulate the old flow: the same patch lands upstream under a different commit.
        self.git(self.notes, "commit", "--quiet", "--allow-empty", "-m", "main moved, so the pick is another commit")
        self.git(self.notes, "cherry-pick", "docs/t1")
        self.git(self.notes, "push", "--quiet")
        before = self.git(path, "rev-parse", "HEAD")
        self.tool("prune", "--idle-hours", "0")
        self.assertFalse(path.exists())
        self.assertEqual(self.git(self.notes, "rev-parse", "docs/t1"), before)

    def test_fresh_removal_checks_hold_changed_checkout(self):
        from unittest.mock import patch

        path = self.open_and_commit("recheck")
        self.tool("publish", "recheck")
        tip = self.git(path, "rev-parse", "HEAD")
        module = self.load_module()
        module.NOTES, module.ROOT = self.notes, self.wt_root
        candidate = module.RemovalCandidate("prune", path, "docs/recheck", tip)
        empty = module.Ownership(set(), set(), set(), set(), [])
        self.assertIsNone(module.removal_hold(candidate, owned=empty))
        for updated, reason in (
            (module.Ownership({str(path)}, set(), set(), set(), []), "owned by a live task"),
            (module.Ownership(set(), set(), set(), set(), [path / "sub"]), "pane is inside"),
        ):
            with self.subTest(reason=reason), patch.object(module, "strict_ownership", return_value=updated):
                with self.assertRaisesRegex(SystemExit, reason):
                    module.remove_checkout(candidate)
                self.assertTrue(path.exists())

        with patch.object(module, "strict_ownership", return_value=empty):
            dirty = path / "untracked"
            dirty.write_text("keep me")
            with self.assertRaisesRegex(SystemExit, "uncommitted changes"):
                module.remove_checkout(candidate)
            self.assertEqual(dirty.read_text(), "keep me")
            dirty.unlink()

            old = self.git(path, "rev-parse", "HEAD^")
            self.git(self.notes, "update-ref", "refs/heads/docs/recheck", old, tip)
            with self.assertRaisesRegex(SystemExit, "tip changed"):
                module.remove_checkout(candidate)
            self.assertTrue(path.exists())

    def test_extra_branch_can_be_checked_out_during_retirement(self):
        path = Path(self.tool("open", "extra").stdout.strip())
        tip = self.git(path, "rev-parse", "HEAD")
        self.git(self.notes, "worktree", "remove", str(path))
        other = self.root / "other"
        self.tool("open", "retire-me")
        self.wrap_retirement(f"""    import subprocess
    if not Path({str(other)!r}).exists():
        subprocess.run(["git", "-C", {str(self.notes)!r}, "worktree", "add", {str(other)!r}, "docs/extra"], check=True)""")
        self.tool("prune", "--idle-hours", "0")
        self.assertEqual(self.git(other, "symbolic-ref", "HEAD"), "refs/heads/docs/extra")
        self.assertEqual(self.git(other, "rev-parse", "HEAD"), tip)
        self.assertEqual(self.git(other, "show", ":README.md"), "notes")

    def test_symbolic_task_branch_is_held_and_never_deletes_its_target(self):
        ref = "refs/heads/docs/alias"
        tip = self.git(self.notes, "rev-parse", "main")
        self.git(self.notes, "symbolic-ref", ref, "refs/heads/main")
        self.tool("prune", "--idle-hours", "0")
        self.assertEqual(self.git(self.notes, "symbolic-ref", ref), "refs/heads/main")
        self.assertEqual(self.git(self.notes, "rev-parse", ref), tip)

    def test_no_destructive_checkout_or_ref_cleanup(self):
        import ast
        tree = ast.parse(TOOL.read_text())
        # Reclaim drops the registration of the one checkout it emptied, and open that of a retired checkout
        # whose folder is already gone; their behavior tests cover what survives.
        for function, name in (("finish_reclaim", "path"), ("drop_missing_retired", "saved")):
            [owner] = [node for node in tree.body if getattr(node, "name", "") == function]
            dropped = [node for node in owner.body if ast.unparse(node) == f"git('worktree', 'remove', str({name}))"]
            self.assertEqual(len(dropped), 1)
            owner.body.remove(dropped[0])
        # Refs go only through the helper that compares the tip and refuses a checked-out or symbolic ref.
        [helper] = [node for node in tree.body if getattr(node, "name", "") == "delete_ref"]
        self.assertIn("git('update-ref', '-d', ref, tip)", ast.unparse(helper))
        tree.body.remove(helper)
        # One tree removal: the archive directory that a failed archive_ignored call itself created.
        [partial] = [node for node in tree.body if getattr(node, "name", "") == "remove_partial_archive"]
        self.assertEqual(ast.unparse(partial).count("shutil.rmtree(dest)"), 1)
        self.assertEqual(ast.unparse(partial).count("shutil.rmtree("), 1)
        tree.body.remove(partial)
        [archiver] = [node for node in tree.body if getattr(node, "name", "") == "archive_ignored"]
        self.assertEqual(ast.unparse(tree).count("remove_partial_archive("), 1)
        self.assertIn("remove_partial_archive(dest)", ast.unparse(archiver))
        # The other one: expiry deletes what it first moved aside, looked at again and marked `.verified`.
        [remover] = [node for node in tree.body if getattr(node, "name", "") == "remove_tree"]
        self.assertEqual(ast.unparse(remover).count("shutil.rmtree("), 1)
        tree.body.remove(remover)
        callers = {node.name: ast.unparse(node) for node in tree.body
                   if "remove_tree(" in ast.unparse(node).replace("remove_empty_tree(", "")}
        self.assertEqual(sorted(callers), ["finish_stopped", "remove_units"])
        self.assertIn("remove_tree(verified)", callers["remove_units"])
        self.assertIn("folder.name.endswith('.verified')", callers["finish_stopped"])
        source = ast.unparse(tree)
        for operation in ("shutil.rmtree(", "'branch', '-D'", "'branch', '-d'", "'worktree', 'prune'",
                          "'worktree', 'remove'", "'update-ref', '-d'"):
            self.assertNotIn(operation, source)

    def retire_only(self):
        """Prune with no time left for reclaim, so what it retires stays in recovery."""
        self.env["NOTES_TASK_RECLAIM_BUDGET"] = "-1"
        try:
            return self.tool("prune")
        finally:
            del self.env["NOTES_TASK_RECLAIM_BUDGET"]

    def test_retired_lists_recovery_checkouts_without_changing_them(self):
        path = self.open_and_commit("listed")
        self.tool("publish", "listed")
        self.retire_only()
        self.assertFalse(path.exists())
        [item] = json.loads(self.tool("retired", "--json").stdout)["items"]
        self.assertEqual((item["name"], item["branch"]), ("listed", "docs/listed"))
        self.assertGreater(item["bytes"], 0)
        self.assertTrue((Path(item["path"]) / "listed.md").exists())
        self.assertIn("1 retired checkouts", self.tool("retired").stdout)

    def git_metadata(self):
        snapshot = {}
        for clone in (self.notes, self.operator_notes):
            for path in (clone / ".git").rglob("*"):
                snapshot[path] = (path.stat().st_mtime_ns, path.read_bytes() if path.is_file() else None)
        return snapshot

    def test_offline_checkout_keeps_its_registered_index(self):
        path = Path(self.tool("open", "offline").stdout.strip())
        (path / "README.md").write_text("staged only")
        self.git(path, "add", "README.md")
        (path / "README.md").write_text("working only")
        admin = Path(self.git(path, "rev-parse", "--absolute-git-dir"))
        index = (admin / "index").read_bytes()
        tip = self.git(path, "rev-parse", "HEAD")
        self.begin_state("offline", "active")
        path.rename(self.root / "offline-volume")
        os.utime(admin / "gitdir", (1, 1))
        self.prune_all("--idle-hours", "0")
        self.assertEqual((admin / "index").read_bytes(), index)
        (self.root / "offline-volume").rename(path)
        self.assertEqual(self.git(path, "show", ":README.md"), "staged only")
        self.assertEqual((path / "README.md").read_text(), "working only")
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), tip)

    def test_preview_keeps_live_owners_and_reports_archive_failures_without_moving_anything(self):
        held = self.open_and_commit("held")
        self.tool("publish", "held")
        large = self.open_and_commit("large")
        self.tool("publish", "large")
        idle = self.open_and_commit("idle")
        self.tool("publish", "idle")
        self.begin_state("held", status="waiting")
        (large / "tmp").mkdir()
        (large / "tmp" / "evidence").write_text("too large")
        self.env["NOTES_TASK_ARCHIVE_MAX_BYTES"] = "1"
        before = self.git_metadata()
        result = self.tool("prune", "--dry-run", "--idle-hours", "0", "--verbose", ok=False)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("keep held: owned by a live task", result.stdout)
        self.assertIn("would retire worktree idle", result.stdout)
        self.assertIn("1 failed", result.stdout)
        self.assertIn("keep large:", result.stderr)
        self.assertIn("archive cap", result.stderr)
        self.assertTrue(all(path.is_dir() for path in (held, large, idle)))
        self.assertEqual(self.git_metadata(), before)
        self.assertFalse((self.wt_root / ".notes-task-retired").exists())

    def test_prune_dry_run_changes_nothing(self):
        path = self.open_and_commit("t1")
        self.tool("publish", "t1")
        extra = self.open_and_commit("extra")
        self.tool("publish", "extra")
        self.git(self.notes, "worktree", "remove", str(extra))
        stale = self.open_and_commit("stale")
        shutil.rmtree(stale)
        admin = self.notes / ".git" / "worktrees" / "stale"
        os.utime(admin / "gitdir", (1, 1))
        (path / "tmp").mkdir()
        evidence = path / "tmp" / "evidence"
        evidence.write_text("keep in place during dry-run")
        orphan = self.orphan("safe-leftovers", {"README.md": "notes\n"})

        self.git(self.operator_notes, "pull", "--ff-only")
        self.git(self.operator_notes, "commit", "--allow-empty", "-m", "ahead of the cached ref")
        self.git(self.operator_notes, "push")
        self.assertNotEqual(self.git(self.notes, "rev-parse", "origin/main"),
                            self.git(self.operator_notes, "rev-parse", "origin/main"))
        before = self.git_metadata()
        out = self.prune_all("--dry-run", "--idle-hours", "0").stdout
        self.assertIn("would retire worktree t1", out)
        self.assertIn("would delete branch docs/extra", out)
        self.assertIn("docs/extra", self.branches())
        self.assertIn("would retire orphan safe-leftovers", out)
        self.assertIn("origin/main as of last fetch", out)
        self.assertEqual(self.git_metadata(), before)
        self.assertTrue(admin.is_dir())
        self.assertTrue(evidence.is_file())
        self.assertTrue(orphan.exists())

    def park(self, name, *extra, ok=True):
        return self.tool("park", name, "--reason", "test retirement", *extra, ok=ok)

    def test_park_archives_ignored_evidence(self):
        path = self.open_and_commit("p1")
        (path / "tmp").mkdir()
        (path / "tmp" / "log.txt").write_text("evidence")
        value = json.loads(self.park("p1").stdout)["parked"]
        self.assertFalse(path.exists())
        self.assertIsNone(value["checkpoint"])
        self.assertEqual(next((self.notes / "tmp" / "p1").glob("*/tmp/log.txt")).read_text(), "evidence")

    def test_legacy_park_requires_exact_branch_and_preserves_history(self):
        path = self.open_and_commit("custom")
        branch = "legacy/custom"
        self.git(path, "branch", "-m", branch)
        tip = self.git(path, "rev-parse", "HEAD")
        self.assertIn("not on a docs/* branch", self.park("custom", ok=False).stderr)
        self.assertIn("does not match", self.park("custom", "--legacy-branch", "other", ok=False).stderr)
        flag = ("--legacy-branch", branch)
        before = self.git(self.notes, "for-each-ref")
        plan = json.loads(self.park("custom", *flag, "--dry-run").stdout)["would_park"]
        self.assertEqual(plan["head"], tip)
        self.assertEqual(self.git(self.notes, "for-each-ref"), before)
        self.assertTrue(path.exists())
        self.park("custom", *flag)
        self.assertFalse(path.exists())
        self.assertEqual(self.git(self.notes, "rev-parse", branch), tip)
        self.assertEqual(self.parked_remotely("custom"), tip)

    def test_legacy_park_refuses_older_live_binding_and_other_holds(self):
        path = self.open_and_commit("custom")
        branch = "legacy/custom"
        self.git(path, "branch", "-m", branch)
        flag = ("--legacy-branch", branch)
        self.tasks.write_text(json.dumps({"tasks": [{"id": "different", "status": "waiting", "resources": [
            {"id": "1", "repository": "notes", "branch": branch, "worktree_path": str(path)},
            {"id": "2", "repository": "notes", "branch": "docs/newer"},
        ]}]}))
        self.assertIn("owned by a live task", self.park("custom", *flag, ok=False).stderr)
        self.tasks.write_text('{"tasks": []}')
        self.panes.write_text(f"{path}/sub\n")
        self.assertIn("tmux pane is inside", self.park("custom", *flag, ok=False).stderr)
        self.panes.write_text("")
        self.git(self.notes, "worktree", "lock", str(path))
        self.assertIn("not an unlocked", self.park("custom", *flag, ok=False).stderr)
        self.git(self.notes, "worktree", "unlock", str(path))
        dirty = path / "scratch.md"
        dirty.write_text("unfinished\n")
        self.assertIn("uncommitted changes", self.park("custom", *flag, ok=False).stderr)
        self.assertIn("no checkpoint", self.park("custom", *flag, "--checkpoint-dirty", ok=False).stderr)
        self.assertEqual(dirty.read_text(), "unfinished\n")
        dirty.unlink()
        self.fake(Path(self.env["TMUX_BIN"]), "raise SystemExit(1)")
        self.assertIn("pane inspection unavailable", self.park("custom", *flag, ok=False).stderr)
        self.assertTrue(path.exists())
        self.assertEqual(self.git(self.notes, "for-each-ref", "refs/notes-task/parked/"), "")

    def test_park_refuses_live_owner_pane_and_dirty_without_mutation(self):
        live = self.open_and_commit("live")
        occupied = self.open_and_commit("occupied")
        dirty = self.open_and_commit("dirty")
        (dirty / "dirty.md").write_text("edit\n")
        self.tasks.write_text(json.dumps({"tasks": [{"id": "live", "status": "waiting"}]}))
        self.panes.write_text(f"{occupied}/sub\n")
        before = self.git(self.notes, "for-each-ref", "--format=%(refname) %(objectname)")
        for name, extra in (("live", ()), ("occupied", ()), ("dirty", ())):
            result = self.park(name, *extra, ok=False)
            self.assertNotEqual(result.returncode, 0, name)
        for path in (live, occupied, dirty):
            self.assertTrue(path.exists(), path)
        self.assertEqual(self.git(dirty, "status", "--porcelain"), "M dirty.md")
        self.assertEqual(self.git(self.notes, "for-each-ref", "--format=%(refname) %(objectname)"), before)

    def test_park_checkpoints_dirty_work_verbatim(self):
        path = self.open_and_commit("d1")
        base = self.git(path, "rev-parse", "HEAD")
        (path / "d1.md").write_text("edited historical text\n")
        (path / "new.md").write_text("untracked note\n")
        value = json.loads(self.park("d1", "--checkpoint-dirty").stdout)["parked"]
        self.assertFalse(path.exists())
        checkpoint = value["checkpoint"]
        self.assertEqual(self.parked_remotely("d1"), checkpoint)
        self.assertEqual(self.git(self.remote, "rev-parse", f"{checkpoint}^"), base)
        self.assertEqual(self.git(self.remote, "show", f"{checkpoint}:d1.md"), "edited historical text")
        self.assertEqual(self.git(self.remote, "show", f"{checkpoint}:new.md"), "untracked note")

    def test_partially_staged_park_preserves_both_versions(self):
        path = self.open_and_commit("partial")
        tip = self.git(path, "rev-parse", "HEAD")
        file = path / "README.md"
        file.write_bytes(b"staged only")
        self.git(path, "add", "README.md")
        staged = self.git(path, "write-tree")
        index = Path(self.git(path, "rev-parse", "--absolute-git-dir")) / "index"
        original = index.read_bytes()
        file.write_bytes(b"working only")
        hooks = self.root / "hooks"
        hooks.mkdir()
        self.fake(hooks / "pre-commit", "raise SystemExit(1)")
        self.git(path, "config", "core.hooksPath", str(hooks))
        self.assertIn("checkpoint commit failed", self.park("partial", "--checkpoint-dirty", ok=False).stderr)
        self.assertEqual(index.read_bytes(), original)
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), tip)
        self.assertEqual(file.read_bytes(), b"working only")
        (hooks / "pre-commit").unlink()
        result = json.loads(self.park("partial", "--checkpoint-dirty").stdout)["parked"]
        self.assertEqual(self.git(self.notes, "show", f"refs/notes-task/index/partial/{staged}:README.md"), "staged only")
        self.assertEqual(self.git(self.remote, "show", result["ref"] + ":README.md"), "working only")
        self.assertEqual(self.git(self.remote, "rev-parse", result["ref"] + "^"), tip)

    def test_park_failed_checkpoint_preserves_worktree(self):
        path = self.open_and_commit("f1")
        (path / "f1.md").write_text("edit\n")
        hooks = self.root / "hooks"
        hooks.mkdir()
        self.fake(hooks / "pre-commit", "import sys; sys.exit(1)")
        self.git(self.notes, "config", "core.hooksPath", str(hooks))
        result = self.park("f1", "--checkpoint-dirty", ok=False)
        self.assertIn("checkpoint commit failed", result.stderr)
        self.assertTrue(path.exists())
        self.assertEqual(self.git(path, "status", "--porcelain"), "M f1.md")
        self.assertNotIn("refs/notes-task/parked/f1", self.git(self.notes, "for-each-ref", "refs/notes-task/"))

    def test_park_dry_run_and_conflicting_ref_change_nothing(self):
        path = self.open_and_commit("c1")
        before = self.git_metadata()
        lock = Path(self.env["XDG_STATE_HOME"]) / "notes-task" / "publish.lock"
        state = sorted(lock.parent.iterdir())
        with lock.open("a+") as held:
            # A real park refuses while the publication lock is held; a preview never takes it.
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            out = json.loads(self.park("c1", "--dry-run").stdout)
        self.assertEqual(self.git_metadata(), before)
        self.assertEqual(sorted(lock.parent.iterdir()), state)
        self.assertEqual(out["would_park"]["name"], "c1")
        self.assertTrue(path.exists())
        self.git(self.notes, "update-ref", "refs/notes-task/parked/c1", "main")
        preview = self.park("c1", "--dry-run", ok=False)
        self.assertIn("refusing to overwrite", preview.stderr)
        result = self.park("c1", ok=False)
        self.assertIn("refusing to overwrite", result.stderr)
        self.assertTrue(path.exists())

    # Intent (operator): keep nothing worth keeping on this machine alone. Parking pushes the work to the
    # private remote, open brings it back, and prune removes what the remote holds without waiting.
    def parked_remotely(self, name):
        return self.git(self.remote, "for-each-ref", "--format=%(objectname)", f"refs/notes-task/parked/{name}")

    def refuse_pushes(self):
        hook = self.remote / "hooks" / "pre-receive"
        self.fake(hook, "raise SystemExit(1)")
        return hook

    def publish_from_elsewhere(self, ref, name, text):
        """Push one commit with a file of its own to `ref` from a clone that is then forgotten."""
        other = self.root / f"elsewhere-{name}"
        self.git(self.root, "clone", "--quiet", str(self.remote), str(other))
        self.configure(other)
        (other / f"{name}.md").write_text(text)
        self.git(other, "add", "--all")
        self.git(other, "commit", "--quiet", "-m", f"docs: {name}")
        tip = self.git(other, "rev-parse", "HEAD")
        self.git(other, "push", "--quiet", "origin", f"HEAD:{ref}")
        shutil.rmtree(other)
        return tip

    @deletes
    def test_park_pushes_the_work_then_removes_worktree_branch_and_local_ref(self):
        path = self.open_and_commit("away")
        tip = self.git(path, "rev-parse", "HEAD")
        value = json.loads(self.tool("park", "away", "--reason", "parked for later").stdout)["parked"]
        self.assertEqual(self.parked_remotely("away"), tip)
        self.assertEqual(value["head"], tip)
        self.assertFalse(path.exists())
        self.assertNotIn("docs/away", self.branches())
        self.assertEqual(self.git(self.notes, "for-each-ref", "refs/notes-task/parked/"), "")
        self.assertNotIn(".notes-task-retired", self.registered())
        self.assertEqual(list((self.wt_root / ".notes-task-retired").rglob("away.md")), [])

    @deletes
    def test_park_removes_a_local_parked_ref_that_already_pins_the_same_tip(self):
        path = self.open_and_commit("pinned")
        tip = self.git(path, "rev-parse", "HEAD")
        self.git(self.notes, "update-ref", "refs/notes-task/parked/pinned", tip)
        self.tool("park", "pinned", "--reason", "again")
        self.assertEqual(self.parked_remotely("pinned"), tip)
        self.assertEqual(self.git(self.notes, "for-each-ref", "refs/notes-task/parked/"), "")

    def test_park_keeps_everything_when_the_remote_refuses_the_push(self):
        path = self.open_and_commit("offline")
        tip = self.git(path, "rev-parse", "HEAD")
        self.refuse_pushes()
        result = self.tool("park", "offline", "--reason", "x", ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("could not push", result.stderr)
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), tip)
        self.assertIn("docs/offline", self.branches())
        self.assertFalse((self.wt_root / ".notes-task-retired").exists())

    def test_park_keeps_everything_when_the_remote_ref_does_not_verify(self):
        path = self.open_and_commit("vanishing")
        # The remote accepts the push and then does not hold the ref.
        hook = self.remote / "hooks" / "post-receive"
        hook.write_text("#!/bin/sh\ngit update-ref -d refs/notes-task/parked/vanishing\n")
        hook.chmod(0o755)
        result = self.tool("park", "vanishing", "--reason", "x", ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not hold", result.stderr)
        self.assertTrue(path.is_dir())
        self.assertIn("docs/vanishing", self.branches())

    def test_park_never_replaces_other_unpublished_work_on_the_remote(self):
        path = self.open_and_commit("taken")
        theirs = self.publish_from_elsewhere("refs/notes-task/parked/taken", "theirs", "someone else's\n")
        result = self.tool("park", "taken", "--reason", "x", ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("holds other unpublished work", result.stderr)
        self.assertEqual(self.parked_remotely("taken"), theirs)
        self.assertTrue(path.is_dir())

    def test_park_dry_run_pushes_nothing(self):
        path = self.open_and_commit("preview")
        out = json.loads(self.tool("park", "preview", "--reason", "x", "--dry-run").stdout)
        self.assertEqual(out["would_park"]["ref"], "refs/notes-task/parked/preview")
        self.assertEqual(self.parked_remotely("preview"), "")
        self.assertTrue(path.is_dir())

    def test_open_restores_a_parked_task_into_a_new_clone(self):
        path = self.open_and_commit("travels")
        tip = self.git(path, "rev-parse", "HEAD")
        self.tool("park", "travels", "--reason", "x")
        # A new machine: no clone, no worktrees, no local refs.
        shutil.rmtree(self.notes)
        shutil.rmtree(self.wt_root, ignore_errors=True)
        result = self.tool("open", "travels")
        self.assertIn("restored docs/travels", result.stderr)
        self.assertIn("1 commit not on origin/main", result.stderr)
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), tip)
        self.assertEqual((path / "travels.md").read_text(), "report\n")

    def test_open_restores_parked_work_over_a_published_local_branch(self):
        self.open_and_commit("seed")
        self.tool("publish", "seed")
        self.git(self.notes, "branch", "docs/leftover", "origin/main")
        theirs = self.publish_from_elsewhere("refs/notes-task/parked/leftover", "leftover", "parked elsewhere\n")
        path = Path(self.tool("open", "leftover").stdout.strip())
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), theirs)

    def test_open_prefers_local_unpublished_work_to_a_parked_ref(self):
        path = self.open_and_commit("mine")
        tip = self.git(path, "rev-parse", "HEAD")
        self.git(self.notes, "worktree", "remove", str(path))
        self.publish_from_elsewhere("refs/notes-task/parked/mine", "theirs", "other\n")
        self.tool("open", "mine")
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), tip)

    def test_open_starts_from_main_when_the_parked_work_is_already_published(self):
        tip = self.publish_from_elsewhere("main", "landed", "landed\n")
        self.git(self.remote, "update-ref", "refs/notes-task/parked/landed", tip)
        later = self.publish_from_elsewhere("main", "later", "later\n")
        path = Path(self.tool("open", "landed").stdout.strip())
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), later)

    def test_publish_drops_the_parked_ref_it_was_restored_from(self):
        theirs = self.publish_from_elsewhere("refs/notes-task/parked/finish", "finish", "parked\n")
        self.publish_from_elsewhere("main", "moved", "main moved on, so publishing rebases\n")
        path = Path(self.tool("open", "finish").stdout.strip())
        self.configure(path)
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), theirs)
        self.tool("publish", "finish")
        self.assertEqual(self.parked_remotely("finish"), "")

    def test_publish_keeps_a_parked_ref_it_was_not_restored_from(self):
        self.open_and_commit("separate")
        theirs = self.publish_from_elsewhere("refs/notes-task/parked/separate", "theirs", "other\n")
        self.tool("publish", "separate")
        self.assertEqual(self.parked_remotely("separate"), theirs)

    @deletes
    def test_a_restored_task_can_be_parked_again(self):
        path = self.open_and_commit("again")
        self.tool("park", "again", "--reason", "first")
        self.tool("open", "again")
        (path / "more.md").write_text("more\n")
        self.git(path, "add", "--all")
        self.git(path, "commit", "--quiet", "-m", "docs: more")
        tip = self.git(path, "rev-parse", "HEAD")
        self.tool("park", "again", "--reason", "second")
        self.assertEqual(self.parked_remotely("again"), tip)
        self.assertFalse(path.exists())

    @deletes
    def test_prune_deletes_a_just_published_worktree_its_folder_and_its_branch(self):
        path = self.open_and_commit("fresh")
        self.tool("publish", "fresh")
        output = self.tool("prune").stdout
        self.assertFalse(path.exists())
        self.assertNotIn("docs/fresh", self.branches())
        self.assertNotIn(".notes-task-retired", self.registered())
        self.assertEqual(list((self.wt_root / ".notes-task-retired").rglob("fresh.md")), [])
        self.assertIn("delete branch docs/fresh", output)

    @deletes
    def test_prune_deletes_what_a_remote_parked_ref_holds(self):
        path = self.open_and_commit("held-remotely")
        self.git(path, "push", "--quiet", "origin", "HEAD:refs/notes-task/parked/held-remotely")
        self.tool("prune")
        self.assertFalse(path.exists())
        self.assertNotIn("docs/held-remotely", self.branches())
        self.assertNotIn(".notes-task-retired", self.registered())

    def test_prune_keeps_commits_that_only_a_local_parked_ref_holds(self):
        path = self.open_and_commit("local-only")
        tip = self.git(path, "rev-parse", "HEAD")
        self.git(self.notes, "worktree", "remove", str(path))
        self.git(self.notes, "update-ref", "refs/notes-task/parked/local-only", tip)
        self.tool("prune")
        self.assertEqual(self.git(self.notes, "rev-parse", "docs/local-only"), tip)
        self.assertEqual(self.git(self.notes, "rev-parse", "refs/notes-task/parked/local-only"), tip)

    def test_prune_leaves_local_parked_refs_even_when_their_work_is_published(self):
        self.open_and_commit("old-park")
        self.tool("publish", "old-park")
        tip = self.git(self.notes, "rev-parse", "docs/old-park")
        self.git(self.notes, "update-ref", "refs/notes-task/parked/old-park", tip)
        self.tool("prune")
        self.assertEqual(self.git(self.notes, "rev-parse", "refs/notes-task/parked/old-park"), tip)

    def test_prune_deletes_published_branches_that_have_no_worktree(self):
        path = self.open_and_commit("orphaned-branch")
        self.tool("publish", "orphaned-branch")
        self.git(self.notes, "worktree", "remove", str(path))
        self.git(self.notes, "branch", "docs/owned", "origin/main")
        self.git(self.notes, "branch", "topic/not-a-task", "origin/main")
        self.tasks.write_text(json.dumps({"tasks": [{"id": "owned", "status": "waiting"}]}))
        self.tool("prune")
        self.assertEqual(self.branches(), ["docs/owned"])
        self.git(self.notes, "rev-parse", "--verify", "topic/not-a-task")

    def test_prune_dry_run_deletes_no_branch(self):
        path = self.open_and_commit("would")
        self.tool("publish", "would")
        self.git(self.notes, "worktree", "remove", str(path))
        before = self.git_metadata()
        output = self.tool("prune", "--dry-run").stdout
        self.assertIn("would delete branch docs/would", output)
        self.assertEqual(self.git_metadata(), before)

    @deletes
    def test_prune_dry_run_names_the_branch_of_a_checkout_it_would_reclaim(self):
        self.retire("would-free")
        self.assertIn("would delete branch docs/would-free", self.tool("prune", "--dry-run").stdout)
        self.assertIn("docs/would-free", self.branches())

    def test_prune_retires_a_just_written_orphan(self):
        self.open_and_commit("seed")
        self.tool("publish", "seed")
        orphan = self.orphan("just-now", {"README.md": "notes\n"})
        self.tool("prune")
        self.assertFalse(orphan.exists())

    def test_prune_keeps_a_just_opened_worktree_until_its_task_commits_or_ends(self):
        path = Path(self.tool("open", "starting").stdout.strip())
        self.begin_state("starting")  # created, and no execution has begun
        output = self.tool("prune", "--verbose").stdout
        self.assertTrue(path.is_dir())
        self.assertIn("keep starting: opened, nothing committed yet", output)
        (path / "starting.md").write_text("work\n")
        self.git(path, "add", "--all")
        self.git(path, "commit", "--quiet", "-m", "docs: starting")
        self.tool("publish", "starting")
        self.tool("prune")
        self.assertFalse(path.exists())
        # Opened again for a follow-up, it is new again.
        self.tool("open", "starting")
        self.tool("prune")
        self.assertTrue(path.is_dir())
        self.tasks.write_text(json.dumps({"tasks": []}))
        self.tool("prune")
        self.assertFalse(path.exists())

    def settle_edits(self, path, hours):
        """Make a worktree's files look unchanged for `hours`."""
        stamp = time.time() - hours * 3600
        for item in (*path.rglob("*"), path):
            os.utime(item, (stamp, stamp), follow_symlinks=False)

    def test_prune_keeps_a_dirty_worktree_whose_owner_is_live(self):
        path = self.open_and_commit("working")
        (path / "draft.md").write_text("unfinished\n")
        self.settle_edits(path, 48)
        self.begin_state("working", status="active")
        output = self.tool("prune", "--verbose").stdout
        self.assertIn("keep working: owned by a live task", output)
        self.assertEqual((path / "draft.md").read_text(), "unfinished\n")
        self.assertEqual(self.parked_remotely("working"), "")

    def test_prune_reports_a_dirty_worktree_whose_owner_just_went(self):
        path = self.open_and_commit("crashed")
        (path / "draft.md").write_text("unfinished\n")
        result = self.tool("prune")
        self.assertIn("keep dirty crashed: uncommitted changes and no live owner; parked to origin once "
                      "unchanged for 1h", result.stderr)
        self.assertEqual((path / "draft.md").read_text(), "unfinished\n")
        self.assertEqual(self.parked_remotely("crashed"), "")

    @deletes
    def test_prune_parks_a_dirty_worktree_whose_owner_is_gone_and_open_restores_the_edits(self):
        path = self.open_and_commit("abandoned")
        base = self.git(path, "rev-parse", "HEAD")
        (path / "draft.md").write_text("unfinished\n")
        self.settle_edits(path, 2)
        output = self.tool("prune").stdout
        self.assertIn("park worktree abandoned", output)
        self.assertFalse(path.exists())
        self.assertNotIn("docs/abandoned", self.branches())
        checkpoint = self.parked_remotely("abandoned")
        self.assertEqual(self.git(self.remote, "rev-parse", f"{checkpoint}^"), base)
        self.tool("open", "abandoned")
        self.assertEqual((path / "draft.md").read_text(), "unfinished\n")

    def test_prune_dry_run_only_names_a_dirty_worktree_it_would_park(self):
        path = self.open_and_commit("would-park")
        (path / "draft.md").write_text("unfinished\n")
        self.settle_edits(path, 2)
        before = self.git_metadata()
        output = self.tool("prune", "--dry-run").stdout
        self.assertIn("would park worktree would-park", output)
        self.assertEqual(self.git_metadata(), before)
        self.assertEqual(self.parked_remotely("would-park"), "")

    def test_prune_reports_why_it_holds_a_dirty_worktree_it_cannot_park(self):
        path = self.open_and_commit("stuck-park")
        (path / "draft.md").write_text("unfinished\n")
        self.settle_edits(path, 2)
        self.refuse_pushes()
        result = self.tool("prune", ok=False)
        self.assertIn("keep dirty stuck-park:", result.stderr)
        self.assertIn("could not push", result.stderr)
        self.assertEqual((path / "draft.md").read_text(), "unfinished\n")
        self.assertIn("docs/stuck-park", self.branches())

    def test_prune_reports_a_dirty_worktree_something_else_holds(self):
        path = self.open_and_commit("visited")
        (path / "draft.md").write_text("unfinished\n")
        self.settle_edits(path, 2)
        self.panes.write_text(f"{path}\n")
        result = self.tool("prune")
        self.assertIn("keep dirty visited: a tmux pane is inside it", result.stderr)
        self.assertTrue(path.is_dir())

    @deletes
    def test_reclaim_frees_a_checkout_retired_a_moment_ago(self):
        path = self.open_and_commit("moments")
        self.tool("publish", "moments")
        module = self.load_module()
        module.NOTES, module.AGENT_NOTES, module.ROOT = (
            p.resolve() for p in (self.notes, self.operator_notes, self.wt_root))
        empty = module.Ownership(set(), set(), set(), set(), [])
        from unittest.mock import patch
        with patch.object(module, "strict_ownership", return_value=empty), \
                contextlib.redirect_stderr(open(os.devnull, "w")):
            tip = self.git(path, "rev-parse", "HEAD")
            module.remove_checkout(module.RemovalCandidate("prune", path.resolve(), "docs/moments", tip))
        self.assertIn("reclaim 1 of 1 retired checkouts", self.tool("reclaim").stdout)

    def test_inventory_has_no_recency_hold(self):
        self.open_and_commit("untimed")
        self.tool("publish", "untimed")
        [item] = json.loads(self.tool("inventory").stdout)["items"]
        self.assertEqual(item["holds"], [])

    def wrap_retirement(self, body):
        real = shutil.which("git")
        wrap = self.root / "gitwrap"
        wrap.mkdir()
        self.fake(wrap / "git", f"""import os, sys
from pathlib import Path
args = sys.argv[1:]
if "worktree" in args and "move" in args:
    path = Path(args[-2])
{body}
os.execv({real!r}, [{real!r}, *args])
""")
        self.env["PATH"] = f"{wrap}{os.pathsep}{self.env['PATH']}"

    def test_late_write_and_index_survive_retirement_and_reopen(self):
        path = self.open_and_commit("late")
        self.tool("publish", "late")
        tip = self.git(path, "rev-parse", "HEAD")
        self.wrap_retirement("""    import subprocess
    (path / "tmp").mkdir()
    (path / "tmp/event").write_bytes(b"late event")
    (path / "README.md").write_bytes(b"staged")
    subprocess.run(["git", "-C", str(path), "add", "README.md"], check=True)
    (path / "README.md").write_bytes(b"working")""")
        self.prune_all("--idle-hours", "0")
        saved, = (self.wt_root / ".notes-task-retired").glob("*/late")
        self.assertEqual((saved / "tmp/event").read_bytes(), b"late event")
        self.assertEqual(self.git(saved, "show", ":README.md"), "staged")
        self.assertEqual(self.git(saved, "rev-parse", "HEAD"), tip)
        self.env["PATH"] = os.environ["PATH"]
        self.tool("open", "late")
        self.assertEqual((path / "README.md").read_bytes(), b"working")
        self.assertEqual(self.git(path, "show", ":README.md"), "staged")

    def test_late_orphan_writer_survives_rename(self):
        from unittest.mock import patch
        # Resolved, as the module resolves its paths at load and orphans() reports them: under a
        # symlinked temp folder (macOS's /tmp or /var/folders) an unresolved path is never an orphan.
        path = self.orphan("late-orphan", {"README.md": "notes\n"}).resolve()
        module = self.load_module()
        module.NOTES, module.AGENT_NOTES, module.ROOT = (
            p.resolve() for p in (self.notes, self.operator_notes, self.wt_root))
        original = Path.rename

        def write_then_rename(source, dest):
            (source / "late").write_bytes(b"last write")
            return original(source, dest)

        empty = module.Ownership(set(), set(), set(), set(), [])
        with patch.object(module, "strict_ownership", return_value=empty), patch.object(Path, "rename", write_then_rename):
            module.remove_checkout(module.RemovalCandidate("orphan", path))
        saved, = (self.wt_root / ".notes-task-retired").glob("*/late-orphan")
        self.assertEqual((saved / "late").read_bytes(), b"last write")
        self.assertEqual((saved / "README.md").read_bytes(), b"notes\n")

    def orphan(self, name, files):
        """An unregistered leftover whose .git pointer names a removed admin directory."""
        self.record_ended_task(name)
        path = self.wt_root / name
        path.mkdir(parents=True)
        (path / ".git").write_text(f"gitdir: {self.root / 'gone' / name}\n")
        (path / ".DS_Store").write_text("cruft")
        for rel, text in files.items():
            (path / rel).parent.mkdir(parents=True, exist_ok=True)
            (path / rel).write_text(text)
        return path

    def test_prune_keeps_foreign_relative_gitdir_and_unfamiliar_pointers(self):
        self.open_and_commit("o1", text="published\n")
        self.tool("publish", "o1")
        third = self.root / "third"
        subprocess.run(["git", "clone", "-q", str(self.notes), str(third)], check=True)
        foreign = self.wt_root / "foreign"
        subprocess.run(["git", "-C", str(third), "worktree", "add", "-q", "-b", "other",
                        str(foreign), "origin/main"], check=True)
        # Write the pointer relative by hand: `worktree add --relative-paths` needs Git 2.48.
        # Relate it to the resolved checkout, as Git does: Git writes `admin` resolved, so a path
        # relative to the unresolved checkout climbs out through a symlinked temp folder (macOS's
        # /tmp or /var/folders) and names nothing.
        admin = (foreign / ".git").read_text().split(":", 1)[1].strip()
        (foreign / ".git").write_text(f"gitdir: {os.path.relpath(admin, foreign.resolve())}\n")
        self.assertFalse(Path((foreign / ".git").read_text().split(":", 1)[1].strip()).is_absolute())
        status = ["git", "-C", str(foreign), "status", "--short"]
        self.assertEqual(subprocess.run(status, capture_output=True).returncode, 0,
                         "the relative pointer must name the admin directory before prune")
        odd = self.orphan("odd-pointer", {"README.md": "notes\n"})
        (odd / ".git").write_text("unreadable pointer\n")
        self.tool("prune", "--idle-hours", "0")
        self.assertEqual(subprocess.run(status, capture_output=True).returncode, 0)
        self.assertTrue((foreign / "README.md").exists() or any(foreign.iterdir()))
        self.assertTrue(odd.exists())

    def test_prune_sweeps_published_orphans_and_reports_unique_ones(self):
        self.open_and_commit("o1", text="published\n")
        self.tool("publish", "o1")
        registered = self.open_and_commit("o2", text="unpublished\n")
        swept = self.orphan("old-race", {"o1.md": "published\n", "README.md": "notes\n"})
        unique = self.orphan("old-unique", {"o1.md": "never committed\n"})
        claimed = self.orphan("live-orphan", {"README.md": "notes\n"})
        self.tasks.write_text(json.dumps({"tasks": [{"id": "live-orphan", "status": "active"}]}))
        dry = self.tool("prune", "--dry-run", "--idle-hours", "0", ok=False)
        self.assertIn("would retire orphan old-race", dry.stdout)
        self.assertTrue(swept.exists())
        inventory = {i["task_id"]: i["holds"] for i in json.loads(self.tool("inventory", "--idle-hours", "0").stdout)["items"]}
        self.assertEqual(inventory["old-race"], ["orphan"])
        self.assertEqual(inventory["old-unique"], ["orphan", "unpublished"])
        self.assertEqual(inventory["live-orphan"], ["orphan", "live_owner"])
        self.assertNotIn("orphan", inventory["o2"])
        result = self.tool("prune", "--idle-hours", "0", ok=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("keep orphan old-unique: o1.md is not on origin/main", result.stderr)
        self.assertFalse(swept.exists())
        self.assertEqual((unique / "o1.md").read_text(), "never committed\n")
        self.assertTrue(claimed.exists())
        self.assertEqual((registered / "o2.md").read_text(), "unpublished\n")

    def test_prune_reports_failed_removal_and_continues(self):
        kept = self.open_and_commit("f1", text="committed\n")
        self.tool("publish", "f1")
        later = self.open_and_commit("f2", text="later\n")
        self.tool("publish", "f2")
        self.wrap_retirement("""    if path.name == "f1":\n        (path / "f1.md").write_bytes(b"diverged\\n")\n        sys.exit(1)""")
        result = self.tool("prune", "--idle-hours", "0", ok=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("keep f1:", result.stderr)
        self.assertEqual((kept / "f1.md").read_text(), "diverged\n")
        self.assertIn("docs/f1", self.branches())
        self.assertFalse(later.exists())

    def prune_all(self, *args, ok=True, env=None):
        """Prune as syncdots does for the operator checkout: NOTES_REPO is the operator clone."""
        env = dict(self.env if env is None else env)
        if "--dry-run" not in args:
            env["NOTES_TASK_ENABLE_PRUNE"] = "1"
        result = subprocess.run(["python3", str(TOOL), "prune", *args], env=env,
                                text=True, capture_output=True)
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def open_legacy(self, task_id):
        """A task worktree attached to the operator (legacy) clone, committed and published."""
        self.git(self.operator_notes, "branch", f"docs/{task_id}")
        path = Path(self.tool("open", task_id).stdout.strip())
        (path / f"{task_id}.md").write_text("legacy\n")
        self.git(path, "add", "--all")
        self.git(path, "commit", "--quiet", "-m", f"docs: {task_id}")
        self.tool("publish", task_id)
        return path

    def test_prune_walks_operator_and_agent_repositories_and_summarizes(self):
        agent = self.open_and_commit("agent-task")
        self.tool("publish", "agent-task")
        legacy = self.open_legacy("legacy-task")
        result = self.prune_all("--idle-hours", "0")
        self.assertFalse(agent.exists())
        self.assertFalse(legacy.exists())
        self.assertIn("scanned 2 repositories (operator-notes, agent-notes), 2 task worktrees: retired 2 worktrees",
                      result.stdout)

    def test_prune_summarizes_even_when_nothing_is_removed(self):
        empty = self.prune_all()
        self.assertIn("scanned 2 repositories (operator-notes, agent-notes), 0 task worktrees: retired 0 worktrees, "
                      "0 orphans; kept 0; 0 failed", empty.stdout)
        path = self.open_and_commit("kept")
        kept = self.prune_all()
        self.assertTrue(path.exists())
        self.assertIn("retired 0 worktrees", kept.stdout)
        self.assertIn("kept 1 (has unpublished commits: 1)", kept.stdout)
        self.tool("publish", "kept")
        dry = self.prune_all("--dry-run")
        self.assertIn("would retire 1 worktree", dry.stdout)
        self.assertIn("dry run: nothing changed", dry.stdout)
        self.assertTrue(path.exists())

    def test_prune_single_configured_repository_is_not_double_counted(self):
        self.open_and_commit("solo")
        self.tool("publish", "solo")
        result = self.prune_all("--idle-hours", "0", env={**self.env, "NOTES_REPO": str(self.notes)})
        self.assertIn("scanned 1 repository (agent-notes), 1 task worktree: retired 1 worktree", result.stdout)

    def test_prune_skips_unreachable_repository_and_continues(self):
        path = self.open_and_commit("reachable")
        self.tool("publish", "reachable")
        self.git(self.operator_notes, "remote", "set-url", "origin", str(self.root / "gone.git"))
        result = self.prune_all("--idle-hours", "0", ok=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("skipped operator-notes", result.stderr)
        self.assertFalse(path.exists())
        self.assertIn("1 failed", result.stdout)

    def begin_state(self, task_id, status="created", executions=None, resources=None):
        task = {"id": task_id, "status": status}
        if executions:
            task["executions"] = executions
        self.tasks.write_text(json.dumps({"tasks": [task]}))

    def test_prune_retires_never_begun_created_task_once_otherwise_eligible(self):
        path = self.open_and_commit("nb1")
        self.tool("publish", "nb1")
        self.begin_state("nb1")
        self.prune_all()
        self.assertFalse(path.exists())
        # The akagent task is left as it was; prune never archives it.
        self.assertEqual(json.loads(self.tasks.read_text())["tasks"][0]["status"], "created")

    def test_prune_keeps_created_task_with_an_execution(self):
        path = self.open_and_commit("nb2")
        self.tool("publish", "nb2")
        self.begin_state("nb2", executions=[{"id": "nb2-exec-01", "status": "active"}])
        result = self.prune_all("--idle-hours", "0")
        self.assertTrue(path.exists())
        self.assertIn("owned by a live task: 1", result.stdout)

    def test_prune_keeps_never_begun_task_when_any_other_gate_holds(self):
        dirty = self.open_and_commit("nb-dirty")
        self.tool("publish", "nb-dirty")
        (dirty / "edit.md").write_text("edit\n")
        unpublished = self.open_and_commit("nb-unpublished")
        occupied = self.open_and_commit("nb-occupied")
        self.tool("publish", "nb-occupied")
        self.panes.write_text(f"{occupied}\n")
        self.tasks.write_text(json.dumps({"tasks": [{"id": i, "status": "created"}
                                                    for i in ("nb-dirty", "nb-unpublished", "nb-occupied")]}))
        self.prune_all("--idle-hours", "0")
        for path in (dirty, unpublished, occupied):
            self.assertTrue(path.exists(), path.name)
        self.assertEqual((dirty / "edit.md").read_text(), "edit\n")

    def test_prune_keeps_other_live_statuses_without_executions(self):
        path = self.open_and_commit("waiting-one")
        self.tool("publish", "waiting-one")
        for status in ("active", "waiting", "blocked"):
            self.begin_state("waiting-one", status=status)
            self.prune_all("--idle-hours", "0")
            self.assertTrue(path.exists(), status)

    def test_never_begun_requires_a_readable_record_without_executions(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("notes_task_under_test", TOOL)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        created = {"id": "t", "status": "created"}
        self.assertTrue(module.never_begun(created, {"task": created, "resources": []}))
        self.assertTrue(module.never_begun(created, {"task": created, "executions": []}))
        self.assertFalse(module.never_begun(created, None), "an unreadable record is treated as owned")
        self.assertFalse(module.never_begun(created, {"executions": [{"id": "e"}]}))
        self.assertFalse(module.never_begun({"id": "t", "status": "active"}, {"task": {}}))

    def test_inventory_marks_never_begun_without_a_live_owner_hold(self):
        path = self.open_and_commit("nb3")
        self.tool("publish", "nb3")
        begun = self.open_and_commit("nb4")
        self.tool("publish", "nb4")
        self.tasks.write_text(json.dumps({"tasks": [
            {"id": "nb3", "status": "created"},
            {"id": "nb4", "status": "created", "executions": [{"id": "nb4-exec-01"}]}]}))
        items = {i["task_id"]: i for i in
                 json.loads(self.tool("inventory", "--idle-hours", "0").stdout)["items"]}
        self.assertEqual(items["nb3"]["holds"], [])
        self.assertEqual(items["nb3"]["markers"], ["never_begun"])
        self.assertEqual(items["nb4"]["holds"], ["live_owner"])
        self.assertNotIn("markers", items["nb4"])
        self.assertTrue(path.exists())

    def test_inventory_still_reports_content_holds_for_never_begun_task(self):
        path = self.open_and_commit("nb5")
        (path / "dirty.md").write_text("preserve\n")
        self.tasks.write_text(json.dumps({"tasks": [{"id": "nb5", "status": "created"}]}))
        item = json.loads(self.tool("inventory", "--idle-hours", "0").stdout)["items"][0]
        self.assertEqual(set(item["holds"]), {"dirty", "unpublished"})
        self.assertEqual(item["markers"], ["never_begun"])

    def test_inventory_covers_operator_and_agent_repositories(self):
        self.open_and_commit("inv-agent")
        self.open_legacy("inv-legacy")
        items = json.loads(self.tool("inventory", "--idle-hours", "0").stdout)["items"]
        repositories = {i["task_id"]: Path(i["repository"]).name for i in items}
        self.assertEqual(repositories, {"inv-agent": "agent-notes", "inv-legacy": "operator-notes"})

    def test_park_allows_never_begun_task_but_not_one_with_an_execution(self):
        path = self.open_and_commit("nb6")
        self.begin_state("nb6", executions=[{"id": "nb6-exec-01"}])
        refused = self.park("nb6", ok=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertTrue(path.exists())
        self.begin_state("nb6")
        self.park("nb6")
        self.assertFalse(path.exists())

    def test_live_inspections_share_a_bounded_deadline(self):
        import threading
        from unittest.mock import patch

        module = self.load_module()
        tasks = [{"id": f"task-{i}", "status": "waiting"} for i in range(12)]
        # Require overlap without benchmarking the speed of the machine running the tests.
        barrier = threading.Barrier(4, timeout=3)
        workers = set()
        inspected = []
        lock = threading.Lock()
        end = time.monotonic() + 5

        def read(*args, deadline):
            self.assertEqual(deadline, end)
            if args == ("task", "list", "--all"):
                return {"tasks": tasks + [{"id": "done", "status": "finished", "disposition": "terminal"}]}
            self.assertEqual(args[:2], ("task", "inspect"))
            with lock:
                workers.add(threading.get_ident())
                inspected.append(args[2])
            barrier.wait()
            return {"task": {"id": args[2]}, "resources": [
                {"repository": "notes", "branch": "docs/alias-" + args[2]}]}

        with patch.object(module, "akagent_json", read):
            _, branches = module.live_claims(deadline=end)
        self.assertCountEqual(inspected, [t["id"] for t in tasks])
        self.assertEqual(len(workers), 4)
        self.assertEqual(branches, {prefix + t["id"] for t in tasks for prefix in ("docs/", "docs/alias-")})

    def test_partial_or_mismatched_inspections_never_release_a_checkout(self):
        from unittest.mock import patch

        module = self.load_module()
        tasks = [{"id": str(i), "status": "active"} for i in range(9)]

        def read(*args, deadline):
            if args[:2] == ("task", "list"):
                return {"tasks": tasks}
            if args[2] == "8":
                return bad
            return {"task": {"id": args[2]}}

        for bad in (None, {}, {"task": {"id": "other"}}, {"task": {"id": "8"}, "resources": {}}):
            with self.subTest(bad=bad), patch.object(module, "akagent_json", read), \
                    patch.object(module, "pane_paths") as panes:
                with self.assertRaisesRegex(SystemExit, "live task 8"):
                    module.strict_ownership()
                panes.assert_not_called()

    def test_created_task_that_started_during_inspection_stays_owned(self):
        module = self.load_module()
        task = {"id": "changed", "status": "created"}
        self.assertFalse(module.never_begun(task, {"task": {**task, "status": "active"}}))
        self.assertFalse(module.never_begun(task, {"task": task, "executions": {}}))

    def test_prune_aborts_without_deleting_when_ownership_data_is_incomplete(self):
        path = self.open_and_commit("blind")
        self.tool("publish", "blind")
        akagent = Path(self.env["AKAGENT_BIN"])
        original = akagent.read_text()
        outages = {
            "inspect outage": 'import json, sys\nif sys.argv[1:3] == ["task", "list"]:\n'
                              '    print(json.dumps({"tasks": [{"id": "live", "status": "waiting"}]}))\nelse:\n    sys.exit(1)\n',
            "missing tasks key": 'import json\nprint(json.dumps({}))\n',
            "tasks not a list": 'import json\nprint(json.dumps({"tasks": None}))\n',
        }
        for name, body in outages.items():
            self.fake(akagent, body)
            result = self.tool("prune", "--idle-hours", "0", ok=False)
            self.assertNotEqual(result.returncode, 0, name)
            self.assertTrue(path.exists(), name)
            self.assertIn("docs/blind", self.branches(), name)
        akagent.write_text(original)

    def test_prune_keeps_live_tasks_with_deferred_disposition_and_rejects_bad_records(self):
        path = self.open_and_commit("deferred")
        self.tool("publish", "deferred")
        akagent = Path(self.env["AKAGENT_BIN"])
        original = akagent.read_text()
        self.fake(akagent, f"""import json, sys
task = {{"id": "independent", "status": "active", "disposition": "deferred",
        "resources": [{{"repository": "notes", "branch": "docs/deferred", "worktree_path": {str(path)!r}}}]}}
if sys.argv[1:3] == ["task", "list"]:
    # Like the real akagent, the default view hides deferred tasks.
    print(json.dumps({{"tasks": [task] if "--all" in sys.argv else []}}))
else:
    print(json.dumps({{"task": task, "resources": task["resources"]}}))
""")
        self.tool("prune", "--idle-hours", "0")
        self.assertTrue(path.exists(), "a live task with a deferred disposition still owns its checkout")
        self.assertIn("docs/deferred", self.branches())
        self.fake(akagent, 'import json\nprint(json.dumps({"tasks": [{"status": "stopped"}]}))\n')
        result = self.tool("prune", "--idle-hours", "0", ok=False)
        self.assertIn("malformed record", result.stderr)
        self.assertTrue(path.exists())
        akagent.write_text(original)

    def published_with_evidence(self, name):
        """A clean, fully published worktree that only its task's record protects, with one ignored file."""
        path = self.open_and_commit(name)
        self.tool("publish", name)
        (path / "tmp").mkdir()
        (path / "tmp" / "transcript.txt").write_text("only copy")
        return path

    def use_store(self, *tasks):
        """Answer from another akagent store, as a redirected XDG_STATE_HOME does: it holds only `tasks`."""
        self.fake(Path(self.env["AKAGENT_BIN"]), f"""import json, sys
tasks = {list(tasks)!r}
if sys.argv[1:3] == ["task", "list"]:
    print(json.dumps({{"tasks": tasks}}))
else:
    found = [t for t in tasks if t["id"] == sys.argv[3]]
    if not found:
        sys.exit(1)
    print(json.dumps({{"task": found[0]}}))
""")

    ELSEWHERE = {"id": "someone-elses", "status": "finished", "disposition": "terminal"}

    def test_cleanup_refuses_an_empty_store_while_checkouts_exist(self):
        """2026-12-23: a shell with a throwaway state folder and the real HOME pruned live tasks' worktrees."""
        retired = self.retire("waiting")
        path = self.published_with_evidence("live")
        self.use_store()
        for command in (("prune",), ("prune", "--dry-run"), ("reclaim",), ("park", "live", "--reason", "test")):
            result = self.tool(*command, ok=False)
            self.assertNotEqual(result.returncode, 0, command)
            self.assertIn("akagent knows no task at all", result.stderr, command)
            self.assertEqual((path / "tmp/transcript.txt").read_text(), "only copy", command)
            self.assertEqual((retired / "tmp/shot.txt").read_text(), "evidence", command)
        self.assertIn("docs/live", self.branches())

    def test_an_empty_store_is_fine_where_there_is_nothing_to_remove(self):
        self.use_store()
        self.assertIn("0 task worktrees", self.tool("prune").stdout)

    def test_cleanup_keeps_what_belongs_to_a_task_this_store_does_not_have(self):
        retired = self.retire("waiting")
        path = self.published_with_evidence("live")
        self.git(self.notes, "branch", "docs/no-worktree", "origin/main")
        orphan = self.orphan("leftover", {"README.md": "notes\n"})
        self.use_store(self.ELSEWHERE)
        result = self.tool("prune")
        self.assertIn("keep live: its akagent task cannot be read", result.stderr)
        self.assertIn("keep branch docs/no-worktree: its akagent task cannot be read", result.stderr)
        self.assertIn("its akagent task cannot be read, so its owner is unknown: 1", result.stdout)
        self.assertIn("reclaim 0 of 1 retired checkouts", result.stdout)
        self.assertIn("reclaim 0 of 1 retired checkouts", self.tool("reclaim").stdout)
        parked = self.tool("park", "live", "--reason", "test", ok=False)
        self.assertIn("its akagent task cannot be read", parked.stderr)
        self.assertEqual((path / "tmp/transcript.txt").read_text(), "only copy")
        self.assertEqual((retired / "tmp/shot.txt").read_text(), "evidence")
        self.assertTrue(orphan.exists())
        self.assertLessEqual({"docs/live", "docs/waiting", "docs/no-worktree"}, set(self.branches()))

    def test_prune_never_parks_a_dirty_worktree_whose_task_this_store_does_not_have(self):
        path = self.published_with_evidence("live")
        (path / "draft.md").write_text("unfinished")
        self.use_store(self.ELSEWHERE)
        self.env["NOTES_TASK_DIRTY_GRACE_HOURS"] = "0"
        self.tool("prune")
        self.assertEqual((path / "draft.md").read_text(), "unfinished")

    def test_cleanup_waits_for_every_execution_of_an_ended_task(self):
        retired = self.retire("waiting")
        path = self.published_with_evidence("live")
        def record(status):
            self.tasks.write_text(json.dumps({"tasks": [
                {"id": name, "status": "failed", "disposition": "terminal",
                 "executions": [{"id": "one", "status": "finished"}, {"id": "two", "status": status}]}
                for name in ("live", "waiting")]}))
        for status in ("active", "waiting", None):
            record(status)
            result = self.tool("prune", "--verbose")
            self.assertIn("keep live: an execution of its task has not ended", result.stdout)
            self.assertTrue((path / "tmp/transcript.txt").exists(), status)
            self.assertTrue((retired / "tmp/shot.txt").exists(), status)
        record("stopped")
        self.tool("prune")
        self.assertFalse(path.exists(), "once every execution has ended the worktree goes as before")

    def test_ownership_releases_only_for_known_terminal_status_and_terminal_disposition(self):
        path = self.open_and_commit("releasing")
        self.tool("publish", "releasing")
        resources = [{"repository": "notes", "branch": "docs/releasing", "worktree_path": str(path)}]
        cases = [("finished", "terminal", True), ("failed", "terminal", True), ("stopped", "terminal", True),
                 ("finished", "deferred", False), ("finished", None, False), ("stopped", "", False),
                 ("archived", "terminal", False), ("paused", None, False), (None, "terminal", False),
                 ("active", "terminal", False), ("active", "deferred", False), ("active", None, False)]
        module = self.load_module()
        module.NOTES, module.AGENT_NOTES, module.ROOT = self.notes, self.operator_notes, self.wt_root
        from unittest.mock import patch
        for status, disposition, released in cases:
            # Real-shape record: the extra lifecycle fields the real akagent reports.
            task = {"id": "t-real", "title": "x", "status": status, "disposition": disposition, "condition": "none",
                    "committed": True, "archive_state": "complete", "cleanup_state": "complete"}

            def fake_json(*args, deadline=None, task=task):
                if args[:2] == ("task", "list"):
                    return {"tasks": [task]}
                return {"task": task, "resources": resources}

            with patch.object(module, "akagent_json", fake_json):
                paths, branches = module.live_claims()
            self.assertEqual(path.resolve().as_posix() not in paths, released, (status, disposition))
            self.assertEqual("docs/releasing" not in branches, released, (status, disposition))

    def test_unknown_task_status_keeps_the_checkout_in_a_real_prune(self):
        path = self.open_and_commit("unknown-status")
        self.tool("publish", "unknown-status")
        self.begin_state("unknown-status", status="archived")
        task = json.loads(self.tasks.read_text())["tasks"][0]
        task["disposition"] = "terminal"
        self.tasks.write_text(json.dumps({"tasks": [task]}))
        self.prune_all("--idle-hours", "0")
        self.assertTrue(path.exists(), "an unrecognized status never releases ownership")
        task["status"] = "finished"
        self.tasks.write_text(json.dumps({"tasks": [task]}))
        self.prune_all("--idle-hours", "0")
        self.assertFalse(path.exists())

    def test_stray_directory_after_retirement_blocks_open_and_is_kept_by_prune(self):
        """Documents current behavior (review finding 2); `open` is deliberately not redesigned here."""
        path = self.open_and_commit("stray")
        self.tool("publish", "stray")
        self.retire_only()
        saved, = (self.wt_root / ".notes-task-retired").glob("*/stray")
        self.assertFalse(path.exists())
        (path / "sub").mkdir(parents=True)
        (path / "sub/late.md").write_text("late\n")
        result = self.tool("open", "stray", ok=False)
        self.assertIn("not a recognized notes worktree", result.stderr)
        result = self.prune_all(ok=False, env={**self.env, "NOTES_TASK_RECLAIM_BUDGET": "-1"})
        self.assertEqual(result.returncode, 1, "an unreconciled orphan counts as a failure today")
        self.assertIn("keep orphan stray: sub/late.md is not on origin/main", result.stdout + result.stderr)
        self.assertEqual((path / "sub/late.md").read_text(), "late\n", "the stray bytes are untouched")
        self.assertTrue(saved.is_dir(), "the retired twin is untouched")

    def test_half_completed_worktree_move_is_held_and_recoverable_by_repair(self):
        path = self.open_and_commit("halfmove")
        self.tool("publish", "halfmove")
        tip = self.git(path, "rev-parse", "HEAD")
        # Simulate a hard stop after the directory rename but before the registration update.
        moved = self.wt_root / ".notes-task-retired/half/halfmove"
        moved.parent.mkdir(parents=True)
        path.rename(moved)
        self.assertEqual(self.tool("open", "halfmove", ok=False).returncode, 1)
        summary = self.prune_all("--idle-hours", "0").stdout
        self.assertIn("kept", summary)
        self.assertTrue((moved / "README.md").exists(), "the moved bytes are untouched")
        self.assertIn("docs/halfmove", self.branches(), "the branch is retained")
        subprocess.run(["git", "-C", str(moved), "worktree", "repair"], env=self.env, check=True, capture_output=True)
        self.assertEqual(self.git(moved, "rev-parse", "HEAD"), tip)
        self.assertEqual(self.git(moved, "branch", "--show-current"), "docs/halfmove")
        self.assertEqual(self.git(moved, "status", "--porcelain"), "")

    def test_prune_holds_when_hc_terminal_cwd_is_unreadable(self):
        path = self.open_and_commit("cwdgone")
        self.tool("publish", "cwdgone")
        self.fake(Path(self.env["TMUX_BIN"]), "raise SystemExit(1)")
        self.fake(Path(self.env["HC_BIN"]), """import json, sys
if sys.argv[1] == "get":
    sys.exit(1)
print(json.dumps({"terminals": [{"address": "t1", "cwd": "/elsewhere"}]}))
""")
        result = self.tool("prune", "--idle-hours", "0", ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("working directory unreadable", result.stderr)
        self.assertTrue(path.exists())
        self.assertIn("docs/cwdgone", self.branches())

    def test_prune_keeps_every_notes_resource_of_a_live_task(self):
        old = self.open_and_commit("old-res")
        self.tool("publish", "old-res")
        self.open_and_commit("new-res")
        self.tool("publish", "new-res")
        self.tasks.write_text(json.dumps({"tasks": [{"id": "long-lived", "status": "waiting", "resources": [
            {"id": "1", "repository": "notes", "branch": "docs/old-res", "worktree_path": str(old)},
            {"id": "2", "repository": "notes", "branch": "docs/new-res"},
        ]}]}))
        self.tool("prune", "--idle-hours", "0")
        self.assertTrue(old.exists(), "an older resource of a live task is still owned")
        self.assertIn("docs/old-res", self.branches())
        self.assertIn("docs/new-res", self.branches())

    def test_ownership_functions_have_no_lenient_mode(self):
        import importlib.machinery, importlib.util, inspect
        loader = importlib.machinery.SourceFileLoader("notes_task_strict", str(TOOL))
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(module)
        for fn in (module.live_claims, module.pane_paths):
            self.assertNotIn("strict", inspect.signature(fn).parameters)
        self.assertTrue(hasattr(module, "strict_ownership"))

    def archived(self, name, rel):
        return sorted((self.notes / "tmp" / name).glob(f"*/{rel}"))

    def test_archive_never_merges_into_an_existing_directory(self):
        path = self.open_and_commit("clash")
        self.tool("publish", "clash")
        (path / "tmp").mkdir()
        (path / "tmp" / "unique.txt").write_text("unique evidence")
        old = self.notes / "tmp" / "clash" / "tmp"
        old.mkdir(parents=True)
        (old / "unique.txt").write_text("older evidence")
        self.tool("prune", "--idle-hours", "0")
        self.assertFalse(path.exists())
        self.assertEqual((old / "unique.txt").read_text(), "older evidence")
        self.assertEqual([p.read_text() for p in self.archived("clash", "tmp/unique.txt")], ["unique evidence"])

    def test_archive_copies_overlapping_ignored_paths_once(self):
        path = self.open_and_commit("overlap")
        self.tool("publish", "overlap")
        (self.notes / ".git" / "info" / "exclude").write_text("*.log\n__pycache__/\n")
        (path / "trials" / "__pycache__").mkdir(parents=True)
        (path / "trials" / "run.log").write_text("log")
        (path / "trials" / "__pycache__" / "m.pyc").write_text("bytecode")
        listed = self.git(path, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory").split()
        self.assertLessEqual({"trials/", "trials/__pycache__/", "trials/run.log"}, set(listed))
        self.env["NOTES_TASK_ARCHIVE_MAX_BYTES"] = "11"  # exactly the two files, each counted once
        self.tool("prune", "--idle-hours", "0")
        self.assertFalse(path.exists())
        self.assertEqual([p.read_text() for p in self.archived("overlap", "trials/run.log")], ["log"])
        self.assertEqual([p.read_text() for p in self.archived("overlap", "trials/__pycache__/m.pyc")], ["bytecode"])

    def test_archive_failure_holds_the_checkout_and_loses_nothing(self):
        path = self.open_and_commit("stuck")
        self.tool("publish", "stuck")
        (path / "tmp").mkdir()
        (path / "tmp" / "keep.txt").write_text("evidence")
        (self.notes / "tmp").mkdir(exist_ok=True)
        (self.notes / "tmp" / "stuck").write_text("a file where the archive directory must go")
        result = self.tool("prune", "--idle-hours", "0", ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((path / "tmp" / "keep.txt").read_text(), "evidence")
        self.assertIn("docs/stuck", self.branches())

    def test_archive_size_cap_holds_instead_of_truncating(self):
        path = self.open_and_commit("big")
        self.tool("publish", "big")
        (path / "tmp").mkdir()
        (path / "tmp" / "blob.bin").write_text("x" * 100)
        self.env["NOTES_TASK_ARCHIVE_MAX_BYTES"] = "10"
        result = self.tool("prune", "--idle-hours", "0", ok=False)
        self.assertIn("archive cap", result.stderr)
        self.assertEqual((path / "tmp" / "blob.bin").read_text(), "x" * 100)
        self.assertIn("docs/big", self.branches())

    # Reclaim deletes only where a file opened during removal is kept: by a write lease on Linux, by a
    # filesystem that refuses to unlink a file in use on macOS.
    linux_only = unittest.skipUnless(sys.platform.startswith("linux"), "needs /proc, leases, prctl or namespaces")
    darwin_only = unittest.skipUnless(sys.platform == "darwin", "macOS deletion")

    # Reclaim (user request: get disk back without losing anything that exists only in a recovery checkout).
    def retire(self, name, evidence="evidence"):
        path = self.open_and_commit(name)
        self.env["NOTES_TASK_ENABLE_PRUNE"] = "0"  # a real syncdots would remove it as part of publishing
        try:
            self.tool("publish", name)
        finally:
            del self.env["NOTES_TASK_ENABLE_PRUNE"]
        (path / "tmp").mkdir()
        (path / "tmp" / "shot.txt").write_text(evidence)
        self.retire_only()
        return self.retired(name)

    def retired(self, name):
        [path] = (self.wt_root / ".notes-task-retired").glob(f"*/{name}")
        return path.resolve()  # as Git records it, where the temporary folder is a symlink (macOS)

    def registered(self):
        return self.git(self.notes, "worktree", "list", "--porcelain")

    @deletes
    def test_reclaim_frees_old_published_checkout_and_open_rebuilds_it(self):
        path = self.retire("done")
        tip = self.git(path, "rev-parse", "HEAD")
        held = self.tool("reclaim", enable_prune=False).stdout
        self.assertIn("reclaim off (NOTES_TASK_ENABLE_PRUNE=0)", held)
        self.assertIn("would reclaim done (docs/done", self.tool("reclaim", "--dry-run").stdout)
        self.assertTrue((path / "done.md").exists())

        self.assertIn("reclaim 1 of 1 retired checkouts", self.tool("reclaim").stdout)
        self.assertEqual(list((self.wt_root / ".notes-task-retired").glob("*/*")), [])
        self.assertNotIn(".notes-task-retired", self.registered())
        self.assertEqual(self.git(self.notes, "rev-parse", "docs/done"), tip)
        # The archive made at retirement is reused, not copied again.
        [evidence] = (self.notes / "tmp" / "done").glob("*/tmp/shot.txt")
        self.assertEqual(evidence.read_text(), "evidence")
        rebuilt = Path(self.tool("open", "done").stdout.strip())
        self.assertEqual((rebuilt / "done.md").read_text(), "report\n")

    @deletes
    def test_reclaim_waits_for_a_running_syncdots_notes_pull_before_it_fetches(self):
        sync_env = self.use_real_syncdots()
        self.retire("queued-reclaim")
        git_env, ready, release = self.blocking_git("fetch")
        syncdots = self.start(self.env["SYNCDOTS_BIN"], "--quiet", **sync_env, **git_env)
        waiting = None
        try:
            self.wait_until_blocked(ready, syncdots)
            waiting = self.start("python3", str(TOOL), "reclaim",
                                 NOTES_REPO=str(self.notes), NOTES_TASK_ENABLE_PRUNE="1")
            if waiting.line_containing("waiting for fetch.lock") is None:
                self.fail(f"it fetched during the pull: {waiting.read_rest()}")
        finally:
            release.touch()
            sync_status, sync_output = syncdots.finish()
            status, output = waiting.finish() if waiting else (None, "")
        self.assertEqual(sync_status, 0, sync_output)
        self.assertEqual(status, 0, output)
        self.assertIn("reclaim 1 of 1", output)

    @deletes
    def test_cleanup_skips_a_clone_whose_fetch_lock_a_long_syncdots_pull_holds(self):
        # Review of the fetch-lock repair: reclaim and prune hold retirement.lock and a time budget, so a pull
        # that outlasts a short wait must make them skip the clone, not wait out the 420 s general allowance.
        sync_env = self.use_real_syncdots()
        reclaimable = self.retire("held-reclaim")
        git_env, ready, release = self.blocking_git("fetch")
        syncdots = self.start(self.env["SYNCDOTS_BIN"], "--quiet", **sync_env, **git_env)
        try:
            self.wait_until_blocked(ready, syncdots)
            for command, phase in ((("reclaim",), "(reclaiming)"),
                                   (("prune", "--idle-hours", "0"), "(retiring)")):
                started = time.monotonic()
                result = subprocess.run(["python3", str(TOOL), *command], text=True, capture_output=True, timeout=60,
                                        env={**self.env, "NOTES_REPO": str(self.notes), "NOTES_TASK_ENABLE_PRUNE": "1",
                                             "NOTES_TASK_FETCH_WAIT": "0.5", "NOTES_TASK_LOCK_WAIT": "300"})
                self.assertLess(time.monotonic() - started, 30, command)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(phase, result.stderr, command)
                self.assertIn("fetch.lock", result.stderr, command)
                self.assertTrue(reclaimable.exists(), command)
        finally:
            release.touch()
            sync_status, sync_output = syncdots.finish()
        self.assertEqual(sync_status, 0, sync_output)

    @deletes
    def test_reclaim_archives_evidence_written_after_retirement(self):
        path = self.retire("late-evidence")
        (path / "tmp" / "later.txt").write_text("only copy")
        self.tool("reclaim")
        self.assertFalse(path.exists())
        [kept] = (self.notes / "tmp" / "late-evidence").glob("*/tmp/later.txt")
        self.assertEqual(kept.read_text(), "only copy")

    @deletes
    def test_prune_reclaims_old_recovery_checkouts(self):
        path = self.retire("swept")
        self.assertIn("would reclaim swept", self.tool("prune", "--dry-run").stdout)
        self.assertTrue(path.exists())
        self.assertIn("reclaim 1 of 1 retired checkouts", self.tool("prune").stdout)
        self.assertEqual(list((self.wt_root / ".notes-task-retired").rglob("swept.md")), [])
        self.assertNotIn(".notes-task-retired", self.registered())

    @deletes
    def test_prune_frees_a_checkout_in_the_run_that_retires_it(self):
        path = self.open_and_commit("idle-for-weeks")
        self.tool("publish", "idle-for-weeks")
        output = self.tool("prune").stdout
        self.assertIn("reclaim 1 of 1 retired checkouts", output)
        self.assertNotIn(".notes-task-retired", self.registered())
        self.assertFalse(path.exists())

    @deletes
    def test_reclaim_keeps_what_git_cannot_rebuild(self):
        cases = {
            "dirty": ("has uncommitted changes", lambda p: (p / "dirty.md").write_text("only copy")),
            "staged": ("has uncommitted changes", lambda p: (
                (p / "README.md").write_text("only copy"), self.git(p, "add", "README.md"),
                (p / "README.md").write_text("notes\n"))),
            "flagged": ("index flags", lambda p: (
                self.git(p, "update-index", "--assume-unchanged", "README.md"),
                (p / "README.md").write_text("only copy"))),
            "nested": ("nested repository", lambda p: self.git(p, "init", "--quiet", str(p / "tmp" / "repo"))),
            "bisecting": ("operation in progress", lambda p: self.git(p, "bisect", "start")),
            "locked": ("worktree is locked", lambda p: self.git(self.notes, "worktree", "lock", str(p))),
        }
        paths = {name: self.retire(name) for name in cases}
        for name, (_, spoil) in cases.items():
            if spoil:
                spoil(paths[name])
        output = self.tool("reclaim", "--verbose").stdout
        for name, (reason, _) in cases.items():
            with self.subTest(name):
                self.assertRegex(output, f"keep retired {name}: .*{reason}")
                self.assertTrue((paths[name] / f"{name}.md").exists())
        self.assertEqual((paths["dirty"] / "dirty.md").read_text(), "only copy")
        self.assertIn("reclaim 0 of 6", output)

    # Intent: some Git builds leave an empty marker file in every checkout's Git folder, which must not
    # keep reclaim from freeing anything; Git's own files, content and folders there still must.
    @deletes
    def test_reclaim_frees_a_checkout_with_an_empty_unknown_file_in_its_git_folder(self):
        path = self.retire("marked")
        admin = Path(self.git(path, "rev-parse", "--absolute-git-dir"))
        (admin / "vendor-ref-updated").touch()
        self.assertIn("reclaim 1 of 1 retired checkouts", self.tool("reclaim", "--verbose").stdout)
        self.assertFalse(path.exists())
        self.assertFalse(admin.exists())

    def test_only_an_empty_unknown_file_passes_the_git_folder_check(self):
        path = self.retire("admin-state")
        tip = self.git(path, "rev-parse", "HEAD")
        admin = Path(self.git(path, "rev-parse", "--absolute-git-dir"))
        module = self.load_module()
        module.require_quiet_admin(admin, tip)

        def accepted(name, make):
            item = admin / name
            make(item)
            try:
                module.require_quiet_admin(admin, tip)
                return True
            except module.Hold as hold:
                self.assertIn("operation in progress or unfamiliar state", str(hold))
                return False
            finally:
                item.rmdir() if item.is_dir() and not item.is_symlink() else item.unlink()

        for name in ("vendor-ref-updated", "tool2-seen"):
            with self.subTest(name):
                self.assertTrue(accepted(name, Path.touch))
        empty_but_held = (
            "MERGE_HEAD", "MERGE_MODE", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_START", "BISECT_ANCESTORS_OK",
            "index.lock", "HEAD.lock", "config.worktree", "sharedindex.0", "locked", "shallow",
            "rebase-merge", "rebase-apply", "Vendor-Marker", "vendor-marker.lock", "vendor_marker",
        )
        for name in empty_but_held:
            with self.subTest(name):
                self.assertFalse(accepted(name, Path.touch))
        others = {
            "non-empty": lambda item: item.write_text("only copy"),
            "empty folder": Path.mkdir,
            "link to an empty file": lambda item: item.symlink_to(os.devnull),
            "dangling link": lambda item: item.symlink_to(admin / "nowhere"),
            "pipe": os.mkfifo,
        }
        for kind, make in others.items():
            with self.subTest(kind):
                self.assertFalse(accepted("vendor-ref-updated", make))

    @deletes
    def test_reclaim_keeps_bytes_a_clean_filter_hides(self):
        path = self.retire("filtered")
        (self.notes / ".git" / "info" / "attributes").write_text("filtered.md filter=local\n")
        self.git(self.notes, "config", "filter.local.clean", "grep -v '^LOCAL:'")
        (path / "filtered.md").write_text("report\nLOCAL: only copy\n")
        self.git(path, "add", "filtered.md")  # refreshes the stat data; status now reads clean
        self.assertEqual(self.git(path, "status", "--porcelain"), "")
        self.assertIn("differs from HEAD byte for byte", self.tool("reclaim", "--verbose").stdout)
        self.assertEqual((path / "filtered.md").read_text(), "report\nLOCAL: only copy\n")

    @deletes
    def test_reclaim_keeps_unpublished_owned_and_occupied_checkouts(self):
        path = self.open_and_commit("unpublished")
        moved = self.wt_root / ".notes-task-retired" / "slot" / "unpublished"
        moved.parent.mkdir(parents=True)
        self.git(self.notes, "worktree", "move", str(path), str(moved))
        unpublished = self.retired("unpublished")
        live, occupied = self.retire("live"), self.retire("occupied")
        self.tasks.write_text(json.dumps({"tasks": [{"id": "live", "status": "waiting"}]}))
        self.panes.write_text(f"{occupied}\n")
        output = self.tool("reclaim", "--verbose").stdout
        self.assertIn("keep retired unpublished: tip is not on origin/main", output)
        self.assertIn("keep retired live: owned by a live task", output)
        self.assertIn("keep retired occupied: a tmux pane is inside it", output)
        for path in (unpublished, live, occupied):
            self.assertTrue(path.exists())

    HOLDER = """
import ctypes, mmap, os, sys
path, how = sys.argv[1], sys.argv[2]
if how in ("cwd", "hidden-cwd"):
    os.chdir(os.path.dirname(path))
else:
    handle = open(path, "r+b")
    if how not in ("open", "hidden-open"):
        mapping = mmap.mmap(handle.fileno(), 0)
        handle.close()
if how.startswith("hidden-"):
    # PR_SET_DUMPABLE=0 makes /proc/<pid> unreadable to other processes of the same user.
    assert ctypes.CDLL(None).prctl(4, 0, 0, 0, 0) == 0
print("ready", flush=True)
sys.stdin.read()
"""

    @deletes
    def test_reclaim_keeps_a_checkout_a_process_is_using(self):
        hidden = ("hidden-open", "hidden-mmap") if sys.platform.startswith("linux") else ()
        for how in ("cwd", "open", "mmap", *hidden):
            with self.subTest(how):
                path = self.retire(f"held-{how}")
                holder = subprocess.Popen([sys.executable, "-c", self.HOLDER, str(path / f"held-{how}.md"), how],
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                try:
                    self.assertEqual(holder.stdout.readline(), "ready\n")
                    output = self.tool("reclaim", "--verbose").stdout
                finally:
                    holder.communicate()
                self.assertRegex(output, f"keep retired held-{how}: (a process is using it|a file is open elsewhere)")
                self.assertTrue((path / f"held-{how}.md").exists())
                self.tool("reclaim")
                self.assertFalse(path.exists(), "once the process is gone the checkout is freed")

    @linux_only
    def test_reclaim_frees_a_checkout_that_only_an_uninspectable_process_stands_in(self):
        # The captain's accepted risk: that process loses its emptied folder, and no data goes with it.
        path = self.retire("stood-in")
        tip = self.git(path, "rev-parse", "HEAD")
        holder = subprocess.Popen([sys.executable, "-c", self.HOLDER, str(path / "stood-in.md"), "hidden-cwd"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline(), "ready\n")
            self.assertIn("reclaim 1 of 1", self.tool("reclaim").stdout)
        finally:
            holder.communicate()
        self.assertEqual(self.git(self.notes, "rev-parse", "docs/stood-in"), tip)
        [evidence] = (self.notes / "tmp" / "stood-in").glob("*/tmp/shot.txt")
        self.assertEqual(evidence.read_text(), "evidence")

    # The captain's ask: clean up on every machine, macOS included, without losing a save made while a file
    # is being deleted. These holders are ones lsof cannot show, as it shows nothing of another account's.
    def lsof_shows_only_reclaim(self):
        real = shutil.which("lsof") or "/usr/sbin/lsof"
        fake = self.root / "lsof-only-reclaim" / "lsof"
        fake.parent.mkdir()
        fake.write_text(f'#!/bin/sh\nexec {shlex.quote(real)} -w -n -P -p "$PPID" -F pn\n')  # reclaim runs it
        fake.chmod(0o755)
        self.env["PATH"] = f"{fake.parent}{os.pathsep}{self.env['PATH']}"

    SAVED = "saved!\n"  # as long as the "report\n" it saves over, so a mapping can hold it
    # Holds a file open, or only mapped, until its input ends; then saves through it or just exits.
    SAVER = f"""
import ctypes, mmap, sys
path, how, save = sys.argv[1], sys.argv[2], sys.argv[3] == "save"
handle = open(path, "r+b")
if how == "mmap":
    # libc's mmap: Python's keeps a descriptor of its own (trackfd=False needs 3.13), and here the
    # mapping alone must hold the file.
    libc = ctypes.CDLL(None, use_errno=True)
    libc.mmap.restype = ctypes.c_void_p
    libc.mmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_long]
    mapping = libc.mmap(None, {len(SAVED)}, mmap.PROT_READ | mmap.PROT_WRITE, mmap.MAP_SHARED, handle.fileno(), 0)
    assert mapping != ctypes.c_void_p(-1).value, ctypes.get_errno()
    handle.close()
print("ready", flush=True)
sys.stdin.read()
if save and how == "mmap":
    ctypes.memmove(mapping, {SAVED.encode()!r}, {len(SAVED)})
elif save:
    handle.write({SAVED.encode()!r})
    handle.flush()
"""

    @darwin_only
    def test_macos_reclaim_keeps_a_file_a_process_holds_and_what_it_saves_later(self):
        self.lsof_shows_only_reclaim()
        for how, save in (("open", "save"), ("mmap", "save"), ("open", "exit")):
            with self.subTest(how=how, then=save):
                name = f"unseen-{how}-{save}"
                path = self.retire(name)
                holder = subprocess.Popen([sys.executable, "-c", self.SAVER, str(path / f"{name}.md"), how, save],
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                try:
                    self.assertEqual(holder.stdout.readline(), "ready\n")
                    result = self.tool("reclaim", "--verbose", ok=False)
                finally:
                    holder.communicate()
                self.assertIn("a process has a file open", result.stdout + result.stderr)
                expected = self.SAVED if save == "save" else "report\n"
                self.assertEqual((self.staged(name) / f"{name}.md").read_text(), expected)
                path = self.settle(name)
                self.assertEqual((path / f"{name}.md").read_text(), expected)
                output = self.tool("reclaim", "--verbose").stdout
                if save == "save":
                    self.assertIn(f"keep retired {name}", output)
                    self.assertEqual((path / f"{name}.md").read_text(), self.SAVED)
                else:
                    self.assertIn(f"reclaim {name} (docs/{name}", output)
                    self.assertFalse(path.exists())

    @darwin_only
    def test_macos_reclaim_keeps_a_file_opened_after_it_was_proven_closed(self):
        path = self.retire("opened-late")
        late = """
closed, holders = scope["require_closed"], []
def opened_after(held, probe):
    closed(held, probe)
    if held.name == "opened-late.md":
        holders.append(open(held))  # for reading: one for writing is refused by then
scope["require_closed"] = opened_after
"""
        result = self.killed_reclaim(path, late, "--verbose")
        self.assertIn("a process opened a file during deletion", result.stdout + result.stderr)
        kept = self.staged("opened-late") / "opened-late.md"
        self.assertEqual(kept.read_text(), "report\n")
        self.assertEqual(stat.S_IMODE(kept.stat().st_mode), 0o644)

    # A browser that a test downloads is a macOS app bundle. macOS gives a few of a bundle's files (PkgInfo, those
    # under *.lproj and _CodeSignature) no second name outside a bundle, and proving a file closed takes one:
    # every reclaim failed on such a checkout, and looked at it first again, until the browser was deleted by hand.
    BUNDLE = "tmp/browsers/Browser.app/Contents"
    BUNDLE_FILES = ("PkgInfo", "Resources/en.lproj/InfoPlist.strings", "_CodeSignature/CodeResources", "Info.plist")

    def retire_with_bundle(self, name):
        path = self.retire(name)
        for rel in self.BUNDLE_FILES:
            file = path / self.BUNDLE / rel
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("report\n")
        return path

    def left_set_aside(self):
        return list((self.wt_root / ".notes-task-retired").rglob(".removing-*"))

    @darwin_only
    def test_macos_reclaim_frees_a_checkout_that_holds_an_app_bundle(self):
        self.retire_with_bundle("bundled")
        self.assertIn("reclaim 1 of 1", self.tool("reclaim").stdout)
        self.assertEqual(list((self.wt_root / ".notes-task-retired").glob("*/*")), [])
        self.assertNotIn(".notes-task-retired", self.registered())
        for rel in self.BUNDLE_FILES:
            [copy] = (self.notes / "tmp" / "bundled").glob(f"*/{self.BUNDLE}/{rel}")
            self.assertEqual(copy.read_text(), "report\n")

    @darwin_only
    def test_macos_reclaim_keeps_a_bundle_file_a_process_holds_and_what_it_saves_later(self):
        self.lsof_shows_only_reclaim()
        path, rel = self.retire_with_bundle("bundle-held"), f"{self.BUNDLE}/PkgInfo"
        holder = subprocess.Popen([sys.executable, "-c", self.SAVER, str(path / rel), "open", "save"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline(), "ready\n")
            result = self.tool("reclaim", "--verbose", ok=False)
        finally:
            holder.communicate()
        self.assertIn("a process has a file open", result.stdout + result.stderr)
        self.assertEqual((self.staged("bundle-held") / rel).read_text(), self.SAVED)
        self.assertEqual(self.left_set_aside(), [])
        self.settle("bundle-held")
        self.assertIn("reclaim 1 of 1", self.tool("reclaim").stdout)
        archived = (self.notes / "tmp" / "bundle-held").glob(f"*/{rel}")
        self.assertIn(self.SAVED, [copy.read_text() for copy in archived])

    DIE_PROVING_A_BUNDLE_FILE_CLOSED = """
unlink = scope["unlink_unless_busy"]
def die_proving(file):
    if any(part.endswith(".probes") for part in pathlib.Path(file).parts):
        os._exit(9)
    unlink(file)
scope["unlink_unless_busy"] = die_proving
"""

    @darwin_only
    def test_a_reclaim_stopped_while_proving_a_bundle_file_closed_is_recoverable(self):
        for command in ("reclaim", "open"):
            with self.subTest(command):
                name = f"bundle-cut-{command}"
                path = self.retire_with_bundle(name)
                self.assertEqual(self.killed_reclaim(path, self.DIE_PROVING_A_BUNDLE_FILE_CLOSED).returncode, 9)
                [probes] = self.staged(name).parent.glob(".removing-*.probes")
                [second] = [file for file in probes.rglob("*") if not file.is_dir()]
                self.assertEqual(second.stat().st_nlink, 2)
                rel = second.relative_to(probes)
                if command == "reclaim":
                    path = self.settle(name)
                else:
                    path = Path(self.tool("open", name).stdout.strip())
                    self.assertEqual(self.git(path, "status", "--porcelain"), "")
                self.assertEqual((path / rel).read_text(), "report\n")
                self.assertEqual((path / rel).stat().st_nlink, 1)
                self.assertEqual(self.left_set_aside(), [])
                if command == "reclaim":
                    self.assertIn(f"reclaim {name} (docs/{name}", self.tool("reclaim").stdout)

    REFUSE_EVERY_SECOND_NAME = """
import errno
link = os.link
def refused(source, target, **kwargs):
    if any(part.endswith((".probe", ".probes")) for part in pathlib.Path(target).parts):
        raise PermissionError(errno.EPERM, "Operation not permitted", str(source))
    return link(source, target, **kwargs)
os.link = refused
"""

    @darwin_only
    def test_macos_reclaim_keeps_a_checkout_whose_file_gets_no_second_name(self):
        path = self.retire("unprovable")
        result = self.killed_reclaim(path, self.REFUSE_EVERY_SECOND_NAME, "--verbose")
        self.assertIn("macOS refuses a file a second name", result.stdout + result.stderr)
        self.assertEqual(self.left_set_aside(), [])
        self.settle("unprovable")
        self.assertIn("reclaim 1 of 1", self.tool("reclaim").stdout)

    # A finished save used to vanish when it was made between the proof that a file is closed and its removal. macOS
    # has no lease to stop it, so each file loses its write permission first (`seal`). That narrows the gap only.
    def retire_with_modes(self, name):
        """A checkout whose files have permissions no default would give back: {file in it: its mode}."""
        path = self.retire_with_bundle(name)
        modes = {f"{name}.md": 0o664, f"{self.BUNDLE}/PkgInfo": 0o620, "tmp/shot.txt": 0o444}
        for rel, mode in modes.items():
            (path / rel).chmod(mode)
        return path, modes

    @darwin_only
    def test_macos_reclaim_refuses_an_open_for_writing_once_a_file_is_proven_closed(self):
        path, modes = self.retire_with_modes("sealed")
        late = """
import errno
closed, sealed, folders = scope["require_closed"], scope["seal"], {}
def seal(held, signature):
    folders[held] = os.open(held.parent, os.O_RDONLY)  # a folder handle from before the seal
    return sealed(held, signature)
def write_late(held, probe):
    closed(held, probe)
    for how, name, folder in (("path", held, None), ("folder", held.name, folders[held])):
        for flags in (os.O_WRONLY, os.O_RDWR | os.O_TRUNC):
            try:
                os.close(os.open(name, flags, dir_fd=folder))
                print("opened", how, held.name)
            except PermissionError as error:
                assert error.errno == errno.EACCES
                print("refused", how, held.name)
scope["seal"], scope["require_closed"] = seal, write_late
"""
        result = self.killed_reclaim(path, late)
        self.assertIn("reclaim 1 of 1", result.stdout, result.stderr)
        self.assertNotIn("opened ", result.stdout)
        for name in [*(Path(rel).name for rel in modes), ".git"]:
            for how in ("path", "folder"):
                self.assertEqual(result.stdout.count(f"refused {how} {name}\n"), 2, name)

    @darwin_only
    def test_a_reclaim_stopped_while_a_file_is_sealed_gives_its_permissions_back(self):
        for index, target in enumerate(("tracked", "bundle", "read-only", "pointer")):
            for command in ("reclaim", "open"):
                with self.subTest(target, command=command):
                    name = f"sealed-{index}-{command}"
                    path, modes = self.retire_with_modes(name)
                    if target == "pointer":
                        rel, mode = ".git", 0o640
                        (path / rel).chmod(mode)
                    else:
                        rel, mode = list(modes.items())[("tracked", "bundle", "read-only").index(target)]
                    die = f"""
sealed = scope["seal"]
def die_sealed(held, signature):
    mode = sealed(held, signature)
    if signature[0] == {(path / rel).stat().st_ino}:  # not by name: earlier cases left checkouts like this one
        os._exit(9)
    return mode
scope["seal"] = die_sealed
"""
                    result = self.killed_reclaim(path, die, "--verbose")
                    self.assertEqual(result.returncode, 9, result.stdout + result.stderr)
                    [held] = self.set_aside(name)
                    self.assertEqual(stat.S_IMODE(held.stat().st_mode), mode & ~0o222)
                    if command == "reclaim":
                        path = self.settle(name)
                    else:
                        path = Path(self.tool("open", name).stdout.strip())
                        self.assertEqual(self.git(path, "status", "--porcelain"), "")
                    self.assertEqual(stat.S_IMODE((path / rel).stat().st_mode), mode)
                    self.assertEqual(self.left_set_aside(), [])
                    if command == "reclaim":
                        self.assertIn(f"reclaim {name} (docs/{name}", self.tool("reclaim").stdout)

    @darwin_only
    def test_a_sealed_file_that_cannot_go_back_still_gets_its_permissions_back(self):
        path, modes = self.retire_with_modes("sealed-stuck")
        die = """
sealed = scope["seal"]
def die_sealed(held, signature):
    mode = sealed(held, signature)
    if held.name == "PkgInfo":
        os._exit(9)
    return mode
scope["seal"] = die_sealed
"""
        self.assertEqual(self.killed_reclaim(path, die).returncode, 9)
        [held] = self.set_aside("sealed-stuck")
        rel = f"{self.BUNDLE}/PkgInfo"
        folder = (self.staged("sealed-stuck") / rel).parent
        folder.rename(self.root / "moved-away")
        folder.symlink_to(self.root / "moved-away")
        self.assertIn("cannot be put back", self.tool("reclaim", "--verbose").stdout)
        self.assertEqual(stat.S_IMODE(held.stat().st_mode), modes[rel])

    @darwin_only
    def test_macos_reclaim_gives_every_kept_file_its_permissions_back(self):
        for index in range(3):
            name = f"held-modes-{index}"
            path, modes = self.retire_with_modes(name)
            rel, mode = list(modes.items())[index]
            with self.subTest(rel):
                result = self.killed_reclaim(path, self.refuse_a_second_name(rel), "--verbose")
                self.assertIn("macOS refuses a file a second name", result.stdout + result.stderr)
                self.assertEqual(stat.S_IMODE((self.staged(name) / rel).stat().st_mode), mode)
                self.assertEqual(stat.S_IMODE((self.settle(name) / rel).stat().st_mode), mode)
                self.assertIn("reclaim 1 of 1", self.tool("reclaim").stdout)

    def refuse_a_second_name(self, rel):
        every = "for part in pathlib.Path(target).parts):"
        self.assertIn(every, self.REFUSE_EVERY_SECOND_NAME)
        return self.REFUSE_EVERY_SECOND_NAME.replace(
            every, f"{every[:-1]} and pathlib.Path(source).name == {Path(rel).name!r}:")

    @darwin_only
    def test_macos_reclaim_keeps_a_file_it_cannot_seal(self):
        path, _ = self.retire_with_modes("unsealable")
        for refusal in ('raise PermissionError(1, "Operation not permitted")', "pass"):
            with self.subTest(refusal):
                result = self.killed_reclaim(path, f"def fchmod(*args): {refusal}\nos.fchmod = fchmod\n", "--verbose")
                self.assertRegex(result.stdout, "write permission cannot be taken away|permissions did not change")
                self.assertIn("reclaim 0 of 1", result.stdout)
                self.assertEqual(self.left_set_aside(), [])
                path = self.settle("unsealable")
                self.assertEqual(stat.S_IMODE((path / "unsealable.md").stat().st_mode), 0o664)

    @darwin_only
    def test_macos_reclaim_keeps_a_file_whose_permissions_cannot_be_given_back(self):
        path, modes = self.retire_with_modes("unrestored")
        stuck = self.refuse_a_second_name("unrestored.md") + """
fchmod = os.fchmod
def only_take_away(descriptor, mode):
    if mode & 0o222:
        raise PermissionError(errno.EPERM, "Operation not permitted")
    fchmod(descriptor, mode)
os.fchmod = only_take_away
"""
        for _ in range(2):  # the run that sealed it, then one that finds it sealed
            result = self.killed_reclaim(path, stuck, "--verbose")
            self.assertIn("cannot be given its permissions back", result.stdout + result.stderr)
            self.assertIn("reclaim 0 of 1", result.stdout)
            [held] = self.set_aside("unrestored")
            self.assertEqual((held.name, held.read_text()), ("unrestored.md", "report\n"))
        file = self.settle("unrestored") / "unrestored.md"
        self.assertEqual(file.read_text(), "report\n")
        self.assertEqual(stat.S_IMODE(file.stat().st_mode), modes["unrestored.md"])
        self.assertEqual(self.left_set_aside(), [])

    @darwin_only
    def test_macos_reclaim_leaves_the_permissions_of_a_file_with_a_second_name(self):
        path = self.retire("two-names")
        other = self.root / "second-name.md"
        os.link(path / "two-names.md", other)
        other.chmod(0o664)
        self.assertIn("reclaim 1 of 1", self.tool("reclaim").stdout)
        self.assertEqual(stat.S_IMODE(other.stat().st_mode), 0o664)
        self.assertEqual(other.read_text(), "report\n")

    @darwin_only
    def test_sealing_never_follows_a_link(self):
        scope = runpy.run_path(str(TOOL), run_name="driver")
        target, link = self.root / "target", self.root / "link"
        target.write_text("kept\n")
        target.chmod(0o664)
        link.symlink_to(target)
        for signature in (scope["entry_signature"](link.lstat()), scope["entry_signature"](target.stat())):
            with self.assertRaises(scope["Hold"]):
                scope["seal"](link, signature)
            scope["unseal"](link, signature)
        self.assertTrue(link.is_symlink())
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o664)

    def killed_reclaim(self, path, patch_body, *flags, command="reclaim", launcher=()):
        """Run the real reclaim in a process that `patch_body` kills or disturbs partway."""
        driver = f"""
import os, pathlib, runpy, sys
tool = runpy.run_path({str(TOOL)!r}, run_name="driver")
scope = tool["main"].__globals__
{patch_body}
sys.argv = ["notes-task", {command!r}, *{list(flags)!r}]
sys.exit(scope["main"]())
"""
        env = {**self.env, "NOTES_REPO": str(self.notes), "NOTES_TASK_ENABLE_PRUNE": "1"}
        return subprocess.run([*launcher, sys.executable, "-c", driver], env=env, text=True, capture_output=True)

    def staged(self, name):
        [path] = (self.wt_root / ".notes-task-retired" / ".reclaim").glob(f"*/{name}")
        return path.resolve()

    # Calls `after` with each file a deletion removes: by Path.unlink on Linux, by unlink_unless_busy on macOS.
    # The names macOS unlinks only to prove a file closed (.busy-probe-*, .removing-*.probe, and those under
    # .removing-*.probes) are not deletions.
    AFTER_UNLINK = """
def after_unlink(after):
    def wrap(unlink):
        def unlinked(file, *args, **kwargs):
            unlink(file, *args, **kwargs)
            file = pathlib.Path(file)
            if not file.name.startswith((".busy-probe-", ".removing-")) \\
                    and not any(part.endswith(".probes") for part in file.parts):
                after(file)
        return unlinked
    pathlib.Path.unlink = wrap(pathlib.Path.unlink)
    scope["unlink_unless_busy"] = wrap(scope["unlink_unless_busy"])
"""

    DIE_AFTER_FIRST_DELETE = AFTER_UNLINK + """
def die_after(file):
    if ".reclaim" in file.parts and file.parent.name != "tmp":  # evidence goes first
        os._exit(9)
after_unlink(die_after)
"""

    def interrupt_reclaim(self, name, prepare=lambda path: None):
        """Kill the real reclaim right after its first deleted file."""
        path = self.retire(name)
        prepare(path)
        result = self.killed_reclaim(path, self.DIE_AFTER_FIRST_DELETE)
        self.assertEqual(result.returncode, 9, result.stderr)
        staged = self.staged(name)
        self.assertTrue(self.git(staged, "ls-files", "--deleted"), "a file is already gone")
        return staged

    def pinned_drafts(self, name):
        refs = self.git(self.notes, "for-each-ref", "--format=%(objectname) %(objecttype)",
                        f"refs/notes-task/reclaimed/{name}/").splitlines()
        return [self.git(self.notes, "cat-file", "blob", ref.split()[0]) for ref in refs if ref.endswith(" blob")]

    def settle(self, name):
        """A stopped deletion is given back whole by a reclaim, which then judges it as it would any checkout."""
        # Held right after the checkout is given back, so what was restored can be looked at before it is judged.
        held = """
def held(*args): raise scope["Hold"]("settling")
scope["reclaim_hold"] = held
"""
        self.assertIn("settling", self.killed_reclaim(None, held, "--verbose").stdout)
        [path] = (self.wt_root / ".notes-task-retired").glob(f"*/{name}")
        self.assertEqual(self.git(path, "ls-files", "--deleted"), "")
        return path.resolve()

    @deletes
    def test_reclaim_restores_an_interrupted_checkout_then_frees_it_afresh(self):
        staged = self.interrupt_reclaim("cut")
        admin = self.git(staged, "rev-parse", "--absolute-git-dir")
        Path(admin, "COMMIT_EDITMSG").write_text("drafted after the interruption\n")
        self.settle("cut")
        self.assertIn("reclaim 1 of 1", self.tool("reclaim").stdout)
        self.assertFalse(staged.parent.exists())
        self.assertNotIn(".reclaim", self.registered())
        self.assertIn("docs/cut", self.branches())
        [evidence] = (self.notes / "tmp" / "cut").glob("*/tmp/shot.txt")
        self.assertEqual(evidence.read_text(), "evidence")
        self.assertIn("drafted after the interruption", self.pinned_drafts("cut"))

    # Ignored files go first, so dying after the first delete leaves one of the two.
    DIE_AFTER_ANY_DELETE = DIE_AFTER_FIRST_DELETE.replace(' and file.parent.name != "tmp"', "")

    def interrupt_between_evidence(self, name, prepare):
        path = self.retire(name)
        prepare(path)
        result = self.killed_reclaim(path, self.DIE_AFTER_ANY_DELETE)
        self.assertEqual(result.returncode, 9, result.stderr)
        return self.staged(name)

    @deletes
    def test_a_reclaim_after_a_stop_archives_the_surviving_evidence_again(self):
        staged = self.interrupt_between_evidence("again", lambda p: (p / "tmp" / "other.txt").write_text("other"))
        [survivor] = (staged / "tmp").iterdir()
        content = survivor.read_text()
        shutil.rmtree(self.notes / "tmp" / "again")
        self.settle("again")
        self.assertIn("reclaim 1 of 1", self.tool("reclaim").stdout)
        [copy] = (self.notes / "tmp" / "again").glob(f"*/tmp/{survivor.name}")
        self.assertEqual(copy.read_text(), content)

    @deletes
    def test_a_reclaim_after_a_stop_keeps_a_file_that_is_no_longer_ignored(self):
        exclude = self.notes / ".git" / "info" / "exclude"
        exclude.write_text("*.raw\n")
        path = self.retire("unignored")
        (path / "capture.raw").write_text("only copy")
        die = 'scope["delete_checkout"] = lambda *args: os._exit(9)'
        self.assertEqual(self.killed_reclaim(path, die).returncode, 9)
        shutil.rmtree(self.notes / "tmp" / "unignored")
        exclude.write_text("")
        self.assertIn("has uncommitted changes", self.tool("reclaim", "--verbose").stdout)
        [retired] = (self.wt_root / ".notes-task-retired").glob("*/unignored")
        self.assertEqual((retired / "capture.raw").read_text(), "only copy")

    DIE_HOLDING_A_SET_ASIDE_FILE = """
rename = scope["rename_no_replace"]
def die_renamed(source, target):
    rename(source, target)
    if source.parent.name != "tmp":
        os._exit(9)
scope["rename_no_replace"] = die_renamed
"""

    def set_aside(self, name):
        holding = self.staged(name).parent.glob(".removing-*")
        return [file for folder in holding for file in folder.rglob("*") if not file.is_dir()]

    @deletes
    def test_a_reclaim_stopped_between_rename_and_removal_is_recoverable(self):
        for command in ("reclaim", "open"):
            with self.subTest(command):
                name = f"renamed-{command}"
                path = self.retire(name)
                self.assertEqual(self.killed_reclaim(path, self.DIE_HOLDING_A_SET_ASIDE_FILE).returncode, 9)
                self.assertTrue(self.set_aside(name))
                if command == "reclaim":
                    self.settle(name)
                    self.assertIn(f"reclaim {name} (docs/{name}", self.tool("reclaim").stdout)
                    self.assertNotIn(name, self.registered().replace(f"branch refs/heads/docs/{name}", ""))
                else:
                    opened = Path(self.tool("open", name).stdout.strip())
                    self.assertEqual(self.git(opened, "status", "--porcelain"), "")

    DIE_AFTER_THE_POINTER = AFTER_UNLINK + """
def die_after(file):
    if file.name == ".git":
        os._exit(9)
after_unlink(die_after)
"""

    def posing(self, platform, *argv):
        """Run the real tool as it behaves on `platform`."""
        driver = f"""
import runpy, sys
tool = runpy.run_path({str(TOOL)!r}, run_name="driver")
sys.platform = {platform!r}
sys.argv = {["notes-task", *argv]!r}
sys.exit(tool["main"]())
"""
        env = {**self.env, "NOTES_REPO": str(self.notes), "NOTES_TASK_ENABLE_PRUNE": "1"}
        return subprocess.run([sys.executable, "-c", driver], env=env, text=True, capture_output=True)

    @deletes
    def test_a_reclaim_stopped_after_the_pointer_keeps_what_git_holds_now(self):
        for command in ("reclaim", "open"):
            with self.subTest(command):
                name = f"pointerless-{command}"
                path = self.retire(name)
                admin = Path(self.git(path, "rev-parse", "--absolute-git-dir"))
                self.assertEqual(self.killed_reclaim(path, self.DIE_AFTER_THE_POINTER).returncode, 9)
                (admin / "MERGE_HEAD").write_text(self.git(self.notes, "rev-parse", "HEAD") + "\n")
                if command == "reclaim":
                    retired = self.settle(name)
                    self.assertIn("operation in progress", self.tool("reclaim", "--verbose").stdout)
                    self.assertEqual((retired / f"{name}.md").read_text(), "report\n")
                    (admin / "MERGE_HEAD").unlink()
                    (admin / "COMMIT_EDITMSG").write_text("drafted after the pointer went\n")
                    self.tool("reclaim")
                    self.assertIn("drafted after the pointer went", self.pinned_drafts(name))
                else:
                    opened = Path(self.tool("open", name).stdout.strip())
                    self.assertEqual((opened / f"{name}.md").read_text(), "report\n")
                    self.assertTrue((admin / "MERGE_HEAD").exists())
                self.assertNotIn(".reclaim", self.registered())
        with self.subTest("folder gone too"):
            path = self.retire("pointerless-gone")
            admin = Path(self.git(path, "rev-parse", "--absolute-git-dir"))
            self.assertEqual(self.killed_reclaim(path, self.DIE_AFTER_THE_POINTER).returncode, 9)
            self.staged("pointerless-gone").rmdir()
            (admin / "MERGE_HEAD").write_text(self.git(self.notes, "rev-parse", "HEAD") + "\n")
            self.assertIn("its folder is gone", self.tool("reclaim", "--verbose").stdout)
            self.assertIn(".reclaim", self.registered())
            # Opening is restoring: it needs no cleanup opt-in and keeps what Git holds.
            opened = Path(self.tool("open", "pointerless-gone", enable_prune=False).stdout.strip())
            self.assertEqual((opened / "pointerless-gone.md").read_text(), "report\n")
            self.assertTrue((admin / "MERGE_HEAD").exists())

    @deletes
    def test_where_nothing_may_be_deleted_open_restores_an_interrupted_checkout(self):
        for folder in ("left", "gone"):
            with self.subTest(folder):
                name = f"carried-{folder}"
                path = self.retire(name)
                self.assertEqual(self.killed_reclaim(path, self.DIE_AFTER_THE_POINTER).returncode, 9)
                if folder == "gone":
                    self.staged(name).rmdir()
                result = self.posing("freebsd", "open", name)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((Path(result.stdout.strip()) / f"{name}.md").read_text(), "report\n")

    # The writer acts once the file has been compared, just before it takes its temporary name.
    SAVE_OVER = """
rename = scope["rename_no_replace"]
def late_save(source, target):
    if source.name == SAVED:
        new = source.with_name(".swap")
        new.write_text("saved over it")
        os.replace(new, source)
    rename(source, target)
scope["rename_no_replace"] = late_save
"""

    @deletes
    def test_reclaim_keeps_a_file_saved_over_one_it_is_removing(self):
        for kind in ("file", "link"):
            with self.subTest(kind):
                name, saved = f"replaced-{kind}", "shot.txt" if kind == "file" else "link"
                path = self.retire(name)
                if kind == "link":
                    (path / "tmp" / "link").symlink_to("shot.txt")
                result = self.killed_reclaim(path, f"SAVED = {saved!r}" + self.SAVE_OVER)
                self.assertIn("a file was replaced during deletion", result.stdout + result.stderr)
                kept = self.staged(name) / "tmp" / saved
                self.assertEqual(kept.read_text(), "saved over it")
                self.assertFalse(kept.is_symlink())

    @deletes
    def test_reclaim_never_sets_a_file_aside_over_another(self):
        path = self.retire("taken")
        planted = """
rename = scope["rename_no_replace"]
def occupied(source, target):
    if source.name == "shot.txt":
        target.write_text("planted")
    rename(source, target)
scope["rename_no_replace"] = occupied
"""
        self.assertIn("something already has the name", self.killed_reclaim(path, planted, "--verbose").stdout)
        self.assertEqual((self.staged("taken") / "tmp" / "shot.txt").read_text(), "evidence")
        self.assertIn("cannot be put back", self.tool("reclaim", "--verbose").stdout)
        self.assertIn("cannot be put back", self.tool("open", "taken", ok=False).stderr)
        self.assertEqual([file.read_text() for file in self.set_aside("taken")], ["planted"])

    @deletes
    def test_a_file_saved_over_one_set_aside_just_before_a_stop_is_returned(self):
        path = self.retire("swapped")
        die = 'SAVED = "shot.txt"' + self.SAVE_OVER + """
def die_after(source, target):
    late_save(source, target)
    if source.name == SAVED:
        os._exit(9)
scope["rename_no_replace"] = die_after
"""
        self.assertEqual(self.killed_reclaim(path, die).returncode, 9)
        self.assertEqual([file.read_text() for file in self.set_aside("swapped")], ["saved over it"])
        opened = Path(self.tool("open", "swapped").stdout.strip())
        self.assertEqual((opened / "tmp" / "shot.txt").read_text(), "saved over it")

    # A file lands once the pointer is gone, so the last folder cannot be removed.
    ARRIVE_AFTER_THE_POINTER = AFTER_UNLINK + """
def arrive(file):
    if file.name == ".git":
        (next(file.parent.parent.glob(NAME)) / "late.md").write_text("only copy")
        STOP
after_unlink(arrive)
"""

    @deletes
    def test_a_file_arriving_after_the_pointer_went_leaves_a_checkout_open_can_restore(self):
        for name, stop in (("arrival", "pass"), ("arrival-stopped", "os._exit(9)")):
            with self.subTest(name):
                path = self.retire(name)
                self.killed_reclaim(path, f"NAME = {name!r}" + self.ARRIVE_AFTER_THE_POINTER.replace("STOP", stop))
                self.assertEqual((self.staged(name) / ".git").exists(), stop == "pass")
                opened = Path(self.tool("open", name).stdout.strip())
                self.assertEqual((opened / f"{name}.md").read_text(), "report\n")
                self.assertEqual((opened / "late.md").read_text(), "only copy")

    @deletes
    def test_reclaim_keeps_a_folder_tagged_after_it_was_checked(self):
        path = self.retire("tagged-late")
        tagging = TAG + """
write = scope["write_manifest"]
def tagged(path, tip, signature):
    write(path, tip, signature)
    tag(path / "tmp")
scope["write_manifest"] = tagged
"""
        self.assertIn("has extended attributes", self.killed_reclaim(path, tagging, "--verbose").stdout)
        self.assertEqual(tag_of(self.staged("tagged-late") / "tmp"), b"only copy")

    def mounted(self, source, target, *argv):
        """Run the real tool with `source` bind-mounted over `target`, in a namespace of its own."""
        namespace = ["unshare", "--user", "--map-root-user", "--mount"]
        if not shutil.which("unshare") or subprocess.run([*namespace, "true"], capture_output=True).returncode:
            self.skipTest("needs an unprivileged mount namespace")
        env = {**self.env, "NOTES_REPO": str(self.notes), "NOTES_TASK_ENABLE_PRUNE": "1"}
        script = 'mount --bind "$1" "$2" && shift 2 && exec "$@"'
        return subprocess.run([*namespace, "sh", "-c", script, "sh", str(source), str(target),
                               sys.executable, str(TOOL), *argv], env=env, text=True, capture_output=True)

    def another_folder(self):
        foreign = self.root / "foreign"
        foreign.mkdir(exist_ok=True)
        (foreign / "theirs.txt").write_text("another folder's file")
        for item in (foreign / "theirs.txt", foreign):  # old enough that only the mount keeps the checkout
            os.utime(item, (time.time() - 8 * 86400,) * 2)
        return foreign

    @linux_only
    def test_reclaim_keeps_a_checkout_with_something_mounted_inside(self):
        path = self.retire("mounted")
        (path / "tmp" / "inside").mkdir()
        foreign = self.another_folder()
        result = self.mounted(foreign, path / "tmp" / "inside", "reclaim", "--verbose")
        self.assertIn("something is mounted in or above it", result.stdout, result.stderr)
        self.assertEqual((foreign / "theirs.txt").read_text(), "another folder's file")
        self.assertTrue((path / "mounted.md").exists())

    @linux_only
    def test_an_interrupted_checkout_with_something_mounted_inside_is_left_as_it_is(self):
        staged = self.interrupt_reclaim("cut-mounted", lambda p: (p / "tmp" / "inside").mkdir())
        foreign = self.another_folder()
        missing = self.git(staged, "ls-files", "--deleted")
        for command in (("reclaim", "--verbose"), ("open", "cut-mounted")):
            with self.subTest(command[0]):
                result = self.mounted(foreign, staged / "tmp" / "inside", *command)
                self.assertIn("something is mounted in or above it", result.stdout + result.stderr)
                self.assertEqual(self.git(staged, "ls-files", "--deleted"), missing)
        self.assertEqual((foreign / "theirs.txt").read_text(), "another folder's file")

    @linux_only
    def test_reclaim_copies_evidence_again_when_the_archive_is_the_checkout_mounted_over(self):
        path = self.retire("aliased")
        [archived] = (self.notes / "tmp" / "aliased").glob("*/tmp")
        (archived / "shot.txt").unlink()
        result = self.mounted(path / "tmp", archived, "reclaim")
        self.assertIn("reclaim 1 of 1", result.stdout, result.stderr)
        copies = [file.read_text() for file in (self.notes / "tmp" / "aliased").glob("*/tmp/shot.txt")]
        self.assertEqual(copies, ["evidence"])

    @linux_only
    def test_reclaim_keeps_a_checkout_when_the_staging_folder_is_a_mount(self):
        path = self.retire("staging-mounted")
        staging = self.wt_root / ".notes-task-retired" / ".reclaim"
        staging.mkdir()
        foreign = self.another_folder()
        result = self.mounted(foreign, staging, "reclaim", "--verbose")
        self.assertIn("something is mounted in or above it", result.stdout, result.stderr)
        self.assertTrue((path / "staging-mounted.md").exists())
        self.assertEqual(sorted(file.name for file in foreign.iterdir()), ["theirs.txt"])

    @linux_only
    def test_a_half_move_is_not_repaired_through_a_mount(self):
        path = self.retire("halfmoved-mounted")
        (path / "tmp" / "inside").mkdir()
        staged = self.wt_root / ".notes-task-retired" / ".reclaim" / path.parent.name / path.name
        staged.parent.mkdir(parents=True)
        path.rename(staged)
        for end in (staged / "tmp" / "inside", path.parent):  # the new place, then the one it left
            with self.subTest(str(end.relative_to(self.wt_root))):
                result = self.mounted(self.another_folder(), end, "reclaim", "--verbose")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(str(path), self.registered())  # Git still names the old path: nothing was repaired

    @deletes
    def test_a_half_move_of_a_claimed_checkout_is_not_repaired(self):
        for reason, claim in (
                ("live task", lambda name, path: self.tasks.write_text(
                    json.dumps({"tasks": [{"id": name, "status": "waiting"}]}))),
                ("lock", lambda name, path: self.git(self.notes, "worktree", "lock", str(path)))):
            with self.subTest(reason):
                name = f"halfmoved-{reason.replace(' ', '-')}"
                path = self.retire(name)
                claim(name, path)
                staged = self.wt_root / ".notes-task-retired" / ".reclaim" / path.parent.name / path.name
                staged.parent.mkdir(parents=True)
                path.rename(staged)
                self.tool("reclaim")
                if reason == "lock":  # opening a task is not owning it, but a lock still stops the move
                    self.tool("open", name, ok=False)
                self.assertIn(f"worktree {path}\n", self.registered())  # Git still names the old path
                self.assertTrue(staged.exists())

    @linux_only
    def test_an_archive_entry_that_is_another_file_of_the_checkout_is_not_a_copy(self):
        path = self.retire("whole-tree", evidence="report\n")  # the same bytes as the tracked report
        [archived] = (self.notes / "tmp" / "whole-tree").glob("*/tmp/shot.txt")
        result = self.mounted(path / "whole-tree.md", archived, "reclaim")
        self.assertIn("reclaim 1 of 1", result.stdout, result.stderr)
        copies = (self.notes / "tmp" / "whole-tree").glob("*/tmp/shot.txt")
        self.assertEqual([file.read_text() for file in copies], ["report\n", "report\n"])

    def folder_gone(self, path):
        """A staged checkout whose folder a deletion removed. Built by hand so it runs on every platform:
        only Linux and macOS delete, but any machine may carry its result."""
        module = self.load_module()
        module.NOTES, module.ROOT = self.notes, self.wt_root
        staged = self.wt_root / ".notes-task-retired" / ".reclaim" / path.parent.name / path.name
        staged.parent.mkdir(parents=True)
        self.git(self.notes, "worktree", "move", str(path), str(staged))
        module.write_manifest(staged, self.git(staged, "rev-parse", "HEAD"), module.stat_signature(staged))
        shutil.rmtree(staged)
        return staged

    def test_open_rebuilds_a_checkout_whose_folder_a_deletion_removed(self):
        self.folder_gone(self.retire("folder-gone"))
        opened = Path(self.tool("open", "folder-gone", enable_prune=False).stdout.strip())
        self.assertEqual((opened / "folder-gone.md").read_text(), "report\n")
        self.assertEqual(self.git(opened, "status", "--porcelain"), "")

    @deletes
    def test_reclaim_keeps_a_checkout_whose_git_state_changed_during_deletion(self):
        path = self.retire("draft-late")
        admin = Path(self.git(path, "rev-parse", "--absolute-git-dir"))
        late = f"""
unlink = scope["unlink_unchanged"]
def late_merge(*args):
    unlink(*args)
    pathlib.Path({str(admin / "MERGE_HEAD")!r}).write_text("0" * 40 + "\\n")
scope["unlink_unchanged"] = late_merge
"""
        self.assertIn("operation in progress", self.killed_reclaim(path, late, "--verbose").stdout)
        self.assertIn(".reclaim", self.registered())

    def retired_by_hand(self, name):
        """An unpublished checkout moved into recovery, as retirement leaves one."""
        path = self.open_and_commit(name)
        saved = self.wt_root / ".notes-task-retired" / f"slot-{name}" / name
        saved.parent.mkdir(parents=True)
        self.git(self.notes, "worktree", "move", str(path), str(saved))
        return saved.resolve()

    def test_open_adds_a_worktree_when_the_retired_folder_is_missing(self):
        saved = self.retired_by_hand("retired-gone")
        tip = self.git(saved, "rev-parse", "HEAD")
        shutil.rmtree(saved)
        result = self.tool("open", "retired-gone")
        opened = Path(result.stdout.strip())
        self.assertEqual(opened, (self.wt_root / "retired-gone").resolve())
        self.assertIn("(1 commit not on origin/main)", result.stderr)
        self.assertEqual(self.git(opened, "branch", "--show-current"), "docs/retired-gone")
        self.assertEqual(self.git(opened, "rev-parse", "HEAD"), tip)
        self.assertEqual((opened / "retired-gone.md").read_text(), "report\n")
        self.assertNotIn(".notes-task-retired", self.registered())

    def test_open_keeps_the_tip_of_a_published_branch_whose_retired_folder_is_missing(self):
        path = self.retire("retired-published-gone")
        tip = self.git(path, "rev-parse", "HEAD")
        shutil.rmtree(path)
        self.git(self.notes, "commit", "--quiet", "--allow-empty", "-m", "later work")
        self.git(self.notes, "push", "--quiet")
        opened = Path(self.tool("open", "retired-published-gone", enable_prune=False).stdout.strip())
        self.assertEqual(self.git(opened, "rev-parse", "HEAD"), tip)

    def test_open_preserves_the_registration_of_a_missing_retired_folder_it_cannot_drop(self):
        def staged_change(saved):
            (saved / "staged.md").write_text("only in the index")
            self.git(saved, "add", "staged.md")

        def locked(saved):
            self.git(self.notes, "worktree", "lock", str(saved))

        def rebase_state(saved):
            (Path(self.git(saved, "rev-parse", "--absolute-git-dir")) / "MERGE_HEAD").write_text(
                self.git(saved, "rev-parse", "HEAD") + "\n")

        def folder_in_staging(saved):
            (self.wt_root / ".notes-task-retired" / ".reclaim" / saved.parent.name / saved.name).mkdir(parents=True)

        for prepare, message in ((staged_change, "has uncommitted changes"), (locked, "it is locked"),
                                 (rebase_state, "operation in progress"), (folder_in_staging, "may still be at")):
            with self.subTest(prepare.__name__):
                name = prepare.__name__.replace("_", "-")
                saved = self.retired_by_hand(name)
                prepare(saved)
                saved.rename(self.root / f"away-{name}")
                result = self.tool("open", name, ok=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertIn(f"worktree {saved}\n", self.registered())
                self.assertFalse((self.wt_root / name).exists())
                shutil.rmtree(saved.parent)

    def test_open_never_replaces_a_folder_that_arrived_while_it_made_one(self):
        path = self.retire("arrival-folder")
        self.folder_gone(path)
        arrive = """
rename = scope["rename_no_replace"]
def arrive(source, target):
    os.mkdir(target)
    os.chmod(target, 0o705)
    rename(source, target)
scope["rename_no_replace"] = arrive
"""
        result = self.killed_reclaim(None, arrive, "arrival-folder", command="open")
        self.assertNotEqual(result.returncode, 0)
        [arrived] = (self.wt_root / ".notes-task-retired" / ".reclaim").glob("*/arrival-folder")
        self.assertEqual(stat.S_IMODE(arrived.stat().st_mode), 0o705)

    @deletes
    def test_reclaim_leaves_an_interrupted_checkout_someone_holds_as_it_is(self):
        path = self.retire("claimed")
        self.assertEqual(self.killed_reclaim(path, self.DIE_HOLDING_A_SET_ASIDE_FILE).returncode, 9)
        staged, waiting = self.staged("claimed"), self.set_aside("claimed")
        for reason, claim in (
                ("owned by a live task",
                 lambda: self.tasks.write_text(json.dumps({"tasks": [{"id": "claimed", "status": "waiting"}]}))),
                ("worktree is locked", lambda: self.git(self.notes, "worktree", "lock", str(staged)))):
            with self.subTest(reason):
                claim()
                self.assertIn(reason, self.tool("reclaim", "--verbose").stdout)
                self.assertEqual(self.set_aside("claimed"), waiting)

    @linux_only
    def test_an_interrupted_checkout_someone_holds_or_cannot_return_to_is_left_as_it_is(self):
        staged = self.interrupt_reclaim("held-cut")
        returned = self.wt_root / ".notes-task-retired" / staged.parent.name
        missing, registered = self.git(staged, "ls-files", "--deleted"), self.registered()
        self.git(self.notes, "worktree", "lock", str(staged))
        self.assertIn("worktree is locked", self.tool("reclaim", "--verbose").stdout)
        self.tool("open", "held-cut", ok=False)
        self.git(self.notes, "worktree", "unlock", str(staged))
        self.panes.write_text(f"{returned / staged.name}\n")  # a pane at the place it would return to
        self.assertIn("a tmux pane is inside it", self.tool("reclaim", "--verbose").stdout)
        self.panes.write_text("")
        result = self.mounted(self.another_folder(), returned, "reclaim", "--verbose")
        self.assertIn("something is mounted in or above it", result.stdout, result.stderr)
        self.assertEqual((self.git(staged, "ls-files", "--deleted"), self.registered()), (missing, registered))

    NAMESPACE = """
import ctypes
def mount(source, target):
    assert ctypes.CDLL(None, use_errno=True).mount(os.fsencode(source), os.fsencode(target), None, 4096, None) == 0
"""

    @linux_only
    def test_reclaim_removes_nothing_when_a_mount_appears_after_the_move_into_staging(self):
        if not shutil.which("unshare") or subprocess.run(["unshare", "--user", "--mount", "true"],
                                                          capture_output=True).returncode:
            self.skipTest("needs an unprivileged mount namespace")
        foreign = self.another_folder()
        for name, then, onto in (
                ("over-staging", "", "destination.parent"),
                ("same-files", "", "destination.parent"),  # the staging folder bound onto itself shows the same files
                ("over-retired", "if '.reclaim' in path.parts: raise Hold('forced')", "source.parent")):
            with self.subTest(name):
                path = self.retire(f"mount-{name}")
                shown = "destination.parent" if name == "same-files" else repr(str(foreign))
                late_mount = self.NAMESPACE + f"""
Hold = scope["Hold"]
move, unused = scope["move_within_recovery"], scope["require_unused"]
def mount_after(source, destination):
    move(source, destination)
    # Only this case's checkout: reclaim also handles what the earlier cases left staged.
    if destination.parent.parent.name == ".reclaim" and destination.name == "mount-{name}":
        mount({shown}, {onto})
def forced(path):
    {then or "pass"}
    return unused(path)
scope["move_within_recovery"], scope["require_unused"] = mount_after, forced
"""
                result = self.killed_reclaim(path, late_mount, "--verbose",
                                             launcher=("unshare", "--user", "--map-root-user", "--mount"))
                self.assertIn("something is mounted in or above it", result.stdout, result.stderr)
                self.assertTrue((self.staged(f"mount-{name}") / f"mount-{name}.md").exists())
                self.assertEqual(sorted(file.name for file in foreign.iterdir()), ["theirs.txt"])
                self.assertEqual(list(self.staged(f"mount-{name}").parent.glob("*.verified")), [])  # nothing was written

    @deletes
    def test_reclaim_leaves_a_holding_folder_it_did_not_record(self):
        staged = self.interrupt_reclaim("neighbor")
        foreign = staged.parent / ".removing-someone-elses"
        foreign.mkdir()
        (foreign / "theirs.txt").write_text("not this checkout's")
        self.settle("neighbor")
        self.assertIn("reclaim 1 of 1", self.tool("reclaim").stdout)
        self.assertEqual((foreign / "theirs.txt").read_text(), "not this checkout's")
        self.assertFalse(staged.exists())

    @deletes
    def test_a_stop_while_the_pointer_is_being_given_back_leaves_it_whole_or_absent(self):
        for command in ("reclaim", "open"):
            with self.subTest(command):
                name = f"repointing-{command}"
                path = self.retire(name)
                self.assertEqual(self.killed_reclaim(path, self.DIE_AFTER_THE_POINTER).returncode, 9)
                die = "os.fsync = lambda descriptor: os._exit(9)"  # the first write a retry makes is the pointer
                self.assertEqual(self.killed_reclaim(None, die).returncode, 9)
                if command == "reclaim":
                    self.settle(name)
                    self.assertIn(f"reclaim {name} (docs/{name}", self.tool("reclaim").stdout)
                else:
                    opened = Path(self.tool("open", name).stdout.strip())
                    self.assertEqual((opened / f"{name}.md").read_text(), "report\n")

    @deletes
    def test_reclaim_keeps_a_file_tagged_by_name_after_it_was_compared(self):
        path = self.retire("tagged-file-late")
        tagging = TAG + """
rename = scope["rename_no_replace"]
def tagged(source, target):
    if source.name == "shot.txt":
        tag(source)
    rename(source, target)
scope["rename_no_replace"] = tagged
"""
        self.assertIn("has extended attributes", self.killed_reclaim(path, tagging, "--verbose").stdout)
        kept = self.staged("tagged-file-late") / "tmp" / "shot.txt"
        self.assertEqual(tag_of(kept), b"only copy")

    @deletes
    def test_reclaim_keeps_a_checkout_holding_a_pipe(self):
        path = self.retire("piped")
        os.mkfifo(path / "tmp" / "pipe")
        self.assertIn("has a FIFO", self.tool("reclaim", "--verbose").stdout)
        self.assertTrue(stat.S_ISFIFO((path / "tmp" / "pipe").lstat().st_mode))

    @deletes
    def test_reclaim_keeps_every_checkout_holding_a_socket(self):
        bound, listening = self.retire("bound-socket"), self.retire("listening-socket")
        self.bind(bound / "tmp" / "s.sock", held=True)  # bound, never listening, still open: it refuses connections
        self.bind(listening / "tmp" / "s.sock", listen=True)
        out = self.tool("reclaim", "--verbose").stdout
        for name in ("bound-socket", "listening-socket"):
            self.assertIn(f"keep retired {name}: has a socket", out)
        self.assertTrue((bound / "tmp" / "s.sock").is_socket() and (listening / "tmp" / "s.sock").is_socket())

    # Intent: a finished checkout must not stay for good because of a socket nobody has, a link to its own old
    # path, or a test's throwaway repository; anything that might still be someone's stays, with its reason.
    @deletes
    @linux_only
    def test_reclaim_frees_a_checkout_whose_sockets_are_dead(self):
        path = self.retire("dead-sockets")
        for kind, name in ((socket.SOCK_STREAM, "stream"), (socket.SOCK_DGRAM, "datagram"),
                           (socket.SOCK_SEQPACKET, "packets")):
            self.bind(path / "tmp" / name, kind)
        self.assertIn("would reclaim 1 of 1", self.tool("reclaim", "--dry-run").stdout)
        self.assertIn("reclaim 1 of 1", self.tool("reclaim", "--verbose").stdout)
        self.assertFalse(path.exists())

    @deletes
    @linux_only
    def test_reclaim_keeps_a_socket_something_holds_and_frees_it_once_that_ends(self):
        for name, kind, how in (("bound-stream", socket.SOCK_STREAM, {"held": True}),
                                ("listening", socket.SOCK_STREAM, {"listen": True}),
                                ("bound-datagram", socket.SOCK_DGRAM, {"held": True}),
                                ("bound-packets", socket.SOCK_SEQPACKET, {"held": True})):
            with self.subTest(name):
                path = self.retire(name)
                self.bind(path / "tmp" / "dead.sock")
                server = socket.socket(socket.AF_UNIX, kind)
                self.addCleanup(server.close)
                previous = os.getcwd()
                try:
                    os.chdir(path / "tmp")
                    server.bind("live.sock")
                finally:
                    os.chdir(previous)
                if "listen" in how:
                    server.listen()
                for _ in range(2):
                    self.assertIn(f"keep retired {name}: has a socket", self.tool("reclaim", "--verbose").stdout)
                    self.assertTrue((path / "tmp" / "live.sock").is_socket())
                # Nothing about the file changes when its holder goes, so the hold must not be a remembered one.
                server.close()
                self.assertIn("reclaim 1 of 1", self.tool("reclaim", "--verbose").stdout)
                self.assertFalse(path.exists())

    @deletes
    @linux_only
    def test_reclaim_keeps_a_socket_it_cannot_ask_the_kernel_about(self):
        path = self.retire("unknowable")
        self.bind(path / "tmp" / "dead.sock")
        for broken in ("def broken(beside):\n    raise OSError('no sock_diag')\nscope['bound_socket_inodes'] = broken",
                       "scope['bound_socket_inodes'] = lambda beside: None"):
            self.assertIn("keep retired unknowable: has a socket", self.killed_reclaim(None, broken, "--verbose").stdout)
            self.assertTrue((path / "tmp" / "dead.sock").is_socket())
            (Path(self.env["XDG_STATE_HOME"]) / "notes-task" / "reclaim-state.json").unlink(missing_ok=True)

    @linux_only
    def test_the_kernels_socket_list_is_proven_on_the_checkouts_filesystem(self):
        from unittest.mock import patch

        module = self.load_module()
        recovery = self.root / "recovery"
        checkout = recovery / "slot" / "name"
        (checkout / "tmp").mkdir(parents=True)
        self.bind(checkout / "tmp" / "dead.sock")
        asked, ask = [], module.bound_socket_inodes

        def watched(beside):
            asked.append(beside)
            return ask(beside)

        with patch.object(module, "bound_socket_inodes", side_effect=watched):
            module.require_dead_sockets(str(checkout), ["tmp/dead.sock"])
        self.assertEqual(asked, [str(recovery)])
        self.assertEqual(os.listdir(recovery), ["slot"], "the probe is gone")
        # A filesystem that shows other inode numbers than the kernel reports, as overlayfs can.
        lstat = os.lstat

        def renumbered(file, *args, **kwargs):
            info = lstat(file, *args, **kwargs)
            if not str(file).endswith("/probe"):
                return info
            fields = list(info)
            fields[1] ^= 0xFFFFFFFF
            return os.stat_result(fields)

        with patch.object(module.os, "lstat", side_effect=renumbered):
            with self.assertRaisesRegex(OSError, "does not report"):
                module.bound_socket_inodes(str(recovery))
        with patch.object(module.tempfile, "TemporaryDirectory", side_effect=OSError("read-only")):
            with self.assertRaisesRegex(module.Hold, "has a socket"):
                module.require_dead_sockets(str(checkout), ["tmp/dead.sock"])

    def test_a_socket_is_a_lasting_hold_where_the_kernel_cannot_be_asked(self):
        from unittest.mock import patch

        module = self.load_module()
        checkout = self.root / "checkout"
        checkout.mkdir()
        self.bind(checkout / "s")
        with patch.object(module.sys, "platform", "darwin"):
            with self.assertRaisesRegex(module.Hold, "has a socket") as caught:
                module.require_dead_sockets(str(checkout), ["s"])
        self.assertEqual(caught.exception.witness[0], "s")

    @deletes
    def test_reclaim_frees_a_checkout_whose_ignored_links_stay_in_its_own_root(self):
        path = self.retire("own-links")
        old = self.wt_root.resolve() / "own-links"
        tmp = path / "tmp"
        (tmp / "deep").mkdir()
        outside = self.wt_root.resolve().parent / "bystander.txt"
        outside.write_text("not this checkout's")
        links = {"file": str(old / "tmp" / "shot.txt"), "dangling": str(old / "tmp" / "gone" / "fixture"),
                 "folder": str(old / "tmp" / "deep"), "root": str(old),
                 "chained": str(old / "tmp" / "relative" / "file"), "relative": "deep/..",
                 "dotted": str(old / "tmp" / "deep" / ".." / "shot.txt")}
        for name, text in links.items():
            (tmp / name).symlink_to(text)
        self.assertIn("reclaim 1 of 1", self.tool("reclaim", "--verbose").stdout)
        self.assertFalse(path.exists())
        # Globbed by folder: before 3.12, glob drops a literal name whose link leads nowhere.
        [copy] = [c / "file" for c in (self.notes / "tmp" / "own-links").glob("*/tmp") if (c / "file").is_symlink()]
        self.assertEqual({name: os.readlink(copy.parent / name) for name in links}, links)
        self.assertEqual(outside.read_text(), "not this checkout's")

    @deletes
    def test_reclaim_keeps_ignored_links_that_lead_out_of_the_checkout(self):
        root = self.wt_root.resolve()
        elsewhere = root.parent / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "only.txt").write_text("someone else's")
        cases = {
            "other-root": lambda old: {"l": str(root / "another-task" / "file")},
            "prefix-root": lambda old: {"l": f"{old}-more/file"},
            "bare-root": lambda old: {"l": f"{root}/"},
            "climbs": lambda old: {"l": f"{old}/tmp/../../another-task"},
            "through-absolute": lambda old: {"out": str(elsewhere), "l": f"{old}/tmp/out/only.txt"},
            "through-relative": lambda old: {"up": "../..", "l": f"{old}/tmp/up/file"},
            "through-root-link": lambda old: {"out": str(root / "another-task"), "l": f"{old}/tmp/out"},
            "loops": lambda old: {"a": "b", "b": "a", "l": f"{old}/tmp/a"},
        }
        for name, links in cases.items():
            with self.subTest(name):
                path = self.retire(name)
                made = links(root / name)
                for link, text in made.items():
                    (path / "tmp" / link).symlink_to(text)
                out = self.tool("reclaim", "--verbose").stdout
                self.assertIn(f"keep retired {name}: an ignored link points into the worktree root", out)
                self.assertEqual({link: os.readlink(path / "tmp" / link) for link in made}, made)
                for link in made:
                    (path / "tmp" / link).unlink()
                self.assertIn("reclaim 1 of 1", self.tool("reclaim", "--verbose").stdout)
        self.assertEqual((elsewhere / "only.txt").read_text(), "someone else's")

    @deletes
    def test_reclaim_keeps_a_link_to_its_old_path_while_something_is_there_again(self):
        path = self.retire("reopened")
        old = self.wt_root.resolve() / "reopened"
        (path / "tmp" / "l").symlink_to(old / "tmp" / "shot.txt")
        old.mkdir()
        (old / "occupant").write_text("new work")
        for _ in range(2):
            self.assertIn("keep retired reopened: an ignored link points into the worktree root",
                          self.tool("reclaim", "--verbose").stdout)
            self.assertTrue((path / "tmp" / "l").is_symlink())
        shutil.rmtree(old)
        self.assertIn("reclaim 1 of 1", self.tool("reclaim", "--verbose").stdout)

    def fixture_repository(self, folder, email="t@t", by_variables=False):
        """A clean two-branch repository as a test leaves it, committed by `email`."""
        folder.mkdir(parents=True)
        who = ["-c", "user.name=t", "-c", f"user.email={email}"]
        self.git(folder, "init", "--quiet")
        (folder / "app.py").write_text("print('demo')\n")
        (folder / "run").write_text("#!/bin/sh\n")
        (folder / "run").chmod(0o755)
        (folder / "alias").symlink_to("app.py")
        self.git(folder, "add", "-A")
        def commit(*args):
            if by_variables:
                self.git_as(folder, email, "commit", "--quiet", *args)
            else:
                self.git(folder, *who, "commit", "--quiet", *args)

        commit("-m", "init")
        self.git(folder, "checkout", "--quiet", "-b", "feature/fix")
        (folder / "app.py").write_text("print('fixed')\n")
        commit("-am", "unpushed")
        self.git(folder, "remote", "add", "origin", str(folder.parent / "origin.git"))
        return folder

    @deletes
    def test_reclaim_frees_a_checkout_holding_clean_fixture_repositories(self):
        path = self.retire("fixtures")
        marked = self.fixture_repository(path / "tmp" / "run1" / "demo-app")
        (marked / ".git" / "vendor-ref-updated").touch()  # the empty marker some Git builds leave at each commit
        self.fixture_repository(path / "tmp" / "run2" / "demo-app", email="someone@example.invalid")
        self.assertIn("would reclaim 1 of 1", self.tool("reclaim", "--dry-run", "--verbose").stdout)
        self.assertIn("reclaim 1 of 1", self.tool("reclaim", "--verbose").stdout)
        self.assertFalse(path.exists())
        [copy] = (self.notes / "tmp" / "fixtures").glob("*/tmp/run1/demo-app/.git/HEAD")
        self.assertEqual(copy.read_text(), "ref: refs/heads/feature/fix\n")

    @deletes
    def test_reclaim_frees_a_checkout_holding_a_clean_clone_of_published_notes(self):
        path = self.retire("cloned")
        clone = path / "tmp" / "clone"
        self.git(path, "clone", "--quiet", "--no-local", "--single-branch", "--branch", "main",
                 str(self.remote), str(clone))
        self.assertIn("reclaim 1 of 1", self.tool("reclaim", "--verbose").stdout)
        self.assertFalse(path.exists())

    # Retention: what a finished task leaves behind goes on proof.

    def finished(self, name, **over):
        return {"id": name, "status": "finished", "condition": "succeeded", "disposition": "terminal",
                "executions": [{"status": "finished"}], **over}

    def listed(self):
        """Put this machine past its first, listing-only, run."""
        state = self.root / "state" / "notes-task"
        state.mkdir(parents=True, exist_ok=True)
        (state / "retention-listed").write_text("yes\n")

    def publish_record(self, rel, text):
        self.git(self.operator_notes, "pull", "--quiet", "--rebase")
        (self.operator_notes / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.operator_notes / rel).write_text(text)
        self.git(self.operator_notes, "add", "--all")
        self.git(self.operator_notes, "commit", "--quiet", "-m", "record")
        self.git(self.operator_notes, "push", "--quiet")
        self.git(self.notes, "pull", "--quiet", "--rebase")

    def retention_setup(self, tasks, keep="eval-slots\n", reports=(), live=True):
        """Publish a keep list and reports, record `tasks`, and unless `live` is off skip the listing-only run."""
        if live:
            self.listed()
        self.tasks.write_text(json.dumps({"tasks": tasks}))
        self.git(self.operator_notes, "pull", "--quiet", "--rebase")
        files = {f"dated/2026/12/dispatches/h/{name}/report.md": f"report of {name}\n" for name in reports}
        if keep is not None:
            files["agents/retention-keep.txt"] = keep
        for rel, text in files.items():
            target = self.operator_notes / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        self.git(self.operator_notes, "add", "--all")
        self.git(self.operator_notes, "commit", "--quiet", "--allow-empty", "-m", "records")
        self.git(self.operator_notes, "push", "--quiet")
        self.git(self.notes, "pull", "--quiet", "--rebase")

    def leftovers_of(self, name, base=None):
        folder = (base or self.notes) / "tmp" / name
        (folder / "run").mkdir(parents=True)
        (folder / "run" / "rows.jsonl").write_text("row\n")
        return folder.resolve()

    def git_as(self, repo, email, *args):
        """`git` as `email`, named for the part before the @: said by variables, not settings."""
        who = {f"GIT_{role}_{key}": value for role in ("AUTHOR", "COMMITTER")
               for key, value in (("NAME", email.split("@")[0]), ("EMAIL", email))}
        return subprocess.run(["git", "-C", str(repo), *args], env={**self.env, **who},
                              check=True, text=True, capture_output=True).stdout.strip()

    def work_repository(self, folder, email="a@person.dev"):
        """A clean repository with one commit that nothing else holds."""
        folder.mkdir(parents=True)
        self.git(folder, "init", "--quiet")
        (folder / "app.py").write_text("work\n")
        self.git(folder, "add", "-A")
        self.git_as(folder, email, "commit", "--quiet", "-m", "work")
        return folder

    def expire(self, *flags):
        """The run that lists a folder and the next, which removes it."""
        return "".join(self.tool("prune", "--verbose", *flags).stdout for _ in range(2))

    def lock_held(self, name):
        with open(self.root / "state" / "notes-task" / name, "a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(handle, fcntl.LOCK_UN)
            return False

    def due_for_removal(self, name="due"):
        """A finished task's folder that one `expire` run has listed."""
        self.retention_setup([self.finished(name)], reports=[name])
        folder = self.leftovers_of(name)
        self.assertIn("1 listed to go next run", self.tool("expire").stdout)
        self.assertTrue(folder.exists())
        return folder

    @deletes
    def test_prune_without_expiry_leaves_it_to_expire(self):
        folder = self.due_for_removal()
        self.assertNotIn("expired", self.tool("prune", "--no-expire").stdout)
        self.assertTrue(folder.exists())
        self.assertIn("expired 1 folders", self.tool("expire").stdout)
        self.assertFalse(folder.exists())

    @deletes
    def test_expiry_looks_without_retirement_lock_and_removes_only_with_it(self):
        self.retention_setup([self.finished("due")], reports=["due"])
        folder = self.leftovers_of("due")
        self.env["NOTES_TASK_FETCH_WAIT"] = "0"  # how long a removal waits for retirement.lock
        state = self.root / "state" / "notes-task"
        with open(state / "retirement.lock", "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            self.assertIn("1 listed to go next run", self.tool("expire").stdout)
            blocked = self.tool("expire")
            self.assertIn("expiry stopped, the rest wait", blocked.stderr)
            self.assertIn("expired 0 folders", blocked.stdout)
            self.assertTrue(folder.exists())
        self.assertIn("expired 1 folders", self.tool("expire").stdout)
        self.assertFalse(folder.exists())

    @deletes
    def test_expiry_holds_retirement_lock_while_it_removes(self):
        folder = self.due_for_removal()
        seen = self.root / "held"
        result = self.killed_reclaim(folder, f"""
import fcntl
def held(name):
    with open({str(self.root / "state" / "notes-task")!r} + "/" + name, "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return name
    return "free " + name
def watched(real, stage):
    def run(*args, **kwargs):
        with open({str(seen)!r}, "a") as log:
            log.write(stage + " " + held("retirement.lock") + " " + held("expire.lock") + "\\n")
        return real(*args, **kwargs)
    return run
scope["judge_tree"] = watched(scope["judge_tree"], "judge")
scope["remove_units"] = watched(scope["remove_units"], "remove")
""", command="expire")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(seen.read_text().splitlines(), [
            "judge free retirement.lock expire.lock",
            "judge retirement.lock expire.lock",
            "remove retirement.lock expire.lock"])
        self.assertFalse(folder.exists())

    @deletes
    def test_expiry_judges_again_what_changed_before_it_took_the_lock(self):
        folder = self.due_for_removal()
        result = self.killed_reclaim(folder, f"""
real = scope["removal_lock"]
def late():
    (scope["Path"]({str(folder)!r}) / "late.txt").write_text("late")
    return real()
scope["removal_lock"] = late
""", command="expire")
        self.assertIn("expired 0 folders", result.stdout, result.stderr)
        self.assertEqual((folder / "late.txt").read_text(), "late")

    @deletes
    def test_expiry_reads_the_task_again_under_the_lock(self):
        folder = self.due_for_removal()
        result = self.killed_reclaim(folder, f"""
real = scope["removal_lock"]
def reopened():
    scope["Path"]({str(self.tasks)!r}).write_text(
        '{{"tasks": [{{"id": "due", "status": "active", "executions": [{{"status": "active"}}]}}]}}')
    return real()
scope["removal_lock"] = reopened
""", command="expire")
        self.assertIn("expired 0 folders", result.stdout, result.stderr)
        self.assertTrue((folder / "run" / "rows.jsonl").exists())

    @deletes
    def test_expiry_keeps_a_retired_checkout_opened_before_it_took_the_lock(self):
        path = self.retired_with_work("taken", ["taken"])
        tmp = path / "tmp"
        self.tool("expire")
        back = self.wt_root / "taken"
        result = self.killed_reclaim(tmp, f"""
real = scope["expire_locked"]
def opened(tree, *args):
    if str(tree) == {str(tmp)!r}:
        scope["subprocess"].run(["git", "-C", {str(self.notes)!r}, "worktree", "move",
                                 {str(path)!r}, {str(back)!r}], check=True)
    return real(tree, *args)
scope["expire_locked"] = opened
""", command="expire")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"keep {tmp}: it changed while it was being looked at", result.stdout)
        self.assertTrue((back / "tmp" / "shot.txt").exists(), result.stdout)

    def test_a_second_expiry_leaves_the_first_alone(self):
        self.retention_setup([self.finished("due")], reports=["due"])
        folder = self.leftovers_of("due")
        state = self.root / "state" / "notes-task"
        with open(state / "expire.lock", "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            self.assertIn("another expiry is running", self.tool("expire").stdout)
        self.assertTrue(folder.exists())
        self.assertFalse((state / "expiry-state.json").exists())

    @deletes
    def test_expiry_removes_nothing_when_a_clone_cannot_be_fetched(self):
        folder = self.due_for_removal()
        self.git(self.notes, "remote", "set-url", "origin", str(self.root / "gone.git"))
        result = self.tool("expire", ok=False)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("nothing expired", result.stderr)
        self.assertTrue(folder.exists())

    def test_expiry_is_off_when_pruning_is(self):
        self.env["NOTES_TASK_ENABLE_PRUNE"] = "0"
        self.assertIn("expiry off", self.tool("expire").stdout)

    @deletes
    def test_expiry_removes_a_finished_reported_tasks_folders_in_both_clones(self):
        self.retention_setup([self.finished("done-a")], reports=["done-a"])
        agent = self.leftovers_of("done-a")
        primary = self.leftovers_of("done-a", self.operator_notes)
        self.env["NOTES_REPO"] = str(self.operator_notes)

        def prune(*flags):
            return subprocess.run(["python3", str(TOOL), "prune", "--verbose", *flags], env=self.env, text=True,
                                  capture_output=True, check=True).stdout

        dry = prune("--dry-run")
        self.assertIn(f"would expire {agent}", dry)
        self.assertIn(f"would expire {primary}", dry)
        self.assertTrue(agent.exists() and primary.exists())
        first = prune()
        self.assertIn("expired 0 folders", first)
        self.assertIn("2 listed to go next run", first)
        self.assertTrue(agent.exists() and primary.exists())
        out = prune()
        self.assertIn("expired 2 folders", out)
        self.assertFalse(agent.exists() or primary.exists())
        log = (self.root / "state" / "notes-task" / "retention.log").read_text()
        self.assertIn(f"expire {agent}", log)
        self.assertIn("task done-a", log)
        self.assertIn("report dated/2026/12/dispatches/h/done-a/report.md", log)

    @deletes
    def test_expiry_keeps_what_is_not_proven_and_lists_it_once(self):
        live = {"id": "live", "status": "active", "executions": [{"status": "active"}]}
        tasks = [live, self.finished("running", executions=[{"status": "active"}]),
                 self.finished("failed", status="failed", condition="failed"),
                 self.finished("undelivered", condition="none"),
                 {"id": "unbegun", "status": "created", "disposition": "terminal"},
                 self.finished("noreport"), self.finished("listed"), self.finished("onlycopy"),
                 self.finished("unpublished"), self.finished("paned")]
        names = [task["id"] for task in tasks] + ["nobody"]
        self.retention_setup(tasks, keep="# held\nlisted    eval harness\n",
                             reports=[n for n in names if n not in ("noreport", "onlycopy")])
        report = self.operator_notes / "dated/2026/12/dispatches/h/onlycopy/report.md"
        report.parent.mkdir(parents=True)
        report.write_text("run.jsonl here is the only copy.\n")
        self.git(self.operator_notes, "add", "--all")
        self.git(self.operator_notes, "commit", "--quiet", "-m", "report")
        self.git(self.operator_notes, "push", "--quiet")
        self.git(self.notes, "pull", "--quiet", "--rebase")
        self.git(self.notes, "branch", "docs/unpublished")
        self.git(self.notes, "worktree", "add", "--quiet", str(self.root / "elsewhere"), "docs/unpublished")
        self.git(self.root / "elsewhere", "commit", "--quiet", "--allow-empty", "-m", "local only")
        (self.root / "elsewhere" / "x").write_text("x")
        self.git(self.root / "elsewhere", "add", "x")
        self.git(self.root / "elsewhere", "commit", "--quiet", "-m", "local only")
        folders = [self.leftovers_of(name) for name in names]
        (self.notes / "tmp" / "loose.log").write_text("x")
        self.panes.write_text(str(self.wt_root / "paned") + "\n")
        out = self.expire()
        self.assertIn("expired 0 folders", out)
        self.assertEqual([folder for folder in folders if not folder.exists()], [])
        for reason in ("has not ended", "did not finish", "no report", "keep list", "only copy", "not on origin/main",
                       "tmux pane", "no akagent task", "loose file"):
            self.assertIn(reason, out)
        again = self.tool("prune").stdout
        self.assertNotIn("keep " + str(folders[0]), again)
        self.assertIn("kept (", again)

    @deletes
    def test_expiry_removes_nothing_without_a_keep_list(self):
        self.retention_setup([self.finished("done-a")], keep=None, reports=["done-a"])
        folder = self.leftovers_of("done-a")
        self.assertIn("nothing expired: the keep list", self.tool("prune").stderr)
        self.assertTrue(folder.exists())

    @deletes
    def test_expiry_keeps_a_folder_a_process_is_in_and_one_with_a_fifo(self):
        self.retention_setup([self.finished("busy"), self.finished("piped")], reports=["busy", "piped"])
        busy, piped = self.leftovers_of("busy"), self.leftovers_of("piped")
        os.mkfifo(piped / "pipe")
        with open(busy / "run" / "rows.jsonl"):
            out = self.expire()
        self.assertIn("expired 0 folders", out)
        self.assertTrue(busy.exists() and piped.exists())

    @deletes
    def test_expiry_follows_no_link(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "precious").write_text("keep me")
        self.retention_setup([self.finished("linked"), self.finished("alias")], reports=["linked", "alias"])
        folder = self.leftovers_of("linked")
        (folder / "dir-link").symlink_to(outside)
        (folder / "file-link").symlink_to(outside / "precious")
        alias = self.notes / "tmp" / "alias"
        alias.symlink_to(outside)
        self.assertIn("expired 1 folders", self.expire())
        self.assertFalse(folder.exists())
        self.assertEqual((outside / "precious").read_text(), "keep me")
        self.assertTrue(alias.is_symlink())

    @deletes
    def test_expiry_keeps_only_the_repositories_that_may_hold_work(self):
        self.retention_setup([self.finished("trials")], reports=["trials"])
        folder = self.leftovers_of("trials")
        outside = self.work_repository(self.root / "outside-repo")
        work = self.work_repository(folder / "work")
        dirty = self.work_repository(folder / "dirty", email="t@t")
        (dirty / "app.py").write_text("changed\n")
        untracked = self.work_repository(folder / "untracked", email="t@t")
        (untracked / "new").write_text("new\n")
        stashed = self.work_repository(folder / "stashed", email="t@t")
        (stashed / "app.py").write_text("stash me\n")
        self.git_as(stashed, "t@t", "stash", "--quiet")
        out_worktree = self.work_repository(folder / "lends", email="t@t")
        self.git(out_worktree, "worktree", "add", "--quiet", "--detach", str(self.root / "lent"))
        self.git(outside, "worktree", "add", "--quiet", "--detach", str(folder / "borrowed"))
        (folder / "borrowed" / "app.py").write_text("uncommitted\n")
        dirty_tree = self.work_repository(folder / "parent", email="t@t")
        self.git(dirty_tree, "worktree", "add", "--quiet", "--detach", str(folder / "parent-wt"))
        (folder / "parent-wt" / "app.py").write_text("uncommitted\n")
        bare = folder / "bare.git"
        self.git(self.root, "clone", "--quiet", "--bare", str(work), str(bare))
        # Settings or Git folder contents the tool does not know: Git is not run on such a repository.
        configured = self.work_repository(folder / "configured", email="t@t")
        self.git(configured, "config", "core.autocrlf", "false")
        submodules = self.work_repository(folder / "submodules", email="t@t")
        (submodules / ".git" / "modules" / "lib").mkdir(parents=True)
        (submodules / ".git" / "modules" / "lib" / "HEAD").write_text("ref: refs/heads/main\n")
        kept = [work, dirty, untracked, stashed, out_worktree, folder / "borrowed", dirty_tree, folder / "parent-wt",
                bare, configured, submodules]
        fixture = self.fixture_repository(folder / "fixtures" / "app", by_variables=True)
        self.git(fixture, "worktree", "add", "--quiet", str(folder / "fixtures" / "wt"), "main" if "main" in
                 self.git(fixture, "branch", "--format=%(refname:short)").split() else "master")
        published = folder / "clone"
        self.git(self.root, "clone", "--quiet", str(self.remote), str(published))
        out = self.expire()
        self.assertEqual([path for path in kept if not path.exists()], [], out)
        self.assertFalse((folder / "fixtures" / "app").exists(), out)
        self.assertFalse((folder / "fixtures" / "wt").exists(), out)
        self.assertFalse(published.exists(), out)
        self.assertFalse((folder / "run").exists(), out)
        self.assertIn("keeps ", out)
        self.assertEqual((self.root / "lent" / "app.py").read_text(), "work\n")

    URL = "https://github.com/someone/thing.git"

    def network_clone(self, folder, source):
        """A clone that recorded `URL` as where it came from, without a network."""
        self.git(self.root, "clone", "--quiet", "--no-local", str(source), str(folder))
        self.git(folder, "remote", "set-url", "origin", self.URL)
        for log in (folder / ".git" / "logs").rglob("*"):
            if log.is_file():
                log.write_text(log.read_text().replace(f"clone: from {source}", f"clone: from {self.URL}"))
        return folder

    def commit_work(self, repo):
        (repo / "mine").write_text("work\n")
        self.git(repo, "add", "-A")
        self.git_as(repo, "a@person.dev", "commit", "--quiet", "-m", "mine")

    @deletes
    def test_expiry_takes_only_what_the_cloned_remote_holds(self):
        self.retention_setup([self.finished("clones")], reports=["clones"])
        folder = self.leftovers_of("clones")
        source = self.work_repository(self.root / "upstream")
        pushed = self.network_clone(folder / "pushed", source)
        self.assertIn(f"clone: from {self.URL}", (pushed / ".git" / "logs" / "HEAD").read_text())
        ahead = self.network_clone(folder / "ahead", source)
        self.commit_work(ahead)
        forged = self.network_clone(folder / "forged", source)
        self.commit_work(forged)
        self.git(forged, "update-ref", "refs/remotes/origin/main", "HEAD")
        repointed = folder / "repointed"
        self.git(self.root, "clone", "--quiet", str(source), str(repointed))
        self.git(repointed, "remote", "set-url", "origin", self.URL)
        mixed = self.work_repository(folder / "mixed", email="t@t")
        self.commit_work(mixed)
        tagged = self.network_clone(folder / "tagged", source)
        self.git_as(tagged, "a@person.dev", "tag", "-a", "-m", "note", "local")
        out = self.expire()
        self.assertFalse(pushed.exists(), out)
        self.assertEqual([repo.name for repo in (ahead, forged, repointed, mixed, tagged) if not repo.exists()], [], out)

    @deletes
    def test_expiry_keeps_a_git_directory_whose_working_folder_is_elsewhere(self):
        self.retention_setup([self.finished("split")], reports=["split"])
        folder = self.leftovers_of("split")
        (folder / "work").mkdir()
        self.git(self.root, "init", "--quiet", f"--separate-git-dir={folder / 'store'}", str(folder / "work"))
        (folder / "work" / "app.py").write_text("work\n")
        self.git(folder / "work", "add", "-A")
        self.git_as(folder / "work", "t@t", "commit", "--quiet", "-m", "init")
        (folder / "work" / "app.py").write_text("uncommitted\n")
        self.expire()
        self.assertTrue((folder / "store" / "HEAD").exists())
        self.assertEqual(self.git(folder / "work", "status", "--porcelain"), "M app.py")

    @deletes
    def test_expiry_keeps_submodule_data_and_a_worktree_recorded_elsewhere(self):
        self.retention_setup([self.finished("subs")], reports=["subs"])
        folder = self.leftovers_of("subs")
        removed = self.work_repository(folder / "removed-sub", email="t@t")
        self.git(removed, "worktree", "add", "--quiet", "--detach", str(folder / "gone"))
        (removed / ".git" / "worktrees" / "gone" / "modules" / "lib").mkdir(parents=True)
        shutil.rmtree(folder / "gone")
        moved = self.work_repository(folder / "lent-away", email="t@t")
        self.git(moved, "worktree", "add", "--quiet", "--detach", str(self.root / "lent-and-moved"))
        os.rename(self.root / "lent-and-moved", self.root / "moved-further")
        self.expire()
        self.assertTrue(removed.exists() and moved.exists())

    @deletes
    def test_expiry_takes_only_a_report_and_heeds_only_copy_wording(self):
        names = ["briefed", "sole", "local", "named", "plain", "wrapped", "dotted", "elsewhere", "headed"]
        self.retention_setup([self.finished(name) for name in names],
                             reports=["sole", "local", "named", "plain", "wrapped", "dotted", "elsewhere", "headed"])
        self.publish_record("dated/2026/12/dispatches/h/wrapped/report.md", "Those logs are local\nonly.\n")
        self.publish_record("dated/2026/12/dispatches/h/dotted/report.md", "The only results.tar.gz\ncopy.\n")
        self.publish_record("dated/2026/12/dispatches/h/elsewhere/report.md", "The rows exist nowhere else.\n")
        self.publish_record("dated/2026/12/headed.md",
                            "## tmp/headed\n### Rows\n```sh\n~~~\n# list\n```\n```one``` span\n\nThey are only in the gitignored tmp/ folder.\n")
        self.publish_record("dated/2026/12/dispatches/h/briefed/record.md", "The rows are the only copy.\n")
        self.publish_record("dated/2026/12/dispatches/h/briefed/report.md", "done\n")
        for leaf in ("dispatch.md", "prompt-draft.md", "cleanup-report.md", "cost-report.md"):
            self.publish_record(f"dated/2026/12/dispatches/h/briefed/{leaf}", "asked for work\n")
        self.publish_record("dated/2026/12/dispatches/h/sole/report.md", "That run.jsonl is the sole copy.\n")
        self.publish_record("dated/2026/12/dispatches/h/local/report.md", "Kept as the only local copy.\n")
        self.publish_record("dated/2026/12/other.md", "tmp/named holds the only remaining copy of the rows.\n")
        folders = {name: self.leftovers_of(name) for name in names}
        self.expire()
        self.assertEqual(sorted(name for name, folder in folders.items() if folder.exists()),
                         ["briefed", "dotted", "elsewhere", "headed", "local", "named", "sole", "wrapped"])

    @deletes
    def test_a_folder_goes_only_after_an_earlier_run_listed_it(self):
        self.retention_setup([self.finished("first"), self.finished("held")], reports=["first", "held"], live=False)
        folder, held = self.leftovers_of("first"), self.leftovers_of("held")
        marker = self.root / "state" / "notes-task" / "retention-listed"
        with open(held / "run" / "rows.jsonl"):
            out = self.tool("prune").stdout
        self.assertIn(f"would expire {folder}", out)
        self.assertTrue(folder.exists() and marker.is_file())
        out = self.tool("prune").stdout
        self.assertIn(f"expire {folder}", out)
        self.assertFalse(folder.exists())
        self.assertIn(f"would expire {held}", out)
        self.assertTrue(held.exists(), "it could not be judged the first time, so this is its first listing")
        self.tool("prune")
        self.assertFalse(held.exists())

    @deletes
    def test_what_changed_since_its_listing_is_listed_again(self):
        self.retention_setup([self.finished("again")], reports=["again"])
        folder = self.leftovers_of("again")
        self.tool("prune")
        (folder / "new.jsonl").write_text("new\n")
        self.assertIn(f"would expire {folder}", self.tool("prune").stdout)
        self.assertTrue((folder / "new.jsonl").exists())
        self.tool("prune")
        self.assertFalse(folder.exists())
        folder = self.leftovers_of("again")
        self.assertIn(f"would expire {folder}", self.tool("prune").stdout)
        self.assertTrue(folder.exists())

    @deletes
    def test_expiry_stays_listing_only_when_the_record_cannot_be_written(self):
        self.retention_setup([self.finished("first")], reports=["first"], live=False)
        folder = self.leftovers_of("first")
        (self.root / "state" / "notes-task" / "expiry-state.json").mkdir(parents=True)
        for _ in range(3):
            self.assertIn(f"would expire {folder}", self.tool("prune").stdout)
        self.assertTrue(folder.exists())
        self.assertFalse((self.root / "state" / "notes-task" / "retention-listed").exists())

    @deletes
    def test_expiry_dry_run_changes_nothing(self):
        self.retention_setup([self.finished("still")], reports=["still"])
        folder = self.leftovers_of("still")

        def snapshot():
            return sorted((str(path.relative_to(self.root)), path.lstat().st_mtime_ns)
                          for base in (self.notes / "tmp", self.root / "state") for path in base.rglob("*"))

        self.tool("prune", "--dry-run")
        before = snapshot()
        self.assertIn(f"would expire {folder}", self.tool("prune", "--dry-run").stdout)
        self.assertEqual(snapshot(), before)

    @deletes
    def test_expiry_puts_back_what_changed_and_finishes_what_it_had_verified(self):
        self.retention_setup([self.finished("moving")], reports=["moving"])
        folder = self.leftovers_of("moving")
        self.tool("prune")
        self.killed_reclaim(folder, """
real = scope["rename_no_replace"]
def write_late(source, target):
    real(source, target)
    if ".notes-task-expiring" in str(target):
        (scope["Path"](target) / "late.txt").write_text("late")
scope["rename_no_replace"] = write_late
""", command="prune")
        self.assertEqual((folder / "late.txt").read_text(), "late")
        self.assertTrue((folder / "run" / "rows.jsonl").exists())
        self.tool("prune")  # what changed is listed again first
        result = self.killed_reclaim(folder, """
def stop(path):
    raise SystemExit(9)
scope["remove_tree"] = stop
""", command="prune")
        staging = self.notes / "tmp" / ".notes-task-expiring"
        self.assertEqual([path.name.endswith(".verified") for path in staging.iterdir()], [True], result.stderr)
        self.tool("prune")
        self.assertEqual(list(staging.iterdir()), [])

    @deletes
    def test_a_keep_list_line_that_is_not_a_name_expires_nothing(self):
        self.retention_setup([self.finished("kept")], reports=["kept"])
        folder = self.leftovers_of("kept")
        for line in ("tmp/kept", "- kept", "`kept`", "kept-*", "1. kept", "1.  kept", "other kept"):
            self.publish_record("agents/retention-keep.txt", f"{line}\n")
            self.assertIn("not a folder name", self.tool("prune").stderr, line)
        self.assertTrue(folder.exists())

    @deletes
    def test_a_keep_list_that_cannot_be_read_expires_nothing(self):
        self.retention_setup([self.finished("kept")], reports=["kept"])
        folder = self.leftovers_of("kept")
        blob = self.git(self.notes, "rev-parse", "origin/main:agents/retention-keep.txt")
        stored = Path(self.git(self.notes, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        (stored / "objects" / blob[:2] / blob[2:]).unlink()
        self.assertIn("cannot be read", self.tool("prune").stderr)
        self.assertTrue(folder.exists())

    def only_copies(self, *names):
        """Make each task's report say its folder holds the only copy."""
        for name in names:
            self.publish_record(f"dated/2026/12/dispatches/h/{name}/report.md", "Its run.jsonl is the only copy.\n")

    @deletes
    def test_a_release_line_lifts_only_the_only_copy_wording_of_that_name(self):
        names = ["freed", "freed-2", "recorded", "held", "listed", "noreport", "running", "worked"]
        tasks = [self.finished(name) for name in names if name != "running"]
        tasks.append(self.finished("running", executions=[{"status": "active"}]))
        self.retention_setup(tasks, reports=[name for name in names if name != "noreport"])
        self.only_copies("freed", "freed-2", "listed", "running", "worked")
        self.publish_record("dated/2026/12/other.md",
                            "tmp/recorded, tmp/noreport and tmp/held each hold the only copy of the rows.\n")
        folders = {name: self.leftovers_of(name) for name in names}
        work = self.work_repository(folders["worked"] / "app")
        self.expire()
        self.assertEqual([name for name, folder in folders.items() if not folder.exists()], [])
        self.publish_record("agents/retention-keep.txt", "listed  still wanted\n" + "".join(
            f"release {name} rows are on main\n" for name in names if name not in ("freed-2", "held")))
        out = self.expire()
        self.assertEqual(sorted(name for name, folder in folders.items() if folder.exists()),
                         ["freed-2", "held", "listed", "noreport", "running", "worked"], out)
        self.assertTrue((work / "app.py").exists())
        self.assertFalse((folders["worked"] / "run").exists())
        self.assertIn("only-copy wording released: rows are on main", out)
        for reason in ("keep list", "no report", "has not ended", "speaks of an only copy", "may hold work"):
            self.assertIn(reason, out)

    @deletes
    def test_a_release_line_that_cannot_be_read_releases_nothing(self):
        self.retention_setup([self.finished("freed")], reports=["freed"])
        self.only_copies("freed")
        folder = self.leftovers_of("freed")
        for keep in ("release freed\n", "release freed/x why\n", "release fre* why\n",
                     "release freed why\nrelease held\n", "release freed why\nsome other thing\n",
                     "release freed # not yet\n", "# note\u2028release freed why\n", "# note\frelease freed why\n",
                     "# note\rrelease freed why\n"):
            self.publish_record("agents/retention-keep.txt", keep)
            self.assertIn("nothing expired", self.tool("prune").stderr, keep)
        (self.operator_notes / "agents/retention-keep.txt").write_bytes(b"release freed why \xff\n")
        self.git_as(self.operator_notes, "t@t", "commit", "--quiet", "-am", "bytes")
        self.git(self.operator_notes, "push", "--quiet")
        self.git(self.notes, "pull", "--quiet", "--rebase")
        self.assertIn("is not text", self.tool("prune").stderr)
        # Two spaces make it the older form, a folder called `release` and a comment: it releases nothing.
        self.publish_record("agents/retention-keep.txt", "release  freed why\n")
        self.assertIn("speaks of an only copy", self.expire())
        self.assertTrue(folder.exists())

    @deletes
    def test_a_release_counts_only_when_every_clones_list_has_it(self):
        self.retention_setup([self.finished("freed")], reports=["freed"])
        self.only_copies("freed")
        folder = self.leftovers_of("freed")
        behind = self.root / "behind"
        self.git(self.root, "clone", "--quiet", str(self.remote), str(behind))
        self.env["NOTES_REPO"] = str(behind)
        self.publish_record("agents/retention-keep.txt", "release freed rows are on main\n")

        def prune():
            return subprocess.run(["python3", str(TOOL), "prune", "--verbose"], env=self.env, text=True,
                                  capture_output=True, check=True).stdout

        # `behind` has not fetched the release.
        self.git(behind, "remote", "set-url", "origin", str(self.root / "old.git"))
        self.git(self.root, "clone", "--quiet", "--bare", str(behind), str(self.root / "old.git"))
        prune(), prune()
        self.assertTrue(folder.exists())
        # Nor does one clone's release count while another has no list at all.
        self.git(behind, "rm", "--quiet", "agents/retention-keep.txt")
        self.git_as(behind, "t@t", "commit", "--quiet", "-m", "no list")
        self.git(behind, "push", "--quiet", "origin", "HEAD:main")
        self.git(behind, "fetch", "--quiet")
        prune(), prune()
        self.assertTrue(folder.exists())
        self.git(behind, "remote", "set-url", "origin", str(self.remote))
        self.git(behind, "fetch", "--quiet")
        prune(), prune()
        self.assertFalse(folder.exists())

    def retired_with_work(self, name, reports):
        path = self.retire(name)
        self.retention_setup([self.finished(name)], reports=reports)
        return path

    @deletes
    def test_retired_checkout_of_a_finished_task_goes_with_its_passing_repositories(self):
        path = self.retired_with_work("trial-done", ["trial-done"])
        app = self.work_repository(path / "tmp" / "app", email="t@t")
        self.git(app, "worktree", "add", "--quiet", "--detach", str(path / "tmp" / "wt"))
        # as the harness left it: recorded at the path the checkout had before it was retired
        old = self.wt_root.resolve() / "trial-done" / "tmp"
        (path / "tmp" / "wt" / ".git").write_text(f"gitdir: {old}/app/.git/worktrees/wt\n")
        (app / ".git" / "worktrees" / "wt" / "gitdir").write_text(f"{old}/wt/.git\n")
        out = self.expire()
        out += self.tool("prune").stdout  # reclaim runs before expiry, so the next run frees the checkout
        self.assertIn(f"expire {path / 'tmp'}", out)
        self.assertIn("reclaim 1 of 1", out)
        self.assertFalse(path.exists(), out)

    @deletes
    def test_retired_checkout_with_work_keeps_that_repository_alone(self):
        path = self.retired_with_work("trial-work", ["trial-work"])
        work = self.work_repository(path / "tmp" / "work")
        out = self.expire()
        self.assertTrue((work / "app.py").exists(), out)
        self.assertFalse((path / "tmp" / "shot.txt").exists(), out)
        self.assertIn("reclaim 0 of 1", out)

    @deletes
    def test_retired_checkout_without_a_report_keeps_its_files(self):
        path = self.retire("quiet-src")
        self.retention_setup([self.finished("quiet-src")])
        # the record `retire` committed is named for the task, which makes it a report: take it away
        self.git(self.operator_notes, "rm", "--quiet", "quiet-src.md")
        self.git(self.operator_notes, "commit", "--quiet", "-m", "drop the record")
        self.git(self.operator_notes, "push", "--quiet")
        out = self.expire()
        self.assertIn("no report", out)
        self.assertNotIn("expire " + str(path / "tmp"), out)

    @deletes
    def test_retired_checkout_of_a_failed_task_stays_over_the_cap(self):
        path = self.retire("broke")
        self.retention_setup([self.finished("broke", status="failed", condition="failed")], reports=["broke"])
        (path / "tmp" / "big.bin").write_bytes(b"x" * 4096)
        self.env["NOTES_TASK_ARCHIVE_MAX_BYTES"] = "2048"
        out = self.tool("prune", "--verbose", ok=False).stdout
        self.assertTrue((path / "tmp" / "big.bin").exists(), out)

    @deletes
    def test_retirement_of_a_finished_task_is_not_stopped_by_the_archive_cap(self):
        path = self.open_and_commit("heavy")
        self.env["NOTES_TASK_ENABLE_PRUNE"] = "0"
        self.tool("publish", "heavy")
        del self.env["NOTES_TASK_ENABLE_PRUNE"]
        (path / "tmp").mkdir()
        (path / "tmp" / "big.bin").write_bytes(b"x" * 4096)
        self.retention_setup([self.finished("heavy")], reports=["heavy"])
        self.env["NOTES_TASK_ARCHIVE_MAX_BYTES"] = "2048"
        # the listing run leaves it, and reclaim cannot archive that much
        self.assertIn("1 listed to go next run", self.tool("prune", ok=False).stdout)
        self.assertIn("expired 1 folders", self.tool("prune", ok=False).stdout)
        out = self.tool("prune").stdout  # reclaim runs before expiry, so this run frees the checkout
        self.assertFalse(path.exists(), out)
        self.assertEqual(list((self.wt_root / ".notes-task-retired").glob("*/heavy")), [], out)
        self.assertFalse((self.notes / "tmp" / "heavy").exists(), out)

    def nested_work(self):
        """Ways a repository under tmp/ may hold work: {name: what to do to a clean fixture repository}."""
        def someone(repo, *args):
            self.git(repo, "-c", "user.name=a", "-c", "user.email=a@person.dev", *args)

        def commit_as_someone(repo):
            (repo / "app.py").write_text("real work\n")
            someone(repo, "commit", "--quiet", "-am", "unpushed work")

        def authored_by_someone(repo):
            (repo / "app.py").write_text("real work\n")
            self.git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "--quiet", "-am", "unpushed",
                     "--author", "a <a@person.dev>")

        def dropped(repo):
            commit_as_someone(repo)
            self.git(repo, "reset", "--quiet", "--hard", "HEAD~1")

        def stashed(repo):
            (repo / "app.py").write_text("set aside\n")
            self.git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "stash", "--quiet")

        def staged_then_reverted(repo):
            (repo / "app.py").write_text("only in the object store\n")
            self.git(repo, "add", "app.py")
            (repo / "app.py").write_text("print('fixed')\n")
            self.git(repo, "reset", "--quiet")

        def staged(repo):
            (repo / "app.py").write_text("staged\n")
            self.git(repo, "add", "app.py")
            (repo / "app.py").write_text("print('fixed')\n")

        def alternates(repo):
            (repo / ".git" / "objects" / "info" / "alternates").write_text("/nowhere\n")

        def hooked(repo):
            (repo / ".git" / "hooks" / "pre-push").write_text("#!/bin/sh\n# written by hand\n")

        def linked_objects(repo):
            (repo / ".git" / "objects").rename(repo.parent / "objects")
            (repo / ".git" / "objects").symlink_to(repo.parent / "objects")

        def pointer(repo):
            (repo / ".git").rename(repo.parent / "store")
            (repo / ".git").write_text(f"gitdir: {repo.parent / 'store'}\n")

        def unborn(repo):
            shutil.rmtree(repo / ".git")
            self.git(repo, "init", "--quiet")

        return {
            "untracked": lambda r: (r / "notes.txt").write_text("only copy"),
            "ignored-file": lambda r: ((r / ".git" / "info" / "exclude").write_text("*.local\n"),
                                       (r / "x.local").write_text("only copy")),
            "modified": lambda r: (r / "app.py").write_text("only copy"),
            "deleted": lambda r: (r / "app.py").unlink(),
            "mode": lambda r: (r / "run").chmod(0o644),
            "retargeted": lambda r: ((r / "alias").unlink(), (r / "alias").symlink_to("run")),
            "staged": staged, "staged-then-reverted": staged_then_reverted, "stashed": stashed,
            "committed-by-someone": commit_as_someone, "authored-by-someone": authored_by_someone,
            "dropped-commit": dropped,
            "annotated-tag": lambda r: someone(r, "tag", "-a", "v1", "-m", "a message nobody else has"),
            "alternates": alternates, "hook": hooked, "linked-objects": linked_objects, "pointer": pointer,
            "unborn": unborn,
            "worktree-config": lambda r: self.git(r, "config", "core.worktree", str(r)),
            "included-config": lambda r: self.git(r, "config", "include.path", "/nowhere"),
            "rebasing": lambda r: (r / ".git" / "rebase-merge").mkdir(),
            "merging": lambda r: (r / ".git" / "MERGE_MODE").touch(),
            "marker-with-content": lambda r: (r / ".git" / "vendor-ref-updated").write_text("only copy"),
            "inner-repository": lambda r: self.fixture_repository(r / "inner"),
        }

    def keeps_nested_work(self, part, parts=3):
        for name, spoil in list(self.nested_work().items())[part::parts]:
            with self.subTest(name):
                path = self.retire(name)
                repo = self.fixture_repository(path / "tmp" / "box" / "repo")
                spoil(repo)
                before = sorted(os.listdir(repo))
                self.assertIn(f"keep retired {name}: contains a nested repository",
                              self.tool("reclaim", "--verbose").stdout)
                self.assertEqual(sorted(os.listdir(repo)), before)
                shutil.rmtree(path / "tmp" / "box")
                self.assertIn("reclaim 1 of 1", self.tool("reclaim", "--verbose").stdout)

    # Three tests for one list: every case retires and judges a checkout of its own, which is slow where starting
    # a process is, and test/run.py spreads a file's test methods, not their cases, over processes.
    @deletes
    def test_reclaim_keeps_a_nested_repository_that_may_hold_work_1_of_3(self):
        self.keeps_nested_work(0)

    @deletes
    def test_reclaim_keeps_a_nested_repository_that_may_hold_work_2_of_3(self):
        self.keeps_nested_work(1)

    @deletes
    def test_reclaim_keeps_a_nested_repository_that_may_hold_work_3_of_3(self):
        self.keeps_nested_work(2)

    # Review: a real unpushed prototype committed as test@example.com was reclaimed.
    @deletes
    def test_reclaim_keeps_a_prototype_committed_as_a_placeholder_person(self):
        def as_placeholder(repo, *args):
            self.git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.com", *args)

        def commit(repo):
            (repo / "app.py").write_text("a real prototype\n")
            as_placeholder(repo, "commit", "--quiet", "-am", "prototype")

        def second_branch(repo):
            self.git(repo, "checkout", "--quiet", "-b", "prototype")
            commit(repo)
            self.git(repo, "checkout", "--quiet", "feature/fix")

        def detached(repo):
            self.git(repo, "checkout", "--quiet", "--detach")
            commit(repo)

        def dropped_stash(repo):
            (repo / "app.py").write_text("a real prototype\n")
            as_placeholder(repo, "stash", "--quiet")
            self.git(repo, "stash", "drop", "--quiet")

        for name, spoil in {"committed": commit, "second-branch": second_branch, "detached-head": detached,
                            "dropped-stash": dropped_stash}.items():
            with self.subTest(name):
                path = self.retire(name)
                repo = self.fixture_repository(path / "tmp" / "box" / "repo")
                spoil(repo)
                self.assertIn(f"keep retired {name}: contains a nested repository",
                              self.tool("reclaim", "--verbose").stdout)
                self.assertTrue((repo / "app.py").exists())
                shutil.rmtree(path / "tmp" / "box")
                self.assertIn("reclaim 1 of 1", self.tool("reclaim", "--verbose").stdout)

    def test_only_t_at_t_and_invalid_addresses_are_a_tests(self):
        address = self.load_module().FIXTURE_ADDRESS
        for accepted in ("t@t", "someone@example.invalid", "x@invalid"):
            self.assertTrue(address.fullmatch(accepted), accepted)
        for refused in ("test@example.com", "a@example.org", "a@example.net", "a@host.example", "a@host.test",
                        "test@test", "test@t", "t@t.dev", "a@invalid.dev", "a@person.dev", ""):
            self.assertFalse(address.fullmatch(refused), refused)

    @deletes
    def test_reclaim_runs_nothing_a_nested_repositorys_config_names(self):
        path = self.retire("hostile")
        repo = self.fixture_repository(path / "tmp" / "repo")
        ran = self.wt_root.resolve().parent / "ran"
        with (repo / ".git" / "config").open("a") as config:
            config.write(f'[core]\n\tfsmonitor = "touch {ran}; false"\n')
        self.assertIn("keep retired hostile: contains a nested repository", self.tool("reclaim", "--verbose").stdout)
        self.assertFalse(ran.exists())

    @deletes
    def test_reclaim_frees_a_nested_clone_once_its_commits_reach_origin(self):
        path = self.retire("catching-up")
        clone = path / "tmp" / "clone"
        self.git(path, "clone", "--quiet", "--no-local", "--single-branch", "--branch", "main",
                 str(self.remote), str(clone))
        (clone / "later.md").write_text("later\n")
        self.git(clone, "add", "later.md")
        self.git(clone, "-c", "user.name=a", "-c", "user.email=a@person.dev", "commit", "--quiet", "-m", "later")
        for _ in range(2):
            self.assertIn("keep retired catching-up: contains a nested repository",
                          self.tool("reclaim", "--verbose").stdout)
        self.git(clone, "push", "--quiet", "origin", "HEAD:main")
        self.assertIn("reclaim 1 of 1", self.tool("reclaim", "--verbose").stdout)

    @deletes
    def test_reclaim_keeps_a_fixture_repository_outside_tmp(self):
        (self.notes / ".git" / "info" / "exclude").write_text("scratch/\n")
        path = self.retire("misplaced")
        self.fixture_repository(path / "scratch" / "repo")
        self.assertIn("keep retired misplaced: contains a nested repository", self.tool("reclaim", "--verbose").stdout)
        self.assertTrue((path / "scratch" / "repo" / "app.py").exists())

    @deletes
    def test_a_hold_remembered_under_older_rules_is_judged_again(self):
        path = self.retire("remembered")
        (path / "tmp" / "l").symlink_to(self.wt_root.resolve() / "remembered" / "tmp" / "shot.txt")
        info = os.lstat(path / "tmp" / "l")
        state = Path(self.env["XDG_STATE_HOME"]) / "notes-task" / "reclaim-state.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({f"{path.parent.name}/{path.name}": {"hold": {
            "reason": "an ignored link points into the worktree root", "tip": self.git(path, "rev-parse", "HEAD"),
            "folder": path.lstat().st_ino, "entry": "tmp/l",
            "signature": [info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_gid]}}}))
        self.assertIn("reclaim 1 of 1", self.tool("reclaim", "--verbose").stdout)
        self.assertFalse(path.exists())

    @deletes
    def test_reclaim_gives_the_pointer_back_when_it_is_opened_or_replaced_at_the_last_moment(self):
        opened_late = """
import subprocess
OPEN = "import os, sys\\ntry: os.open(sys.argv[1], os.O_WRONLY | os.O_NONBLOCK)\\nexcept BlockingIOError: pass"
def act(source):
    subprocess.run([sys.executable, "-c", OPEN, str(source)], check=True)
"""
        replaced = """
def act(source):
    new = source.with_name(".swap")
    new.write_text("gitdir: elsewhere\\n")
    os.replace(new, source)
"""
        wrap = """
rename = scope["rename_no_replace"]
def late(source, target):
    if source.name == ".git":
        act(source)
    rename(source, target)
scope["rename_no_replace"] = late
"""
        cases = [("pointer-open", opened_late, "a process opened a file", "gitdir: "),
                 ("pointer-saved", replaced, "a file was replaced", "gitdir: elsewhere\n")]  # last: it breaks the pointer
        if not sys.platform.startswith("linux"):  # an open that has ended by removal leaves nothing at stake on macOS
            cases.pop(0)
        for name, act, said, left in cases:
            with self.subTest(name):
                path = self.retire(name)
                self.assertIn(said, self.killed_reclaim(path, act + wrap, "--verbose").stdout)
                self.assertIn(left, (self.staged(name) / ".git").read_text())

    @deletes
    def test_reclaim_does_not_repair_a_half_move_someone_holds(self):
        path = self.retire("halfheld")
        admin = Path(self.git(path, "rev-parse", "--absolute-git-dir"))
        staged = self.wt_root / ".notes-task-retired" / ".reclaim" / path.parent.name / path.name
        staged.parent.mkdir(parents=True)
        path.rename(staged)
        recorded = (admin / "gitdir").read_text()
        for claim, release in (
                (lambda: self.tasks.write_text(json.dumps({"tasks": [{"id": "halfheld", "status": "waiting"}]})),
                 lambda: self.tasks.write_text(json.dumps({"tasks": []}))),
                (lambda: (admin / "locked").write_text(""), lambda: (admin / "locked").unlink())):
            claim()
            self.tool("reclaim", ok=False)
            self.assertEqual((admin / "gitdir").read_text(), recorded)
            release()
        self.tool("open", "another-task")
        self.assertEqual((admin / "gitdir").read_text(), recorded, "opening repairs only what it opens")

    def test_a_stopped_size_measurement_does_not_read_the_rest_of_a_wide_folder(self):
        from unittest.mock import patch

        wide = self.root / "wide"
        wide.mkdir()
        for number in range(50):
            (wide / str(number)).write_text("")
        module = self.load_module()
        scandir, read, checks = os.scandir, [], []

        @contextlib.contextmanager
        def counted(folder):
            with scandir(folder) as entries:
                yield (read.append(entry) or entry for entry in entries)

        with patch.object(module.os, "scandir", counted), \
                patch.object(module, "over_budget", lambda: checks.append(1) or len(checks) > 3):
            self.assertIsNone(module.disk_bytes(wide, bounded=True))
        self.assertEqual(len(read), 4)

    @linux_only
    def test_a_security_label_is_kept_because_policy_decides_what_a_rebuilt_file_gets(self):
        from unittest.mock import patch

        module = self.load_module()
        module.ROOT = self.wt_root
        with patch.object(module.os, "listxattr", lambda *a, **k: ["security.selinux"], create=True):
            self.assertEqual(module.unpreserved_attributes(self.wt_root / "file"), ["security.selinux"])

    @deletes
    def test_reclaim_deletes_only_against_origins_current_main(self):
        path = self.retire("rewound")
        self.git(self.operator_notes, "push", "--quiet", "origin", "main:other")
        self.git(self.operator_notes, "push", "--quiet", "--force", "origin",
                 self.git(self.operator_notes, "rev-list", "--max-parents=0", "HEAD") + ":refs/heads/main")
        self.git(self.notes, "config", "remote.origin.fetch", "+refs/heads/other:refs/remotes/origin/other")
        self.assertIn("tip is not on origin/main", self.tool("reclaim", "--verbose").stdout)
        self.git(self.remote, "update-ref", "-d", "refs/heads/main")
        result = self.tool("reclaim", ok=False)
        self.assertIn("skipped agent-notes", result.stderr)
        self.assertTrue((path / "rewound.md").exists())

    @deletes
    def test_reclaim_keeps_a_checkout_it_cannot_finish_sizing(self):
        # The budget runs out partway through one folder of the size walk and nowhere else.
        spent = """
calls = []
scope["over_budget"] = lambda: sys._getframe(1).f_code.co_name == "disk_bytes" and (calls.append(1) or len(calls) > 2)
"""
        path = self.retire("unsized")
        self.assertIn("ran out before it was measured", self.killed_reclaim(path, spent, "--verbose").stdout)
        self.assertTrue(path.exists())

    @linux_only
    def test_reclaim_deletes_nothing_where_a_file_in_use_would_not_be_kept(self):
        # Linux refuses AT_NODELETEBUSY outright, so posing as macOS here is a filesystem that does not honour it.
        path = self.retire("elsewhere-platform")
        for platform, said, commands in (
                ("freebsd", "deleting is supported only on Linux and macOS: 1",
                 (["reclaim"], ["reclaim", "--dry-run"], ["prune"])),
                ("darwin", "this filesystem does not refuse to delete a file in use: 1", (["reclaim"], ["prune"]))):
            for command in commands:
                with self.subTest(platform=platform, command=command):
                    result = self.posing(platform, *command)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(said, result.stdout)
                    self.assertTrue((path / "elsewhere-platform.md").exists())
        self.assertEqual(list(self.wt_root.glob(".notes-task-retired/.reclaim/*")), [], "nothing was moved")

    @deletes
    def test_open_restores_an_interrupted_reclaim_with_permissions_group_and_mtime(self):
        others = [group for group in os.getgroups() if group != os.getgid()]
        expected = {}

        def prepare(path):
            for file in (path / "back.md", path / "README.md"):
                if others:
                    os.chown(file, -1, others[0])
                file.chmod(0o600)
                os.utime(file, (time.time() - 9 * 86400,) * 2)
            expected.update(metadata(path))

        def metadata(path):
            return {name: (info.st_mode, info.st_gid, info.st_mtime_ns)
                    for name in ("back.md", "README.md") for info in [(path / name).lstat()]}

        self.interrupt_reclaim("back", prepare)
        path = Path(self.tool("open", "back").stdout.strip())
        self.assertEqual(path, (self.wt_root / "back").resolve())
        self.assertEqual(self.git(path, "status", "--porcelain"), "")
        self.assertEqual((path / "back.md").read_text(), "report\n")
        self.assertEqual(metadata(path), expected)
        [evidence] = (self.notes / "tmp" / "back").glob("*/tmp/shot.txt")
        self.assertEqual(evidence.read_text(), "evidence")

    @deletes
    def test_open_restores_wildcard_names_without_touching_their_neighbors(self):
        path = self.open_and_commit("star", name="a*.md")
        (path / "ab.md").write_text("neighbor\n")
        self.git(path, "add", "--all")
        self.git(path, "commit", "--quiet", "-m", "neighbor")
        self.tool("publish", "star")
        self.retire_only()
        die = """
import json
def die(path, *rest):
    (path / "a*.md").unlink()
    os._exit(9)
scope["delete_checkout"] = die
"""
        self.assertEqual(self.killed_reclaim(None, die).returncode, 9)
        (self.staged("star") / "ab.md").write_text("edited since\n")
        opened = Path(self.tool("open", "star").stdout.strip())
        self.assertEqual((opened / "a*.md").read_text(), "report\n")
        self.assertEqual((opened / "ab.md").read_text(), "edited since\n")

    @deletes
    def test_reclaim_rechecks_a_checkout_staged_before_verification_finished(self):
        path = self.retire("unchecked")
        die = 'scope["write_manifest"] = lambda *args: os._exit(9)'
        self.assertEqual(self.killed_reclaim(path, die).returncode, 9)
        (self.staged("unchecked") / "unchecked.md").write_text("written since")
        output = self.tool("reclaim", "--verbose").stdout
        self.assertIn("reclaim 0 of 1", output)
        self.assertEqual((path / "unchecked.md").read_text(), "written since")
        self.assertIn(str(path), self.registered())

    @deletes
    def test_a_move_git_did_not_record_is_repaired(self):
        for command, direction in (("open", "out"), ("reclaim", "out"), ("open", "back"), ("reclaim", "back")):
            with self.subTest(command=command, direction=direction):
                path = self.retire(f"halfmoved-{command}-{direction}")
                staged = self.wt_root / ".notes-task-retired" / ".reclaim" / path.parent.name / path.name
                staged.parent.mkdir(parents=True)
                if direction == "out":  # killed moving into staging
                    path.rename(staged)
                else:  # killed returning from staging
                    self.git(self.notes, "worktree", "move", str(path), str(staged))
                    staged.rename(path)
                if command == "open":
                    opened = Path(self.tool("open", path.name).stdout.strip())
                    self.assertEqual((opened / f"{path.name}.md").read_text(), "report\n")
                else:
                    self.assertIn(f"reclaim {path.name} (docs/{path.name}", self.tool("reclaim").stdout)
                    self.assertFalse(staged.exists())
                self.assertNotIn(".notes-task-retired", self.registered())

    @deletes
    def test_reclaim_never_unlinks_a_file_that_appears_during_deletion(self):
        path = self.retire("appears")
        appear = """
write = scope["write_manifest"]
def appear(path, tip, signature):
    write(path, tip, signature)
    (path / "appeared.md").write_text("only copy")
    (path / ".DS_Store").write_text("written by Finder")
scope["write_manifest"] = appear
"""
        result = self.killed_reclaim(path, appear)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("a file appeared or changed during deletion", result.stderr)
        self.assertEqual((self.staged("appears") / "appeared.md").read_text(), "only copy")
        self.assertEqual((self.staged("appears") / ".DS_Store").read_text(), "written by Finder")
        opened = Path(self.tool("open", "appears").stdout.strip())
        self.assertEqual((opened / "appears.md").read_text(), "report\n")
        self.assertEqual((opened / "appeared.md").read_text(), "only copy")

    @deletes
    def test_open_rebuilds_a_reclaimed_checkout_at_its_retained_tip(self):
        path = self.retire("kept-tip")
        tip = self.git(path, "rev-parse", "HEAD")
        self.tool("reclaim")
        self.git(self.notes, "commit", "--quiet", "--allow-empty", "-m", "later work")
        self.git(self.notes, "push", "--quiet")
        rebuilt = Path(self.tool("open", "kept-tip").stdout.strip())
        self.assertEqual(self.git(rebuilt, "rev-parse", "HEAD"), tip)

    @deletes
    def test_reclaim_does_not_trust_an_archive_that_only_links_to_evidence(self):
        for target in ("checkout", "elsewhere"):
            with self.subTest(target):
                name = f"linked-{target}"
                path = self.open_and_commit(name, name=f"docs/{name}.md")
                self.tool("publish", name)
                (path / "docs" / "tmp").mkdir()
                (path / "docs" / "tmp" / "shot.txt").write_text("evidence")
                self.retire_only()
                path = self.retired(name)
                [archive] = (self.notes / "tmp" / name).iterdir()
                if target == "checkout":
                    shutil.rmtree(archive / "docs")
                    (archive / "docs").symlink_to(path / "docs")  # an ancestor of the evidence, not the entry itself
                else:  # the same bytes in a place nothing promises to keep
                    (archive / "docs").rename(self.root / "scratch")
                    (archive / "docs").symlink_to(self.root / "scratch")
                self.tool("reclaim")
                self.assertFalse(path.exists())
                copies = [copy for copy in (self.notes / "tmp" / name).glob("*/docs/tmp/shot.txt")
                          if not copy.parents[1].is_symlink()]
                self.assertEqual([copy.read_text() for copy in copies], ["evidence"])

    @deletes
    def test_reclaim_leaves_a_redirected_recovery_folder_alone(self):
        path = self.retire("redirected")
        elsewhere = self.root / "elsewhere"
        path.parent.rename(elsewhere)
        path.parent.symlink_to(elsewhere)
        self.assertIn("unexpected layout", self.tool("reclaim", "--verbose").stdout)
        self.assertTrue((elsewhere / "redirected" / "redirected.md").exists())

    @deletes
    def test_reclaim_skips_a_clone_it_cannot_fetch(self):
        path = self.retire("offline")
        self.git(self.notes, "remote", "set-url", "origin", str(self.root / "gone.git"))
        result = self.tool("reclaim", ok=False)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("skipped agent-notes", result.stderr)
        self.assertTrue(path.exists())

    @deletes
    def test_reclaim_and_open_keep_an_emptied_checkout_nothing_verified(self):
        path = self.retire("norecord")
        staged = self.wt_root / ".notes-task-retired" / ".reclaim" / path.parent.name / path.name
        staged.parent.mkdir(parents=True)
        self.git(self.notes, "worktree", "move", str(path), str(staged))
        shutil.rmtree(staged)
        self.assertIn("its folder is gone", self.tool("reclaim", "--verbose").stdout)
        self.assertIn("nothing records", self.tool("open", "norecord", ok=False).stderr)
        self.assertIn(".reclaim", self.registered())

    @deletes
    def test_open_refuses_an_interrupted_reclaim_whose_tip_has_moved(self):
        staged = self.interrupt_reclaim("moved-tip")
        self.git(staged, "commit", "--quiet", "--allow-empty", "-m", "after the interruption")
        missing = self.git(staged, "ls-files", "--deleted")
        self.assertIn("deletion record does not match", self.tool("open", "moved-tip", ok=False).stderr)
        self.assertEqual(self.git(staged, "ls-files", "--deleted"), missing)

    @deletes
    def test_reclaim_never_moves_or_records_through_a_link(self):
        for planted in ("container", "record"):
            with self.subTest(planted):
                path = self.retire(f"linked-{planted}")
                elsewhere = self.root / f"elsewhere-{planted}"
                elsewhere.mkdir()
                (elsewhere / "foreign").write_text("not ours")
                container = self.wt_root / ".notes-task-retired" / ".reclaim" / path.parent.name
                if planted == "container":
                    container.parent.mkdir(exist_ok=True)
                    container.symlink_to(elsewhere)
                else:
                    container.mkdir(parents=True)
                    (container / f"{path.name}.verified").symlink_to(elsewhere / "foreign")
                self.tool("reclaim", "--verbose", ok=planted == "container")
                self.assertEqual([p.name for p in elsewhere.iterdir()], ["foreign"])
                self.assertEqual((elsewhere / "foreign").read_text(), "not ours")
                left = path if planted == "container" else container / path.name
                self.assertEqual((left / f"{path.name}.md").read_text(), "report\n")

    @deletes
    def test_reclaim_does_not_repair_through_a_linked_admin_directory(self):
        path = self.retire("linked-admin")
        admin = Path(self.git(path, "rev-parse", "--absolute-git-dir"))
        staged = self.wt_root / ".notes-task-retired" / ".reclaim" / path.parent.name / path.name
        staged.parent.mkdir(parents=True)
        path.rename(staged)
        admin.rename(self.root / "admin")
        admin.symlink_to(self.root / "admin")
        self.tool("reclaim", ok=False)
        self.assertEqual((self.root / "admin" / "gitdir").read_text().strip(), str(path / ".git"))
        self.assertTrue((staged / "linked-admin.md").exists())

    @deletes
    def test_reclaim_does_not_rebind_an_unrelated_offline_worktree(self):
        self.retire("other")
        offline = self.open_and_commit("offline-disk")
        stale = self.wt_root / ".notes-task-retired" / ".reclaim" / "stale" / offline.name
        shutil.copytree(offline, stale)
        offline.rename(self.root / "unmounted")
        self.tool("reclaim")
        self.assertIn(f"worktree {offline.resolve()}", self.registered())
        self.assertNotIn(f"worktree {stale.resolve()}", self.registered())

    @linux_only
    def test_reclaim_keeps_a_file_opened_after_it_was_compared(self):
        path = self.retire("late")
        late = """
import subprocess
OPEN = "import os, sys\\ntry: os.open(sys.argv[1], os.O_WRONLY | os.O_NONBLOCK)\\nexcept BlockingIOError: pass"
rename = scope["rename_no_replace"]
def late_writer(source, target):
    subprocess.run([sys.executable, "-c", OPEN, str(source)], check=True)
    rename(source, target)
scope["rename_no_replace"] = late_writer
"""
        result = self.killed_reclaim(path, late)
        self.assertIn("a process opened a file during deletion", result.stdout + result.stderr)
        staged = self.staged("late")
        self.assertEqual(self.git(staged, "status", "--porcelain"), "")

    @deletes
    def test_reclaim_keeps_extended_attributes_nothing_would_restore(self):
        # An access list as Linux stores it: version 2, then tag, permissions and id for each entry.
        acl = struct.pack("<I", 2) + b"".join(struct.pack("<HHI", tag, perm, who) for tag, perm, who in (
            (0x01, 6, 0xFFFFFFFF), (0x02, 4, os.getuid()), (0x04, 4, 0xFFFFFFFF),
            (0x10, 4, 0xFFFFFFFF), (0x20, 0, 0xFFFFFFFF)))
        for name, tagged in (("tagged-file", "tagged-file.md"), ("tagged-folder", "tmp"), ("tagged-cruft", "tmp/.DS_Store"),
                             ("listed-file", "tmp/shot.txt")):
            with self.subTest(tagged):
                path = self.retire(name)
                if tagged.endswith(".DS_Store"):
                    (path / tagged).write_text("Finder")
                if name == "listed-file" and sys.platform == "darwin":  # macOS keeps its lists outside listxattr
                    subprocess.run(["chmod", "+a", "everyone allow read", str(path / tagged)], check=True)
                elif name == "listed-file":
                    os.setxattr(path / tagged, "system.posix_acl_access", acl)
                else:
                    tag(path / tagged)
                self.assertIn(f"keep retired {name}: has extended attributes", self.tool("reclaim", "--verbose").stdout)
                self.assertTrue((path / f"{name}.md").exists())

    @deletes
    def test_prune_does_not_count_a_redirected_fetch_for_the_clone(self):
        path = self.retire("redirected-fetch")
        self.git(self.notes, "remote", "set-url", "origin", str(self.root / "gone.git"))
        self.env["GIT_DIR"] = str(self.operator_notes / ".git")
        try:
            result = self.tool("prune", ok=False)
        finally:
            del self.env["GIT_DIR"]
        self.assertIn("skipped agent-notes", result.stderr)
        self.assertTrue(path.exists())

    @deletes
    def test_reclaim_sizes_only_a_checkout_that_could_be_freed(self):
        clean, dirty = self.retire("clean"), self.retire("dirty")
        (dirty / "dirty.md").write_text("only copy")
        count = """
import atexit
measured, real = [], scope["disk_bytes"]
scope["disk_bytes"] = lambda path, **bounded: measured.append(path.name) or real(path, **bounded)
atexit.register(lambda: print("measured", sorted(measured)))
"""
        self.assertIn("measured ['clean']", self.killed_reclaim(None, count).stdout)
        self.assertTrue(dirty.exists())

    @deletes
    def test_reclaim_returns_a_checkout_that_changes_while_being_checked(self):
        from unittest.mock import patch

        path = self.retire("moving")
        retired_at = path.parent.stat().st_mtime_ns
        module = self.load_module()
        module.NOTES, module.ROOT = self.notes, self.wt_root.resolve()
        entry = {"branch": "refs/heads/docs/moving", "HEAD": self.git(path, "rev-parse", "HEAD")}
        signature = module.stat_signature
        calls = []

        def write_between(tree):
            calls.append(tree)
            if len(calls) == 2:
                (tree / "moving.md").write_text("written meanwhile")
            return signature(tree)

        empty = module.Ownership(set(), set(), set(), set(), [])
        with patch.object(module, "strict_ownership", return_value=empty), \
                patch.object(module, "stat_signature", side_effect=write_between):
            with self.assertRaisesRegex(module.Hold, "changed while it was being checked"):
                module.reclaim_checkout(path, entry, empty, False)
        self.assertEqual((path / "moving.md").read_text(), "written meanwhile")
        self.assertEqual(path.parent.stat().st_mtime_ns, retired_at)
        self.assertIn(str(path), self.registered())

    # Reports what reclaim did inside one recovery checkout: folders listed, and files opened to lease or hash.
    WATCH = """
import atexit
watched, seen = {!r}, {{"listed": 0, "opened": 0}}
def watch(event, args):
    if event not in ("os.scandir", "os.listdir", "open") or not isinstance(args[0], (str, bytes, os.PathLike)):
        return
    name = os.fsdecode(args[0])
    if event != "open" and (name == watched or name.startswith(watched + os.sep)):
        seen["listed"] += 1
    elif event == "open" and name.startswith(watched + os.sep) and name != watched + "/.git":
        seen["opened"] += 1
sys.addaudithook(watch)
atexit.register(lambda: print("listed", bool(seen["listed"]), "opened", bool(seen["opened"])))
"""

    # User request (2026-12-16, "high cpu for notes-task prune"): checkouts that can never be reclaimed were
    # walked and hashed on every run.
    @deletes
    def test_reclaim_does_not_walk_a_permanently_held_checkout_again(self):
        def bind(file):
            # bound from its folder: the temporary path can exceed the AF_UNIX name limit
            subprocess.run([sys.executable, "-c", "import socket; socket.socket(socket.AF_UNIX).bind('s')"],
                           cwd=file.parent, check=True)

        # On Linux a socket nothing is bound to is freed, and one something holds is not remembered.
        socket_case = {} if sys.platform.startswith("linux") else {
            "held-socket": ("has a socket", "s", bind, Path.unlink)}
        cases = {
            **socket_case,
            "held-nested": ("contains a nested repository", "repo",
                            lambda at: self.git(at.parent, "init", "--quiet", str(at)), shutil.rmtree),
            "held-pipe": ("has a FIFO", "p", os.mkfifo, Path.unlink),
            "held-link": ("an ignored link points into the worktree root", "l",
                          lambda at: at.symlink_to(self.wt_root.resolve() / "elsewhere"), Path.unlink),
        }
        state = Path(self.env["XDG_STATE_HOME"]) / "notes-task" / "reclaim-state.json"
        for name, (reason, item, make, undo) in cases.items():
            with self.subTest(name):
                path = self.retire(name)
                make(path / "tmp" / item)
                watch = self.WATCH.format(str(path))
                remembered = state.read_bytes() if state.exists() else None
                preview = self.killed_reclaim(path, watch, "--dry-run", "--verbose").stdout
                self.assertIn(f"keep retired {name}: {reason}", preview)
                self.assertEqual(state.read_bytes() if state.exists() else None, remembered)
                first = self.killed_reclaim(path, watch, "--verbose").stdout
                self.assertIn(f"keep retired {name}: {reason}", first)
                self.assertIn("listed True opened False", first)
                again = self.killed_reclaim(path, watch, "--verbose").stdout
                self.assertIn(f"keep retired {name}: {reason}", again)
                self.assertIn("listed False opened False", again)
                undo(path / "tmp" / item)
                self.assertIn("reclaim 1 of 1", self.killed_reclaim(path, "", "--verbose").stdout)
                self.assertFalse(path.exists())

    @deletes
    def test_a_lasting_hold_is_remembered_only_while_its_cause_is_unchanged(self):
        path = self.retire("edited")
        report = path / "edited.md"
        before = report.stat()
        (self.notes / ".git" / "info" / "attributes").write_text("edited.md filter=local\n")
        self.git(self.notes, "config", "filter.local.clean", "grep -v '^LOCAL:'")
        report.write_text("report\nLOCAL: only copy\n")
        self.git(path, "add", "edited.md")
        for _ in range(2):
            self.assertIn("differs from HEAD byte for byte", self.tool("reclaim", "--verbose").stdout)
        self.assertEqual(report.read_text(), "report\nLOCAL: only copy\n")
        report.write_text("report\n")
        os.utime(report, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.git(path, "add", "edited.md")
        self.assertIn("reclaim 1 of 1", self.tool("reclaim", "--verbose").stdout)

    @deletes
    def test_an_unreadable_reclaim_memory_is_an_empty_one(self):
        self.retire("forgetful")
        state = Path(self.env["XDG_STATE_HOME"]) / "notes-task" / "reclaim-state.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        for damaged in ("", "[", "[1]", '{"x": 1}'):
            state.write_text(damaged)
            self.assertIn("would reclaim 1 of 1", self.tool("reclaim", "--dry-run").stdout)
        self.assertIn("reclaim 1 of 1", self.tool("reclaim").stdout)

    # The budget is spent as soon as the checkout named `slow` has been looked at, however fast the machine is.
    SPEND_ON = """
spent, unused = [], scope["require_unused"]
def require_unused(path):
    if path.name == {!r}:
        spent.append(path)
        raise scope["Hold"]("a process is using it")
    unused(path)
scope["require_unused"] = require_unused
scope["over_budget"] = lambda: bool(spent)
"""

    @deletes
    def test_a_held_checkout_does_not_starve_a_reclaimable_one(self):
        slow = self.retire("slow")
        ready = self.retire("ready")
        os.utime(slow.parent, (1, 1))  # oldest first, when neither has had a turn
        first = self.killed_reclaim(None, self.SPEND_ON.format("slow")).stdout
        self.assertIn("reclaim 0 of 2", first)
        self.assertIn("time budget reached", first)
        self.assertTrue(ready.exists())
        second = self.killed_reclaim(None, self.SPEND_ON.format("slow")).stdout
        self.assertIn("reclaim ready (docs/ready", second)
        self.assertFalse(ready.exists())
        self.assertTrue(slow.exists())

    @deletes
    def test_a_checkout_that_got_only_the_end_of_the_budget_keeps_its_turn(self):
        slow = self.retire("slow")
        late = self.retire("late")
        os.utime(slow.parent, (1, 1))
        short = """
ran_out = []
def unused(path):
    if path.name == "slow":
        raise scope["Hold"]("a process is using it")
def disk_bytes(path, bounded=False):
    ran_out.append(path)
scope["require_unused"], scope["disk_bytes"] = unused, disk_bytes
scope["over_budget"] = lambda: bool(ran_out)
"""
        self.assertIn("the time budget ran out before it was measured",
                      self.killed_reclaim(None, short, "--verbose").stdout)
        self.assertIn("reclaim late (docs/late", self.killed_reclaim(None, self.SPEND_ON.format("slow")).stdout)
        self.assertFalse(late.exists())
        self.assertTrue(slow.exists())

    @deletes
    def test_reclaim_pins_commits_only_the_checkout_reflog_names(self):
        path = self.retire("reflog")
        self.git(path, "checkout", "--quiet", "--detach")
        self.git(path, "commit", "--quiet", "--allow-empty", "-m", "unreferenced")
        lost = self.git(path, "rev-parse", "HEAD")
        self.git(path, "checkout", "--quiet", "docs/reflog")
        message = self.git(path, "rev-parse", "--absolute-git-dir") + "/COMMIT_EDITMSG"
        Path(message).write_text("draft never committed\n")
        admin = Path(message).parent
        (admin / "MERGE_RR").write_text("conflict record\n")
        tree = subprocess.run(["git", "-C", str(path), "mktree"], input="", env=self.env,
                              check=True, text=True, capture_output=True).stdout.strip()
        (admin / "AUTO_MERGE").write_text(tree + "\n")
        self.tool("reclaim")
        self.assertFalse(path.exists())
        pins = self.git(self.notes, "for-each-ref", "--format=%(objectname) %(objecttype)",
                        "refs/notes-task/reclaimed/reflog/").splitlines()
        self.assertIn(f"{lost} commit", pins)
        self.assertIn(f"{tree} tree", pins)
        drafts = {self.git(self.notes, "cat-file", "blob", line.split()[0]) for line in pins if line.endswith(" blob")}
        self.assertEqual(drafts, {"draft never committed", "conflict record"})

    def load_module(self):
        import importlib.machinery, importlib.util
        loader = importlib.machinery.SourceFileLoader("notes_task_mod", str(TOOL))
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(module)
        module.AKAGENT = self.env["AKAGENT_BIN"]  # never the real one on PATH
        return module

    def test_archive_verification_mismatch_holds_the_checkout(self):
        from unittest.mock import patch

        path = self.open_and_commit("liar")
        (path / "tmp").mkdir()
        original = path / "tmp" / "a.txt"
        original.write_bytes(b"original")
        (path / "tmp" / "link").symlink_to("a.txt")
        module = self.load_module()
        module.NOTES = self.notes
        copy = shutil.copytree

        def corrupt(source, dest, **kwargs):
            copy(source, dest, **kwargs)
            (dest / "a.txt").write_bytes(b"damaged")

        def interrupt(source, dest, **kwargs):
            dest.mkdir()
            (dest / "a.txt").write_bytes(b"orig")
            (dest / "sealed").mkdir()
            (dest / "sealed" / "b.txt").write_bytes(b"part")
            (dest / "sealed").chmod(0o500)  # copytree keeps source modes, read-only ones included
            raise OSError("interrupted copy")

        earlier = self.notes / "tmp" / "liar" / "20000101T000000Z-0"
        (earlier / "tmp").mkdir(parents=True)
        (earlier / "tmp" / "old.txt").write_text("older evidence")
        for copy_attempt, message in ((corrupt, "does not match"), (interrupt, "could not archive")):
            with patch.object(module.shutil, "copytree", side_effect=copy_attempt):
                with self.assertRaisesRegex(SystemExit, message):
                    module.archive_ignored(path)
            self.assertEqual(original.read_bytes(), b"original")
            self.assertEqual(os.readlink(path / "tmp/link"), "a.txt")
            self.assertEqual(list(earlier.parent.iterdir()), [earlier], "the partial archive must be removed")
            self.assertEqual((earlier / "tmp" / "old.txt").read_text(), "older evidence")
        dest = module.archive_ignored(path)
        self.assertEqual((dest / "tmp/a.txt").read_bytes(), original.read_bytes())
        self.assertEqual(os.readlink(dest / "tmp/link"), "a.txt")
        self.assertEqual(sorted(dest.parent.iterdir()), [earlier, dest])

    def test_split_index_and_locked_checkouts_hold_in_preview_and_inventory(self):
        path = self.open_and_commit("split")
        self.tool("publish", "split")
        self.git(path, "config", "core.splitIndex", "true")
        self.git(path, "update-index", "--split-index")
        shared = next(Path(self.git(path, "rev-parse", "--absolute-git-dir")).glob("sharedindex.*"))
        os.utime(shared, (1000000000, 1000000000))
        item, = json.loads(self.tool("inventory", "--idle-hours", "0").stdout)["items"]
        self.assertIn("split_index", item["holds"])
        self.assertIn("keep split", self.tool("prune", "--dry-run", "--idle-hours", "0", "--verbose").stdout)
        self.assertEqual(int(shared.stat().st_mtime), 1000000000, "preview must not freshen the shared index")
        self.git(path, "update-index", "--no-split-index")
        self.git(path, "config", "core.splitIndex", "false")
        self.git(path, "worktree", "lock", str(path))
        item, = json.loads(self.tool("inventory", "--idle-hours", "0").stdout)["items"]
        self.assertIn("locked", item["holds"])

    def bind(self, path, kind=socket.SOCK_STREAM, *, listen=False, held=False):
        """A Unix socket at `path`; closed (dead, file left behind) unless `listen` or `held`."""
        server = socket.socket(socket.AF_UNIX, kind)
        self.addCleanup(server.close)
        previous = os.getcwd()
        try:
            os.chdir(path.parent)  # stay within the AF_UNIX path length limit
            server.bind(path.name)
        finally:
            os.chdir(previous)
        if not (listen or held):
            server.close()
        elif listen and kind == socket.SOCK_STREAM:
            server.listen()

    def published_with_specials(self, name):
        path = self.open_and_commit(name)
        self.tool("publish", name)
        (path / "tmp" / "deep").mkdir(parents=True)
        (path / "tmp" / "keep.txt").write_text("evidence")
        os.mkfifo(path / "tmp" / "deep" / "pipe")
        self.bind(path / "tmp" / "deep" / "dead.sock")
        return path

    def test_prune_records_and_skips_fifos_and_dead_sockets(self):
        path = self.published_with_specials("special")
        result = self.tool("prune", "--idle-hours", "0")
        self.assertFalse(path.exists(), result.stdout + result.stderr)
        self.assertIn("retire worktree special", result.stdout)
        archives = self.notes / "tmp" / "special"
        record, = archives.glob("*.skipped.txt")
        self.assertEqual(record.read_text(), "socket\ttmp/deep/dead.sock\nfifo\ttmp/deep/pipe\n")
        copy = archives / record.name.removesuffix(".skipped.txt")
        self.assertEqual((copy / "tmp" / "keep.txt").read_text(), "evidence")
        self.assertEqual(os.listdir(copy / "tmp" / "deep"), [])
        retired, = self.wt_root.glob(".notes-task-retired/*/special")
        self.assertTrue((retired / "tmp" / "deep" / "pipe").is_fifo())
        self.assertTrue((retired / "tmp" / "deep" / "dead.sock").is_socket())

    def test_prune_keeps_sockets_that_may_be_live(self):
        for name, kind in (("listening", socket.SOCK_STREAM), ("datagram", socket.SOCK_DGRAM)):
            path = self.published_with_specials(name)
            self.bind(path / "tmp" / "live.sock", kind, listen=True)
            result = self.tool("prune", "--idle-hours", "0", ok=False)
            self.assertTrue((path / "tmp" / "live.sock").is_socket(), result.stdout + result.stderr)
            self.assertIn("may be live", result.stderr)
            self.assertNotIn(f"retire worktree {name}", result.stdout)

    def test_skipping_special_files_keeps_ownership_and_pane_holds(self):
        path = self.published_with_specials("gated")
        self.tasks.write_text(json.dumps({"tasks": [{"id": "gated", "status": "active"}]}))
        self.assertIn("owned by a live task", self.tool("prune", "--idle-hours", "0", "--verbose").stdout)
        self.tasks.write_text(json.dumps({"tasks": []}))
        self.panes.write_text(str(path / "tmp") + "\n")
        self.assertIn("a tmux pane is inside it", self.tool("prune", "--idle-hours", "0", "--verbose").stdout)
        self.assertTrue(path.exists())
        self.assertFalse((self.notes / "tmp" / "gated").exists())

    def test_archive_rejects_other_special_files_and_checks_size_before_hashing(self):
        from unittest.mock import patch

        path = self.open_and_commit("device")
        (path / "tmp").mkdir()
        (path / "tmp" / "device").write_text("")
        module = self.load_module()
        module.NOTES = self.notes
        real = Path.lstat
        for mode in (stat.S_IFCHR, stat.S_IFBLK):  # creating real device nodes needs root

            def fake(target, mode=mode):
                result = real(target)
                if target.name != "device" or target.parent.name != "tmp":
                    return result
                return os.stat_result((mode | 0o600, *result[1:10]))

            with patch.object(Path, "lstat", fake), self.assertRaisesRegex(SystemExit, "is a special file"):
                module.archive_plan(path)
        (path / "tmp" / "device").unlink()
        (path / "tmp" / "big.bin").write_bytes(b"x" * 64)
        module.ARCHIVE_MAX_BYTES = 10
        with patch.object(module, "blob_id", side_effect=AssertionError("hashed before the cap")):
            with self.assertRaisesRegex(SystemExit, "archive cap"):
                module.archive_plan(path)
        self.assertEqual((path / "tmp" / "big.bin").read_bytes(), b"x" * 64)

    def test_prune_hard_stop_interrupts_a_blocked_call(self):
        path = self.open_and_commit("blocked")
        self.tool("publish", "blocked")
        self.fake(Path(self.env["TMUX_BIN"]), "import time; time.sleep(30)")
        self.env.update({"NOTES_TASK_PRUNE_BUDGET": "0", "NOTES_TASK_HARD_STOP_SLACK": "1"})
        started = time.monotonic()
        result = self.tool("prune", "--idle-hours", "0", ok=False)
        self.assertLess(time.monotonic() - started, 20)
        self.assertIn("hard time limit", result.stderr)
        self.assertTrue(path.exists())

    def test_bounded_scan_holds_on_deadline_error_future_cap_and_ignores_symlinks(self):
        module = self.load_module()
        tree = self.root / "scan"
        (tree / "sub").mkdir(parents=True)
        (tree / "sub" / "old.txt").write_text("x")
        old = 1_000_000
        for p in (tree / "sub" / "old.txt", tree / "sub", tree):
            os.utime(p, (old, old))
        cutoff = old + 100
        self.assertFalse(module.scan_recent(tree, cutoff), "all-old tree is not recent")
        # entry cap and deadline hold instead of finishing
        self.assertTrue(module.scan_recent(tree, cutoff, entries=1))
        self.assertTrue(module.scan_recent(tree, cutoff, seconds=-1))
        # a future mtime is recent
        os.utime(tree / "sub" / "old.txt", (4 * 10**9, 4 * 10**9))
        self.assertTrue(module.scan_recent(tree, 5 * 10**9))
        os.utime(tree / "sub" / "old.txt", (old, old))
        # symlinks are never followed: a recent target outside the tree does not count
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "fresh.txt").write_text("new")
        (tree / "sub" / "link").symlink_to(outside)
        os.utime(tree / "sub" / "link", (old, old), follow_symlinks=False)
        os.utime(tree / "sub", (old, old))
        self.assertFalse(module.scan_recent(tree, cutoff))
        # an unreadable directory is a hold
        (tree / "sub").chmod(0)
        try:
            if os.access(tree / "sub", os.R_OK):
                self.skipTest("permissions not enforced (running as root)")
            self.assertTrue(module.scan_recent(tree, cutoff))
        finally:
            (tree / "sub").chmod(0o755)
        self.assertTrue(module.scan_recent(self.root / "missing", cutoff), "a vanished path is a hold")

    def test_prune_budget_exhaustion_keeps_everything_and_exits_nonzero(self):
        path = self.open_and_commit("slow")
        self.tool("publish", "slow")
        self.env["NOTES_TASK_PRUNE_BUDGET"] = "-1"
        result = self.tool("prune", "--idle-hours", "0", ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("prune time budget exhausted", result.stdout)
        preview = self.tool("prune", "--dry-run", "--idle-hours", "0", ok=False)
        self.assertNotEqual(preview.returncode, 0)
        self.assertIn("prune time budget exhausted", preview.stdout)
        self.assertNotIn("would retire worktree slow", preview.stdout)
        self.assertTrue(path.exists())
        self.assertIn("docs/slow", self.branches())

    def test_prune_refuses_without_akagent(self):
        self.env["AKAGENT_BIN"] = str(self.root / "missing")
        result = self.tool("prune", "--idle-hours", "0", ok=False)
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
