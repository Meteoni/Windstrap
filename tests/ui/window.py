"""Scenarios for window sizes, themes, and keyboard and mouse input."""

from .apps import groups, mod
from .driver import KINDS, UIA, C, equals, picture, runtime, stays, uia, until, user32, W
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
