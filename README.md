<img src="src/ui/icons/Windstrap-box-B-turned.svg" width="96" alt="">

# Windstrap

Turn [Windhawk](https://windhawk.net/) mods into a standalone Windows 11 tray app. Give Windstrap the original `.wh.cpp` files and it builds a portable app with a tray icon, a Home page for turning modules on and off, and a Settings page for each one. The people you share it with don't need Windhawk or a compiler.

Mods are loaded by a bundled copy of Windhawk's own engine, whether they run in their own process, target other programs such as Explorer, or do both.

<img src="docs/screenshots/home.png" width="800" alt="The Home page of a bundled app named MultiWM, with four modules that are running, each with a Settings button and a switch">

## Get Windstrap

Download the zip from the [latest release](https://github.com/Meteoni/Windstrap/releases/latest), extract it, and open **Windstrap.exe**. Keep the `app` folder beside it. You need 64-bit (x64) Windows 11. The programs aren't signed, so Windows may warn you when you first open them.

To update Windstrap, close it and replace `Windstrap.exe` and the `app` folder with the new ones. Keep `data`, which has your projects.

You can also [build it from source](#build-windstrap-from-source). It's in `dist/Windstrap` then.

## Bundle an app

1. Drop your `.wh.cpp` files in the window or choose **Add mods…**.
2. On the **App** page, set the name and icon.
3. Under **Output**, choose a folder. Compiling mods takes [Windhawk](https://windhawk.net/)'s own compiler, which is part of the optional development tools in its installer. Windstrap finds it if Windhawk is running or installed. Otherwise, choose the folder Windhawk is in. **Reset** goes back to finding it automatically.
4. Choose **Bundle**.

<img src="docs/screenshots/bundler.png" width="800" alt="The App page of the Bundler, with the name, icon, Home page background, and output folder of an app, and its modules in the sidebar">

Select a module in the sidebar to rename it, change its icon, or preview its settings. Icons can be `.svg`, `.png`, or `.ico` files, and modules can also use the built-in Fluent icons. **Home page background** puts an image, or the wallpaper of whoever uses the app, behind the top of the Home page. An app with a single entry has no Home page.

**Require administrator privileges** elevates the app and everything it runs. Leave it off unless a mod needs it, as mods for system processes such as `dwm.exe` do. Any program that can change the app's folder then decides what runs as administrator.

### Projects

The drop-down in the title bar switches between projects. Each one is a separate app with its own mods, icon, tray menu, and output. Use it to create, duplicate, or delete a project. Deleting a project keeps the apps you already bundled.

If a mod's source file moves, choose **Locate…** on its page. Other missing mods in the same folder are found too.

### Combine modules

Open a module's page and use **Combine with** to show several modules as one. They get one switch, one place for their settings, and shared advanced options. Each is still a separate mod with its own saved settings. **Separate** undoes it.

### Tray icon

The **Tray icon** page shows the menu as users will see it. Drag items into it, drag them around to reorder them, and drag them out to remove them. Clicking an item in **Add to menu** adds it too. Select an item to change its label or module, or the app's icon to set what a left or right click does. With the keyboard, Ctrl+Up and Ctrl+Down move the selected item and Delete removes it.

<img src="docs/screenshots/tray-icon.png" width="800" alt="The Tray icon page of the Bundler, with what a click does, the items that can be added, and a preview of the menu above the taskbar">

If a mod already has a tray icon, the app doesn't need a second one. Select the app's icon and set **Show icon** to **If no module has one** or **Never**. The first brings the app's icon back while the module's isn't there, for example when the module is off. Without any icon, starting the app again opens Settings.

The icon of such a mod is on the same page. Select it, and add items to its menu in the same way, above or below the mod's own. You can also drag items from one icon to another. The mod's code stays the same, and its own items can't be moved.

This works for mods that run in their own process and show a standard Windows popup menu.

### Open Settings from a mod's code

Windstrap defines `WINDSTRAP` when it compiles a mod, so the same source still builds in Windhawk:

```cpp
#ifdef WINDSTRAP
    Windstrap_OpenSettings();
#endif
```

It opens that mod's settings page and works from both kinds of mods. See [windstrap_api.h](src/windstrap_api.h).

## Use a bundled app

Run the `.exe` in the output folder and keep the `app` folder beside it. The app creates `data` there for settings and logs. Keep `data` when you move the app.

To update an app, quit it and copy the new version's `.exe` and `app` folder over the old ones, for example by extracting its zip there. Settings stay. The app removes the files of the old version when it starts.

<img src="docs/screenshots/settings.png" width="800" alt="The settings of a module in a bundled app, with a page for each group, a search box, and a switch between Visual and Text">

- **Home** turns modules on and off, shows how each one is doing, and opens their settings. An app with a single module opens straight to its settings.
- Modules with many groups of settings show each group on its own page, with a search box for all of them.
- **Visual** and **Text**, on each module's page, switch between the settings form and the same settings as YAML.
- **Advanced**, on each module's page, follows the Advanced tab in Windhawk: debug logging, mod settings as JSON, and, for mods that load into other programs, custom process inclusion and exclusion lists. It can also restart the module.
- **Startup**, at the bottom of the sidebar, starts the app in the tray when you sign in. **Administrator** lets modules reach programs that run as administrator, without a prompt each time, but so can any program that changes the app's folder. In a folder such as `C:\Tools`, other accounts on the PC can change it too. The app asks before it turns this on if its programs or libraries can be changed without administrator rights. It's a task in Task Scheduler, so turn it off before you delete the app, and turn it on again if you move or rename the app.
- **Start in tray**, above it, is on by default. Turn it off to open the app's window as well when it starts with Windows. In an app without an icon of its own, it's called **Start hidden**.
- Closing the window leaves the modules running. **Quit** is at the bottom of the sidebar and in the tray menu.
- In a single-module app, these are under **Advanced**, as **Start in tray**, **Run at startup**, and **Quit**.
- If Explorer crashes repeatedly, the app pauses the modules that load into other programs until you choose **Resume**.

While **Debug logging** is on for any module, **Show log output** is also at the bottom of the sidebar. All modules write to `data/log.txt`. Once it reaches 2 MB, it becomes `log-previous.txt`, which replaces the one before. Messages from inside other programs go through the debug output, which only one program can read at a time: while they are logged, Windhawk's log window and [DebugView](https://learn.microsoft.com/sysinternals/downloads/debugview) stay empty, and the app waits if one of those was open first.

Mods that use symbols download them from Microsoft the first time they load, which can take a minute or more. They are kept in `data`. A download that takes longer than two seconds shows its progress in the corner of the screen. If a module can't load afterwards, the app says so on **Home** and in the same window, where **Restart** tries again.

## Limits

- The app itself is x64. Mods that load into other programs work in 64-bit and 32-bit ones, as far as each mod supports them. **Support ARM64 PCs** adds native ARM64 programs, but hasn't been tested on one yet.

- UIAccess isn't available. Administrator mode covers most elevated windows.
- Bundled apps can run alongside each other and Windhawk, but don't run the same mod in more than one of them.

## Command line

A project is a JSON file, and the command-line bundler builds the same files. The examples use mods from this repository and a Windstrap [built in it](#build-windstrap-from-source). In the download, the same programs are `Windstrap.exe` and `app\Bundle.exe`.

```powershell
& '.\dist\Windstrap\Windstrap.exe' '.\examples\combined-demo.json'
& '.\dist\Windstrap\app\Bundle.exe' '.\examples\settings-demo.json'
& '.\dist\Windstrap\app\Bundle.exe' --inspect '.\tests\fixtures\header-lifecycle.wh.cpp'
```

- Paths are relative to the project file unless absolute.
- The `WINDSTRAP_COMPILER` environment variable selects the compiler, as a Windhawk folder or a path to `clang++.exe`. It counts before the one chosen in Windstrap.
- `appVersion`, `administrator`, `arm64`, `zip`, and `exportWindhawk` match the options on the **App** page. **Create a zip for sharing** puts a zip of the app in the output folder, without `data` or files you added. The next build replaces or removes it. `backdrop` is `wallpaper` or the path to a `.jpg` or `.png`. **Export Windhawk files** writes the matching source and DLLs to a separate folder for use in Windhawk, with a subfolder for each architecture.
- `settingsLayout`, on a module or a combined module, is `single` for one page of settings or `pages` for a page per group. Without it, an entry with at least three groups and more than 20 settings gets separate pages.
- `groups` combines modules, `tray.menus` lists items to add to the tray menu of a module by its ID, at the bottom unless an item's `at` is `top`, and `tray.icon` is `always`, `fallback`, or `never`. See [combined-demo.json](examples/combined-demo.json).
- `presentation.sections` and `presentation.fields` arrange and label settings by their original key, and `defaults` changes their defaults. See [desktop-tools.json](examples/desktop-tools.json).

Windstrap keeps its projects, compiler choice, and build logs in `data` beside `Windstrap.exe`. Bundles go to `Documents\Windstrap Bundles` by default. Bundling again keeps `data` and any files you added, and stops if a file it needs to write would replace one of yours. A failed, canceled, or interrupted build leaves the previous app usable.

Set `WINDHAWK_KIT_STARTUP_LOG=1` to write a startup trace to `data/winui-startup.log`.

## Build Windstrap from source

You need Git, Visual Studio 2022 Build Tools with the C++ x64/x86 and ARM64 tools, Windows SDK `10.0.26100.0`, and [Windhawk 2.0.0-beta.1](https://github.com/ramensoftware/windhawk/releases/tag/2.0.0-beta.1) for its compiler, settings parser, and symbol DLLs. Run this in the repository root:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build-kit.ps1 -Restore
```

The script downloads the pinned dependencies and checks their SHA-256 hashes, applies [a small patch](src/engine/windhawk-engine.patch) to Windhawk's engine, and builds everything. Later builds can omit `-Restore`.

- `-WindhawkRoot` points to a Windhawk folder that isn't found automatically.
- `-Compiler` and `-AuthoringSupport` select the compiler and the authoring files separately.
- `-Distribution` builds into another folder, for example while Windstrap is open.

To move to another Windhawk release, run `.\update-windhawk.ps1` with its tag. It updates the pinned version everywhere if the engine patch still applies, and lists what's left to do. See [Moving to another Windhawk version](UPDATING-WINDHAWK.md).

## Test Windstrap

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

## License

Windstrap is licensed under GPL-3.0-only. See [LICENSE](LICENSE), [third-party notices](THIRD-PARTY.md), and [release preparation](RELEASING.md). [ARCHITECTURE.md](ARCHITECTURE.md) explains how it works.
