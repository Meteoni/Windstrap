"""The Settings window, the tray menu, and the host for the random walks of walk.py."""

import copy
import os
import re

from .apps import TARGET
from .driver import C, Window, contextlib, kernel32, pathlib, process_of, runtime, subprocess, until, user32
from .walk import Actions, Broken, Page, in_sidebar, left_over, place, put_away, settle

name = "settings"
apps = ("walk",)
actions = Actions()
add = actions.add

ENTRIES = {"Plain": ["plain"], "Paged": ["paged"], "Inside": ["inside"], "Pair": ["first", "second"], "Editors Mod": ["editors"]}
TITLES = {"plain": "Plain", "paged": "Paged", "inside": "Inside", "first": "First", "second": "Second", "editors": "Editors Mod"}
ENTRY = {module: entry for entry, modules in ENTRIES.items() for module in modules}
LISTS = {"Many": ["#112233", "#445566"], "Words": ["one", "two", "three"], "Numbers": [1, 2, 3], "Fonts": ["Arial", "Consolas"]}
DEFAULTS = {
    "plain": {},
    "paged": {f"{group}.{kind}{group}": value for group in "ABC" for kind, value in (("Text", "first"), ("Switch", 0))},
    "inside": {"Text": "here"},
    "first": {"D.TextD": "first", "D.SwitchD": 0},
    "second": {"Word": "two", "Key": "ctrl+alt+75"},
    "editors": {"Color": "red", "Size": 12, "Ratio": "0.5", "Slide": 5, "On": 1, "Extra": "more", "Mode": "calm", "Key": "ctrl+alt+75", "Rgb": "#4090E0",
                "Argb": "#FF4090E0", "File": "", "Folder": "C:\\Windows", "Face": "Arial"} | LISTS}
TEXT = ["blue", "two words", "ä: #1"]
VALUES = {  # What a walk chooses for a setting. Every text setting that isn't here gets a TEXT.
    "Size": [1, 40, 12], "Ratio": ["0.75", "2", "0.5"], "Slide": [0, 60, 5], "On": [0, 1], "Mode": ["calm", "fast"], "Key": ["120", "119", ""],
    "Rgb": ["#102030", "#4090E0", ""], "Argb": ["#80102030", "#FF4090E0"], "File": ["C:\\Windows\\a.txt", ""], "Folder": ["C:\\Windows\\Temp", "C:\\Windows"],
    "Face": ["Georgia", "Verdana"]}
SHORTCUTS = {"ctrl+alt+75": "Ctrl+Alt+K", "120": "F9", "119": "F8"}
ITEMS = {"Many": ["#102030", "#AABBCC"], "Words": ["four", "five"], "Numbers": [40, 50]}
MODES = {"calm": "Calm mode", "fast": "Fast mode"}
YAML = {  # What a walk types as text: the text, and the settings in it, or what the error must say.
    "editors": [("# typed\nColor: blue\nSize: 3\n", {"Color": "blue", "Size": 3}), ("# typed\nOn: true\nExtra: typed\nWords: [a, b]\nSlide: 7\n", {"On": 1, "Extra": "typed", "Words": ["a", "b"], "Slide": 7}),
                ("Size: 1.5", "Size expects an integer"), ("Slide: 101", "Slide expects an integer between 0 and 100"), ("Rgb: 4090E0", "Rgb expects a color as #RRGGBB")],
    "paged": [("# typed\nA:\n  TextA: typed\nB:\n  SwitchB: true\n", {"A.TextA": "typed", "B.SwitchB": 1}), ("A:\n  TextA: [1]\n", "TextA")],
    "inside": [("# typed\nText: typed\n", {"Text": "typed"}), ("Text: [", "YAML line ")]}
JSON = {
    "editors": [('{"Color": "json", "Words[0]": "x"}', {"Color": "json", "Words": ["x"]}), ("{", "Invalid JSON data"), ('{"Size": "x"}', "Size")],
    "paged": [('{"A.TextA": "json", "C.SwitchC": 1}', {"A.TextA": "json", "C.SwitchC": 1}), ("[", "Invalid JSON data")],
    "inside": [('{"Text": "json"}', {"Text": "json"}), ("no", "Invalid JSON data")],
    "second": [('{"Word": "json"}', {"Word": "json"}), ("{}}", "Invalid JSON data")]}
LOGGING = {"off": "None", "mod": "Mod logs", "detailed": "Detailed debug logs"}
SAVED = re.compile(r"(^|: )(Settings saved\.( The module is off\.)?|Saved\.)$")


def snapshot(values):
    """As the app compares them: without what isn't set, and without empty items at the end of a list."""
    found = {}
    for key, value in values.items():
        if isinstance(value, list):
            value = value[:max((index + 1 for index, item in enumerate(value) if item is not None), default=0)] or None
        if value is not None:
            found[key] = value
    return found


def flat(values):
    """As they are saved. What isn't set is the same as 0 or nothing."""
    found = {}
    for key, value in snapshot(values).items():
        found |= {f"{key}[{index}]": item for index, item in enumerate(value)} if isinstance(value, list) else {key: value}
    return {key: value for key, value in found.items() if value not in (None, "", 0)}


def title(key):
    """What a setting is called: Text A for A.TextA."""
    return re.sub(r"^(Text|Switch)([A-D])$", r"\1 \2", key.split(".")[-1])


class Model:
    def __init__(self):
        self.alive = self.open = False
        self.saved, self.draft = copy.deepcopy(DEFAULTS), {}
        self.saved_yaml = dict.fromkeys(DEFAULTS, "")
        self.on = dict.fromkeys(DEFAULTS, True)
        self.logging, self.exclude = dict.fromkeys(DEFAULTS, "off"), []
        self.dead = set()  # Modules whose process the walk ended.
        self.target = False
        self.list = None  # The list that is open on the page of Editors Mod. Settings remembers it.
        self.size = "wide"
        self.closed()

    def closed(self):
        """Settings starts with what is saved."""
        self.open = False
        self.yaml = dict(self.saved_yaml)
        for module in DEFAULTS:  # Empty items at the end of a list aren't saved.
            self.replace(module, copy.deepcopy(snapshot(self.saved[module])))
        self.typed = {}  # Text that isn't in the draft yet, by kind and module
        self.notices = {}  # Errors that a page can still show
        self.minimized = False
        self.go("Home")

    def go(self, page):
        self.page, self.section, self.query, self.advanced = page, None, "", False
        self.kept = {}  # JSON that was saved and is still in its box. Typing it again changes nothing.
        self.textual = any(("yaml", module) in self.typed for module in self.modules)

    @property
    def modules(self):
        return ENTRIES.get(self.page, [])

    @property
    def usable(self):
        return self.open and not self.minimized

    @property
    def form(self):
        return self.usable and self.page != "Home" and not self.advanced and not self.textual

    def changed(self, module):
        return snapshot(self.draft[module]) != snapshot(self.saved[module]) or self.yaml[module] != self.saved_yaml[module]

    def can_apply(self, module):
        return self.changed(module) or ("yaml", module) in self.typed

    @property
    def unsaved(self):
        return bool(self.typed) or any(map(self.changed, DEFAULTS))

    def fields(self):
        """The settings with an editor on the page, as (module, key)."""
        if not self.form:
            return []
        found = [(module, key) for module in self.modules for key in DEFAULTS[module] if key not in LISTS]
        if self.page == "Paged":
            found = [(module, key) for module, key in found if (key[0] == self.section if self.section else self.query and self.query in title(key).lower())]
        return [(module, key) for module, key in found if key != "Extra" or self.extra]

    @property
    def extra(self):
        """Extra depends on On. While that isn't set, its default counts."""
        return self.draft["editors"]["On"] != 0

    def edit(self, module, key, value):
        if value != self.draft[module][key]:
            self.draft[module][key], self.yaml[module] = value, ""
            self.notices.pop(module, None)

    def edit_list(self, change, clears=True):
        change(self.draft["editors"][self.list])
        if clears:
            self.yaml["editors"] = ""
            self.notices.pop("editors", None)

    def items(self):
        return (self.draft["editors"][self.list] or []) if self.list and self.form and self.page == "Editors Mod" else []

    def replace(self, module, values):
        self.draft[module] = {key: copy.deepcopy(values.get(key)) for key in DEFAULTS[module]}

    def read_texts(self):
        """Put the typed text in the draft. Returns the error, or None."""
        for module in self.modules:
            if (text := self.typed.get(("yaml", module))) is None:
                continue
            wanted = dict(YAML[module])[text]
            if isinstance(wanted, str):
                self.notices[module] = wanted
                return wanted
            self.replace(module, wanted)
            self.yaml[module] = text
            del self.typed["yaml", module]
            self.notices.pop(module, None)

    def save(self, module):
        self.saved[module], self.saved_yaml[module] = copy.deepcopy(self.draft[module]), self.yaml[module]
        self.notices.pop(module, None)

    def switch(self, modules, on):
        for module in modules:
            if self.on[module] != on:
                self.on[module] = on
                self.dead.discard(module)

    def status(self, entry):
        """What the app does with an entry."""
        modules = ENTRIES[entry]
        on = sum(self.on[module] for module in modules)
        if not on:
            return "Off"
        if self.dead & set(modules):
            return "The module exited (1)"
        if on < len(modules):
            return f"{on} of {len(modules)} modules on"
        return (f"Running in {TARGET}" if self.target else f"Waiting for {TARGET}") if entry == "Inside" else "Running"


class Driver:
    def __init__(self, run, pulse):
        self.run, self.pulse = run, pulse
        self.app = self.window = self.program = None
        self.error = None  # What the last action must have shown

    def find(self, *what, **how):
        return self.window.find(*what, **how)

    def start(self, first):
        self.app = self.run.app("walk", "-tray-only", clean=first)
        self.pulse.windows[:] = [("the app", self.app.host)]

    def opened(self):
        handle = until("the Settings window", self.app.settings_window, 15)[0]
        self.window = Window(process_of(handle), handle)
        until("the page in Settings", lambda: self.find("Text", id="Status").exists or self.find("Button", "Open Plain").exists, 15)
        self.pulse.windows[:] = [("the app", self.app.host), ("Settings", self.window.handle)]

    def dialog(self, wanted, expected):
        """Wait for the question that must come, or make sure that there is none."""
        try:
            until(f"the dialog {wanted!r}", lambda: self.window.dialog() == wanted)
        except AssertionError as error:
            raise Broken(3 if expected else 2, str(error)) from None

    def closes(self, model, unsaved, keep, asked, gone):
        """After something that closes Settings: the question comes exactly when something is unsaved, or always if `asked`."""
        if unsaved or asked:
            self.dialog(asked or "Unsaved settings", unsaved)
            self.window.answer(not keep)
            if keep:
                until("no dialog", lambda: not self.window.dialog())
                return
        try:
            until("the end of Settings", gone, 10)
        except AssertionError as error:
            raise Broken(5, f"{error}. The open dialog: {self.window.dialog()}") from None

    def check_alive(self, model):
        """Raises if the app or Settings is gone although it shouldn't be."""
        if model.alive and self.app and not self.app.alive:
            raise Broken(1, f"the app has ended with {self.app.process.returncode:#x}")
        if model.open and self.window and not self.window.open:
            raise Broken(1, "the Settings window is gone")

    def done(self):
        if self.program:
            self.program.kill()

    def wrong(self, model):
        """What doesn't fit the model, as (rule, what)."""
        found, app = [], self.app
        if not model.alive:
            return [(5, f"{left} still run")] if (left := left_over(self.run, TARGET)) else []
        self.check_alive(model)

        def same(rule, what, seen, wanted):
            if seen != wanted:
                found.append((rule, f"{what} is {seen!r} instead of {wanted!r}"))
        for module in DEFAULTS:
            if (saved := app.saved(module)) is not None:
                same(2, f"what is saved for {module}", flat(saved), flat(model.saved[module]))
            else:
                same(2, f"what is saved for {module}", None, None if flat(model.saved[module]) == flat(DEFAULTS[module]) else "something")
            same(2, f"the state of {module}", app.state(module), "running" if model.on[module] and module not in model.dead else "stopped")
            options = app.options(module)
            same(2, f"whether {module} is saved as on", options.get("enabled", True), model.on[module])
            same(2, f"the saved logging of {module}", options.get("logging", "off"), model.logging[module])
        same(2, "the saved exclusion list", app.options("inside").get("exclude", []), model.exclude)
        if not model.open:
            same(2, "the open Settings windows", len(app.settings_window()), 0)
        elif not model.minimized:
            self.page(model, same)
        return found

    def page(self, model, same):
        page = Page(self.window)
        same(2, "the open dialog", page.dialog(), None)
        toggle = lambda name: page.value("Button", name)
        on = {entry: any(model.on[module] for module in modules) for entry, modules in ENTRIES.items()}
        texts = page.texts
        if model.page == "Home":
            same(1, "the title", (page.line("Text", id="ModuleTitle") or [None] * 3)[2], "Walk")
            lines = [line for line in page.lines if line[1] == "Text"]
            cards = [line[2] for line in lines[lines.index(page.line("Text", id="ModuleTitle")) + 1:]]
            for entry in ENTRIES:
                same(2, f"the switch of {entry}", toggle(f"Turn on {entry}"), on[entry])
                shown = cards[cards.index(entry) + 1]
                if not (set(ENTRIES[entry]) & set(model.notices)):
                    same(2, f"the state of {entry}", shown.split(": ")[-1], model.status(entry))
            return
        if model.section:
            same(1, "the way back", page.has(id="Crumbs"), True)
        else:
            same(1, "the title", (page.line("Text", id="ModuleTitle") or [None] * 3)[2], model.page)
            same(2, "the switch", page.value("Button", id="EntryEnabled"), on[model.page])
        status = (page.line("Text", id="Status") or [None] * 3)[2] or ""
        unsaved = any(map(model.can_apply, model.modules))
        wanted = "Unsaved changes" if unsaved else model.status(model.page)
        notices = [model.notices[key] for key in (*model.modules, "page") if key in model.notices]
        if not SAVED.search(status) and not any(notice in status for notice in notices) and not (model.page == "Pair" and status.endswith(wanted)):
            same(2, "the status", status, wanted)
        button = page.line("Button", id="Apply")
        same(3 if unsaved else 2, "whether Apply can be used", bool(button and button[4]), unsaved)

        if model.advanced:
            for module in model.modules if len(model.modules) > 1 else []:
                same(2, f"the switch of {module}", toggle(f"Turn on {TITLES[module]}"), model.on[module])
            for module in model.modules:
                if text := model.typed.get(("json", module)):
                    same(3, f"the typed JSON of {module}", page.value("Edit", f"Settings of {TITLES[module]} as JSON"), text)
            if model.page == "Inside":
                same(3, "the exclusion list", page.value("Edit", EXCLUDE), model.typed.get(("exclude", "inside"), "\n".join(model.exclude)))
            return
        if model.textual:
            for module in model.modules:
                if text := model.typed.get(("yaml", module)) or model.yaml[module]:
                    same(3, f"the text of {module}", page.value("Edit", f"Settings of {TITLES[module]} as YAML"), text)
                else:
                    page.value("Edit", f"Settings of {TITLES[module]} as YAML")
            return
        if model.page == "Plain":
            same(1, "the text for a module without settings", "This module has no settings." in texts, True)
        for module, key in model.fields():
            wanted, called = model.draft[module][key], title(key)
            if key == "Key":
                seen, wanted = next(iter(page.names("Button", "Key: ")), None), "Key: " + SHORTCUTS.get(wanted, "Click to set a shortcut")
            elif key == "Mode":
                continue
            elif isinstance(DEFAULTS[module][key], int) and key not in ("Size", "Slide"):
                seen, wanted = toggle(called), bool(wanted)
            elif key in ("Size", "Slide", "Ratio"):
                seen, wanted = page.value("Spinner", called), "" if wanted is None else str(wanted)
            else:
                seen, wanted = page.value("Edit", called), wanted or ""
            same(3 if model.draft[module] != model.saved[module] else 2, f"the setting {called}", seen, wanted)
        if model.page == "Editors Mod":
            same(2, "whether Extra is shown", page.has("Edit", "Extra"), model.extra)
            if model.list:
                kind = "Spinner" if model.list == "Numbers" else "Edit"
                items = [page.value(kind, name) for name in page.names(kind, "Item ")]
                same(3, f"the list {model.list}", items, ["" if item is None else str(item) for item in model.items()])
        if model.page == "Paged" and not model.section and not model.query:
            changed = lambda group: any(model.draft["paged"][key] != model.saved["paged"][key] for key in DEFAULTS["paged"] if key[0] == group)
            same(2, "the links", page.names("Button", "Group "), [f"Group {group}{', unsaved changes' if changed(group) else ''}" for group in "ABC"])
        if model.query and not model.fields():
            same(2, "whether a search says that it found nothing", "No settings found." in texts, True)
        if model.page in ("Inside", "Editors Mod", "Pair") or model.section:
            fields = model.fields() + ([("editors", name) for name in LISTS] if model.page == "Editors Mod" else [])
            differs = lambda module, key: (model.draft[module][key] or 0) != (DEFAULTS[module][key] or 0)
            wanted = {title(key) for module, key in fields if differs(module, key) and None not in (model.draft[module][key] or [0] if key in LISTS else [0])}
            seen = {re.sub(r"^Reset (.+?) to default.*", r"\1", name) for name in page.names("Hyperlink", "Reset ")} & {title(key) for _, key in fields}
            exact = {title(key) for module, key in fields if key not in LISTS or None not in (model.draft[module][key] or [])}
            same(2, "the settings that can be reset", sorted(seen & exact), sorted(wanted & exact))

    def shows_error(self, text, names=""):
        """An error must come, and say this."""
        status = lambda: self.find("Text", id="Status").name
        try:
            until(f"an error that says {text!r}", lambda: text in status() and names in status() and not SAVED.search(status()) and status() != "Unsaved changes", 3)
        except AssertionError as error:
            raise Broken(4, f"{error}. The status: {status()!r}") from None


EXCLUDE = "Custom process exclusion list"


# Starting, opening, closing, and quitting

@add("start", 5, lambda model: [] if model.alive else ["start"], lambda model, _: model.__dict__.update(alive=True))
def start(ui, model, _):
    ui.start(ui.app is None)


def open_page(model, choice):
    way, page = choice
    if not model.open:
        model.closed()
        model.open = True
    model.minimized = False
    if way == "host":
        model.go(page)


@add("open Settings", 5, lambda model: [["host", entry] for entry in ENTRIES] + [["tray", None], ["second start", None]] if model.alive and (not model.open or model.minimized) else
     [["host", "Paged"], ["host", "Editors Mod"], ["tray", None]] if model.open else [], open_page)
def open_settings(ui, model, choice):
    way, page = choice
    if way == "host":
        ui.app.request_settings(ENTRIES[page][-1])
    elif way == "tray":
        ui.app.tray_menu("Settings")
    else:
        assert subprocess.run([ui.app.process.args[0]], timeout=15).returncode == 0
    if not model.open:
        ui.opened()
    elif model.minimized:
        until("a restored window", lambda: not user32.IsIconic(C.c_void_p(ui.window.handle)))


def close_change(model, choice):
    if not model.unsaved or choice == "discard":
        model.closed()
    else:
        model.minimized = False


@add("close Settings", 2, lambda model: ["keep", "keep", "discard"] if model.open else [], close_change)
def close(ui, model, choice):
    ui.pulse.windows[1:] = [] if choice == "discard" or not model.unsaved else ui.pulse.windows[1:]
    ui.window.close()
    ui.closes(model, model.unsaved, choice == "keep", None, lambda: not ui.window.open)


def quits(model, choice):
    return choice[1] == "quit" or (choice[0] != "sidebar" and not (model.open and model.unsaved))


def quit_change(model, choice):
    if quits(model, choice):
        model.closed()
        model.alive, model.dead = False, set()
    elif choice[0] != "sidebar":
        model.minimized = False


@add("quit", 1, lambda model: [[way, answer] for way in (["sidebar"] if model.usable else []) + ["tray", "host"] for answer in ("cancel", "quit")] if model.alive else [], quit_change)
def quit_app(ui, model, choice):
    way, answer = choice
    unsaved = model.open and model.unsaved
    if quits(model, choice):
        ui.pulse.windows.clear()
    if way == "sidebar":
        in_sidebar(ui.window, lambda _: ui.find("ListItem", id="Quit").select())
    elif way == "tray":
        ui.app.tray_menu("Quit")
    else:
        ui.app.ask(runtime.QUIT)
    gone = lambda: not ui.app.alive and not (ui.window and ui.window.open)
    if way == "sidebar" or unsaved:
        ui.closes(model, unsaved, answer == "cancel", "Quit Walk?", gone)
    else:
        until("the end of the app", gone, 10)


# Pages

@add("go to", 10, lambda model: [page for page in ("Home", *ENTRIES) if page != model.page] if model.usable else [], lambda model, page: model.go(page))
def go(ui, model, page):
    if model.page == "Home" and page != "Home" and model.size != "small":
        ui.find("Button", f"Open {page}").press()
    else:
        in_sidebar(ui.window, lambda pages: ui.find("ListItem", page, inside=pages).select())


@add("open a section", 8, lambda model: list("ABC") if model.form and model.page == "Paged" and not model.section and not model.query else [],
     lambda model, group: setattr(model, "section", group))
def section(ui, model, group):
    ui.find("Button", starts=f"Group {group}").press()


@add("go back", 3, lambda model: ["back"] if model.usable and model.section else [], lambda model, _: setattr(model, "section", None))
def back(ui, model, _):
    ui.find("Button", "Paged", inside=ui.find(id="Crumbs")).press()


@add("search", 3, lambda model: [text for text in ("text b", "switch", "nothing", "") if text != model.query] if model.form and model.page == "Paged" and not model.section else [],
     lambda model, text: setattr(model, "query", text))
def search(ui, model, text):
    ui.find("Edit", "Find a setting").set(text)


def view_change(model, advanced):
    model.query = ""
    model.notices.pop("page", None)
    if advanced:
        model.read_texts()
    model.advanced, model.kept = advanced, {}


@add("view", 5, lambda model: [not model.advanced] if model.usable and model.page != "Home" and not model.section else [], view_change)
def view(ui, model, advanced):
    ui.find("ListItem", "Advanced" if advanced else "Settings").select()
    after = copy.deepcopy(model)
    if advanced and (error := after.read_texts()) is not None:
        ui.shows_error(error)


def mode_change(model, textual):
    model.query = ""
    model.notices.pop("page", None)
    if textual or model.read_texts() is None:
        model.textual = textual


@add("show as", 4, lambda model: [not model.textual] if model.usable and model.page in ("Paged", "Inside", "Editors Mod", "Pair") and not model.advanced and not model.section else [], mode_change)
def show_as(ui, model, textual):
    ui.find("RadioButton", "Text" if textual else "Visual").select()
    after = copy.deepcopy(model)
    if not textual and (error := after.read_texts()) is not None:
        ui.shows_error(error)


# Editing

@add("set", 30, lambda model: [[module, key, value] for module, key in model.fields() for value in VALUES.get(key, [0, 1] if isinstance(DEFAULTS[module][key], int) else TEXT)
                               if (value or 0) != (model.draft[module][key] or 0)], lambda model, choice: model.edit(*choice))
def set_value(ui, model, choice):
    module, key, value = choice
    called, held = title(key), key in ("Rgb", "Argb", "File", "Folder")
    if key == "Mode":
        ui.find("ComboBox", "Mode").choose(MODES[value])
    elif key == "Key" and value:
        ui.find("Button", starts="Key: ").click()
        until("the recorder", lambda: ui.find("Button", "Key: Press a shortcut…").exists)
        ui.window.keys(SHORTCUTS[value].lower())
    elif key == "Key":
        ui.find("Button", "Clear").press()
    elif isinstance(DEFAULTS[module][key], int) and key not in ("Size", "Slide"):
        ui.find("Button", called).turn(bool(value))
    elif key in ("Size", "Slide", "Ratio"):
        ui.find("Edit", "Color").focus()  # The box only takes over what was typed in it before once it is left.
        ui.find("Spinner", called).set(float(value))
    elif key == "Face":
        ui.window.replace(ui.find("Edit", called), value)
        until("the typed font", lambda: ui.find("Edit", called).value == value)
        ui.find("Edit", "Color").focus()
    else:
        box = ui.find("Edit", called)
        if held:
            box.focus()
        box.set(value)
        if held:  # What isn't a color or path takes back all that was typed since the box was entered, so leave it as a user would.
            until(f"{value!r} in the box", lambda: box.value == value)
            ui.find("Edit", "Color").focus()


@add("type nonsense", 2, lambda model: [[name, text] for name, text in (("Rgb", "red"), ("Argb", "#12"), ("File", "a.txt")) if model.draft["editors"][name] != text]
     if model.form and model.page == "Editors Mod" else [], lambda model, _: None)
def nonsense(ui, model, choice):
    """A color or path that isn't one. The setting says so, and keeps its value once the box is left."""
    box = ui.find("Edit", choice[0])
    box.focus()
    box.set(choice[1])
    try:
        until("a hint", lambda: any(text.startswith(("Enter a color as #", "Enter an absolute path")) for text in ui.window.texts()), 3)
    except AssertionError as error:
        raise Broken(4, str(error)) from None
    ui.find("Edit", "Color").focus()


@add("type with the keyboard", 3, lambda model: [["Color", "typed"], ["Color", "red"], ["Size", 34]] if model.form and model.page == "Editors Mod" else [],
     lambda model, choice: model.edit("editors", *choice))
def type_text(ui, model, choice):
    key, value = choice
    ui.window.replace(ui.find("Edit", id="InputBox", inside=ui.find("Spinner", key)) if key == "Size" else ui.find("Edit", key), str(value))


@add("open a list", 4, lambda model: [[model.list, False]] if model.list and model.form and model.page == "Editors Mod" else
     [[name, True] for name in LISTS] if model.form and model.page == "Editors Mod" else [], lambda model, choice: setattr(model, "list", choice[0] if choice[1] else None))
def open_list(ui, model, choice):
    ui.find("Button", choice[0]).expand(choice[1])


def has_list(model):
    return bool(model.list and model.form and model.page == "Editors Mod")


def add_item(model, _):
    if model.draft["editors"][model.list] is None:
        model.draft["editors"][model.list] = []
    model.edit_list(lambda items: items.append(None), False)


@add("add an item", 5, lambda model: ["add"] if has_list(model) and len(model.items()) < 6 else [], add_item)
def add_an_item(ui, model, _):
    ui.find("Button", "Add item").press()


def clear_list(model, _):
    model.draft["editors"][model.list] = []
    model.yaml["editors"] = ""
    model.notices.pop("editors", None)


@add("clear the list", 1, lambda model: ["clear"] if has_list(model) else [], clear_list)
def clear_the_list(ui, model, _):
    ui.find("Button", "Clear list").press()


def item_change(model, choice):
    index, value = choice
    if model.items()[index] != value:
        model.edit_list(lambda items: items.__setitem__(index, value))


@add("set an item", 8, lambda model: [[index, value] for index in range(len(model.items())) for value in ITEMS.get(model.list, [])], item_change)
def set_item(ui, model, choice):
    index, value = choice
    if model.list == "Numbers":
        ui.find("Spinner", f"Item {index + 1}").set(value)
    else:
        box = ui.find("Edit", f"Item {index + 1}")
        box.focus()
        box.set(value)


def menu_change(model, choice):
    index, action = choice

    def change(items):
        if action == "Remove":
            del items[index]
        else:
            other = index + (1 if action == "Move down" else -1)
            items[index], items[other] = items[other], items[index]
    model.edit_list(change)


@add("item menu", 6, lambda model: [[index, action] for index in range(len(model.items())) for action in ("Move up", "Move down", "Remove")
                                    if action == "Remove" or 0 <= index + (1 if action == "Move down" else -1) < len(model.items())], menu_change)
def item_menu(ui, model, choice):
    ui.find("Button", f"Item {choice[0] + 1} actions").press()
    ui.window.menu(choice[1])


def resettable(model):
    fields = model.fields() + ([("editors", name) for name in LISTS] if model.form and model.page == "Editors Mod" else [])
    return [[module, key] for module, key in fields if (model.draft[module][key] or 0) != (DEFAULTS[module][key] or 0) and flat({key: model.draft[module][key]}) != flat({key: DEFAULTS[module][key]})]


def reset_change(model, choice):
    module, key = choice
    model.draft[module][key], model.yaml[module] = copy.deepcopy(DEFAULTS[module][key]), ""
    model.notices.pop(module, None)


@add("reset", 4, resettable, reset_change)
def reset(ui, model, choice):
    ui.find("Hyperlink", starts=f"Reset {title(choice[1])} to default").press()


def can_reset(model):
    return any(("yaml", module) in model.typed or (model.textual and model.yaml[module]) or flat(model.draft[module]) != flat(DEFAULTS[module]) for module in model.modules)


def reset_all_change(model, yes):
    for module in model.modules if yes else []:
        model.draft[module], model.yaml[module] = copy.deepcopy(DEFAULTS[module]), ""
        model.typed.pop(("yaml", module), None)
        model.notices.pop(module, None)


@add("reset all", 1, lambda model: [True, False] if model.usable and model.page != "Home" and not model.advanced and not model.section and can_reset(model) else [], reset_all_change)
def reset_all(ui, model, yes):
    ui.find("Button", "Reset all to defaults").press()
    ui.dialog("Reset all settings to defaults?", True)
    ui.window.answer(yes)


def reset_section_change(model, _):
    for key in DEFAULTS["paged"]:
        if key[0] == model.section:
            reset_change(model, ("paged", key))


@add("reset the section", 2, lambda model: ["reset"] if model.usable and model.section and any(model.draft["paged"][key] != DEFAULTS["paged"][key] and
     (model.draft["paged"][key] or DEFAULTS["paged"][key]) for key in DEFAULTS["paged"] if key[0] == model.section) else [], reset_section_change)
def reset_section(ui, model, _):
    ui.find("Button", "Reset section to defaults").press()


def yaml_change(model, choice):
    module, text = choice
    model.notices.pop(module, None)
    model.typed["yaml", module] = text
    if text == model.yaml[module]:
        del model.typed["yaml", module]


@add("type text", 12, lambda model: [[module, text] for module in model.modules for text, _ in YAML.get(module, []) if text != model.typed.get(("yaml", module), model.yaml[module])]
     if model.usable and model.textual and not model.advanced else [], yaml_change)
def type_yaml(ui, model, choice):
    ui.find("Edit", f"Settings of {TITLES[choice[0]]} as YAML").set(choice[1])


def apply_change(model, _):
    if model.read_texts() is None:
        for module in model.modules:
            if model.changed(module):
                model.save(module)
    else: # The mistake is shown in the text.
        model.advanced, model.textual = False, True


@add("apply", 14, lambda model: ["apply"] if model.usable and any(map(model.can_apply, model.modules)) else [], apply_change)
def apply(ui, model, _):
    after = copy.deepcopy(model)
    ui.find("Button", id="Apply").press()
    if (error := after.read_texts()) is not None:
        ui.shows_error(error)


def blocked_change(model, _):
    if model.read_texts() is None:
        model.notices[model.modules[0]] = "Could not save settings."


@add("apply while the file is in use", 2, lambda model: ["apply"] if model.usable and len(model.modules) == 1 and model.changed(model.modules[0]) and
     ("yaml", model.modules[0]) not in model.typed else [], blocked_change)
def blocked(ui, model, _):
    file = ui.app.data / model.modules[0] / "settings.json"
    with file.open("rb") if file.exists() else contextlib.nullcontext():
        ui.find("Button", id="Apply").press()
        ui.shows_error("Could not save settings. ")


# The Advanced page

def json_change(model, choice):
    model.typed["json", choice[0]] = choice[1]


def json_box(ui, module):
    return ui.find("Edit", f"Settings of {TITLES[module]} as JSON")


@add("type JSON", 5, lambda model: [[module, text] for module in model.modules for text, _ in JSON.get(module, []) if text not in (model.typed.get(("json", module)), model.kept.get(module))] if model.usable and model.advanced else [],
     json_change)
def type_json(ui, model, choice):
    json_box(ui, choice[0]).set(choice[1])


def save_json_change(model, module):
    wanted = dict(JSON[module])[model.typed["json", module]]
    model.notices.pop("page", None)
    if isinstance(wanted, str):
        model.notices["page"] = wanted
        return
    model.replace(module, wanted)
    model.yaml[module] = ""
    model.typed.pop(("yaml", module), None)
    model.kept[module] = model.typed.pop(("json", module))
    model.save(module)


def member(model, module):
    """Which of several buttons with the same name belongs to a module."""
    return model.modules.index(module) if len(model.modules) > 1 else 0


@add("save JSON", 6, lambda model: [module for module in model.modules if ("json", module) in model.typed] if model.usable and model.advanced else [], save_json_change)
def save_json(ui, model, module):
    ui.find("Button", "Save", nth=member(model, module)).press()
    wanted = dict(JSON[module])[model.typed["json", module]]
    if isinstance(wanted, str):
        ui.shows_error(wanted)


@add("load JSON", 2, lambda model: [module for module in model.modules if module in JSON] if model.usable and model.advanced else [], 
     lambda model, module: (model.typed.pop(("json", module), None), model.kept.pop(module, None)))
def load_json(ui, model, module):
    ui.find("Button", "Load", nth=member(model, module)).press()
    wanted = flat(model.draft[module])
    settle(lambda: [] if flat(runtime.json.loads(json_box(ui, module).value or "null") or {}) == wanted else [(2, f"the loaded JSON isn't {wanted}")])


@add("logging", 2, lambda model: [mode for mode in LOGGING if any(model.logging[module] != mode for module in model.modules)] if model.usable and model.advanced and model.page != "Inside" else [],
     lambda model, mode: (model.logging.update(dict.fromkeys(model.modules, mode)), model.notices.pop("page", None)))
def logging(ui, model, mode):
    ui.find("ComboBox", "Debug logging").choose(LOGGING[mode])


def exclude_change(model, text):
    model.typed["exclude", "inside"] = text
    if text == "\n".join(model.exclude):
        del model.typed["exclude", "inside"]


@add("type the exclusion list", 4, lambda model: ["windstrap-walk-a.exe\nwindstrap-walk-b.exe", "windstrap-walk-a.exe", ""] if model.usable and model.advanced and model.page == "Inside" else [], exclude_change)
def type_exclude(ui, model, text):
    ui.find("Edit", EXCLUDE).set(text)


def save_exclude_change(model, _):
    model.exclude = model.typed.pop(("exclude", "inside")).splitlines()
    model.notices.pop("page", None)


@add("save the exclusion list", 6, lambda model: ["save"] if model.usable and model.advanced and ("exclude", "inside") in model.typed and model.page == "Inside" else [], save_exclude_change)
def save_exclude(ui, model, _):
    ui.find("Button", f"Save {EXCLUDE}").press()


def restart_change(model, module):
    if model.on[module]:
        model.dead.discard(module)
    else:
        model.notices["page"] = "Turn the module on before restarting it."


@add("restart", 3, lambda model: [module for module in model.modules if module != "inside"] if model.usable and model.advanced else [], restart_change)
def restart(ui, model, module):
    pid = ui.app.pid(module)
    ui.find("Button", f"Restart {TITLES[module]}").press()
    if model.on[module]:
        until(f"a new process of {TITLES[module]}", lambda: ui.app.pid(module) not in (0, pid) and ui.app.state(module) == "running")
    else:
        ui.shows_error("Turn the module on before restarting it.")


# Switches

@add("switch on the page", 4, lambda model: [] if not model.usable or model.section else [model.page] if model.page != "Home" else list(ENTRIES),
     lambda model, entry: model.switch(ENTRIES[entry], not any(model.on[module] for module in ENTRIES[entry])))
def switch(ui, model, entry):
    on = not any(model.on[module] for module in ENTRIES[entry])
    (ui.find("Button", f"Turn on {entry}") if model.page == "Home" else ui.find("Button", id="EntryEnabled")).turn(on)


@add("switch of a member", 3, lambda model: ["first", "second"] if model.usable and model.advanced and model.page == "Pair" else [], lambda model, module: model.switch([module], not model.on[module]))
def switch_member(ui, model, module):
    ui.find("Button", f"Turn on {TITLES[module]}").turn(not model.on[module])


@add("switch in the tray menu", 3, lambda model: ["plain", "group:pair"] if model.alive else [],
     lambda model, target: model.switch(TRAY[target][1], not any(model.on[module] for module in TRAY[target][1])))
def switch_in_tray(ui, model, target):
    label, modules = TRAY[target]
    ui.app.tray_menu(f"{'Disable' if any(model.on[module] for module in modules) else 'Enable'} {label}")


TRAY = {"plain": ("Plain", ["plain"]), "group:pair": ("Pair", ["first", "second"])}


@add("restart in the tray menu", 2, lambda model: ["plain"] if model.alive and model.on["plain"] else [], lambda model, module: model.dead.discard(module))
def restart_in_tray(ui, model, module):
    pid = ui.app.pid(module)
    ui.app.tray_menu("Restart Plain")
    until("a new process of Plain", lambda: ui.app.pid(module) not in (0, pid) and ui.app.state(module) == "running")


@add("look at the tray menu", 1, lambda model: ["look"] if model.alive else [], lambda model, _: None)
def look_at_tray(ui, model, _):
    named = [f"{'Disable' if any(model.on[module] for module in modules) else 'Enable'} {label}" for label, modules in TRAY.values()]
    labels = ui.app.tray_menu()
    if labels != ["Settings", named[0], "Restart Plain", named[1], "", "Quit"]:
        raise Broken(2, f"the tray menu shows {labels}")


# From outside

@add("switch from outside", 2, lambda model: list(DEFAULTS) if model.alive else [], lambda model, module: model.switch([module], not model.on[module]))
def switch_outside(ui, model, module):
    ui.app.ask(runtime.DISABLE if model.on[module] else runtime.ENABLE, module)


@add("end a module's process", 1, lambda model: [module for module in ("plain", "editors") if model.alive and model.on[module] and module not in model.dead], lambda model, module: model.dead.add(module))
def end_module(ui, model, module):
    until("the module's process", lambda: module in ui.app.reported())
    process = C.c_void_p(kernel32.OpenProcess(1, False, ui.app.pid(module)))
    kernel32.TerminateProcess(process, 1)
    kernel32.CloseHandle(process)


@add("the other program", 3, lambda model: ["end" if model.target else "start"], lambda model, choice: setattr(model, "target", choice == "start"))
def other_program(ui, model, choice):
    if choice == "start":
        ui.program = ui.run.program(pathlib.Path(os.environ["SystemRoot"]) / "System32/cmd.exe", TARGET)
    else:
        ui.program.kill()
        ui.program.wait(5)


# The window

SIZES = {"wide": (1250, 800), "middle": (900, 650), "small": (620, 480)}


@add("resize", 2, lambda model: [size for size in SIZES if size != model.size] if model.usable else [], lambda model, size: setattr(model, "size", size))
def resize(ui, model, size):
    place(ui.window, SIZES[size])


@add("maximize", 1, lambda model: ["maximize"] if model.usable and model.size != "maximized" else [], lambda model, _: setattr(model, "size", "maximized"))
def maximize(ui, model, _):
    user32.ShowWindowAsync(C.c_void_p(ui.window.handle), 3)
    until("a maximized window", lambda: user32.IsZoomed(C.c_void_p(ui.window.handle)))


@add("minimize", 1, lambda model: ["minimize"] if model.usable else [], lambda model, _: setattr(model, "minimized", True))
def minimize(ui, model, _):
    put_away(ui.window)


@add("restore", 8, lambda model: ["restore"] if model.open and model.minimized else [], lambda model, _: setattr(model, "minimized", False))
def restore(ui, model, _):
    ui.window.restore()
