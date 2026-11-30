import { existsSync, writeSync } from "node:fs";
import { getAgentDir, type ExtensionAPI, type ExtensionContext } from "@earendil-works/pi-coding-agent";

const provider = "work-responses-proxy";
const id = "gpt-6.2-sol";
const api = "openai-responses";
const quote = (arg: string) => "'" + arg.replaceAll("'", "'\\''") + "'";

export default function (pi: ExtensionAPI) {
  const origin = process.env.PI_WORK_PROXY_ORIGIN;
  const helper = process.env.PI_WORK_PROXY_HELPER;
  if (!origin || !helper) throw new Error("Use the work proxy launcher to configure the provider.");
  const baseUrl = `${origin}/v1`;
  pi.registerProvider(provider, {
    api,
    baseUrl,
    apiKey: `!${quote(helper)} --base-url ${quote(origin)}`,
    models: [{
      id,
      name: "GPT-6.2 Sol (work proxy)",
      reasoning: true,
      thinkingLevelMap: { off: null, minimal: "low", low: "low", medium: "medium", high: "high", xhigh: "xhigh", max: "max" },
      input: ["text", "image"],
      // Pi's local catalog estimate, not the proxy's billing classification.
      cost: { input: 2, output: 10, cacheRead: 0.1, cacheWrite: 2.5 },
      contextWindow: 500_000,
      maxTokens: 128_000,
    }],
  });

  const isProxy = (model: ExtensionContext["model"]) =>
    model?.provider === provider && model.id === id && model.api === api && model.baseUrl === baseUrl;
  let stopping = false;
  const routeIsValid = (ctx: ExtensionContext) =>
    !stopping && isProxy(ctx.model) && isProxy(ctx.modelRegistry.find(provider, id));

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
    // Pi emits model_select after applying the selection. Throwing does not
    // veto it, and an asynchronous rollback could race a provider request.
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
  pi.on("model_select", (event, ctx) => { if (!isProxy(event.model) || !routeIsValid(ctx)) stop(ctx); });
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
