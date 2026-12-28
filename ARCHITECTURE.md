# Architecture and implementation

## Product boundaries

**Windstrap Bundler** is the authoring tool. It generates self-contained tray apps with an on-demand Settings window. The public demos use the included fixtures. The optional **Desktop Tools** recipe uses locally supplied MultiWM and Virtual Desktop Helper sources. An app definition can customize their presentation by stable mod ID and original setting key.

The bundler and Settings run on Windows 11 x64 and use C++/WinRT and XAML with MSBuild. The native worker, compatibility DLL, and tray host use LLVM-MinGW. The bundler uses the settings parser from Windhawk 2.0 beta 1. A generated app consumes its compiled catalog directly.

A module runs in one of two ways, decided at build time and recorded as `workerLifecycle` in the catalog:

- **Tool mods** run in their own `Worker.exe` with a small compatibility `windhawk.dll`.
- **Injected mods**, meaning every other include target, are loaded into the programs they target by Windhawk's own engine, built from the pinned source with [a small patch](src/engine/windhawk-engine.patch).

## Authoring and build pipeline

1. **Select input.** Accept one or more original `.wh.cpp` files from drag and drop or file picker. Keep the simple default flow source-first. An authoring project definition can carry app identity, ordered modules, source paths, presentation overrides and privilege choice so a GUI build can be reproduced from CI. Make it possible to use the same packaging implementation from a CLI.
2. **Select a compiler.** Find Windhawk's compiler or let the author select the folder it's in. It is LLVM-MinGW with a renamed C++ runtime and added C++/WinRT and WinUI headers, so a stock LLVM-MinGW can't compile mods that use WinRT. A compiler named by the project or environment is never replaced by another one. Windstrap supplies the pinned Windhawk headers and import library and probes the selected compiler with an x64 build. Only a file named like Windhawk's compiler is ever run, and a probe that hangs is stopped. The authoring parser can inspect settings before this step.
3. **Compile from a snapshot.** Read each source once at build start and convert BOM-marked UTF-16 to UTF-8. Parse metadata and settings and compile the same UTF-8 snapshot. Reuse Windhawk's target, standard and build defines, compiler options, applicable headers and compatibility flags. Preserve compiler diagnostics by module and source location. Capture the snapshot hash, DLL hash, compiler and SDK versions, architecture, and compatibility/catalog version. Keep the mod binaries intact for both channels.
4. **Preflight.** Check duplicate IDs, source validity, target architecture, actual PE imports and exports, required callbacks or markers, and additional DLL dependencies. Make failures actionable and scoped to the relevant module. Detect both stock pasted launchers and modern header-based tool mods. MultiWM in this bundle declares `explorer.exe` but contains the legacy tool launcher, so an include-name-only detector would reject it incorrectly.
5. **Publish.** Assemble into a staging directory, then promote a successful output so a failed build keeps the prior output usable. The staging and backup folders are named after the app ID, so a later build can restore or remove what an interrupted one left. Sources, combined modules, tray targets, pictures, and the output folder are checked before anything is compiled. The final app needs no SDK, installed Windhawk, or source parser. Keep the app definition and generated settings schemas in one versioned catalog in the app's internal files. This replaces the earlier suggestion to embed the schema in PE resources. A matching source/DLL identity should remain traceable even if the files are packaged separately for Windhawk.

The generated portable bundle places the Win32 tray host beside its self-contained Settings app.

```text
Desktop Tools.exe
app/
  Desktop Tools.exe
  Desktop Tools.pri
  [app-local Windows App Runtime and language resources]
  runtime/
    Worker.exe
    windhawk.dll
  modules/
    multiwm.dll
    virtual-desktop-helper.dll
    32/[mod].dll             [x86 build of an injected mod]
  engine/                  [only with injected mods]
    1/engine.ini
    1/64/windhawk.dll
    1/64/mod-imports.manifest
    1/64/[symbol DLLs]
    1/32/, 1/arm64/          [same files, when a mod is built for them]
  resources/
    app-catalog.json
```

Use the project’s immutable app ID to identify its published files when rebundling. Keep mutable state in `data/` beside the EXE and scope each module’s files by its source ID. The launcher’s single-instance identity follows the bundle directory so copies can run independently. Author overrides and packaged defaults stay in the catalog. The output's EXE name, Explorer icon, window title, and tray branding are intended features. Validate executable renaming and resource changes against the chosen self-contained WinUI template. If signing is used, finish branding and manifest selection before signing; prebuilt Standard and Administrator variants are suitable templates. Package the actual non-system runtime dependencies found during preflight.

## Worker and compatibility contract

- One worker per active module. The Win32 tray host owns the icon, menu, and process job. Windows process-exit notifications drive lifecycle updates. A timer bounds each graceful stop. The host starts WinUI Settings on demand and closing Settings releases its process. Settings saves revisioned snapshots atomically and uses local `WM_COPYDATA` requests to start, stop, apply, or quit. Workers keep their existing per-module command pipes and report the revision they read. Repeated opens target the existing Settings process. The job tears down remaining children if the host exits unexpectedly.
- In the dedicated worker, load the intended compatibility DLL and the matching mod DLL with bounded, explicit DLL search paths. The mod's import library names `windhawk.dll`. Use Windhawk's actual export declarations and calling conventions. The stock loader assigns the address at the exported `InternalWhModPtr` to its per-mod context. In standalone mode establish an equivalent context before invoking tool callbacks. Exact exports and ABI are hypotheses to check on the actual compiler output, including Windows x64 variable arguments and string ownership.
- For legacy modules invoke their exported `WhTool_ModInit`, `WhTool_ModSettingsChanged`, and `WhTool_ModUninit` as available. Host process lifetime belongs to the worker. The legacy `Wh_Mod*` bootstrap stays dormant. Its referenced imports may still need compatible export entries to satisfy the Windows loader. Report unsupported runtime features explicitly. A call from an unused launcher branch is different from a feature a module actually invokes.
- For modern modules recognize the header marker, handle optional callbacks, and test `WhTool_ModEntryPoint` on the worker's main thread. Check actual exports for each pinned SDK generation and verify shutdown while that entry point owns a message loop. A mod that sets `bReload` in `WhTool_ModSettingsChanged` makes its worker exit with a code that tells the host to start it again. Hybrid tool mods, which also run code inside other programs, are rejected. The initial compatibility commitment is ordinary documented tool mods. App-specific host behavior and undeclared engine dependencies remain compatibility cases to diagnose.
- Start with logging, integer/string settings, formatted lookup keys such as `Rules[%d]`, defaults for missing values, and Windhawk-compatible string allocation and freeing. Add local storage and dynamic select APIs as corpus tests require. Keep allocation and deallocation in the same runtime. Preserve mod API access to settings without synchronous UI round trips. Distinguish a delivered reload callback from module-level proof that the setting took effect. Runtime changes use the module callback where available, or restart the selected worker where necessary.

## Injected mods and the engine

The tray host loads the engine and drives its global hook session, as Windhawk's own app does. The rest of Windhawk's app isn't included. The host writes the INI files the engine already reads, under `data/engine`, from the module's saved settings and preferences. The engine watches those files, so loaded mods pick up changes on their own.

- **Sharing a process with Windhawk or another bundled app.** The patch makes two changes. The per-process session semaphore also includes the engine's module address, so two engines don't block each other. Mods load under an activation context (`mod-imports.manifest`) that binds their `windhawk.dll` import to the engine beside it rather than another one with the same name.
- **Scope.** The engine only enters the processes that enabled modules name. Its app-wide include list overrides its built-in protection of critical processes and games, so a pattern such as `*` never goes in that list. When a module uses a pattern, the app-wide exclude list is emptied instead, which is Windhawk's default behavior with its protections in place.
- **App-wide settings.** Windhawk's app-wide inclusion and exclusion lists have no page here, because each module has its own. `InjectIntoCriticalProcesses` follows the modules: it is on while one of them has **Consider inclusion list patterns for critical system processes** turned on. A mod that names a critical process, such as `dwm.exe`, reaches it without that option. Processes of other accounts also need `SeDebugPrivilege`, which the host turns on when it runs as administrator.
- **Updating a module.** Windows locks a loaded DLL, so each build is installed under a file name that includes its hash. Old ones are removed when the app next starts.
- **Crashes.** The host watches for the same Explorer crash event as Windhawk's crash monitor. Two crashes within a minute unload all injected mods until the user resumes them.
- **Architectures.** An injected mod is compiled for each architecture its metadata allows, x64 and x86 by default as in Windhawk, plus ARM64 when the project sets `arm64`. The catalog's `libraries` lists the hash of each build. Only the engine folders that a bundle needs are copied into it. Tool mods run in the x64 `Worker.exe` and are built for x64 only. The ARM64 output has been checked by its file headers but not run.
- **Loading time.** A program can stall for a second or two right after the engine first enters it. Windhawk's own signed engine does the same, and the likely cause is antivirus scanning. It happens again only when the engine restarts, for example because a module names a new target.
- **Unloading.** Turning a module off unloads its DLL, while the engine stays in the target until the app quits.
- **Limits.** Injected mods can't have extra DLL dependencies, because those would be searched for from the target process.

To move to a newer Windhawk version, change the pinned commit in `build-kit.ps1`, reapply the patch, update the authoring files to match, and run both test scripts.

## Combined modules and settings entry points

- `groups` in a project lists the member mod IDs of each combined module. The members stay separate in every other way. [entries.hpp](src/entries.hpp) turns modules and groups into the items that Home, the sidebar, and the tray menu show. Shared advanced options are written to every member's own preferences.
- `WINDSTRAP` is defined and [windstrap_api.h](src/windstrap_api.h) is included only for sources that mention it. Such a mod gets a second DLL without them for the Windhawk export, and the catalog records both hashes.
- `Windstrap_OpenSettings` finds the tray host by the folder its own DLL was loaded from, then posts it a registered message.
- `tray.settingsIn` puts Settings in a tool mod's own tray menu. The worker redirects that DLL's imports of `Shell_NotifyIconW` and `TrackPopupMenu(Ex)`, and adds the item only to a menu opened by a click on the mod's icon. Menus that report items by position are left alone. The host hides its own icon while the module's is showing.
- The host's tray menu follows the dark theme through the same undocumented `uxtheme` function as Windhawk's. Modules draw their own menus as they would in Windhawk. The Bundler's preview ([tray_editor.hpp](src/ui/tray_editor.hpp)) uses the sizes and colors measured from native Windows 11 menus.

## Privileges

**Standard** uses an `asInvoker` launcher and ordinary direct worker creation. From normal Explorer it runs without elevation. **Require administrator privileges** uses a `requireAdministrator` launcher and workers started directly from that launcher inherit elevation. The option applies to the output, not the bundler, and elevates every bundled module.

Explain the choice near any source whose metadata requests a higher-privilege Windhawk host. Honor normal fallbacks when available and preserve explicit author control. Elevated access is expected to cover common elevated-window interactions on the same desktop. Actual UIAccess semantics and behavior that needs them are different. Test behavior and report unsupported cases. Leave separate UIAccess packaging outside the initial two-mode contract.

## Verification

`verify-bundle.py` compiles the fixtures in both privilege modes. It verifies source and DLL identity across the portable and Windhawk outputs, worker reload revisions, combined modules, and rebundling rollback. `verify-runtime.py` runs a generated app and checks the engine, the settings API, and the tray menu integration against 64-bit and 32-bit target processes that the test owns. The optional Desktop Tools tests use the user’s own copies of the two modules. See [test instructions](README.md#test-windstrap) and the [release checks](RELEASING.md).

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
