# Herdr desktop preferences

Opt-in and applied by hand; setup installs nothing from here.

`settings-fragment.json` is what a trial of the stock sidebar kept: helper rows folded (a blocked
helper still unfolds) and letter space marks. Set the same choices in Settings > Look, or merge the
`layouts.main` keys into the app's `settings.json` without replacing the file (on Windows,
`%USERPROFILE%\.config\herdr-app\settings.json`). The window applies them without a restart.
To undo, remove `space_marks` and `helpers`.

A folded parent can show Done while its helpers are still working; the helper count beside it opens them.

No separate focus layout: `Ctrl+Shift+B` in the stock `main` layout already hides and restores the sidebar.

`herdr-child <task-id>` reports where a task's terminal is without moving the window.

## vim-peek: open clicked files in vim

`mods/vim-peek` is a link mod: Ctrl-click (Cmd-click on macOS) a file in a terminal and it opens in
vim, at the clicked line and column, on the machine that has the file, in a modal dialog with the
keyboard. `:q` closes the dialog and removes its terminal; **✕ end vim** kills vim, leaving unsaved
text only in its swap file. URLs, images, documents such as PDFs, and missing files
keep the usual behavior.
The dialog cannot be dragged: a floating window could, but cannot be given the keyboard when it
opens (Herdr 0.1.21).

It is trusted code with command access. It needs `hc` and `vim` on the machine with the file.

Install, on each machine that shows the window:

1. Link handlers only work from a personal layout. If the shown layout is a shipped one (`main`),
   duplicate it once: `herdr-app do layout.clone '{"name":"main","as":"personal"}'`. A duplicate
   looks the same but no longer receives Herdr's updates to `main`.
2. `herdr/install-vim-peek.sh` (on WSL it finds the Windows app home).
3. Check that the layout file has `"link_handlers": ["vim-peek"]` at its root (Herdr adds it the
   first time it sees the mod; put any image viewer before it), then run
   `herdr-app check <app home>/mods/vim-peek`.

Run step 2 again after updating this repository.

Revert: `herdr/install-vim-peek.sh remove`, then `herdr-app do layout.switch '{"name":"main"}'` and
delete `layouts/personal.json` in the app home. Deleting `vim-peek` from `link_handlers` alone turns
it off.

If the dialog goes away while vim is still running (the app quits, say), vim keeps
running unseen with its unsaved text: `hc ls` lists it, `hc attach <address>` returns to it.
