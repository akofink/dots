#!/usr/bin/env python3
"""Fail when tracked CLI settings or rules hold something shaped like a credential.

"Don't ask again" can copy a token into an allow rule, and this repository is public.
Findings name the file, line and shape, never the matched text. The planted values are
assembled at run time so that no token-shaped string is ever committed here.
"""
from pathlib import Path
import re
import tempfile
import unittest

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
SCANNED = ("dot_claude", "dot_codex", "dot_pi")
SHAPES = {
    "Anthropic key": r"sk-ant-[A-Za-z0-9_-]{20,}",
    "OpenAI key": r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{32,}",
    "GitHub token": r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})",
    "AWS access key ID": r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b",
    "Google API key": r"\bAIza[0-9A-Za-z_-]{35}",
    "Slack token": r"\bxox[abposr]-[0-9A-Za-z-]{10,}",
    "Atlassian token": r"\bATATT3[A-Za-z0-9_=-]{20,}",
    "npm token": r"\bnpm_[A-Za-z0-9]{36}",
    "JSON web token": r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}",
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "bearer value": r"\bBearer\s+[A-Za-z0-9._~+/=-]{20,}",
    "secret assignment": r"(?i)(?:token|secret|passw(?:or)?d|api_?key)[\"']?\s*[=:]\s*[\"']?(?![$<{/])(?=[A-Za-z_+-]*[0-9])[A-Za-z0-9_+-]{16,}",
}


def scan(root):
    """Return "path:line: shape" for every credential-shaped string under the scanned directories."""
    findings = []
    for directory in SCANNED:
        for path in sorted((root / directory).rglob("*")):
            if not path.is_file():
                continue
            lines = path.read_text(errors="replace").splitlines()
            for number, line in enumerate(lines, 1):
                findings += [
                    f"{path.relative_to(root)}:{number}: {name}"
                    for name, shape in SHAPES.items()
                    if re.search(shape, line)
                ]
    return findings


def planted():
    """One fake value per shape, joined here so the source never matches."""
    body = "Fake0" * 12
    return {
        "Anthropic key": "sk-" + "ant-" + body,
        "OpenAI key": "sk-" + "proj-" + body,
        "GitHub token": "gh" + "p_" + body,
        "AWS access key ID": "AK" + "IA" + "FAKE0" * 3 + "F",
        "Google API key": "AI" + "za" + body[:35],
        "Slack token": "xo" + "xb-" + body,
        "Atlassian token": "ATA" + "TT3" + body,
        "npm token": "np" + "m_" + body[:36],
        "JSON web token": ".".join(["ey" + "J" + body, "ey" + "J" + body, body]),
        "private key": "-----BEGIN " + "PRIVATE KEY-----",
        "bearer value": "Bear" + "er " + body,
        "secret assignment": "API_" + "KEY=" + body,
    }


class SecretsScanTest(unittest.TestCase):
    def test_tracked_settings_hold_no_credentials(self):
        for directory in SCANNED:
            self.assertTrue(any((TEMPLATES / directory).rglob("*")), directory)
        self.assertEqual(scan(TEMPLATES), [])

    def test_each_planted_fake_is_found_without_echoing_it(self):
        self.assertEqual(set(planted()), set(SHAPES))
        for name, value in planted().items():
            with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                rules = Path(directory) / "dot_codex" / "rules"
                rules.mkdir(parents=True)
                (rules / "x.rules").write_text(f'prefix_rule(pattern=["curl", "{value}"])\n')
                findings = scan(Path(directory))
                self.assertIn(f"dot_codex/rules/x.rules:1: {name}", findings)
                self.assertNotIn(value, "\n".join(findings))


if __name__ == "__main__":
    unittest.main()
