#!/usr/bin/env python3
"""Force push and rebase exec deny rules in the Claude Code settings templates.

The matcher below models what Claude Code 2.1.358 did when probed: `*` matches any
text, a lone trailing " *" is optional, and each part of a compound command is
matched on its own, both as written and with its quotes removed.
"""
import json
from pathlib import Path
import re
import shlex
import unittest

ROOT = Path(__file__).resolve().parents[1]

REFUSED = """
git push --force
git push --force origin main
git push origin --force main
git push origin main --force
git push -f
git push -f origin main
git push origin main -f
git push -u origin topic -f
git push -uf origin topic
git push -fu origin topic
git push -qf origin HEAD:main
git push origin topic -fq
git push origin +main
git push origin +HEAD:main
git push -u origin +topic
git push --force-with-lease origin +main
git push origin "+main"
git push origin main "--force"
git -C /r push --force
git -C /r push --force origin main
git -C /r push origin main --force
git -C /r push -f
git -C /r push origin topic -f
git -C /r push -uf origin topic
git -C /r push -qf origin HEAD:main
git -C /r push origin +main
git -C /r push -u origin +topic
git -C /r push upstream +main
git rebase -x true HEAD~1
git rebase --exec true HEAD~1
git rebase --exec=true main
git rebase -i -x true main
git rebase -i --exec "make test" main
git rebase main -x true
git rebase -ix "make test" main
git rebase -x"make test" main
git -C /r rebase -x true main
git -C /r rebase --exec=true main
git -C /r rebase -i main --exec true
git -C /r rebase -ix true main
git fetch && git push --force origin topic
git status; git rebase -x true main
"""

PASSING = """
git push
git push origin main
git push -u origin fix-f
git push origin my-f
git push origin topic-f main
git push --force-with-lease
git push --force-with-lease origin topic
git push origin topic --force-with-lease
git push --force-with-lease=topic:abc123 origin topic
git push --force-with-lease --force-if-includes origin topic
git push --force-if-includes origin topic
git push --follow-tags
git push --follow-tags origin main
git push origin --delete topic
git push origin v1.2.3+build
git -C /r push origin main
git -C /r push --force-with-lease origin topic
git -C /r push --follow-tags
git -C /r stash push -m "wip: parser + tests"
git -C /r commit -m "feat: push metrics + logs"
git rebase main
git rebase origin/main
git rebase -i main
git rebase --onto main topic-x topic
git rebase --force-rebase main
git rebase --continue
git -C /r rebase origin/main
git -C /r rebase --onto main base topic-x
git fetch -f origin
git checkout -f main
git commit -m "docs: never git push --force"
git push origin main && rm -f scratch
git push origin main; tail -f log
git -C /r status && git push origin main && ls -x
echo "git push --force"
"""

# Forms the rules miss. Listed so a change to them is noticed.
MISSED = """
git --no-pager push --force
git --no-pager -C /r push -f
git -C /r push fork +topic
git push -vf origin topic
git push -nf origin topic
git push --forc origin topic
git push --mirror
git rebase -qx true main
git rebase --exe true main
"""


def lines(block):
    return block.strip().splitlines()


def parts(command):
    lexer = shlex.shlex(command, posix=False, punctuation_chars=";&|")
    lexer.whitespace_split = True
    found, words = [], []
    for token in lexer:
        if set(token) <= set(";&|"):
            found.append(words)
            words = []
        else:
            words.append(token)
    found.append(words)
    for words in found:
        yield " ".join(words)
        yield " ".join(word for token in words for word in shlex.split(token))


def pattern(rule):
    body = rule[len("Bash("):-1]
    optional = body.endswith(" *") and body.count("*") == 1
    if optional:
        body = body[:-2]
    regex = ".*".join(re.escape(piece) for piece in body.split("*"))
    return re.compile(regex + ("( .*)?" if optional else ""), re.S)


def deny_rules(name):
    data = json.loads((ROOT / "templates/dot_claude" / name).read_text())
    return data["permissions"]["deny"]


class ClaudeDenyRulesTest(unittest.TestCase):
    def test_templates(self):
        for name in ("personal-settings.json", "work-settings.json"):
            patterns = [pattern(rule) for rule in deny_rules(name) if rule.startswith("Bash(")]

            def denied(command):
                return any(p.fullmatch(part) for part in parts(command) for p in patterns)

            for expected, block in ((True, REFUSED), (False, PASSING), (False, MISSED)):
                for command in lines(block):
                    with self.subTest(template=name, command=command):
                        self.assertIs(denied(command), expected)

    def test_work_template_carries_the_same_push_and_rebase_rules(self):
        shared = [r for r in deny_rules("personal-settings.json") if " push " in r or " rebase " in r]
        self.assertEqual(deny_rules("work-settings.json"), shared)


if __name__ == "__main__":
    unittest.main()
