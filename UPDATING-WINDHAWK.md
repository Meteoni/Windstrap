# Moving to another Windhawk version

Windstrap builds Windhawk's own engine and settings parser, so those follow it by themselves. The parts below were rebuilt here to behave the same, and nothing notices if Windhawk's version changes.

1. Run `.\update-windhawk.ps1` with the release's tag. It stops if the engine patch no longer applies, reports compiler flags that differ, and lists the rows below whose files changed. The two files that the patch changes, `mod.cpp` and `customization_session.cpp`, are always among them.
2. For each of those rows, compare the two versions of Windhawk's file in `build/deps`, and change Windstrap's to match. Add new parts to the table.
3. Install that Windhawk version for its compiler, and run `.\build-kit.ps1 -Restore`.
4. Run the [tests](README.md#test-windstrap), including `check-mods.py` with a current copy of the mod collection. Compare the mods that fail with the last run.
5. Update an app that was bundled before, and check that its settings are still there and its mods still load.

Keep Windhawk's behavior and wording unless there is a reason not to. The differences that are meant are in the last section.

## What to compare

Windhawk's files are below its `src` folder.

| What | Windhawk | Windstrap |
| --- | --- | --- |
| The options and settings that the engine reads for each mod, and their names | `windhawk/engine/mod.cpp`, `windhawk/engine/mods_manager.cpp`, `windhawk/engine/storage_manager.cpp`, `windhawk/shared/portable_settings.cpp` | `src/runtime/engine_session.hpp` |
| Which programs mods stay out of, and how patterns match | `windhawk/engine/process_lists.h`, `windhawk/engine/path_matching.cpp`, `windhawk/engine/customization_session.cpp` | `src/runtime/engine_session.hpp` |
| How a mod gets a process of its own | `windhawk/engine/tool_mod_process.cpp` | `src/entries.hpp`, `src/runtime/engine_session.hpp` |
| What the engine reports about loaded mods and symbols | `windhawk/engine/session_metadata_store.cpp` | `src/engine_status.hpp` |
| When two crashes of Explorer stop the mods | `windhawk/app/event_viewer_crash_monitor.cpp` | `src/runtime/start-bundle.cpp` |
| Dark tray menus | `windhawk/app/dark_mode.cpp` | `src/runtime/start-bundle.cpp` |
| Reading the debug output for the log | `windhawk-core/ui/src/logwindow/capture.rs` | `src/runtime/debug_output.hpp` |
| Which processors a mod is compiled for | `windhawk-core/domain/src/compile_targets.rs` | `src/authoring.cpp` |
| Compiler flags. `tests/verify-flags.py` compares them. | `windhawk-core/core/src/services/compiler/flags.rs` | `src/authoring.cpp` |
| Metadata and annotations of settings, such as `$format`. The parser is Windhawk's, but something new needs an editor here. | `windhawk-core/domain/src/metadata.rs`, `windhawk-core/domain/src/settings/transform.rs`, `windhawk-core/domain/src/settings/strict.rs` | `src/authoring.cpp`, `src/ui/launcher.cpp` |
| Names of settings in groups and lists | `windhawk-core/domain/src/settings/flat_key.rs`, `windhawk-core/domain/src/settings_codec.rs` | `src/settings_model.hpp` |
| Settings that a new version of a mod adds | `windhawk-core/core/src/services/install/migrate.rs` | `src/settings_model.hpp` |
| The settings page: editors, texts, hints, and resetting | `windhawk-frontend/apps/windhawk-frontend/src/app/panel/mod-details/tabs/settings/ModDetailsSettings.View.tsx`, `windhawk-frontend/apps/windhawk-frontend/src/app/panel/mod-details/tabs/settings/core/settingDefaults.ts` | `src/ui/launcher.cpp` |
| When a setting is shown | `windhawk-frontend/apps/windhawk-frontend/src/app/panel/mod-details/tabs/settings/core/visibility.ts` | `src/ui/launcher.cpp` |
| Drop-downs | `windhawk-frontend/apps/windhawk-frontend/src/app/panel/mod-details/tabs/settings/core/dropdownOptions.ts` | `src/ui/launcher.cpp` |
| Shortcuts | `windhawk-frontend/apps/windhawk-frontend/src/app/panel/mod-details/tabs/settings/core/hotkey.ts` | `src/ui/launcher.cpp` |
| Colors, paths, and numbers | `windhawk-frontend/apps/windhawk-frontend/src/app/panel/mod-details/tabs/settings/core/settingColors.ts`, `windhawk-frontend/apps/windhawk-frontend/src/app/panel/mod-details/tabs/settings/core/settingFormats.ts`, `windhawk-frontend/apps/windhawk-frontend/src/app/panel/mod-details/tabs/settings/core/settingValues.ts` | `src/settings_model.hpp`, `src/ui/launcher.cpp` |
| Settings as text | `windhawk-frontend/apps/windhawk-frontend/src/app/panel/mod-details/tabs/settings/core/yamlConverter.ts`, `windhawk-frontend/apps/windhawk-frontend/src/app/panel/mod-details/tabs/settings/core/editorState.ts` | `src/ui/text-settings.cpp` |
| The Advanced tab | `windhawk-frontend/apps/windhawk-frontend/src/app/panel/mod-details/tabs/ModDetailsAdvanced.tsx` | `src/ui/launcher.cpp` |

## Meant to be different

- Settings whose names a mod no longer has are dropped when the app starts. Windhawk keeps them.
- Text that doesn't fit the settings of a new version is written anew, without its comments.
- In settings as text, an empty line, a number, or true and false are fine for a setting that holds text. Windhawk asks for quotes.
- When the own process of a mod ends by itself, the mod also leaves other programs until it is started again.