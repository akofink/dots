#!/usr/bin/env python3
"""Fresh setup and one-way upgrades in scratch homes, with no network or real clients."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

try:
    import tomllib
except ModuleNotFoundError:  # macOS's own python3 is 3.9
    print("retire-llm-routes-test: skipped, tomllib needs Python 3.11+")
    sys.exit(0)


ROOT = Path(__file__).resolve().parents[1]
MIGRATE = ROOT / "bin/retire-llm-routes.py"
DEFAULTS = '''# BEGIN dots ai-proxy defaults
# dots ai-proxy original: model = "previous"
# dots ai-proxy original: model_provider = "local"
model = "gpt-6.2-sol"
model_provider = "internal-ai-proxy"
# END dots ai-proxy defaults
'''
PROVIDER = '''# BEGIN dots ai-proxy provider
[model_providers.internal-ai-proxy]
name = "Internal AI Proxy"
base_url = "https://example.invalid/v1"
wire_api = "responses"
[model_providers.internal-ai-proxy.auth]
command = "/fixture/helper"
args = ["--base-url", "https://example.invalid"]
timeout_ms = 35000
'''
OTHER = '''[model_providers.local]
name = "personal"
'''
STATE = '''[hooks.state."fixture:stop:0:0"]
trusted_hash = "fixture" # café\u2028# END dots ai-proxy provider
[projects."/personal"]
trust_level = "trusted"
'''
END = "# END dots ai-proxy provider\n"


class Upgrade(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.bin = self.home / ".local/bin"
        self.agent = self.home / ".pi/agent"
        self.pi = self.agent / "settings.json"
        self.claude = self.home / ".claude/settings.json"
        self.codex = self.home / ".codex/config.toml"
        self.origin = self.home / ".config/dots/pi-work-proxy-url"
        for directory in (self.bin, self.agent / "bin", self.agent / "extensions", self.claude.parent,
                          self.codex.parent, self.origin.parent):
            directory.mkdir(parents=True)
        self.env = dict(HOME=str(self.home), DOTS_REPO=str(ROOT), NOTES_REPO=str(self.home / "absent"),
                        DOTS_BACKUP_DIR=str(self.home / "backups"), ENV_SETUP_COMPLETE="1", MACHINE_CLASS="work",
                        PATH=f"{self.bin}:{os.environ['PATH']}", DOTS_WORK_AI_PROXY_DEFAULTS="1")
        (self.agent / "install").mkdir()
        (self.agent / "install/managed-install.json").write_text("{}")
        for path in [self.agent / "bin/pi", *(self.bin / name for name in ("claude", "codex", "curl", "npm", "npx"))]:
            path.write_text("#!/bin/sh\nexit 0\n")
            path.chmod(0o700)
        helper = self.bin / "internal-ai-proxy-api-key-helper"
        helper.write_text('#!/bin/sh\ntouch "$HOME/invoked"\nexit 1\n')
        helper.chmod(0o700)

    def setup(self, full=False, sourced=False, **extra):
        command = ["bash", "-e", str(ROOT / "setup/llm.sh")]
        if sourced:
            command = ["bash", "-e", "-c", 'source "$DOTS_REPO/setup/llm.sh"']
        result = subprocess.run(command, env=dict(self.env, LLM_LINK_ONLY=str(int(not full)), **extra),
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.home / "invoked").exists())

    def test_clean_work_install_ignores_old_opt_in(self):
        self.setup(full=True)
        self.assertEqual((self.bin / "pi").readlink(), self.agent / "bin/pi")
        self.assertFalse(os.path.lexists(self.bin / "ai-proxy"))
        self.assertEqual(json.loads(self.pi.read_bytes())["defaultProvider"], "openai-codex")
        self.assertNotIn("model_provider", tomllib.loads(self.codex.read_text()))
        self.assertNotIn("apiKeyHelper", json.loads(self.claude.read_bytes()))
        self.assertFalse((self.agent / "work-proxy-sessions").exists())

    def test_pi_theme_setup(self):
        # A real pi install can create settings.json before the end of setup.
        (self.agent / "bin/pi").write_text(
            '#!/bin/sh\nif [ "$1" = install ] && [ ! -e "$HOME/.pi/agent/settings.json" ]; then\n'
            '  echo "{}" > "$HOME/.pi/agent/settings.json"\nfi\n')
        self.setup(full=True)
        template = ROOT / "templates/dot_pi/agent"
        self.assertEqual(self.pi.read_bytes(), (template / "settings.json").read_bytes())
        resources = ("themes/solarized-light.json", "themes/solarized-dark.json", "extensions/solarized-herdr.js")
        for resource in resources:
            self.assertEqual((self.agent / resource).readlink(), template / resource)
            (self.agent / resource).unlink()

        # The old default and an intentional light pin are indistinguishable.
        original = b'{"theme":"light","defaultProvider":"local","extensions":["custom.js"]}'
        self.pi.write_bytes(original)
        self.setup(LLM_VERIFY_ONLY="1")
        self.assertFalse((self.agent / resources[0]).exists())
        self.setup()
        for resource in resources:
            self.assertEqual((self.agent / resource).readlink(), template / resource)
        custom = self.agent / resources[0]
        custom.unlink()
        custom.write_text("mine")
        self.setup(full=True)
        self.assertEqual(custom.read_text(), "mine")
        self.assertEqual(self.pi.read_bytes(), original)

    def test_link_sync_and_full_upgrade(self):
        for full in (False, True):
            with self.subTest(full=full):
                for name in ("ai-proxy", "pi-work-proxy", "pi-work-proxy-link", "pi"):
                    link = self.bin / name
                    link.unlink(missing_ok=True)
                    link.symlink_to(ROOT / "bin" / (name if name != "pi" else "pi-work-proxy"))
                extension = self.agent / "extensions/work-responses-proxy.ts"
                extension.symlink_to(ROOT / "pi" / extension.name)
                self.codex.write_bytes((DEFAULTS + OTHER + PROVIDER + STATE + END).encode())
                self.claude.write_text(json.dumps({"model": "claude-sonnet-5-5", "apiKeyHelper": "/fixture/helper",
                    "env": {"ANTHROPIC_BASE_URL": "https://example.invalid", "CLAUDE_CODE_GATEWAY_HINT_HEADERS": "1",
                            "HTTPS_PROXY": "preserve"}}))
                self.pi.write_text(json.dumps({"defaultProvider": "work-responses-proxy", "theme": "dark",
                    "enabledModels": ["work-responses-proxy/*", "local/*"], "httpProxy": "preserve"}))
                original = {path: b"private fixture" for path in (self.agent / "auth.json", self.codex.with_name("auth.json"),
                            self.agent / "work-proxy-sessions/history.jsonl")}
                for path, body in original.items():
                    path.parent.mkdir(exist_ok=True)
                    path.write_bytes(body)
                self.setup(LLM_VERIFY_ONLY="1")
                self.assertTrue((self.bin / "ai-proxy").is_symlink())
                self.assertIn(DEFAULTS, self.codex.read_text())
                self.setup(full=full)
                self.assertEqual((self.bin / "pi").readlink(), self.agent / "bin/pi")
                for name in ("ai-proxy", "pi-work-proxy", "pi-work-proxy-link"):
                    self.assertFalse(os.path.lexists(self.bin / name))
                self.assertFalse(os.path.lexists(extension))
                self.assertEqual(json.loads(self.pi.read_text()), dict(defaultProvider="openai-codex", theme="dark",
                                 enabledModels=["local/*"], httpProxy="preserve"))
                settings = json.loads(self.claude.read_text())
                self.assertEqual(settings["env"], {"HTTPS_PROXY": "preserve"})
                self.assertNotIn("apiKeyHelper", settings)
                self.assertNotIn("model", settings)
                marker, restored = self.codex.read_text().split("\n", 1)
                self.assertIn("remove this line to resume Codex template updates", marker)
                self.assertEqual(restored, 'model = "previous"\nmodel_provider = "local"\n' + OTHER + STATE)
                expected = marker + "\n" + restored
                self.assertEqual(self.codex.read_bytes(), expected.encode())
                self.setup(sourced=True)
                self.assertEqual(self.codex.read_bytes(), expected.encode())
                self.setup(full=True)
                self.assertEqual(self.codex.read_bytes(), expected.encode())
                self.setup(MACHINE_CLASS="personal")
                self.assertEqual(self.codex.read_bytes(), expected.encode())
                self.assertEqual({p: p.read_bytes() for p in original}, original)

    def test_restored_template_still_gets_normal_updates(self):
        self.setup(full=True)
        original = self.codex.read_text()
        model = next(line for line in original.split("\n") if line.startswith("model = "))
        defaults = DEFAULTS.replace('model = "previous"', model).replace(
            '# dots ai-proxy original: model_provider = "local"\n', '')
        self.codex.write_text(defaults + original.replace(model + "\n", "") + PROVIDER + END)
        self.setup()
        self.assertEqual(tomllib.loads(self.codex.read_text()), tomllib.loads(original))
        self.assertNotIn("keep restored settings", self.codex.read_text())
        self.setup(full=True)
        self.assertEqual(self.codex.read_text(), original)

    def test_unowned_settings_and_links_survive(self):
        (self.bin / "ai-proxy").write_text("unrelated")
        (self.bin / "pi").symlink_to(self.home / "another-pi")
        self.origin.write_text("https://custom.invalid\n")
        self.claude.write_text(json.dumps({"model": "claude-sonnet-5-5", "apiKeyHelper": "/other",
            "env": {"ANTHROPIC_BASE_URL": "https://custom.invalid", "CLAUDE_CODE_GATEWAY_HINT_HEADERS": "1"}}))
        self.codex.write_text('model_provider = "internal-ai-proxy"\n' + OTHER)
        shared = self.home / "shared"
        shared.write_text('{"defaultProvider":"work-responses-proxy"}')
        self.pi.symlink_to(shared)
        original = {p: p.read_bytes() for p in (self.claude, self.codex, shared, self.origin, self.bin / "ai-proxy")}
        self.setup()
        self.assertEqual({p: p.read_bytes() for p in original}, original)
        self.assertTrue(self.pi.is_symlink())
        self.assertEqual((self.bin / "pi").readlink(), self.home / "another-pi")

    def test_refuses_uncertain_toml_without_echoing_values(self):
        legacy = DEFAULTS + PROVIDER + END
        for text in (legacy.replace("\n", "\r\n"), DEFAULTS + PROVIDER, DEFAULTS + DEFAULTS, legacy + "[broken\n",
                     legacy.replace("timeout_ms", "custom = 1\ntimeout_ms"), 'note = """\n' + legacy + '"""\n'):
            self.codex.write_bytes((text + "# private fixture\n").encode())
            original = self.codex.read_bytes()
            result = subprocess.run([sys.executable, MIGRATE], env=self.env, check=True, capture_output=True)
            self.assertNotIn(b"private fixture", result.stdout + result.stderr)
            self.assertEqual(self.codex.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
