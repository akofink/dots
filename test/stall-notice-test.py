#!/usr/bin/env python3
"""bin/stall-notice against a fake akagent and coordinator route. Nothing reaches a real inbox."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

SCRIPT = Path(__file__).resolve().parent.parent / "bin/stall-notice"

FAKE_AKAGENT = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
state = Path(os.environ["FAKE"])
args = sys.argv[1:]
if args[:2] == ["task", "inspect"]:
    tasks = json.loads((state / "tasks.json").read_text())
    print(json.dumps(tasks.get(args[2], {})))
    sys.exit(0 if args[2] in tasks else 1)
if (state / "send-fails").exists():
    print('{"error":{"category":"internal"}}')
    sys.exit(1)
sent = dict(zip(args[2::2], args[3::2]))
file = state / ("message-" + sent["--id"])
if file.exists() and json.loads(file.read_text()) != sent:
    print('{"error":{"category":"conflict"}}')
    sys.exit(1)
file.write_text(json.dumps(sent))
'''
FAKE_WORKFLOW = '''import os, pathlib
print(pathlib.Path(os.environ["FAKE"], "route.json").read_text())
'''

with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    tool = root / "notes/agents/skills/agent-orchestrator/scripts/agent-workflow"
    tool.parent.mkdir(parents=True)
    tool.write_text(FAKE_WORKFLOW)
    (root / "bin").mkdir()
    (root / "bin/akagent").write_text(FAKE_AKAGENT)
    (root / "bin/akagent").chmod(0o755)
    env = {**os.environ, "FAKE": temporary, "NOTES_REPO": str(root / "notes"),
           "XDG_STATE_HOME": str(root / "state"),
           "PATH": f"{root / 'bin'}:{os.environ['PATH']}"}

    def route(domain):
        value = None if domain is None else {"domain": domain, "address": "workflow:v1:primary"}
        (root / "route.json").write_text(json.dumps({"route": value}))

    def tell(*rows):
        return subprocess.run([str(SCRIPT), json.dumps(rows)], env=env, capture_output=True, text=True).returncode

    def messages():
        return sorted((json.loads(f.read_text()) for f in root.glob("message-*")), key=lambda m: m["--text"])

    (root / "tasks.json").write_text(json.dumps({
        "child": {"task": {"title": "A  child", "metadata": {"supervision.child-01": json.dumps({"parent_task": "lead"})}}},
        "mine": {"task": {}, "executions": [{"session_references": [{"session_id": "s1"}]}]},
    }))
    row = {"task_id": "child", "kind": "execution_gone", "detail": "child-01 no_live_pane", "last_activity": "t1"}

    route(None)
    assert tell(row) == 3 and not messages(), "sent without a primary"
    (root / "route.json").write_text("not json")
    assert tell(row) == 3 and not messages(), "sent on an unreadable route"

    route("interactive:s1")
    assert tell(row) == 0
    [message] = messages()
    assert message["--to"] == "workflow:v1:primary" and message["--from"].startswith("stall-notice:")
    for part in ("its terminal is gone", "Task: child (A child)", "child-01", "Parent: lead", "ask that lead first"):
        assert part in message["--text"], part

    assert tell({**row, "detail": "child-01 hc_terminal_ended"}) == 0 and len(messages()) == 1, "reworded stall"
    assert tell({**row, "last_activity": "t2"}) == 0 and len(messages()) == 2, "a stall that came back"

    # A task the interactive primary began itself, for a built-in subagent, is still told.
    assert tell({"task_id": "mine", "kind": "no_open_execution", "detail": "", "last_activity": "t1"}) == 0
    assert len(messages()) == 3, "a task the primary began was left out"
    route("lead")
    assert tell({"task_id": "lead", "kind": "idle", "detail": "", "last_activity": "t1"}) == 0
    assert len(messages()) == 3, "told the primary about itself"

    (root / "send-fails").touch()
    assert tell({**row, "last_activity": "t3"}) == 3, "a failed send must be tried again"
    logged = (root / "state/dots-herdr/stall-notice.log").read_text()
    for part in ("no usable primary", "sent stall-", "own task", "child execution_gone: send failed, exit 1"):
        assert part in logged, part
print("ok")
