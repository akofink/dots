// Exercise the extension without Pi, a terminal, or real system preferences.
import assert from "node:assert/strict";
import childProcess from "node:child_process";
import fs from "node:fs";
import { syncBuiltinESMExports } from "node:module";
import solarized from "../templates/dot_pi/agent/extensions/solarized-herdr.js";

const light = "solarized-light";
const dark = "solarized-dark";
let selection = `${light}/${dark}`;
const handlers = {};
const pi = {
  on: (event, handler) => { handlers[event] = handler; },
  getSettings: () => ({ theme: selection }),
};
const ui = {
  theme: { name: dark },
  getTheme: name => ({ name }),
  setTheme(theme) {
    assert.equal(typeof theme, "object", "a string would overwrite settings");
    this.theme = theme;
  },
};

let tick, mtimeMs = 1, reads = 0;
let xml = "<dict><key>AppleInterfaceStyleSwitchesAutomatically</key><true/></dict>";
globalThis.setInterval = fn => { tick = fn; return { unref() {} }; };
globalThis.clearInterval = () => { tick = undefined; };
fs.statSync = () => ({ mtimeMs });
childProcess.execFileSync = () => {
  reads++;
  if (!xml) throw new Error("preferences unavailable");
  return xml;
};
syncBuiltinESMExports();

process.env.HC_TERMINAL_ID = "fixture";
Object.defineProperty(process, "platform", { value: "linux" });
solarized(pi);
Object.defineProperty(process, "platform", { value: "darwin" });
delete process.env.HC_TERMINAL_ID;
solarized(pi);
process.env.HC_TERMINAL_ID = "fixture";
process.argv.push("--use-theme", dark);
solarized(pi);
process.argv.splice(-2);
assert.deepEqual(handlers, {});

solarized(pi);
const start = () => handlers.session_start({}, { mode: "tui", ui });
handlers.session_start({}, { mode: "rpc", ui });
selection = dark;
start();
assert.equal(tick, undefined);
assert.equal(reads, 0);
selection = `${light}/${dark}`;
start();
assert.equal(ui.theme.name, light);
ui.theme = { name: dark }; // Pi reapplied the misleading OSC reply after /reload.
tick();
assert.equal(ui.theme.name, light);
tick();
assert.equal(reads, 1);
xml = "<dict><key>AppleInterfaceStyle</key>\n  <string>Dark</string></dict>";
mtimeMs++;
tick();
assert.equal(ui.theme.name, dark);
selection = dark; // A choice made during this session must stick.
mtimeMs++;
xml = "<dict/>";
tick();
assert.equal(ui.theme.name, dark);
handlers.session_shutdown();
assert.equal(tick, undefined);

selection = `${light}/${dark}`;
xml = undefined;
start();
tick();
assert.equal(ui.theme.name, dark);
mtimeMs++;
xml = "<dict/>";
tick();
assert.equal(ui.theme.name, light);
handlers.session_shutdown();
