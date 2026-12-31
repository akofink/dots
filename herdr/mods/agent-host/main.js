// The sidebar's Agents list with each agent's machine on its row and on the window a detached
// helper opens in. It is the shipped `sheet-side` list with two methods wrapped (hosts.js), and the
// shipped `peek` header with one (peek.js says why). states.js adds how each Claude Code agent is
// waiting, and folds.js a fold on every helper that has its own. A mod may not import another mod's files, so
// install-mod.sh and refresh-mods.py copy those modules in beside this one, their main.js as
// shipped.js and shipped-peek.js. See herdr/README.md.
import { AgentList } from "./agents.js";
import SheetSide from "./shipped.js";
import Peek from "./shipped-peek.js";
import { appHome, checking, exec, props, setShared } from "herdr";
import * as fs from "fs/promises";
import { addHosts, carryOver, named } from "./hosts.js";
import { withPeek } from "./peek.js";
import { addStates } from "./states.js";
import { addFolds } from "./folds.js";

addHosts(AgentList, withPeek);
addStates(AgentList);
addFolds(AgentList); // last: a folded helper must not reach the wrappers above

// The shipped peek header shows what `term()` says.
class HostPeek extends Peek {
  term() {
    const k = super.term();
    return k && named(k, this.host);
  }
}

const CARRIED = "carried";

export default class AgentHost extends SheetSide {
  init(initial, cx) {
    // The header of the window peek.js opens, which hands over this computer's name.
    const options = props();
    if (options?.part === "peek") {
      this.bar = new HostPeek();
      this.bar.host = options.host;
      this.bar.init?.(initial, cx);
      return;
    }
    super.init(initial, cx);
    const list = this.agents;
    if (!list) return;
    // The id of the window last opened outlives a restart of the app, which counts ids anew.
    if (!checking()) setShared("agent-host.peek", undefined);
    cx.spawn(async (cx) => {
      if (!checking() && !localStorage.getItem(CARRIED)) {
        try {
          const folder = `${appHome()}/data/sheet-side`;
          const stores = [];
          for (const file of await fs.readdir(folder)) {
            const name = typeof file === "string" ? file : file.name;
            if (name.endsWith(".json")) stores.push(JSON.parse(await fs.readFile(`${folder}/${name}`, "utf8")));
          }
          carryOver(list, stores, localStorage);
        } catch (error) {
          console.log(`agent-host: folds and ages not carried over: ${error}`);
        }
        localStorage.setItem(CARRIED, "1");
        cx.notify();
      }
      try {
        const result = await exec("hostname", []);
        if (result.code === 0) list.host = result.stdout.trim();
      } catch {}
      cx.notify();
    });
  }

  render(cx) {
    return this.bar ? this.bar.render(cx) : super.render(cx);
  }
}
