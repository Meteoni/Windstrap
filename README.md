<img src="src/ui/icons/Windstrap-box-B-turned.svg" width="96" alt="">

# Windstrap

Turn [Windhawk](https://windhawk.net/) mods into a standalone Windows 11 tray app. Give Windstrap the original `.wh.cpp` files and it builds a portable app with a tray icon, a Home page for turning modules on and off, and a Settings page for each one. The people you share it with don't need Windhawk or a compiler.

<img src="docs/screenshots/home.png" width="800" alt="The Home page of a bundled app named MultiWM, with four modules that are running, each with a Settings button and a switch">

## Get Windstrap

Download the zip from the [latest release](https://github.com/Meteoni/Windstrap/releases/latest), extract it, and open **Windstrap.exe**. Keep the `app` folder beside it. You need 64-bit (x64) Windows 11. The programs aren't signed, so Windows may warn you when you first open them.

To update Windstrap, close it and replace `Windstrap.exe` and the `app` folder with the new ones. Keep `data`, which has your projects.

## Bundle an app

1. Drop your `.wh.cpp` files in the window or choose **Add mods…**.
2. On the **App** page, set the name and icon.
3. Under **Output**, choose a folder, or keep the one in `Documents\Windstrap Bundles`.
4. Choose **Bundle**.

<img src="docs/screenshots/bundler.png" width="800" alt="The App page of the Bundler, with the name, icon, Home page background, and output folder of an app, and its modules in the sidebar">

Bundling needs [Windhawk](https://windhawk.net/)'s own compiler, which is part of the optional development tools in its installer. Windstrap finds it if Windhawk is running or installed. Otherwise, choose the folder Windhawk is in under **Output**. **Reset** goes back to finding it automatically.

Select a module in the sidebar to rename it, change its icon, or preview its settings. Icons can be `.svg`, `.png`, or `.ico` files, and modules can also use the built-in Fluent icons. **Home page background** puts an image, or the wallpaper of whoever uses the app, behind the top of the Home page. An app with a single entry has no Home page.

**Require administrator privileges** elevates the app and everything it runs. Leave it off unless a mod needs it, as mods for system processes such as `dwm.exe` do. Any program that can change the app's folder then decides what runs as administrator.

**Create a zip for sharing** puts a zip of the app in the output folder, without your settings, logs, or files you added. The next build replaces or removes it. **Export Windhawk files** writes the matching source and DLLs to a separate folder for use in Windhawk.

You can bundle an app again at any time. Its settings and any files you added stay, and if a build fails or you cancel it, the previous app still works.

### Projects

The drop-down in the title bar switches between projects. Each one is a separate app with its own mods, icon, tray menu, and output. Use it to create, duplicate, or delete a project. Deleting a project keeps the apps you already bundled.

If a mod's source file moves, choose **Locate…** on its page. Other missing mods in the same folder are found too.

### Combine modules

Open a module's page and use **Combine with** to show several modules as one. They get one switch, one place for their settings, and shared advanced options. Each is still a separate mod with its own saved settings. **Separate** undoes it.

### Tray icon

The **Tray icon** page shows the menu as users will see it. Drag items into it, drag them around to reorder them, and drag them out to remove them. Clicking an item in **Add to menu** adds it too. Select an item to change its label or module, or the app's icon to set what a left or right click does. With the keyboard, Ctrl+Up and Ctrl+Down move the selected item and Delete removes it.

<img src="docs/screenshots/tray-icon.png" width="800" alt="The Tray icon page of the Bundler, with what a click does, the items that can be added, and a preview of the menu above the taskbar">

If a mod already has a tray icon, the app doesn't need a second one. Select the app's icon and set **Show icon** to **If no module has one** or **Never**. The first brings the app's icon back while the module's isn't there, for example when the module is off. Without any icon, starting the app again opens Settings.

The icon of such a mod is on the same page if it runs in its own process and shows a standard Windows popup menu. Select it, and add items to its menu in the same way, above or below the mod's own. You can also drag items from one icon to another. The mod's own items can't be moved.

## Use a bundled app

Run the `.exe` in the output folder and keep the `app` folder beside it. The app creates `data` there for settings and logs. Keep `data` when you move the app.

To update an app, quit it and copy the new version's `.exe` and `app` folder over the old ones, for example by extracting its zip there. Settings stay. The app removes the files of the old version when it starts.

<img src="docs/screenshots/settings.png" width="800" alt="The settings of a module in a bundled app, with a page for each group, a search box, and a switch between Visual and Text">

- **Home** turns modules on and off, shows how each one is doing, and opens their settings. An app with a single module opens straight to its settings.
- Modules with many groups of settings show each group on its own page, with a search box for all of them.
- **Visual** and **Text**, on each module's page, switch between the settings form and the same settings as text (YAML).
- **Advanced**, on each module's page, has the options from Windhawk's Advanced tab, such as debug logging and the programs a mod loads into. It can also restart the module.
- Closing the window leaves the modules running. **Quit** is at the bottom of the sidebar and in the tray menu.

### Start with Windows

**Startup**, at the bottom of the sidebar, starts the app in the tray when you sign in. **Start in tray**, above it, is on by default. Turn it off to open the app's window as well. In an app without an icon of its own, it's called **Start hidden**.

Under **Startup**, **Administrator** lets modules reach programs that run as administrator, without a prompt each time. Any program that can change the app's folder could then run as administrator too, so the app asks first if its files aren't protected.

Turn **Startup** off before you delete the app, and turn it on again if you move or rename the app.

In a single-module app, these options and **Quit** are under **Advanced**, and **Startup** is called **Run at startup**.

### If something doesn't work

- **A module takes long to start:** some mods download symbols from Microsoft the first time they load, which can take a minute or more. If it takes longer than two seconds, the progress is shown in the corner of the screen.
- **A module can't load its symbols:** the app says so on **Home** and in the corner of the screen, where **Restart** tries again.
- **Explorer crashes repeatedly:** the app pauses the modules that load into other programs until you choose **Resume**.
- **You want to see what a module does:** turn on **Debug logging** on its **Advanced** page, then choose **Show log output** at the bottom of the sidebar. The messages are in `data/log.txt`, and older ones in `log-previous.txt`. If messages from inside other programs are missing, close Windhawk's log window and [DebugView](https://learn.microsoft.com/sysinternals/downloads/debugview), because only one program can read them at a time.

## Limits

- Windstrap and the apps it makes are for x64 PCs. **Support ARM64 PCs** adds native ARM64 programs to those that mods can load into, but hasn't been tested on such a PC yet.
- Bundled apps can run alongside each other and Windhawk, but don't run the same mod in more than one of them.

## More

- [For mod authors](ADVANCED.md): open Settings from a mod's code, build from the command line, and edit project files
- [Building and testing Windstrap](BUILDING.md)
- [How it works](ARCHITECTURE.md)

## Credits

- [Windhawk](https://windhawk.net/) by [Ramen Software](https://github.com/ramensoftware/windhawk) makes all of this possible. Windstrap reads mods with its parser, and bundled apps run them with its engine, slightly changed. Windstrap is a separate project, so please report problems with it [here](https://github.com/Meteoni/Windstrap/issues) and not to Windhawk.
- The mods in a bundled app belong to their authors. Check a mod's license before you share an app that contains it.
- Windstrap also uses [JSON for Modern C++](https://github.com/nlohmann/json), [LibYAML](https://github.com/yaml/libyaml), [LLVM-MinGW](https://github.com/mstorsjo/llvm-mingw), and Microsoft's [Windows App SDK](https://github.com/microsoft/WindowsAppSDK) and [Fluent icons](https://learn.microsoft.com/windows/apps/design/iconography/segoe-fluent-icons-font).

## License

Windstrap is licensed under GPL-3.0-only. See [LICENSE](LICENSE) and the [third-party notices](THIRD-PARTY.md).
