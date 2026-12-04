"""Interactive proxy retry and response-limit tests with managed Pi and loopback routes."""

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
        self.server.arrivals.append(time.monotonic())
        self.server.auth.append(self.headers.get("Authorization"))
        n = len(self.server.requests)
        if n in (12, 13, 21):
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("retry-after-ms", "3000")
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"synthetic retry"}}')
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            self.respond(n, request["model"])
        except (BrokenPipeError, ConnectionResetError):
            pass

    def respond(self, n, model):
        self.event("created", response={"id": f"resp_{n}"})
        if n in (18, 19):
            # Cross the real default without filling the editor or journal with generated text.
            response = {"id": f"resp_{n}", "status": "in_progress", "padding": "x" * (256 * 1024)}
            for _ in range(129):
                self.event("in_progress", response=response)
        call = {"type": "function_call", "name": "fixture_marker", "arguments": "",
                "id": f"fc_{n}", "call_id": f"call_{n}"}
        item = {"type": "message", "id": f"msg_{n}", "role": "assistant", "content": []}
        if n in (2, 3):
            text = "discarded text" if n == 2 else "retried text streaming"
            self.event("output_item.added", output_index=0, item=item)
            self.event("output_text.delta", output_index=0, delta=text)
        if n in (2, 7, 9):
            index = 1 if n == 2 else 0
            self.event("output_item.added", output_index=index, item=call)
            # This parses as valid tool input, but the response never commits it.
            value = "synthetic bytes" if n == 9 else "never execute"
            self.event("function_call_arguments.delta", output_index=index, delta=json.dumps({"value": value}))
        if n in (2, 6, 7, 9, 14, 15, 16, 20, 22):
            self.server.streaming[n].set()
            started = time.monotonic()
            frames = 0
            try:
                while time.monotonic() - started < 5:
                    time.sleep(0.05)
                    if n == 9:
                        self.event("function_call_arguments.delta", output_index=0, delta="あ" * 24)
                    else:
                        self.event("in_progress", response={"id": f"resp_{n}"})
                    frames += 1
            except (BrokenPipeError, ConnectionResetError):
                self.server.disconnects[n] = (frames, time.monotonic() - started)
            return
        if n == 3:
            assert self.server.finish_retry.wait(5), "retry never reached the interactive stream"
        if n in (1, 10):
            self.event("output_item.done", output_index=0, item={**call, "arguments": '{"value":"ok"}'})
        else:
            part = {"type": "output_text", "text": "fixture recovered", "annotations": []}
            self.event("output_item.done", output_index=0, item={**item, "content": [part]})
        if n == 10:
            self.event("incomplete", response={"status": "incomplete",
                       "incomplete_details": {"reason": "max_output_tokens"}})
        else:
            self.event("completed", response={"status": "completed", "model": model})


EXTENSION = '''
import { appendFileSync, existsSync, unlinkSync } from "node:fs";
import { setTimeout as delay } from "node:timers/promises";
import { Type } from "typebox";

export default function(pi) {
  let settled = 0;
  // Deliberately ignore the run signal. The PTY test releases this hook only after settlement.
  async function hold(kind, ctx) {
    const gate = process.env.HOME + "/hold-" + kind;
    if (!existsSync(gate)) return;
    unlinkSync(gate);
    ctx.ui.notify(kind + " hook waiting");
    while (!existsSync(gate + "-release")) await delay(20);
    ctx.ui.notify(kind + " hook returned");
  }
  pi.on("before_provider_request", (_event, ctx) => hold("payload", ctx));
  pi.on("after_provider_response", (event, ctx) => {
    if (event.status === 429) return hold("backoff", ctx);
  });
  pi.on("resources_discover", (_event, ctx) => ctx.ui.setStatus("fixture", "fixture-ready"));
  pi.on("agent_settled", (event, ctx) => {
    appendFileSync(process.env.HOME + "/drafts", JSON.stringify(ctx.ui.getEditorText()) + "\\n");
    ctx.ui.setStatus("fixture", "settled-" + ++settled + (event.aborted ? "-aborted" : "-complete"));
  });
  pi.registerCommand("fixture-background", {
    async handler(_args, ctx) {
      const result = await ctx.modelRegistry.streamSimple(ctx.model, {
        messages: [{role: "user", content: "synthetic background", timestamp: Date.now()}]
      }, {sessionId: "fixture-background"}).result();
      ctx.ui.notify("background " + result.stopReason);
    },
  });
  pi.registerTool({
    name: "fixture_marker", label: "Fixture marker", description: "Record one valid fixture call",
    parameters: Type.Object({value: Type.String()}),
    async execute(_id, args, signal) {
      appendFileSync(process.env.HOME + "/starts", args.value + "\\n");
      await delay(1800, undefined, {signal});
      appendFileSync(process.env.HOME + "/effects", args.value + "\\n");
      return {content: [{type: "text", text: "ok"}], details: {}};
    }
  });
}
'''


def main(managed, launcher):
    with tempfile.TemporaryDirectory() as root, ThreadingHTTPServer(
        ("127.0.0.1", 0), Responses
    ) as server, helpers["endpoint"]() as direct:
        home = Path(root)
        agent = home / ".pi/agent"
        (agent / "bin").mkdir(parents=True)
        (agent / "bin/pi").symlink_to(managed)
        helper = home / "helper"
        helpers["script"](helper, r'''#!/bin/sh
[ "$#" -eq 2 ] && [ "$1" = --base-url ] && [ "$2" = "$INTERNAL_AI_PROXY_URL" ] || exit 1
printf 'mint\n' >> "$HOME/mints"
[ ! -e "$HOME/reject-mint" ] || exit 1
printf 'fixture-token-%s\n' "$(wc -l < "$HOME/mints" | tr -d ' ')"
''')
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
        server.requests, server.arrivals, server.auth, server.disconnects = [], [], [], {}
        server.streaming = {n: threading.Event() for n in (2, 6, 7, 9, 14, 15, 16, 20, 22)}
        server.finish_retry = threading.Event()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        argv = [launcher, "--no-extensions", "--no-skills", "--no-context-files",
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

                def wait_stream(n):
                    until = time.monotonic() + 8
                    while not server.streaming[n].is_set():
                        assert time.monotonic() < until, tty.transcript()
                        tty.read(0.05)

                def queue(steering, follow_up):
                    tty.send(steering + "\r")
                    tty.expect("Steering: " + steering)
                    tty.send(follow_up + "\x1b\r")
                    tty.expect("Follow-up: " + follow_up)

                def user_text(n):
                    return [part.get("text") for item in server.requests[n - 1]["input"]
                            if item.get("role") == "user" for part in item["content"]]

                enter("/proxy-budget", "300000 ms, 33554432 event bytes")
                enter("/proxy-budget 2147483648 0", "Use /proxy-budget")
                enter("/proxy-budget 1400 0", "1400 ms, unlimited event bytes")
                enter("synthetic original", "discarded text")
                assert effects.read_text() == "ok\n"  # Prior tool finished despite its 1.8 s runtime.
                wait_stream(2)
                queue("success steering", "success follow-up")
                tty.expect("Retrying once.")
                tty.expect("retried text streaming")
                assert b"settled-1" not in tty.output
                assert server.requests[1] == server.requests[2]
                assert server.auth[:3] == [f"Bearer fixture-token-{n}" for n in (1, 2, 3)]
                assert user_text(3).count("synthetic original") == 1
                assert any(item.get("type") == "function_call_output" and item["call_id"] == "call_1"
                           for item in server.requests[2]["input"])
                server.finish_retry.set()
                tty.expect("settled-1-complete")
                assert len(server.requests) == 5
                assert "success steering" in user_text(4) and "success follow-up" not in user_text(4)
                assert "success follow-up" in user_text(5)

                tty.output.clear()
                tty.send("synthetic exhaustion\r")
                wait_stream(6)
                queue("queued steering", "queued follow-up")
                tty.send("unfinished draft")
                tty.expect("settled-2-aborted")
                tty.expect("both attempts reached the 1400 ms limit")
                draft = json.loads((home / "drafts").read_text().splitlines()[1])
                assert draft == "queued steering\n\nqueued follow-up\n\nunfinished draft", draft
                assert len(server.requests) == 7 and server.requests[5] == server.requests[6]
                assert 2.6 < time.monotonic() - server.arrivals[5] < 4.5
                enter("", "settled-3-complete")
                assert draft in user_text(8)

                enter("/proxy-budget 0 1000", "unlimited ms, 1000 event bytes")
                enter("synthetic bytes", "settled-4-aborted")
                tty.expect("1000 event-byte limit")
                assert len(server.requests) == 9
                enter("/proxy-budget 1400 0", "1400 ms, unlimited event bytes")
                enter("synthetic truncated", "settled-5-complete")
                assert len(server.requests) == 11 and effects.read_text() == "ok\n"
                enter("synthetic native retry wait", "settled-6-aborted")
                tty.expect("both attempts reached the 1400 ms limit")
                assert len(server.requests) == 13
                assert 2.6 < time.monotonic() - server.arrivals[11] < 4.5

                tty.output.clear()
                tty.send("synthetic cancel during retry\r")
                wait_stream(15)
                tty.expect("Retrying once.")
                tty.send("\x1b")
                tty.expect("settled-7-aborted")
                assert len(server.requests) == 15 and time.monotonic() - server.arrivals[14] < 1, tty.transcript()
                tty.output.clear()
                tty.send("synthetic cancel before retry\r")
                wait_stream(16)
                tty.send("\x1b")
                tty.expect("settled-8-aborted")
                assert len(server.requests) == 16 and time.monotonic() - server.arrivals[15] < 1, tty.transcript()

                enter("/proxy-budget 0 1", "unlimited ms, 1 event bytes")
                enter("/fixture-background", "background stop")
                assert len(server.requests) == 17
                enter("/model direct-fixture/" + helpers["DIRECT_MODEL"], "Model: " + helpers["DIRECT_MODEL"])
                enter("synthetic direct control", "settled-9-complete")
                assert len(direct.requests) == 1 and len(server.requests) == 17
                enter("/model work-responses-proxy/" + helpers["MODEL"], "Model: " + helpers["MODEL"])
                enter("/proxy-budget off", "Work proxy budget off.")
                enter("synthetic recovery", "settled-10-complete")
                # Reload at idle restores the installed defaults without a request or restart.
                enter("/reload", "Reloaded")
                enter("/proxy-budget", "300000 ms, 33554432 event bytes")
                assert len(server.requests) == 18
                tty.send("\x04")
                tty.finish()
            # A fresh session applies the default to its first prompt without a command.
            with helpers["Terminal"]([*argv, "--no-session", "synthetic default"], home, env) as tty:
                tty.expect("33554432 event-byte limit")
                tty.expect("settled-1-aborted")
                tty.send("\x04")
                tty.finish()

            with helpers["Terminal"]([*argv, "--no-session"], home, env) as tty:
                tty.expect("fixture-ready")

                enter("/proxy-budget 1400 0", "1400 ms, unlimited event bytes")
                mints = home / "mints"
                before = len(mints.read_text().splitlines())
                tty.send("synthetic retry auth failure\r")
                wait_stream(20)
                reject = home / "reject-mint"
                reject.touch()
                tty.expect("could not mint a key")
                tty.expect("settled-1-complete")
                assert len(mints.read_text().splitlines()) == before + 2
                assert len(server.requests) == 20 and len(direct.requests) == 1
                reject.unlink()

                def abort_held(kind, settled, requests):
                    tty.expect(f"{kind} hook waiting")
                    tty.send("\x1b")
                    tty.expect(f"settled-{settled}-aborted", timeout=2)
                    assert len(server.requests) == requests
                    (home / f"hold-{kind}-release").touch()
                    tty.expect(f"{kind} hook returned")

                enter("/proxy-budget 30000 0", "30000 ms, unlimited event bytes")
                before = len(mints.read_text().splitlines())
                (home / "hold-backoff").touch()
                tty.send("synthetic cancel during native retry hook\r")
                abort_held("backoff", 2, 21)
                assert len(mints.read_text().splitlines()) == before + 1

                enter("/proxy-budget 4000 0", "4000 ms, unlimited event bytes")
                tty.output.clear()
                tty.send("synthetic cancel during retry payload\r")
                wait_stream(22)
                (home / "hold-payload").touch()
                tty.expect("Retrying once.")
                abort_held("payload", 3, 22)

                enter("synthetic after cancellation", "settled-4-complete")
                assert len(server.requests) == 23 and len(direct.requests) == 1
                assert "synthetic after cancellation" in user_text(23)
                tty.send("\x04")
                tty.finish()
        finally:
            server.shutdown()
            thread.join()
        assert len(server.requests) == 23 and effects.read_text() == "ok\n"
        assert (home / "starts").read_text() == "ok\n", "a partial or previously completed tool ran"
        for n in (2, 6, 7, 14):
            frames, duration = server.disconnects[n]
            assert frames >= 8 and 0.5 < duration < 3, (n, frames, duration)
        assert {9, 15, 16} <= server.disconnects.keys(), server.disconnects
        (session,) = (agent / "work-proxy-sessions").glob("*.jsonl")
        journal = session.read_text()
        assert journal.count("synthetic original") == 1
        # No failed attempt, including its response ID, is recorded or sent in later context.
        for poison in ("discarded text", "never execute", "call_2", "call_7", "resp_2", "resp_6", "resp_7"):
            assert poison not in journal and poison not in json.dumps(server.requests), poison
        entries = [json.loads(line) for line in journal.splitlines()]
        reasons = [e["message"]["stopReason"] for e in entries if
                   e["type"] == "message" and e["message"]["role"] == "assistant"]
        assert reasons == ["toolUse", "stop", "stop", "stop", "aborted", "stop", "aborted",
                           "length", "stop", "aborted", "aborted", "aborted", "stop", "stop"], reasons
        print("pi-work-proxy-budget: ok")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True),
         Path(sys.argv[2]).absolute() if len(sys.argv) > 2 else ROOT / "bin/pi-work-proxy")
