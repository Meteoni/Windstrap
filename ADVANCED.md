# For mod authors

The [README](README.md) covers what the Windstrap window can do. This page is about code and project files.

## Open Settings from a mod's code

Windstrap defines `WINDSTRAP` when it compiles a mod, so the same source still builds in Windhawk:

```cpp
#ifdef WINDSTRAP
    Windstrap_OpenSettings();
#endif
```

It opens that mod's settings page and works both in mods that run in their own process and in mods that load into other programs. See [windstrap_api.h](src/windstrap_api.h).

UIAccess isn't available to mods. Administrator mode covers most elevated windows.

## Build an app from the command line

A project is a JSON file. `Windstrap.exe` opens one, and `app\Bundle.exe` builds the same app without a window. Run these in the folder with `Windstrap.exe`:

```powershell
.\Windstrap.exe 'C:\Projects\my-app.json'
.\app\Bundle.exe 'C:\Projects\my-app.json'
.\app\Bundle.exe --inspect 'C:\Projects\my-mod.wh.cpp'
```

`--inspect` prints what Windstrap reads from a mod. The [examples](examples) are projects that use mods from this repository, so they need a copy of it.

The `WINDSTRAP_COMPILER` environment variable selects the compiler, as a Windhawk folder or a path to `clang++.exe`. It counts before the one chosen in Windstrap.

## Project files

- Paths are relative to the project file unless absolute.
- `appVersion`, `administrator`, `arm64`, `zip`, and `exportWindhawk` match the options on the **App** page. `exportWindhawk` makes a subfolder for each architecture. `backdrop` is `wallpaper` or the path to a `.jpg` or `.png`.
- `settingsLayout`, on a module or a combined module, is `single` for one page of settings or `pages` for a page per group. Without it, an entry with at least three groups and more than 20 settings gets separate pages.
- `groups` combines modules, `tray.menus` lists items to add to the tray menu of a module by its ID, at the bottom unless an item's `at` is `top`, and `tray.icon` is `always`, `fallback`, or `never`. See [combined-demo.json](examples/combined-demo.json).
- `presentation.sections` and `presentation.fields` arrange and label settings by their original key, and `defaults` changes their defaults. See [desktop-tools.json](examples/desktop-tools.json).

Windstrap keeps its own projects, the compiler choice, and build logs in `data` beside `Windstrap.exe`. A build stops if a file it needs to write would replace one that you added to the output folder.
