"""Scenarios for window sizes, themes, and keyboard and mouse input."""

from .apps import groups, mod
from .driver import equals, stays, until
from .scenario import scenario


def keys(window, *combinations):
    """Really press keys, wherever the focus is in the window."""
    window.front()
    window.keys(*combinations)


def no_dialog(window):
    equals("the open dialog", window.dialog, None)


@scenario("several")
def back_to_the_overview(run):
    """The mouse's Back button and Alt+Left go from a section's page to the link that opened it, wherever the focus is."""
    app = run.app("several")
    window = app.open_settings("paged")
    title, link, box = window.find("Text", id="ModuleTitle"), window.find("Button", "Group B"), window.find("Edit", "Text B")
    crumb = window.find("Button", "Paged", inside=window.find(id="Crumbs"))
    returned = lambda: title.exists and title.name == "Paged" and link.focused
    equals("the title", lambda: title.name, "Paged")

    link.press()
    box.click(button="back")
    until("the overview, with the focus on the link", returned)
    for control in (box, crumb):
        link.press()
        control.focus()
        until(f"the focus on {control!r}", lambda: control.focused)
        window.deliver("alt+left", "the overview, with the focus on the link", returned)
    assert app.alive


@scenario("editors")
def keys_in_questions(run):
    """Escape never discards or quits, and Enter presses the marked button, which is Quit only if nothing is unsaved. Real keyboard."""
    app = run.app("editors")
    window = app.open_settings()
    color = window.find("Edit", "Color")
    kept = lambda: app.alive and window.open and app.saved("editors")["Color"] == "red"

    app.tray_menu("Quit")  # It doesn't ask if nothing is unsaved.
    until("the end of the app", lambda: not app.alive and not window.open, 15)

    app = run.app("editors")
    window = app.open_settings()
    window.find("ListItem", "Advanced").select()
    quit = window.find("Button", "Quit")
    quit.press()
    window.expect_dialog("Quit Editors?")
    keys(window, "escape")
    no_dialog(window)
    stays("nothing happened", kept)
    window.find("ListItem", "Settings").select()
    color = window.find("Edit", "Color")
    color.set("UNSAVED")
    equals("the status", lambda: window.find("Text", id="Status").name, "Unsaved changes")
    for key in ("escape", "enter"):
        for title, ask in (("Unsaved settings", window.close), ("Quit Editors?", lambda: app.tray_menu("Quit"))):
            ask()
            window.expect_dialog(title)
            keys(window, key)
            no_dialog(window)
            stays(f"nothing happened after {key} in {title}", lambda: kept() and color.value == "UNSAVED", 0.4)
    color.set("red")
    window.find("ListItem", "Advanced").select()
    quit.press()
    window.expect_dialog("Quit Editors?")
    keys(window, "enter")
    until("the end of the app", lambda: not app.alive and not window.open, 15)


@scenario("editors")
def keys_in_editor_dialogs(run):
    """Escape cancels the YAML and shortcut dialogs, but closes open suggestions first. Enter adds a line to the YAML. Real keyboard."""
    app = run.app("editors")
    window = app.open_settings()
    status = lambda: window.find("Text", id="Status").name
    before = status()
    shortcut, box = window.find("Edit", "Key"), window.find("Edit", "Key name or virtual-key code")
    old = shortcut.value
    for typed in (False, True):
        window.find("Button", "Shortcut options").press()
        window.menu("Enter shortcut manually…")
        window.expect_dialog("Enter shortcut")
        if typed:
            window.replace(box, "65")
            until("the suggestions", lambda: window.find("ListItem", "A (65)").exists)
            keys(window, "escape")
            until("no suggestions", lambda: not window.find("ListItem", "A (65)").exists)
            stays("the dialog", lambda: window.dialog() == "Enter shortcut" and box.value == "65", 0.4)
        else:
            box.click()
            until("the focus in the box", lambda: box.focused)
        keys(window, "escape")
        no_dialog(window)
        assert shortcut.value == old and status() == before, (shortcut.value, status())

    window.find("ListItem", "Advanced").select()
    window.find("Button", "Edit as YAML…").press()
    yaml = window.find("Edit", "YAML settings")
    yaml.set("Color: blue")
    yaml.click()
    until("the focus in the text", lambda: yaml.focused)
    keys(window, "ctrl+end", "enter")
    window.type("Size: 4")
    equals("the text", lambda: yaml.value.replace("\r\n", "\n").replace("\r", "\n"), "Color: blue\nSize: 4")
    assert window.dialog() == "Edit settings as YAML"
    keys(window, "escape")
    no_dialog(window)
    window.find("ListItem", "Settings").select()
    equals("the color", lambda: window.find("Edit", "Color").value, "red")
    assert app.saved("editors")["Size"] == 12 and not window.find("Button", id="Apply").enabled


@scenario("several")
def request_during_a_dialog(run):
    """While a dialog is open, the host can ask for another page. The dialog keeps its text, and its buttons act on the module it was opened for."""
    app = run.app("several")
    window = app.open_settings("inside")
    title = window.find("Text", id="ModuleTitle")
    equals("the title", lambda: title.name, "Inside")

    def another_page(module, name, dialog):
        app.request_settings(module)
        equals("the page behind the dialog", lambda: title.name, name)
        assert window.dialog() == dialog, window.dialog()
    window.find("ListItem", "Advanced").select()
    window.find("Button", "Edit as YAML…").press()
    yaml = window.find("Edit", "YAML settings")
    yaml.set("Text: from YAML")
    another_page("second", "Pair", "Edit settings as YAML")
    assert yaml.value == "Text: from YAML"
    window.answer(True)
    no_dialog(window)
    assert title.name == "Pair" and window.find("Edit", "Word").value == "two" and not window.find("Button", id="Apply").enabled

    key = window.find("Edit", "Key")
    window.find("Button", "Shortcut options").press()
    window.menu("Enter shortcut manually…")
    box = window.find("Edit", "Key name or virtual-key code")
    box.set("65")
    another_page("paged", "Paged", "Enter shortcut")
    assert box.value == "65"
    window.answer(True)
    no_dialog(window)
    assert not window.find("Button", id="Apply").enabled

    for ask, question in ((window.close, "Unsaved settings"), (lambda: app.tray_menu("Quit"), "Quit Several?")):
        ask()
        window.expect_dialog(question)
        another_page("inside", "Inside", question)
        window.answer(False)
        no_dialog(window)
        equals("the draft from the YAML", lambda: window.find("Edit", "Text").value, "from YAML")
        app.request_settings("second")
        equals("the draft of the shortcut", lambda: key.exists and key.value, "Ctrl+Alt+A")
    assert app.alive and app.saved("inside")["Text"] == "here" and app.saved("second")["Key"] == "ctrl+alt+75"


@scenario()
def keys_in_questions_of_the_bundler(run):
    """Escape and Enter both keep the profile, the mod, and the build, because the safe button is marked. Real keyboard."""
    folder = run.folder / "asked"
    folder.mkdir()
    file, = run.profiles("Kept", modules=[{"id": "asked", "source": str(folder / "asked.wh.cpp")}])
    other = mod(folder, "other", "Other")
    bundler = run.bundler()
    window = bundler.window

    def both(title, ask):
        for key in ("escape", "enter"):
            ask()
            window.expect_dialog(title)
            keys(window, key)
            no_dialog(window)

    def delete():
        bundler.find("Button", "Profile").expand()
        window.menu("Delete…")
    both("Delete Kept?", delete)
    stays("the profile", lambda: file.is_file() and bundler.find("Edit", id="AppName").value == "Kept")

    def locate():
        bundler.find("Button", "Locate…").press_and_go_on()
        bundler.pick(other)
    before = file.read_bytes()
    window.find("ListItem", inside=bundler.find(id="MenuItemsHost"), nth=2).select()
    both("Use a different mod?", locate)
    stays("the project", lambda: file.read_bytes() == before)
    bundler.stop()

    bundler = run.bundler(run.project("Asked", modules=[{"source": str(mod(folder, "asked", "Asked"))}]))
    window, build = bundler.window, bundler.find("Button", id="Build")
    until("a compiler", lambda: build.enabled, 20)
    build.press()
    until("a mod being compiled", lambda: bundler.find("Text", id="Status").name.startswith("Compiling "), 20)
    both("Stop bundling?", window.close)
    window.shows("Bundle ready", 60)
    assert bundler.alive and (bundler.file.parent / "out" / "Asked.exe").is_file()


def escape_closes(window, button, key, is_open):
    """Open something from the keyboard, and close it with Escape. The focus goes back to what opened it."""
    window.front()
    button.focus()
    until(f"the focus on {button!r}", lambda: button.focused)
    window.keys(key)
    until(f"what {button!r} opens", is_open)
    keys(window, "escape")
    until(f"that Escape closes what {button!r} opened", lambda: not is_open())
    until(f"the focus back on {button!r}", lambda: button.focused)


@scenario("editors", "several")
def escape_in_menus(run):
    """Escape closes only the list, menu, or flyout of Settings that is open, and the focus goes back to its button. Real keyboard."""
    app = run.app("editors")
    window = app.open_settings()
    status = window.find("Text", id="Status").name
    menu = lambda: window.find("Menu").exists
    mode = window.find("ComboBox", "Mode")
    escape_closes(window, mode, "space", lambda: mode.expanded)
    escape_closes(window, window.find("Button", "Shortcut options"), "enter", menu)
    for name in ("Rgb", "Argb"):
        escape_closes(window, window.find("Button", "Choose color", inside=window.find("Group", name)), "enter", lambda: window.find("Edit", id="HexTextBox").exists)
    window.find("Button", "Words").expand()
    escape_closes(window, window.find("Button", "Item 2 actions"), "space", menu)
    face = window.find("Edit", "Face")
    window.replace(face, "Ari")
    until("the suggested fonts", lambda: window.find("ListItem", "Arial").exists)
    keys(window, "escape")
    until("no suggestions", lambda: not window.find("ListItem", "Arial").exists)
    assert face.focused and face.value == "Ari"
    face.set("Arial")
    equals("the status", lambda: window.find("Text", id="Status").name, status)
    assert window.open and app.alive
    app.stop()

    app = run.app("several")
    window = app.open_settings("paged")
    escape_closes(window, window.find("ListItem", id="Startup"), "enter", menu)  # Start in tray needs Startup, which stays off here.
    assert window.find("Text", id="ModuleTitle").name == "Paged"


@scenario()
def escape_in_menus_of_the_bundler(run):
    """The same for the menus, lists, and pickers of the Bundler. Real keyboard."""
    bundler = run.bundler(run.project("Menus", modules=[{"source": str(mod(run.folder, id, id.title(), groups("A", "B")))} for id in ("alpha", "beta")]))
    window = bundler.window
    menu = lambda: window.find("Menu").exists
    before = bundler.file.read_bytes()
    escape_closes(window, bundler.find("Button", "Profile"), "enter", menu)
    escape_closes(window, bundler.find("Button", id="Backdrop"), "enter", menu)
    bundler.go("Alpha")
    escape_closes(window, bundler.find("Button", "Combine with"), "space", menu)
    layout = bundler.find("ComboBox", "Settings layout")
    escape_closes(window, layout, "space", lambda: layout.expanded)
    escape_closes(window, bundler.find("Button", "Choose module icon"), "enter", lambda: window.find("Edit", "Search icons").exists)
    assert bundler.file.read_bytes() == before and bundler.find("Text", id="PageTitle").name == "Alpha" and bundler.alive


@scenario("several", "editors")
def double_clicks_in_settings(run):
    """A double click does things once, or twice where that makes sense, but a switch takes it as one click. It never reaches what appears in the same place. Real mouse."""
    app = run.app("several")
    window = app.open_settings()
    title = window.find("Text", id="ModuleTitle")
    equals("the module's state", lambda: app.state("plain"), "running")
    switch = window.find("Button", "Turn on Plain")
    for on, state in ((False, "stopped"), (True, "running")):
        switch.click(count=2)
        equals("the module's state", lambda: app.state("plain"), state)
        stays("the switch shows it", lambda: app.options("plain")["enabled"] == on and switch.on == on)
    for name, text in (("Paged", "Group A"), ("Inside", "Text"), ("Pair", "Word"), ("Plain", "This module has no settings.")):
        window.find("Button", f"Open {name}").click(count=2)
        equals("the title", lambda: title.exists and title.name, name)
        stays("the whole page", lambda: text in window.texts() and window.find("Button", id="EntryEnabled").on, 0.4)
        window.find("ListItem", "Home", inside=window.find(id="MenuItemsHost")).select()  # Its place includes the mark that slides to the open page.
        equals("the title", lambda: title.name, "Several")
    window.find("ListItem", "Paged", inside=window.find(id="MenuItemsHost")).select()
    link, switch = window.find("Button", "Group B"), window.find("Button", "Switch B")
    left, _, right, _ = link.area
    link.click(right - left - 45, count=2)  # Where the switch will be
    until("the settings of the group", lambda: switch.exists)
    assert switch.area[0] < right - 45 < switch.area[2]
    stays("the switch is off", lambda: not switch.on)
    window.find("ListItem", id="Quit").click(count=2)
    window.expect_dialog("Quit Several?")
    stays("the question", lambda: app.alive and window.dialog() == "Quit Several?")
    window.answer(False)
    no_dialog(window)
    stays("no second question", lambda: app.alive and window.dialog() is None)
    window.find("ListItem", "Pair", inside=window.find(id="MenuItemsHost")).select()
    window.find("ListItem", "Advanced").select()
    pid = app.pid("first")
    window.find("Button", "Restart First").click(count=2)
    until("another process", lambda: app.pid("first") not in (0, pid) and app.state("first") == "running", 10)
    app.stop()

    app = run.app("editors")
    window = app.open_settings()
    window.find("Edit", "Color").set("blue")
    window.find("Button", id="Apply").click(count=2)
    equals("the saved color", lambda: app.saved("editors")["Color"], "blue")
    equals("the status", lambda: window.find("Text", id="Status").name, "Settings saved.")
    words = window.find("Button", "Words")
    words.expand()
    shown = lambda: [window.find("Edit", f"Item {index}").value for index in range(1, 9) if window.find("Edit", f"Item {index}").exists]
    equals("the list", shown, ["one", "two", "three"])
    window.find("Button", "Add item").click(count=2)
    equals("the list", shown, ["one", "two", "three", ""])  # The button moves away with the first click.
    window.find("Button", "Item 1 actions").press()
    window.find("MenuItem", "Remove").click(count=2)
    equals("the list", shown, ["two", "three", ""])
    stays("nothing else is removed", lambda: shown() == ["two", "three", ""] and not window.find("Menu").exists)
    window.find("Button", "On").click(count=2)
    equals("the switch", lambda: window.find("Button", "On").on, False)
    assert app.alive and app.state("editors") == "running"


@scenario()
def double_clicks_in_the_bundler(run):
    """Remove takes one module, Bundle builds once, and a switch takes a double click as one click. Real mouse."""
    names = ("Alpha", "Beta", "Gamma")
    bundler = run.bundler(run.project("Doubled", modules=[{"source": str(mod(run.folder, name.lower(), name))} for name in names]))
    window, build = bundler.window, bundler.find("Button", id="Build")
    modules = lambda: [module["id"] for module in bundler.project()["modules"]]
    bundler.go("Beta")
    bundler.find("Button", "Remove").click(count=2)
    equals("the modules", modules, ["alpha", "gamma"])
    stays("nothing else is removed", lambda: modules() == ["alpha", "gamma"])
    bundler.go("Alpha")
    bundler.find("Button", "Move down").click(count=2)
    equals("the modules", modules, ["gamma", "alpha"])
    bundler.go("App")
    switch = bundler.find("Button", id="Arm64")
    for on in (True, False):
        switch.click(count=2)
        equals("ARM64", lambda: bundler.project().get("arm64", False), on)
        stays("the switch shows it", lambda: switch.on == on and bundler.project()["arm64"] == on)
    until("a compiler", lambda: build.enabled, 20)
    build.click(count=2)
    window.shows("Bundle ready", 60)
    stays("one build", lambda: build.enabled and not bundler.find("Button", id="Cancel").exists)
    assert bundler.alive and (bundler.file.parent / "out" / "Doubled.exe").is_file()
