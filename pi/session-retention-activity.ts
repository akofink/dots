import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { lstatSync, realpathSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { homedir } from "node:os";

// Only the retention launcher sets this variable and loads this extension.
export default function sessionRetentionActivity(pi: ExtensionAPI) {
  const dir = process.env.PI_RETENTION_STORE;
  const root = join(realpathSync(homedir()), ".local/share/pi-session-retention-v1");
  if (dir !== join(root, "direct-sessions") && dir !== join(root, "work-proxy-sessions")) return;

  function record(ctx: ExtensionContext, state: "open" | "closed") {
    const path = ctx.sessionManager.getSessionFile();
    if (!path || dirname(resolve(path)) !== dir) return;
    try {
      if (realpathSync(dir!) !== dir) return;
      const st = lstatSync(path);
      if (!st.isFile() || st.uid !== process.getuid?.() || st.nlink !== 1 || (st.mode & 0o077) !== 0) return;
      pi.appendEntry("pi-session-retention-v1", { state, id: ctx.sessionManager.getSessionId() });
    } catch (error) {
      // A fresh Pi session need not have created a file yet. An unsuccessful
      // close leaves no fresh receipt authorizing archival.
      if ((error as NodeJS.ErrnoException).code !== "ENOENT") {
        ctx.ui.notify("Pi retention activity could not be recorded", "warning");
      }
    }
  }

  pi.on("session_start", (_event, ctx) => record(ctx, "open"));
  pi.on("session_shutdown", (_event, ctx) => record(ctx, "closed"));
}
