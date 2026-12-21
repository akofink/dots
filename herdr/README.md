# Herdr desktop preferences

`setup.sh` (module `herdr`) applies this on any machine that has the app. `syncdots` only pulls the
files; it does not run this module, so after a change run `./setup.sh --only herdr`. The module
merges `settings-fragment.json` into the app's `settings.json`, copies `themes/*.json` into the
app's `themes/`, and installs or refreshes the vim-peek mod. Without the app it does nothing and
prints nothing; it needs no network, never prompts, and a failure there does not fail setup. The app home is `$HERDR_APP_HOME`, the Windows
profile's `.config/herdr-app` on WSL, otherwise `~/.config/herdr-app`.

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
