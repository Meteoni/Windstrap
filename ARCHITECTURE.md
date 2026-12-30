# Architecture and implementation

## Product boundaries

**Windstrap Bundler** is the authoring tool. It generates self-contained tray apps with an on-demand Settings window. The public demos use the included fixtures. The optional **Desktop Tools** recipe uses locally supplied MultiWM and Virtual Desktop Helper sources. An app definition can customize their presentation by stable mod ID and original setting key.

The bundler and Settings run on Windows 11 x64 and use C++/WinRT and XAML with MSBuild. The tray host and tool mod host use LLVM-MinGW. The bundler uses Windhawk's own settings parser. A generated app consumes its compiled catalog directly.

Windhawk's own engine, built from the pinned source with [a small patch](src/engine/windhawk-engine.patch), loads every mod. Where a mod runs is decided at build time by Windhawk's rules and recorded in the catalog. A mod can do both:

- **Its own process** (`ownProcess`). Tool mods name one of Windhawk's tool mod hosts, or `windhawk.exe` and have a tool mod's code: the header's marker, or the launcher that older mods bring. The engine loads them into `ModHost.exe`.
- **Other programs** (`targets`). These are the remaining programs that the mod names. A mod that names none loads into the ones that the user adds to its inclusion list.

## Authoring and build pipeline

1. **Select input.** Accept one or more original `.wh.cpp` files from drag and drop or file picker. Keep the simple default flow source-first. An authoring project definition can carry app identity, ordered modules, source paths, presentation overrides and privilege choice so a GUI build can be reproduced from CI. Make it possible to use the same packaging implementation from a CLI.
2. **Select a compiler.** Find Windhawk's compiler or let the author select the folder it's in. It is LLVM-MinGW with a renamed C++ runtime and added C++/WinRT and WinUI headers, so a stock LLVM-MinGW can't compile mods that use WinRT. A compiler named by the environment is never replaced by another one. Windstrap supplies the pinned Windhawk headers and import library and probes the selected compiler with an x64 build. Only a file named like Windhawk's compiler is ever run, and a probe that hangs is stopped. The authoring parser can inspect settings before this step.
3. **Compile from a snapshot.** Read each source once at build start and convert BOM-marked UTF-16 to UTF-8. Parse metadata and settings and compile the same UTF-8 snapshot. Reuse Windhawk's target, standard and build defines, compiler options, applicable headers and compatibility flags. Preserve compiler diagnostics by module and source location. Capture the snapshot hash, DLL hash, compiler and SDK versions, architecture, and compatibility/catalog version. Keep the mod binaries intact for both channels.
4. **Preflight.** Check duplicate IDs, source validity, target architecture, actual PE imports and exports, required callbacks or markers, and additional DLL dependencies. Make failures actionable and scoped to the relevant module. Detect both stock pasted launchers and modern header-based tool mods.
5. **Publish.** Assemble into a staging directory named after the app ID, then move the new build's folder beside the earlier one and replace the app's program last. The program names its build, so until then the app stays the earlier one, and whatever an interrupted build left is removed by the next. The zip for sharing is made from the staging directory, so it can't contain anything from the output folder, such as settings and logs. Sources, combined modules, tray targets, pictures, and the output folder are checked before anything is compiled. The final app needs no SDK, installed Windhawk, or source parser. Keep the app definition and generated settings schemas in one versioned catalog in the app's internal files. A matching source/DLL identity should remain traceable even if the files are packaged separately for Windhawk.

The generated portable bundle places the Win32 tray host beside its self-contained Settings app.

```text
Desktop Tools.exe              [names its build]
app/
  runtime/                     [a copy of the build's runtime folder, which the app makes and runs]
  20261229-153012/             [the build: its time in UTC]
    ui/
      Desktop Tools.exe
      Desktop Tools.pri
      [app-local Windows App Runtime and language resources]
    runtime/
      ModHost.exe
      ModHost.dll
    modules/
      multiwm.dll
      virtual-desktop-helper.dll
      32/[mod].dll             [x86 build, for mods that load into other programs]
      [DLLs that the mods bring]
    engine/
      1/engine.ini
      1/64/windhawk.dll
      1/64/mod-imports.manifest
      1/64/[symbol DLLs]
      1/32/, 1/arm64/          [same files, when a mod is built for them]
    resources/
      app-catalog.json
```

Each build has a folder of its own because an update can't replace files that are in use, and a program that a mod has loaded into can keep the engine's DLL after the app has quit. The app and the Bundler remove the files of lower builds, as their catalogs list them. What is still in use goes at a later start. The Bundler always gives a build a higher name than the ones in the output folder. The app's program keeps its path, which Windows uses to remember its tray icon and the startup task to start it. `ModHost.exe` needs that too, for the tray icons of mods. At each start, the app therefore copies its build's `runtime` folder to `app/runtime`, unless the same files are already there, and runs it from that path. If it can't, it runs the build's own.

Use the project’s immutable app ID to identify its published files when rebundling. Keep mutable state in `data/` beside the EXE and scope each module’s files by its source ID. The launcher’s single-instance identity follows the bundle directory so copies can run independently. Author overrides and packaged defaults stay in the catalog. The output's EXE name, Explorer icon, window title, and tray branding are intended features. Validate executable renaming and resource changes against the chosen self-contained WinUI template. If signing is used, finish branding and manifest selection before signing; prebuilt Standard and Administrator variants are suitable templates. Package the actual non-system runtime dependencies found during preflight.

## Tool mods

- The tray host owns the icon, menu, and process job. It starts one `ModHost.exe` for each active tool mod, suspended and with the arguments that Windhawk gives its own tool mod hosts, followed by some for `ModHost.dll`, such as the path of the engine. It lets the engine enter the process before resuming it, so the mod loads first and takes over the entry point. If that didn't happen, the process ends with a code that the host reports.
- `ModHost.exe` isn't named like Windhawk's hosts, so an installed Windhawk doesn't load its own mods there. The host adds its full path to the inclusion list of each tool mod, and leaves out the names of Windhawk's hosts so that the engine never enters them.
- `ModHost.dll` starts before the engine enters. It redirects the engine's debug output to the app's log, and connects the mod's tray menu to Settings. Neither the engine nor the mod is changed.
- Turning a tool mod off unloads it, which ends its process, as in Windhawk. A process that doesn't end within 6.5 seconds is terminated. A mod that asks to be reloaded for new settings also ends its process, and the host starts it again. The job ends the remaining processes if the host exits unexpectedly.
- A process that the engine has entered stays with it until the tray host's own process ends, even if the host ends the engine's session and starts another to reach more programs. Quitting therefore turns the tool mods off and waits for them first.
- Settings uses local `WM_COPYDATA` requests to start, stop, apply, or quit. Closing Settings releases its process, and repeated opens target the existing one. Before the app quits, the host asks an open Settings window, which has the user confirm it if there are unsaved changes.

## The engine

The tray host loads the engine and drives its global hook session, as Windhawk's own app does. The rest of Windhawk's app isn't included. The host writes the INI files the engine already reads, under `data/engine`, from the module's saved settings and preferences. The engine watches those files, so loaded mods pick up changes on their own.

- **Sharing a process with Windhawk or another bundled app.** The patch makes two changes. The per-process session semaphore also includes the engine's module address, so two engines don't block each other. Mods load under an activation context (`mod-imports.manifest`) that binds their `windhawk.dll` import to the engine beside it rather than another one with the same name.
- **Scope.** The engine only enters the processes that modules name. While a module is on, that includes the programs of modules that are off, because reaching more programs takes a new engine session, and modules that are already loaded can't report their status to it. A program added to an inclusion list while the app runs still takes one. Its app-wide include list overrides its built-in protection of critical processes and games, so a pattern such as `*` never goes in that list. When a module uses a pattern, the app-wide exclude list is emptied instead, which is Windhawk's default behavior with its protections in place.
- **Windhawk's own programs.** A mod that excludes `windhawk.exe`, `windhawk-ui.exe`, or `windhawk-mod*.exe` also excludes the app's host, Settings, or `ModHost.exe`. A tool mod never excludes `ModHost.exe`, because an exclusion would keep it out of its own process.
- **App-wide settings.** Windhawk's app-wide inclusion and exclusion lists have no page here, because each module has its own. `InjectIntoCriticalProcesses` follows the modules: it is on while one of them has **Consider inclusion list patterns for critical system processes** turned on. A mod that names a critical process, such as `dwm.exe`, reaches it without that option. Processes of other accounts also need `SeDebugPrivilege`, which the host turns on when it runs as administrator.
- **Updating a module.** Windows locks a loaded DLL, so each build is installed under a file name that includes its hash. Old ones are removed when the app next starts.
- **Crashes.** The host watches for the same Explorer crash event as Windhawk's crash monitor. Two crashes within a minute unload all injected mods until the user resumes them.
- **Symbols.** The engine reports what each mod is doing in its session's registry keys, which Settings reads too. The host is notified when a task changes and only polls while a mod loads symbols. After two seconds it opens the progress window, which is the Settings program started with `--progress`, once Settings is closed and, if the app started with Windows, nothing fills the screen. The engine doesn't say why a mod failed to load, so the host reports a failure when a mod that was loading symbols ends up loaded nowhere. The engine also refuses to try again for a while after a failure, so the host removes those entries from its symbol cache when a module is turned on or restarted.
- **Architectures.** A mod that loads into other programs is compiled for each architecture its metadata allows, x64 and x86 by default as in Windhawk, plus ARM64 when the project sets `arm64`. The catalog's `libraries` lists the hash of each build. Only the engine folders that a bundle needs are copied into it. `ModHost.exe` is x64, so mods that only run there are built for x64 only. The ARM64 output has been checked by its file headers but not run.
- **Loading time.** A program can stall for a second or two right after the engine first enters it. Windhawk's own signed engine does the same, and the likely cause is antivirus scanning. It happens again only when the engine restarts, for example because the user adds a program to a module's inclusion list.
- **Unloading.** Turning a module off unloads its DLL, while the engine stays in the target until the app quits.
- **Extra DLLs.** DLLs that a mod brings are installed beside it for each architecture, where the engine looks for them.

[Moving to another Windhawk version](UPDATING-WINDHAWK.md) lists the steps, and which parts of Windhawk were rebuilt here and have to be compared.

## Combined modules and settings entry points

- `groups` in a project lists the member mod IDs of each combined module. The members stay separate in every other way. [entries.hpp](src/entries.hpp) turns modules and groups into the items that Home, the sidebar, and the tray menu show. Shared advanced options are written to every member's own preferences.
- [launcher.cpp](src/ui/launcher.cpp) builds every setting of a module at once and then shows them under headings, behind links, or for one section only. Conditions between settings, unsaved changes, and search therefore work the same in each layout. All members of a combined module share one layout.
- `WINDSTRAP` is defined and [windstrap_api.h](src/windstrap_api.h) is included only for sources that mention it. Such a mod gets a second DLL without them for the Windhawk export, and the catalog records both hashes.
- `Windstrap_OpenSettings` finds the tray host by the folder its own DLL was loaded from, then posts it a registered message.
- `tray.menus` adds items to a tool mod's own tray menu. `ModHost.dll` redirects that DLL's imports of `Shell_NotifyIconW` and `TrackPopupMenu(Ex)`, and adds the items only to a menu opened by a click on the mod's icon. Menus that report items by position are left alone. As the menu opens, it asks the host for the state of each item, and the host carries out the chosen one. The mod builds its own items while it runs, so they can't be rearranged.
- `tray.icon` says when the host shows its own icon. `ModHost.dll` reports whether the module's icon is in the tray, so a `fallback` icon can step aside for it.
- The host's tray menu follows the dark theme through the same undocumented `uxtheme` function as Windhawk's. Modules draw their own menus as they would in Windhawk. The Bundler's preview ([tray_editor.hpp](src/ui/tray_editor.hpp)) uses the sizes and colors measured from native Windows 11 menus.

## Privileges

**Standard** uses an `asInvoker` launcher and starts tool mods directly. From normal Explorer it runs without elevation. **Require administrator privileges** uses a `requireAdministrator` launcher, and tool mods inherit its elevation. The option applies to the output, not the bundler, and elevates every bundled module.

**Run at startup** follows PowerToys: one logon task per app and user in Task Scheduler's `Windstrap` folder, with normal or highest privileges. The user chooses, except that an app with this option always gets highest privileges. Windhawk's portable version uses a shortcut in the Startup folder instead, but Windows doesn't start programs that require elevation from there. The task passes `-tray-only`, as Windhawk's shortcut does, which tells the host that Windows started the app. It then opens Settings only if the user turned **Start in tray** off. That choice is in `data/window.json` rather than in the task, so changing it never needs elevation, and it is kept while the task is off. Only an elevated process can create or change a task with highest privileges, so an ordinary app runs `schtasks.exe` elevated for that. Before that, Settings asks if programs without elevation can add files to the app's folder, since they would then decide what the task runs.

Explain the choice near any source whose metadata requests a higher-privilege Windhawk host. Honor normal fallbacks when available and preserve explicit author control. Elevated access is expected to cover common elevated-window interactions on the same desktop. Actual UIAccess semantics and behavior that needs them are different. Test behavior and report unsupported cases. Leave separate UIAccess packaging outside the initial two-mode contract.

## Verification

`verify-bundle.py` compiles the fixtures in both privilege modes. It verifies source and DLL identity across the portable and Windhawk outputs, combined modules, and rebundling rollback. `verify-runtime.py` runs a generated app and checks the engine, tool mods in their own processes, the settings API, and the tray menu integration against 64-bit and 32-bit target processes that the test owns. `verify-ui.py` uses the Bundler and the Settings window through UI Automation. Its scenarios are in `tests/ui`. The optional Desktop Tools tests use the user’s own copies of the two modules. See [test instructions](README.md#test-windstrap) and the [release checks](RELEASING.md).

## References for the implementation

- [Windhawk tool-mod callbacks and host behavior](https://github.com/ramensoftware/windhawk/wiki/Mods-as-tools:-Running-mods-in-a-dedicated-process)
- [Windhawk loader and mod context initialization](https://github.com/ramensoftware/windhawk/blob/main/src/windhawk/engine/mod.cpp#L1499)
- [Windhawk tool-mod recognition](https://github.com/ramensoftware/windhawk/blob/main/src/windhawk/engine/tool_mod_process.cpp#L18)
- [Windhawk engine exports](https://github.com/ramensoftware/windhawk/blob/main/src/windhawk/engine/_exports.def)
- [Windhawk compiler flags](https://github.com/ramensoftware/windhawk/blob/main/src/windhawk-core/core/src/services/compiler/flags.rs#L306)
- [Windhawk settings and metadata parser](https://github.com/ramensoftware/windhawk/tree/main/src/windhawk-core/domain)
- [Windhawk settings authoring format](https://github.com/ramensoftware/windhawk/wiki/Creating-a-new-mod#settings)
- [Windows unpackaged WinUI distribution](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/unpackage-winui-app)
- [C++/WinRT WinUI command-line development](https://learn.microsoft.com/en-us/windows/apps/dev-tools/winapp-cli/guides/winui)
- [VS Code with MSVC Build Tools](https://code.visualstudio.com/docs/cpp/config-msvc)
- [Windows manifest elevation flags](https://learn.microsoft.com/en-us/windows/win32/secbp/running-with-administrator-privileges)

The URLs above describe the upstream interfaces. [Third-party notices](THIRD-PARTY.md) record the pinned dependencies used by the build.
