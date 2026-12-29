"""Scenarios for the settings of a module: editors, Apply, Restore defaults, lists, section pages, and unsaved edits."""

from .driver import equals, runtime, stays, until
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
