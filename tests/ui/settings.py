"""Scenarios for the settings of a module: editors, Apply, Restore defaults, lists, section pages, and unsaved edits."""

from .apps import MANY
from .driver import equals, kernel32, runtime, stays, until, user32
from .scenario import scenario


def status(window):
    return window.find("Text", id="Status").name


def advanced(window):
    window.find("ListItem", "Advanced").select()


def number(window, name):
    """The box inside a number box, which is what someone types in."""
    return window.find("Edit", id="InputBox", inside=window.find("Spinner", name))


def items(window, kind="Edit"):
    """What the open list shows, by item."""
    found = []
    while (item := window.find(kind, f"Item {len(found) + 1}")).exists:
        found.append(item.value)
    return found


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
    window.shows("You have unsaved settings changes.")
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
def close_with_dialog_open(run):
    """Finding 2: text in the YAML and shortcut dialogs counts as unsaved, and comes back if the user stays."""
    app = run.app("editors")
    window = app.open_settings()
    yaml = window.find("Edit", "YAML settings")
    advanced(window)
    window.find("Button", "Edit as YAML…").press()
    yaml.set("Color: FROM YAML\nSize: 3\n")
    text = yaml.value
    window.close()
    window.expect_dialog("Unsaved settings")
    window.close()
    stays("a second X changes nothing", lambda: window.open and window.dialog() == "Unsaved settings")
    window.answer(False)
    window.expect_dialog("Edit settings as YAML")
    assert yaml.value == text
    app.tray_menu("Quit")
    window.expect_dialog("Quit Editors?")
    window.answer(False)
    window.expect_dialog("Edit settings as YAML")
    assert yaml.value == text
    window.answer(True)
    equals("the open dialog", window.dialog, None)
    window.close()
    window.expect_dialog("Unsaved settings")
    window.answer(True)
    until("closed Settings", lambda: not window.open)
    assert app.alive and app.saved("editors")["Color"] == "red"

    # Text that wasn't changed doesn't count.
    window = app.open_settings()
    advanced(window)
    window.find("Button", "Edit as YAML…").press()
    window.expect_dialog("Edit settings as YAML")
    window.close()
    until("closed Settings", lambda: not window.open)

    # Something else is unsaved, and the dialog is only open.
    window = app.open_settings()
    window.find("Edit", "Color").set("blue")
    advanced(window)
    window.find("Button", "Edit as YAML…").press()
    window.expect_dialog("Edit settings as YAML")
    window.close()
    window.expect_dialog("Unsaved settings")
    window.answer(True)
    until("closed Settings", lambda: not window.open)


@scenario("editors")
def close_with_shortcut_or_message_open(run):
    """Finding 2: the same for the shortcut dialog and for a message."""
    app = run.app("editors")
    window = app.open_settings()
    keys = window.find("Edit", "Key name or virtual-key code")
    window.find("Button", "Shortcut options").press()
    window.menu("Enter shortcut manually…")
    window.expect_dialog("Enter shortcut")
    window.replace(keys, "65")
    until("the suggestions for the key", lambda: window.find("ListItem", "A (65)").exists)
    window.close()
    window.expect_dialog("Unsaved settings")
    window.answer(False)
    window.expect_dialog("Enter shortcut")
    assert keys.value == "65"
    window.answer(True)
    equals("the shortcut", lambda: window.find("Edit", "Key").value, "Ctrl+Alt+A")
    advanced(window)
    window.find("Button", "Show log output").press()
    window.expect_dialog("There is no log yet")
    window.close()
    window.expect_dialog("Unsaved settings")
    window.answer(False)
    window.expect_dialog("There is no log yet")
    window.answer(False)
    equals("the open dialog", window.dialog, None)
    assert app.alive and app.saved("editors")["Key"] == "ctrl+alt+75"


@scenario("editors")
def format_hints(run):
    """Finding 9: a color or path setting says when its text isn't one, and still saves it."""
    app = run.app("editors")
    window = app.open_settings()
    window.find("Button", "Many").expand()
    rgb, argb, path = "Enter a color as #RRGGBB, or leave it empty", "Enter a color as #AARRGGBB, or leave it empty", "Enter an absolute path, or leave it empty"
    hints = lambda: [text for text in window.texts() if text.startswith("Enter a")]
    until("the list", lambda: items(window) == ["#112233", "#445566"])
    assert hints() == []
    for name, text, hint in (("Rgb", "red", rgb), ("Rgb", "4090E0", rgb), ("Rgb", "#FF4090E0", rgb), ("Rgb", "#4090e0", None), ("Rgb", "", None),
                             ("Argb", "#4090E0", argb), ("Argb", "#804090E0", None),
                             ("File", "a.txt", path), ("File", r"C:\Windows\a.txt", None), ("File", r"\\pc\share", None),
                             ("Item 2", "blue", rgb), ("Item 2", "#445566", None)):
        window.find("Edit", name).set(text)
        equals(f"the hint for {name} = {text!r}", hints, [hint] if hint else [])

    window.find("Edit", "Argb").set("red")
    window.find("Button", "Choose color", inside=window.find("Group", "Argb")).press()
    window.find("Edit", id="HexTextBox").set("#FF102030")
    equals("the picked color", lambda: window.find("Edit", "Argb").value, "#FF102030")
    equals("the hints", hints, [])

    window.find("Edit", "Rgb").set("red")
    window.find("Button", id="Apply").press()
    equals("the saved color", lambda: app.saved("editors")["Rgb"], "red")
    app.close_settings()
    window = app.open_settings()
    equals("the hint after opening Settings again", hints, [rgb])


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
    """Finding 12: Add item, Clear list, and Restore defaults while the focus is still in an item. Real mouse and keyboard."""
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
    window.find("Button", id="Restore").press()
    equals("the list after Restore defaults", boxes, ["1", "2", "3"])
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
def shortcut_dialog_over_a_redraw(run):
    """Finding 12: a shortcut is saved even if the host opens the page again while the dialog is open."""
    app = run.app("editors")
    window = app.open_settings()
    window.find("Button", "Shortcut options").press()
    window.menu("Enter shortcut manually…")
    window.find("Edit", "Key name or virtual-key code").set("65")
    app.request_settings("editors")
    stays("the dialog", lambda: window.dialog() == "Enter shortcut")
    window.answer(True)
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

    window.find("Button", "Shortcut options").press()
    window.menu("Enter shortcut manually…")
    window.replace(window.find("Edit", "Key name or virtual-key code"), "6")
    until("the typed digit", lambda: window.find("Edit", "Key name or virtual-key code").value == "6")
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
    """The color picker starts with the color in the box, and Escape keeps what the box says."""
    app = run.app("editors")
    window = app.open_settings()
    picked, alpha = window.find("Edit", id="HexTextBox"), window.find("Edit", id="AlphaTextBox")
    for name, text, color, has_alpha in (("Rgb", "#123456", "#ABCDEF", False), ("Argb", "#80123456", "#40ABCDEF", True)):
        box, choose = window.find("Edit", name), window.find("Button", "Choose color", inside=window.find("Group", name))
        box.set(text)
        choose.press()
        equals("the color in the picker", lambda: picked.value.upper(), text)
        assert alpha.exists == has_alpha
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
    """The shortcut box takes the keys that are pressed. Real mouse and keyboard."""
    app = run.app("editors")
    window = app.open_settings()
    box, enabled = window.find("Edit", "Key"), lambda: window.find("Button", id="Apply").enabled
    equals("the shortcut", lambda: box.value, "Ctrl+Alt+K")
    box.click(15)
    until("the focus", lambda: box.focused)
    window.keys("ctrl", "shift", "escape")
    stays("the shortcut is unchanged", lambda: box.value == "Ctrl+Alt+K" and not enabled())
    window.keys("tab")
    until("the focus on the next control", lambda: not box.focused)
    assert box.value == "Ctrl+Alt+K" and not enabled()
    box.focus()
    window.keys("ctrl+shift+f9")
    equals("the shortcut", lambda: box.value, "Ctrl+Shift+F9")
    apply(window)
    saves(app, "editors", Key="ctrl+shift+120")
    box.focus()
    window.keys("backspace")
    equals("the shortcut", lambda: box.value, "")
    apply(window)
    saves(app, "editors", Key="")
    box.focus()
    window.keys("ctrl+k")
    equals("the shortcut", lambda: box.value, "Ctrl+K")
    window.find("Button", "Shortcut options").press()
    window.menu("Clear shortcut")
    equals("the shortcut", lambda: box.value, "")
    equals("Apply for the saved shortcut", enabled, False)


@scenario("editors")
def shortcut_dialog(run):
    """Modifiers, key names, invalid keys, Cancel, and Escape in the dialog for a shortcut."""
    app = run.app("editors")
    window = app.open_settings()
    keys, box = window.find("Edit", "Key name or virtual-key code"), window.find("Edit", "Key")
    enabled = lambda: window.find("Button", id="Apply").enabled

    def open_dialog():
        window.find("Button", "Shortcut options").press()
        window.menu("Enter shortcut manually…")
        window.expect_dialog("Enter shortcut")
    open_dialog()
    modifiers = lambda: [name for name in ("Ctrl", "Alt", "Shift", "Win") if window.find("CheckBox", name).on]
    assert modifiers() == ["Ctrl", "Alt"] and keys.value == "75"
    window.find("CheckBox", "Shift").turn(True)
    window.answer(False)
    equals("the open dialog", window.dialog, None)
    assert box.value == "Ctrl+Alt+K" and not enabled()

    open_dialog()
    assert modifiers() == ["Ctrl", "Alt"]
    for code in ("nonsense", "17", "255", "65x"):  # 17 is Ctrl, and 255 is too high.
        window.replace(keys, code)
        window.answer(True)
        window.shows("Choose a key from the suggestions or enter its virtual-key code.")
        stays("the dialog", lambda: window.dialog() == "Enter shortcut", 0.3)
    window.find("CheckBox", "Shift").focus()
    window.keys("escape")
    equals("the open dialog", window.dialog, None)
    assert box.value == "Ctrl+Alt+K" and not enabled()

    open_dialog()
    window.find("CheckBox", "Alt").turn(False)
    window.find("CheckBox", "Win").turn(True)
    window.replace(keys, "F5")
    window.find("ListItem", "F5 (116)").click()
    equals("the key", lambda: keys.value, "F5 (116)")
    window.answer(True)
    equals("the shortcut", lambda: box.value, "Ctrl+Win+F5")
    apply(window)
    saves(app, "editors", Key="ctrl+win+116")
    stays("no dialog", lambda: window.dialog() is None)  # It takes a moment to go away.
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
        window.find("Text", "Color").context_menu()
        window.menu("Restore default")
    for change in (lambda: menu("Move down"), lambda: menu("Remove"), window.find("Button", "Clear list").press, restore):
        window.find("Edit", "Color").set("blue" if app.saved("editors")["Color"] == "red" else "green")
        apply(window)
        equals("the status", lambda: status(window), "Settings saved.")
        change()
        equals("the status after another change", lambda: status(window), "Unsaved changes", 2)


@scenario("editors")
def restore_defaults(run):
    """Restore default for one setting, and Restore defaults for all of them, are only saved by Apply. Real mouse and keyboard."""
    app = run.app("editors")
    window = app.open_settings()
    enabled, color, size = lambda: window.find("Button", id="Apply").enabled, window.find("Edit", "Color"), number(window, "Size")
    window.find("Button", id="Restore").press()
    stays("no message and nothing to apply", lambda: status(window) == "Running" and not enabled())
    color.set("blue")
    window.find("Spinner", "Size").set(40)
    window.find("Button", "On").turn(False)
    apply(window)
    saves(app, "editors", Color="blue", Size=40, On=0)

    window.find("Text", "Color").click(button="right")
    window.menu("Restore default")
    equals("Color", lambda: color.value, "red")
    equals("Apply", enabled, True)
    assert size.value == "40" and app.saved("editors")["Color"] == "blue"
    window.find("Button", "On").focus()
    window.keys("shift+f10")
    window.menu("Restore default")
    until("On", lambda: window.find("Button", "On").on)
    apply(window)
    saves(app, "editors", Color="red", Size=40, On=1)

    color.set("green")
    window.find("Button", id="Restore").press()
    equals("the status", lambda: status(window), "Defaults loaded. Apply to save.")
    assert color.value == "red" and size.value == "12" and app.saved("editors")["Size"] == 40
    apply(window)
    saves(app, "editors", Color="red", Size=12, On=1)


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

    advanced(window)
    window.find("Button", "Edit as YAML…").press()
    window.find("Edit", "YAML settings").set('Color: "two\\nlines"\n')
    window.answer(True)
    equals("the status", lambda: status(window), "YAML draft updated. Apply to save.")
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
