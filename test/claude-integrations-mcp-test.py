#!/usr/bin/env python3
"""Check the Claude user-scope integrations-service MCP sync derived from the Pi template."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FAKE_CLAUDE = """#!/usr/bin/env bash
# Minimal stand-in for `claude mcp add-json|remove --scope user`, recording to $HOME/.claude.json.
f="$HOME/.claude.json"; [[ -f "$f" ]] || echo '{}' > "$f"
echo "$*" >> "$HOME/calls"
case "$2" in
  add-json) jq --argjson v "$6" --arg n "$5" '.mcpServers[$n] = $v' "$f" > "$f.t" ;;
  remove) jq --arg n "$5" 'del(.mcpServers[$n])' "$f" > "$f.t" ;;
esac && mv "$f.t" "$f"
"""


def functions():
    text = (ROOT / "setup/llm.sh").read_text()
    start = text.index("claude_integrations_service_config() {")
    end = text.index("# The file or its directory is a symlink", start)
    return text[start:end]


class ClaudeIntegrationsMcpTest(unittest.TestCase):
    def run_sync(self, home, machine_class):
        bindir = Path(home) / "bin"
        bindir.mkdir(exist_ok=True)
        (bindir / "claude").write_text(FAKE_CLAUDE)
        (bindir / "claude").chmod(0o755)
        script = functions() + "\nfatal() { echo \"$*\" >&2; exit 1; }\nsync_claude_integrations_service\n"
        env = {**os.environ, "HOME": home, "DOTS_REPO": str(ROOT), "MACHINE_CLASS": machine_class,
               "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}
        subprocess.run(["bash", "-c", script], env=env, check=True, capture_output=True, text=True)
        claude_json = Path(home) / ".claude.json"
        servers = json.loads(claude_json.read_text()).get("mcpServers", {}) if claude_json.exists() else {}
        calls = Path(home) / "calls"
        return servers, (calls.read_text().splitlines() if calls.exists() else [])

    def test_generated_from_pi_template_with_env_references(self):
        pi = json.loads((ROOT / "templates/dot_pi/agent/mcp.json").read_text())["mcpServers"]["integrations-service"]
        with tempfile.TemporaryDirectory() as home:
            servers, _ = self.run_sync(home, "work")
            self.assertEqual(servers["integrations-service"], {"type": "http", "url": pi["url"], "headers": pi["headers"]})
            for value in pi["headers"].values():
                self.assertTrue(value == "rovo" or re.fullmatch(r"\$\{[A-Z_]+\}", value), value)

    def test_work_sync_is_idempotent_and_replaces_drift(self):
        with tempfile.TemporaryDirectory() as home:
            self.run_sync(home, "work")
            _, calls = self.run_sync(home, "work")
            self.assertEqual(len(calls), 1)
            Path(home, ".claude.json").write_text(json.dumps({"mcpServers": {"integrations-service": {"type": "http", "url": "https://example.invalid"}}}))
            servers, calls = self.run_sync(home, "work")
            self.assertEqual(len(calls), 3)
            self.assertEqual(servers["integrations-service"]["url"], "https://api.atlassian.com/rovodev/v3/mcp/integrations")

    def test_non_work_removes_only_generated_entry(self):
        with tempfile.TemporaryDirectory() as home:
            self.run_sync(home, "work")
            servers, _ = self.run_sync(home, "personal")
            self.assertNotIn("integrations-service", servers)
        with tempfile.TemporaryDirectory() as home:
            custom = {"type": "http", "url": "https://example.invalid"}
            Path(home, ".claude.json").write_text(json.dumps({"mcpServers": {"integrations-service": custom}}))
            servers, calls = self.run_sync(home, "personal")
            self.assertEqual(servers["integrations-service"], custom)
            self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
