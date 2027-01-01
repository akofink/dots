# Herdr desktop preferences

`setup.sh` (module `herdr`) applies this on any machine that has the app. `syncdots` does not run
this module: it only refreshes mods that are already installed and names missing ones (below), so
after any other change run `./setup.sh --only herdr`. The module
merges `settings-fragment.json` into the app's `settings.json`, copies `themes/*.json` into the
app's `themes/`, and installs or refreshes the vim-peek mod. Without the app it does nothing and
prints nothing. A failure in this module does not fail setup. The app home is `$HERDR_APP_HOME`, the Windows
profile's `.config/herdr-app` on WSL (remembered in the
state folder's `herdr-app-home` once found), otherwise `~/.config/herdr-app`.

`settings-fragment.json` is what a trial of the stock sidebar kept: helper rows folded (a blocked
helper still unfolds) and letter space marks. The fragment is the managed default: its keys are
set on every run, in `layouts.main` and also in `layouts.personal` when that layout exists, so a
different value you set for one of those keys in Settings is put back. Every other key and value in
`settings.json` is preserved. A missing or invalid `settings.json` is not written; setup says so.
The window applies the keys without a restart.

Opt out: set `DOTS_HERDR=0` in the environment of setup (nothing is applied or installed). To
revert the settings, remove `space_marks` and `helpers` (and `sidebar_button`) from `layouts.main`
and `layouts.personal`, and run `herdr/install-vim-peek.sh remove`; without the opt-out the next
setup applies them again.

A folded parent can show Done while its helpers are still working; the helper count beside it opens them.

## macOS terminal font

On macOS, Herdr setup installs the Homebrew cask `font-hack-nerd-font` if absent, then sets
`font_family` to **Hack Nerd Font Mono**. It does not change `font_size`. An existing cask is
reused without reinstalling, and a failed installation leaves the font setting alone. The first
install may need network access. On other platforms this Homebrew path does not manage fonts.

To refresh just the macOS package, run `bash herdr/install-font-macos.sh` from the canonical dots
checkout. If the app is running, back up its settings and wait for a quiet window before applying
the font setting; do not restart the app from setup.

## What syncdots refreshes

Every `syncdots` (not the notes-only sync of a publication) runs `refresh-mods.py`, which copies the
committed files of each mod the app home already has (it has `mods/<name>/mod.json`) and, for
operator-attention, declares new layout options in layouts that already hold its blocks, keeping
existing ones. It never installs an absent mod, adds layout blocks, changes settings or restarts
anything, and prints nothing when all is current or there is no app.

For agent-host, nav-history, operator-attention or resources that the app home does not have, each sync prints one line
with the command that installs it, `herdr/install-mod.sh <name> add`. That copies the mod and adds
its layout blocks to the shown personal layout, after saving a copy under the state folder's
`dots-herdr/layout-backups`, and prints how to undo both. It needs the app running with a personal
layout shown, and never clones or switches one: otherwise it says what to run, and each sync keeps
naming the mod until an `add` places it. It does not install the chat question hook (`setup.sh` does).
`install-mod.sh <name> remove` is remembered in the app home, so the line stops; use it to decline
a mod too. The next `setup.sh --only herdr` still installs it again, unless opted out. An installed file is replaced
when its content was committed at that path before; otherwise it is a local edit (or came from
unmerged code), the mod is left alone and each sync says so in one line until `install-mod.sh <name>`
replaces it. `DOTS_HERDR=0` or `DOTS_HERDR_ATTENTION=0` turns this off only when set in the
environment `syncdots` runs in.

A machine whose dots already has this step needs nothing. The sync that first pulls it may still run
the old script; the next one refreshes.

## Testing against the app

Do not start a second Herdr app or core on a person's machine without first confirming that it has a
separate core data folder. `HERDR_APP_HOME` separates only the app's settings, layouts and mods. On
Windows, herdr-core ignores `XDG_DATA_HOME` and uses its default folder under
`%LOCALAPPDATA%\herdr-core`, so a second app attaches to every machine that core lists and can drop
the terminals it had saved. No way to give a probe app its own core is confirmed here yet.

## Themes

`solarized-light` and `solarized-dark` are the managed default pair; the app shows the one matching
the system's light or dark mode, or `"appearance": "light"|"dark"` in `settings.json`, which setup
does not manage. A theme already picked in a layout wins over the default; pick the pair there once
with `herdr-app do app.theme '{"name":"solarized-dark"}'` (each name sets only its own half).
Edit the copies here, not in the app home: setup overwrites those. Both follow the official palette
(https://ethanschoonover.com/solarized/), which the test checks. So bright black is the dark
background, and a program that prints bright-black text on it is unreadable, as in any strict Solarized.

No separate focus layout: `Ctrl+Shift+B` in the stock `main` layout already hides and restores the sidebar.

`herdr-child <task-id>` reports where a task's terminal is without moving the window.

## vim-peek: open clicked files in vim

`mods/vim-peek` is a link mod: Ctrl-click (Cmd-click on macOS) a file in a terminal and it opens in
vim, at the clicked line and column, on the machine that has the file, in a dialog with the keyboard.
The dialog's title names that machine, this computer included.
Click outside to hide it: vim keeps running as a child of the terminal that showed the link, and
clicking the same file again, or its row in that agent's helper list, brings it back (the cursor
stays where you left it). `:q` closes the dialog and removes the terminal; **✕ end vim** kills vim, leaving unsaved
text only in its swap file.
While vim is open, that agent's `hc wait --children all` waits for it too, until the wait times out. URLs, images, documents such as PDFs, and missing files
keep the usual behavior.
The dialog cannot be dragged: a floating window could, but cannot be given the keyboard when it
opens (Herdr 0.1.21).

It is trusted code with command access. It needs `hc` and `vim` on the machine with the file.

Setup does steps 1 and 2 below, only as needed (`ensure-layout.py`, then the mod install):

- If a shipped layout (such as `main`) is shown and does not already run the handler, setup clones
  it to `personal` and shows it, and prints one line saying so. **Cost:** the copy no longer
  receives Herdr's updates to `main`.
- If a personal layout is shown, setup only adds `vim-peek` to its `link_handlers` when missing.
- It never overwrites `layouts/personal.json`: if one exists but is not shown, setup prints the
  `layout.switch` command and changes nothing. Without a running app it prints the clone command.

To do it by hand, on each machine that shows the window:

1. Link handlers only work from a personal layout. If the shown layout is a shipped one (`main`),
   duplicate it once: `herdr-app do layout.clone '{"name":"main","as":"personal"}'`. A duplicate
   looks the same but no longer receives Herdr's updates to `main`.
2. `herdr/install-vim-peek.sh` (on WSL it finds the Windows app home).
3. Check that the layout file has `"link_handlers": ["vim-peek"]` at its root (Herdr adds it the
   first time it sees the mod; put any image viewer before it), then run
   `herdr-app check <app home>/mods/vim-peek`.

Setup repeats step 2 whenever it runs, so an update to this repository reaches the app on the next `./setup.sh --only herdr`.

Revert (also set `DOTS_HERDR=0`, or setup clones and installs again): `herdr/install-vim-peek.sh remove`, then `herdr-app do layout.switch '{"name":"main"}'` and
delete `layouts/personal.json` in the app home. Deleting `vim-peek` from `link_handlers` alone turns
it off.

A vim hidden from a plain shell (no helper list) is also in `hc ls`, named `peek-<file>-…`;
`hc attach <name>` opens it.

## agent-host: which machine an agent is on

The shipped Agents list names the machine only on a top row of another machine. Helper rows,
detached ones included, show none. Setup installs `mods/agent-host` and gives it the personal
layout's Agents block:

- Top and helper rows keep the title first and show a small monitor for this computer or a server
  for a remote machine. Known machines show their own mark, here or remote: a laptop for `akmac`,
  the monitor for `akwin` and a raspberry for a Raspberry Pi (`akpi<number>`). They are told by
  name, in a table in `hosts.js`. A long hostname does not take space from the title.
- Hover the row for the full title and machine name: this computer's `hostname`, or the full
  configured remote name as in `hc machine ls`. Priority and pinned rows give the space name
  room before the secondary detail.
- The rail (folded sidebar) shows icons only, as before.
- Every row with helpers can hide and show its own subtree, at any depth, by its chevron or icon
  (`folds.js`). The layout's `helpers` option sets the default for top rows only: below them helpers
  show until you hide them, so opening a top row still shows its whole tree. A helper that needs you
  keeps every row above it open. Choices are saved and kept while the terminal is live.
- A helper the app would open in its peek window (a detached agent or shell, or a helper's pane
  with no agent status) opens in a window whose header reads `machine · name`, this computer's too.

That window is a copy of the app's own peek, opened by `agent-host` (`peek.js`), because Herdr
0.1.21 names no machine in its header and lets no layout or mod change it: there is a root key for
the terminal menu and the toasts but none for the peek, an edit to a shipped mod is moved aside at
the next start, and a mod cannot replace `terminal.peek`. So the app's own window, without the
machine, still opens from a Ctrl/Cmd-clicked terminal address, from keyboard agent navigation and
from "Go to agent" in the Needs you panel.

The mod uses the shipped `sheet-side` list. It replaces the top-row renderer (the native row API
cannot replace a child after it is built), adds host information to the shipped helper renderer
(`hosts.js`, which draws a helper that has helpers itself), and wraps the shipped `peek` header. A mod may not import another mod's files, so the install copies the app's
`sheet-side` modules and `peek/main.js` into it (as `shipped.js` and `shipped-peek.js` for the two
`main.js`), and each `syncdots` or setup copies them again when the app's have changed. After a
Herdr update the list and the header are the old ones until then. The wrapped methods are not a public interface: if
an update renames them, names go missing or the Agents block fails to load (`herdr-app status` says why). To give the shipped list back, run
`herdr/install-mod.sh agent-host remove`; the next setup puts it back. On first use the mod takes
over the shipped list's helper folds, Idle fold and ages. Folds made afterwards stay with this mod.

## agent-host: what a Claude Code agent is waiting for

The shipped list draws the same spinner for a turn that is running and for one that ended with a
shell or monitor still going, and one ring for every idle agent. `agent-host` (`states.js`) tells
them apart on agent and helper rows. The shapes differ, so color is not needed, and hovering one
says it in words.

| Mark | State | How it is known |
| --- | --- | --- |
| spinner | working: the model, a tool or a subagent is running | the shipped mark |
| box with a number | only shells, monitors or other background tasks run | Claude Code reports "1 shell still running" (Pi: "1 monitor still running"); after you have seen it finish, the `agent.bg` label |
| ring with a dot | idle, and a message or a scheduled prompt will wake it | `agent.wake=on:<expiry>`, or a `cron` in `agent.bg` |
| square | stopped: nothing will wake it | `agent.wake=off` and `agent.bg=none` |
| plain ring | idle, not known which of the two | anything missing or stale |

"Needs you" and a finish you have not seen keep their marks and come first. A subagent that runs
after its agent's turn ended counts as working, since a model is generating; Claude Code reports it
that way. A row whose background work includes a subagent, teammate or workflow is never boxed or
squared. Idle rows, marked or not, are still in the folded Idle group. The folded sidebar keeps the
shipped marks.

The two labels come from the agent's inbox hook (`agent-inbox-mcp`, in the agent skills), on each
machine where the agent runs, with no polling: a Stop writes them, a new turn or the session's end
removes them, and a waiting inbox hook renews `agent.wake` every four minutes for ten, so one that
died reads as unknown within ten minutes. A background task killed without a new turn can leave its
count on a seen row until the next turn. Codex, other programs, work machines (no inbox hook)
and a session that has not ended a turn since this arrived keep the shipped marks, except the
box, which needs only the agent's own message (Claude Code or Pi).

Pi agents share the box: a Pi that only waits on its own monitors reports `working` with "1 monitor
still running" instead of `done` (`pi-event-monitor.ts`), so Herdr also lists it under Working and
`hc wait` waits for it. A running Pi picks that up after a restart.

## nav-history: back and forward

Setup installs `mods/nav-history` and places its two arrows at the left of the tab bar. They move
through the panes you visited, as a browser does through pages:

- A terminal with a pane counts once it has stayed in focus for half a second; a helper shown in a
  peek dialog does not, since the dialog covers the arrows. Going somewhere new after going
  back drops the forward entries. Closed terminals leave the list, and it keeps at most 50.
- An arrow is greyed out with nowhere to go. Right-click one for that direction's list, nearest
  first, as in a browser.
- A mouse's back and forward side buttons, and the macOS swipe between pages, do the same anywhere
  in the window; the press does not reach the terminal under the pointer. macOS sends the swipe
  only when Trackpad settings give "Swipe between pages" a three-finger option.
- The command palette has both directions. No key is bound; to bind one, use
  `nav-history.back` and `nav-history.forward`.

The arrows and their list never take the keyboard; close the list by pressing outside it.

History is in memory, so a restart of the app clears it. A jump only moves focus: nothing is sent
to a terminal. To remove it, run `herdr/install-mod.sh nav-history remove`; the next setup puts it
back.

## resources: CPU and memory of each machine

Setup installs `mods/resources`. One button in the tab row (also "Toggle the Machines panel" in the
command palette) shows a panel with a card for this computer and for each paired machine that `hc machine ls`
reports as connected: CPU and memory as a percentage and a bar, with a short history line. A click
on a card adds cores, load and swap. A figure of 80% or more is marked "▲ high", 95% or more "▲ very high".
An offline or removed machine has no card; on reconnect its card returns with fresh readings. If a
connected machine's stats command fails, its card says so and shows no figures.

The panel takes the place of the Files and Changes panel and its two buttons. The layout's `panel`
node is replaced, and the app's `workspace.panels` choice (the welcome screen's "Choose your panels")
is emptied; both are remembered. That choice is app-wide, so shipped layouts lose the two buttons too.
A `panel` changed by hand is kept, with its buttons. To bind a key, use `resources.toggle`:
`layout.toggle` may show a panel that is not reading.

Only an open panel runs anything: every 5 seconds it reads the local core's machine list and runs a
read-only `sh` script on each connected machine through herdr-core, at most one at a time per machine,
ended after 8 seconds. A closed panel has no timer.
While the window is minimized,
covered or on a sleeping display it asks nothing. After a machine fails to answer, the wait doubles
up to a minute.

- Memory used leaves out cache the system can take back: `MemTotal - MemAvailable` on Linux, and on
  macOS what Activity Monitor calls Memory Used (app, wired and compressed). "GB" means 1024³ bytes.
- A WSL machine's card also says how much of the VM is such cache, which Windows counts as used:
  "WSL: 1.7 GB used + 18 GB cache". Cache is `MemAvailable - MemFree`, never below 0, so used, cache
  and free add up to the VM's total. It is Linux's estimate of what it can take back, not all of
  `Cached`, and it does not change the percentage, bar, history or marks.
- CPU on Linux is the share of the time since the last reading that was not idle or waiting for disk;
  on macOS it is a one-second `iostat` sample.
- On WSL the figures are the virtual machine's, not Windows', and the card is tagged "WSL VM".
- The history covers only the time the panel was open, about the last three minutes.

It runs no other commands, installs nothing on the machines and needs no sudo. To remove it and get
Files and Changes back, run `herdr/install-mod.sh resources remove` with the app running; setup then
leaves it out until `herdr/install-mod.sh resources add`.

## operator-attention: what needs you

Setup installs `mods/operator-attention`, its layout nodes and the chat question hook below
wherever the Herdr app exists. Without the app nothing is installed. To opt out:

```sh
DOTS_HERDR_ATTENTION=0 ./setup.sh --only herdr
```

The opt-out leaves an installed copy as it is and does not refresh it; to remove one, see the end of
this section.

### Window title bar

To have the bell right of the tabs on Windows (or Linux), a machine can give its window a title bar.
Add to `~/.config/dots/machine.env`, then run `./setup.sh --only herdr`:

```sh
export DOTS_HERDR_SYSTEM_TITLEBAR=1
```

Setup then takes `"titlebar": "none"` out of the shown personal layout. Herdr draws the minimize,
maximize and close buttons in a strip of their own, which costs that much height, and the tab bar
draws none. A chip still directly left of `tabs`, where earlier setups put it, moves to its right.
That also applies to a title bar turned on by hand, so a chip cannot be kept in that one spot there
without `DOTS_HERDR_CHIP_SIDE=left` set for setup. macOS ignores the setting.

To go back: remove the line, put `"titlebar": "none"` back at the root of `layouts/personal.json`,
and move `attention-chip` back before `tabs`.

### Questions asked in chat

Setup also installs `question-label.py` as a Claude Code hook (`Stop`, `UserPromptSubmit`,
`SessionStart`, `SessionEnd` in `~/.claude/settings.json`). When an agent in an `hc` terminal ends
its turn with a question, the terminal gets the label `needs.question` and the panel lists it under
Decisions with a jump button. The next prompt clears it, as does a later turn that ends without a
question. Outside `hc`, in subagents and in `claude -p` or SDK runs it does nothing.

The rule is only that the last non-blank line, outside a code block, ends with a question mark. So
it misses a request with no question mark, a question followed by a list of options, a note or
`(y/n)`, and it catches rhetorical or courtesy questions ("anything else?"). A turn started without
a prompt (a background wake) leaves the label until that turn ends. Codex and Pi would each need
their own adapter: Codex's `Stop` hook or `notify` carries the last message, and a Pi extension
would read it at the end of an agent run; both can reuse `question()`.

Turn it off: `herdr/question-label.py remove`, and set `DOTS_HERDR_ATTENTION=0` for later setups. To clear a stuck label:
`hc label <terminal> needs.question=`.

A bell stays in the top bar, dimmed while nothing needs you. A count joins it: red for blocking asks
and blocked agents, quiet for lesser items, and `?` when a machine cannot be read. It is a layout
block (`attention-chip`) in a row around `tabs`: right of it on macOS and wherever the layout has a
title bar, and left of it off macOS in a layout with `"titlebar": "none"`, where the tab bar draws the
window buttons at its right. `DOTS_HERDR_CHIP_SIDE=left|right` overrides the side. Setup places it
once and leaves a moved one alone, with one exception under [Window title bar](#window-title-bar).
Click it (or use the command palette, "Toggle the Needs you panel") for the panel: open
`akagent operator` asks from this computer and each connected machine, blocked and finished agents,
notices, unread thread messages and stalled tasks.

Every ask type is answered in its row: confirm and poll (pick, then Send), multi (tick within the
ask's limits), text and provide ("Write answer", type, Send) and a malformed ask (text). The row
marks a recommendation and shows the default and expiry. An ask whose options are exactly `done`,
`later` and `skip` is a step only you can take, and its row is labelled "Action for you". Every
row, notices included, shows an optional note box (at most 1024 bytes). The note goes with your
answer or your dismissal, or alone when you pick and type nothing; a notice's "Mark read" reads
"Send and mark read" once you write something, and stays silent while you write nothing. A note typed
for an earlier revision is held until you edit, keep or clear it. Send does not need the card opened; a row whose card you have not opened says
"Card not opened yet". An ask revised since it was drawn is refused.
An answer, or a dismissal with words, whose machine does not answer within 8 seconds is held, said so
on the card, and sent
again by itself once the machine is back, until "Stop sending". akagent stores one answer per ask,
so a repeat cannot store it twice, and refuses a card revised, withdrawn or answered meanwhile,
which the card then says. Held answers are kept only while the app runs. A Send that is off is dashed
and faded, and says why on hover. An akagent whose `operator list --format json` rows lack
`choices` gets "Open inbox" for choice asks.

A click anywhere on an ask, or "Open", shows it in a large dialog: its card, or its detail when it
has none, above the same choices, note box and buttons. The large dialog also takes comments on any
card. "Comment on a block" lists its detail lines, paragraphs, list items, table rows and pictures:
click one, or move with the arrows or Tab and press Enter. Or select a passage and use "Comment on
selection" (Ctrl/Cmd+Alt+M). A comment shows under the block it is about, with its passage, and can
be edited or removed; it goes with whatever you send, or alone. Limits: 20 comments, 1024 bytes
each, 2048 bytes a passage, 5120 in all; over one, the send is off and says by how much. A panel row
with comments waiting sends nothing until you open the card. The asker gets each comment with its
passage, in the reply's `comments` and also written into its `note`. Sending comments without closing
the card is not offered. A machine whose akagent is older than this takes comments only inside a
choice or text answer's 1024-byte note, and no note on a notice; the panel says so. A click on a choice, a text box or a button
does only that, and a drag opens nothing. The card is read only there, with each figure on a line of its own (PNG, JPEG,
WebP, GIF or SVG, checked by content) drawn in place, no larger than its own size or 720 by 360 (a PNG
marked 144 dpi or more counts as half its pixels). The app's Markdown draws none, so the mod keeps a copy
under its `data/operator-attention-pictures` while the view is open. A figure that cannot be drawn is named
with the reason. An SVG is untrusted input: only plain drawing elements pass, and nothing that names
another file. The app's Markdown does not fold `<details>`, so the large view shows all of it. Running text is kept
to about 80 characters a line. The app cannot size a dialog to its content, so the view's size is worked
out from the text length and the window size the app saved, never past 0.85 of the window; the rest
scrolls. A readable card replaces the ask's detail, except on approvals and actions. The view's title,
detail and card text can be selected. Ctrl+C (or Cmd+C) on a selection in the card text copies its
Markdown source: list and step markers, emphasis, code, quotes, links, and whole table rows under
their header once it spans more than one cell. A click outside or Esc closes
it, and what you picked and typed is kept. Sending from it closes it. An ask that closed while it was open
cannot be answered there.

A terminal keeps Tab, so the keyboard gets into the open panel from the command palette: "Keyboard to
the Needs you panel's Open" puts it on the first card's "Open". Tab and Shift+Tab move among those
buttons, Enter or Space opens the large view, and closing it returns to the same button. Esc on a
button hands the keyboard back to the pane. Nothing else in the panel is a tab stop.

Esc in a note or answer box leaves the box and keeps the text. In the panel the keyboard goes back to
the pane; in the large view it stays with the view, and the next Esc closes it.

An agent that asks in chat and also sends an ask shows once, as the ask, with "Go to agent". The
terminal comes from the agent's `dispatch.launch` label or from `akagent operator listeners`.

**Auto-open** (on by default): a new decision ask opens the closed panel, once per ask, without
taking the keyboard. Low-urgency asks, notices, finished agents, stalled tasks, unread messages and
chat questions do not. Turn it off under Settings > Look, "Open Needs you for new decisions" (layout option
`attention_auto_open`).

**Stalled work** (on by default): when a stalled row appears, that machine's primary (its
machine coordinator) gets one inbox message naming the task, the reason and its parent, which
wakes it. The mod runs `bin/stall-notice` on the row's machine for this. A stall that clears and
returns after more recorded activity is told again; a new wording of the same one is not. The
primary's own task is left out. With no usable primary, or no dots or notes checkout there,
nothing is sent and the next reading of stalled tasks (every five minutes) tries again.
`~/.local/state/dots-herdr/stall-notice.log` on the row's machine says what became of each row. Turn it
off under Settings > Look, "Tell the primary about stalled tasks" (layout option
`attention_stall_notice`).

**Auto-close** (on by default): when the open panel's last item is addressed, it closes at once. An
answered or dismissed ask leaves the list as soon as akagent accepts it, so what you wait for is
that one command, on the ask's machine. It stays open if you opened it empty, while an answer is
being sent, and when items vanish because a machine stopped answering. An ask you are typing into is
still listed, so the panel stays; if that ask closes elsewhere, nothing is left to answer. An ask that is
withdrawn and sent again under a new id can close the panel and open it again. Turn it off under
Settings > Look,
"Close Needs you when done" (layout option `attention_auto_close`).

The inbox and Inspect dialogs name in their title the machine they run on, this computer included.

A stalled row opens on click to say what `akagent task stalled` reports, with "Inspect" (a terminal
running `akagent task inspect <id>` on the owning machine) and "Go to agent" when a terminal is
live. Nothing here changes a task.

A new blocking ask plays the attention sound, posts a toast while
the window is in front and the panel stays closed, and sets the Dock badge on macOS. A low-urgency
one plays no sound and posts no toast, but still counts in the bell and the badge.

It is trusted code with command access. It runs `akagent operator list|threads|status|answer|
dismiss|ack-fyi|listeners` and `akagent task stalled|inspect` here and, through herdr-core, on connected machines.
It watches akagent's local message folder and also polls it every 10 seconds (the watch does not fire
for a WSL folder). It checks `hc machine ls` on its 20-second remote poll: offline and removed
machines contribute no items, even if Herdr still has their agent and terminal records. Asks and
stalled tasks are read fresh when the machine reconnects. It reads the card files asks name, and starts
`akagent operator` in a terminal for "Open inbox". Listing asks also closes expired ones and files
other messages into threads, as `akagent operator` does. It keeps no store of its own and never
answers without a click.

Each reading is one program start that runs those queries together (the stalled one every five
minutes), with one try at a time per machine. A failed or cut start is tried again after 10 seconds,
then after twice as long each time up to 2 minutes; a success resets it. Once the last good reading
is over 2 minutes old, the panel says so and the bell shows `?`.

Turn it off: `herdr/install-mod.sh operator-attention remove` takes its nodes out of every layout,
then deletes the mod; set `DOTS_HERDR_ATTENTION=0` so setup does not bring it back. To stop
all operator asks instead, create `operator.disabled` in the akagent state folder; the panel then
says the inbox is off.
