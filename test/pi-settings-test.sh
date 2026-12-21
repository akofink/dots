#!/usr/bin/env bash

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
python3 - "$repo_root/templates/dot_pi/agent/settings.json" <<'PY'
import json
from pathlib import Path
import sys

with open(sys.argv[1], encoding="utf-8") as settings_file:
    settings = json.load(settings_file)

assert settings["theme"] == "solarized-light/solarized-dark"
agent = Path(sys.argv[1]).parent
for mode, name in zip(("light", "dark"), settings["theme"].split("/")):
    theme = json.loads((agent / "themes" / f"{name}.json").read_text())
    palette = json.loads((agent.parents[2] / "herdr/themes" / f"{name}.json").read_text())
    assert (theme["name"], theme["appearance"]) == (name, mode)
    colors = {key: theme["vars"].get(value, value) for key, value in theme["colors"].items()}
    assert colors["text"] == palette["foreground"]
    assert colors["userMessageBg"] == palette["selection"]
    assert theme["vars"][theme["export"]["pageBg"]] == palette["background"]
    assert colors["accent"] == palette["ansi"][4]
    assert all(value.startswith("#") and len(value) == 7 for value in colors.values())

assert settings["defaultProvider"] == "openai-codex"
assert settings["defaultModel"] == "gpt-6.2-sol"
assert settings["defaultThinkingLevel"] == "low"
# Preserve terminal scrollback and keep Pi's built-in MCP enabled.
assert settings["tuiMode"] == "regular"
assert "-builtin:mcp" not in settings.get("extensions", [])
assert not any("pi-mcp-adapter" in str(package) for package in settings["packages"])
assert "npm:pi-web-search@1.6.0" in settings["packages"]
assert "./extensions/hide-cost-footer.ts" in settings["extensions"]
assert "./extensions/pi-event-monitor.ts" in settings["extensions"]
monitor_package = next(
    package for package in settings["packages"]
    if isinstance(package, dict) and package["source"] == "git:github.com/Helmi/pi-event-monitor@v0.1.0"
)
assert monitor_package["extensions"] == []
assert settings["retry"] == {
    "enabled": True,
    "maxRetries": 8,
    "baseDelayMs": 2000,
    "provider": {"maxRetries": 0},
}
PY

rg -q 'MACHINE_CLASS.*personal' "$repo_root/templates/dot_pi/agent/extensions/hide-cost-footer.ts"
rg -q 'catalog-price dollars misleading' "$repo_root/templates/dot_pi/agent/extensions/hide-cost-footer.ts"
rg -q 'hide-cost-footer.ts' "$repo_root/setup/llm.sh"

node "$repo_root/test/pi-solarized.mjs"

printf 'pi-settings-test: ok\n'
