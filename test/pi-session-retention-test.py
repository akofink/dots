#!/usr/bin/env python3
"""Run with PI_RETENTION_TEST_DIR (scratch) and optionally PI_TEST_MANAGED_BIN."""

import errno
import fcntl
import importlib.machinery
import importlib.util
import json
import os
import pty
import select
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "bin/pi-session-retention"
os.umask(0o022)  # The tool refuses group-writable state, which a umask of 002 would create.
loader = importlib.machinery.SourceFileLoader("retention", str(SCRIPT))
spec = importlib.util.spec_from_loader(loader.name, loader)
retention = importlib.util.module_from_spec(spec)
loader.exec_module(retention)


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


class Retention(unittest.TestCase):
    def setUp(self):
        path = Path(os.environ["PI_RETENTION_TEST_DIR"]).resolve(strict=True)
        scratch = tempfile.TemporaryDirectory(prefix="retention-", dir=path)
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name)
        self.root = self.home / ".local/share/pi-session-retention-v1"
        self.cwd = self.home / "repo"
        self.cwd.mkdir()
        self.env = {k: os.environ[k] for k in ("PATH", "LANG") if k in os.environ}
        self.env.update(HOME=str(self.home), PI_OFFLINE="1", TERM="xterm-256color")
        self.now = time.time() + retention.WEEK + 3600  # Simulate age without trying to set ctime.
        self.old = self.now - 2 * retention.WEEK
        self.command("init")

    def command(self, *args, check=True):
        return subprocess.run([sys.executable, SCRIPT, *args], env=self.env, cwd=self.cwd,
                              capture_output=True, check=check, timeout=8)

    def session(self, sid, archived=False, parent=None, timestamp=None, msg_timestamp=None, closed=True):
        path = retention.where(self.root, archived) / f"2026-01-01T10-00-00-000Z_{sid}.jsonl"
        header = {"type": "session", "version": 3, "cwd": str(self.cwd), "id": sid, "timestamp": iso(self.old)}
        if parent is not None:
            header["parentSession"] = str(parent)
        records = [header, {"type": "message", "id": "00000001", "parentId": None,
                            "timestamp": iso(self.old if timestamp is None else timestamp),
                            "message": {"role": "user", "content": sid + "-conversation",
                                        "timestamp": int((self.old if msg_timestamp is None else msg_timestamp) * 1000)}},
                   {"type": "session_info", "id": "00000002", "parentId": "00000001",
                    "name": sid + "-picker", "timestamp": iso(self.old)}]
        if closed:
            records.append({"type": "custom", "id": "00000003", "parentId": "00000002", "timestamp": iso(self.old),
                            "customType": "pi-session-retention-v1", "data": {"state": "closed", "id": sid}})
        with path.open("xb") as stream:
            for record in records:
                stream.write(json.dumps(record).encode() + b"\n")
        path.chmod(0o600)
        os.utime(path, (self.old, self.old))
        return path

    def test_activity_lineage_and_restore(self):
        old = self.session("old")
        raw = old.read_bytes()
        recent = self.session("recent-message", msg_timestamp=self.now - 1)
        metadata = self.session("recent-metadata", timestamp=self.now - 1)
        touched = self.session("recent-mtime")
        os.utime(touched, (self.now - 2, self.now - 2))
        parent = self.session("parent")
        self.session("child", archived=True, parent=parent)
        pinned = self.session("pinned")
        self.command("pin", "direct", pinned.name)
        collision = self.session("collision")
        self.session("collision", archived=True)
        unwitnessed = self.session("unwitnessed", closed=False)
        self.assertEqual(retention.maintain(self.root, now=self.now), {
            "status": "enabled", "scanned": 8, "eligible": 1, "archived": 0, "recent": 3,
            "protected": 3, "collisions": 1, "changed": 0, "failed": 0,
        })
        self.assertEqual(retention.maintain(self.root, apply=True, now=self.now)["archived"], 1)
        archived = retention.where(self.root, True) / old.name
        self.assertFalse(old.exists())
        self.assertEqual(archived.read_bytes(), raw)
        self.assertEqual(stat.S_IMODE(archived.stat().st_mode), 0o600)
        self.assertEqual(retention.maintain(self.root, apply=True, now=self.now)["archived"], 0)
        self.assertNotEqual(self.command("restore", "direct", collision.name, check=False).returncode, 0)
        self.command("restore", "direct", old.name)
        self.assertEqual(old.read_bytes(), raw)
        self.assertFalse(archived.exists())
        self.assertGreater(old.stat().st_mtime, self.old)
        self.assertTrue(all(path.exists() for path in (recent, metadata, touched, parent, pinned, collision, unwitnessed)))

    def test_retired_stores_are_read_only_and_still_protect_parents(self):
        parent = self.session("parent")
        preserved = [parent]
        for archived, base in enumerate((self.root, self.root / "archive")):
            directory = base / "work-proxy-sessions"
            self.assertFalse(directory.exists())
            directory.mkdir(mode=0o700)
            for sid, ancestor in (("child", parent), ("old", None)):
                path = self.session(f"{sid}{archived}", parent=ancestor)
                preserved.append(path.rename(directory / path.name))
        snapshots = {p: p.read_bytes() for p in preserved}
        self.command("init")
        self.assertNotEqual(self.command("run", "proxy", check=False).returncode, 0)
        result = retention.maintain(self.root, apply=True, now=self.now)
        self.assertEqual((result["scanned"], result["protected"], result["archived"]), (1, 1, 0))
        self.assertEqual({p: p.read_bytes() for p in preserved}, snapshots)

    def test_busy_current_and_disable(self):
        old = self.session("old")
        lease = retention.lock_store(self.root)
        try:
            fcntl.flock(lease, fcntl.LOCK_SH)
            self.assertEqual(json.loads(self.command("sweep", "--apply").stdout), {"status": "busy", "archived": 0})
        finally:
            os.close(lease)
        with patch.dict(os.environ, {"PI_SESSION_FILE": str(old)}):
            self.assertEqual(retention.maintain(self.root, apply=True, now=self.now)["protected"], 1)
        self.command("disable")
        self.assertEqual(retention.maintain(self.root, apply=True, now=self.now)["archived"], 0)
        self.command("enable")
        self.assertEqual(retention.maintain(self.root, apply=True, now=self.now)["archived"], 1)

    def test_external_handle_link_and_corruption_veto(self):
        old = self.session("old")
        with old.open("rb"), self.assertRaises(retention.Hold):
            retention.maintain(self.root, apply=True, now=self.now)
        alternate = old.with_name("other-link.jsonl")
        for create_link in (os.link, os.symlink):
            create_link(old, alternate)
            with self.assertRaises(retention.Hold):
                retention.maintain(self.root, apply=True, now=self.now)
            alternate.unlink()
        with old.open("ab") as stream:
            stream.write(b"{incomplete")
        with self.assertRaises(retention.Hold):
            retention.maintain(self.root, apply=True, now=self.now)
        self.assertTrue(old.exists())

    def test_changed_and_failed_moves_leave_source(self):
        old = self.session("old")
        with patch.object(retention, "move_exclusive", side_effect=OSError(errno.EIO, "fixture")):
            self.assertEqual(retention.maintain(self.root, apply=True, now=self.now)["failed"], 1)
        self.assertTrue(old.exists())
        self.assertFalse((retention.where(self.root, True) / old.name).exists())

        original = retention.scan

        def changed(*args):
            result = original(*args)
            os.utime(old, (self.now, self.now))
            return result

        with patch.object(retention, "scan", side_effect=changed):
            self.assertEqual(retention.maintain(self.root, apply=True, now=self.now)["changed"], 1)
        self.assertTrue(old.exists())
        dest = self.session("old", archived=True)
        with self.assertRaises(FileExistsError):
            retention.move_exclusive(old, dest)
        self.assertTrue(old.exists() and dest.exists())

    def test_legacy_requires_quiescence_exact_preview_and_restore(self):
        agent = self.home / ".pi/agent"
        bucket = agent / "sessions/--project--"
        bucket.mkdir(parents=True)
        old = self.session("legacy", closed=False)
        key = f"{bucket.name}/{old.name}"
        dest = bucket / old.name
        old.rename(dest)
        dest.chmod(0o644)
        linked = self.session("linked", closed=False)
        linked_dest = bucket / linked.name
        linked.rename(linked_dest)
        proxy = agent / "work-proxy-sessions"
        proxy.mkdir()
        child = self.session("child", parent=linked_dest, closed=False)
        child.rename(proxy / child.name)
        original_plan = retention.legacy_plan
        with patch.object(retention, "legacy_idle", side_effect=retention.Hold("busy")), self.assertRaises(retention.Hold):
            retention.legacy_maintenance("legacy-plan", agent, self.root, "direct", [key])
        with patch.object(retention, "legacy_idle"), patch.object(retention, "legacy_plan", lambda *a: original_plan(*a, now=self.now)):
            keys = [key, f"{bucket.name}/{linked.name}"]
            plan = retention.legacy_maintenance("legacy-plan", agent, self.root, "direct", keys)
            self.assertEqual((plan["eligible"], plan["protected"], plan["archived"]), (1, 1, 0))
            with self.assertRaises(retention.Hold):
                retention.legacy_maintenance("legacy-archive", agent, self.root, "direct", [key], plan["plan"])
            os.utime(dest, (self.old + 1, self.old + 1))
            with self.assertRaises(retention.Hold):
                retention.legacy_maintenance("legacy-archive", agent, self.root, "direct", keys, plan["plan"])
            self.assertTrue(dest.exists())
            preview = retention.legacy_maintenance("legacy-plan", agent, self.root, "direct", keys)
            raw = dest.read_bytes()
            moved = retention.legacy_maintenance("legacy-archive", agent, self.root, "direct", keys, preview["plan"])
            self.assertEqual((moved["archived"], moved["failed"]), (1, 0))
            archive = self.root / "archive/legacy-direct" / key
            self.assertFalse(dest.exists())
            self.assertTrue(linked_dest.exists())
            self.assertEqual(stat.S_IMODE(archive.parent.stat().st_mode), 0o700)
            self.assertEqual(archive.read_bytes(), raw)
            self.assertEqual(retention.legacy_maintenance("legacy-restore", agent, self.root, "direct", [key])["restored"], 1)
            self.assertFalse(archive.exists())
            self.assertEqual(dest.read_bytes(), raw)
            self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o644)

    def test_true_picker_and_executed_pi_lease(self):
        pi = os.environ.get("PI_TEST_MANAGED_BIN")
        if not pi:
            self.skipTest("set PI_TEST_MANAGED_BIN to the managed Pi 1.7.0 launcher")
        config = self.home / ".pi/agent"
        (config / "bin").mkdir(parents=True)
        (config / "bin/pi").symlink_to(pi)
        (config / "settings.json").write_text(json.dumps({"tuiMode": "regular", "quietStartup": True,
                                                           "defaultProjectTrust": "never"}))

        def picker(present, absent=(), resume=False, age=None):
            pid, tty = pty.fork()
            if not pid:
                try:
                    os.chdir(self.cwd)
                    argv = [str(SCRIPT), "run", "direct", "--resume", "--offline", "-ne", "-nc", "-ns"]
                    if age is None:
                        os.execve(SCRIPT, argv, self.env)
                    # Simulate time passing through the same CLI and exec path.
                    os.environ.clear()
                    os.environ.update(self.env)
                    sys.argv = argv
                    real_maintain = retention.maintain
                    with patch.object(retention, "maintain", lambda root, apply: real_maintain(root, apply, age)):
                        os._exit(retention.cli())
                except BaseException:
                    os._exit(99)

            def wait_for(needle):
                data = b""
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    if select.select([tty], [], [], max(0, deadline - time.monotonic()))[0]:
                        try:
                            data += os.read(tty, 65536)
                        except OSError as exc:
                            if exc.errno == errno.EIO:
                                break
                            raise
                    if needle in data:
                        return data
                self.fail(f"picker missing fixture marker {needle!r}; terminal output bytes: {len(data)}")

            try:
                fcntl.ioctl(tty, termios.TIOCSWINSZ, struct.pack("HHHH", 55, 180, 0, 0))
                surface = wait_for(present.encode())
                for name in absent:
                    self.assertNotIn(name.encode(), surface)
                self.assertEqual(json.loads(self.command("sweep", "--apply").stdout)["status"], "busy")
                if resume:
                    os.write(tty, present.encode() + b"\r")
                    wait_for(present.replace("-picker", "-conversation").encode())
                    self.assertEqual(json.loads(self.command("sweep").stdout)["status"], "busy")
                    os.write(tty, b"\x04")
                else:
                    os.write(tty, b"\x1b")
                # Wait until EOF; then reap even if the terminal library exits unexpectedly.
                until = time.monotonic() + 8
                while time.monotonic() < until:
                    if select.select([tty], [], [], max(0, until - time.monotonic()))[0]:
                        try:
                            if not os.read(tty, 65536):
                                break
                        except OSError as exc:
                            if exc.errno == errno.EIO:
                                break
                            raise
                else:
                    self.fail("fixture Pi did not exit")
                _, status = os.waitpid(pid, 0)
                pid = None
                self.assertEqual(status, 0)
            finally:
                if pid is not None:
                    os.kill(pid, signal.SIGKILL)
                    os.waitpid(pid, 0)
                os.close(tty)

        old = self.session("hidden")
        self.session("visible", msg_timestamp=self.now - 2)
        picker("visible-picker", ["hidden-picker"], age=self.now)
        self.assertFalse(old.exists())
        self.command("restore", "direct", old.name)
        picker("hidden-picker", resume=True)
        entries = [json.loads(line) for line in old.read_text().splitlines()]
        self.assertEqual([entry["data"]["state"] for entry in entries[-2:]], ["open", "closed"])


if __name__ == "__main__":
    unittest.main()
