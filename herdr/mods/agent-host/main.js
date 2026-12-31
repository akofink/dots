// The sidebar's Agents list with each agent's machine on its row. It is the shipped `sheet-side`
// list with two methods wrapped (hosts.js). A mod may not import another mod's files, so
// install-mod.sh and refresh-mods.py copy that mod's modules in beside this one, its main.js as
// shipped.js. See herdr/README.md.
import { AgentList } from "./agents.js";
import SheetSide from "./shipped.js";
import { appHome, checking, exec } from "herdr";
import * as fs from "fs/promises";
import { addHosts, carryOver } from "./hosts.js";

addHosts(AgentList);

const CARRIED = "carried";

export default class AgentHost extends SheetSide {
  init(initial, cx) {
    super.init(initial, cx);
    const list = this.agents;
    if (!list) return;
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
        const result = await exec("hostname", ["-s"]);
        if (result.code === 0) list.host = result.stdout.trim();
      } catch {}
      cx.notify();
    });
  }
}
