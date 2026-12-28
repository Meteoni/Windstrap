# Windstrap

Build an x64 Windows 11 tray app from original Windhawk `.wh.cpp` tool mods. Windstrap compiles each source snapshot once and creates the settings catalog and optional Windhawk export from that snapshot. Each module runs in its own worker. The bundler and on-demand Settings window use native WinUI Compact density and Mica.

## Run Windstrap

After building Windstrap, open **Windstrap.exe** in `dist/Windstrap` and keep the `app` folder beside it. The `app` folder contains the WinUI application, runtime, and command-line bundler. Drop your `.wh.cpp` files in the empty drop zone or choose **Add mods…**. Expand a module to configure its name or icon. Open its **Module actions** menu and choose **Preview settings…** to inspect the settings before compiler setup.

Mod sources can use UTF-8 or BOM-marked UTF-16. Windstrap converts UTF-16 to UTF-8 for parsing, compilation, and export while leaving the input file untouched.

Under **Build options**, browse to an LLVM-MinGW `clang++.exe` or paste its path and press Enter. The compiler needs an x64 GNU linker, C++ libraries, and Windows headers. Windhawk’s portable compiler works. Windstrap remembers the validated executable and supplies the Windhawk mod headers and import library.

Expand a module and use **Choose icon…** to search the built-in Fluent icons or import a static `.svg` or `.png`. Windstrap previews the selection at sidebar size and includes imported artwork in the bundle. Under **App icon**, choose a `.ico` or `.svg` for the generated EXE, window, and tray icon. Windstrap turns an app SVG into a multi-size Windows icon during bundling. **Reset** restores the gear for either field.

Use **Tray behavior…** to set the generated app’s left-click and right-click actions and order its tray commands. Module actions use the source ID and survive display name changes. **Enable / Disable** follows the module’s saved preference. Older projects’ per-module restart labels migrate into the default menu when saved.

Windstrap and generated apps deploy the Windows App Runtime alongside their executables. Bundler users need a compatible compiler only to build modules. Generated apps run without a compiler, Windhawk installation, Visual Studio, or a separately installed Windows App SDK or runtime.

The included settings demo uses Windstrap’s own tool mod fixture. Open it in the Bundler, build it directly, or inspect its source as JSON.

```powershell
& '.\dist\Windstrap\Windstrap.exe' '.\examples\settings-demo.json'
& '.\dist\Windstrap\app\Bundle.exe' '.\examples\settings-demo.json'
& '.\dist\Windstrap\app\Bundle.exe' --inspect '.\tests\fixtures\header-lifecycle.wh.cpp'
```

Windstrap saves its default project to `data/project.json` beside the top-level EXE. Compiler preferences go in `data/compiler.json` and build logs in `data/build-logs/`. Bundles default to `Documents\Windstrap Bundles\<app name>`. Paths in a project are relative to the project file unless absolute. Windstrap saves paths inside its folder as relative references. Set `compiler` in a CLI project or use `WINDSTRAP_COMPILER` to select an executable for an automated build.

Set `WINDHAWK_KIT_STARTUP_LOG=1` to write an optional WinUI startup trace to `data/winui-startup.log`.

Set `administrator` in the definition or **Require administrator privileges** in Windstrap to request elevation for the launcher and all its workers. Standard is the default. Rebundling preserves extra files in the output folder. Windstrap stops publishing if a generated filename conflicts with a user file.

## Build Windstrap from source

Use the x64 C++ workload in standalone Visual Studio 2022 Build Tools, Windows SDK `10.0.26100.0`, and the compiler and authoring files from [Windhawk 2.0 alpha 8](https://github.com/ramensoftware/windhawk/releases/tag/2.0.0-alpha.8). The source build restores pinned WinUI development packages and uses LLVM-MinGW for the worker, compatibility DLL, and CLI. Run this from PowerShell in the repository root.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build-kit.ps1 -Restore
```

Supply `-WindhawkRoot` to seed the authoring files from Windhawk `2.0.0-alpha.8` outside the discovery paths. You can also pass `-Compiler` for the compiler executable and `-AuthoringSupport` for a directory containing `windhawk-core.dll`, `windhawk.lib`, and `include` with the pinned Windhawk headers. Use `-Distribution` to build into a separate folder while another copy is open. Subsequent builds can omit `-Restore` once the dependencies are present in `build/deps`.

## Output and settings

- Run the named top-level `.exe` and keep the `app` folder beside it. `app` contains the WinUI executable, resources, worker runtime, and mod DLLs. The app creates `data/` alongside it for settings, module preferences, and logs. Keep `data/` when moving or replacing the app. Enable **Export Windhawk files** to also write the exact source snapshots, matching x64 DLLs, and build identities into a separate `<output name> Windhawk` folder. The CLI project switch is `exportWindhawk`.
- The Win32 tray host starts enabled workers in the background. Open Settings from the tray or by running the top-level EXE again. Closing Settings exits its WinUI process and the workers continue. The **Enable module** toggle under **…** applies immediately and survives a full app restart. **Restart module** retries an enabled worker. Apply saves a new settings revision, and disabled workers pick it up when enabled again.
- Single-module bundles open Settings at full width. The Settings menu opens a YAML editor and worker log. Group expansion is stored with the module’s local preferences. Form changes are tracked independently for each module.
- The Bundler and Settings remember their normal window size and maximized state in `data/window.json`. The Bundler remembers expanded cards for each project. Multi-module Settings remembers the selected module, the wide-window pane preference, and **Full-width settings**.
- In a generated app’s Settings window, choose **… → Logging** to set the selected module to **Off** (default), **Errors only**, or **Mod logs**. Changes apply without a worker restart. **Open worker log** opens the module’s saved log when one exists. Worker errors still appear in Settings with logging off.
- Use `presentation.sections` and `presentation.fields` to place and label individual settings by original key. `defaults` merges author defaults into the compiled schema. The example excludes `Desktop Tools.exe` using MultiWM’s existing window rules.

## Test Windstrap

Run `python tests/verify-bundle.py` after building. It checks both privilege modes, source and DLL hashes, notice files, worker startup and reload, and failed-build rollback using the included fixture. To test a build in another folder, pass its distribution path as the first argument.

The optional [Desktop Tools recipe](examples/desktop-tools.json) expects your own copies of `multiwm.wh.cpp` and `virtual-desktop-helper.wh.cpp` under `reference-mods/`. With those files present, pass `--reference-mods` to also exercise the recipe. The Virtual Desktop Helper test uses the Windows desktop session.

## License

Windstrap is licensed under GPL-3.0-only. See [LICENSE](LICENSE), [third-party notices](THIRD-PARTY.md), and [release preparation](RELEASING.md).
