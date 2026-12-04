import { spawn } from "node:child_process";
import { existsSync, writeSync } from "node:fs";
import { setTimeout as delay } from "node:timers/promises";
import { createProvider, openAIResponsesApi } from "@earendil-works/pi-ai/compat";
import { getAgentDir, type ExtensionAPI, type ExtensionContext } from "@earendil-works/pi-coding-agent";

const provider = "work-responses-proxy";
const id = "gpt-6.2-sol";
const api = "openai-responses";
const quote = (arg: string) => "'" + arg.replaceAll("'", "'\\''") + "'";

const authDeadlineMs = 8_000;
const outputLimit = 8_192;
const helperFailure = "[internal-ai-proxy-api-key-helper] Error: failed to mint a token through SLAuth";

function runHelper(helper: string, origin: string, signal: AbortSignal) {
  signal.throwIfAborted();
  return new Promise<{ code: number | null; stdout: string; stderr: string }>((resolve, reject) => {
    // The managed helper is a shell script that starts other processes. Kill
    // its whole process group on abort, not just the shell holding the pipes.
    const child = spawn(helper, ["--base-url", origin], { detached: true, stdio: ["ignore", "pipe", "pipe"] });
    const stdout: Buffer[] = [], stderr: Buffer[] = [];
    let size = 0;
    let stopped = false;
    const stop = () => {
      if (stopped) return;
      stopped = true;
      signal.removeEventListener("abort", stop);
      if (child.pid !== undefined) {
        try { process.kill(-child.pid, "SIGKILL"); } catch { /* Already exited. */ }
      }
      child.stdout.destroy();
      child.stderr.destroy();
      reject(new Error("Could not run the work proxy credential helper."));
    };
    const capture = (chunks: Buffer[]) => (chunk: Buffer) => {
      if (stopped) return;
      size += chunk.length;
      if (size > outputLimit) stop();
      else chunks.push(chunk);
    };
    child.stdout.on("data", capture(stdout));
    child.stderr.on("data", capture(stderr));
    child.on("error", stop);
    child.on("close", (code) => {
      signal.removeEventListener("abort", stop);
      if (!stopped) resolve({ code, stdout: Buffer.concat(stdout).toString(), stderr: Buffer.concat(stderr).toString() });
    });
    signal.addEventListener("abort", stop, { once: true });
    if (signal.aborted) stop();
  });
}

function isTransportFailure(code: number | null, stdout: string, stderr: string) {
  // The helper uses one exit status for all mint failures. Only retry a curl
  // DNS/connect/timeout diagnostic with no other evidence except the helper's
  // generic failure line. Unknown diagnostics and HTTP failures fail closed.
  const lines = stderr.trimEnd().split(/\r?\n/);
  if (lines.at(-1) === helperFailure) lines.pop();
  return code !== null && stdout === "" && lines.length === 1 && /^curl: \((5|6|7|28)\) /.test(lines[0]);
}

async function mintKey(helper: string, origin: string, requestSignal: AbortSignal) {
  const deadline = AbortSignal.timeout(authDeadlineMs);
  const signal = AbortSignal.any([requestSignal, deadline]);
  try {
    for (let attempt = 0; ; attempt++) {
      const { code, stdout, stderr } = await runHelper(helper, origin, signal).catch(() => {
        // Synchronous spawn errors as well as child failures must be sanitized.
        throw new Error("Could not run the work proxy credential helper.");
      });
      signal.throwIfAborted();
      if (code === 0) {
        const key = stdout.replace(/\r?\n$/, "");
        // The helper validates the key format; enforce a single bearer token here.
        if (key.match(/^[A-Za-z0-9._~+\/-]+=*/)?.[0] !== key) {
          throw new Error("Work proxy credential helper returned an invalid key.");
        }
        return key;
      }
      if (attempt > 0 || !isTransportFailure(code, stdout, stderr)) {
        throw new Error("Work proxy credential helper could not mint a key.");
      }
      await delay(350, undefined, { signal });
    }
  } catch (error) {
    requestSignal.throwIfAborted();
    if (deadline.aborted) throw new Error("Work proxy credential acquisition exceeded its deadline.");
    throw error;
  }
}

function interactiveResponses(pi: ExtensionAPI) {
  const native = openAIResponsesApi();
  let budget: { ms: number; bytes: number; ctx: ExtensionContext } | undefined;
  pi.on("session_start", (_event, ctx) => {
    if (ctx.mode === "tui") budget = { ms: 15 * 60_000, bytes: 32 * 1024 * 1024, ctx };
  });
  const describe = () => budget
    ? `Work proxy budget: ${budget.ms || "unlimited"} ms, ${budget.bytes || "unlimited"} event bytes.`
    : "Work proxy budget off.";

  pi.registerCommand("proxy-budget", {
    description: "Show or set interactive work proxy response limits: <ms> <event-bytes> (0 = unlimited), or off",
    handler: async (args, ctx) => {
      if (ctx.mode !== "tui" || !ctx.isIdle()) {
        ctx.ui.notify("Set the work proxy budget in an idle interactive session.", "warning");
        return;
      }
      const input = args.trim();
      if (input === "off") budget = undefined;
      else if (input) {
        const match = /^(\d+)\s+(\d+)$/.exec(input);
        const ms = Number(match?.[1]);
        const bytes = Number(match?.[2]);
        if (!match || ms > 2_147_483_647 || !Number.isSafeInteger(bytes)) {
          ctx.ui.notify("Use /proxy-budget <ms> <event-bytes> or /proxy-budget off. Use 0 for unlimited.", "warning");
          return;
        }
        budget = ms || bytes ? { ms, bytes, ctx } : undefined;
      }
      ctx.ui.notify(describe(), "info");
    },
  });
  pi.on("session_shutdown", () => { budget = undefined; });

  const api: typeof native = {
    ...native,
    streamSimple(model, context, options) {
      const current = budget;
      const signal = options?.signal;
      // Only a foreground session request shares both the run signal and session ID.
      if (!current || !signal || signal !== current.ctx.signal ||
          options?.sessionId !== current.ctx.sessionManager.getSessionId()) {
        return native.streamSimple(model, context, options);
      }
      const { ms, bytes, ctx } = current;
      const deadline = ms ? performance.now() + ms : Infinity;
      let received = 0;
      const cancel = (reason: string) => {
        if (budget !== current || signal.aborted || ctx.signal !== signal) return;
        ctx.abort(); // Pi restores queued input to the editor on an interactive abort.
        ctx.ui.notify(`Work proxy response stopped at the ${reason} limit.`, "warning");
      };
      const timer = ms ? setTimeout(() => cancel(`${ms} ms`), ms) : undefined;
      const response = native.streamSimple(model, context, {
        ...options,
        async onProviderStreamEvent(event, requestModel) {
          if (bytes) received += Buffer.byteLength(JSON.stringify(event));
          if (performance.now() >= deadline) cancel(`${ms} ms`);
          else if (bytes && received > bytes) cancel(`${bytes} event-byte`);
          signal.throwIfAborted();
          await options?.onProviderStreamEvent?.(event, requestModel);
        },
      });
      void response.result().then(() => clearTimeout(timer));
      return response;
    },
  };
  return api;
}

export default function (pi: ExtensionAPI) {
  const origin = process.env.PI_WORK_PROXY_ORIGIN;
  const helper = process.env.PI_WORK_PROXY_HELPER;
  if (!origin || !helper) throw new Error("Use the work proxy launcher to configure the provider.");
  const baseUrl = `${origin}/v1`;
  pi.registerProvider(createProvider({
    id: provider,
    name: "Work proxy",
    baseUrl,
    api: interactiveResponses(pi),
    auth: {
      apiKey: {
        name: "Work proxy credential helper",
        // Startup and the model picker must not mint a credential.
        async check() { return { type: "api_key", source: "Work proxy credential helper" }; },
        async resolve({ signal }) { return { auth: { apiKey: await mintKey(helper, origin, signal), baseUrl } }; },
      },
    },
    models: [{
      id,
      provider,
      api,
      name: "GPT-6.2 Sol (work proxy)",
      reasoning: true,
      thinkingLevelMap: { off: null, minimal: "low", low: "low", medium: "medium", high: "high", xhigh: "xhigh", max: "max" },
      input: ["text", "image"],
      // Pi's local catalog estimate, not the proxy's billing classification.
      cost: { input: 2, output: 10, cacheRead: 0.1, cacheWrite: 2.5 },
      contextWindow: 500_000,
      maxTokens: 128_000,
      baseUrl,
    }],
  }));

  const isProxy = (model: ExtensionContext["model"]) =>
    model?.provider === provider && model.id === id && model.api === api && model.baseUrl === baseUrl;
  let stopping = false;
  function routeIsValid(ctx: ExtensionContext) {
    if (stopping || !ctx.model) return false;
    if (ctx.model.provider !== provider) return true;
    return isProxy(ctx.model) && isProxy(ctx.modelRegistry.find(provider, id));
  }

  function explainStop(ctx: ExtensionContext) {
    const file = ctx.sessionManager.getSessionFile();
    const message = "pi: work proxy route is unavailable or was changed. No direct fallback was attempted.\n";
    const resume = file && existsSync(file)
      ? `To resume session ${ctx.sessionManager.getSessionId()} with another route, use this explicit opt-out:\n` +
        `pi --direct --agent-dir ${quote(getAgentDir())} --session ${quote(file)}\n`
      : "No saved session to resume. To start on another route, use pi --direct.\n";
    writeSync(2, message + resume);
  }

  function stop(ctx: ExtensionContext) {
    if (ctx.mode !== "tui") hardStop(ctx);
    if (stopping) return;
    stopping = true;
    if (!ctx.isIdle()) ctx.abort();
    ctx.shutdown();
  }

  function hardStop(ctx: ExtensionContext): never {
    // Request hooks transform/observe; they cannot veto, and shutdown may be
    // deferred. Keep the synchronous backstop if a request reaches this point.
    try {
      explainStop(ctx);
    } finally {
      process.exit(2);
    }
  }

  pi.on("session_start", (_event, ctx) => { if (!routeIsValid(ctx)) stop(ctx); });
  pi.on("model_select", (_event, ctx) => { if (!routeIsValid(ctx)) stop(ctx); });
  pi.on("input", (_event, ctx) => {
    if (routeIsValid(ctx)) return;
    stop(ctx);
    return { action: "handled" };
  });
  pi.on("context", (_event, ctx) => { if (!routeIsValid(ctx)) stop(ctx); });
  pi.on("session_shutdown", (event, ctx) => {
    if (stopping && event.reason === "quit") explainStop(ctx);
  });
  const guardRequest = (_event: unknown, ctx: ExtensionContext) => { if (!routeIsValid(ctx)) hardStop(ctx); };
  pi.on("before_provider_headers", guardRequest);
  pi.on("before_provider_request", guardRequest);
}
