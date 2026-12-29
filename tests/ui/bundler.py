"""Scenarios for the Bundler."""

import json
import pathlib
import shutil
import uuid

from .apps import EDITORS, FIXTURES, MANY, MENU, groups, mod
from .driver import C, ROOT, App, equals, kernel32, pipeline, runtime, stays, until, unwritable, user32
from .scenario import scenario

HEADER, TRAY = FIXTURES / "header-lifecycle.wh.cpp", FIXTURES / "tray-menu.wh.cpp"
write_json = pipeline.write_json


def shown(bundler):
    """What the App page shows of the project."""
    return {"name": bundler.find("Edit", id="AppName").value, "administrator": bundler.find("Button", id="Administrator").on, "arm64": bundler.find("Button", id="Arm64").on}


def saved(bundler):
    project = bundler.project()
    return {"name": project["name"], "administrator": project.get("administrator", False), "arm64": project.get("arm64", False)}


def page(bundler, name):
    return bundler.find("ListItem", name, inside=bundler.find(id="MenuItemsHost"))


@scenario()
def visit_every_page(run):
    """The empty Bundler and every page of a project open, and no control lacks a name."""
    empty = run.bundler(run.project("Empty"))
    empty.window.shows("Drop .wh.cpp files here")
    assert empty.find("Button", "Add mods…").enabled and not empty.find("Button", id="Build").enabled
    assert not empty.window.unnamed(), empty.window.unnamed()
    empty.stop()

    bundler = run.bundler(run.project("Pages", modules=[{"source": str(source)} for source in (HEADER, TRAY, mod(run.folder, "third", "Third"))],
                                      groups=[{"id": "group:pair", "name": "Pair", "modules": ["header-lifecycle", "tray-menu"]}]))
    title = lambda: bundler.find("Text", id="PageTitle").name
    for name, expected in (("App", "Require administrator privileges"), ("Tray icon", "Add to menu"), ("Header Lifecycle Test", "Settings preview"),
                           ("Tray Menu Test", "Settings preview"), ("Pair", "Settings layout"), ("Third", "This module has no settings.")):
        bundler.go(name)
        equals("the title", title, name)
        bundler.window.shows(expected)
        assert not bundler.window.unnamed(), f"{name}: {bundler.window.unnamed()}"
    until("a compiler", lambda: bundler.find("Button", id="Build").enabled, 20)
    assert bundler.find("Text", id="Status").name == "3 modules" and bundler.alive


@scenario()
def two_windows_with_one_project(run):
    """Finding 6: a window reads the project again when it becomes active, so neither loses the other's changes."""
    file = run.project("Shared", modules=[{"source": str(HEADER)}])
    a, b = run.bundler(file), run.bundler(file)
    a.find("Button", id="Administrator").turn(True)
    a.find("Edit", id="AppName").set("Renamed in A")
    equals("the project", lambda: saved(a), {"name": "Renamed in A", "administrator": True, "arm64": False})
    b.window.minimize()
    b.window.restore()
    equals("what B shows", lambda: shown(b), saved(a))
    b.find("Button", id="Arm64").turn(True)
    equals("the project", lambda: saved(b), {"name": "Renamed in A", "administrator": True, "arm64": True})
    a.window.minimize()
    a.window.restore()
    equals("what A shows", lambda: shown(a), saved(b))


@scenario(limit=150)
def project_changed_elsewhere(run):
    """Finding 6: a project that another program changes, damages, or changes during a build."""
    bundler = run.bundler(run.project("Shared", modules=[{"source": str(HEADER)}]))
    window = bundler.window
    bundler.go("Header Lifecycle Test")
    window.minimize()
    bundler.edit_file(modules=[*bundler.project()["modules"], {"source": str(TRAY)}])
    window.restore()
    until("the added module", lambda: page(bundler, "Tray Menu Test").exists)
    assert page(bundler, "Header Lifecycle Test").selected and bundler.find("Text", id="PageTitle").name == "Header Lifecycle Test"

    bundler.go("App")
    build = bundler.find("Button", id="Build")
    until("a compiler", lambda: build.enabled, 20)
    build.press()
    until("the build", lambda: bundler.find("Button", id="Cancel").exists)
    bundler.edit_file(name="Changed while building")
    window.shows("Bundle ready", 60)
    equals("the name", lambda: shown(bundler)["name"], "Changed while building")
    assert (bundler.file.parent / "out" / "Shared.exe").is_file()

    window.minimize()
    damaged = bundler.file.read_text(encoding="utf-8")[:-20]
    bundler.file.write_text(damaged, encoding="utf-8")
    window.restore()
    window.shows(f"Could not open {bundler.file.name}. The file is damaged.")
    stays("the damaged file is left alone", lambda: bundler.file.read_text(encoding="utf-8") == damaged and bundler.alive)


@scenario()
def locate_a_module_that_is_gone(run):
    """Finding 6: the project loses the module while the file picker for its source is open."""
    bundler = run.bundler(run.project("Lost", modules=[{"source": "gone.wh.cpp"}]))
    bundler.go("gone.wh")
    bundler.window.shows("The mod's source file was moved or deleted.")
    bundler.find("Button", "Locate…").press_and_go_on()
    bundler.wait_for_picker()
    bundler.edit_file(modules=[])
    bundler.pick(HEADER)
    bundler.window.front()
    bundler.window.shows("Drop .wh.cpp files here")
    stays("the Bundler is running", lambda: bundler.alive and bundler.project()["modules"] == [])


@scenario()
def relative_output(run):
    """Finding 7: opening, reopening, and changing a project keeps its relative output path."""
    folder = run.folder / f"examples-{uuid.uuid4().hex[:6]}"
    shutil.copytree(ROOT / "examples", folder / "examples")
    shutil.copytree(FIXTURES, folder / "tests" / "fixtures")
    file = folder / "examples" / "combined-demo.json"
    original = file.read_bytes()
    bundler = run.bundler(file)
    window, output = bundler.window, bundler.find("Edit", id="Output")
    window.minimize()
    window.restore()
    equals("the output folder", lambda: output.value, str(folder / "dist" / "Combined Demo"))
    stays("the file is unchanged", lambda: file.read_bytes() == original)

    window.minimize()
    text = original.decode().replace("../dist/Combined Demo", "../dist/Other")
    file.write_text(text, encoding="utf-8", newline="")
    window.restore()
    equals("the output folder", lambda: output.value, str(folder / "dist" / "Other"))
    stays("the file is as it was written", lambda: file.read_bytes() == text.encode())
    bundler.find("Button", id="Arm64").turn(True)
    equals("ARM64 in the file", lambda: bundler.project().get("arm64"), True)
    assert bundler.project()["output"] == "../dist/Other"

    window.minimize()
    file.write_text(json.dumps(bundler.project() | {"output": "", "customOutput": True}), encoding="utf-8")
    window.restore()
    equals("the output folder", lambda: output.value, "")
    equals("the status", lambda: bundler.find("Text", id="Status").name, "Choose an output folder")


def named(bundler):
    """The project's modules, by file name."""
    return [module["source"].replace("/", "\\").rsplit("\\", 1)[-1] for module in bundler.project()["modules"]]


def add(bundler, *files):
    """Choose files with Add mods…, in the empty window or in the sidebar."""
    empty = bundler.find("Button", id="AddMods")
    empty.press_and_go_on() if empty.exists else bundler.find("ListItem", "Add mods…").click()
    bundler.pick(" ".join(f'"{file}"' for file in files))
    bundler.window.front()


@scenario()
def add_mods(run):
    """Add mods… takes several files, and says which ones it can't add."""
    folder = run.folder / "add"
    folder.mkdir()
    one, two, three = (mod(folder, name.lower(), name) for name in ("One", "Two", "Three"))
    text = folder / "notes.txt"
    text.write_text("Not a mod.", encoding="utf-8")
    bundler = run.bundler(run.project("Add"))
    title = lambda: bundler.find("Text", id="PageTitle").name

    bundler.find("Button", id="AddMods").press_and_go_on()
    picker = bundler.wait_for_picker()
    user32.PostMessageW(picker, 0x111, 2, 0)  # Cancel
    until("a closed file picker", lambda: not runtime.windows(bundler.process.pid, "#32770"))
    stays("nothing is added", lambda: not bundler.project()["modules"])

    add(bundler, one, two)
    equals("the modules", lambda: sorted(named(bundler)), [one.name, two.name])
    last = bundler.project()["modules"][-1]["id"].title()
    equals("the page", title, last)

    add(bundler, text, three)
    bundler.window.shows("notes.txt isn't a .wh.cpp file.")
    equals("the modules", lambda: sorted(named(bundler)), [one.name, three.name, two.name])
    equals("the page", title, "Three")

    # The same mod from another folder, and the very same file.
    other = folder / "other"
    other.mkdir()
    shutil.copy(one, other)
    before = bundler.project()["modules"]
    add(bundler, other / one.name)
    bundler.window.shows("One is already in this app.")
    bundler.find("Button", "Close", inside=bundler.find(id="Notice")).press()
    until("no notice", lambda: not any("already" in shown for shown in bundler.window.texts()))
    add(bundler, two)
    bundler.window.shows("Two is already in this app.")
    assert bundler.project()["modules"] == before

    # A file that was moved gets its new path, and keeps its place.
    one.unlink()
    add(bundler, other / one.name)
    equals("the source of One", lambda: {module["id"]: module["source"] for module in bundler.project()["modules"]}, {module["id"]: module["source"] for module in before} | {"one": str(other / one.name)})
    bundler.go("One")
    bundler.window.shows("This module has no settings.")


def profile_menu(bundler):
    """Open the profile menu, and return its labels."""
    bundler.find("Button", "Profile").expand()
    return bundler.window.menu_items()


@scenario()
def profiles(run):
    """The profile menu lists profiles and marks and opens them, and the last one opens again at the next start."""
    source = mod(run.folder, "profiled", "Profiled")
    first, second = run.profiles("Alpha", "Beta", modules=[{"source": str(TRAY)}])
    data = first.parent
    output = str(run.folder / "beta")
    write_json(second, json.loads(second.read_text(encoding="utf-8")) | {"modules": [{"source": str(source)}], "administrator": True, "exportWindhawk": True, "customOutput": True, "output": output})
    damaged = data / "project-damaged.json"
    damaged.write_text('{"version": 1, "name": "Gam', encoding="utf-8")
    contents = {file: file.read_bytes() for file in (first, damaged)}
    bundler = run.bundler()
    name = lambda: bundler.find("Edit", id="AppName").value
    equals("the name", name, "Alpha")
    listed = profile_menu(bundler)
    assert listed == ["Alpha", "Beta", "project-damaged.json (damaged)", "New", "Duplicate", "Delete…"], listed
    marked = lambda: [item for item in listed[:3] if bundler.find("MenuItem", item).on]
    assert marked() == ["Alpha"], marked()

    # A damaged one leaves the current one open, and isn't changed.
    bundler.window.menu("project-damaged.json (damaged)")
    bundler.window.shows("Could not open project-damaged.json. The file is damaged.")
    equals("the name", name, "Alpha")
    assert damaged.read_bytes() == contents[damaged] and first.read_bytes() == contents[first]

    profile_menu(bundler)
    bundler.window.menu("Beta")
    equals("the name", name, "Beta")

    def opened():
        equals("the name", name, "Beta")
        assert page(bundler, "Profiled").exists and [bundler.find("Button", id=id).on for id in ("Administrator", "Arm64", "ExportWindhawk")] == [True, False, True]
        assert bundler.find("Edit", id="Output").value == output
        profile_menu(bundler)
        assert marked() == ["Beta"], marked()
    opened()
    bundler.stop()
    bundler = run.bundler()
    opened()


@scenario()
def damaged_at_the_start(run):
    """A damaged project from the command line, and a damaged last profile, are named and left alone, and an empty project opens instead."""
    damaged, = run.profiles("Broken")
    data = damaged.parent
    text = '{"version": 1, "name": "Bro'
    damaged.write_text(text, encoding="utf-8")
    outside = run.folder / "outside.json"
    outside.write_text(text, encoding="utf-8")
    for file, argument in ((damaged, None), (outside, outside)):
        bundler = run.bundler(argument)
        bundler.window.shows(f"Could not open {file.name}. The file is damaged.")
        bundler.window.shows("Drop .wh.cpp files here")
        stays("the damaged file is left alone", lambda: file.read_text(encoding="utf-8") == text and bundler.alive)
        # What is changed now goes to a profile of its own.
        add(bundler, mod(run.folder, "rescue", "Rescue"))
        until("the new module", lambda: page(bundler, "Rescue").exists)
        assert damaged.read_text(encoding="utf-8") == outside.read_text(encoding="utf-8") == text
        bundler.stop()
        added = [other for other in data.glob("project-*.json") if other != damaged]
        assert len(added) == 1 and json.loads(added[0].read_text(encoding="utf-8"))["modules"][0]["id"] == "rescue", added
        added[0].unlink()
        write_json(data / "window.json", {"profile": damaged.name})


@scenario()
def new_duplicate_and_delete(run):
    """New and Duplicate make profiles of their own, also from a project in another folder, and Delete… removes only the open one."""
    run.profiles()
    data = run.copied / "data"
    stored = lambda: {file.name: file.read_bytes() for file in data.glob("project*.json")}
    original = run.project("Outside", modules=[{"source": "sources/relative.wh.cpp", "icon": "pictures/icon.svg"}, {"source": "sources/other.wh.cpp"}], icon="pictures/icon.svg",
                           groups=[{"id": "group:both", "name": "Both", "modules": ["relative", "other"], "icon": "pictures/icon.svg"}],
                           tray=MENU | {"items": [{"action": "toggle", "module": "group:both", "label": "Both of them"}, {"action": "quit"}]})
    folder = original.parent
    (folder / "sources").mkdir()
    (folder / "pictures").mkdir()
    mod(folder / "sources", "relative", "Relative")
    mod(folder / "sources", "other", "Other")
    picture = folder / "pictures" / "icon.svg"
    picture.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><rect width="16" height="16"/></svg>', encoding="utf-8")
    bundler = run.bundler(original)
    window = bundler.window
    name = lambda: bundler.find("Edit", id="AppName").value
    before = original.read_bytes()

    profile_menu(bundler)
    window.menu("Duplicate")
    equals("the name", name, "Outside copy")
    copy, = data.glob("project*.json")
    project = json.loads(copy.read_text(encoding="utf-8"))
    resolved = lambda path: (data / path).resolve()
    assert [resolved(module["source"]) for module in project["modules"]] == [folder / "sources" / "relative.wh.cpp", folder / "sources" / "other.wh.cpp"], project
    assert {resolved(path) for path in (project["icon"], project["modules"][0]["icon"], project["groups"][0]["icon"])} == {picture}, project
    assert project["tray"]["items"][0] == {"action": "toggle", "module": "group:both", "label": "Both of them"}, project["tray"]
    assert project["appId"] != json.loads(before)["appId"] and page(bundler, "Both").exists
    output = bundler.find("Edit", id="Output").value
    assert output.endswith("\\Windstrap Bundles\\Outside copy"), output
    assert original.read_bytes() == before

    listed = profile_menu(bundler)
    assert "Outside copy" in listed and "Delete…" in listed, listed
    window.menu("New")
    window.shows("Drop .wh.cpp files here")
    equals("the profiles", lambda: len(stored()), 2)
    fresh, = [file for file in data.glob("project*.json") if file != copy]
    empty = json.loads(fresh.read_text(encoding="utf-8"))
    assert empty["modules"] == [] and empty["appId"] not in (project["appId"], json.loads(before)["appId"]), empty
    listed = profile_menu(bundler)
    assert listed == ["Outside copy", "Untitled", "New", "Duplicate", "Delete…"], listed

    # Cancel and Escape keep the profile.
    all_of_them = stored()
    window.menu("Delete…")
    window.expect_dialog("Delete Untitled?")
    window.answer(False)
    until("no dialog", lambda: not window.dialog())
    profile_menu(bundler)
    window.menu("Delete…")
    window.expect_dialog("Delete Untitled?")
    window.front()
    window.keys("escape")
    until("no dialog", lambda: not window.dialog())
    stays("the profiles are kept", lambda: stored() == all_of_them)

    profile_menu(bundler)
    window.menu("Delete…")
    window.answer(True)
    equals("the name", name, "Outside copy")
    equals("the profiles", stored, {copy.name: all_of_them[copy.name]})
    profile_menu(bundler)
    window.menu("Delete…")
    window.expect_dialog("Delete Outside copy?")
    window.answer(True)
    window.shows("Drop .wh.cpp files here")
    equals("the profiles", stored, {})
    assert original.read_bytes() == before and picture.is_file() and (folder / "sources" / "relative.wh.cpp").is_file()


def entries(bundler):
    """The names below "Tray icon" in the sidebar, in order, with the members of a combined module after it."""
    names = [item.CurrentName for item in bundler.find("ListItem", inside=bundler.find(id="MenuItemsHost")).matches()]
    return [name for name in dict.fromkeys(names) if name not in ("App", "Tray icon", "Add mods…")]


def arrangement(bundler):
    """The module IDs of the project in order, and the members of each combined module."""
    project = bundler.project()
    return [module["id"] for module in project["modules"]], [group["modules"] for group in project.get("groups", [])]


def three_mods(run, name, **values):
    """A project with the mods First, Second, and Third."""
    folder = run.folder / name.lower()
    folder.mkdir()
    return run.project(name, modules=[{"id": id, "source": str(mod(folder, id, id.title()))} for id in ("first", "second", "third")], **values)


@scenario()
def combine_move_and_separate(run):
    """Combine with, the moves, and Separate change the sidebar and the project alike."""
    bundler = run.bundler(three_mods(run, "Combining"))
    title = lambda: bundler.find("Text", id="PageTitle").name
    button = lambda name: bundler.find("Button", name)

    def expect(names, order, groups):
        equals("the sidebar", lambda: entries(bundler), names)
        equals("the project", lambda: arrangement(bundler), (order, groups))

    bundler.go("First")
    equals("the title", title, "First")
    assert not button("Move up").enabled
    button("Move down").press()
    expect(["Second", "First", "Third"], ["second", "first", "third"], [])
    equals("the title", title, "First")
    button("Move down").press()
    expect(["Second", "Third", "First"], ["second", "third", "first"], [])
    until("no way down from the end", lambda: not button("Move down").enabled)
    button("Move up").press()
    expect(["Second", "First", "Third"], ["second", "first", "third"], [])

    # Combine two that aren't next to each other, and then the last one.
    bundler.go("Third")
    equals("the title", title, "Third")
    button("Combine with").expand()
    assert bundler.window.menu_items() == ["Second", "First"]
    bundler.window.menu("Second")
    expect(["Second & Third", "Second", "Third", "First"], ["second", "third", "first"], [["second", "third"]])
    equals("the title", title, "Second & Third")
    bundler.go("First")
    equals("the title", title, "First")
    button("Combine with").expand()
    bundler.window.menu("Second & Third")
    expect(["Second & Third", "Second", "Third", "First"], ["second", "third", "first"], [["second", "third", "first"]])

    # Move a member on the combined module's page, and on its own.
    equals("the title", title, "Second & Third")
    assert not button("Move up").enabled and not button("Move down").enabled  # It is the only entry.
    assert not button("Move up Second").enabled and not button("Move down First").enabled
    button("Move down Second").press()
    expect(["Second & Third", "Third", "Second", "First"], ["third", "second", "first"], [["third", "second", "first"]])
    bundler.go("First")
    equals("the title", title, "First")
    button("Move up").press()
    expect(["Second & Third", "Third", "First", "Second"], ["third", "first", "second"], [["third", "first", "second"]])

    # Take out one from its page. The others stay together, and move as one.
    button("Separate").press()
    expect(["Second & Third", "Third", "Second", "First"], ["third", "second", "first"], [["third", "second"]])
    bundler.go("Second & Third")
    equals("the title", title, "Second & Third")
    button("Move down").press()
    expect(["First", "Second & Third", "Third", "Second"], ["first", "third", "second"], [["third", "second"]])
    button("Separate").press()
    expect(["First", "Third", "Second"], ["first", "third", "second"], [])
    assert "groups" not in bundler.project()


@scenario()
def separate_and_remove(run):
    """A module that goes takes its tray items and its place in a combined module with it, but not its source file."""
    item = lambda module: {"action": "toggle", "module": module, "label": module}
    file = three_mods(run, "Removing", groups=[{"id": "group:pair", "name": "Pair", "modules": ["first", "second"]}],
                      tray=MENU | {"items": [*map(item, ("group:pair", "first", "second", "third")), {"action": "quit"}],
                                   "menus": {"third": [{"action": "settings"}], "first": [item("second")]}})
    bundler = run.bundler(file)
    sources = {id: file.parent.parent / "removing" / f"{id}.wh.cpp" for id in ("first", "second", "third")}
    targets = lambda: [entry["module"] for entry in bundler.project()["tray"]["items"] if "module" in entry]
    title = lambda: bundler.find("Text", id="PageTitle").name

    # One of two members: the combined module goes too, and only its own item with it.
    bundler.go("Pair")
    equals("the title", title, "Pair")
    bundler.find("Button", "Separate Second").press()
    equals("the project", lambda: arrangement(bundler), (["first", "second", "third"], []))
    equals("the sidebar", lambda: entries(bundler), ["First", "Second", "Third"])
    equals("the tray items", targets, ["first", "second", "third"])

    bundler.go("Second")
    equals("the title", title, "Second")
    bundler.find("Button", "Remove").press()
    equals("the project", lambda: arrangement(bundler), (["first", "third"], []))
    equals("the sidebar", lambda: entries(bundler), ["First", "Third"])
    equals("the tray items", targets, ["first", "third"])
    tray = bundler.project()["tray"]
    assert "second" not in json.dumps(tray) and tray["menus"]["third"] == [{"action": "settings"}], tray

    # A member of a combined module
    bundler.go("Third")
    equals("the title", title, "Third")
    bundler.find("Button", "Combine with").expand()
    bundler.window.menu("First")
    equals("the project", lambda: arrangement(bundler), (["first", "third"], [["first", "third"]]))
    bundler.go("Third")
    equals("the title", title, "Third")
    bundler.find("Button", "Remove").press()
    equals("the project", lambda: arrangement(bundler), (["first"], []))
    equals("the sidebar", lambda: entries(bundler), ["First"])
    equals("the tray items", targets, ["first"])
    assert "third" not in json.dumps(bundler.project()["tray"])

    bundler.go("First")
    equals("the title", title, "First")
    bundler.find("Button", "Remove").press()
    bundler.window.shows("Drop .wh.cpp files here")
    equals("the project", lambda: arrangement(bundler), ([], []))
    until("no sidebar", lambda: not bundler.find(id="MenuItemsHost").exists)
    assert all(source.is_file() for source in sources.values()) and not bundler.find("Button", id="Build").enabled


@scenario()
def locate(run):
    """Locate… finds the other missing mods beside the file, asks before it takes another mod, and refuses one in use."""
    file = three_mods(run, "Locating")
    old, new = file.parent.parent / "locating", run.folder / "locating-new"
    new.mkdir()
    for id in ("first", "second"):
        (old / f"{id}.wh.cpp").rename(new / f"{id}.wh.cpp")
    other = mod(new, "other", "Other")
    bundler = run.bundler(file)
    title = lambda: bundler.find("Text", id="PageTitle").name
    where = lambda: {module["id"]: module["source"] for module in bundler.project()["modules"]}
    before = where()

    def choose(path):
        bundler.find("Button", "Locate…").press_and_go_on()
        bundler.pick(path)
        bundler.window.front()

    bundler.go("first.wh")  # Its name is only known from the source.
    bundler.window.shows("The mod's source file was moved or deleted.")
    assert not bundler.find("Button", id="Build").enabled
    choose(old / "third.wh.cpp")
    bundler.window.shows("That file is already used by Third.")
    assert where() == before
    choose(other)
    bundler.window.expect_dialog("Use a different mod?")
    bundler.window.shows("other.wh.cpp is Other, not first.wh.")
    bundler.window.answer(False)
    until("no dialog", lambda: not bundler.window.dialog())
    stays("the old path", lambda: where() == before)

    choose(new / "first.wh.cpp")
    bundler.window.shows("Also found: Second")
    equals("the sources", where, before | {id: str(new / f"{id}.wh.cpp") for id in ("first", "second")})
    until("no problem", lambda: not any("moved or deleted" in text for text in bundler.window.texts()))

    # Another mod takes the place, once the user confirms it.
    (new / "first.wh.cpp").unlink()
    bundler.window.minimize()
    bundler.window.restore()
    bundler.window.shows("The mod's source file was moved or deleted.")
    choose(other)
    bundler.window.expect_dialog("Use a different mod?")
    bundler.window.answer(True)
    equals("the sources", where, {"other": str(other), "second": str(new / "second.wh.cpp"), "third": before["third"]})
    equals("the sidebar", lambda: entries(bundler), ["Other", "Second", "Third"])
    equals("the title", title, "Other")


def status(bundler):
    return bundler.find("Text", id="Status").name


def start_build(bundler):
    build = bundler.find("Button", id="Build")
    until("Bundle to be enabled", lambda: build.enabled, 20)
    build.press()


def bundle(bundler):
    """Press Bundle, and wait until the app is ready."""
    start_build(bundler)
    bundler.window.shows("Bundle ready", 60)


def contents(folder):
    """Every file in a folder, with what is in it."""
    return {file.relative_to(folder): file.read_bytes() for file in folder.rglob("*") if file.is_file()}


def started_app(run, bundler, *arguments):
    """Start the app that the Bundler made."""
    project = bundler.project()
    app = App(pathlib.Path(project["output"]), project["name"], *arguments)
    run.started.append(app)
    return app


def left_behind(bundler):
    """Work folders of a build beside the output."""
    return [file.name for file in pathlib.Path(bundler.project()["output"]).parent.iterdir() if file.name.startswith(".windstrap-")]


@scenario(limit=150)
def bundle_with_options(run):
    """The order, the layouts, the description, and the export reach the app, and the window can only be looked at while it is built."""
    folder = run.folder / "options"
    folder.mkdir()
    mods = {id: mod(folder, id, id.title(), settings) for id, settings in (("many", groups(*MANY)), ("single", groups(*MANY)), ("paged", groups("A", "B", "C")),
                                                                         ("left", groups("L")), ("right", groups("M")))}
    bundler = run.bundler(run.project("Options", modules=[{"source": str(source)} for source in mods.values()],
                                      groups=[{"id": "group:both", "name": "Both", "modules": ["left", "right"]}]))
    window, button = bundler.window, lambda name: bundler.find("Button", name)
    layout = lambda name: next(module.get("settingsLayout") for module in bundler.project()["modules"] if module["id"] == name)
    choice = bundler.find("ComboBox", "Settings layout")

    bundler.go("Many")
    choice.choose("One page")
    equals("the layout", lambda: layout("many"), "single")
    choice.choose("Automatic")
    equals("the layout", lambda: layout("many"), None)
    bundler.go("Single")
    choice.choose("One page")
    bundler.go("Paged")
    choice.choose("Separate pages")
    equals("the layouts", lambda: [layout("single"), layout("paged")], ["single", "pages"])
    bundler.go("Both")
    choice.choose("Separate pages")
    bundler.find("Edit", "Description").set("Two of a kind.")
    equals("the combined module", lambda: [bundler.project()["groups"][0].get(key) for key in ("settingsLayout", "description")], ["pages", "Two of a kind."])
    button("Move down Left").press()
    equals("the members", lambda: arrangement(bundler)[1], [["right", "left"]])
    button("Move up").press()
    equals("the order", lambda: entries(bundler), ["Many", "Single", "Both", "Right", "Left", "Paged"])
    bundler.go("App")
    bundler.find("Button", id="ExportWindhawk").turn(True)
    equals("the export in the project", lambda: bundler.project().get("exportWindhawk"), True)

    start_build(bundler)
    until("the name of the step", lambda: status(bundler) == "Preparing bundle…" or status(bundler).startswith("Compiling "))
    assert not any(control.enabled for control in (bundler.find("Edit", id="AppName"), button("Profile"), page(bundler, "Add mods…"), bundler.find("Button", id="Build")))
    bundler.go("Paged")
    assert not any(control.enabled for control in (button("Remove"), button("Move up"), bundler.find("Edit", "Name"), choice))
    bundler.go("Tray icon")
    assert not page(bundler, "Add mods…").enabled and not bundler.find("ListItem", "Quit app").enabled
    until("a mod being compiled", lambda: status(bundler).startswith("Compiling "), 20)
    assert button("Cancel").enabled and bundler.find("ProgressBar", id="Progress").exists
    window.shows("Bundle ready", 60)
    equals("the status", lambda: status(bundler), "5 modules")
    assert bundler.find("Text", id="PageTitle").name == "Tray icon" and not button("Cancel").exists and not bundler.find("ProgressBar", id="Progress").exists
    assert all(control.enabled for control in (button("Profile"), page(bundler, "Add mods…"), bundler.find("Button", id="Build"), bundler.find("ListItem", "Quit app")))
    bundler.go("App")
    assert bundler.find("Edit", id="AppName").enabled

    output = pathlib.Path(bundler.project()["output"])
    exported = {file.name for file in contents(output.parent / "out Windhawk")}
    assert {f"{id}.wh.cpp" for id in mods} | {f"{id}.dll" for id in mods} <= exported, exported
    assert sorted(file.name for file in output.parent.iterdir()) == ["Options.json", "out", "out Windhawk"]
    app = started_app(run, bundler)
    settings = app.open_settings()
    names = [item.CurrentName for item in settings.find("ListItem", inside=settings.find(id="MenuItemsHost")).matches()]
    assert [name for name in names if name in ("Many", "Single", "Both", "Paged")] == ["Many", "Single", "Both", "Paged"], names
    settings.shows("Two of a kind.")
    for name, group, text, links in (("Many", "Group A", "Text A", True), ("Single", "Group A", "Text A", False), ("Paged", "Group A", "Text A", True), ("Both", "Group M", "Text M", True)):
        settings.find("ListItem", name, inside=settings.find(id="MenuItemsHost")).select()
        equals("the page", lambda: settings.find("Text", id="ModuleTitle").name, name)
        until("the groups", lambda: settings.find("Button", group).exists)
        assert settings.find("Edit", text).exists != links, name
    assert [text for text in settings.texts() if text in ("Left", "Right")] == ["Right", "Left"], settings.texts()


@scenario(limit=150)
def cancel_and_close(run):
    """Cancel and X while bundling leave the app from before as it was, and nothing else."""
    bundler = run.bundler(run.project("Canceled", modules=[{"source": str(mod(run.folder, "canceled", "Canceled Mod"))}]))
    window, output = bundler.window, bundler.file.parent / "out"
    bundle(bundler)
    before = contents(output)
    compiling = lambda: until("a mod being compiled", lambda: status(bundler).startswith("Compiling "), 20)

    start_build(bundler)
    compiling()
    work, = left_behind(bundler)
    with open(output.parent / work / "portable" / "Canceled.exe", "rb"):  # Cleaning up takes a moment longer this way.
        bundler.find("Button", id="Cancel").press()
        equals("the status", lambda: status(bundler), "Canceling…")
        assert not bundler.find("Button", id="Cancel").enabled
    window.shows("Canceled", 15)
    until("the end of the build", lambda: bundler.find("Button", id="Build").enabled)
    assert contents(output) == before and not left_behind(bundler)
    app = started_app(run, bundler)
    until("the module", lambda: app.state("canceled") == "running", 10)
    app.stop()
    before = contents(output)

    # Stay goes on, also if the build ends while the question is open.
    start_build(bundler)
    compiling()
    window.close()
    window.expect_dialog("Stop bundling?")
    window.shows("Bundle ready", 60)
    assert window.dialog() == "Stop bundling?"
    window.answer(False)
    until("no dialog", lambda: not window.dialog())
    stays("the window is open", lambda: bundler.alive and window.open)

    start_build(bundler)
    compiling()
    window.close()
    window.expect_dialog("Stop bundling?")
    window.answer(True)
    until("the end of the Bundler", lambda: not bundler.alive, 20)
    assert (output / "Canceled.exe").is_file() and not left_behind(bundler)

    # The build ended before the answer.
    bundler = run.bundler(bundler.file)
    start_build(bundler)
    compiling()
    bundler.window.close()
    bundler.window.expect_dialog("Stop bundling?")
    bundler.window.shows("Bundle ready", 60)
    bundler.window.answer(True)
    until("the end of the Bundler", lambda: not bundler.alive)


@scenario(limit=150)
def failed_builds(run):
    """What stops a build is named, and the app from before is unchanged."""
    source = mod(run.folder, "failing", "Failing")
    working = source.read_text(encoding="utf-8")
    bundler = run.bundler(run.project("Failed", modules=[{"source": str(TRAY)}, {"source": str(source)}]))
    window, output = bundler.window, bundler.file.parent / "out"
    bundle(bundler)
    (output / "mine.txt").write_text("Mine", encoding="utf-8")
    (output / "Renamed.exe").write_text("Mine too", encoding="utf-8")
    before = contents(output)

    source.write_text(working + "\nint broken = missing_name;\n", encoding="utf-8")
    start_build(bundler)
    window.shows("failing.wh.cpp: Clang compilation failed for x64", 60)
    assert bundler.find("Text", id="PageTitle").name == "Failing" and bundler.find("Button", "View build log").enabled
    item = page(bundler, "Failing")
    assert item.help == "failing.wh.cpp: Clang compilation failed for x64" and not page(bundler, "Tray Menu Test").help, item.help
    assert contents(output) == before and not left_behind(bundler)
    logs = run.copied / "data" / "build-logs" / bundler.project()["appId"]
    assert any("missing_name" in log.read_text(encoding="utf-8", errors="replace") for log in logs.glob("*.log"))
    window.minimize()
    source.write_text(working, encoding="utf-8")
    window.restore()
    until("no mark", lambda: not item.help)
    until("no problem", lambda: not any("Clang" in text for text in window.texts()))

    # A file of the user is where the app's own has to go.
    bundler.go("App")
    name = bundler.find("Edit", id="AppName")
    name.set("Renamed")
    start_build(bundler)
    window.shows("Bundle would overwrite your file: Renamed.exe", 60)
    assert contents(output) == before and not left_behind(bundler)
    name.set("Failed")

    lock = kernel32.CreateMutexW(None, True, f"Local\\WindhawkToolModKit.Build.{bundler.project()['appId']}")
    try:
        start_build(bundler)
        window.shows("A build for this app is already running", 20)
    finally:
        kernel32.ReleaseMutex(C.c_void_p(lock))
        kernel32.CloseHandle(C.c_void_p(lock))
    with unwritable(output.parent):
        start_build(bundler)
        until("the reason", lambda: any("Access is denied" in text for text in window.texts()), 20)
        until("the end of the build", lambda: bundler.find("Button", id="Build").enabled)
    assert contents(output) == before and not left_behind(bundler)
    bundle(bundler)
    assert (output / "mine.txt").read_text(encoding="utf-8") == "Mine" and (output / "Renamed.exe").read_text(encoding="utf-8") == "Mine too"


@scenario(limit=150)
def bundle_a_running_app(run):
    """Quit app and bundle ends the app first, and respects the answer about unsaved edits."""
    bundler = run.bundler(run.project("Busy", modules=[{"source": str(mod(run.folder, "busy", "Busy Mod", EDITORS))}]))
    window, output = bundler.window, bundler.file.parent / "out"
    bundle(bundler)
    app = started_app(run, bundler)
    until("the module", lambda: app.state("busy") == "running", 10)
    executable = lambda: (output / "app/resources/app-catalog.json").stat().st_mtime_ns
    first = executable()
    start_build(bundler)
    window.shows("The app is running.", 20)
    stays("the app is running", lambda: app.alive and executable() == first)
    quit = bundler.find("Button", "Quit app and bundle")
    quit.press()
    window.shows("Bundle ready", 60)
    assert not app.alive and executable() != first
    second = executable()

    app = started_app(run, bundler)
    settings = app.open_settings()
    settings.find("Edit", "Color").set("UNSAVED")
    until("the edit", lambda: settings.find("Text", id="Status").name == "Unsaved changes")
    start_build(bundler)
    window.shows("The app is running.", 20)
    quit.press()
    settings.expect_dialog("Quit Busy?")
    settings.answer(False)
    window.shows("The app is still running.", 20)
    assert app.alive and settings.find("Edit", "Color").value == "UNSAVED" and executable() == second and not left_behind(bundler)
    start_build(bundler)
    window.shows("The app is running.", 20)
    quit.press()
    settings.expect_dialog("Quit Busy?")
    settings.answer(True)
    window.shows("Bundle ready", 60)
    assert not app.alive and executable() != second


@scenario()
def system_process(run):
    """A mod for a process of Windows is marked until the app requires administrator privileges."""
    source = mod(run.folder, "system", "System Mod", include="dwm.exe")
    bundler = run.bundler(run.project("System", modules=[{"source": str(TRAY)}, {"source": str(source)}]))
    window, note = bundler.window, bundler.find("Text", id="AdministratorNote")
    item, warning = page(bundler, "System Mod"), "Loading this mod into dwm.exe requires administrator privileges."
    equals("the note", lambda: note.name, "Required by System Mod")
    equals("the mark", lambda: item.help, "Loading into dwm.exe requires administrator privileges")
    bundle(bundler)
    window.shows("Bundle ready, but System Mod requires administrator privileges.")

    bundler.go("System Mod")
    window.shows(warning)
    bundler.find("Button", "Turn on").press()
    until("no warning", lambda: warning not in window.texts() and not item.help)
    assert bundler.project()["administrator"] is True
    bundler.go("App")
    switch = bundler.find("Button", id="Administrator")
    assert switch.on and note.name == "Required by System Mod"
    switch.turn(False)
    equals("the mark", lambda: item.help, "Loading into dwm.exe requires administrator privileges")
    bundler.go("System Mod")
    window.shows(warning)
    bundler.find("Button", "Remove").press()
    bundler.go("App")
    until("no note", lambda: not note.exists)


@scenario()
def notices(run):
    """Closing a notice leaves no gap, and the next one is shown again."""
    text = run.folder / "text.txt"
    text.write_text("Not a mod.", encoding="utf-8")
    bundler = run.bundler(run.project("Notices", modules=[{"source": str(TRAY)}]))
    height = lambda: bundler.find(id="PageScroll").area[3]
    before = height()
    for _ in range(2):
        add(bundler, text)
        bundler.window.shows("text.txt isn't a .wh.cpp file.")
        until("less room for the page", lambda: height() < before)
        bundler.find("Button", "Close", inside=bundler.find(id="Notice")).press()
        equals("the end of the page", height, before)
        assert not any("text.txt" in shown for shown in bundler.window.texts())
