# Architecture and implementation

## Product boundaries

**Windstrap Bundler** is the authoring tool. It generates self-contained tray apps with an on-demand Settings window. The public demo uses the included header-lifecycle fixture. The optional **Desktop Tools** recipe uses locally supplied MultiWM and Virtual Desktop Helper sources. An app definition can customize their presentation by stable mod ID and original setting key.

The bundler and Settings run on Windows 11 x64 and use C++/WinRT and XAML with MSBuild. The native worker and compatibility DLL use LLVM-MinGW. The bundler uses the settings parser from Windhawk 2.0 alpha 8. A generated app consumes its compiled catalog directly.

## Authoring and build pipeline

1. **Select input.** Accept one or more original `.wh.cpp` files from drag and drop or file picker. Keep the simple default flow source-first. An authoring project definition can carry app identity, ordered modules, source paths, presentation overrides and privilege choice so a GUI build can be reproduced from CI. Make it possible to use the same packaging implementation from a CLI.
2. **Select a compiler.** Find a compatible compiler or let the author select the path to `clang++.exe`. Windstrap supplies the pinned Windhawk headers and import library and probes the selected compiler with an x64 build. The authoring parser can inspect settings before this step.
3. **Compile from a snapshot.** Read each source once at build start and convert BOM-marked UTF-16 to UTF-8. Parse metadata and settings and compile the same UTF-8 snapshot. Reuse Windhawk's target, standard and build defines, compiler options, applicable headers and compatibility flags. Preserve compiler diagnostics by module and source location. Capture the snapshot hash, DLL hash, compiler and SDK versions, architecture, and compatibility/catalog version. Keep the mod binaries intact for both channels.
4. **Preflight.** Check duplicate IDs, source validity, target architecture, actual PE imports and exports, required callbacks or markers, and additional DLL dependencies. Make failures actionable and scoped to the relevant module. Detect both stock pasted launchers and modern header-based tool mods. MultiWM in this bundle declares `explorer.exe` but contains the legacy tool launcher, so an include-name-only detector would reject it incorrectly.
5. **Publish.** Assemble into a staging directory, then promote a successful output so a failed build keeps the prior output usable. The final app needs no SDK, installed Windhawk, or source parser. Keep the app definition and generated settings schemas in one versioned catalog in the app's internal files. This replaces the earlier suggestion to embed the schema in PE resources. A matching source/DLL identity should remain traceable even if the files are packaged separately for Windhawk.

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
  resources/
    app-catalog.json
```

Use the project’s immutable app ID to identify its published files when rebundling. Keep mutable state in `data/` beside the EXE and scope each module’s files by its source ID. The launcher’s single-instance identity follows the bundle directory so copies can run independently. Author overrides and packaged defaults stay in the catalog. The output's EXE name, Explorer icon, window title, and tray branding are intended features. Validate executable renaming and resource changes against the chosen self-contained WinUI template. If signing is used, finish branding and manifest selection before signing; prebuilt Standard and Administrator variants are suitable templates. Package the actual non-system runtime dependencies found during preflight.

## Worker and compatibility contract

- One worker per active module. The Win32 tray host owns the icon, menu, and process job. Windows process-exit notifications drive lifecycle updates. A timer bounds each graceful stop. The host starts WinUI Settings on demand and closing Settings releases its process. Settings saves revisioned snapshots atomically and uses local `WM_COPYDATA` requests to start, stop, apply, or quit. Workers keep their existing per-module command pipes and report the revision they read. Repeated opens target the existing Settings process. The job tears down remaining children if the host exits unexpectedly.
- In the dedicated worker, load the intended compatibility DLL and the matching mod DLL with bounded, explicit DLL search paths. The mod's import library names `windhawk.dll`. Use Windhawk's actual export declarations and calling conventions. The stock loader assigns the address at the exported `InternalWhModPtr` to its per-mod context. In standalone mode establish an equivalent context before invoking tool callbacks. Exact exports and ABI are hypotheses to check on the actual compiler output, including Windows x64 variable arguments and string ownership.
- For legacy modules invoke their exported `WhTool_ModInit`, `WhTool_ModSettingsChanged`, and `WhTool_ModUninit` as available. Host process lifetime belongs to the worker. The legacy `Wh_Mod*` bootstrap stays dormant. Its referenced imports may still need compatible export entries to satisfy the Windows loader. Report unsupported runtime features explicitly. A call from an unused launcher branch is different from a feature a module actually invokes.
- For modern modules recognize the header marker, handle optional callbacks, and test `WhTool_ModEntryPoint` on the worker's main thread. Check actual exports for each pinned SDK generation and verify shutdown while that entry point owns a message loop. The initial compatibility commitment is ordinary documented tool mods. App-specific host behavior and undeclared engine dependencies remain compatibility cases to diagnose.
- Start with logging, integer/string settings, formatted lookup keys such as `Rules[%d]`, defaults for missing values, and Windhawk-compatible string allocation and freeing. Add local storage and dynamic select APIs as corpus tests require. Keep allocation and deallocation in the same runtime. Preserve mod API access to settings without synchronous UI round trips. Distinguish a delivered reload callback from module-level proof that the setting took effect. Runtime changes use the module callback where available, or restart the selected worker where necessary.

## Privileges

**Standard** uses an `asInvoker` launcher and ordinary direct worker creation. From normal Explorer it runs without elevation. **Require administrator privileges** uses a `requireAdministrator` launcher and workers started directly from that launcher inherit elevation. The option applies to the output, not the bundler, and elevates every bundled module.

Explain the choice near any source whose metadata requests a higher-privilege Windhawk host. Honor normal fallbacks when available and preserve explicit author control. Elevated access is expected to cover common elevated-window interactions on the same desktop. Actual UIAccess semantics and behavior that needs them are different. Test behavior and report unsupported cases. Leave separate UIAccess packaging outside the initial two-mode contract.

## Verification

The public test suite compiles the header-based fixture in both privilege modes. It verifies source and DLL identity across the portable and Windhawk outputs, worker reload revisions, and rebundling rollback. The optional Desktop Tools tests use the user’s own copies of the two modules. See [test instructions](README.md#test-windstrap) and the [release checks](RELEASING.md).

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
