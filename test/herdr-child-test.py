#!/usr/bin/env python3
"""bin/herdr-child: verified identity, hidden helpers, no window, and read-only commands."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parent.parent / "bin" / "herdr-child"
HOST = socket.gethostname().split(".")[0]

# One stub stands in for akagent, hc and herdr-app: it logs its call and replays fixtures.
STUB = """#!/usr/bin/env python3
import json, os, sys
root = os.environ["FIXTURES"]
call = " ".join([os.path.basename(sys.argv[0])] + sys.argv[1:])
open(root + "/calls", "a").write(call + "\\n")
answers = json.load(open(root + "/answers.json"))
if call not in answers:
    sys.exit(3)
print(json.dumps(answers[call]))
"""

LISTING = {"spaces": [{"name": "bots", "tabs": [{"name": "lead", "terminals": [
    {"terminal": "t1", "pane": "p1"}, {"terminal": "far/t2", "pane": "far/p2"}]}]}]}


class HerdrChild(unittest.TestCase):
    def run_child(self, execution, terminals, listing=LISTING, machines=()):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("akagent", "hc", "herdr-app"):
                (root / name).write_text(STUB)
                (root / name).chmod(0o755)
            answers = {
                "akagent task inspect job --format json": {
                    "task": {"id": "job", "status": "active"},
                    "executions": [dict({"id": "job-01", "status": "active", "host": HOST}, **execution)]},
                "hc machine ls": {"machines": list(machines)},
            }
            for address, record in terminals.items():
                answers[f"hc get --json {address}"] = record
            if listing is not None:
                answers["herdr-app ls"] = listing
            (root / "answers.json").write_text(json.dumps(answers))
            env = dict(os.environ, PATH=f"{root}{os.pathsep}{os.environ['PATH']}", FIXTURES=directory)
            done = subprocess.run([sys.executable, str(SCRIPT), "job"], env=env,
                                  capture_output=True, text=True)
            for call in (root / "calls").read_text().splitlines():
                self.assertRegex(call, r"^(akagent task inspect|hc get|hc machine ls|herdr-app ls)\b")
            return done.returncode, done.stdout

    def test_shown_in_a_pane(self):
        code, out = self.run_child({"hc": {"terminal": "t1", "created_ms": 5}},
                                   {"t1": {"created_ms": 5, "state": "live"}})
        self.assertEqual(code, 0)
        self.assertIn("shown in space bots, tab lead, pane p1", out)

    def test_hidden_grandchild_resolves_to_the_pane_above(self):
        code, out = self.run_child(
            {"hc": {"terminal": "t3", "created_ms": 5}},
            {"t3": {"created_ms": 5, "state": "live", "parent": "t2"},
             "t2": {"created_ms": 4, "state": "live", "parent": "t1"}})
        self.assertEqual(code, 0)
        self.assertIn("hidden helper under t1", out)

    def test_reused_address_is_stale(self):
        code, out = self.run_child({"hc": {"terminal": "t1", "created_ms": 5}},
                                   {"t1": {"created_ms": 9, "state": "live"}})
        self.assertEqual(code, 1)
        self.assertIn("stale", out)
        self.assertNotIn("pane p1", out)

    def test_ended_terminal(self):
        code, out = self.run_child({"hc": {"terminal": "t7", "created_ms": 5}}, {})
        self.assertEqual(code, 1)
        self.assertIn("t7 unknown", out)

    def test_window_unavailable(self):
        code, out = self.run_child({"hc": {"terminal": "t1", "created_ms": 5}},
                                   {"t1": {"created_ms": 5, "state": "live"}}, listing=None)
        self.assertEqual(code, 0)
        self.assertIn("window unavailable; to look: hc attach t1", out)

    def test_same_id_on_another_machine_is_not_confused(self):
        code, out = self.run_child(
            {"host": "elsewhere", "hc": {"terminal": "t2", "created_ms": 5}},
            {"far/t2": {"created_ms": 5, "state": "live"}},
            machines=[{"name": "far", "host": "elsewhere"}])
        self.assertEqual(code, 0)
        self.assertIn("pane far/p2", out)

    def test_unreachable_host(self):
        code, out = self.run_child({"host": "elsewhere", "hc": {"terminal": "t1", "created_ms": 5}},
                                   {"t1": {"created_ms": 5, "state": "live"}})
        self.assertEqual(code, 1)
        self.assertIn("cannot reach", out)


if __name__ == "__main__":
    unittest.main()
