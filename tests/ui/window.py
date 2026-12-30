"""Scenarios for window sizes, themes, and keyboard and mouse input."""

import collections
import contextlib
import itertools
import json
import shutil
import subprocess
import threading
import time

from .apps import EDITORS, LONG, MENU, SYMBOL_TARGET, TARGET, groups, mod
from .driver import CLOSE, KINDS, ROOT, UIA, C, NotYet, Window, class_name, equals, kernel32, ntdll, passing, pattern, picture, process_of, runtime, send, stays, task, uia, until, user32, W, write_picture
from .home import CMD, OFF, PROBE, choose, progress, symbol_server
from .scenario import scenario
from .settings import as_text, edit_shortcut, key, shortcut


def keys(window, *combinations):
    """Really press keys, wherever the focus is in the window."""
    window.front()
    window.keys(*combinations)


def no_dialog(window):
    equals("the open dialog", window.dialog, None)


@scenario("several")
def back_to_the_overview(run):
    """The mouse's Back button and Alt+Left go from a section's page to the link that opened it, wherever the focus is. So does Enter, because the way back has the focus."""
    app = run.app("several")
    window = app.open_settings("paged")
    title, link, box = window.find("Text", id="ModuleTitle"), window.find("Button", "Group B"), window.find("Edit", "Text B")
    crumb = window.find("Button", "Paged", inside=window.find(id="Crumbs"))
    returned = lambda: title.exists and title.name == "Paged" and link.focused
    equals("the title", lambda: title.name, "Paged")

    link.press()
    box.click(button="back")
    until("the overview, with the focus on the link", returned)
    link.click()
    until("the focus on the way back", lambda: crumb.focused)
    window.keys("enter")
    until("the overview, with the focus on the link", returned)
    for control in (box, crumb):
        link.press()
        until("the focus on the way back", lambda: crumb.focused)  # It comes a moment after the page.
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
def keys_before_a_reset(run):
    """In the question of Reset all to defaults, Escape changes nothing and Enter resets, which only Apply saves. Real keyboard."""
    app = run.app("editors")
    window = app.open_settings()
    color, restore = window.find("Edit", "Color"), window.find("Button", id="Restore")
    color.set("blue")
    window.find("Button", id="Apply").press()
    equals("the saved color", lambda: app.saved("editors")["Color"], "blue")
    color.set("UNSAVED")
    for pressed, wanted in (("escape", "UNSAVED"), ("enter", "red")):
        restore.press()
        window.expect_dialog("Reset all settings to defaults?")
        keys(window, pressed)
        no_dialog(window)
        equals("the color", lambda: color.value, wanted)
        stays("nothing else happened", lambda: color.value == wanted and app.saved("editors")["Color"] == "blue", 0.4)


@scenario("several")
def keys_before_administrator(run):
    """Before the app would start as administrator although other programs can change it, both Escape and Enter keep the earlier choice. Real keyboard."""
    name = run.startup_task("Several")
    try:
        window = run.app("several").open_settings()
        startup = window.find(id="Startup")
        choose(window, "Startup", "Normal")
        definition = until("the task", lambda: task(name))
        equals("the choice", lambda: startup.name, "Run at startup: Normal")
        for pressed in ("escape", "enter"):
            choose(window, "Startup", "Administrator")
            window.expect_dialog("Other programs can change this app")
            keys(window, pressed)
            no_dialog(window)
            stays("the choice from before", lambda: startup.name == "Run at startup: Normal" and task(name) == definition)
    finally:
        run.remove_tasks()


@scenario("editors")
def keys_in_editors(run):
    """In the list of keys, Enter takes the closest one and Escape closes the list. In settings as text, Enter adds a line and Escape does nothing. Real keyboard."""
    app = run.app("editors")
    window = app.open_settings()
    status = lambda: window.find("Text", id="Status").name
    before = status()
    old = shortcut(window)
    for typed in ("", "f5"):
        search = edit_shortcut(window)
        until("the focus in the box", lambda: search.focused)
        window.type(typed)
        until("the typed name", lambda: search.value == typed)
        keys(window, "escape")
        until("no list of keys", lambda: not search.exists)
        assert shortcut(window) == old and status() == before, (shortcut(window), status())
    edit_shortcut(window)
    keys(window, "enter")
    stays("the shortcut is unchanged", lambda: shortcut(window) == old, 0.4)
    window.type("f5")
    until("the key", lambda: key(window, "F5").exists)
    keys(window, "enter", "escape")
    equals("the shortcut", lambda: shortcut(window), "Ctrl+Alt+F5")
    window.find("Hyperlink", starts="Reset Key to default").press()
    equals("the status", status, before)

    yaml = as_text(window)
    yaml.set("Color: blue")
    yaml.click()
    until("the focus in the text", lambda: yaml.focused)
    keys(window, "ctrl+end", "enter")
    window.type("Size: 4")
    written = lambda: yaml.value.replace("\r\n", "\n").replace("\r", "\n")
    equals("the text", written, "Color: blue\nSize: 4")
    keys(window, "escape")
    stays("the text", lambda: window.open and yaml.focused and written() == "Color: blue\nSize: 4", 0.4)
    window.find("RadioButton", "Visual").select()
    equals("the color", lambda: window.find("Edit", "Color").value, "blue")
    assert app.saved("editors")["Size"] == 12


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
    as_text(window).set("Text: from YAML")  # Not in a dialog, but it has to stay too.
    another_page("second", "Pair", None)
    assert window.find("Edit", "Word").value == "two" and not window.find("Button", id="Apply").enabled
    another_page("inside", "Inside", None)
    assert window.find("RadioButton", "Text").selected and as_text(window).value == "Text: from YAML"
    window.find("RadioButton", "Visual").select()
    another_page("second", "Pair", None)

    search = edit_shortcut(window)
    key(window, "A").select()
    another_page("paged", "Paged", None)
    until("no list of keys", lambda: not search.exists)
    assert not window.find("Button", id="Apply").enabled

    for ask, question in ((window.close, "Unsaved settings"), (lambda: app.tray_menu("Quit"), "Quit Several?")):
        ask()
        window.expect_dialog(question)
        another_page("inside", "Inside", question)
        window.answer(False)
        no_dialog(window)
        equals("the draft from the YAML", lambda: window.find("Edit", "Text").value, "from YAML")
        app.request_settings("second")
        equals("the draft of the shortcut", lambda: shortcut(window), "Ctrl+Alt+A")
    assert app.alive and app.saved("inside")["Text"] == "here" and app.saved("second")["Key"] == "ctrl+alt+75"


@scenario("several", limit=150)
def leave_while_a_question_is_open(run):
    """Whatever question is open, X and Quit in the tray menu ask theirs about unsaved settings. If the user stays, only a question that isn't about leaving comes back."""
    run.startup_task("Several")
    app = run.app("several")
    window = app.open_settings("second")
    word = window.find("Edit", "Word")
    word.set("UNSAVED")
    leaving = {"Unsaved settings": window.close, "Quit Several?": lambda: app.tray_menu("Quit")}
    others = {"Reset all settings to defaults?": window.find("Button", id="Restore").press,
              "Other programs can change this app": lambda: choose(window, "Startup", "Administrator")}
    for title, open_it in (others | leaving).items():
        for question, ask in leaving.items():
            open_it()
            window.expect_dialog(title)
            ask()
            window.expect_dialog(question)
            window.answer(False)
            if title in others:
                window.expect_dialog(title)
                window.answer(False)
            no_dialog(window)
            stays(f"nothing else after {question} during {title}", lambda: not window.dialog() and app.alive and word.value == "UNSAVED", 0.6)

    window.close()
    window.expect_dialog("Unsaved settings")
    app.tray_menu("Quit")
    window.expect_dialog("Quit Several?")
    window.close()
    window.expect_dialog("Unsaved settings")
    window.answer(True)
    until("closed Settings", lambda: not window.open)
    stays("the app", lambda: app.alive, 0.6)

    window = app.open_settings("second")
    window.find("Edit", "Word").set("UNSAVED")
    window.close()
    window.expect_dialog("Unsaved settings")
    app.tray_menu("Quit")
    window.expect_dialog("Quit Several?")
    window.answer(True)
    until("the end of the app", lambda: not app.alive and not window.open, 15)
    assert app.saved("second")["Word"] == "two"


@scenario("several", limit=150)
def leave_right_after_typing(run):
    """X and Quit ask about text that was typed only an instant before. Text boxes tell the app about it a moment later, so each is tried several times."""
    app = run.app("several")
    window = app.open_settings("second")
    word = window.find("Edit", "Word")
    for question, ask in (("Unsaved settings", window.close), ("Quit Several?", lambda: app.ask(runtime.QUIT))):
        for number in range(10):
            word.set(f"UNSAVED {number}")
            ask()
            until(f"{question} at try {number + 1}", lambda: window.dialog() == question or not window.open)
            assert window.open and app.alive, f"The text was lost without a question at try {number + 1} of {question}"
            window.answer(False)
            no_dialog(window)
            word.set("two")
            equals("the status", lambda: window.find("Text", id="Status").name != "Unsaved changes", True)


@scenario("several", limit=150)
def quit_in_the_same_instant_as_x(run):
    """If X and Quit arrive together, Quit counts, in either order. With unsaved text it asks first."""
    def together(app, window, *requests):
        # Settings finds both waiting once it goes on. It takes sent messages in their order, before any other work.
        process = C.c_void_p(kernel32.OpenProcess(0x800, False, window.pid))
        assert not ntdll.NtSuspendProcess(process)
        try:
            for request in requests:
                if request == "X":
                    assert user32.SendNotifyMessageW(C.c_void_p(window.handle), CLOSE, 0, 0)
                else:
                    assert app.ask(runtime.QUIT) == 1
                time.sleep(0.3)  # The host passes Quit on a moment after it answers. It waits 2 seconds for Settings.
        finally:
            ntdll.NtResumeProcess(process)
            kernel32.CloseHandle(process)

    for requests in (("X", "Quit"), ("Quit", "X")):
        label = " then ".join(requests)
        for number in range(3):
            app = run.app("several")
            window = app.open_settings("second")
            together(app, window, *requests)
            until(f"the end of the app after {label} at try {number + 1}", lambda: not app.alive and not window.open, 15)

        app = run.app("several")
        window = app.open_settings("second")
        word = window.find("Edit", "Word")
        word.set("UNSAVED")
        together(app, window, *requests)
        window.expect_dialog("Quit Several?")
        window.answer(False)
        no_dialog(window)
        stays(f"nothing else after {label}", lambda: not window.dialog() and app.alive and word.value == "UNSAVED", 0.6)
        app.ask(runtime.QUIT)
        window.expect_dialog("Quit Several?")
        window.answer(True)
        until("the end of the app", lambda: not app.alive and not window.open, 15)
        assert app.saved("second")["Word"] == "two"


@scenario()
def keys_in_questions_of_the_bundler(run):
    """Escape and Enter both keep the project, the mod, and the build, because the safe button is marked. Real keyboard."""
    folder = run.folder / "asked"
    folder.mkdir()
    file, = run.saved_projects("Kept", modules=[{"id": "asked", "source": str(folder / "asked.wh.cpp")}])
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
        bundler.find("Button", starts="Project: ").expand()
        window.menu("Delete…")
    both("Delete Kept?", delete)
    stays("the project", lambda: file.is_file() and bundler.find("Edit", id="AppName").value == "Kept")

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
    escape_closes(window, window.find("Button", "Edit shortcut"), "enter", lambda: window.find("Edit", "Search keys").exists)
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
    escape_closes(window, bundler.find("Button", starts="Project: "), "enter", menu)
    backdrop = bundler.find("ComboBox", id="Backdrop")
    escape_closes(window, backdrop, "space", lambda: backdrop.expanded)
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
    use(window.find("Hyperlink", "Reset Words to default"), "enter")
    equals("the list, which stays open", items, ["one", "two", "three"])
    focus_goes("Words")
    window.find("Edit", "Item 1").set("changed")
    window.find("Hyperlink", "Reset Words to default").click()
    equals("the list, which stays open", items, ["one", "two", "three"])
    focus_goes("Words")
    window.find("Button", "On").turn(False)
    use(window.find("Hyperlink", "Reset On to default: On"), "enter")
    until("the switch", lambda: window.find("Button", "On").on)
    focus_goes("On")

    use(window.find("RadioButton", "Text"), "space")
    until("the settings as text", lambda: window.find("Edit", "Settings of Editors Mod as YAML").exists)
    focus_goes("Text", "RadioButton")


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
    tray.focus()
    until("the focus on Start in tray", lambda: tray.focused)
    for pressed, on in (("space", "Off"), ("enter", "On"), ("space", "Off")):
        window.keys(pressed)
        equals("Start in tray", lambda: tray.name, f"Start in tray: {on}")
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
    if inner_width(window) < 580:  # The sidebar goes a moment later.
        until("a hidden sidebar", lambda: not window.find(id="MenuItemsHost").exists)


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
        project = window.find("Button", starts="Project: ").area
        buttons = [caption(window, id).area for id in ("Minimize", "Maximize", "Close")]
        assert project[2] <= min(area[0] for area in buttons), (project, buttons)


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
    file = run.saved_projects("Sized")[0]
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
        run.saved_projects("Sized")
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
def project_button_in_the_title_bar(run):
    """At every width, the Project button is whole, in the middle of the window, and takes clicks everywhere. The title bar around it moves the window. The title is there unless the window is narrow."""
    window = sized_bundler(run, "Bar").window
    project, title = window.find("Button", starts="Project: "), window.find("Text", "Windstrap Bundler")
    window.front()

    def kinds(start, end, y):
        return {class_name(user32.WindowFromPoint(W.POINT(x, y))) for x in range(int(start), int(end), 5)}
    for wide in (900, 1400, 570, 600, 640, 680, 720, 760, 800, 900, 720, 680, 1400, 680, 600):
        resize(window, wide, 600, BUNDLER)
        inner = inner_width(window)
        whole = min(max(inner - (402 if inner < 660 else 496), 150), 300)

        def in_the_middle():
            left, _, right, _ = project.area
            if abs(right - left - whole) > 2 or abs(left + right - sum(outline(window)[::2])) > 6:
                raise NotYet(f"it goes from {left} to {right} in {outline(window)} and should be {whole} wide")
            return title.area[2] <= left if inner >= 660 else not title.exists

        def right_places():
            left, top, right, bottom = project.area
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
    tooltip(window.find("Button", starts="Project: "), LONG)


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
    window.find("Button", id="Restore").press()
    window.expect_dialog("Reset all settings to defaults?")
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
    search = edit_shortcut(window)
    opened("list of keys", lambda: search.exists)
    window.find("Edit", "Color").set("UNSAVED")
    window.find("Button", id="Restore").press()
    dialog_with_names(window, "Reset all settings to defaults?")
    window.close()
    dialog_with_names(window, "Unsaved settings")
    as_text(window)
    all_named(window, "settings as text")
    window.find("ListItem", "Advanced").select()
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
    run.saved_projects("Named", modules=[{"source": str(source)} for source in sources] + [{"id": "gone", "source": str(folder / "gone.wh.cpp")}])
    bundler = run.bundler()
    window, menu = bundler.window, bundler.window.find("Menu")

    def opened(what, is_open=lambda: menu.exists):
        until(what, is_open)
        all_named(window, what)
        window.front()
        window.keys("escape")
        until(f"no {what}", lambda: not is_open())
    bundler.find("Button", starts="Project: ").expand()
    opened("project menu")
    backdrop = bundler.find("ComboBox", id="Backdrop").expand()
    opened("list of backgrounds", lambda: backdrop.expanded)
    bundler.find("Button", starts="Project: ").expand()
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
    for kind, name in (("Edit", "Color"), ("Edit", "Size"), ("Edit", "Ratio"), ("Slider", "Slide"), ("Button", "On"), ("Edit", "Extra"), ("ComboBox", "Mode"), ("Button", "Key: "), ("Group", "Rgb"),
                       ("Edit", "Rgb"), ("Group", "Argb"), ("Edit", "Argb"), ("Edit", "File"), ("Edit", "Folder"), ("Edit", "Face"), ("Edit", "Title"), ("ComboBox", "Kind")):
        assert any(found == kind and shown.startswith(name) for found, shown in controls), f"There is no {kind} named {name}"


DARK, LIGHT = {"apps_light": 0, "taskbar_light": 0}, {"apps_light": 1, "taskbar_light": 1}


def luminance(color):
    """How light a pixel is for the eye, from 0 to 1, as WCAG defines it."""
    parts = [(color >> shift & 0xFF) / 255 for shift in (16, 8, 0)]
    red, green, blue = (part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in parts)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(a, b):
    a, b = sorted((luminance(a), luminance(b)))
    return (b + 0.05) / (a + 0.05)


def rectangle(element):
    area = element.CurrentBoundingRectangle
    return area.left, area.top, area.right, area.bottom


class Picture:
    """A picture of a window, whose places are those that Windows tells, in its own pixels."""

    def __init__(self, handle):
        self.frame = outline(Window(0, handle))
        self.width, self.height, self.pixels = picture(handle)
        assert self.pixels, "The window has no picture"
        self.colors = memoryview(self.pixels).cast("I")
        self.scale = self.width / (self.frame[2] - self.frame[0])
        self.background = collections.Counter(self.colors[::97]).most_common(1)[0][0] & 0xFFFFFF
        self.focus = []
        with contextlib.suppress(*passing):  # The one with the focus may just have gone.
            focused = uia.GetFocusedElement()
            if focused.CurrentProcessId == process_of(handle):
                left, top, right, bottom = rectangle(focused)
                self.focus = [(left - 7, top - 7, right + 7, top + 3), (left - 7, bottom - 3, right + 7, bottom + 7), (left - 7, top, left + 3, bottom), (right - 3, top, right + 7, bottom)]
                if bottom - top < 60:  # The outline of a switch or of the way back is partly inside.
                    self.focus = [(left - 7, top - 7, right + 7, bottom + 7)]

    def pixels_of(self, area):
        return [int((value - self.frame[side % 2]) * self.scale) for side, value in enumerate(area)]

    def part(self, area):
        """The colors in each row of a place on the screen."""
        left, right = (min(max(int((x - self.frame[0]) * self.scale), 0), self.width) for x in (area[0], area[2]))
        top, bottom = (min(max(int((y - self.frame[1]) * self.scale), 0), self.height) for y in (area[1], area[3]))
        return [[color & 0xFFFFFF for color in self.colors[row * self.width + left:row * self.width + right]] for row in range(top, bottom)]

    def difference(self, other, but=()):
        """How many pixels clearly differ from those in another picture, apart from some places in that one and the outline of the control with the focus.

        WinUI draws that outline in the colors of the earlier theme until the focus moves. One of its two lines can be seen in any theme.
        """
        if (self.width, self.height) != (other.width, other.height):
            return self.width * self.height
        size, count = self.width * 4, 0
        skipped = [self.pixels_of(area) for area in self.focus] + [other.pixels_of(area) for area in [*other.focus, *but]]
        for row in range(self.height):
            a, b = (one.pixels[row * size:(row + 1) * size] for one in (self, other))
            if a != b:
                hidden = [(left, right) for left, top, right, bottom in skipped if top <= row <= bottom]
                count += sum(max(abs(a[at + part] - b[at + part]) for part in range(3)) > 24 and not any(left <= at // 4 <= right for left, right in hidden)
                             for at in range(0, size, 4) if a[at:at + 4] != b[at:at + 4])
        return count


def settled(handle, light):
    """A picture of a window that has the light or dark colors and doesn't move any more."""
    last, since = Picture(handle), time.monotonic()

    def still():
        nonlocal last, since
        now = Picture(handle)
        if now.difference(last) >= 100:  # A text cursor may blink.
            last, since = now, time.monotonic()
        behind = now.colors[now.width * 8 + now.width // 4] & 0xFFFFFF  # The title bar's material can follow later than the controls, and a dialog darkens it.
        if (luminance(now.background) > 0.4) != light or (luminance(behind) > 0.2) != light:
            raise NotYet(f"its background is {now.background:06X}, and {behind:06X} in the title bar")
        return time.monotonic() - since > 0.4 and now  # Animations can start a little later.
    return until(f"a {'light' if light else 'dark'} window", still, 8)


def readable(window, shown, what, scroller=None):
    """Every text that can be used stands out from what is behind it, at least 4.5 to 1 as WCAG asks, and text boxes have a visible lower edge. While a dialog is open, only its own."""
    title = window.dialog()
    inside = window.find("Window", title) if title else None
    scroller = window.find(id="ContentScrollViewer", inside=inside) if title else window.find(id=scroller) if scroller else None
    page = scroller.area if scroller and scroller.exists else None
    walker, bad = uia.ControlViewWalker, []

    def whole(area):
        """Not cut off by the edge of the page."""
        return not (page and page[0] <= area[0] and area[2] <= page[2] + 1 and (area[1] <= page[1] + 1 < area[3] or page[3] - 1 <= area[3]))
    texts = 0
    for element in window.find("Text", inside=inside).matches():
        area = rectangle(element)
        parent = walker.GetParentElement(element)
        if not element.CurrentName.strip() or area[2] <= area[0] or not whole(area) or not parent.CurrentIsEnabled:
            continue
        texts += 1
        colors = collections.Counter(itertools.chain(*shown.part(area)))
        behind = colors.most_common(1)[0][0]
        best = max(contrast(color, behind) for color in colors)
        if best < 4.5:
            bad.append(f"{element.CurrentName!r} has {best:.1f} on {behind:06X}")
    assert texts, f"{what}: no text was found"
    for element in window.find("Edit", inside=inside).matches():
        area = rectangle(element)
        if area[2] <= area[0] or not element.CurrentIsEnabled or not whole(area):
            continue
        middle = (area[0] + area[2]) // 2
        edge = [row[0] for row in shown.part((middle, area[3] - 3, middle + 2, area[3] + 4))]
        if max(contrast(color, edge[-1]) for color in edge) < 1.05:
            bad.append(f"the lower edge of {element.CurrentName!r} can't be seen on {edge[-1]:06X}")
    assert not bad, f"{what}: {bad}"


def follow_the_theme(run, pages, scroller, but=lambda window: ()):
    """Open each page in both themes. It has to be readable, and after a change it has to look like a page that is opened in the new theme.

    `pages` are the name, a function that opens a window with that page, and one that closes it.
    """
    def alike(name, changed, opened, window):
        count = changed.difference(opened, but(window))
        if count >= 150:
            folder = ROOT / "build" / "ui-themes"
            folder.mkdir(exist_ok=True)
            for shown, kind in ((changed, "changed"), (opened, "opened")):
                write_picture(folder / f"{name}, {kind}.png", shown.width, shown.height, shown.pixels)
        assert count < 150, f"{name}: after the change, {count} pixels differ from a window that is opened in this theme"
    for name, start, end in pages:
        run.change_windows(**DARK)
        window = start()
        dark = settled(window.handle, False)
        readable(window, dark, f"{name}, dark", scroller)
        run.change_windows(**LIGHT)
        changed = settled(window.handle, True)
        end(window)
        window = start()
        light = settled(window.handle, True)
        readable(window, light, f"{name}, light", scroller)
        alike(f"{name}, light", changed, light, window)
        run.change_windows(**DARK)
        alike(f"{name}, dark", settled(window.handle, False), dark, window)
        end(window)


def close_anyway(window):
    """Close Settings, also with unsaved changes."""
    window.close()
    until("a closed window or the question", lambda: not window.open or window.dialog() == "Unsaved settings")
    if window.open:
        window.answer(True)
    until("a closed window", lambda: not window.open)


@scenario("several", "editors", limit=240)
def light_and_dark_in_settings(run):
    """Every kind of page and dialog of Settings is readable in light and dark, and follows a change of the theme as if it had just been opened. Drafts stay."""
    apps = {}

    def opened(name, module, prepare):
        def start():
            if name not in apps or not apps[name].alive:
                for app in apps.values():
                    app.stop()
                # Something that runs, waits, is off, and failed
                files = {"plain/preferences.json": {"enabled": False}, "second/preferences.json": "{", "inside/preferences.json": {"include": ['a"b']}} if name == "several" else {}
                apps[name] = run.app(name, files=files)
            window = apps[name].open_settings(module)
            prepare(window)
            window.front()
            return window
        return start

    def home(window):
        window.resize(1000, 800)
        until("the states", lambda: {"Running", "Off", f"Waiting for {TARGET}"} <= set(window.texts()) and any("saved options" in text for text in window.texts()))

    def section(window):
        window.find("Button", "Group B").press()
        until("the section", lambda: window.find("Edit", "Text B").exists)

    def advanced(window):
        window.find("ListItem", "Advanced").select()
        until("Advanced", lambda: window.find("ComboBox", "Debug logging").exists)

    def hints(window):
        window.find("Edit", "Color").set("UNSAVED")
        window.find("Edit", "Rgb").set("red")
        window.shows("Enter a color as #RRGGBB")
        equals("the status", lambda: window.find("Text", id="Status").name, "Unsaved changes")

    def yaml(window):
        window.find("Edit", "Color").set("UNSAVED")
        until("the draft as text", lambda: "UNSAVED" in as_text(window).value)

    def reset(window):
        window.find("Edit", "Color").set("UNSAVED")
        window.find("Button", id="Restore").press()
        window.expect_dialog("Reset all settings to defaults?")

    def question(window):
        window.find("Edit", "Color").set("UNSAVED")
        equals("the status", lambda: window.find("Text", id="Status").name, "Unsaved changes")
        window.close()
        window.expect_dialog("Unsaved settings")

    def kept(window):
        assert window.find("Edit", "Color").value == "UNSAVED" and window.find("Edit", "Rgb").value == "red", "The draft is gone"
        close_anyway(window)
    nothing = lambda window: None
    follow_the_theme(run, [("Home", opened("several", None, home), close_anyway), ("links to sections", opened("several", "paged", nothing), close_anyway),
                           ("a section", opened("several", "paged", section), close_anyway), ("a page with an error", opened("several", "second", nothing), close_anyway),
                           ("Advanced", opened("several", "inside", advanced), close_anyway), ("a page with hints", opened("editors", None, hints), kept),
                           ("settings as text", opened("editors", None, yaml), close_anyway), ("the question before a reset", opened("editors", None, reset), close_anyway),
                           ("a question", opened("editors", None, question), close_anyway)], "SettingsScroll")


@scenario("several")
def focus_after_a_theme_change(run):
    """On a section's page, the focus stays on the way back instead of moving to a text box. Real keyboard."""
    window = run.app("several").open_settings("paged")
    link, back = window.find("Button", "Group B"), window.find("Button", "Paged", inside=window.find(id="Crumbs"))
    window.front()
    link.focus()
    until("the focus on the link", lambda: link.focused)
    window.keys("enter")
    until("the focus on the way back", lambda: back.focused)
    for theme, light in ((LIGHT, True), (DARK, False)) * 4:
        run.change_windows(**theme)
        settled(window.handle, light)
        until("the focus on the way back", lambda: back.focused)


@scenario(limit=240)
def light_and_dark_in_the_bundler(run):
    """The same for the Bundler, with its tray menu, icon picker, and dialogs."""
    folder = run.folder / "themed"
    folder.mkdir()
    sources = [mod(folder, id, id.title(), groups("A", "B")) for id in ("alpha", "beta", "gamma")]
    modules = [{"source": str(source)} for source in sources] + [{"id": "gone", "source": str(folder / "gone.wh.cpp")}]
    modules[1]["icon"] = str(folder / "gone.svg")
    run.saved_projects("Themed", modules=modules, tray=MENU, administrator=True)

    def opened(page, prepare=lambda bundler: None):
        def start():
            bundler = run.bundler()
            until("the compiler to be checked", lambda: bundler.find("Text", id="Status").name.endswith(" is missing"), 20)
            if page != "App":
                bundler.go(page)
            prepare(bundler)
            bundler.window.front()
            return bundler.window
        return start

    def close(window):
        for bundler in run.started:
            bundler.stop()
        run.started.clear()

    def menu(bundler):
        bundler.find("ListItem", "Quit", inside=bundler.find("List", "Menu preview")).select()

    def picker(bundler):
        bundler.find("Button", "Choose module icon").press()
        until("the icon picker", lambda: bundler.find("Edit", "Search icons").exists)

    def delete(bundler):
        bundler.find("Button", starts="Project: ").expand()
        bundler.window.menu("Delete…")
        bundler.window.expect_dialog("Delete Themed?")

    def clock(window):
        """It can show another minute."""
        shown = window.find("Text", id="Clock", mouse_only=True)
        return [shown.area] if shown.exists else []
    follow_the_theme(run, [("App", opened("App"), close), ("Tray icon", opened("Tray icon", menu), close), ("a module", opened("Alpha"), close),
                           ("a module without its icon", opened("Beta"), close), ("a missing module", opened("gone.wh"), close),
                           ("the icon picker", opened("Alpha", picker), close), ("a question", opened("App", delete), close)], "PageScroll", clock)


@scenario()
def taskbar_with_colors_of_its_own(run):
    """The picture of the taskbar follows the taskbar's light or dark setting, also if only that changes, and the menu above it follows the one for apps."""
    bundler = run.bundler(run.project("Taskbar", modules=[{"source": str(mod(run.folder, "alpha", "Alpha"))}], tray=MENU))
    window = bundler.window
    bundler.go("Tray icon")
    icons, menu = window.find("List", "Tray icons"), window.find("List", "Menu preview")

    def behind(control):
        colors = collections.Counter(itertools.chain(*Picture(window.handle).part(control.area)))
        return luminance(colors.most_common(1)[0][0]) > 0.4
    for apps, taskbar in ((0, 0), (0, 1), (1, 1), (1, 0), (0, 0)):
        run.change_windows(apps_light=apps, taskbar_light=taskbar)
        equals(f"light colors of the taskbar and the menu with {taskbar} and {apps}", lambda: (behind(icons), behind(menu)), (bool(taskbar), bool(apps)))


@scenario("symbols")
def theme_of_the_tray_menu_and_the_progress_window(run):
    """Both have the colors of the current theme, also if it changed while the app runs or while the window is open."""
    with symbol_server() as server:
        run.change_windows(**DARK)
        program = run.program(CMD, SYMBOL_TARGET)
        app = run.app("symbols", files=OFF | {"symbol-probe/settings.json": server.settings(True)})
        window = progress(app)
        for theme, light in ((DARK, False), (LIGHT, True), (DARK, False), (LIGHT, True)):
            run.change_windows(**theme)
            until("the percentage", lambda: any("%" in text for text in window.texts()), 10)
            readable(window, settled(window.handle, light), f"loading, {'light' if light else 'dark'}")
            popup, _ = app.open_menu()
            try:
                equals("a light tray menu", lambda: luminance(Picture(popup).background) > 0.4, light)
            finally:
                user32.PostMessageW(popup, 0x100, runtime.ESCAPE, 0)
            until("a closed tray menu", lambda: not runtime.windows(app.process.pid, "#32768"))
        server.finish()
        until("Restart", lambda: window.find("Button", f"Restart {PROBE}").exists, 15)
        for theme, light in ((LIGHT, True), (DARK, False)):
            run.change_windows(**theme)
            readable(window, settled(window.handle, light), f"failed, {'light' if light else 'dark'}")
        assert program.poll() is None and app.alive


def below_the_line(window, name, above):
    """How far the letters of a name in the sidebar go below those of another one that has no such letters, in pixels."""
    shown = Picture(window.handle)

    def last(name):
        text = window.find("Text", name, inside=window.find("ListItem", name)).area
        rows = shown.part((text[0], text[1], text[2], text[3] + 4))
        behind = collections.Counter(itertools.chain(*rows)).most_common(1)[0][0]
        return max(row for row, colors in enumerate(rows) if any(contrast(color, behind) > 2 for color in colors))
    return last(name) - last(above)


def ends_in_dots(window, item):
    """The name of an item in the sidebar is too long and ends in an ellipsis: at its right end, only the lower part of the line has something."""
    area = item.area
    columns = list(zip(*Picture(window.handle).part((area[0] + 38, area[1], area[2], area[3]))))
    behind = collections.Counter(columns[-1]).most_common(1)[0][0]
    marks = [[row / len(column) for row, color in enumerate(column) if contrast(color, behind) > 2] for column in columns]
    last = max(index for index, rows in enumerate(marks) if rows)
    assert min(row for rows in marks[last - 6:last + 1] for row in rows) > 0.6, f"The name of {item!r} is cut off without an ellipsis"


def fits_with_large_texts(window, scroller, lines):
    """All of the page can be reached, its texts have grown and aren't cut off, and the ones in buttons fit in them. `lines` is the height that a line had before."""
    page = window.find(id=scroller).area  # Before anything is scrolled, which changes it.
    everything_fits(window, scroller)
    texts_fit(window, scroller)
    for element in window.find("Text").matches():
        left, top, right, bottom = rectangle(element)
        at_the_edge = left >= page[0] - 1 and (top <= page[1] + 8 or bottom >= page[3] - 8) and top < page[3] and bottom > page[1]  # Partly scrolled away
        if element.CurrentName.strip() and right > left and not at_the_edge:
            assert bottom - top > lines * 1.4, f"{element.CurrentName!r} is only {bottom - top} high, at {(left, top, right, bottom)} on {page}"


@scenario("sizes", limit=200)
def large_texts_in_settings(run):
    """With a text size of 200%, everything in Settings can be reached and read, in the normal and the smallest size."""
    app = run.app("sizes")
    window = app.open_settings()
    line = window.find("Text", "Paged", inside=window.find("ListItem", "Paged")).area
    line, depth = line[3] - line[1], below_the_line(window, "Paged", "Home")
    window.close()
    until("a closed window", lambda: not window.open)
    run.change_windows(text_size=200)
    window = app.open_settings()
    ends_in_dots(window, window.find("ListItem", id="Quit"))
    assert below_the_line(window, "Paged", "Home") >= depth * 1.6, "The names in the sidebar are cut off at the bottom"
    for size in ((865, 600), SETTINGS):
        resize(window, *size)
        for page in ("Home", "Editors Mod", "Paged", "Pair"):
            go(window, page)
            fits_with_large_texts(window, "SettingsScroll", line)
            if page == "Paged":
                window.find("Button", "Group B").press()
                until("the section", lambda: window.find("Edit", "Text B").exists)
                fits_with_large_texts(window, "SettingsScroll", line)
            elif page != "Home":
                window.find("ListItem", "Advanced").select()
                until("Advanced", lambda: window.find("ComboBox", "Debug logging").exists)
                fits_with_large_texts(window, "SettingsScroll", line)
        go(window, "Editors Mod")
        window.find("Edit", "Color").set("UNSAVED")
        window.find("Button", id="Restore").press()
        dialog_fits(window, "Reset all settings to defaults?")
        search = edit_shortcut(window)
        left, _, right, _ = search.area
        modifiers = [window.find("CheckBox", name).area for name in ("Ctrl", "Alt", "Shift", "Win")]
        assert left <= modifiers[0][0] and modifiers[-1][2] <= right + 1 and all(a[2] <= b[0] for a, b in zip(modifiers, modifiers[1:])), (modifiers, search.area)
        as_text(window)
        fits_with_large_texts(window, "SettingsScroll", line)
        window.find("RadioButton", "Visual").select()


def dialog_fits(window, title):
    """The buttons of the open dialog are inside the window, beside each other, and as high as large texts need. Cancels it."""
    window.expect_dialog(title)
    dialog = window.find("Window", title)
    frame = outline(window)
    buttons = [window.find("Button", id=id, inside=dialog).area for id in ("PrimaryButton", "CloseButton")]
    for area in buttons:
        assert frame[0] < area[0] < area[2] < frame[2] and frame[1] < area[1] < area[3] < frame[3], (title, area, frame)
        assert area[3] - area[1] > 40, f"The buttons of {title} haven't grown with their texts: {area}"
    assert buttons[0][2] <= buttons[1][0]
    texts = [rectangle(element) for element in window.find("Text", inside=dialog).matches()]
    assert texts and all(frame[0] < area[0] < area[2] < frame[2] for area in texts if area[2] > area[0]), (title, texts, frame)
    window.answer(False)
    until("a closed dialog", lambda: window.dialog() is None)


@scenario("symbols", limit=200)
def large_texts_in_the_bundler_and_the_progress_window(run):
    """The same for the Bundler. The progress window grows with its contents."""
    def height(size):
        """Of the progress window while it loads and after a failure. Everything is inside it."""
        run.change_windows(text_size=size)
        found = []
        with symbol_server() as server:
            program = run.program(CMD, SYMBOL_TARGET)
            app = run.app("symbols", files=OFF | {"symbol-probe/settings.json": server.settings(True)})
            window = progress(app)
            for failed in (False, True):
                if failed:
                    server.finish()
                    until("Restart", lambda: window.find("Button", f"Restart {PROBE}").exists, 15)
                else:
                    until("the percentage", lambda: any("%" in text for text in window.texts()), 10)

                def inside():
                    frame, open_ = outline(window), window.find("Button", "Open settings").area
                    areas = [element.CurrentBoundingRectangle for kind in ("Text", "Button") for element in window.find(kind).matches()]
                    assert on_screen(window)
                    return all(frame[0] < area.left < area.right < frame[2] and frame[1] < area.top < area.bottom < frame[3] for area in areas if area.right > area.left) and open_[3] - open_[1] >= (30 if size == 100 else 44)
                until("everything inside the progress window", inside)
                found.append(size_of(window))
            assert program.poll() is None
            app.stop()
            program.kill()
        return found
    size_of = lambda window: size(window)[1]
    small, large = height(100), height(200)
    assert all(b > a * 1.4 for a, b in zip(small, large)), (small, large)

    run.change_windows(text_size=100)
    bundler = sized_bundler(run, "Large", tray=MENU)
    window = bundler.window
    line = window.find("Text", inside=window.find("Button", starts="Project: ")).area
    line, depth = line[3] - line[1], below_the_line(window, "App", "Gamma")
    bundler.stop()
    run.change_windows(text_size=200)
    bundler = run.bundler(bundler.file)
    window = bundler.window
    top, bottom = window.find("Text", inside=window.find("Button", starts="Project: ")).area[1::2]
    assert bottom - top > line * 1.4, "The name of the project is cut off at the top and bottom"
    assert below_the_line(window, "App", "Gamma") >= depth * 1.6, "The names in the sidebar are cut off at the bottom"
    for least in ((900, 620), BUNDLER):
        if least == BUNDLER:  # Choosing Pair hid its modules.
            bundler.stop()
            bundler = run.bundler(bundler.file)
            window = bundler.window
        resize(window, *least, BUNDLER)
        for page in ("App", "Tray icon", "Alpha", "Gamma", LONG, "Pair"):
            if not window.find(id="MenuItemsHost").exists:
                window.find("Button", id="TogglePaneButton").press()
            bundler.go(page)
            if least == BUNDLER and page == "Pair":
                window.find("Button", id="TogglePaneButton").press()
            if least == BUNDLER:
                until("a hidden sidebar", lambda: not window.find(id="MenuItemsHost").exists)
            fits_with_large_texts(window, "PageScroll", line)


def letters(window, area):
    """How wide the letters in a place on the screen are together."""
    shown = Picture(window.handle)
    columns = list(zip(*shown.part(area)))
    behind = collections.Counter(itertools.chain(*columns)).most_common(1)[0][0]
    marked = [index for index, column in enumerate(columns) if any(contrast(color, behind) > 2 for color in column)]
    assert marked, f"There is no text at {area}"
    return (marked[-1] - marked[0] + 1) / shown.scale


def still(read):
    """What this returns once it no longer changes, such as a place while the page scrolls."""
    values = [read()]

    def same():
        time.sleep(0.15)
        values.append(read())
        return values[-1] == values[-2]
    until("a page that stands still", same)
    return values[-1]


CHOICE_SIZES = (900, 620), (930, 620), (1000, 620), (1300, 700), BUNDLER  # The picture beside the options leaves them the least room in between.


@scenario(limit=200)
def choices_with_large_texts(run):
    """The choices on the Tray icon page are as wide as before with normal texts. With a text size of 200%, they grow with their texts, but not beyond the page."""
    folder = run.folder / "choices"
    folder.mkdir()
    file = run.project("Choices", modules=[{"source": str(mod(folder, "alpha", "Alpha", groups("A")))}, {"source": str(mod(folder, "long", LONG, groups("B")))}], tray=MENU)
    clicks = {"Left click": "Open Settings", "Right click": "Show tray menu"}
    found = {}
    for text_size in (100, 200):
        run.change_windows(text_size=text_size)
        bundler = run.bundler(file)
        window = bundler.window
        page = window.find(id="PageScroll")
        for least in CHOICE_SIZES:
            resize(window, *least, BUNDLER)
            if not window.find(id="MenuItemsHost").exists:
                window.find("Button", id="TogglePaneButton").press()
            bundler.go("Tray icon")

            widths = {}
            for name, text in clicks.items():
                choice = window.find("ComboBox", name, inside=page).scroll_to()
                left, top, right, bottom = still(lambda: choice.area)
                widths[name] = right - left
                widths[text] = letters(window, (left + 6, top + 6, right - 34, bottom - 6))  # Without the arrow
                title = window.find("Text", name, inside=page).area
                assert title[2] <= left + 5 and title[2] - title[0] >= 30, f"{name!r} at {title} has no room beside {(left, top, right, bottom)} at {least}"
            whole = window.find("Text", "Open Settings", inside=window.find("List", "Add to menu")).scroll_to()
            widths["whole"] = letters(window, still(lambda: whole.area))
            found[text_size, least] = widths
            everything_fits(window, "PageScroll")

            # A long name of a module ends where the page does.
            window.find("ListItem", "Enable / Disable module", inside=window.find("List", "Add to menu")).click()
            window.find("ComboBox", "Module", inside=page).choose(LONG)
            until("the module in the project", lambda: any(item.get("module") == "long" for item in bundler.project()["tray"]["items"]))
            everything_fits(window, "PageScroll")
            module = window.find("ComboBox", "Module", inside=page)
            until("the closed list", lambda: not module.expanded)
            left, _, right, _ = still(lambda: module.area)
            widths["Module"] = right - left
            window.find("Button", "Remove", inside=page).press()
        bundler.stop()
    for least in CHOICE_SIZES:
        small, large = found[100, least], found[200, least]
        assert abs(large["Left click"] - large["Right click"]) <= 8, f"The choices have different widths at {least}: {large}"
        assert all(small[name] in (190, 198) for name in (*clicks, "Module")), small  # Windows counts 4 pixels on each side at times.
        growth = large["whole"] / small["whole"]
        assert growth > 1.5, (small, large)
        for text in clicks.values():
            assert large[text] >= small[text] * growth * 0.97, f"{text!r} is cut off at {least}: {large[text]} wide instead of {small[text] * growth:.0f}"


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
    says_and_ends(run, runtime.pipeline.app_folder(bundle) / "ui" / f"{title}.exe", "Open this app from the executable beside the app folder.")


@scenario()
def bundler_without_its_folder(run):
    """Windstrap.exe alone, without the app folder beside it, says what is missing."""
    folder = run.folder / "alone"
    folder.mkdir()
    says_and_ends(run, shutil.copy(run.kit / "Windstrap.exe", folder), "Keep the app folder beside this executable.")
    assert [file.name for file in folder.iterdir()] == ["Windstrap.exe"]
