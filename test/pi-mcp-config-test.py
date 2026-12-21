#!/usr/bin/env python3
"""Check Pi built-in MCP config and runtime-only credential expansion."""
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PiMcpConfigTest(unittest.TestCase):
    def setUp(self):
        self.config = json.loads((ROOT / "templates/dot_pi/agent/mcp.json").read_text())

    def test_builtin_config(self):
        self.assertEqual(set(self.config), {"mcpServers"})
        self.assertEqual(set(self.config["mcpServers"]), {
            "ops-sherpa", "code-navigator-mcp", "atlassian-remote", "integrations-service",
        })
        for server in self.config["mcpServers"].values():
            self.assertTrue(server.get("enabled", True))
            self.assertEqual(server.get("exposure", "codemode"), "codemode")

    def test_atlassian_uses_native_http_and_client_oauth(self):
        self.assertEqual(self.config["mcpServers"]["atlassian-remote"],
                         {"url": "https://mcp.atlassian.com/v2/mcp"})

    def test_code_navigator_uses_company_index_and_env_credentials(self):
        server = self.config["mcpServers"]["code-navigator-mcp"]
        self.assertEqual(server["command"], "uvx")
        self.assertEqual(server["args"], [
            "--default-index", "https://packages.atlassian.com/pypi/pypi/simple",
            "--from", "atlassian-code-navigator-mcp", "code-navigator-mcp",
        ])
        self.assertEqual(server["env"], {
            "CODE_NAVIGATOR_EMAIL": "${ATLASSIAN_EMAIL}",
            "CODE_NAVIGATOR_API_KEY": "${CODE_NAVIGATOR_API_KEY}",
        })


if __name__ == "__main__":
    unittest.main()
