#!/usr/bin/env python3
"""The Go version dots installs must agree everywhere it is named, and be new enough to build akagent-cli.

akagent-cli's go.mod requires Go 1.26.12 or later (older net/http has known vulnerabilities), so a host's
first `akagent update` fails on an older toolchain. The three copies below must stay in step.
"""
import re
import unittest
from pathlib import Path

DOTS = Path(__file__).resolve().parent.parent
COPIES = {
    "setup/go.sh": r'GO_VERSION="\$\{GO_VERSION:-([0-9.]+)\}"',
    "bin/cloud-lib.sh": r'local version=\$\{GO_VERSION:-([0-9.]+)\}',
    "bin/cloud-scratch-setup.sh": r'version=\$\{GO_VERSION:-([0-9.]+)\}',
}
MINIMUM = (1, 26, 12)


def versions_found():
    found = {}
    for path, pattern in COPIES.items():
        match = re.search(pattern, (DOTS / path).read_text())
        if match is None:
            raise AssertionError(f"no Go version found in {path}")
        found[path] = match.group(1)
    return found


class GoVersionTest(unittest.TestCase):
    def test_every_copy_names_the_same_version(self):
        found = versions_found()
        self.assertEqual(len(set(found.values())), 1, f"Go versions disagree: {found}")

    def test_version_can_build_akagent_cli(self):
        version = next(iter(versions_found().values()))
        parsed = tuple(int(part) for part in version.split("."))
        self.assertGreaterEqual(parsed, MINIMUM, f"Go {version} is older than {'.'.join(map(str, MINIMUM))}")


if __name__ == "__main__":
    unittest.main()
