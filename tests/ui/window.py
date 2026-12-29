"""Scenarios for window sizes, themes, and keyboard and mouse input."""

import contextlib
import json
import shutil
import subprocess
import threading
import time

from .apps import EDITORS, LONG, MENU, SYMBOL_TARGET, groups, mod
from .driver import CLOSE, KINDS, UIA, C, NotYet, class_name, equals, pattern, picture, runtime, send, stays, uia, until, user32, W
from .home import CMD, OFF, PROBE, progress, symbol_server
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


class Focus:
    """The control that has the focus, as it is now."""

    def __init__(self):
        element = uia.GetFocusedElement()
        area = element.CurrentBoundingRectangle
        self.id, self.kind, self.name, self.automation = tuple(element.GetRuntimeId()), KINDS.get(element.CurrentControlType), element.CurrentName, element.CurrentAutomationId
        self.element, self.area = element, (area.left, area.top, area.right, area.bottom)

    def __repr__(self):
        return f"{self.kind} {self.name!r}" + (f" id={self.automation}" if self.automation else "")


def around(window, area, drawn):
    """What a picture of the window has in and right around this place."""
    frame = W.RECT()
    user32.GetWindowRect(C.c_void_p(window.handle), C.byref(frame))
    width, height, pixels = drawn
    scale = width / (frame.right - frame.left)  # The picture is in real pixels.
    left, right = (min(max(int((x - frame.left) * scale), 0), width) for x in (area[0] - 4, area[2] + 4))
    top, bottom = (min(max(int((y - frame.top) * scale), 0), height) for y in (area[1] - 4, area[3] + 4))
    return [pixels[(row * width + left) * 4:(row * width + right) * 4] for row in range(top, bottom)]


def after(a, b):
    """Whether the place b comes after a in reading order."""
    return b[0] >= a[0] if a[1] < b[3] and b[1] < a[3] else b[1] > a[1]


def tab_around(window, page_left=None):
    """Press Tab until the focus is back where it began, and then Shift+Tab. Every control has to be reached in the order on screen, on the screen, and look different with the focus.

    `page_left` is where the page beside the sidebar begins. Items of lists and of the sidebar are for the arrow keys.
    """
    window.front()
    frame = W.RECT()

    def step(key, last):
        window.keys(key)
        seen = [last]

        def settled():  # A control can pass the focus on to a part of it.
            seen.append(Focus())
            return seen[-1].id != last.id and len(seen) > 4 and len({now.id for now in seen[-4:]}) == 1 and seen[-1]
        return until(f"the focus to leave {last!r} with {key}", settled)
    order = [step("tab", Focus())]  # This also shows the focus.
    wrapped = False  # The first Tab doesn't have to begin at the top.
    while len(order) < 100:
        last, before = order[-1], picture(window.handle)
        now = step("tab", last)
        until(f"{now!r} to look different with the focus", lambda: around(window, now.area, picture(window.handle)) != around(window, now.area, before), 2)
        if now.id == order[0].id:
            break
        user32.GetWindowRect(C.c_void_p(window.handle), C.byref(frame))
        left, top, right, bottom = now.area
        assert frame.left <= left < right <= frame.right and frame.top <= top < bottom <= frame.bottom, f"{now!r} isn't on the screen: {now.area}"
        place = last.element.CurrentBoundingRectangle  # The page can have scrolled.
        place = place.left, place.top, place.right, place.bottom
        if not after(place, now.area) and not (page_left and last.area[0] < page_left <= left):
            assert not wrapped, f"{now!r} at {now.area} comes after {last!r} at {place}, in {order}"
            wrapped = True
        assert now.id not in [other.id for other in order], f"{now!r} is reached twice before {order[0]!r}"
        order.append(now)
    condition = uia.CreateAndCondition(uia.CreatePropertyCondition(UIA.UIA_IsKeyboardFocusablePropertyId, True), uia.CreatePropertyCondition(UIA.UIA_IsEnabledPropertyId, True))
    kinds = {"Button", "CheckBox", "ComboBox", "Edit", "Hyperlink", "Slider"}
    missed, reached = [], {control.id for control in order}
    crumbs = window.find(id="Crumbs")
    if crumbs.exists:  # The way back ends with the open section itself, which leads nowhere.
        here = window.find("Button", inside=crumbs, nth=1).element()
        reached.add(tuple(here.GetRuntimeId()))
    for root in window.roots():
        found = root.FindAll(UIA.TreeScope_Descendants, condition)
        for element in map(found.GetElement, range(found.Length)):
            if KINDS.get(element.CurrentControlType) in kinds and tuple(element.GetRuntimeId()) not in reached and element.CurrentAutomationId not in ("Minimize", "Maximize", "Close"):
                missed.append((KINDS[element.CurrentControlType], element.CurrentName, element.CurrentAutomationId))
    assert not missed, f"Tab doesn't reach {missed}"
    back = [Focus()]
    for _ in order[1:]:
        back.append(step("shift+tab", back[-1]))
    # Tab enters a list at its first item, and Shift+Tab at its last one.
    stop = lambda control: "a list" if control.kind == "ListItem" else control.id
    assert [stop(control) for control in back[1:]] == [stop(control) for control in order[:0:-1]], f"Shift+Tab goes to {back}, and Tab to {order}"
    return order


@scenario("several", "editors", limit=200)
def tab_through_settings(run):
    """Tab and Shift+Tab reach every control of Home, settings, a section, and Advanced in the order on screen. Real keyboard."""
    walked = {}
    app = run.app("several")
    window = app.open_settings()
    window.resize(1000, 700)
    left = window.find("Window", id="PaneRoot").area[2]
    walked["Home"] = tab_around(window, left)
    go = lambda page: window.find("ListItem", page, inside=window.find(id="MenuItemsHost")).select()
    for page in ("Paged", "Pair", "Inside"):
        go(page)
        until("the page", lambda: window.find("Text", id="ModuleTitle").name == page)
        walked[page] = tab_around(window, left)
    window.find("ListItem", "Advanced").select()
    until("Advanced", lambda: window.find("ComboBox", "Debug logging").exists)
    walked["Inside, Advanced"] = tab_around(window, left)
    go("Paged")
    window.find("Button", "Group B").press()
    until("the section", lambda: window.find("Edit", "Text B").exists)
    walked["Group B"] = tab_around(window, left)
    app.stop()
    app = run.app("editors")
    window = app.open_settings()
    window.find("Button", "Words").expand()
    walked["Editors"] = tab_around(window)
    assert not window.find("Button", id="Apply").enabled
    window.find("ListItem", "Advanced").select()
    until("Advanced", lambda: window.find("ComboBox", "Debug logging").exists)
    walked["Editors, Advanced"] = tab_around(window)
    print("\n".join(f"{page}: {order}" for page, order in walked.items()))


def focus_goes(*wanted):
    """Wait until the focus is on the control with this name, and on a control of this kind."""
    equals("the focus", lambda: (Focus().name, Focus().kind)[:len(wanted)], wanted)


@scenario("editors")
def focus_after_a_change(run):
    """When a change draws the page again, the focus stays on the same control or goes to the one that took its place. Real keyboard."""
    app = run.app("editors")
    window = app.open_settings()

    def use(control, pressed, command=None):
        window.front()
        control.focus()
        until(f"the focus on {control!r}", lambda: control.focused)
        window.keys(pressed)
        if command:
            until("the menu", lambda: window.find("Menu").exists)
            for _ in range(4):  # Items that can't be used are skipped.
                if Focus().name == command:
                    break
                window.keys("down")
            focus_goes(command, "MenuItem")
            window.keys("enter")
            until("a closed menu", lambda: not window.find("Menu").exists)
    window.find("Button", "Words").expand()
    items = lambda: [window.find("Edit", f"Item {index}").value for index in range(1, 6) if window.find("Edit", f"Item {index}").exists]
    use(window.find("Button", "Add item"), "space")
    equals("the list", items, ["one", "two", "three", ""])
    focus_goes("Add item")
    use(window.find("Button", "Item 3 actions"), "enter", "Move up")
    equals("the list", items, ["one", "three", "two", ""])
    focus_goes("Item 2 actions")
    use(window.find("Button", "Item 1 actions"), "space", "Remove")
    equals("the list", items, ["three", "two", ""])
    focus_goes("Item 1 actions")
    use(window.find("Button", "Item 3 actions"), "enter", "Remove")
    equals("the list", items, ["three", "two"])
    focus_goes("Item 2 actions")
    use(window.find("Button", "Clear list"), "enter")
    equals("the list", items, [])
    focus_goes("Clear list")
    window.find("Button", "On").turn(False)
    use(window.find("Button", "On"), "shift+f10", "Restore default")
    until("the switch", lambda: window.find("Button", "On").on)
    focus_goes("On")

    window.find("ListItem", "Advanced").select()
    use(window.find("Button", "Edit as YAML…"), "enter")
    window.expect_dialog("Edit settings as YAML")
    window.find("Edit", "YAML settings").set("Color: green")
    window.answer(True)
    no_dialog(window)
    focus_goes("Edit as YAML…")


@scenario()
def focus_after_moving_modules(run):
    """The same in the Bundler, for Move up and down, Combine with, Separate, and Remove. Real keyboard."""
    bundler = run.bundler(run.project("Focused", modules=[{"source": str(mod(run.folder, id, id.title()))} for id in ("alpha", "beta", "gamma")]))
    window = bundler.window
    modules = lambda: [module["id"] for module in bundler.project()["modules"]]

    def use(name, *pressed):
        control = bundler.find("Button", name)
        window.front()
        control.focus()
        until(f"the focus on {control!r}", lambda: control.focused)
        window.keys(*pressed)
    bundler.go("Alpha")
    use("Move down", "space")
    equals("the modules", modules, ["beta", "alpha", "gamma"])
    focus_goes("Move down")
    window.keys("space")
    equals("the modules", modules, ["beta", "gamma", "alpha"])
    focus_goes("Move up")  # There is no way down any more.
    use("Combine with", "enter")
    until("the menu", lambda: window.find("Menu").exists)
    window.keys("enter")
    equals("the title", lambda: bundler.find("Text", id="PageTitle").name, "Beta & Alpha")
    focus_goes("Beta & Alpha", "ListItem")
    use("Move down Beta", "enter")
    equals("the members", lambda: bundler.project()["groups"][0]["modules"], ["alpha", "beta"])
    focus_goes("Move up Beta")
    use("Separate Alpha", "enter")
    until("no combined module", lambda: "groups" not in bundler.project())
    focus_goes("App", "ListItem")
    for left in (2, 1):
        bundler.go(bundler.find("ListItem", inside=bundler.find(id="MenuItemsHost"), nth=2).name)
        use("Remove", "enter")
        equals("the number of modules", lambda: len(modules()), left)
        focus_goes("App", "ListItem")
    bundler.go("Gamma" if modules() == ["gamma"] else modules()[0].title())
    use("Remove", "enter")
    equals("the modules", modules, [])
    focus_goes("Add mods…", "Button")


@scenario("several", "forms")
def open_a_section_with_the_keyboard(run):
    """Enter and Space on a section's link open it at its top, with the focus on the way back. Real keyboard."""
    app = run.app("forms")
    window = app.open_settings("left")
    window.resize(400, 300)  # As small as it gets.
    title, page = window.find("Text", id="ModuleTitle"), window.find(id="SettingsScroll")
    equals("the title", lambda: title.name, "Both")
    for key in ("enter", "space"):
        link = window.find("Button", "All settings")
        window.front()
        link.focus()
        until("the focus on the link", lambda: link.focused)
        until("a page that is scrolled down", lambda: link.area[3] <= page.area[3])
        window.keys(key)
        focus_goes("Both", "Button")
        first = window.find("Edit", "Loose 1")
        until("the top of the section", lambda: first.exists and page.area[1] <= window.find("Text", "Loose 1").area[1] < page.area[1] + 40)
        window.keys(key)  # On the way back
        until("the overview", lambda: title.exists)
        until("the focus on the link", lambda: link.focused)


@scenario("several")
def back_where_there_is_no_way_back(run):
    """The mouse's Back button and Alt+Left do nothing on Home, on a module's page, and while a dialog is open. Real mouse."""
    app = run.app("several")
    window = app.open_settings()
    title = window.find("Text", id="ModuleTitle")

    def nothing(place, unchanged):
        place.click(button="back")
        stays("the page", unchanged, 0.4)
        window.deliver("alt+left", "nothing", lambda: True)
        stays("the page", unchanged, 0.4)
    for page, place in (("Several", window.find("Button", "Open Paged")), ("Paged", window.find("Button", "Group A")), ("Inside", window.find("Edit", "Text"))):
        if page != "Several":
            window.find("ListItem", page, inside=window.find(id="MenuItemsHost")).select()
        equals("the title", lambda: title.name, page)
        place.focus()
        nothing(place, lambda: title.name == page)
    window.find("ListItem", "Paged", inside=window.find(id="MenuItemsHost")).select()
    window.find("Button", "Group B").press()
    box = window.find("Edit", "Text B")
    box.set("edited")
    equals("the status", lambda: window.find("Text", id="Status").name, "Unsaved changes")
    window.close()
    window.expect_dialog("Unsaved settings")
    nothing(window.find("Text", "Unsaved settings"), lambda: window.dialog() == "Unsaved settings" and box.value == "edited")
    window.answer(False)
    no_dialog(window)
    assert box.value == "edited" and app.alive


@scenario("several")
def sidebar_with_the_keyboard(run):
    """The arrow keys, Enter, and Space open the pages and the menus in the sidebar of Settings, once each. Real keyboard."""
    run.startup_task("Several")
    app = run.app("several")
    window = app.open_settings()
    title = window.find("Text", id="ModuleTitle")
    host = window.find(id="MenuItemsHost")
    window.front()
    window.find("ListItem", "Home", inside=host).focus()
    focus_goes("Home", "ListItem")
    for key, name in (("enter", "Plain"), ("space", "Paged"), ("enter", "Inside"), ("space", "Pair")):
        window.keys("down")
        focus_goes(name, "ListItem")
        assert title.name != name
        window.keys(key)
        equals("the title", lambda: title.name, name)
        focus_goes(name, "ListItem")
        stays("the focus on the item", lambda: Focus().name == name, 0.3)
    window.keys("up")
    focus_goes("Inside")

    menu = lambda: window.find("Menu").exists
    startup, tray = window.find("ListItem", id="Startup"), window.find("ListItem", id="StartInTray")

    def choose(item, key, wanted):
        item.focus()
        until(f"the focus on {item!r}", lambda: item.focused)
        window.keys(key)
        until("the menu", menu)
        for _ in range(4):  # Never press Enter on Administrator, which would ask for consent.
            if Focus().name == wanted:
                break
            window.keys("down")
        focus_goes(wanted, "MenuItem")
        window.keys("enter")
        until("a closed menu", lambda: not menu())
        stays("no second menu", lambda: not menu(), 0.4)
        until(f"the focus back on {item!r}", lambda: item.focused)
    choose(startup, "enter", "Normal")
    equals("Startup", lambda: startup.name, "Run at startup: Normal")
    until("Start in tray", lambda: tray.enabled)
    choose(tray, "space", "Off")
    equals("Start in tray", lambda: tray.name, "Start in tray: Off")
    choose(startup, "space", "Off")
    equals("Startup", lambda: startup.name, "Run at startup: Off")
    assert title.name == "Pair" and app.alive


@scenario()
def sidebar_of_the_bundler_with_the_keyboard(run):
    """The same in the Bundler, where Add mods… opens one file picker. Real keyboard."""
    bundler = run.bundler(run.project("Arrows", modules=[{"source": str(mod(run.folder, id, id.title()))} for id in ("alpha", "beta")]))
    window = bundler.window
    title = bundler.find("Text", id="PageTitle")
    window.front()
    bundler.find("ListItem", "App", inside=bundler.find(id="MenuItemsHost")).focus()
    for key, name in (("enter", "Tray icon"), ("space", "Alpha"), ("enter", "Beta")):
        window.keys("down")
        focus_goes(name, "ListItem")
        window.keys(key)
        equals("the title", lambda: title.name, name)
        focus_goes(name, "ListItem")
    window.keys("down")
    focus_goes("Add mods…", "ListItem")
    for key in ("enter", "space"):
        window.keys(key)
        user32.PostMessageW(window.wait_for_picker(), 0x111, 2, 0)  # Cancel
        pickers = lambda: runtime.windows(window.pid, "#32770")
        until("a closed file picker", lambda: not pickers())
        stays("no second picker", lambda: not pickers(), 0.5)
        window.front()
        focus_goes("Add mods…", "ListItem")
    assert title.name == "Beta" and bundler.alive


@scenario(limit=150)
def tab_through_the_bundler(run):
    """Tab and Shift+Tab reach every control on each kind of page in the order on screen. Real keyboard."""
    empty = run.bundler(run.project("Nothing"))
    tab_around(empty.window)
    empty.stop()
    names = ("alpha", "beta", "gamma")
    bundler = run.bundler(run.project("Tabs", modules=[{"source": str(mod(run.folder, id, id.title(), groups("A")))} for id in names],
                                      groups=[{"id": "group:pair", "name": "Pair", "modules": ["alpha", "beta"]}]))
    window = bundler.window
    window.resize(1000, 700)
    until("a compiler", lambda: bundler.find("Button", id="Build").enabled, 20)
    left = window.find("Window", id="PaneRoot").area[2]
    before = bundler.file.read_bytes()
    for page in ("App", "Tray icon", "Alpha", "Gamma", "Pair"):  # Choosing Pair hides its modules.
        bundler.go(page)
        tab_around(window, left)
    assert bundler.file.read_bytes() == before


SETTINGS, BUNDLER = (560, 420), (570, 430)  # The smallest sizes


def outline(window):
    frame = W.RECT()
    user32.GetWindowRect(C.c_void_p(window.handle), C.byref(frame))
    return frame.left, frame.top, frame.right, frame.bottom


def size(window):
    left, top, right, bottom = outline(window)
    return right - left, bottom - top


def inner_width(window):
    inside = W.RECT()
    user32.GetClientRect(C.c_void_p(window.handle), C.byref(inside))
    return inside.right


def caption(window, id):
    """A button of the title bar. Windows describes them twice."""
    return window.find("Button", id=id, inside=window.find("Pane", "AppWindow Custom Title Bar"))


def resize(window, width, height, least=SETTINGS):
    """Give a window this size, or the smallest one that it allows."""
    window.resize(width, height)
    equals("the size of the window", lambda: size(window), (max(width, least[0]), max(height, least[1])))


def everything_fits(window, scroller, sidebar=True):
    """Every control of the page can be scrolled into view and isn't cut off, and the ones around the page are inside the window and don't cover each other."""
    page = window.find(id=scroller)
    left, top, right, bottom = page.area
    usable = uia.CreateAndCondition(uia.CreatePropertyCondition(UIA.UIA_IsKeyboardFocusablePropertyId, True), uia.CreatePropertyCondition(UIA.UIA_IsEnabledPropertyId, True))
    inside = page.element().FindAll(UIA.TreeScope_Descendants, usable)
    inside = [inside.GetElement(index) for index in range(inside.Length)]
    assert inside, "There is nothing on the page"

    def place(element):
        area = element.CurrentBoundingRectangle
        return area.left, area.top, area.right, area.bottom
    for element in inside:
        def fits():
            if shown := pattern(element, "ScrollItem"):
                shown.ScrollIntoView()
            area = place(element)
            return left - 1 <= area[0] < area[2] <= right + 1 and (area[3] - area[1] > bottom - top or top - 1 <= area[1] < area[3] <= bottom + 1)
        until(f"{KINDS.get(element.CurrentControlType)} {element.CurrentName!r} at {place(element)} to fit in {(left, top, right, bottom)}", fits, 2)
    known, frame, around_it = {tuple(element.GetRuntimeId()) for element in inside}, outline(window), []
    found = uia.ElementFromHandle(window.handle).FindAll(UIA.TreeScope_Descendants, usable)
    for element in map(found.GetElement, range(found.Length)):
        area = place(element)
        if KINDS.get(element.CurrentControlType) != "Button" or element.CurrentIsOffscreen or tuple(element.GetRuntimeId()) in known:
            continue
        what = f"Button {element.CurrentName!r} {element.CurrentAutomationId} at {area}"
        assert frame[0] <= area[0] < area[2] <= frame[2] and frame[1] <= area[1] < area[3] <= frame[3], f"{what} isn't inside the window at {frame}"
        for other, there in around_it:
            assert area[2] <= there[0] + 1 or there[2] <= area[0] + 1 or area[3] <= there[1] + 1 or there[3] <= area[1] + 1, f"{what} covers {other}"
        around_it.append((what, area))


def go(window, page):
    """Open an entry's page from the sidebar of Settings, also while the sidebar is hidden."""
    pages = window.find(id="MenuItemsHost")
    if not pages.exists:
        window.find("Button", id="TogglePaneButton").press()
    window.find("ListItem", page, inside=pages).select()
    equals("the title", lambda: window.find("Text", id="ModuleTitle").name, page if page != "Home" else "Windstrap")


@scenario("sizes", limit=150)
def smallest_settings(run):
    """Settings can't get smaller than 560 x 420, and there every control of every kind of page can be reached and is whole."""
    window = run.app("sizes").open_settings()
    resize(window, 100, 100)
    everything_fits(window, "SettingsScroll")
    for page in ("Editors Mod", "Paged", LONG, "Pair"):
        go(window, page)
        if page == "Editors Mod":
            for list_ in ("Many", "Words", "Numbers", "Fonts", "Rows"):
                window.find("Button", list_).expand()
        everything_fits(window, "SettingsScroll")
        if page == "Paged":
            window.find("Button", "Group B").press()
            until("the section", lambda: window.find("Edit", "Text B").exists)
            everything_fits(window, "SettingsScroll")
        window.find("ListItem", "Advanced").select() if page != "Paged" else None
        if page != "Paged":
            until("Advanced", lambda: window.find("ComboBox", "Debug logging").exists)
            everything_fits(window, "SettingsScroll")


@scenario("sizes")
def sidebar_of_settings_at_three_widths(run):
    """Open in a wide window, icons only below 720, and hidden behind a button below 580. Only the button in a wide window is remembered."""
    app = run.app("sizes")
    window = app.open_settings()
    parts = lambda: (window.find("Window", id="PaneRoot"), window.find("Button", id="TogglePaneButton"), window.find("Text", id="ModuleTitle"))
    pane, button, title = parts()
    width = lambda: next((element.CurrentBoundingRectangle.right - element.CurrentBoundingRectangle.left for element in pane.matches()), 0)
    remembered = lambda: json.loads((app.data / "window.json").read_text(encoding="utf-8")).get("paneOpen", True)

    def apart():
        """The button doesn't cover the title."""
        a, b = button.area, title.area
        return a[2] <= b[0] or a[3] <= b[1]
    border = size(window)[0] - inner_width(window)
    for wide, wanted in ((721, 226), (718, 44), (581, 44), (578, 0), (700, 44), (900, 226)):
        resize(window, wide + border, 600)
        equals(f"the width of the sidebar at {wide}", width, wanted)
        until("a title beside the button", apart)
    button.press()
    equals("the width of the sidebar", width, 44)
    equals("what is remembered", remembered, False)
    for wide, wanted in ((650, 44), (570, 0), (900, 44)):
        resize(window, wide, 600)
        equals(f"the width of the sidebar at {wide}", width, wanted)
        assert remembered() is False
    window.close()
    until("a closed window", lambda: not window.open)
    window = app.open_settings()
    pane, button, title = parts()
    equals("the width of the sidebar", width, 44)
    button.press()
    equals("the width of the sidebar", width, 226)
    equals("what is remembered", remembered, True)
    for wide in (650, 570):  # The button now shows the sidebar over the page, until a page is chosen.
        resize(window, wide, 600)
        button.press()
        equals("the width of the sidebar", width, 226)
        go(window, "Plain" if wide == 650 else "Pair")
        equals("the width of the sidebar", width, 44 if wide == 650 else 0)
        until("a title beside the button", apart)
        assert remembered() is True


@scenario("sizes")
def setting_rows_on_a_narrow_page(run):
    """An editor moves below its label while the row is narrower than 420, and back. The draft stays."""
    window = run.app("sizes").open_settings()
    go(window, "Editors Mod")
    window.find("Edit", "Color").set("blue")
    window.find("Button", "Rows").expand()
    for wide, narrow in ((900, ()), (560, ("Title", "Kind")), (900, ())):  # In the smallest window, only the rows of a list are that narrow.
        resize(window, wide, 600)
        for name, kind in (("Color", "Edit"), ("Mode", "ComboBox"), ("Title", "Edit"), ("Kind", "ComboBox")):
            label, editor = window.find("Text", name), window.find(kind, name)

            def arranged():
                editor.scroll_to()
                a, b = label.area, editor.area
                return a[3] <= b[1] and abs(a[0] - b[0]) < 20 if name in narrow else a[2] <= b[0] and a[1] < b[3] and b[1] < a[3]
            until(f"the row {name} at {wide}", arranged)
    assert window.find("Edit", "Color").value == "blue"


@scenario("sizes")
def home_at_different_widths(run):
    """Home has two to four columns of cards, and every card can be reached."""
    window = run.app("sizes").open_settings()
    names = ["Open Editors Mod", "Open Paged", "Open Plain", f"Open {LONG}", "Open Pair"]

    def columns():
        places = set()
        for name in names:  # Something out of sight has no place.
            window.find("Button", name).scroll_to()
            places.add(window.find("Button", name).area[0])
        return len(places)
    for wide, wanted in ((560, 2), (900, 2), (1060, 3), (1300, 4), (1500, 4), (560, 2)):
        resize(window, wide, 500)
        equals(f"the columns at {wide}", columns, wanted)
        everything_fits(window, "SettingsScroll")


def sized_bundler(run, name="Sized", **values):
    """A Bundler with a combined module, a module with every kind of setting, and one with long names."""
    folder = run.folder / name.lower()
    folder.mkdir()
    sources = [mod(folder, "alpha", "Alpha", groups("A")), mod(folder, "beta", "Beta", groups("B")), mod(folder, "gamma", "Gamma", EDITORS), mod(folder, "long", LONG, f"- Text: x\n  $name: {LONG}")]
    return run.bundler(run.project(name, modules=[{"source": str(source)} for source in sources],
                                   groups=[{"id": "group:pair", "name": "Pair", "modules": ["alpha", "beta"]}], **values))


@scenario(limit=150)
def smallest_bundler(run):
    """The Bundler can't get smaller than 570 x 430, and there every control of every page can be reached and is whole."""
    empty = run.bundler(run.project("Nothing"))
    resize(empty.window, 100, 100, BUNDLER)
    empty.stop()
    bundler = sized_bundler(run)
    window = bundler.window
    resize(window, 100, 100, BUNDLER)
    sidebar = window.find("Button", id="TogglePaneButton")
    for page in ("App", "Tray icon", "Alpha", "Gamma", LONG, "Pair"):
        if not window.find(id="MenuItemsHost").exists:
            sidebar.press()
        bundler.go(page)
        if page == "Pair":  # Its modules are listed below it, so the sidebar stays open.
            sidebar.press()
        until("a hidden sidebar", lambda: not window.find(id="MenuItemsHost").exists)
        everything_fits(window, "PageScroll")
        profile = window.find("Button", "Profile").area
        buttons = [caption(window, id).area for id in ("Minimize", "Maximize", "Close")]
        assert profile[2] <= min(area[0] for area in buttons), (profile, buttons)


@scenario()
def sidebar_of_the_bundler_at_three_widths(run):
    """The same as in Settings: open, icons only below 720, and hidden behind a button below 580."""
    bundler = sized_bundler(run, "Widths")
    window = bundler.window
    pane, button, title = window.find("Window", id="PaneRoot"), window.find("Button", id="TogglePaneButton"), window.find("Text", id="PageTitle")
    width = lambda: next((element.CurrentBoundingRectangle.right - element.CurrentBoundingRectangle.left for element in pane.matches()), 0)
    border = size(window)[0] - inner_width(window)
    for wide, wanted in ((900, 218), (721, 218), (718, 44), (581, 44), (578, 0), (650, 44), (721, 218), (578, 0)):
        resize(window, wide + border, 600, BUNDLER)
        equals(f"the width of the sidebar at {wide}", width, wanted)
        until("a title beside the button", lambda: button.area[2] <= title.area[0] or button.area[3] <= title.area[1])
    button.press()
    equals("the width of the sidebar", width, 218)
    bundler.go("Gamma")
    equals("the width of the sidebar", width, 0)


@scenario()
def tray_page_at_different_widths(run):
    """The picture of the taskbar is beside the options, and above them on a page narrower than 620. The menu and the selected item stay."""
    bundler = sized_bundler(run, "Trays", tray=MENU)
    window = bundler.window
    bundler.go("Tray icon")
    menu, option = window.find("List", "Menu preview"), window.find("ListItem", "Quit app")
    rows = lambda: [(element.CurrentName, bool(pattern(element, "SelectionItem").CurrentIsSelected)) for element in window.find("ListItem", inside=menu).matches()]
    window.find("ListItem", "Quit", inside=menu).select()
    wanted = until("a selected item", lambda: ("Quit", True) in rows() and rows())
    before = bundler.file.read_bytes()
    for wide, beside in ((1000, True), (640, False), (570, False), (1000, True), (1400, True)):
        resize(window, wide, 700, BUNDLER)

        def arranged():
            menu.scroll_to()
            a = menu.area
            option.scroll_to()
            b = option.area
            return b[2] <= a[0] if beside else window.find("ListItem", "Quit", inside=menu).exists and a[2] > b[0]
        until(f"the picture at {wide}", arranged)
        equals("the menu", rows, wanted)
    assert bundler.file.read_bytes() == before


def maximized(window):
    return bool(user32.IsZoomed(C.c_void_p(window.handle)))


def through_the_states(window, title, unchanged):
    """Maximize, restore, and minimize with the caption buttons and the title bar. Real mouse."""
    before = size(window)
    bar = window.find("TitleBar", title)
    for use, wanted in ((lambda: caption(window, "Restore" if maximized(window) else "Maximize").press(), True), (lambda: caption(window, "Restore" if maximized(window) else "Maximize").press(), False),
                        (lambda: bar.click(x=200, count=2), True), (lambda: bar.click(x=200, count=2), False)):
        use()
        equals("the maximized state", lambda: maximized(window), wanted)
        until("the same contents", unchanged)
        if not wanted:
            equals("the size", lambda: size(window), before)
    caption(window, "Minimize").press()
    until("a minimized window", lambda: user32.IsIconic(C.c_void_p(window.handle)))
    window.restore()
    equals("the size", lambda: size(window), before)
    until("the same contents", unchanged)
    caption(window, "Restore" if maximized(window) else "Maximize").press()
    until("a maximized window", lambda: maximized(window))
    window.minimize()
    window.restore()
    equals("the maximized state", lambda: maximized(window), True)
    until("the same contents", unchanged)


@scenario("sizes")
def maximize_and_minimize(run):
    """The page, the draft, and the selection stay in both windows, and wide pages keep their limit of 1000. Real mouse."""
    window = run.app("sizes").open_settings()
    go(window, "Editors Mod")
    window.find("Edit", "Color").set("blue")
    window.find("Button", "Words").expand()
    through_the_states(window, "Windstrap", lambda: window.find("Text", id="ModuleTitle").name == "Editors Mod" and window.find("Edit", "Color").value == "blue" and window.find("Button", "Words").expanded
                       and window.find("Text", id="Status").name == "Unsaved changes")
    left, right = window.find("Text", "Color").area[0], window.find("Edit", "Color").area[2]
    assert 900 < right - left <= 1000, (left, right)
    bundler = sized_bundler(run, "Maximized", tray=MENU)
    window = bundler.window
    bundler.go("Tray icon")
    item = window.find("ListItem", "Quit", inside=window.find("List", "Menu preview"))
    item.select()
    through_the_states(window, "Windstrap Bundler", lambda: window.find("Text", id="PageTitle").name == "Tray icon" and item.selected)
    left, right = window.find("Text", "Label").area[0], window.find("List", "Menu preview").area[2]
    assert right - left <= 1000, (left, right)


def on_screen(window):
    """The window is inside the part of the screen that the taskbar leaves free. Its invisible borders can be outside."""
    work = W.RECT()
    user32.SystemParametersInfoW(0x30, 0, C.byref(work), 0)
    left, top, right, bottom = outline(window)
    return work.left - 10 <= left and right <= work.right + 10 and work.top - 10 <= top and bottom <= work.bottom + 10


@scenario("sizes")
def size_is_remembered(run):
    """The size and the maximized state are saved when a window closes, and used the next time."""
    app = run.app("sizes")
    file = run.profiles("Sized")[0]
    places = {"settings": app.data / "window.json", "bundler": file.parent / "window.json"}
    openers = {"settings": app.open_settings, "bundler": lambda: run.bundler().window}
    for kind in ("settings", "bundler"):
        saved = lambda: json.loads(places[kind].read_text(encoding="utf-8"))
        window = openers[kind]()
        assert size(window) == ((865, 600) if kind == "settings" else (900, 620)), size(window)
        resize(window, 700, 500, BUNDLER)
        for on in (False, True, False):
            if maximized(window) != on:
                caption(window, "Restore" if maximized(window) else "Maximize").press()
                equals("the maximized state", lambda: maximized(window), on)
            window.close()
            until("a closed window", lambda: not window.open)
            equals("what is saved", lambda: [saved().get(key) for key in ("width", "height", "maximized")], [700, 500, on])
            window = openers[kind]()
            equals("the maximized state", lambda: maximized(window), on)
            if not on:
                equals("the size", lambda: size(window), (700, 500))
            assert on_screen(window), outline(window)
        window.close()
        until("a closed window", lambda: not window.open)


@scenario("sizes", limit=170)
def damaged_window_file(run):
    """Whatever is in window.json, both windows open in a usable size, and in their normal one if the file has none."""
    screen = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    cases = [("", None), ("{ \"width\": 7", None), ("[1, 2]", None), ("7", None), ({"width": "wide", "height": None, "maximized": "yes", "paneOpen": 3, "startInTray": [], "profile": 5}, None),
             ({"width": 700.5, "height": {}, "profile": "..\\nothing.json"}, None), ({"width": -5, "height": 0}, "least"), ({"width": 10 ** 12, "height": 99999}, "most")]
    for contents, wanted in cases:
        window = run.app("sizes", files={"window.json": contents}).open_settings()
        run.profiles("Sized")
        file = run.bundler_kit() / "data" / "window.json"
        file.write_text(contents if isinstance(contents, str) else json.dumps(contents), encoding="utf-8")
        for which, normal, least in ((window, (865, 600), SETTINGS), (run.bundler().window, (900, 620), BUNDLER)):
            if wanted == "most":
                assert on_screen(which) and size(which)[0] >= screen[0] - 20, (contents, size(which))
            else:
                equals(f"the size with {contents}", lambda: size(which), least if wanted else normal)
            assert not maximized(which) and on_screen(which), contents
        for program in run.started:
            program.stop()
        run.started.clear()


@scenario()
def profile_button_in_the_title_bar(run):
    """At every width, the profile button is whole, in the middle of the window, and takes clicks everywhere. The title bar around it moves the window. The title is there unless the window is narrow."""
    window = sized_bundler(run, "Bar").window
    profile, title = window.find("Button", "Profile"), window.find("Text", "Windstrap Bundler")
    window.front()

    def kinds(start, end, y):
        return {class_name(user32.WindowFromPoint(W.POINT(x, y))) for x in range(int(start), int(end), 5)}
    for wide in (900, 1400, 570, 600, 640, 680, 720, 760, 800, 900, 720, 680, 1400, 680, 600):
        resize(window, wide, 600, BUNDLER)
        inner = inner_width(window)
        whole = min(max(inner - (402 if inner < 660 else 496), 150), 300)

        def in_the_middle():
            left, _, right, _ = profile.area
            if abs(right - left - whole) > 2 or abs(left + right - sum(outline(window)[::2])) > 6:
                raise NotYet(f"it goes from {left} to {right} in {outline(window)} and should be {whole} wide")
            return title.area[2] <= left if inner >= 660 else not title.exists

        def right_places():
            left, top, right, bottom = profile.area
            y, first, last = (top + bottom) // 2, outline(window)[0] + 12, caption(window, "Minimize").area[0]
            return kinds(left + 4, right - 3, y) == {"Microsoft.UI.Content.DesktopChildSiteBridge"} and kinds(first, left - 4, y) | kinds(right + 4, last - 4, y) == {"InputNonClientPointerSource"}
        until(f"a whole button in the middle at {wide}", in_the_middle)
        until(f"the places in the title bar at {wide}", right_places)


def texts_fit(window, scroller):
    """No text of the page goes beyond its sides."""
    page = window.find(id=scroller)
    left, _, right, _ = page.area
    for element in window.find("Text", inside=page).matches():
        area = element.CurrentBoundingRectangle
        assert area.right <= area.left or left - 1 <= area.left <= area.right <= right + 1, (element.CurrentName, area.left, area.right, left, right)


def tooltip(control, text):
    """Move the mouse there, and wait for its tooltip."""
    control.click(x=30, button="right")  # None of the controls that this is used for has a menu.
    until(f"a tooltip with {text!r}", lambda: any(text in element.CurrentName for element in control.window.find("ToolTip").matches()))


@scenario("sizes")
def long_names(run):
    """Long names wrap or end in an ellipsis, stay inside the window, and cover no control. Real mouse for the tooltips."""
    window = run.app("sizes").open_settings()
    for width in (560, 865):
        resize(window, width, 600)
        for page in ("Home", LONG, "Pair"):
            go(window, page)
            texts_fit(window, "SettingsScroll")
            everything_fits(window, "SettingsScroll")
            title = window.find("Text", id="ModuleTitle").area
            if page == LONG:
                assert title[2] <= window.find("Button", id="EntryEnabled").area[0]
                window.find("Button", starts="Group A name").press()
                until("the section", lambda: window.find("Edit", "Inner").exists)
                everything_fits(window, "SettingsScroll")
                crumbs = window.find(id="Crumbs")
                name = window.find("Text", starts="Group A name", inside=crumbs)
                until("the section's name inside the header", lambda: crumbs.area[0] <= name.area[0] < name.area[2] <= crumbs.area[2])
                tooltip(name, "Group " + LONG)
                window.find("Button", "More", inside=crumbs).press()  # There is no room for the way back, so it is in a menu.
                window.find("Button", LONG, inside=window.find("Pane", "EllipsisFlyout", nth=0)).press()
                until("the overview", lambda: window.find("Text", id="ModuleTitle").exists)
    go(window, "Home")
    tooltip(window.find("ListItem", LONG, inside=window.find(id="MenuItemsHost")), LONG)


@scenario()
def long_names_in_the_bundler(run):
    """The same in the Bundler, also with a long file name. Real mouse for the tooltips."""
    folder = run.folder / "long-names"
    folder.mkdir()
    file = folder / f"{'long-file-name-' * 6}.wh.cpp"
    mod(folder, "long", LONG, f"- Text: x\n  $name: {LONG}").rename(file)
    project = run.project("Long", modules=[{"source": str(file)}, {"source": str(mod(folder, "other", "Other"))}], tray=MENU)
    project.write_text(json.dumps(json.loads(project.read_text(encoding="utf-8")) | {"name": LONG}), encoding="utf-8")
    bundler = run.bundler(project)
    window = bundler.window
    for width in (570, 900):
        resize(window, width, 600, BUNDLER)
        for page in ("App", "Tray icon", LONG):
            if not window.find(id="MenuItemsHost").exists:
                window.find("Button", id="TogglePaneButton").press()
            bundler.go(page)
            if width == 570:
                until("a hidden sidebar", lambda: not window.find(id="MenuItemsHost").exists)
            texts_fit(window, "PageScroll")
            everything_fits(window, "PageScroll")
        assert window.find("Text", id="PageTitle").area[2] <= window.find("Button", "Move up").area[0]
        assert window.find("Text", id="PageDetail").area[2] <= window.find("Button", "Move up").area[0]
    tooltip(window.find("Text", id="PageTitle"), LONG)
    tooltip(window.find("Text", id="PageDetail"), file.name)
    tooltip(window.find("Button", "Profile"), LONG)


def all_named(window, what):
    """Everything that is on the window and that someone can use has a name, not only an automation ID."""
    unnamed = window.unnamed(id_counts=False)
    assert not unnamed, f"{what}: {unnamed}"


def dialog_with_names(window, title, yes=False):
    """The dialog with this title is open. Check its names, and close it."""
    window.expect_dialog(title)
    all_named(window, title)
    window.answer(yes)
    no_dialog(window)


@scenario("editors")
def close_right_after_a_dialog(run):
    """A dialog that was just canceled doesn't come back after the question about unsaved settings, which can come while it still fades out."""
    window = run.app("editors").open_settings()
    window.find("Edit", "Color").set("UNSAVED")
    window.find("Button", "Shortcut options").press()
    window.menu("Enter shortcut manually…")
    window.expect_dialog("Enter shortcut")
    window.answer(False)
    window.close()
    window.expect_dialog("Unsaved settings")
    window.answer(False)
    no_dialog(window)
    stays("no dialog", lambda: not window.dialog() and window.open)


@scenario("editors", "several")
def names_in_dialogs(run):
    """Every control in the dialogs, menus, lists, and flyouts of Settings has a name."""
    app = run.app("editors")
    window = app.open_settings()

    def opened(what, is_open=lambda: window.find("Menu").exists):
        until(what, is_open)
        all_named(window, what)
        window.front()
        window.keys("escape")
        until(f"no {what}", lambda: not is_open())
    for name in ("Rgb", "Argb"):
        window.find("Button", "Choose color", inside=window.find("Group", name)).press()
        opened(f"color picker of {name}", lambda: window.find("Edit", id="HexTextBox").exists)
    mode = window.find("ComboBox", "Mode").expand()
    opened("list of modes", lambda: mode.expanded)
    window.replace(window.find("Edit", "Face"), "Ari")
    opened("list of fonts", lambda: window.find("ListItem", "Arial").exists)
    window.find("Edit", "Face").set("Arial")
    window.find("Button", "Words").expand()
    window.find("Button", "Item 2 actions").press()
    opened("menu of an item")
    window.find("Text", "Mode").context_menu()
    opened("menu of a setting")
    options = window.find("Button", "Shortcut options")
    options.press()
    opened("menu of the shortcut")
    options.press()
    window.menu("Enter shortcut manually…")
    dialog_with_names(window, "Enter shortcut")
    window.find("Edit", "Color").set("UNSAVED")
    window.close()
    dialog_with_names(window, "Unsaved settings")
    window.find("ListItem", "Advanced").select()
    window.find("Button", "Edit as YAML…").press()
    dialog_with_names(window, "Edit settings as YAML")
    window.find("Button", "Show log output").press()
    dialog_with_names(window, "There is no log yet")
    window.find("ComboBox", "Debug logging").expand()
    opened("list of logging options", lambda: window.find("ComboBox", "Debug logging").expanded)
    app.stop()

    app = run.app("several")
    window = app.open_settings()
    window.find("ListItem", id="Quit").select()
    dialog_with_names(window, "Quit Several?")
    window.find("ListItem", id="Startup").select()
    opened("menu of Startup")


@scenario()
def names_in_dialogs_of_the_bundler(run):
    """The same for the Bundler."""
    folder = run.folder / "named"
    folder.mkdir()
    sources = [mod(folder, id, id.title(), groups("A")) for id in ("alpha", "beta")]
    run.profiles("Named", modules=[{"source": str(source)} for source in sources] + [{"id": "gone", "source": str(folder / "gone.wh.cpp")}])
    bundler = run.bundler()
    window, menu = bundler.window, bundler.window.find("Menu")

    def opened(what, is_open=lambda: menu.exists):
        until(what, is_open)
        all_named(window, what)
        window.front()
        window.keys("escape")
        until(f"no {what}", lambda: not is_open())
    bundler.find("Button", "Profile").expand()
    opened("profile menu")
    bundler.find("Button", id="Backdrop").expand()
    opened("menu of the background")
    bundler.find("Button", "Profile").expand()
    window.menu("Delete…")
    dialog_with_names(window, "Delete Named?")
    bundler.go("Alpha")
    all_named(window, "page of a module")
    bundler.find("Button", "Combine with").expand()
    opened("menu of Combine with")
    bundler.find("Button", "Choose module icon").press()
    opened("icon picker", lambda: window.find("Edit", "Search icons").exists)
    layout = bundler.find("ComboBox", "Settings layout").expand()
    opened("list of layouts", lambda: layout.expanded)
    window.find("ListItem", inside=bundler.find(id="MenuItemsHost"), nth=4).select()
    bundler.find("Button", "Locate…").press_and_go_on()
    bundler.pick(mod(folder, "other", "Other"))
    dialog_with_names(window, "Use a different mod?")
    bundler.go("Tray icon")
    all_named(window, "Tray icon")
    bundler.stop()

    bundler = run.bundler(run.project("Asked", modules=[{"source": str(sources[0])}]))
    build = bundler.find("Button", id="Build")
    until("a compiler", lambda: build.enabled, 20)
    build.press()
    until("the build", lambda: bundler.find("Button", id="Cancel").exists)
    bundler.window.close()
    dialog_with_names(bundler.window, "Stop bundling?", True)
    until("the end of the Bundler", lambda: not bundler.alive, 20)


@scenario("symbols")
def names_in_the_progress_window(run):
    """The bar, Close, Open settings, and Restart have names, while it loads and after a failure."""
    with symbol_server() as server:
        program = run.program(CMD, SYMBOL_TARGET)
        app = run.app("symbols", files=OFF | {"symbol-probe/settings.json": server.settings(True)})
        window = progress(app)
        until("the bar and the buttons", lambda: all(window.find(kind, name).exists for kind, name in (("ProgressBar", PROBE), ("Button", "Close"), ("Button", "Open settings"))))
        all_named(window, "while it loads")
        server.finish()
        until("Restart", lambda: window.find("Button", f"Restart {PROBE}").exists, 15)
        all_named(window, "after a failure")
        assert program.poll() is None


@scenario("sizes")
def names_of_editors(run):
    """Every kind of editor, also in open lists, has a name that starts with its setting's."""
    window = run.app("sizes").open_settings()
    go(window, "Editors Mod")
    all_named(window, "closed lists")
    for name in ("Many", "Words", "Numbers", "Fonts", "Rows"):
        window.find("Button", name).expand()
        all_named(window, name)
        if name != "Rows":
            assert window.find("Button", "Item 1 actions").exists and any(line[1] in ("Edit", "Group") and line[2].startswith("Item 1") for line in window.tree()), name
        window.find("Button", name).expand(False)
    window.find("Button", "Rows").expand()
    controls = [(line[1], line[2]) for line in window.tree()]
    for kind, name in (("Edit", "Color"), ("Edit", "Size"), ("Edit", "Ratio"), ("Slider", "Slide"), ("Button", "On"), ("Edit", "Extra"), ("ComboBox", "Mode"), ("Edit", "Key"), ("Group", "Rgb"),
                       ("Edit", "Rgb"), ("Group", "Argb"), ("Edit", "Argb"), ("Edit", "File"), ("Edit", "Folder"), ("Edit", "Face"), ("Edit", "Title"), ("ComboBox", "Kind")):
        assert any(found == kind and shown.startswith(name) for found, shown in controls), f"There is no {kind} named {name}"


@contextlib.contextmanager
def answers(what, *windows):
    """These windows answer within a second all the time."""
    longest, ended = [0.0] * len(windows), threading.Event()

    def ask(index):
        while not ended.wait(0.01) and windows[index].open:
            began = time.monotonic()
            with contextlib.suppress(OSError):  # It closed, or took too long, which also counts.
                send(windows[index].handle, 0, limit=5000)
            longest[index] = max(longest[index], time.monotonic() - began)
    threads = [threading.Thread(target=ask, args=(index,), daemon=True) for index in range(len(windows))]
    for thread in threads:
        thread.start()
    try:
        yield
    finally:
        ended.set()
        for thread in threads:
            thread.join(10)
    print(f"Longest wait during {what}: {', '.join(f'{seconds * 1000:.0f} ms' for seconds in longest)}")
    assert max(longest) < 1, f"A window didn't answer for {max(longest):.1f} s during {what}"


@scenario("states", "symbols", limit=120)
def windows_answer_during_work(run):
    """Neither window freezes for more than a second while apps are bundled, modules restart and stop slowly, or symbols load."""
    bundler = run.bundler(run.project("Busy", modules=[{"source": str(mod(run.folder, "busy", "Busy Mod", EDITORS))}]))
    build = bundler.find("Button", id="Build")
    until("a compiler", lambda: build.enabled, 20)
    with answers("a build", bundler.window):
        build.press()
        bundler.window.shows("Bundle ready", 60)
    bundler.stop()

    app = run.app("states")
    window = app.open_settings()
    equals("the module's state", lambda: app.state("moody"), "running")
    until("the module in its process", lambda: "moody" in app.reported())
    assert app.apply("moody", Wait=2500) == 5
    go(window, "Moody")
    window.find("ListItem", "Advanced").select()
    pid = app.pid("moody")
    with answers("a slow restart", window):
        window.find("Button", "Restart Moody").press()
        until("another process", lambda: app.pid("moody") not in (0, pid) and app.state("moody") == "running", 10)
    with answers("a slow stop", window):
        window.find("Button", id="EntryEnabled").turn(False)
        equals("the module's state", lambda: app.state("moody"), "stopped", 10)
    app.stop()

    with symbol_server() as server:
        program = run.program(CMD, SYMBOL_TARGET)
        app = run.app("symbols", files=OFF | {"symbol-probe/settings.json": server.settings(False)})
        small = progress(app)
        with answers("a download in the progress window", small):
            until("a bar that grows", lambda: small.find("ProgressBar", PROBE).value > 0, 10)
            before = small.find("ProgressBar", PROBE).value
            until("a longer bar", lambda: small.find("ProgressBar", PROBE).value > before)
        window = app.open_settings()
        with answers("a download in Settings", window):
            go(window, PROBE)
            server.finish()
            until("the module in its program", lambda: "symbol-probe" in app.reported(), 10)
        assert program.poll() is None


def says_and_ends(run, program, text):
    """Start a program that only shows a message, and close that. Nothing is left running."""
    process = subprocess.Popen([program])
    box = until("the message", lambda: runtime.windows(process.pid, "#32770"), 15)[0]
    until(f"the text {text!r}", lambda: text in runtime.message_of(box))
    user32.PostMessageW(box, CLOSE, 0, 0)
    until("the end of every process", lambda: not run.processes.running())


@scenario("several")
def settings_program_by_itself(run):
    """The program that shows Settings can't be used without the app, and says how to open it."""
    bundle, title = run.bundles["several"]
    run.app("several").stop()  # With its data
    until("the end of the app", lambda: not run.processes.running())
    says_and_ends(run, bundle / "app" / "ui" / f"{title}.exe", "Open this app from the executable beside the app folder.")


@scenario()
def bundler_without_its_folder(run):
    """Windstrap.exe alone, without the app folder beside it, says what is missing."""
    folder = run.folder / "alone"
    folder.mkdir()
    says_and_ends(run, shutil.copy(run.kit / "Windstrap.exe", folder), "Keep the app folder beside this executable.")
    assert [file.name for file in folder.iterdir()] == ["Windstrap.exe"]
