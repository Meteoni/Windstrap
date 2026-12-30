# Building and testing Windstrap

To only use Windstrap, get the zip described in the [README](README.md#get-windstrap) instead. [ARCHITECTURE.md](ARCHITECTURE.md) explains how it works, and [RELEASING.md](RELEASING.md) lists what to do for a release.

## Build

You need Git, Visual Studio 2022 Build Tools with the C++ x64/x86 and ARM64 tools, Windows SDK `10.0.26100.0`, and [Windhawk 2.0.0-beta.1](https://github.com/ramensoftware/windhawk/releases/tag/2.0.0-beta.1) for its compiler, settings parser, and symbol DLLs. Run this in the repository root:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build-kit.ps1 -Restore
```

The script downloads the pinned dependencies and checks their SHA-256 hashes, applies [a small patch](src/engine/windhawk-engine.patch) to Windhawk's engine, and builds everything. Later builds can omit `-Restore`. Windstrap is in `dist/Windstrap` then.

- `-WindhawkRoot` points to a Windhawk folder that isn't found automatically.
- `-Compiler` and `-AuthoringSupport` select the compiler and the authoring files separately.
- `-Distribution` builds into another folder, for example while Windstrap is open.

To move to another Windhawk release, run `.\update-windhawk.ps1` with its tag. It updates the pinned version everywhere if the engine patch still applies, and lists what's left to do. See [Moving to another Windhawk version](UPDATING-WINDHAWK.md).

## Test

```powershell
python tests/verify-bundle.py
python tests/verify-runtime.py
python tests/verify-ui.py
```

The first checks bundling: both privilege modes, hashes, settings reload, combined modules, and rollback after a failed build. The second runs a generated app for about a minute, with real tray icons and windows, and checks tool mods, loading, settings, tray menus, the settings API, and unloading. Its injected test mod only enters the test's own processes. `--timing` runs only its checks of requests that overlap or fail, whose windows stay on a desktop of their own.

The third uses the Bundler and the Settings window through Windows UI Automation, and checks what they show, the saved files, and the modules' state. It takes about 30 minutes and needs an unlocked desktop. It shows real windows and uses the mouse and the keyboard, so leave the PC alone meanwhile. It needs the Python package `comtypes`, and finds it in `build\venv`:

```powershell
python -m venv build\venv
build\venv\Scripts\python -m pip install comtypes
python tests/verify-ui.py --list
python tests/verify-ui.py --only settings --only window/back-to-the-overview
```

`--only` runs one area or scenario. For each failure, a picture of every window, its UI tree, and the app's data are saved in `build\ui-failures`.

The same script can also take random walks, which aren't part of a normal run:

```powershell
python tests/verify-ui.py --walk settings --seeds 5
python tests/verify-ui.py --walk bundler --seed 7 --shorten
```

A walk takes 200 random actions in Settings or in the Bundler and compares the window, the files, and the app with a model after each. It fails if a window crashes, freezes, or is empty, shows something else than what is saved, loses unsaved edits without asking, shows an error that doesn't name what failed, or leaves a process after Quit. The same seed always gives the same actions. `--shorten` repeats a failed walk with fewer steps and writes the ones that are needed to `build\walks`, where `--steps` can read them.

`verify-flags.py` checks that mods are compiled with the same flags as in Windhawk. `check-mods.py` bundles every mod in a folder, such as a copy of [windhawk-mods](https://github.com/ramensoftware/windhawk-mods), and lists the ones that can't be. Name some mods to check only those:

```powershell
python tests/verify-flags.py
python tests/check-mods.py ..\windhawk-mods\mods taskbar-*
```

Pass a folder to test a build other than `dist/Windstrap`, or `--kit` for `check-mods.py`. The optional [Desktop Tools recipe](examples/desktop-tools.json) needs your own copies of `multiwm.wh.cpp` and `virtual-desktop-helper.wh.cpp` in `reference-mods/`. Pass `--reference-mods` to `verify-bundle.py` to test it too.

## Startup trace

Set `WINDHAWK_KIT_STARTUP_LOG=1` to write a startup trace to `data/winui-startup.log`.
