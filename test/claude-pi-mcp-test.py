#!/usr/bin/env python3
"""Check the Claude user-scope Pi-template MCP server sync derived from the Pi template."""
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
    start = text.index("claude_pi_mcp_server_config() {")
    end = text.index("# The file or its directory is a symlink", start)
    return text[start:end]


def pi_servers():
    return json.loads((ROOT / "templates/dot_pi/agent/mcp.json").read_text())["mcpServers"]


SYNCED = ("integrations-service", "ops-sherpa", "code-navigator-mcp")


class ClaudePiMcpTest(unittest.TestCase):
    def run_sync(self, home, machine_class):
        bindir = Path(home) / "bin"
        bindir.mkdir(exist_ok=True)
        (bindir / "claude").write_text(FAKE_CLAUDE)
        (bindir / "claude").chmod(0o755)
        script = functions() + "\nfatal() { echo \"$*\" >&2; exit 1; }\nsync_claude_pi_mcp_servers\n"
        env = {**os.environ, "HOME": home, "DOTS_REPO": str(ROOT), "MACHINE_CLASS": machine_class,
               "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}
        subprocess.run(["bash", "-c", script], env=env, check=True, capture_output=True, text=True)
        claude_json = Path(home) / ".claude.json"
        servers = json.loads(claude_json.read_text()).get("mcpServers", {}) if claude_json.exists() else {}
        calls = Path(home) / "calls"
        return servers, (calls.read_text().splitlines() if calls.exists() else [])

    def test_generated_from_pi_template_with_env_references(self):
        pi = pi_servers()
        with tempfile.TemporaryDirectory() as home:
            servers, _ = self.run_sync(home, "work")
            self.assertEqual(set(servers), set(SYNCED))
            i = pi["integrations-service"]
            self.assertEqual(servers["integrations-service"], {"type": "http", "url": i["url"], "headers": i["headers"]})
            for value in i["headers"].values():
                self.assertTrue(value == "rovo" or re.fullmatch(r"\$\{[A-Z_]+\}", value), value)
            o = pi["ops-sherpa"]
            self.assertEqual(servers["ops-sherpa"], {"type": "stdio", "command": o["command"], "args": o["args"], "env": o["env"]})
            for key, value in o["env"].items():
                self.assertTrue(re.fullmatch(r"\$\{%s\}" % key, value) or not value.startswith("$"), key)
            c = pi["code-navigator-mcp"]
            self.assertEqual(servers["code-navigator-mcp"], {"type": "stdio", "command": c["command"], "args": c["args"], "env": c["env"]})

    def test_atlassian_remote_is_not_registered(self):
        with tempfile.TemporaryDirectory() as home:
            servers, _ = self.run_sync(home, "work")
            self.assertNotIn("atlassian-remote", servers)

    def test_work_sync_is_idempotent_and_replaces_drift(self):
        with tempfile.TemporaryDirectory() as home:
            self.run_sync(home, "work")
            _, calls = self.run_sync(home, "work")
            self.assertEqual(len(calls), 3)
            claude_json = Path(home, ".claude.json")
            data = json.loads(claude_json.read_text())
            data["mcpServers"]["ops-sherpa"] = {"type": "stdio", "command": "false"}
            claude_json.write_text(json.dumps(data))
            servers, calls = self.run_sync(home, "work")
            self.assertEqual(len(calls), 5)
            self.assertEqual(servers["ops-sherpa"]["command"], "npx")

    def test_non_work_removes_only_generated_entries(self):
        with tempfile.TemporaryDirectory() as home:
            self.run_sync(home, "work")
            servers, _ = self.run_sync(home, "personal")
            self.assertEqual(servers, {})
        with tempfile.TemporaryDirectory() as home:
            custom = {"type": "stdio", "command": "custom"}
            Path(home, ".claude.json").write_text(json.dumps({"mcpServers": {n: custom for n in SYNCED}}))
            servers, calls = self.run_sync(home, "personal")
            self.assertEqual(servers, {n: custom for n in SYNCED})
            self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
