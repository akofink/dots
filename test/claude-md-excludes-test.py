#!/usr/bin/env python3
"""Claude settings must stop scratch clones under ~/dev task tmp/ from auto-loading guidance.

Claude Code matches `claudeMdExcludes` against absolute paths. This checks the merged settings
with the globstar subset the templates use (`**/` and `/**`); the same patterns were also checked
against real Claude Code 2.1.353.
"""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

CLONES = [
    "/home/u/dev/repos/notes/tmp/clone/CLAUDE.md",
    "/home/u/dev/repos/sandbox/x/tmp/clone/.claude/CLAUDE.md",
    "/home/u/dev/worktrees/r/s/tmp/a/b/.claude/rules/x.md",
    "/Users/u/dev/workspaces/20260101-x/tmp/clone/AGENTS.md",
    "/home/u/dev/sandbox/x/tmp/CLAUDE.local.md",
]
CHECKOUTS = [
    "/home/u/.claude/CLAUDE.md",
    "/home/u/dev/AGENTS.md",
    "/home/u/dev/repos/notes/CLAUDE.md",
    "/home/u/dev/worktrees/r/tmp-fix/CLAUDE.md",
    "/home/u/dev/worktrees/r/s/.claude/rules/x.md",
    "/tmp/scratch/CLAUDE.md",
    "/tmp/x/checkout/sub/CLAUDE.md",
]


def regex(pattern):
    escaped = re.escape(pattern).replace(r"\*\*/", "(?:.*/)?").replace(r"/\*\*", "/.*")
    assert r"\*" not in escaped, f"unsupported glob in {pattern}"
    return re.compile(escaped)


class ClaudeMdExcludesTest(unittest.TestCase):
    def test_both_templates_exclude_clones_and_keep_checkouts(self):
        for name in ("personal", "work"):
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                settings = Path(folder) / "settings.json"
                subprocess.run([sys.executable, str(ROOT / "bin/claude-work-settings.py"), "apply",
                                str(ROOT / f"templates/dot_claude/{name}-settings.json"), str(settings)],
                               check=True, capture_output=True)
                patterns = [regex(p) for p in json.loads(settings.read_text()).get("claudeMdExcludes", [])]
                excluded = lambda path: any(p.fullmatch(path) for p in patterns)
                self.assertEqual([p for p in CLONES if not excluded(p)], [])
                self.assertEqual([p for p in CHECKOUTS if excluded(p)], [])


if __name__ == "__main__":
    unittest.main()
