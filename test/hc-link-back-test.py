#!/usr/bin/env python3
"""bin/hc-link-back.py against faked machines: what it adds, what it leaves alone and what it never asks."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("hc_link_back", REPO / "bin/hc-link-back.py")
assert spec and spec.loader
link = importlib.util.module_from_spec(spec)
spec.loader.exec_module(link)


class Fake:
    """This machine ("here") and one it connects to ("far")."""

    def __init__(self):
        self.far_class = "personal"
        self.far_machines: list[str] = []  # hc ids far connects to
        self.ssh_errors: dict[str, str] = {}
        self.reaches = {"me@here.home.arpa"}
        self.calls: list[tuple[str, ...]] = []
        self.old = False

    def run(self, *argv, timeout=30):
        self.calls.append(argv)
        if argv[:2] == ("hc", "machine"):
            return 0, json.dumps({"machines": [{"id": "far-id", "name": "far", "state": "connected",
                                                "target": "me@far.tail.example"}]}), ""
        if argv[:3] == ("hc", "server", "status"):
            return 0, json.dumps({"core": {"id": "here-id"}}), ""
        remote = argv[argv.index("--") + 1:]
        if remote[:3] == ("sh", "-c", link.THERE):
            if self.old:
                return 127, "", "no such file"
            return 0, json.dumps({"class": self.far_class, "machines": self.far_machines}), ""
        if remote[0] == "ssh":
            target = remote[-2]
            if target in self.reaches:
                return 0, json.dumps({"core": {"id": "here-id"}}), ""
            return 255, "", self.ssh_errors.get(target, "ssh: Could not resolve hostname\n")
        if remote[:3] == ("hc", "machine", "add"):
            self.far_machines.append("here-id")
            return 0, "", ""
        raise AssertionError(argv)

    def remote(self, word):
        return [c for c in self.calls if "--" in c and c[c.index("--") + 1] == word]


class LinkBack(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)
        (self.state / "herdr-core/default").mkdir(parents=True)
        (self.state / "herdr-core/default/machines.json").write_text("{}")
        self.fake = Fake()
        for patch in (mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name, "MACHINE_CLASS": "personal"}),
                      mock.patch.object(link, "run", self.fake.run),
                      mock.patch.object(link.getpass, "getuser", lambda: "me"),
                      mock.patch.object(link.socket, "gethostname", lambda: "here.lan"),
                      mock.patch.object(link.socket, "getfqdn", lambda: "here.lan")):
            patch.start()
            self.addCleanup(patch.stop)

    def check(self, *args):
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            self.assertEqual(link.main(list(args)), 0)
        return said.getvalue()

    def test_adds_the_link_once_ssh_already_works(self):
        self.assertIn("added the link back on far: me@here.home.arpa", self.check())
        add = self.fake.remote("hc")
        self.assertEqual([c[-6:] for c in add], [("hc", "machine", "add", "me@here.home.arpa", "--name", "here")])
        for call in self.fake.remote("ssh"):
            self.assertIn("BatchMode=yes", call)
            self.assertIn("StrictHostKeyChecking=yes", call)

    def test_a_removed_link_is_not_added_again(self):
        self.fake.far_machines = ["here-id"]
        self.assertEqual(self.check(), "")
        self.fake.far_machines = []
        self.fake.calls.clear()
        self.assertEqual(self.check("--retry"), "")
        self.assertEqual(self.fake.calls, [("hc", "machine", "ls", "--json")])

    def test_a_machine_that_asked_is_known_to_be_linked_before_any_check_here(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(link.main(["--facts", "far-id"]), 0)
        self.assertEqual(json.loads(out.getvalue()), {"class": "personal", "machines": ["far-id"]})
        # far connects here; the operator then removed far's link to here, so it is not added back.
        self.fake.calls.clear()
        self.assertEqual(self.check("--retry"), "")
        self.assertEqual(self.fake.calls, [("hc", "machine", "ls", "--json")])

    def test_retry_rechecks_a_pair_left_apart(self):
        self.fake.far_class = "work"
        self.assertIn("not linked", self.check())
        self.fake.far_class = "personal"
        self.assertEqual(self.check(), "")
        self.assertIn("added the link back", self.check("--retry"))

    def test_tries_the_domains_of_machines_added_here(self):
        self.fake.reaches = {"me@here.tail.example"}
        self.assertIn("me@here.tail.example", self.check())

    def test_says_what_is_missing_and_retries_a_day_later(self):
        self.fake.reaches = set()
        self.fake.ssh_errors["me@here"] = "Host key verification failed.\n"
        said = self.check()
        self.assertIn("me@here: Host key verification failed.", said)
        self.assertEqual(self.fake.remote("hc"), [])
        self.fake.calls.clear()
        self.assertEqual(self.check(), "")
        self.assertEqual(self.fake.calls, [("hc", "machine", "ls", "--json")])
        self.assertIn("no link back added", self.check("--retry"))
        with mock.patch.object(link.time, "time", lambda: 10 ** 10):
            self.assertIn("no link back added", self.check())

    def test_another_machine_of_that_name_is_not_added(self):
        def other(*argv, timeout=30):
            if "ssh" in argv:
                return 0, json.dumps({"core": {"id": "someone-else"}}), ""
            return self.fake.run(*argv)
        with mock.patch.object(link, "run", other):
            self.assertIn("another machine answered", self.check())
        self.assertEqual(self.fake.remote("hc"), [])

    def test_work_and_personal_stay_apart(self):
        for here, far in (("work", "personal"), ("personal", "work"), ("work", "agent")):
            with self.subTest(here=here, far=far), mock.patch.dict(os.environ, {"MACHINE_CLASS": here}):
                (self.state / "dots/hc-link-back.json").unlink(missing_ok=True)
                self.fake.calls.clear()
                self.fake.far_class = far
                self.assertIn("not linked", self.check())
                self.assertEqual(self.fake.remote("ssh") + self.fake.remote("hc"), [])

    def test_an_unknown_class_or_old_dots_links_nothing(self):
        self.fake.far_class = ""
        self.assertIn("cannot tell", self.check())
        self.fake.old = True
        self.assertIn("run syncdots there", self.check("--retry"))
        self.assertEqual(self.fake.remote("ssh") + self.fake.remote("hc"), [])

    def test_the_other_machine_is_asked_through_its_syncdots_link(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / ".local/bin").mkdir(parents=True)
            (home / ".local/bin/syncdots").symlink_to(REPO / "bin/dots-sync.sh")
            done = subprocess.run(["sh", "-c", link.THERE, "hc-link-back", "--help"], capture_output=True, text=True,
                                  env={"HOME": folder, "PATH": os.environ["PATH"]}, check=False)
        self.assertEqual((done.returncode, "hc-link-back [--retry]" in done.stderr), (0, True), done.stderr)

    def test_no_machines_added_means_no_hc_call(self):
        (self.state / "herdr-core/default/machines.json").unlink()
        self.assertEqual(self.check(), "")
        self.assertEqual(self.fake.calls, [])


if __name__ == "__main__":
    unittest.main()
