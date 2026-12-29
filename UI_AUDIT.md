# Windstrap UI audit

Date: 2026-12-29. Sections 1–3 describe the app before the fixes. All 12 bugs were fixed afterwards; see "Fixes" below.

## Fixes (Phase 5)

Each fix was checked by repeating the steps from section 1 on a build of the fixed code. By agreement, only bug 10 has an automated test.

| Bug | Change | Checked on the fixed build |
|---|---|---|
| 1 | `launcher.cpp:1070`, `:1164`: suggestions are boxed items | Both show suggestions and nothing crashes. A suggested font was chosen; in the shortcut dialog the key was typed, not chosen from the list |
| 2 | `launcher.cpp:2024`: `AcceptsReturn` before the text | Flat and grouped settings are the same after Update draft and Apply |
| 3 | `launcher.cpp:403`: compares the selected item | Both directions, module to module, Home and back |
| 4 | `launcher.cpp:68`: unsaved text is kept with the module | Kept when switching tabs, after YAML and after a failed save; closing asks; it no longer asks after saving or emptying |
| 5 | Logging is read from all members | Mixed shows an empty box; choosing None turns it off |
| 6 | `launcher.cpp:1753`: controls go back to the saved value | Debug logging and "Ignore lists" with a read-only file; text typed elsewhere stays |
| 7 | `launcher.cpp:72`: Apply is also possible after a load error | Nothing changed: no message. Damaged file: Apply repairs it, then Restart starts the module |
| 8 | `launcher.cpp:1350`: rows follow the module | Off with the top switch; one click on a row turns it on or off |
| 9 | `launcher.cpp:504`: the message has a time limit | Gone after a few seconds, and at once when the module is turned off |
| 10 | `start-bundle.cpp`: a second request counts as accepted | By hand, and in `verify-runtime.py`: fails on the old build, passes on the new one |
| 11 | `bundler.cpp`: Remove updates the default name | Unnamed app follows the first mod; a name typed by hand stays |
| 12 | `launcher.cpp:398`, `progress_window.hpp`: a message on failure | With the test app frozen so that it could not answer |

`verify-bundle.py` and `verify-runtime.py` both pass on the fixed build. In section 2, **FAIL** rows are the state before the fixes, and all of them were rechecked except "Critical system processes", which shares its code with "Ignore lists". Rows marked NOT CHECKED are still not checked. Line numbers in sections 1–3 are from before the fixes.

## What was audited

The working tree was being edited by someone else while the audit ran, so results come from several builds. Each result names its build.

| Build | Source | Notes |
|---|---|---|
| **D** | Working tree at 01:33 | The reference for this report. Every open bug was reproduced here unless its entry says otherwise. |
| C | Working tree at 01:19 | Same `bundler.cpp` and `tray_editor.hpp` as D. |
| B | Working tree at 01:12 | |
| A | Kit already present at 00:50 | Older Bundler code. |

- Line numbers refer to the working tree at 01:51. `launcher.cpp` and `bundler.cpp` are identical to build D there. Two files changed after D: an icon in `settings.xaml`, and how `worker_preferences.hpp` renames a full log. The second change was not tested.
- File names without a folder: `launcher.cpp`, `bundler.cpp`, `tray_editor.hpp`, `progress_window.hpp`, `settings.xaml` and `bundler.xaml` are in `src/ui/`. `start-bundle.cpp` and `mod-host-library.cpp` are in `src/runtime/`.
- The apps were driven through Windows UI Automation, with bundles made from the repo's test fixtures. The repo's own tests were not run until Phase 5.

## 1. Bugs, worst first

| # | Bug | Severity | Status |
|---|---|---|---|
| 1 | Typing in a font field or the shortcut dialog crashes Settings | Critical | REPRODUCED |
| 2 | "Edit as YAML" keeps only the first line and wipes the other settings | Critical | REPRODUCED |
| 3 | Switching from Advanced back to Settings does nothing (known bug 1) | High | REPRODUCED |
| 4 | Unsaved text on the Advanced page is lost without a warning | Medium | REPRODUCED |
| 5 | Debug logging shows "None" while a combined module is logging | Medium | REPRODUCED |
| 6 | After a failed save, controls show a value that was not saved | Medium | REPRODUCED |
| 7 | Restore says "Apply to save" but Apply is disabled | Medium | REPRODUCED |
| 8 | Switches of combined modules go stale | Medium | REPRODUCED |
| 9 | "Saved." never goes away and hides the module's status | Medium | REPRODUCED |
| 10 | Double-clicking Restart reports a failure that did not happen | Low | REPRODUCED |
| 11 | An app keeps the name of a mod that was removed | Low | REPRODUCED |
| 12 | Resume, and Restart in the progress window, ignore failures | Low | PROVEN FROM CODE |
| – | Log button missing (known bug 2a) | – | Fixed in the working tree by someone else |
| – | Log message misleading (known bug 2b) | – | Fixed in the working tree by someone else |

### 1. Typing in a font field or the shortcut dialog crashes Settings
- **Steps:** Open a module that has a font setting and change the font. Or: a shortcut setting > "…" > "Enter shortcut manually…" > type a key name.
- **Expected:** A list of suggestions.
- **Actual:** Settings closes within a few seconds and unsaved changes are lost. The app itself keeps running. Windows logs a crash in `Microsoft.UI.Xaml.dll`, code `0xc000027b`.
- **Cause:** The suggestions are passed to `ItemsSource` as a list of `hstring` (`launcher.cpp:1051`, `launcher.cpp:1145`). The other lists in the app use `IInspectable` items and work (`launcher.cpp:1364`, `bundler.cpp:1571`).
- **Smallest fix:** Use `single_threaded_vector<Windows::Foundation::IInspectable>()` and append `box_value(...)` in both places.
- **Evidence:** The font field crashed every time it was tried. In a scratch copy with only the font line changed, the suggestions appeared and nothing crashed. The shortcut dialog, left unchanged in that copy, still crashed. Text was entered through UI Automation, not a physical keyboard.

### 2. "Edit as YAML" keeps only the first line and wipes the other settings
- **Steps:** Open a module with several settings > Advanced > Edit as YAML… > Update draft, without typing anything > Apply.
- **Expected:** Nothing changes.
- **Actual:** The box shows only the first line. `{Style, Hidden, Restart}` was saved as `{Style}`; the others were dropped. Modules with grouped settings show the error "General expects a mapping" instead.
- **Cause:** `launcher.cpp:1976` sets the text before `launcher.cpp:1979` turns on `AcceptsReturn`. A single-line box cuts the text at the first line break.
- **Smallest fix:** Move `editor.AcceptsReturn(true)` above `editor.Text(...)`.

### 3. Switching from Advanced back to Settings does nothing (known bug 1)
- **Steps:** Open a module > Advanced > Settings. Or: on Advanced, choose another module in the sidebar.
- **Expected:** The Settings page.
- **Actual:** The Settings tab is highlighted but the page is still Advanced, and there is no Restore button. Clicking Settings again does nothing. Going Home and back recovers.
- **Cause:** `launcher.cpp:392` asks whether item 1 `IsSelected()`. When the event fires, the old item still says yes, so line 393 decides nothing changed. `go_to` (`launcher.cpp:555`) takes the same path, so opening a module from the sidebar is affected too.
- **Smallest fix:** `const bool wanted = bar.SelectedItem() == bar.Items().GetAt(1);`
- **Note:** Fix bug 4 together with this. Once the tabs work, switching them rebuilds Advanced and discards text typed there.

### 4. Unsaved text on the Advanced page is lost without a warning
- **Steps:** Type in a custom process list and close the window. Or type there, then use Edit as YAML > Update draft.
- **Expected:** The "Unsaved settings" question, or the text is still there.
- **Actual:** The window closes without asking, or the text disappears. Nothing is saved.
- **Cause:** `unsaved()` (`launcher.cpp:520`) only looks at settings drafts. The text exists only in the text box (`launcher.cpp:1738`), and `render()` rebuilds it from the saved file. By the same code, unsaved text in the JSON box (`launcher.cpp:1657`) is lost too; that was not tested.
- **Smallest fix:** Keep the unsaved text in `ModulePage`, use it when the page is rebuilt, and include it in `unsaved()`.

### 5. Debug logging shows "None" while a combined module is logging
- **Steps:** Combine modules that run on their own with ones that load into other programs. Have Mod logs on for only one of the first kind, for example from before they were combined. Open Advanced.
- **Expected:** An empty box, as for other mixed values.
- **Actual:** The box shows None. Choosing None changes nothing, so the module keeps logging until another value is chosen first.
- **Cause:** `launcher.cpp:1696` reads only the members that load into other programs, but a change is written to all members (`launcher.cpp:1716`).
- **Smallest fix:** Read the logging values from `members`, and keep `sources` for the process options.

### 6. After a failed save, controls show a value that was not saved
- **Steps:** Make the module's `preferences.json` read-only, then change Debug logging or "Ignore mod inclusion/exclusion lists".
- **Expected:** The control goes back to the saved value.
- **Actual:** "Could not save this option." appears, but the box shows Mod logs and the switch shows On. The file is unchanged.
- **Cause:** `launcher.cpp:1712-1718` and `launcher.cpp:1791-1793` never restore the control. `set_start_in_tray` (`launcher.cpp:638-643`) does this correctly.
- **Smallest fix:** Queue a `render()` when a save fails, as `set_start_in_tray` does. Do bug 4 first, or this will discard typed text.

### 7. Restore says "Apply to save" but Apply is disabled
- **Steps:** (a) Click Restore on a module that already has its defaults. (b) Damage `settings.json`, open the module, click Restore.
- **Expected:** (a) No message, or one that is true. (b) Apply saves the defaults and repairs the file.
- **Actual:** "Defaults loaded. Apply to save." stays while Apply is disabled. In (b) the file stays damaged. The way out is to change any setting and apply it, which nothing tells the user. The module still showed "The module could not be loaded" after that, and ran the next time the app started.
- **Cause:** `launcher.cpp:421` always shows the message, but Apply depends on `changed()` (`launcher.cpp:69`, `launcher.cpp:1333`). After a load error, the defaults are recorded as already saved (`launcher.cpp:274-277`).
- **Smallest fix:** Show the message only if the page changed. After a load error, leave `committed` empty so the page counts as changed.
- **Builds:** (a) D, C, B and A. (b) C.

### 8. Switches of combined modules go stale
- **Steps:** Open a combined entry > Advanced. Turn it off with the switch at the top.
- **Expected:** The switches of its modules turn off too.
- **Actual:** They stay On although the modules have stopped. The first click on one only corrects the switch and does nothing else.
- **Cause:** The row switches are set once, when the page is built (`launcher.cpp:1686`). `refresh_status` updates only the top switch (`launcher.cpp:1330`).
- **Smallest fix:** Keep the row switches and update them in `refresh_status`.

### 9. "Saved." never goes away and hides the module's status
- **Steps:** Change Debug logging on Advanced, then turn the module off.
- **Expected:** The footer returns to the live status, as it does after "Settings saved."
- **Actual:** The footer still says "Saved." after the module has stopped. A later error would be hidden too.
- **Cause:** The entry's notice always wins (`launcher.cpp:1345`), and `poll` only clears page notices (`launcher.cpp:493-500`).
- **Smallest fix:** Give the entry's notice the same time limit, and clear it when a member's state changes.

### 10. Double-clicking Restart reports a failure that did not happen
- **Steps:** Double-click Restart on Advanced.
- **Expected:** One restart and no error.
- **Actual:** The module restarts and runs, but "Could not restart the module." stays.
- **Cause:** The host answers the second request with "failed" because a restart is already under way (`start-bundle.cpp:694`).
- **Smallest fix:** Return 1 there when the module is enabled and already stopping.

### 11. An app keeps the name of a mod that was removed
- **Steps:** In the Bundler, leave the app unnamed and add two mods. Remove the first.
- **Expected:** The default name follows the mod that is now first.
- **Actual:** The app keeps the removed mod's name, although the name was never edited.
- **Cause:** Remove (`bundler.cpp:1329-1337`) does not update the default name. Adding does, but only for the first mod (`bundler.cpp:612`).
- **Smallest fix:** In Remove, call `use_default_name()` if the name was not edited and mods remain.

### 12. Resume, and Restart in the progress window, ignore failures
- **Expected:** A message when the app does not respond or refuses, as Restart on Advanced gives.
- **Actual:** Nothing would be shown. The failure was not provoked in the running app.
- **Cause:** Both discard the result: `ask_host(host, HostAction::resume_engine); poll();` (`launcher.cpp:390`) and `ask_host(host, HostAction::restart, id); poll();` (`progress_window.hpp:183`).
- **Smallest fix:** Show an error when the result is 0.

### Known bug 2: logging
Both parts were reproduced in builds A, B and C. The logging code was then rewritten in the working tree during this audit, by someone else.

| | Cause in build C | Build D |
|---|---|---|
| 2a. Button missing | The button was only created for modules with their own process | One button on every Advanced page, plus a sidebar item while anything is logging |
| 2b. "Turn on debug logging first" although it is on | The check was whether the log file existed, not whether logging was on | "Nothing has been logged so far." if logging is on, "Turn on debug logging first." if it is off |

The closest text to "no mods have logs enabled" in the source was the message in 2b.

The whole chain was checked in build D, for a module with its own process and for one inside another program: choice > saved > message written to `data/log.txt`. Opening the log was not clicked in build D, because it opens in your text editor. `verify-runtime.py:391` has a new test for the log file, but it does not cover the button or messages.

### Also fixed during the audit
- Settings inside a collapsible heading could not be reached by screen readers in build A. They can in C.
- A failed switch on Home gave no message in build A. It does in B.

## 2. Inventory and coverage

**PASS** means the listed states were run in the named build, or follow from the cited line where marked "code". **NOT CHECKED** states are listed so the gaps are visible.

### Settings app: frame and Home

| Control | Handler | Shown or enabled when | States checked | Result |
|---|---|---|---|---|
| Sidebar modules | `launcher.cpp:367` | More than one entry | 1 and many entries, from Home and from Settings (C, D) | PASS |
| Sidebar modules, from Advanced | `launcher.cpp:548` | Same | Module to module (D) | **FAIL (3)** |
| Show log output (sidebar) | `launcher.cpp:435` | Any module is logging (`:630`) | None, one on, off again (D). Click not run | PASS |
| Start in tray / Start hidden | `launcher.cpp:437`, `:638` | Enabled if the app runs at startup | Disabled when startup is off (C) | PASS |
| Start in tray, changing it | Same | Same | Needs startup on | NOT CHECKED |
| Run at startup (sidebar) | `launcher.cpp:436`, `:1551` | More than one entry | Shows "Off" (C) | Change NOT CHECKED |
| Quit | `launcher.cpp:528` | Always | Cancel, confirm (C) | PASS |
| Quit with unsaved changes, or no response | `launcher.cpp:531`, `:534` | | | NOT CHECKED |
| Module switch on Home | `launcher.cpp:1465`, `:600` | Off while stopping | On, off, failed save (B) | PASS |
| Settings button on Home | `launcher.cpp:1500` | Always | Opens the module (A) | PASS |
| Resume (Paused bar) | `launcher.cpp:390` | Engine paused | Code only | **FAIL (12)** |
| Close window | `launcher.cpp:482`, `:521` | | Changed settings: Keep editing, Discard (A) | PASS |
| Close window, text on Advanced | `launcher.cpp:520` | | Process list (D) | **FAIL (4)** |

### Settings app: module page

| Control | Handler | Shown or enabled when | States checked | Result |
|---|---|---|---|---|
| Module switch at the top | `launcher.cpp:387` | Not on a section's page | Single, combined (D) | PASS; member rows **FAIL (8)** |
| Settings / Advanced tabs | `launcher.cpp:391` | Same | To Advanced (D) | PASS |
| Same, back to Settings | `launcher.cpp:392` | Same | Many (D); single, combined (C) | **FAIL (3)** |
| Search | `launcher.cpp:399` | Pages with sections | Match, no match, clear (A) | PASS |
| Breadcrumb | `launcher.cpp:407` | On a section's page | Back (A) | PASS |
| Alt+Left, mouse Back | `launcher.cpp:411`, `:415` | Always | | NOT CHECKED |
| Section link | `launcher.cpp:1862` | Sections on separate pages | Open, unsaved dot (A) | PASS |
| Restore | `launcher.cpp:417` | Settings tab | With changes (A) | PASS |
| Same, nothing changed or damaged file | `launcher.cpp:421` | Same | D, C | **FAIL (7)** |
| Apply | `launcher.cpp:425` | Something changed | Running, off, repeated (A, D) | PASS |
| Apply, module rejects it or no response | `launcher.cpp:1957-1960` | | | NOT CHECKED |

### Settings app: setting editors

| Editor | Handler | States checked | Result |
|---|---|---|---|
| Switch | `launcher.cpp:878` | On, off, shows/hides others (A) | PASS |
| Choice | `launcher.cpp:916` | Fixed and dynamic, saved (D) | PASS |
| Number with slider | `launcher.cpp:964`, `:972` | Number entered, saved (D) | PASS; dragging NOT CHECKED |
| Number without slider | `launcher.cpp:987` | | NOT CHECKED |
| Text | `launcher.cpp:1206` | Changed, saved (A) | PASS |
| Colour, as text | `launcher.cpp:995` | Changed (D), saved (C) | PASS |
| Colour picker | `launcher.cpp:1017` | | NOT CHECKED |
| File, folder: text | `launcher.cpp:1206` | Changed (D) | PASS |
| Browse… | `launcher.cpp:1214` | Opens a Windows dialog | NOT CHECKED |
| Font | `launcher.cpp:1038` | Match, partial, no match (D) | **FAIL (1)** |
| Shortcut, by keys | `launcher.cpp:1090` | Needs real key presses | NOT CHECKED |
| Enter shortcut manually… | `launcher.cpp:1116` | Typing a key (D) | **FAIL (1)** |
| Clear shortcut | `launcher.cpp:1189` | Cleared, saved (D) | PASS |
| List: Add, Move up, Remove, Clear | `launcher.cpp:848`, `:831`, `:852` | 1 and 2 items, saved; clear kept after reopening (D) | PASS |
| List: Move down | `launcher.cpp:833` | Same line as Move up | PASS (code) |
| Restore default (one setting) | `launcher.cpp:1270` | | NOT CHECKED |

### Settings app: Advanced page

| Control | Handler | Shown when | States checked | Result |
|---|---|---|---|---|
| Restart | `launcher.cpp:1646` | Always | Once, module off (A, C) | PASS |
| Same, double click | `start-bundle.cpp:694` | | D | **FAIL (10)** |
| Turn on (combined rows) | `launcher.cpp:1686` | Combined | After the top switch (D) | **FAIL (8)** |
| Debug logging | `launcher.cpp:1712` | Always | Off, on, off (D) | PASS; status **FAIL (9)** |
| Same, mixed values | `launcher.cpp:1696` | Combined | Mixed (D) | **FAIL (5)** |
| Same, failed save | `launcher.cpp:1718` | | D | **FAIL (6)** |
| Show log output | `launcher.cpp:631` | Always | No log yet with logging off and on (D) | PASS; opening it NOT CHECKED in D |
| JSON: Load, Save | `launcher.cpp:1671`, `:1659` | Save needs text | Load, valid, invalid (A, C, D) | PASS |
| Edit as YAML… | `launcher.cpp:1966` | Always | Flat (D), grouped (C) | **FAIL (2)** |
| Process lists: Save | `launcher.cpp:1747` | Loads into other programs | Valid, invalid characters (A) | PASS |
| Same, unsaved | `launcher.cpp:1738` | Same | Closing (D), YAML (C) | **FAIL (4)** |
| Process lists: Ctrl+S | `launcher.cpp:1773` | Same | Needs real key presses | NOT CHECKED |
| Ignore lists | `launcher.cpp:1801` | Same | Failed save (D) | **FAIL (6)** |
| Critical system processes | `launcher.cpp:1802` | Same | Same code as Ignore lists | **FAIL (6)** (code) |
| Start in tray, Run at startup | `launcher.cpp:1807`, `:1814` | One entry only | Startup off | NOT CHECKED |
| Quit | `launcher.cpp:1823` | One entry only | Cancel, confirm (C) | PASS |

### Tray and progress window

| Control | Handler | States checked | Result |
|---|---|---|---|
| Tray left click | `start-bundle.cpp:786-790` | Opens Settings (C), message sent by script | PASS |
| Tray right click, menu items | `start-bundle.cpp:648`, `:638` | | NOT CHECKED |
| Progress window: Restart | `progress_window.hpp:183` | Code only | **FAIL (12)** |
| Progress window: Open settings, Close | `progress_window.hpp:193`, `:135` | | NOT CHECKED |

### Bundler

| Control | Handler | States checked | Result |
|---|---|---|---|
| App name | `bundler.cpp:164`, `:174` | Valid, empty, invalid (A); default returns (D) | PASS |
| Default name after Remove | `bundler.cpp:1329` | D | **FAIL (11)** |
| Administrator, ARM64, Export to Windhawk | `bundler.cpp:155`, `:158`, `:161` | On, off, saved (A) | PASS |
| Output folder | `bundler.cpp:181`, `:192` | Empty, occupied, new (A) | PASS |
| Reset output | `bundler.cpp:193` | D | PASS |
| Compiler path | `bundler.cpp:288-298` | Typed: "Press Enter to use this folder." (A); blocks Bundle (D) | PASS; Enter NOT CHECKED |
| Reset compiler | `bundler.cpp:286`, `:902` | Disabled while no compiler was chosen (D) | PASS; click NOT CHECKED |
| Background: None, Live wallpaper | `bundler.cpp:230-231` | C | PASS |
| App icon, Background image, Browse, Choose compiler | `bundler.cpp:199`, `:232`, `:245`, `:280` | Open Windows dialogs | NOT CHECKED |
| Reset app icon | `bundler.cpp:217` | Missing icon (C) | PASS |
| Add mods, drag and drop | `bundler.cpp:256`, `:258-265` | Open a dialog or need the mouse | NOT CHECKED |
| Profile: New, Duplicate, Delete | `bundler.cpp:424-443`, `:454` | C | PASS |
| Bundle | `bundler.cpp:278`, `:1718` | 1 and many; blocked, succeeded, compile error, app running (A) | PASS |
| Cancel | `bundler.cpp:279` | While building (A) | PASS |
| Close while building | `bundler.cpp:124`, `:711` | | NOT CHECKED |
| Module name | `bundler.cpp:1172` | Set, cleared (A) | PASS |
| Module icon: search, choose, reset | `bundler.cpp:1601`, `:1547`, `:1645` | D | PASS |
| Module icon: Browse all, own picture | `bundler.cpp:1602`, `:1620` | | NOT CHECKED |
| Settings layout | `bundler.cpp:1229` | Pages, Automatic (C) | PASS |
| Move up, Move down | `bundler.cpp:1245` | Modules (C), group members (D) | PASS |
| Combine with, Separate, Description | `bundler.cpp:1320`, `:1287`, `:1269` | 2 members (D) | PASS |
| Separate (whole group) | `bundler.cpp:1259` | A | PASS |
| Remove module | `bundler.cpp:1329` | Valid, missing source (C, D) | PASS |
| View build log | `bundler.cpp:1350` | Shown after a compile error (A); not clicked | PASS |
| Locate…, Try again | `bundler.cpp:1348`, `:1349` | | NOT CHECKED |
| Turn on administrator (suggestion) | `bundler.cpp:1358` | | NOT CHECKED |
| Settings preview | `launcher.cpp:2006` | Fields are disabled, so bug 1 is not reachable (D) | PASS |
| Tray: Show icon, Left click | `tray_editor.hpp:549`, `:556` | Never, Always; click action (C) | PASS |
| Tray: Right click | `tray_editor.hpp:557` | | NOT CHECKED |
| Tray: add item, Label, Module, Remove | `tray_editor.hpp:356`, `:535`, `:540`, `:525` | Toggle (C), Restart (D) | PASS |
| Tray: drag and drop, keyboard | `tray_editor.hpp:70-88`, `:605` | | NOT CHECKED |

### Stored state

All of it is on disk and survives a restart. Paths are under the app's `data` folder.

| State | Default | Written by | Read by | Damaged file |
|---|---|---|---|---|
| `<id>/settings.json` | Mod's defaults | Settings (Apply) | Settings, host | **FAIL (7)** |
| `<id>/preferences.json`: enabled, logging, process lists | On, off, empty | Host | Host, Settings | Defaults are used (A) |
| `<id>/controller.json` | – | Host | Settings, progress window | NOT CHECKED |
| `<id>/sections.json`: open headings | Set by the mod | Settings | Settings | NOT CHECKED |
| `host.json`: enginePaused | false | Host | Host, Settings | NOT CHECKED |
| `window.json`: size, sidebar, startInTray | startInTray on | Settings | Settings, host (`start-bundle.cpp:212`) | NOT CHECKED |
| `log.txt` | None | Host, modules | Opened by Settings | – |
| Bundler `project*.json`, `window.json`, `compiler.json` | New project | Bundler | Bundler | NOT CHECKED |

Kept in memory only: the open page and tab, search text, messages, and unsaved text on Advanced (bug 4).

**Handlers and settings without a partner:** No control without a handler and no unused handler was found. `restartLabel` and most of `presentation` are read but cannot be set in the Bundler; they are project file options, and the README documents `presentation`. No setting is saved and never read.

### States from Phase 2

| State | Checked |
|---|---|
| Modules | 0 (Bundler), 1, 2 and many; mixed settings; compile error; missing source; damaged settings |
| Logging | Off for all, on for some, no log yet, log present. On for all: NOT CHECKED |
| App | First run, existing files, damaged files, busy building, after an error, after a restart |
| Navigation | Home, modules, tabs, sections and back, with and without changes. While modules are starting or stopping: NOT CHECKED |

## 3. What could not be checked, and why

| Not checked | Reason |
|---|---|
| Changing Run at startup, and Start in tray with it on | It would register a real scheduled task on this PC |
| Windows file and folder dialogs, and what follows from them | They need the mouse and keyboard, and the PC was in use |
| Alt+Left, mouse Back, Ctrl+S, Enter in the compiler path, recording a shortcut, all drag and drop | Same |
| Tray menu and its items | Same |
| Paused bar, progress window | They need an engine crash or a symbol download, which was not provoked |
| An app that does not respond | Not provoked, so its messages are only known from the code |
| Asking for administrator rights | It needs a Windows prompt to be accepted |
| Narrow windows, other languages, high contrast, touch | Not tried |
| The remaining NOT CHECKED rows | They could be automated, but were not run |
| UI updates from the wrong thread | Only read in the code; none found |

The audit ended here. The fixes that followed are listed at the top.
