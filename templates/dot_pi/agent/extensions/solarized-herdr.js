import { execFileSync } from "node:child_process";
import { statSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

const pair = "solarized-light/solarized-dark";

// Herdr Core can report a dark OSC 11 even while the app is light. In Pi
// that reply wins over both appearance notifications and COLORFGBG.
export default function (pi) {
  if (process.platform !== "darwin" || !process.env.HC_TERMINAL_ID) return;
  // Pi 1.10 keeps the CLI selection separately from pi.getSettings().
  if (process.argv.includes("--use-theme") || process.argv.includes("--no-themes")) return;

  const prefs = join(homedir(), "Library/Preferences/.GlobalPreferences.plist");
  let timer;
  pi.on("session_start", (_event, { mode, ui }) => {
    if (mode !== "tui" || pi.getSettings?.().theme !== pair) return;
    let modified;
    let name;
    function refresh() {
      try {
        // Check only the file timestamp on idle ticks. Reading by path also
        // handles macOS replacing the plist instead of writing it in place.
        const { mtimeMs } = statSync(prefs);
        if (mtimeMs !== modified) {
          modified = mtimeMs;
          const xml = execFileSync("/usr/bin/plutil", ["-convert", "xml1", "-o", "-", prefs],
            { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"], timeout: 1000 });
          // Light normally has no AppleInterfaceStyle key.
          name = /<key>AppleInterfaceStyle<\/key>\s*<string>Dark<\/string>/.test(xml)
            ? "solarized-dark" : "solarized-light";
        }
      } catch {
        name = undefined;
        return; // Leave Pi's selection alone if preferences are unavailable.
      }
      // Pi reapplies terminal colors after session_start on /reload. Use
      // a Theme object, not a name: setting a name overwrites the saved pair.
      if (name && ui.theme.name !== name && pi.getSettings().theme === pair) {
        const theme = ui.getTheme(name);
        if (theme) ui.setTheme(theme);
      }
    }
    refresh();
    timer = setInterval(refresh, 3000);
    timer.unref();
  });
  pi.on("session_shutdown", () => clearInterval(timer));
}
