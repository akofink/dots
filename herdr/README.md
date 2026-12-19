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
