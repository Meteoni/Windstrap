"""The Bundler for the random walks of walk.py. Every project, mod, and output folder is in the test's own folder."""

import copy
import json
import pathlib
import re
import shutil
import stat
import tempfile

from .apps import FIXTURES, MENU, groups, mod
from .driver import C, pipeline, until, user32
from .walk import Actions, Broken, Page, in_sidebar, left_over, place, put_away

name = "bundler"
apps = ()
actions = Actions()
add = actions.add

MODS = {"first": "First", "second": "Second", "third": "Third", "tray-menu": "Tray Menu Test", "extra": "Extra"}
FLAGS = {"administrator": "Administrator", "arm64": "Arm64", "exportWindhawk": "ExportWindhawk", "zip": "CreateZip"}
LAYOUTS = {"": "Automatic", "single": "One page", "pages": "Separate pages"}
BACKDROPS = {"": "None", "wallpaper": "Live wallpaper"}
TRAY_ACTIONS = {"settings": "Open Settings", "toggle": "Enable / Disable module", "restart": "Restart module", "separator": "Separator", "quit": "Quit app"}
ICONS = {"always": "Always", "fallback": "If no module has one", "never": "Never"}
CLICKS = {"settings": "Open Settings", "menu": "Show tray menu", "none": "Do nothing"}
OWN_MENU = ["Say hello", "Separator", "Mod settings"]  # What the mod's own icon has
GLYPH = "\ue767"
CHECKING = "Checking compiler…"


def new_project(**values):
    return {"name": "", "appVersion": "", **dict.fromkeys(FLAGS, False), "backdrop": "", "output": None, "modules": [], "groups": [],
            "tray": {"icon": "always", "leftClick": "settings", "rightClick": "menu", "items": [{"action": "settings"}, {"action": "separator"}, {"action": "quit"}], "added": []}} | values


def valid(text):
    return not re.search(r'[\\/:*?"<>|]', text)


class Model:
    def __init__(self):
        entry = lambda id: {"id": id, "name": "", "settingsLayout": "", "glyph": False}
        tray = new_project()["tray"] | {"items": copy.deepcopy(MENU["items"])}
        self.projects = {"a": new_project(name="Walk", output="out", modules=[entry(id) for id in list(MODS)[:4]], tray=tray)}
        self.current = "a"  # None is a project that was never saved.
        self.known = 1  # How many projects and combined modules there ever were, to tell them apart
        self.missing = set()  # Mods whose source was moved away
        self.built = {}  # The project whose app is in an output folder. Others can't use that folder.
        self.open = self.minimized = False
        self.size, self.builds, self.notice = "wide", 0, False
        self.go("App")

    @property
    def project(self):
        return self.projects.get(self.current) or new_project()

    @property
    def usable(self):
        return self.open and not self.minimized

    @property
    def filled(self):
        """Whether there is a page. A project without mods has none."""
        return self.usable and bool(self.project["modules"])

    def go(self, page):
        self.page = page
        self.redraw()

    def redraw(self):
        """The Tray icon page starts over when it is drawn again."""
        self.owner, self.selected = "", None
        self.page = self.page if self.page in ("App", "Tray icon") or self.module(self.page) or self.group(self.page) else "App"

    def module(self, id):
        return next((module for module in self.project["modules"] if module["id"] == id), None)

    def group(self, key):
        return next((group for group in self.project["groups"] if group["key"] == key), None)

    def group_of(self, id):
        return next((group for group in self.project["groups"] if id in group["modules"]), None)

    def title(self, key):
        """How the window calls a page, a module, or a combined module."""
        if group := self.group(key):
            return group["name"] or "Combined module"
        module = self.module(key)
        return key if not module else module["name"] or (f"{key}.wh" if key in self.missing else MODS[key])

    def blocks(self):
        """The IDs of the modules in the order of the sidebar, with the members of a combined module together."""
        found, placed = [], {}
        for module in self.project["modules"]:
            group = self.group_of(module["id"])
            if group and group["key"] in placed:
                placed[group["key"]].append(module["id"])
                continue
            found.append([module["id"]])
            if group:
                placed[group["key"]] = found[-1]
        return found

    def entries(self):
        return [(self.group_of(block[0]) or {"key": block[0]})["key"] for block in self.blocks()]

    def arrange(self, blocks):
        order = [id for block in blocks for id in block]
        self.project["modules"].sort(key=lambda module: order.index(module["id"]))
        for group in self.project["groups"]:
            group["modules"].sort(key=order.index)
        self.redraw()

    def menus(self):
        return [self.project["tray"]["items"], self.project["tray"]["added"]]

    def forget(self, target):
        for items in self.menus():
            items[:] = [item for item in items if item.get("module") != target]

    def dissolve(self, key):
        self.forget(key)
        self.project["groups"].remove(self.group(key))

    def separate(self, id):
        if group := self.group_of(id):
            group["modules"].remove(id)
            if len(group["modules"]) < 2:
                self.dissolve(group["key"])

    def blocker(self):
        """What the line at the bottom says."""
        project = self.project
        if not project["modules"]:
            return ""
        if not project["name"]:
            return "Enter an app name"
        if not valid(project["name"]):
            return "Enter a valid app name"
        if not valid(project["appVersion"]):
            return "Enter a valid version"
        if project["output"] == "taken" or self.built.get(project["output"], self.current) != self.current:
            return "Choose another output folder"
        lost = next((module["id"] for module in project["modules"] if module["id"] in self.missing), None)
        return f"The source file of {self.title(lost)} is missing" if lost else ""

    # The Tray icon page

    @property
    def tray(self):
        return self.project["tray"]

    @property
    def items(self):
        return self.tray["added" if self.owner else "items"]

    @property
    def item(self):
        return self.items[self.selected] if self.selected is not None else None

    def on_tray(self):
        return self.filled and self.page == "Tray icon"

    def targets(self):
        return [module["id"] for module in self.project["modules"]] + [group["key"] for group in self.project["groups"]]

    def other_icon(self):
        """Whether the page offers the icon of the mod that has one."""
        return bool(self.module("tray-menu")) and ("tray-menu" not in self.missing or bool(self.tray["added"]))

    def caption(self, item):
        action, app = item["action"], self.project["name"]
        if action == "separator":
            return "Separator"
        if action in ("settings", "quit"):
            default = (f"{app} settings" if self.owner else "Settings") if action == "settings" else f"Quit {app}" if self.owner else "Quit"
        else:
            default = ("Restart " if action == "restart" else "") + self.title(item["module"])
        return ("Disable " if action == "toggle" else "") + (item.get("label") or default)

    def rows(self):
        """The rows of the picture of the menu, as (caption, index of the item)."""
        found = [(self.caption(item), index) for index, item in enumerate(self.items)]
        if not self.owner:
            return found
        own = [(caption, None) for caption in (["…"] if "tray-menu" in self.missing else OWN_MENU)]
        return own + ([("Separator", None)] if found and self.items[0]["action"] != "separator" else []) + found


def normal(project):
    """A saved project in the form of the model's, without what is the same as nothing."""
    place = {group["id"]: index for index, group in enumerate(project.get("groups", []))}
    items = lambda list: [(item["action"], place.get(item.get("module"), item.get("module")), item.get("label", "")) for item in list]
    tray = project.get("tray") or {"leftClick": "settings", "rightClick": "menu", "items": new_project()["tray"]["items"]}
    entry = lambda entry: (entry.get("name", ""), entry.get("settingsLayout", ""), bool(entry.get("glyph")))
    return {key: project.get(key, "") for key in ("name", "appVersion", "backdrop")} | {key: project.get(key, False) for key in FLAGS} | {
        "output": pathlib.Path(project["output"]).name if project.get("customOutput") else None,
        "modules": [(module["id"], *entry(module)) for module in project["modules"]],
        "groups": [(*entry(group), group.get("description", ""), group["modules"]) for group in project.get("groups", [])],
        "tray": (tray.get("icon", "always"), tray["leftClick"], tray["rightClick"], items(tray["items"]), items(tray.get("menus", {}).get("tray-menu", [])))}


def expected(project):
    """The same for a project of the model."""
    saved = copy.deepcopy(project)
    for group in saved["groups"]:
        group["id"] = group["key"]
    saved["customOutput"] = bool(saved["output"])
    saved["tray"]["menus"] = {"tray-menu": saved["tray"]["added"]}
    return normal(saved)


class Driver:
    def __init__(self, run, pulse):
        self.run, self.pulse = run, pulse
        self.folder = pathlib.Path(tempfile.mkdtemp(prefix="walk-", dir=run.folder))
        self.bundler = None
        self.sources = {id: mod(self.folder, id, name, groups("A") if id != "third" else "") for id, name in MODS.items() if id != "tray-menu"}
        self.sources["tray-menu"] = pathlib.Path(shutil.copy(FIXTURES / "tray-menu.wh.cpp", self.folder))
        (self.folder / "taken").mkdir()
        (self.folder / "taken" / "notes.txt").write_text("Not a bundled app.", encoding="utf-8")
        file, = run.saved_projects("Walk", customOutput=True, output=str(self.folder / "out"), tray=MENU, modules=[{"id": id, "source": str(self.sources[id])} for id in list(MODS)[:4]])
        self.files = {"a": file}

    @property
    def window(self):
        return self.bundler.window

    def find(self, *what, **how):
        return self.bundler.find(*what, **how)

    def start(self, file=None):
        self.bundler = self.run.bundler(file)
        self.pulse.windows[:] = [("the Bundler", self.window.handle)]

    def go(self, model, page):
        """Choose a page in the sidebar, also while the combined module around it is closed."""
        def choose(pages):
            item = lambda key, inside=pages: self.find("ListItem", model.title(key), inside=inside)
            if item(page).exists or not (group := model.group_of(page)):
                item(page).select()
                return
            left, _, right, _ = item(group["key"]).area
            if right - left < 100:  # Only an icon. Its flyout must open with one real click.
                item(group["key"]).click()
            else:  # The items still move after another combined module closed or the sidebar opened, so a click could miss.
                item(group["key"]).expand()
            flyout = self.find(id="ChildrenFlyout")  # Beside a sidebar that only shows icons
            until("the members", lambda: item(page).exists or flyout.exists)
            item(page, flyout if flyout.exists else pages).select()
        in_sidebar(self.window, choose)

    def outside(self, change):
        """Change files while the window is out of the way. It looks at them when it becomes active again."""
        put_away(self.window)
        change()
        self.window.restore()

    def check_alive(self, model):
        if model.open and not self.bundler.alive:
            raise Broken(1, f"the Bundler has ended with {self.bundler.process.returncode:#x}")
        if model.open and not self.window.open:
            raise Broken(1, "the window is gone")

    def done(self):
        pass

    def wrong(self, model):
        """What doesn't fit the model, as (rule, what)."""
        found = []
        self.check_alive(model) if self.bundler else None

        def same(rule, what, seen, wanted):
            if seen != wanted:
                found.append((rule, f"{what} is {seen!r} instead of {wanted!r}"))
        for key, project in model.projects.items():
            saved, wanted = normal(json.loads(self.files[key].read_text(encoding="utf-8"))), expected(project)
            for part in wanted:
                same(3 if not model.open else 2, f"{part} in the project {key}", saved[part], wanted[part])
        if not model.open:
            if left := left_over(self.run):
                found.append((5, f"{left} still run"))
        elif not model.minimized:
            self.page(model, same)
        return found

    def chosen(self, *what, **how):
        """What a combo box shows."""
        def read(element):
            choice = combo.need(element, "Selection").GetCurrentSelection()
            return choice.GetElement(0).CurrentName if choice.Length else None
        combo = self.find("ComboBox", *what, **how)
        return combo.read("choice", read)

    def page(self, model, same):
        page, project = Page(self.window), model.project
        same(2, "the open dialog", page.dialog(), None)
        same(2, "the project button", page.names("Button", "Project: "), [f"Project: {project['name'] or 'Untitled'}"])
        status, blocked = (page.line("Text", id="Status") or [""] * 3)[2], model.blocker()
        count = len(project["modules"])
        if status != CHECKING and not (project["output"] is None and status == "Choose another output folder"):
            same(4 if blocked else 2, "the status", status, blocked or (f"{count} module{'s' * (count > 1)}" if count else ""))
            build = page.line("Button", id="Build")
            same(2, "whether Bundle can be used", bool(build and build[4]), not blocked and count > 0)
        if not count:
            same(1, "the text for a project without mods", any("Drop .wh.cpp files here" in text for text in page.texts), True)
            return
        same(1, "the title", (page.line("Text", id="PageTitle") or [None] * 3)[2], model.title(model.page))
        if page.has(id="MenuItemsHost"):
            members = {model.title(id) for block in model.blocks() if model.group_of(block[0]) for id in block}
            seen = [name for name in dict.fromkeys(page.inside(id="MenuItemsHost")) if name not in ("App", "Tray icon", "Add mods…", *members)]
            same(2, "the sidebar", seen, [model.title(key) for key in model.entries()])
        if model.page == "App":
            self.app_page(model, page, same)
        elif model.page == "Tray icon":
            self.tray_page(model, page, same)
        else:
            self.entry_page(model, page, same)

    def app_page(self, model, page, same):
        project = model.project
        same(2, "the name", page.value("Edit", id="AppName"), project["name"])
        same(2, "the version", page.value("Edit", id="AppVersion"), project["appVersion"])
        for key, id in FLAGS.items():
            same(2, key, page.value("Button", id=id), project[key])
        output = page.value("Edit", id="Output")
        if project["output"]:
            same(2, "the output folder", output, str(self.folder / project["output"]))
        else:
            same(2, "the end of the output folder", output.split("\\")[-2:], ["Windstrap Bundles", re.sub(r'[\\/:*?"<>|]', "_", project["name"])])
        if len(model.blocks()) > 1:
            same(2, "the background", self.chosen(id="Backdrop"), BACKDROPS[project["backdrop"]])

    def entry_page(self, model, page, same):
        group, blocks = model.group(model.page), model.blocks()
        entry = group or model.module(model.page)
        same(2, "the name", page.value("Edit", "Name"), entry["name"])
        reset = page.line("Button", "Reset module icon")
        same(2, "whether the icon can be reset", bool(reset and reset[4]), entry["glyph"])
        inside = None if group else model.group_of(model.page)
        if not inside:
            same(2, "the layout", self.chosen("Settings layout"), LAYOUTS[entry["settingsLayout"]])
        order = inside["modules"] if inside else model.entries()
        place = order.index(model.page)
        for title, wanted in (("Move up", place > 0), ("Move down", place + 1 < len(order))):
            same(2, f"whether {title} can be used", page.line("Button", title)[4], wanted)
        if group:
            same(2, "the description", page.value("Edit", "Description"), group["description"])
            same(2, "the modules", [text[len("Separate "):] for text in page.names("Button", "Separate ")], [model.title(id) for id in group["modules"]])
        else:
            same(4, "whether the page says that the source is gone", "The mod's source file was moved or deleted." in page.texts, model.page in model.missing)

    def tray_page(self, model, page, same):
        never = model.tray["icon"] == "never" and not model.owner
        same(2, "the picture of the menu", page.inside("List", "Menu preview"), [caption for caption, _ in model.rows()])
        same(2, "the tray icons", page.inside("List", "Tray icons"), [model.project["name"]] + ([model.title("tray-menu")] if model.other_icon() else []))
        same(2, "whether items can be added", page.has("List", "Add to menu"), not never)
        item, targeted = model.item, ("toggle", "restart")
        same(2, "whether there is a label", page.has("Edit", "Label"), bool(item) and item["action"] != "separator")
        if item and item["action"] != "separator":
            same(2, "the label", page.value("Edit", "Label"), item.get("label", ""))
        same(2, "whether a module can be chosen", page.has("ComboBox", "Module"), bool(item) and item["action"] in targeted)
        if item and item["action"] in targeted:
            same(2, "the chosen module", self.chosen("Module"), model.title(item["module"]))
        same(2, "whether the icon has options", page.has("ComboBox", "Show icon"), not item and not model.owner)
        if not item and not model.owner:
            same(2, "when the icon is shown", self.chosen("Show icon"), ICONS[model.tray["icon"]])
            for title, key in (("Left click", "leftClick"), ("Right click", "rightClick")) if not never else ():
                same(2, title, self.chosen(title), CLICKS[model.tray[key]])
        same(4, "the text about a menu that can't be opened", "Neither click shows this menu." in page.texts,
             not model.owner and not never and "menu" not in (model.tray["leftClick"], model.tray["rightClick"]))


# Starting and closing

@add("start", 5, lambda model: [] if model.open else ["file"] + (["last"] if model.current else []), lambda model, _: (setattr(model, "open", True), start_change(model)))
def start(ui, model, choice):
    ui.start(ui.files[model.current or next(iter(model.projects))] if choice == "file" else None)


def start_change(model):
    model.current = model.current or next(iter(model.projects))
    model.minimized, model.notice = False, False
    model.go("App")


@add("close", 1, lambda model: ["close"] if model.open else [], lambda model, _: setattr(model, "open", False))
def close(ui, model, _):
    ui.pulse.windows.clear()
    ui.window.close()
    try:
        until("the end of the Bundler", lambda: not ui.bundler.alive, 10)
    except AssertionError as error:
        raise Broken(5, f"{error}. The open dialog: {ui.window.dialog()}") from None
    if ui.bundler.process.returncode:
        raise Broken(1, f"the Bundler ended with {ui.bundler.process.returncode:#x}")


def build_change(model, choice):
    model.builds += 1
    model.notice = True
    model.redraw()
    if choice in ("build", "keep"):
        model.built[model.project["output"]] = model.current
    if choice == "stop":
        model.open = False


@add("bundle", 1, lambda model: ["build", "build", "cancel", "keep", "stop"] if model.filled and model.builds < 2 and not model.blocker() and model.project["output"] else [], build_change)
def bundle(ui, model, choice):
    output = ui.folder / model.project["output"]
    before = {file: file.stat().st_mtime_ns for file in output.rglob("*")} if output.exists() else {}
    until("a compiler", lambda: ui.find("Button", id="Build").enabled, 30)
    ui.find("Button", id="Build").press()
    until("the build", lambda: ui.find("Button", id="Cancel").exists)
    if choice == "cancel":
        ui.find("Button", id="Cancel").press()
        ui.window.shows("Canceled", 30)
    elif choice in ("keep", "stop"):
        ui.window.close()
        ui.window.expect_dialog("Stop bundling?")
        if choice == "stop":
            ui.pulse.windows.clear()
        ui.window.answer(choice == "stop")
    if choice == "stop":
        until("the end of the Bundler", lambda: not ui.bundler.alive, 30)
    elif choice != "cancel":
        ui.window.shows("Bundle ready", 150)
        assert (output / f"{model.project['name']}.exe").is_file(), "The app isn't in the output folder"
    if choice in ("cancel", "stop"):
        after = {file: file.stat().st_mtime_ns for file in output.rglob("*")} if output.exists() else {}
        if set(after) != set(before):
            raise Broken(2, "a build that was stopped changed the app from before")
    if left := [file.name for file in ui.folder.iterdir() if file.name.startswith(".windstrap-")]:
        raise Broken(5, f"the build left {left}")


@add("close the message", 2, lambda model: ["close"] if model.filled and model.notice else [], lambda model, _: setattr(model, "notice", False))
def close_message(ui, model, _):
    ui.find("Button", "Close", inside=ui.find(id="Notice")).press()


# Pages

@add("go to", 14, lambda model: [page for page in ["App", "Tray icon", *[module["id"] for module in model.project["modules"]], *[group["key"] for group in model.project["groups"]]] if page != model.page]
     if model.filled else [], lambda model, page: model.go(page))
def go(ui, model, page):
    ui.go(model, page)


# The App page

def on_app(model):
    return model.filled and model.page == "App"


def set_change(model, choice):
    model.project[choice[0]] = choice[1]


@add("set", 14, lambda model: [[key, value] for key, values in (("name", ("Walk", "Renamed", "a:b")), ("appVersion", ("1.0", "1:4", "")), ("output", ("out", "out2", "taken"))) for value in values
                               if model.project[key] != value] if on_app(model) else [], set_change)
def set_text(ui, model, choice):
    key, value = choice
    ui.find("Edit", id={"name": "AppName", "appVersion": "AppVersion", "output": "Output"}[key]).set(str(ui.folder / value) if key == "output" else value)


@add("switch", 8, lambda model: list(FLAGS) if on_app(model) else [], lambda model, key: set_change(model, (key, not model.project[key])))
def switch(ui, model, key):
    ui.find("Button", id=FLAGS[key]).turn(not model.project[key])


@add("reset the output folder", 1, lambda model: ["reset"] if on_app(model) and model.project["output"] else [], lambda model, _: set_change(model, ("output", None)))
def reset_output(ui, model, _):
    ui.find("Button", id="ResetOutput").press()


@add("background", 3, lambda model: [value for value in BACKDROPS if value != model.project["backdrop"]] if on_app(model) and len(model.blocks()) > 1 else [],
     lambda model, value: set_change(model, ("backdrop", value)))
def background(ui, model, value):
    ui.find("ComboBox", id="Backdrop").choose(BACKDROPS[value])


# The page of a module or a combined module

def entry(model):
    return (model.group(model.page) or model.module(model.page)) if model.filled else None


def names(model):
    """Names that nothing else has, as the walk finds things by their names."""
    if not entry(model):
        return []
    key = model.page
    free = model.module(key) or all(group["name"] for group in model.project["groups"] if group["key"] != key)
    return [text for text in (f"{MODS.get(key, 'Crew ' + key)} 2", "" if free else None) if text is not None and text != entry(model)["name"]]


@add("rename", 6, names, lambda model, text: entry(model).update(name=text))
def rename(ui, model, text):
    ui.find("Edit", "Name").set(text)


@add("describe", 4, lambda model: [text for text in ("Some words.", "") if text != entry(model)["description"]] if entry(model) and model.group(model.page) else [],
     lambda model, text: entry(model).update(description=text))
def describe(ui, model, text):
    ui.find("Edit", "Description").set(text)


@add("layout", 4, lambda model: [layout for layout in LAYOUTS if layout != entry(model)["settingsLayout"]] if entry(model) and not (model.module(model.page) and model.group_of(model.page)) else [],
     lambda model, layout: entry(model).update(settingsLayout=layout))
def layout(ui, model, layout):
    ui.find("ComboBox", "Settings layout").choose(LAYOUTS[layout])


@add("icon", 3, lambda model: [not entry(model)["glyph"]] if entry(model) else [], lambda model, on: entry(model).update(glyph=on))
def icon(ui, model, on):
    if not on:
        ui.find("Button", "Reset module icon").press()
        return
    ui.find("Button", "Choose module icon").press()
    search = ui.find("Edit", "Search icons")
    until("the picker", lambda: search.exists)
    ui.find("ListItem", "Volume", inside=ui.find("List", "Fluent icons")).select()
    if search.exists:
        ui.window.front()
        ui.window.keys("escape")
        until("a closed picker", lambda: not search.exists)


def move_change(model, choice):
    member, step = choice
    blocks = model.blocks()
    if member:
        block = next(block for block in blocks if member in block)
        place = block.index(member)
        block[place], block[place + step] = block[place + step], block[place]
    else:
        place = model.entries().index(model.page)
        blocks[place], blocks[place + step] = blocks[place + step], blocks[place]
    model.arrange(blocks)


def moves(model):
    """What can be moved on this page: the entry itself, or a member of a combined module."""
    if not entry(model):
        return []
    group = model.group(model.page)
    around = model.group_of(model.page) if not group else group
    steps = lambda key, order, member: [[member, step] for step in (-1, 1) if 0 <= order.index(key) + step < len(order)]
    if not group and around:
        return steps(model.page, around["modules"], model.page)
    return steps(model.page, model.entries(), None) + [move for id in (group["modules"] if group else []) for move in steps(id, group["modules"], id)]


@add("move", 8, moves, move_change)
def move(ui, model, choice):
    member, step = choice
    name = "Move up" if step < 0 else "Move down"
    ui.find("Button", f"{name} {model.title(member)}" if member and model.group(model.page) else name).press()


def combinations(model):
    if not entry(model) or model.group(model.page) or model.group_of(model.page):
        return []
    taken = [group["name"] for group in model.project["groups"]]
    return [key for key in model.entries() if key != model.page and (model.group(key) or f"{model.title(key)} & {model.title(model.page)}" not in taken)]


def combine_change(model, key):
    group = model.group(key)
    if not group:
        model.known += 1
        group = {"key": f"group:{model.known}", "name": f"{model.title(key)} & {model.title(model.page)}", "description": "", "settingsLayout": "", "glyph": False, "modules": [key]}
        model.project["groups"].append(group)
    group["modules"].append(model.page)
    model.page = group["key"]
    model.arrange(model.blocks())


@add("combine", 8, combinations, combine_change)
def combine(ui, model, key):
    ui.find("Button", "Combine with").expand()
    ui.window.menu(model.title(key))


def separate_change(model, id):
    if id:
        model.separate(id)
    else:
        model.dissolve(model.page)
    model.arrange(model.blocks())


@add("separate", 4, lambda model: [] if not entry(model) else [None, *model.group(model.page)["modules"]] if model.group(model.page) else [model.page] if model.group_of(model.page) else [], separate_change)
def separate(ui, model, id):
    ui.find("Button", f"Separate {model.title(id)}" if id and model.group(model.page) else "Separate").press()


def remove_change(model, _):
    id = model.page
    model.forget(id)
    if id == "tray-menu":
        model.tray["added"].clear()
    model.separate(id)
    model.project["modules"].remove(model.module(id))
    model.arrange(model.blocks())


@add("remove", 2, lambda model: ["remove"] if entry(model) and model.module(model.page) and len(model.project["modules"]) > 2 else [], remove_change)
def remove(ui, model, _):
    ui.find("Button", "Remove").press()


# The Tray icon page. Its lists only take real clicks and keys.

def add_item_change(model, action):
    place = len(model.items) if model.selected is None else model.selected + 1
    model.items.insert(place, {"action": action} | ({"module": model.targets()[0]} if action in ("toggle", "restart") else {}))
    model.selected = place


@add("add a tray item", 10, lambda model: list(TRAY_ACTIONS) if model.on_tray() and len(model.items) < 6 and (model.owner or model.tray["icon"] != "never") else [], add_item_change)
def add_tray_item(ui, model, action):
    ui.find("ListItem", TRAY_ACTIONS[action], inside=ui.find("List", "Add to menu")).click()


@add("select a tray item", 12, lambda model: [index for index in range(len(model.items)) if index != model.selected] if model.on_tray() else [], lambda model, index: setattr(model, "selected", index))
def select_tray_item(ui, model, index):
    row = ui.find("ListItem", inside=ui.find("List", "Menu preview"), nth=[found for _, found in model.rows()].index(index))
    row.click()
    until("the selected item", lambda: row.selected)


def remove_item_change(model, _):
    del model.items[model.selected]
    model.selected = None


@add("remove the tray item", 5, lambda model: ["remove"] if model.on_tray() and model.item else [], remove_item_change)
def remove_tray_item(ui, model, _):
    ui.find("Button", "Remove", inside=ui.find(id="PageScroll")).press()


@add("label the tray item", 6, lambda model: [text for text in ("Mine & yours", "") if text != model.item.get("label", "")] if model.on_tray() and model.item and model.item["action"] != "separator" else [],
     lambda model, text: model.item.update(label=text))
def label_tray_item(ui, model, text):
    ui.find("Edit", "Label").set(text)


@add("module of the tray item", 6, lambda model: [target for target in model.targets() if target != model.item["module"]] if model.on_tray() and model.item and "module" in model.item else [],
     lambda model, target: model.item.update(module=target))
def module_of_tray_item(ui, model, target):
    ui.find("ComboBox", "Module").choose(model.title(target))


def move_item_change(model, step):
    items, place = model.items, model.selected
    items[place], items[place + step] = items[place + step], items[place]
    model.selected = place + step


@add("move the tray item", 5, lambda model: [step for step in (-1, 1) if 0 <= model.selected + step < len(model.items)] if model.on_tray() and model.item and not model.owner else [], move_item_change)
def move_tray_item(ui, model, step):
    select_tray_item(ui, model, model.selected)
    ui.window.keys("ctrl+up" if step < 0 else "ctrl+down")


@add("tray icon", 4, lambda model: ["" if model.owner else "tray-menu"] if model.on_tray() and model.other_icon() else [], lambda model, owner: model.__dict__.update(owner=owner, selected=None))
def tray_icon(ui, model, owner):
    ui.find("ListItem", inside=ui.find("List", "Tray icons"), nth=1 if owner else 0).click()


@add("show the icon", 5, lambda model: [value for value in ICONS if value != model.tray["icon"] and (value != "fallback" or model.other_icon())] if model.on_tray() and not model.item and not model.owner else [],
     lambda model, value: model.tray.update(icon=value))
def show_icon(ui, model, value):
    ui.find("ComboBox", "Show icon").choose(ICONS[value])


@add("click of the icon", 5, lambda model: [[key, value] for key in ("leftClick", "rightClick") for value in CLICKS if value != model.tray[key]]
     if model.on_tray() and not model.item and not model.owner and model.tray["icon"] != "never" else [], lambda model, choice: model.tray.update([choice]))
def click_of_icon(ui, model, choice):
    ui.find("ComboBox", "Left click" if choice[0] == "leftClick" else "Right click").choose(CLICKS[choice[1]])


# Projects

def another(model, project):
    model.known += 1
    model.current = f"project {model.known}"
    model.projects[model.current] = project
    model.notice = False
    model.go("App")


def project_menu(ui, item):
    ui.find("Button", starts="Project: ").expand()
    ui.window.menu(item)


def new_file(ui, model):
    """The file of the project that was just made."""
    files = until("the new project", lambda: [file for file in ui.files["a"].parent.glob("project*.json") if file not in ui.files.values()])
    ui.files[f"project {model.known + 1}"] = files[0]


@add("duplicate the project", 1, lambda model: ["duplicate"] if model.filled and len(model.projects) < 2 else [],
     lambda model, _: another(model, copy.deepcopy(model.project) | {"name": (model.project["name"] or "Untitled") + " copy", "output": None}))
def duplicate(ui, model, _):
    project_menu(ui, "Duplicate")
    new_file(ui, model)


@add("new project", 1, lambda model: ["new"] if model.usable and model.current and len(model.projects) < 2 else [], lambda model, _: another(model, new_project()))
def create(ui, model, _):
    project_menu(ui, "New project")
    new_file(ui, model)


def switch_change(model, key):
    model.current, model.notice = key, False
    model.go("App")


@add("switch the project", 4, lambda model: [key for key, project in model.projects.items() if key != model.current and [other["name"] for other in model.projects.values()].count(project["name"]) == 1]
     if model.usable else [], switch_change)
def switch_project(ui, model, key):
    project_menu(ui, model.projects[key]["name"] or "Untitled")


def delete_change(model, yes):
    if yes:
        del model.projects[model.current]
        switch_change(model, next(iter(model.projects)))


@add("delete the project", 2, lambda model: [True, False] if model.usable and model.current and len(model.projects) == 2 else [], delete_change)
def delete(ui, model, yes):
    project_menu(ui, "Delete…")
    ui.window.expect_dialog(f"Delete {model.project['name'] or 'Untitled'}?")
    ui.window.answer(yes)


# From outside

def outside_change(model, choice):
    what, value = choice
    if what == "move the source":
        model.missing.add(value)
    elif what == "bring back the source":
        model.missing.remove(value)
    elif what == "add extra":
        model.project["modules"].append({"id": "extra", "name": "", "settingsLayout": "", "glyph": False})
    elif what == "turn around":
        model.project["modules"].reverse()
    else:
        model.project[what] = value
    model.notice = model.notice and "source" in what
    model.redraw()


@add("change outside", 6, lambda model: [["name", value] for value in ("Walk", "Outside") if value != model.project["name"]] + [["administrator", not model.project["administrator"]]] +
     ([] if model.module("extra") else [["add extra", None]]) + ([["turn around", None]] if not model.project["groups"] else []) +
     [["bring back the source" if module["id"] in model.missing else "move the source", module["id"]] for module in model.project["modules"]] if model.filled and model.current else [], outside_change)
def change_outside(ui, model, choice):
    what, value = choice
    file = ui.files[model.current]

    def change():
        project = json.loads(file.read_text(encoding="utf-8"))
        if "source" in what:
            source = ui.sources[value]
            away = source.with_suffix(".away")
            away.rename(source) if value in model.missing else source.rename(away)
            return
        if what == "add extra":
            project["modules"].append({"id": "extra", "source": str(ui.sources["extra"])})
        elif what == "turn around":
            project["modules"].reverse()
        else:
            project[what] = value
        pipeline.write_json(file, project)
    ui.outside(change)


def says(ui, text):
    try:
        ui.window.shows(text, 3)
    except AssertionError as error:
        raise Broken(4, str(error)) from None


@add("damage the project", 1, lambda model: ["damage"] if model.filled and model.current else [], lambda model, _: (model.__dict__.update(current=None, notice=True), model.go("App")))
def damage(ui, model, _):
    """Another program leaves half a file, and repairs it later. The project can be opened again then."""
    file = ui.files[model.current]
    text = file.read_text(encoding="utf-8")
    ui.outside(lambda: file.write_text(text[:-20], encoding="utf-8"))
    says(ui, f"Could not open {file.name}. The file is damaged.")
    assert file.read_text(encoding="utf-8") == text[:-20], "The damaged file was changed"
    file.write_text(text, encoding="utf-8")


@add("change a project that can't be written", 1, lambda model: ["change"] if on_app(model) and model.current else [], lambda model, _: setattr(model, "notice", True))
def read_only(ui, model, _):
    file, control = ui.files[model.current], ui.find("Button", id="Arm64")
    file.chmod(stat.S_IREAD)
    try:
        control.turn(not model.project["arm64"])
        says(ui, "Could not save your changes.")
    finally:
        file.chmod(stat.S_IREAD | stat.S_IWRITE)
    control.turn(model.project["arm64"])


# The window

SIZES = {"wide": (1250, 800), "middle": (900, 700), "small": (580, 560)}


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
