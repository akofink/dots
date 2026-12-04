"""Finite interactive response-limit tests with the managed Pi and two loopback routes."""

import json
import os
import runpy
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
helpers = runpy.run_path(str(ROOT / "test/pi-work-proxy-test.py"))


class Responses(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def event(self, kind, **fields):
        data = {"type": "response." + kind, **fields}
        self.wfile.write(f"data: {json.dumps(data)}\n\n".encode())
        self.wfile.flush()

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.path == "/v1/responses" and request["model"] == helpers["MODEL"]
        self.server.requests.append(request)
        n = len(self.server.requests)
        if n == 8:
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("retry-after-ms", "3000")
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"synthetic retry"}}')
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.event("created", response={"id": f"resp_{n}"})
        if n in (9, 10):
            # Cross the real default without filling the editor or journal with generated text.
            response = {"id": f"resp_{n}", "status": "in_progress", "padding": "x" * (256 * 1024)}
            try:
                for _ in range(129):
                    self.event("in_progress", response=response)
            except (BrokenPipeError, ConnectionResetError):
                return
        call = {"type": "function_call", "name": "fixture_marker", "arguments": "",
                "id": f"fc_{n}", "call_id": f"call_{n}"}
        args = '{"value":"ok"}'
        if n in (1, 3):
            self.event("output_item.added", output_index=0, item=call)
            chunk = args if n == 1 else '{"value":"'
            self.event("function_call_arguments.delta", output_index=0, delta=chunk)
            self.server.streaming.set()
            started = time.monotonic()
            frames = 0
            try:
                while time.monotonic() - started < 5:
                    time.sleep(0.05)
                    self.event("function_call_arguments.delta", output_index=0,
                               delta=" " if n == 1 else "あ" * 24)
                    frames += 1
            except (BrokenPipeError, ConnectionResetError):
                self.server.disconnects[n] = (frames, time.monotonic() - started)
            return
        if n in (4, 6):
            self.event("output_item.done", output_index=0, item={**call, "arguments": args})
        else:
            part = {"type": "output_text", "text": "fixture recovered", "annotations": []}
            self.event("output_item.done", output_index=0, item={
                "type": "message", "id": f"msg_{n}", "role": "assistant", "content": [part]})
        if n == 4:
            self.event("incomplete", response={"status": "incomplete",
                       "incomplete_details": {"reason": "max_output_tokens"}})
        else:
            self.event("completed", response={"status": "completed", "model": request["model"]})


EXTENSION = '''
import { appendFileSync } from "node:fs";
import { setTimeout as delay } from "node:timers/promises";
import { Type } from "typebox";

export default function(pi) {
  let settled = 0;
  pi.on("resources_discover", (_event, ctx) => ctx.ui.setStatus("fixture", "fixture-ready"));
  pi.on("agent_settled", (event, ctx) => {
    appendFileSync(process.env.HOME + "/drafts", JSON.stringify(ctx.ui.getEditorText()) + "\\n");
    ctx.ui.setStatus("fixture", "settled-" + ++settled + (event.aborted ? "-aborted" : "-complete"));
  });
  pi.registerTool({
    name: "fixture_marker", label: "Fixture marker", description: "Record one valid fixture call",
    parameters: Type.Object({value: Type.String()}),
    async execute(_id, args, signal) {
      await delay(1800, undefined, {signal});
      appendFileSync(process.env.HOME + "/effects", args.value + "\\n");
      return {content: [{type: "text", text: "ok"}], details: {}};
    }
  });
}
'''


def main(managed):
    with tempfile.TemporaryDirectory() as root, ThreadingHTTPServer(
        ("127.0.0.1", 0), Responses
    ) as server, helpers["endpoint"]() as direct:
        home = Path(root)
        agent = home / ".pi/agent"
        (agent / "bin").mkdir(parents=True)
        (agent / "bin/pi").symlink_to(managed)
        helper = home / "helper"
        helpers["script"](helper, "#!/bin/sh\nprintf 'fixture-token\\n'\n")
        ext = home / "fixture.ts"
        ext.write_text(EXTENSION)
        (agent / "settings.json").write_text(json.dumps({
            "httpIdleTimeoutMs": 500,
            "retry": {"enabled": True, "provider": {"timeoutMs": 300, "maxRetries": 2}},
        }))
        (agent / "models.json").write_text(json.dumps({"providers": {"direct-fixture": {
            "baseUrl": f"http://127.0.0.1:{direct.server_port}/v1", "api": "openai-responses",
            "apiKey": "synthetic-direct", "models": [{"id": helpers["DIRECT_MODEL"]}],
        }}}))
        env = {"PATH": os.environ["PATH"], "HOME": root, "MACHINE_CLASS": "work",
               "PI_OFFLINE": "1", "TERM": "xterm-256color",
               "INTERNAL_AI_PROXY_URL": f"http://127.0.0.1:{server.server_port}",
               "INTERNAL_AI_PROXY_HELPER": str(helper)}
        server.requests, server.disconnects, server.streaming = [], {}, threading.Event()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        argv = [ROOT / "bin/pi-work-proxy", "--no-extensions", "--no-skills", "--no-context-files",
                "--no-mcp", "--no-prompt-templates", "--no-themes", "--no-approve", "--tools",
                "fixture_marker", "--thinking", "off", "-e", ext]
        effects = home / "effects"
        try:
            with helpers["Terminal"](argv, home, env) as tty:
                tty.expect("fixture-ready")

                def enter(text, expect):
                    tty.output.clear()
                    tty.send(text + "\r")
                    tty.expect(expect)

                enter("/proxy-budget", "900000 ms, 33554432 event bytes")
                enter("/proxy-budget 2147483648 0", "Use /proxy-budget")
                enter("/proxy-budget 1400 0", "1400 ms, unlimited event bytes")
                tty.send("synthetic deadline\r")
                until = time.monotonic() + 8
                while not server.streaming.is_set():
                    assert time.monotonic() < until, tty.transcript()
                    tty.read(0.05)
                tty.send("queued steering\r")
                tty.expect("Steering: queued steering")
                tty.send("queued follow-up\x1b\r")
                tty.expect("Follow-up: queued follow-up")
                tty.send("unfinished draft")
                tty.expect("settled-1-aborted")
                tty.expect("1400 ms limit")
                draft = json.loads((home / "drafts").read_text().splitlines()[0])
                assert draft == "queued steering\n\nqueued follow-up\n\nunfinished draft", draft
                assert len(server.requests) == 1 and not effects.exists()
                enter("", "settled-2-complete")
                inputs = server.requests[1]["input"]
                assert any(part.get("text") == draft for item in inputs if item.get("role") == "user"
                           for part in item["content"])

                enter("/proxy-budget 0 1000", "unlimited ms, 1000 event bytes")
                enter("synthetic bytes", "settled-3-aborted")
                tty.expect("1000 event-byte limit")
                assert len(server.requests) == 3 and not effects.exists()
                enter("/proxy-budget 1400 0", "1400 ms, unlimited event bytes")
                enter("synthetic truncated", "settled-4-complete")
                assert len(server.requests) == 5 and not effects.exists()
                enter("synthetic valid tool", "settled-5-complete")
                assert len(server.requests) == 7 and effects.read_text() == "ok\n"
                enter("synthetic retry", "settled-6-aborted")
                tty.expect("1400 ms limit")
                assert len(server.requests) == 8

                enter("/proxy-budget 0 1", "unlimited ms, 1 event bytes")
                enter("/model direct-fixture/" + helpers["DIRECT_MODEL"], "Model: " + helpers["DIRECT_MODEL"])
                enter("synthetic direct control", "settled-7-complete")
                assert len(direct.requests) == 1 and len(server.requests) == 8
                enter("/model work-responses-proxy/" + helpers["MODEL"], "Model: " + helpers["MODEL"])
                enter("/proxy-budget off", "Work proxy budget off.")
                enter("synthetic recovery", "settled-8-complete")
                tty.send("\x04")
                tty.finish()
            # A fresh session applies the default to its first prompt without a command.
            with helpers["Terminal"]([*argv, "--no-session", "synthetic default"], home, env) as tty:
                tty.expect("33554432 event-byte limit")
                tty.expect("settled-1-aborted")
                tty.send("\x04")
                tty.finish()
        finally:
            server.shutdown()
            thread.join()
        assert len(server.requests) == 10 and effects.read_text() == "ok\n"
        assert set(server.disconnects) == {1, 3}, server.disconnects
        frames, duration = server.disconnects[1]
        assert frames >= 8 and 0.5 < duration < 3, (frames, duration)
        (session,) = (agent / "work-proxy-sessions").glob("*.jsonl")
        entries = [json.loads(line) for line in session.read_text().splitlines()]
        reasons = [e["message"]["stopReason"] for e in entries if
                   e["type"] == "message" and e["message"]["role"] == "assistant"]
        assert reasons == ["aborted", "stop", "aborted", "length", "stop", "toolUse", "stop",
                           "aborted", "stop", "stop"], reasons
        print("pi-work-proxy-budget: ok")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
