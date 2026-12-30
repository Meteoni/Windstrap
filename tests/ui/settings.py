"""Scenarios for the settings of a module: editors, Apply, resetting to defaults, lists, section pages, and unsaved edits."""

import json

from .apps import MANY
from .driver import C, equals, kernel32, pattern, runtime, stays, until, user32
from .scenario import scenario


def status(window):
    return window.find("Text", id="Status").name


def advanced(window):
    window.find("ListItem", "Advanced").select()


def as_text(window):
    """Show the settings as text, and return the editor. A page with one module has one."""
    window.find("RadioButton", "Text").select()
    return window.find("Edit", starts="Settings of ")


def shortcut(window):
    """What the setting Key shows, such as Ctrl+Alt+K."""
    return window.find("Button", starts="Key: ").name.removeprefix("Key: ")


def edit_shortcut(window):
    """Open the list of keys for the setting Key, and return its search box."""
    window.find("Button", "Edit shortcut").press()
    search = window.find("Edit", "Search keys")
    until("the list of keys", lambda: search.exists)
    return search


def key(window, name):
    """A key in the open list."""
    return window.find("ListItem", name, inside=window.find("List", "Keys"))


def number(window, name):
    """The box inside a number box, which is what someone types in."""
    return window.find("Edit", id="InputBox", inside=window.find("Spinner", name))


def items(window, kind="Edit"):
    """What the open list shows, by item."""
    found = []
    while (item := window.find(kind, f"Item {len(found) + 1}")).exists:
        found.append(item.value)
    return found


def reset_all(window):
    window.find("Button", id="Restore").press()
    window.expect_dialog("Reset all settings to defaults?")
    window.answer(True)
    until("no dialog", lambda: not window.dialog())


def resets(window):
    """The links that put a default back, by what they are called."""
    return [link.CurrentName for link in window.find("Hyperlink", starts="Reset ").matches()]


def apply(window):
    window.find("Button", id="Apply").press()


def saves(app, module, **wanted):
    """Wait until these settings are saved. None is one that isn't set."""
    equals("the saved settings", lambda: {name: (app.saved(module) or {}).get(name) for name in wanted}, wanted)


def given(app, line):
    """Whether the module gets this setting from the engine."""
    return line in (app.data / "engine" / "Mods" / "editors.ini").read_text(encoding="utf-16").splitlines()


def go(window, page):
    """Open a page from the sidebar."""
    window.find("ListItem", page, inside=window.find(id="MenuItemsHost")).select()
    equals("the title", lambda: window.find("Text", id="ModuleTitle").name, "Forms" if page == "Home" else page)


def back(window, page):
    """Go from a section's page to the overview."""
    window.find("Button", page, inside=window.find(id="Crumbs")).press()


def shown(window, *names):
    """Which of these texts are on the page."""
    texts = window.texts()
    return [name for name in names if name in texts]


def saved_list(app, name):
    values = app.saved("editors")
    return [values[key] for key in values if key.startswith(f"{name}[")]


@scenario("editors")
def apply_text(run):
    """A changed text is only saved by Apply."""
    app = run.app("editors")
    window = app.open_settings()
    apply = window.find("Button", id="Apply")
    assert not apply.enabled
    window.find("Edit", "Color").set("blue")
    equals("Apply", lambda: apply.enabled, True)
    equals("the status", lambda: status(window), "Unsaved changes")
    assert app.saved("editors")["Color"] == "red"
    apply.press()
    equals("the saved color", lambda: app.saved("editors")["Color"], "blue")
    equals("the status", lambda: status(window), "Settings saved.")
    assert not apply.enabled and app.state("editors") == "running"


@scenario("editors")
def quit_with_unsaved(run):
    """Finding 1: Quit in the tray menu and from the Bundler asks about unsaved settings."""
    app = run.app("editors")
    window = app.open_settings()
    color = window.find("Edit", "Color")
    color.set("UNSAVED")
    equals("the status", lambda: status(window), "Unsaved changes")
    kept = lambda: app.alive and window.open and app.saved("editors")["Color"] == "red"
    assert app.tray_menu("Quit") == ["Settings", "Quit"]
    window.expect_dialog("Quit Editors?")
    window.shows("You have unsaved settings changes. Are you sure you want to discard them?")
    app.tray_menu("Quit")
    stays("a second Quit changes nothing", lambda: kept() and window.dialog() == "Quit Editors?")
    window.answer(False)
    equals("the open dialog", window.dialog, None)
    assert color.value == "UNSAVED" and kept()

    assert app.ask(runtime.QUIT) == 1  # What the Bundler sends
    window.expect_dialog("Quit Editors?")
    assert kept()
    window.answer(True)
    until("the end of the app", lambda: not app.alive and not window.open, 15)
    assert app.saved("editors")["Color"] == "red"


@scenario("editors")
def close_with_text_typed(run):
    """Finding 2: settings that are typed as text count as unsaved, and stay if the user does."""
    app = run.app("editors")
    window = app.open_settings()
    yaml = as_text(window)
    yaml.set("Color: FROM YAML\nSize: 3\n")
    text = yaml.value
    equals("the status", lambda: status(window), "Unsaved changes")
    window.close()
    window.expect_dialog("Unsaved settings")
    window.close()
    stays("a second X changes nothing", lambda: window.open and window.dialog() == "Unsaved settings")
    window.answer(False)
    equals("the open dialog", window.dialog, None)
    assert yaml.value == text
    app.tray_menu("Quit")
    window.expect_dialog("Quit Editors?")
    window.answer(False)
    equals("the open dialog", window.dialog, None)
    assert yaml.value == text
    window.close()
    window.expect_dialog("Unsaved settings")
    window.answer(True)
    until("closed Settings", lambda: not window.open)
    assert app.alive and app.saved("editors")["Color"] == "red"

    # Text that wasn't changed, or was changed back, doesn't count.
    window = app.open_settings()
    yaml = as_text(window)
    text = yaml.value
    yaml.set("Color: blue")
    equals("the status", lambda: status(window), "Unsaved changes")
    yaml.set(text)
    equals("the status", lambda: status(window), "Running")
    window.close()
    until("closed Settings", lambda: not window.open)


@scenario("editors")
def close_with_shortcut_or_message_open(run):
    """Finding 2: the same while the list of keys or another question is open."""
    app = run.app("editors")
    window = app.open_settings()
    edit_shortcut(window)
    key(window, "A").select()
    equals("the shortcut", lambda: shortcut(window), "Ctrl+Alt+A")
    window.close()
    window.expect_dialog("Unsaved settings")
    window.answer(False)
    equals("the open dialog", window.dialog, None)
    assert shortcut(window) == "Ctrl+Alt+A"
    window.find("Button", id="Restore").press()
    window.expect_dialog("Reset all settings to defaults?")
    window.close()
    window.expect_dialog("Unsaved settings")
    window.answer(False)
    window.expect_dialog("Reset all settings to defaults?")
    window.answer(False)
    equals("the open dialog", window.dialog, None)
    assert shortcut(window) == "Ctrl+Alt+A"
    assert app.alive and app.saved("editors")["Key"] == "ctrl+alt+75"

@scenario("editors")
def format_hints(run):
    """As in Windhawk, a color or path setting tidies its text, or says what it expects and keeps its value."""
    app = run.app("editors")
    window = app.open_settings()
    window.find("Button", "Many").expand()
    rgb, argb, path = "Enter a color as #RRGGBB, or leave it empty", "Enter a color as #AARRGGBB, or leave it empty", "Enter an absolute path, or leave it empty"
    hints = lambda: [text for text in window.texts() if text.startswith("Enter a")]
    until("the list", lambda: items(window) == ["#112233", "#445566"])
    assert hints() == []
    # The last one is what is there once the user leaves the setting.
    for name, text, hint, left in (
            ("Rgb", "red", rgb, "#4090E0"), ("Rgb", "#FF4090E0", rgb, "#4090E0"), ("Rgb", " 4090e1 ", None, "#4090E1"), ("Rgb", "1a3", None, "#11AA33"),
            ("Rgb", "#1a3f", rgb, "#11AA33"), ("Rgb", "", None, ""), ("Rgb", "red", rgb, ""),
            ("Argb", "red", argb, "#FF4090E0"), ("Argb", "#123456", None, "#FF123456"), ("Argb", "123", None, "#FF112233"), ("Argb", "8123", None, "#88112233"),
            ("Argb", "#804090E0", None, "#804090E0"),
            ("File", "a.txt", path, ""), ("File", ' "C:/Windows/a.txt" ', None, r"C:\Windows\a.txt"), ("File", r"%TEMP%\a.txt", path, r"C:\Windows\a.txt"),
            ("File", r"C:\a?.txt", path, r"C:\Windows\a.txt"), ("File", r"C:a.txt", path, r"C:\Windows\a.txt"), ("File", r"\\pc\share", None, r"\\pc\share"),
            ("Item 2", "blue", rgb, "#445566"), ("Item 2", "abc", None, "#AABBCC"), ("Item 2", "#445566", None, "#445566")):
        box = window.find("Edit", name)
        box.focus()
        box.set(text)
        equals(f"the hint for {name} = {text!r}", hints, [hint] if hint else [])
        window.find("Edit", "Color").focus()
        equals(f"what is left of {name} = {text!r}", lambda: box.value, left)
        equals(f"the hint after leaving {name}", hints, [])

    window.find("Button", "Choose color", inside=window.find("Group", "Argb")).press()
    window.find("Edit", id="HexTextBox").set("#FF102030")
    equals("the picked color", lambda: window.find("Edit", "Argb").value, "#FF102030")
    equals("the hints", hints, [])

    box = window.find("Edit", "Rgb")
    box.focus()
    box.set("#0a0b0c")
    box.set("#0a0b0c0")
    window.find("Button", id="Apply").press()  # Without leaving the box
    equals("the saved values", lambda: [app.saved("editors")[name] for name in ("Rgb", "File")], ["", r"\\pc\share"])

    # In the text, the same rules apply, but nothing is tidied.
    yaml = as_text(window)
    for text, problem in (("Rgb: 4090E0", "Rgb expects a color as #RRGGBB, or nothing"), ("Argb: '#123456'", "Argb expects a color as #AARRGGBB, or nothing"),
                          ("File: a.txt", "File expects an absolute path, or nothing"), ("Many: ['#112233', blue]", "Many[1] expects a color as #RRGGBB, or nothing")):
        yaml.set(text)
        apply(window)
        window.shows(problem)


@scenario("editors")
def values_from_before_a_format(run):
    """A color that was saved before the mod asked for one stays until the user changes it, and doesn't keep other settings from being saved."""
    app = run.app("editors")
    window = app.open_settings()
    window.find("Edit", "Color").set("first")
    apply(window)
    app.close_settings()
    file = app.data / "editors/settings.json"
    stored = json.loads(file.read_text(encoding="utf-8"))
    stored["values"]["Rgb"] = stored["draft"]["Rgb"] = "red"
    stored["values"]["Argb"] = stored["draft"]["Argb"] = "#ff4090e0"
    file.write_text(json.dumps(stored), encoding="utf-8")
    window = app.open_settings()
    window.shows("Enter a color as #RRGGBB, or leave it empty")
    assert status(window) != "Unsaved changes" and window.find("Edit", "Argb").value == "#ff4090e0"
    box = window.find("Edit", "Rgb")
    box.focus()
    box.set("blue")
    window.find("Edit", "Color").focus()
    equals("the color from before", lambda: box.value, "red")
    window.find("Edit", "Color").set("second")
    apply(window)
    equals("the saved values", lambda: [app.saved("editors")[name] for name in ("Color", "Rgb", "Argb")], ["second", "red", "#ff4090e0"])
    yaml = as_text(window)
    yaml.set(yaml.value.replace("second", "third"))
    apply(window)
    equals("the saved values", lambda: [app.saved("editors")[name] for name in ("Color", "Rgb", "Argb")], ["third", "red", "#ff4090e0"])


@scenario("editors")
def numbers_as_text(run):
    """The text takes numbers in the ways that Windhawk does, and says which ones a setting expects. Null isn't a text."""
    app = run.app("editors")
    window = app.open_settings()
    yaml = as_text(window)
    yaml.set("Size: 0x1F\nSlide: +7\nNumbers: [5.0, 1e1, 0o17]")
    apply(window)
    saves(app, "editors", **{"Size": 31, "Slide": 7, "Numbers[0]": 5, "Numbers[1]": 10, "Numbers[2]": 15})
    for text, problem in (("Size: 1.5", "Size expects an integer"), ("Size: 3000000000", "Size expects an integer"), ("Size: '5'", "Size expects an integer"),
                          ("Slide: 101", "Slide expects an integer between 0 and 100"), ("Color: null", "Color expects text"), ("Words: [one, ~]", "Words[1] expects text")):
        yaml.set(text)
        apply(window)
        window.shows(problem)
    saves(app, "editors", **{"Size": 31, "Slide": 7, "Numbers[0]": 5, "Numbers[1]": 10, "Numbers[2]": 15})


@scenario("editors")
def special_characters_as_text(run):
    """Characters that YAML doesn't allow, or takes for line breaks, stay as they are in settings that go through the text. Others aren't escaped."""
    special = "a\x7fb\x80c\x85d\x9fe\u2028f\u2029g\ufeffh\ufffei\uffffj"
    readable = "\u00a0\u00fc: \u65e5\u672c \U0001F600"
    values = {"Color": special, "Extra": readable}
    app = run.app("editors", files={"editors/settings.json": {"version": 1, "sparse": True, "values": values, "draft": values, "yaml": ""}})
    window = app.open_settings()
    yaml = as_text(window)
    assert readable in yaml.value, ascii(yaml.value)
    yaml.set(yaml.value + "\nSize: 3\n")
    apply(window)
    saves(app, "editors", Color=special, Extra=readable, Size=3)


@scenario("editors")
def mistake_while_the_module_changes(run):
    """What is wrong with the settings stays on the page when the module is turned off or on. That doesn't answer it."""
    app = run.app("editors")
    window = app.open_settings()
    switch, yaml = window.find("Button", id="EntryEnabled"), as_text(window)

    def lasts(what):
        until(what, lambda: what in status(window))
        for on in (False, True):
            switch.turn(on)
            equals("the state", lambda: app.state("editors"), "running" if on else "stopped")
            until("the switch", lambda: switch.enabled and switch.on == on)
            stays(what, lambda: what in status(window))
    yaml.set("Slide: 101")
    apply(window)
    lasts("Slide expects an integer between 0 and 100")
    advanced(window)
    lasts("Slide expects an integer between 0 and 100")
    window.find("Edit", "Settings of Editors Mod as JSON").set("{")
    window.find("Button", "Save").press()
    lasts("Invalid JSON data")


@scenario("editors")
def values_from_before_a_range(run):
    """A number that was saved before the mod gave it a range stays, and is shown as it is, until the user changes it."""
    app = run.app("editors")
    window = app.open_settings()
    window.find("Edit", "Color").set("first")
    apply(window)
    saves(app, "editors", Color="first")
    app.close_settings()
    file = app.data / "editors/settings.json"
    stored = json.loads(file.read_text(encoding="utf-8"))
    stored["values"]["Slide"] = stored["draft"]["Slide"] = 500
    file.write_text(json.dumps(stored), encoding="utf-8")
    window = app.open_settings()
    equals("the number", lambda: number(window, "Slide").value, "500")
    assert status(window) != "Unsaved changes"
    window.find("Edit", "Color").set("second")
    apply(window)
    saves(app, "editors", Color="second", Slide=500)
    yaml = as_text(window)
    yaml.set(yaml.value.replace("second", "third"))
    apply(window)
    saves(app, "editors", Color="third", Slide=500)
    yaml.set(yaml.value.replace("500", "400"))
    apply(window)
    window.shows("Slide expects an integer between 0 and 100")


@scenario("editors")
def type_a_number(run):
    """Finding 10: a number counts as a change while it is still being typed. Real mouse and keyboard."""
    app = run.app("editors")
    window = app.open_settings()
    apply = window.find("Button", id="Apply")
    for name, text, wanted in (("Size", "34", 34), ("Slide", "56", 56), ("Ratio", "0.75", "0.75"), ("Slide", "500", 100)):
        box = number(window, name)
        window.replace(box, text)
        equals("Apply", lambda: apply.enabled, True)
        assert box.focused and status(window) == "Unsaved changes"
        apply.click()
        equals(f"the saved {name}", lambda: app.saved("editors")[name], wanted)
    equals("a number above the limit", lambda: number(window, "Slide").value, "100")

    size = number(window, "Size")
    window.replace(size, "3x")
    window.find("Edit", "Color").click()
    equals("the number after text that isn't one", lambda: size.value, "34")
    window.replace(size, "12")
    equals("Apply", lambda: apply.enabled, True)
    window.replace(size, "34")
    equals("Apply for the saved number", lambda: apply.enabled, False)

    window.replace(size, "77")
    equals("Apply", lambda: apply.enabled, True)
    window.close()
    window.expect_dialog("Unsaved settings")
    window.answer(False)
    equals("the open dialog", window.dialog, None)
    equals("the number", lambda: size.value, "77")
    assert apply.enabled and app.saved("editors")["Size"] == 34


@scenario("editors")
def change_a_list_while_typing(run):
    """Finding 12: Add item, Clear list, and resetting to defaults while the focus is still in an item. Real mouse and keyboard."""
    app = run.app("editors")
    window = app.open_settings()
    numbers = lambda: items(window, "Spinner")
    boxes = lambda: [number(window, f"Item {index + 1}").value for index in range(len(numbers()))]
    window.find("Button", "Numbers").expand()
    equals("the list", boxes, ["1", "2", "3"])
    running = lambda: window.open and app.alive

    window.replace(number(window, "Item 1"), "77")
    window.find("Button", "Add item").press()
    equals("the list after Add item", boxes, ["77", "2", "3", ""])
    stays("Settings is running", running)
    window.replace(number(window, "Item 1"), "78")
    window.find("Button", "Clear list").press()
    equals("the list after Clear list", numbers, [])
    window.find("Button", "Add item").press()
    window.replace(number(window, "Item 1"), "79")
    reset_all(window)
    equals("the list after resetting", boxes, ["1", "2", "3"])
    stays("Settings is running", running)
    window.find("Button", "Numbers").expand(False)

    window.find("Button", "Fonts").expand()
    window.replace(window.find("Edit", "Item 1"), "G")
    window.find("Button", "Add item").press()
    until("one more font", lambda: len(items(window)) == 3 and items(window)[1:] == ["Consolas", ""])
    stays("Settings is running", running)


@scenario("editors", limit=150)
def edit_lists(run):
    """Finding 12: what is typed after adding, moving, removing, and clearing items is saved in the right place."""
    app = run.app("editors")
    window = app.open_settings()

    def fill(item, value, name):
        box = window.find("Spinner" if name == "Numbers" else "Edit", f"Item {item}")
        if name == "Fonts":
            window.replace(box, value)  # It only takes what the user types, and a moment later.
            until("the suggested font", lambda: window.find("ListItem", value).exists)
            window.keys("escape")
        else:
            box.set(value)

    def apply(name, *wanted):
        window.find("Button", id="Apply").press()
        equals(f"the saved {name}", lambda: saved_list(app, name), list(wanted))

    def menu(item, action):
        window.find("Button", f"Item {item} actions").press()
        window.menu(action)

    for name, a, b, start in (("Words", "four", "five", ["one", "two", "three"]), ("Numbers", 40, 50, [1, 2, 3]), ("Fonts", "Georgia", "Verdana", ["Arial", "Consolas"])):
        window.find("Button", name).expand()
        count = len(start) + 1
        window.find("Button", "Add item").press()
        fill(count, a, name)
        apply(name, *start, a)
        menu(count, "Move up")
        fill(count - 1, b, name)
        apply(name, *start[:-1], b, start[-1])
        menu(1, "Remove")
        fill(1, a, name)
        apply(name, a, *([*start[:-1], b, start[-1]][2:]))
        window.find("Button", "Clear list").press()
        window.find("Button", "Add item").press()
        fill(1, b, name)
        apply(name, b)
        window.find("Button", name).expand(False)


@scenario("editors")
def shortcut_over_a_redraw(run):
    """Finding 12: a shortcut is kept if the host opens the page again while the list of keys is open, which closes it."""
    app = run.app("editors")
    window = app.open_settings()
    search = edit_shortcut(window)
    key(window, "A").select()
    app.request_settings("editors")
    until("no list of keys", lambda: not search.exists)
    equals("the shortcut", lambda: shortcut(window), "Ctrl+Alt+A")
    window.find("Button", id="Apply").press()
    equals("the saved shortcut", lambda: app.saved("editors")["Key"], "ctrl+alt+65")

@scenario("editors")
def fraction_in_a_whole_number(run):
    """A whole number setting shows the number that it saves. Real mouse and keyboard."""
    app = run.app("editors")
    window = app.open_settings()
    window.find("Button", "Numbers").expand()
    for name, key, text, wanted in (("Size", "Size", "2.6", 3), ("Slide", "Slide", "7.2", 7), ("Item 2", "Numbers[1]", "4.5", 5), ("Size", "Size", "3.4", 3)):
        box = number(window, name)
        window.replace(box, text)
        window.find("Edit", "Color").click()
        equals(f"{name} after typing {text}", lambda: box.value, str(wanted))
        if name == "Slide":
            equals("the slider", lambda: window.find("Slider", "Slide").value, 7)
        if window.find("Button", id="Apply").enabled:
            apply(window)
        saves(app, "editors", **{key: wanted})
    window.replace(number(window, "Ratio"), "2.6")
    apply(window)
    saves(app, "editors", Ratio="2.6")


@scenario("editors")
def type_a_font_and_go_on(run):
    """What was just typed in a font box or in the shortcut dialog counts, although their suggestions come a moment later. Real mouse and keyboard."""
    app = run.app("editors")
    window = app.open_settings()
    window.find("Button", "Fonts").expand()
    window.replace(window.find("Edit", "Item 1"), "Georgia")
    window.find("Button", "Add item").press()
    equals("the list after Add item", lambda: items(window), ["Georgia", "Consolas", ""])
    apply(window)
    equals("the saved fonts", lambda: saved_list(app, "Fonts"), ["Georgia", "Consolas"])

    window.replace(window.find("Edit", "Face"), "G")
    until("the typed letter", lambda: window.find("Edit", "Face").value == "G")  # Posted messages overtake the keyboard.
    window.close()
    window.expect_dialog("Unsaved settings")
    window.answer(False)
    equals("the open dialog", window.dialog, None)
    window.replace(window.find("Edit", "Face"), "Arial")
    equals("Apply", lambda: window.find("Button", id="Apply").enabled, False)

    window.find("Button", starts="Key: ").click()
    until("the recorder", lambda: shortcut(window) == "Press a shortcut…")
    window.keys("f9")
    until("the shortcut", lambda: shortcut(window) == "F9")
    window.close()
    window.expect_dialog("Unsaved settings")
    window.answer(True)
    until("closed Settings", lambda: not window.open)


@scenario("editors")
def simple_editors(run):
    """Switches, drop-downs, settings that depend on others, emptied numbers, and going back to the saved value."""
    unknown = {"version": 1, "sparse": False, "values": {}, "draft": {"Mode": "odd"}}
    app = run.app("editors", files={"editors/settings.json": unknown})
    window = app.open_settings()
    enabled = lambda: window.find("Button", id="Apply").enabled
    mode, extra = window.find("ComboBox", "Mode"), window.find("Edit", "Extra")
    equals("the text in place of a choice", lambda: mode.help, "odd")

    window.find("Edit", "Color").set("blue")
    equals("Apply", enabled, True)
    window.find("Edit", "Color").set("red")
    equals("Apply for the saved text", enabled, False)
    equals("the status", lambda: status(window), "Running")

    mode.expand()
    until("the choices", lambda: all(window.find("ListItem", name, inside=mode).exists for name in ("Calm mode", "Fast mode")))
    mode.choose("Fast mode")
    extra.set("kept")
    window.find("Button", "On").turn(False)
    until("no Extra", lambda: not extra.exists)
    equals("Apply", enabled, True)
    apply(window)
    saves(app, "editors", Mode="fast", On=0, Extra="kept")
    window.find("Button", "On").turn(True)
    equals("Extra", lambda: extra.value, "kept")
    apply(window)
    saves(app, "editors", On=1, Extra="kept")

    for name in ("Size", "Ratio", "Slide"):
        window.replace(number(window, name), "")
        window.keys("delete")
        equals("Apply", enabled, True)
        apply(window)
        saves(app, "editors", **{name: None})
    app.close_settings()
    window = app.open_settings()
    assert [number(window, name).value for name in ("Size", "Ratio", "Slide")] == ["", "", ""]
    mode.window = window
    mode.expand()
    equals("the chosen mode", lambda: window.find("ListItem", "Fast mode", inside=mode).selected, True)
    assert not enabled()


@scenario("editors")
def step_numbers(run):
    """Arrow buttons, Up and Down, and the slider. Real mouse and keyboard."""
    app = run.app("editors")
    window = app.open_settings()
    slider = window.find("Slider", "Slide")
    for name, up, down in (("Size", "13", "11"), ("Ratio", "0.51", "0.49")):
        box = number(window, name)
        box.click(15)
        until("the focus", lambda: box.focused)
        window.keys("up")
        equals(f"{name} after Up", lambda: box.value, up)
        window.keys("down", "down")
        equals(f"{name} after Down", lambda: box.value, down)
    window.find("Edit", "Color").click()
    size = number(window, "Size")
    size.click(15)
    window.find(id="PopupUpSpinButton", mouse_only=True).click()
    equals("Size after the arrow button", lambda: size.value, "12")
    window.find(id="PopupDownSpinButton", mouse_only=True).click()
    equals("Size after the arrow button", lambda: size.value, "11")

    slide = number(window, "Slide")
    for text, key, end, position in (("99", "up", "100", 100), ("1", "down", "0", 0)):
        window.replace(slide, text)
        window.keys(key, key, key)
        equals(f"Slide after {key}", lambda: slide.value, end)
        equals("the slider", lambda: slider.value, position)
    slider.focus()
    window.keys("right", "right", "left")
    equals("Slide", lambda: slide.value, "1")
    slider.click()
    until("the middle", lambda: 45 <= slider.value <= 55 and slide.value == str(int(slider.value)))
    window.keys("home")
    equals("Slide", lambda: slide.value, "0")
    window.keys("end")
    equals("Slide", lambda: slide.value, "100")
    apply(window)
    saves(app, "editors", Size=11, Ratio="0.49", Slide=100)


@scenario("editors")
def pick_a_color(run):
    """The color picker starts with the color in the box, offers opacity only if the setting has it, and Escape keeps what the box says."""
    app = run.app("editors")
    window = app.open_settings()
    picked, opacity = window.find("Edit", id="HexTextBox"), window.find("Slider", id="AlphaSlider")
    for name, text, color in (("Rgb", "#123456", "#ABCDEF"), ("Argb", "#80123456", "#40ABCDEF")):
        box, choose = window.find("Edit", name), window.find("Button", "Choose color", inside=window.find("Group", name))
        box.set(text)
        choose.press()
        equals("the color in the picker", lambda: picked.value.upper(), text)
        assert opacity.exists == (name == "Argb"), name
        window.front()
        window.keys("escape")
        until("a closed picker", lambda: not picked.exists)
        assert box.value == text
        choose.press()
        picked.set(color)
        equals("the color in the box", lambda: box.value, color)
        window.keys("escape")
        until("a closed picker", lambda: not picked.exists)
        apply(window)
        saves(app, "editors", **{name: color})


@scenario("editors")
def browse(run):
    """Browse… puts a file or a folder in the box, and Cancel changes nothing."""
    app = run.app("editors")
    window = app.open_settings()
    file, folder = run.folder / "chosen.txt", run.folder / "chosen folder"
    file.write_text("x")
    folder.mkdir()
    for name, path in (("File", file), ("Folder", folder)):
        box, button = window.find("Edit", name), window.find("Button", "Browse…", inside=window.find("Group", name))
        before = box.value
        button.press_and_go_on()
        user32.PostMessageW(window.wait_for_picker(), 0x111, 2, 0)  # Cancel
        until("a closed file picker", lambda: not runtime.windows(window.pid, "#32770"), 10)
        assert box.value == before and not window.find("Button", id="Apply").enabled
        button.press_and_go_on()
        window.pick(path)
        equals("the box", lambda: box.value, str(path))
        apply(window)
        saves(app, "editors", **{name: str(path)})


@scenario("editors")
def choose_a_font(run):
    """A suggested font ends up in the box and is saved. Real mouse and keyboard."""
    app = run.app("editors")
    window = app.open_settings()
    face = window.find("Edit", "Face")
    window.replace(face, "eorgi")
    window.find("ListItem", "Georgia").click()
    equals("the box", lambda: face.value, "Georgia")
    apply(window)
    saves(app, "editors", Face="Georgia")
    window.replace(face, "erdan")
    until("the suggestion", lambda: window.find("ListItem", "Verdana").exists)
    window.keys("down", "enter")
    equals("the box", lambda: face.value, "Verdana")
    apply(window)
    saves(app, "editors", Face="Verdana")


@scenario("editors")
def record_a_shortcut(run):
    """A click on the shortcut records the keys that are pressed next. Escape and Tab stop that. Real mouse and keyboard."""
    app = run.app("editors")
    window = app.open_settings()
    box, enabled = window.find("Button", starts="Key: "), lambda: window.find("Button", id="Apply").enabled
    recording = lambda: shortcut(window) == "Press a shortcut…"
    equals("the shortcut", lambda: shortcut(window), "Ctrl+Alt+K")
    box.click()
    until("the recorder", recording)
    window.keys("ctrl", "shift")
    stays("the recorder waits for a key", recording)
    for stop in ("escape", "tab"):
        window.keys(stop)
        equals("the shortcut", lambda: shortcut(window), "Ctrl+Alt+K")
        assert not enabled() and box.focused == (stop == "escape")
        box.click()
        until("the recorder", recording)
    window.keys("ctrl+shift+f9")
    equals("the shortcut", lambda: shortcut(window), "Ctrl+Shift+F9")
    window.keys("f8")
    stays("the shortcut is unchanged", lambda: shortcut(window) == "Ctrl+Shift+F9")
    apply(window)
    saves(app, "editors", Key="ctrl+shift+120")
    for start in ("enter", "space"):
        box.focus()
        window.keys(start)
        until("the recorder", recording)
        window.keys(start)
        equals("the shortcut", lambda: shortcut(window), start.title())
        stays("the shortcut is unchanged", lambda: shortcut(window) == start.title())
    box.click()
    until("the recorder", recording)
    window.keys("backspace")
    equals("the shortcut", lambda: shortcut(window), "Click to set a shortcut")
    apply(window)
    saves(app, "editors", Key="")
    box.click()
    until("the recorder", recording)
    window.keys("ctrl+k")
    equals("the shortcut", lambda: shortcut(window), "Ctrl+K")
    clear = window.find("Button", "Clear")
    clear.press()
    equals("the shortcut", lambda: shortcut(window), "Click to set a shortcut")
    equals("Apply for the saved shortcut", enabled, False)
    assert not clear.exists


@scenario("editors")
def list_of_keys(run):
    """Modifiers and keys that are chosen in the list change the shortcut at once, and the search finds keys by name."""
    app = run.app("editors")
    window = app.open_settings()
    enabled = lambda: window.find("Button", id="Apply").enabled
    modifiers = lambda: [name for name in ("Ctrl", "Alt", "Shift", "Win") if window.find("CheckBox", name).on]
    first = lambda: window.find("ListItem", inside=window.find("List", "Keys"), nth=0).name
    search = edit_shortcut(window)
    assert modifiers() == ["Ctrl", "Alt"] and first() == "K" and key(window, "K").selected and not enabled()

    window.find("CheckBox", "Shift").turn(True)
    equals("the shortcut", lambda: shortcut(window), "Ctrl+Alt+Shift+K")
    for text, wanted in (("8", "8"), ("f5", "F5"), ("page", None), ("pgup", "PgUp"), ("VOLUME", "Volume Mute"), ("K", "K")):
        search.set(text)
        if wanted:
            equals(f"the first key for {text}", first, wanted)
        else:
            window.shows("No matching keys")
    search.set("pause")
    equals("the first key", first, "Pause")
    key(window, "Pause").select()
    equals("the shortcut", lambda: shortcut(window), "Ctrl+Alt+Shift+Pause")
    window.find("CheckBox", "Alt").turn(False)
    window.find("CheckBox", "Shift").turn(False)
    window.find("CheckBox", "Win").turn(True)
    equals("the shortcut", lambda: shortcut(window), "Ctrl+Win+Pause")
    apply(window)
    saves(app, "editors", Key="ctrl+win+19")

    # A modifier can be chosen before the key.
    window.find("Button", "Clear").press()
    equals("the shortcut", lambda: shortcut(window), "Click to set a shortcut")
    if not search.exists:
        edit_shortcut(window)
    until("no modifiers", lambda: modifiers() == [])
    window.find("CheckBox", "Alt").turn(True)
    stays("no shortcut", lambda: shortcut(window) == "Click to set a shortcut")
    key(window, "B").select()
    equals("the shortcut", lambda: shortcut(window), "Alt+B")
    apply(window)
    saves(app, "editors", Key="alt+66")
    window.close()
    until("closed Settings without a question", lambda: not window.open)

@scenario("editors")
def list_menu_and_empty_items(run):
    """Move down, the menu at both ends of a list, and added items that stay empty."""
    app = run.app("editors")
    window = app.open_settings()
    enabled = lambda: window.find("Button", id="Apply").enabled
    window.find("Button", "Words").expand()
    until("the list", lambda: items(window) == ["one", "two", "three"])

    def choices(item):
        window.find("Button", f"Item {item} actions").press()
        return [window.find("MenuItem", name).enabled for name in ("Move up", "Remove", "Move down")]
    assert choices(1) == [False, True, True]
    window.menu("Move down")
    equals("the list", lambda: items(window), ["two", "one", "three"])
    assert choices(3) == [True, True, False]
    window.menu("Move up")
    equals("the list", lambda: items(window), ["two", "three", "one"])
    apply(window)
    equals("the saved words", lambda: saved_list(app, "Words"), ["two", "three", "one"])
    equals("Apply", enabled, False)

    window.find("Button", "Add item").press()
    window.find("Button", "Add item").press()
    equals("the list", lambda: items(window), ["two", "three", "one", "", ""])
    assert not enabled()
    window.find("Edit", "Color").set("blue")
    apply(window)
    saves(app, "editors", Color="blue")
    assert saved_list(app, "Words") == ["two", "three", "one"]


@scenario("editors")
def status_after_apply(run):
    """Every change right after Apply takes the place of "Settings saved."."""
    app = run.app("editors")
    window = app.open_settings()
    window.find("Button", "Words").expand()

    def menu(item):
        window.find("Button", "Item 1 actions").press()
        window.menu(item)

    def restore():
        window.find("Hyperlink", "Reset Color to default: red").press()
    for change in (lambda: menu("Move down"), lambda: menu("Remove"), window.find("Button", "Clear list").press, restore):
        window.find("Edit", "Color").set("blue" if app.saved("editors")["Color"] == "red" else "green")
        apply(window)
        equals("the status", lambda: status(window), "Settings saved.")
        change()
        equals("the status after another change", lambda: status(window), "Unsaved changes", 2)


@scenario("editors")
def reset_settings(run):
    """A link beside each changed setting, and Reset all to defaults, put defaults back, which only Apply saves."""
    app = run.app("editors")
    window = app.open_settings()
    enabled, color, size = lambda: window.find("Button", id="Apply").enabled, window.find("Edit", "Color"), number(window, "Size")
    reset = window.find("Button", id="Restore")
    assert reset.name == "Reset all to defaults" and not reset.enabled and not resets(window), resets(window)

    # Each shows what it goes back to, as the editor shows it.
    changes = {"Reset Color to default: red": lambda: color.set("blue"), "Reset Size to default: 12": lambda: window.find("Spinner", "Size").set(40),
               "Reset Ratio to default: 0.5": lambda: window.find("Spinner", "Ratio").set(2), "Reset Slide to default: 5": lambda: window.find("Slider", "Slide").set(50),
               "Reset On to default: On": lambda: window.find("Button", "On").turn(False), "Reset Mode to default: Calm mode": lambda: window.find("ComboBox", "Mode").choose("Fast mode"),
               "Reset File to default": lambda: window.find("Edit", "File").set("C:\\x")}
    for index, change in enumerate(changes.values()):
        change()
        equals("the links", lambda: resets(window), list(changes)[:index + 1])
    window.find("Button", "Clear").press()
    until("the default shortcut", lambda: window.find("Hyperlink", "Reset Key to default: Ctrl+Alt+K").exists)
    assert reset.enabled
    apply(window)
    saves(app, "editors", Color="blue", Size=40, On=0)

    window.find("Hyperlink", "Reset Color to default: red").press()
    equals("Color", lambda: color.value, "red")
    until("no link", lambda: not window.find("Hyperlink", starts="Reset Color").exists)
    equals("the status", lambda: status(window), "Unsaved changes")
    assert enabled() and size.value == "40" and app.saved("editors")["Color"] == "blue"
    window.find("Hyperlink", "Reset On to default: On").press()
    until("On", lambda: window.find("Button", "On").on)
    window.find("Hyperlink", "Reset Mode to default: Calm mode").press()
    until("no link", lambda: not window.find("Hyperlink", starts="Reset Mode").exists)
    apply(window)
    saves(app, "editors", Color="red", Size=40, On=1, Mode="calm")
    color.set("green")
    until("the link", lambda: window.find("Hyperlink", starts="Reset Color").exists)
    color.set("red")
    until("no link after typing the default", lambda: not window.find("Hyperlink", starts="Reset Color").exists)

    color.set("green")
    reset.press()
    window.expect_dialog("Reset all settings to defaults?")
    window.answer(False)
    stays("nothing is reset", lambda: color.value == "green")
    reset_all(window)
    equals("Color", lambda: color.value, "red")
    equals("the links", lambda: resets(window), [])
    assert size.value == "12" and app.saved("editors")["Size"] == 40 and not reset.enabled
    apply(window)
    saves(app, "editors", Color="red", Size=12, On=1, File="")

    # Text that is typed but can't be read yet goes, too.
    as_text(window).set("Color: [")
    until("Reset all", lambda: reset.enabled)
    reset_all(window)
    until("the defaults as text", lambda: "Color: red" in as_text(window).value)
    assert not enabled()


@scenario("forms")
def reset_groups_and_lists(run):
    """Groups, groups in groups, lists, and what is in a list's items have a link of their own, which leaves everything else alone."""
    app = run.app("forms")
    window = app.open_settings()
    go(window, "Nested")
    for name in ("Rows", "Inner"):
        window.find("Button", name).expand()
    equals("the links", lambda: resets(window), [])
    window.find("Spinner", "Depth").set(9)
    equals("the links", lambda: resets(window), ["Reset General to default", "Reset Inner to default", "Reset Depth to default: 4"])
    window.find("Button", "Enabled").turn(False)
    until("the link", lambda: window.find("Hyperlink", "Reset Enabled to default: On").exists)
    window.find("Hyperlink", "Reset Inner to default").press()
    equals("Depth", lambda: number(window, "Depth").value, "4")
    equals("the links", lambda: resets(window), ["Reset General to default", "Reset Enabled to default: On"])
    window.find("Hyperlink", "Reset General to default").press()
    equals("the links", lambda: resets(window), [])

    second = window.find("Edit", "Row title", nth=1)
    second.set("changed")
    equals("the links", lambda: resets(window), ["Reset Rows to default", "Reset Row title to default: second"])
    window.find("Hyperlink", "Reset Row title to default: second").press()
    equals("the second title", lambda: second.value, "second")
    window.find("Button", "Add item").press()
    window.find("Edit", "Row title", nth=2).set("mine")
    equals("the links", lambda: resets(window), ["Reset Rows to default", "Reset Row title to default"])
    window.find("Hyperlink", "Reset Rows to default").press()
    until("the third item is gone", lambda: not window.find("Button", "Item 3 actions").exists)
    equals("the links", lambda: resets(window), [])


@scenario("forms")
def reset_sections(run):
    """Links to sections, headings, and cards have a link, too. On a section's page, the button only resets that section."""
    app = run.app("forms")
    window = app.open_settings()
    go(window, "Many")
    window.find("Button", "Group A").press()
    reset = window.find("Button", id="Restore")
    equals("the button", lambda: reset.name, "Reset section to defaults")
    assert not reset.enabled
    window.find("Edit", "Text A").set("changed")
    until("the button", lambda: reset.enabled)
    back(window, "Many")
    window.find("Button", "Group B").press()
    window.find("Edit", "Text B").set("changed")
    until("the button", lambda: reset.enabled)
    reset.press()
    equals("Text B", lambda: window.find("Edit", "Text B").value, "first")
    assert not window.dialog() and not reset.enabled
    back(window, "Many")
    equals("the button", lambda: reset.name, "Reset all to defaults")
    equals("the links", lambda: resets(window), ["Reset Group A to default"])
    window.find("Hyperlink", "Reset Group A to default").press()
    equals("the links", lambda: resets(window), [])
    assert window.find("Button", "Group A").exists  # The link in it didn't open the page.
    assert not window.find("Button", id="Apply").enabled

    go(window, "Arranged")
    window.find("Button", "Closed card").expand()
    window.find("Edit", "Two setting").set("changed")
    equals("the links", lambda: resets(window), ["Reset Second things to default", "Reset Closed card to default", "Reset Two setting to default: two"])
    window.find("Edit", "Three setting").set("changed")
    window.find("Hyperlink", "Reset Closed card to default").press()
    equals("the links", lambda: resets(window), ["Reset Second things to default", "Reset Three setting to default: three"])
    window.find("Hyperlink", "Reset Second things to default").press()
    equals("the links", lambda: resets(window), [])

    # Of combined modules, all are reset.
    go(window, "Both")
    for section, name in (("Group L", "Text L"), ("All settings", "Loose 1")):
        window.find("Button", section).press()
        window.find("Edit", name).set("changed")
        back(window, "Both")
    equals("the links", lambda: resets(window), ["Reset Group L to default", "Reset All settings to default"])
    reset_all(window)
    equals("the links", lambda: resets(window), [])
    assert not window.find("Button", id="Apply").enabled


@scenario("editors")
def apply_while_off(run):
    """Settings of a module that is off are saved and used once it is turned on."""
    app = run.app("editors")
    window = app.open_settings()
    switch = window.find("Button", id="EntryEnabled")
    switch.turn(False)
    equals("the module's state", lambda: app.state("editors"), "stopped")
    equals("the status", lambda: status(window), "Off")
    window.find("Edit", "Color").set("blue")
    apply(window)
    equals("the status", lambda: status(window), "Settings saved. The module is off.")
    saves(app, "editors", Color="blue")
    assert not given(app, "Color=blue")
    switch.turn(True)
    equals("the module's state", lambda: app.state("editors"), "running")
    until("the setting that the module gets", lambda: given(app, "Color=blue"))


@scenario("editors")
def apply_with_problems(run):
    """Apply says when the file can't be written, the module can't use a setting, or the app hangs, and works again afterwards."""
    app = run.app("editors")
    window = app.open_settings()
    enabled, color, file = lambda: window.find("Button", id="Apply").enabled, window.find("Edit", "Color"), app.data / "editors" / "settings.json"
    color.set("blue")
    apply(window)
    equals("the status", lambda: status(window), "Settings saved.")
    equals("the status after a moment", lambda: status(window), "Running", 7)

    color.set("green")
    with file.open("rb"):  # It can't be replaced meanwhile.
        apply(window)
        until("the reason", lambda: status(window).startswith("Could not save settings. "))
        assert enabled() and color.value == "green"
    assert app.saved("editors")["Color"] == "blue"
    apply(window)
    saves(app, "editors", Color="green")
    equals("the status", lambda: status(window), "Settings saved.")

    with app.hanging():
        color.set("hang")
        apply(window)
        equals("the status", lambda: status(window), "Settings saved, but the app did not respond.")
        saves(app, "editors", Color="hang")
    color.set("again")
    apply(window)
    equals("the status", lambda: status(window), "Settings saved.")
    until("the setting that the module gets", lambda: given(app, "Color=again"))

    as_text(window).set('Color: "two\\nlines"\n')
    apply(window)
    wanted = "Settings saved, but the module could not use them. Settings for this module can't contain line breaks"
    equals("the status", lambda: status(window), wanted)
    stays("the error", lambda: status(window) == wanted, 4.6)  # Other messages go after 4 seconds.


@scenario("editors")
def damaged_settings(run):
    """Settings that can't be read are only replaced by Apply."""
    damaged = '{"version": 1, "values": {"Color": "bl'
    app = run.app("editors", files={"editors/settings.json": damaged})
    window = app.open_settings()
    file = app.data / "editors" / "settings.json"
    until("the message", lambda: status(window).startswith("Could not load saved settings. "))
    assert window.find("Edit", "Color").value == "red" and window.find("Button", id="Apply").enabled and file.read_text() == damaged
    app.close_settings()
    assert file.read_text() == damaged
    window = app.open_settings()
    apply(window)
    saves(app, "editors", Color="red", Size=12)
    equals("the status", lambda: status(window), "Settings saved.")
    stays("the status, although the module started", lambda: status(window) == "Settings saved.", 1.5)
    equals("the module's state", lambda: app.state("editors"), "running")
    equals("Apply", lambda: window.find("Button", id="Apply").enabled, False)


@scenario("editors")
def settings_after_an_upgrade(run):
    """Settings that a new version adds get their defaults. What the user changed, unset, or emptied stays, and the saved text is written anew if it doesn't fit any more."""
    def upgrade(catalog):
        schema = catalog["modules"][0]["schema"]
        schema[:] = [field for field in schema if field["key"] != "Extra"] + [
            {"key": "Added", "name": "Added", "value": "new"}, {"key": "Fresh", "name": "Fresh", "value": [{"key": "Inner", "name": "Inner", "value": 7}]}]
    app = run.app("editors")
    window = app.open_settings()
    written = "# mine\nColor: blue\nExtra: old\nWords: []\n"
    as_text(window).set(written)
    apply(window)
    saves(app, "editors", Color="blue", Extra="old", Size=None)
    app.stop()

    app = run.app("editors", clean=False)
    window = app.open_settings()
    equals("the text", lambda: as_text(window).value.replace("\r", "\n"), written)
    app.stop()

    app = run.app("editors", clean=False, catalog=upgrade)
    saves(app, "editors", **{"Color": "blue", "Size": None, "Added": "new", "Fresh.Inner": 7})
    assert not saved_list(app, "Words"), app.saved("editors")
    until("the setting that the module gets", lambda: given(app, "Added=new"))
    window = app.open_settings()
    text = as_text(window)
    equals("the text", lambda: sorted(text.value.split()), sorted("Color: blue Added: new Fresh: Inner: 7".split()))
    assert not window.find("Button", id="Apply").enabled
    text.set("Color: green\n")
    apply(window)
    saves(app, "editors", **{"Color": "green", "Added": None, "Fresh.Inner": None})
    app.stop()

    app = run.app("editors", clean=False, catalog=upgrade)
    until("the setting that the module gets", lambda: given(app, "Color=green"))
    saves(app, "editors", **{"Color": "green", "Added": None, "Fresh.Inner": None})


@scenario("editors")
def upgrade_from_before_declared_settings(run):
    """An app from before it remembered which settings its version had: nothing that the user emptied or removed comes back. Later versions add their settings as usual."""
    def upgrade(*added):
        def change(catalog):
            catalog["modules"][0]["schema"] += [{"key": key, "name": key, "value": "new"} for key in added]
        return change
    draft = {"Color": "blue", "Fonts": ["Arial"]}
    old = {"version": 1, "sparse": True, "values": {"Color": "blue", "Fonts[0]": "Arial"}, "draft": draft, "yaml": ""}
    app = run.app("editors", files={"editors/settings.json": old}, catalog=upgrade("Added"))
    until("the list of its settings", lambda: "Added" in app.read("editors", "settings.json").get("declared", []))
    assert app.saved("editors") == old["values"], app.saved("editors")
    window = app.open_settings()
    assert window.find("Edit", "Color").value == "blue" and not window.find("Button", id="Apply").enabled
    app.stop()

    app = run.app("editors", clean=False, catalog=upgrade("Added", "Later"))
    until("the list of its settings", lambda: "Later" in app.read("editors", "settings.json").get("declared", []))
    assert app.saved("editors") == old["values"] | {"Later": "new"}, app.saved("editors")


@scenario("forms")
def dependent_settings(run):
    """Settings that depend on others in groups and list items, a drop-down that the mod fills, and names in the language of Windows."""
    app = run.app("forms")
    window = app.open_settings("nested")
    detail = window.find("Edit", "Detail")
    detail.set("kept")
    window.find("Button", "Enabled").turn(False)
    until("no Detail", lambda: not detail.exists)
    assert not shown(window, "Rich only")
    window.find("ComboBox", "Kind").choose("Rich kind")
    until("the group", lambda: shown(window, "Rich only", "Rich color") == ["Rich only", "Rich color"])
    window.find("ComboBox", "Kind").choose("Plain kind")
    until("no empty group", lambda: not shown(window, "Rich only"))
    window.find("ComboBox", "Kind").choose("Rich kind")

    window.find("Button", "Rows").expand()
    first, second = window.find("Button", "Item 1"), window.find("Button", "Item 2")
    extra = lambda: [window.find("Edit", "Extra", inside=item).exists for item in (first, second)]
    equals("the items with Extra", extra, [False, True])
    window.find("Button", "Row switch", inside=first).turn(True)
    window.find("Button", "Row switch", inside=second).turn(False)
    equals("the items with Extra", extra, [True, False])
    apply(window)
    saves(app, "nested", **{"General.Enabled": 0, "General.Detail": "kept", "Kind": "rich", "Rich.Color": "gold", "Rows[0].More": 1, "Rows[1].More": 0, "Rows[1].Extra": "y"})

    pick, stored = window.find("ComboBox", "Pick"), app.data / "engine" / "ModsWritable" / "nested.ini"
    stored.parent.mkdir(parents=True, exist_ok=True)
    for key, name in (("k1", "Key one"), ("k2", "Key two")):
        assert kernel32.WritePrivateProfileStringW("LocalStorage", f"::wh_select_option::Pick::{key}", name, str(stored))
    pick.expand()
    until("what the mod stored", lambda: all(window.find("ListItem", name, inside=pick).exists for name in ("Key one", "Key two")))
    pick.choose("Key two")
    apply(window)
    saves(app, "nested", Pick="k2")
    assert kernel32.WritePrivateProfileStringW("LocalStorage", "::wh_select_option::Pick::k2", None, str(stored))
    pick.expand()
    until("the choice that the mod no longer offers", lambda: window.find("ListItem", "k2", inside=pick).exists)
    pick.choose("Key one")
    apply(window)
    saves(app, "nested", Pick="k1")

    assert shown(window, "Name in the default language", "Name in another language", "Untranslated greeting") == ["Name in the default language"]
    window.find("ComboBox", "Greeting in the language of Windows").choose("Bye in the language of Windows")
    apply(window)
    saves(app, "nested", Greeting="bye")


@scenario("forms")
def list_of_groups(run):
    """Items that hold several settings keep their values together."""
    app = run.app("forms")
    window = app.open_settings("nested")
    window.find("Button", "Rows").expand()
    item = lambda index: window.find("Button", f"Item {index}")
    title = lambda index: window.find("Edit", "Row title", inside=item(index))
    rows = lambda: [[app.saved("nested").get(f"Rows[{index}].{name}") for name in ("Title", "More", "Extra")] for index in range(3)]
    until("the items", lambda: title(1).value == "first" and title(2).value == "second")
    item(1).expand(False)
    until("a closed item", lambda: not title(1).exists and title(2).exists)
    item(1).expand()
    title(1).set("changed")
    window.find("Button", "Item 1 actions").press()
    window.menu("Move down")
    until("the items in the new order", lambda: title(1).value == "second" and title(2).value == "changed")
    assert window.find("Button", "Row switch", inside=item(1)).on and not window.find("Button", "Row switch", inside=item(2)).on
    window.find("Button", "Add item").press()
    until("an empty item", lambda: title(3).value == "")
    apply(window)
    equals("the saved items", rows, [["second", 1, "y"], ["changed", 0, "x"], [None, None, None]])
    title(3).set("third")
    window.find("Button", "Item 1 actions").press()
    window.menu("Remove")
    until("the items that are left", lambda: title(1).value == "changed" and title(2).value == "third" and not item(3).exists)
    apply(window)
    equals("the saved items", rows, [["changed", 0, "x"], ["third", None, None], [None, None, None]])


@scenario("forms")
def layouts(run):
    """Sections of the author, one page or several, and what stays open or closed."""
    app = run.app("forms")
    window = app.open_settings("arranged")
    names = ("Four setting", "Second things", "Three setting", "Closed card", "Two setting", "First things", "Open card", "Renamed", "One setting", "By the author.")
    wanted = [name for name in names if name not in ("Two setting", "One setting")]
    equals("the page", lambda: [text for text in window.texts() if text in names], wanted)
    window.find("Button", "Closed card").expand()
    until("the contents of the card", lambda: window.find("Edit", "Two setting").exists)
    window.find("Button", "First things").expand(False)
    until("a closed section", lambda: not shown(window, "Open card"))
    remembered = lambda module: runtime.json.loads((app.data / module / "sections.json").read_text(encoding="utf-8"))
    equals("what is remembered", lambda: remembered("arranged"), {"section:Second things/Closed card": False, "section:First things": True})

    go(window, "Nested")
    for name in ("Inner", "Rows"):
        window.find("Button", name).expand()
    until("the contents", lambda: window.find("Spinner", "Depth").exists and window.find("Button", "Add item").exists)
    window.find("Button", "General").expand(False)
    until("a closed group", lambda: not window.find("Button", "Enabled").exists)
    equals("what is remembered", lambda: remembered("nested"), {"General.Inner": False, "Rows": False, "General": True})
    app.close_settings()
    window = app.open_settings("arranged")
    until("the page as it was", lambda: window.find("Edit", "Two setting").exists and not shown(window, "Open card"))
    go(window, "Nested")
    until("the page as it was", lambda: window.find("Button", "Add item").exists and not window.find("Button", "Enabled").exists)
    window.find("Button", "General").expand()
    until("the contents", lambda: window.find("Spinner", "Depth").exists)

    for page, links in (("Few", False), ("Flat", False), ("Many", True)):
        go(window, page)
        until("the groups", lambda: window.find("Button", "Group A").exists)
        assert window.find("Edit", "Text A").exists != links and window.find(id="Search").exists == links


@scenario("forms")
def section_pages(run):
    """The overview keeps its place, marks changed sections, and names the module that a section belongs to."""
    app = run.app("forms")
    window = app.open_settings("many")
    link, bar = window.find("Button", "Group K"), window.find("ScrollBar", id="VerticalScrollBar", inside=window.find(id="SettingsScroll"))
    window.resize(700, 520)
    link.scroll_to().focus()
    until("a page that is scrolled down", lambda: link.focused and bar.value > 0)
    settled = []

    def still():
        settled.append(bar.value)
        return len(settled) > 5 and len(set(settled[-5:])) == 1
    until("the end of scrolling", still)
    link.press()
    window.find("Edit", "Text K").set("changed")
    back(window, "Many")
    until("the link with the focus", lambda: window.find("Button", "Group K, unsaved changes").focused)
    equals("the place on the page", lambda: round(bar.value), round(settled[-1]))
    marked = lambda: [letter for letter in MANY if window.find("Button", f"Group {letter}, unsaved changes").exists]
    assert marked() == ["K"]
    apply(window)
    equals("the marked links", marked, [])
    saves(app, "many", **{"K.TextK": "changed", "A.TextA": "first"})

    go(window, "Both")
    names, owner = ("Left", "Right", "Group L", "Group M", "All settings", "Loose 1"), window.find("Text", id="SectionOwner")
    equals("the overview", lambda: shown(window, *names), list(names[:-1]))
    window.find("Button", "Group M").press()
    equals("the module", lambda: owner.name, "Left")
    window.find("Edit", "Text M").set("one")
    back(window, "Both")
    window.find("Button", "All settings").press()
    equals("the module", lambda: owner.name, "Right")
    window.find("Edit", "Loose 4").set("two")
    apply(window)
    equals("the status", lambda: status(window), "Left: Settings saved.")
    saves(app, "left", **{"M.TextM": "one"})
    saves(app, "right", Loose4="two")


@scenario("forms")
def search(run):
    """The search box finds settings in every section, by name, description, and group."""
    app = run.app("forms")
    window = app.open_settings("many")
    box, link, found = window.find("Edit", "Find a setting"), window.find("Button", "Group A"), window.find("Edit", "Text C")
    names = ["Needle", *(f"{kind} {letter}" for letter in MANY for kind in ("Group", "Text", "Switch"))]
    for text, wanted in (("text c", ["Group C", "Text C"]), ("HAYSTACK", ["Needle"]), ("group d", ["Group D", "Text D", "Switch D"]), ("nothing", []),
                         ("switch", [f"{kind} {letter}" for letter in MANY for kind in ("Group", "Switch")])):
        box.set(text)
        equals(f"what is found for {text}", lambda: shown(window, *names), wanted)
        assert bool(shown(window, "No settings found.")) == (not wanted)
    box.set("text c")
    found.set("found")
    box.set("")
    until("the links", lambda: window.find("Button", "Group C, unsaved changes").exists and not found.exists)
    assert (app.saved("many") or {}).get("C.TextC") != "found"
    apply(window)
    saves(app, "many", **{"C.TextC": "found"})

    def search_again():
        box.set("text c")
        until("the result", lambda: found.exists and not link.exists)

    def cleared():
        until("the links without a search", lambda: box.value == "" and link.exists and not found.exists)
    search_again()
    go(window, "Few")
    until("no search box", lambda: not box.exists)
    go(window, "Many")
    cleared()
    search_again()
    advanced(window)
    until("no search box", lambda: not box.exists and window.find("ComboBox", "Debug logging").exists)
    window.find("ListItem", "Settings").select()
    cleared()
    search_again()
    text = as_text(window)
    until("the whole text without a search box", lambda: not box.exists and "TextA:" in text.value and "TextK:" in text.value)
    window.find("RadioButton", "Visual").select()
    cleared()
    search_again()
    app.request_settings("many")
    cleared()
    link.press()
    until("no search box on a section's page", lambda: window.find("Edit", "Text A").exists and not box.exists)
    window.find("Edit", "Text A").focus()
    for _ in range(12):  # More than there are controls on the page.
        window.keys("tab")
        assert not box.exists
    go(window, "Home")
    until("no search box", lambda: not box.exists)


@scenario("talk", "several")
def text_of_a_combined_module(run):
    """Each member's settings are a text of their own. The texts share the height of the page, and each only changes its member."""
    app = run.app("talk")
    window = app.open_settings("own")
    window.find("RadioButton", "Text").select()
    texts = {id: window.find("Edit", f"Settings of {id.title()} as YAML") for id in ("own", "guest", "other")}
    until("a text for each member", lambda: all("Word: one" in text.value for text in texts.values()))
    before = {id: app.saved(id) for id in texts}
    texts["guest"].set("Word: mine\nSize: 8")
    apply(window)
    saves(app, "guest", Word="mine", Size=8)
    equals("the status", lambda: status(window), "Guest: Settings saved.")
    assert [app.saved(id) for id in ("own", "other")] == [before["own"], before["other"]]
    texts["other"].set("Word: theirs")
    window.find("RadioButton", "Visual").select()
    words = window.find("Edit", "Word")
    equals("the words", lambda: [box.CurrentName and pattern(box, "Value").CurrentValue for box in words.matches()], ["one", "mine", "theirs"])
    assert app.saved("other") == before["other"]
    app.stop()

    # Two texts fit on the page of a maximized window. Its height is what the texts leave between them and above.
    window = run.app("several").open_settings("second")
    window.find("RadioButton", "Text").select()
    first, second = (window.find("Edit", f"Settings of {name} as YAML") for name in ("First", "Second"))
    place = lambda control: control.area[1::2]
    height = lambda control: place(control)[1] - place(control)[0]
    until("the texts", lambda: first.exists and second.exists)
    small = height(first)
    user32.ShowWindowAsync(C.c_void_p(window.handle), 3)
    until("texts that have grown", lambda: height(first) > small)
    page = window.find(id="SettingsScroll")
    until("two texts of the same height that end where the page ends", lambda: abs(height(first) - height(second)) <= 1 and abs(place(second)[1] - place(page)[1]) <= 12)


@scenario("forms")
def unsaved_on_other_pages(run):
    """Edits stay while other pages are open, and Apply only saves the page's own module."""
    app = run.app("forms")
    window = app.open_settings("few")
    title, text = window.find("Text", id="ModuleTitle"), window.find("Edit", "Text A")
    kept = lambda: text.value == "edited" and (app.saved("few") or {}).get("A.TextA") != "edited" and window.find("Button", id="Apply").enabled
    text.set("edited")
    advanced(window)
    window.find("ListItem", "Settings").select()
    until("the edit after Advanced", kept)
    go(window, "Home")
    go(window, "Few")
    until("the edit after Home", kept)
    go(window, "Many")
    window.find("Button", "Group A").press()
    text.set("other")
    back(window, "Many")
    apply(window)
    saves(app, "many", **{"A.TextA": "other"})
    go(window, "Few")
    until("the edit after Apply for another module", kept)

    window.minimize()
    app.request_settings("many")
    equals("the page that was asked for", lambda: title.name, "Many")
    until("Settings in front", lambda: window.in_front)
    app.request_settings("few")
    equals("the page that was asked for", lambda: title.name, "Few")
    until("the edit after requests from the host", kept)
    window.close()
    window.expect_dialog("Unsaved settings")
