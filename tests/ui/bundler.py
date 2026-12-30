"""Scenarios for the Bundler."""

import json
import os
import pathlib
import shutil
import stat
import struct
import subprocess
import uuid

from . import driver
from .apps import EDITORS, FIXTURES, MANY, MENU, groups, mod
from .driver import C, ROOT, W, App, DragSource, equals, explorer_shows, kernel32, picture, pipeline, runtime, stays, until, unwritable, user32, write_picture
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


def project_menu(bundler):
    """Open the project menu, and return its labels."""
    bundler.find("Button", starts="Project: ").expand()
    return bundler.window.menu_items()


@scenario()
def projects(run):
    """The project menu lists projects and marks and opens them, and the last one opens again at the next start."""
    source = mod(run.folder, "profiled", "Profiled")
    first, second = run.saved_projects("Alpha", "Beta", modules=[{"source": str(TRAY)}])
    data = first.parent
    output = str(run.folder / "beta")
    write_json(second, json.loads(second.read_text(encoding="utf-8")) | {"modules": [{"source": str(source)}], "administrator": True, "exportWindhawk": True, "customOutput": True, "output": output})
    damaged = data / "project-damaged.json"
    damaged.write_text('{"version": 1, "name": "Gam', encoding="utf-8")
    contents = {file: file.read_bytes() for file in (first, damaged)}
    bundler = run.bundler()
    name = lambda: bundler.find("Edit", id="AppName").value
    equals("the name", name, "Alpha")
    listed = project_menu(bundler)
    assert listed == ["Alpha", "Beta", "project-damaged.json (damaged)", "New project", "Duplicate", "Delete…"], listed
    marked = lambda: [item for item in listed[:3] if bundler.find("MenuItem", item).on]
    assert marked() == ["Alpha"], marked()

    # A damaged one leaves the current one open, and isn't changed.
    bundler.window.menu("project-damaged.json (damaged)")
    bundler.window.shows("Could not open project-damaged.json. The file is damaged.")
    equals("the name", name, "Alpha")
    assert damaged.read_bytes() == contents[damaged] and first.read_bytes() == contents[first]

    project_menu(bundler)
    bundler.window.menu("Beta")
    equals("the name", name, "Beta")

    def opened():
        equals("the name", name, "Beta")
        assert page(bundler, "Profiled").exists and [bundler.find("Button", id=id).on for id in ("Administrator", "Arm64", "ExportWindhawk")] == [True, False, True]
        assert bundler.find("Edit", id="Output").value == output
        project_menu(bundler)
        assert marked() == ["Beta"], marked()
    opened()
    bundler.stop()
    bundler = run.bundler()
    opened()


@scenario()
def damaged_at_the_start(run):
    """A damaged project from the command line, and a damaged last project, are named and left alone, and an empty project opens instead."""
    damaged, = run.saved_projects("Broken")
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
        # What is changed now goes to a project of its own.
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
    """New project and Duplicate make projects of their own, also from a project in another folder, and Delete… removes only the open one."""
    run.saved_projects()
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

    project_menu(bundler)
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

    listed = project_menu(bundler)
    assert "Outside copy" in listed and "Delete…" in listed, listed
    window.menu("New project")
    window.shows("Drop .wh.cpp files here")
    equals("the projects", lambda: len(stored()), 2)
    fresh, = [file for file in data.glob("project*.json") if file != copy]
    empty = json.loads(fresh.read_text(encoding="utf-8"))
    assert empty["modules"] == [] and empty["appId"] not in (project["appId"], json.loads(before)["appId"]), empty
    listed = project_menu(bundler)
    assert listed == ["Outside copy", "Untitled", "New project", "Duplicate", "Delete…"], listed

    # Cancel and Escape keep the project.
    all_of_them = stored()
    window.menu("Delete…")
    window.expect_dialog("Delete Untitled?")
    window.answer(False)
    until("no dialog", lambda: not window.dialog())
    project_menu(bundler)
    window.menu("Delete…")
    window.expect_dialog("Delete Untitled?")
    window.front()
    window.keys("escape")
    until("no dialog", lambda: not window.dialog())
    stays("the projects are kept", lambda: stored() == all_of_them)

    project_menu(bundler)
    window.menu("Delete…")
    window.answer(True)
    equals("the name", name, "Outside copy")
    equals("the projects", stored, {copy.name: all_of_them[copy.name]})
    project_menu(bundler)
    window.menu("Delete…")
    window.expect_dialog("Delete Outside copy?")
    window.answer(True)
    window.shows("Drop .wh.cpp files here")
    equals("the projects", stored, {})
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
    bundler.find("Button", id="CreateZip").turn(True)
    version = bundler.find("Edit", id="AppVersion")
    version.set("1:4")
    until("what is wrong with the version", lambda: status(bundler) == "Enter a valid version" and bundler.find("Text", id="VersionFeedback").exists)
    version.set(" 1.4 ")
    equals("the options in the project", lambda: [bundler.project().get(key) for key in ("zip", "appVersion")], [True, "1.4"])
    assert not bundler.find("Text", id="VersionFeedback").exists

    start_build(bundler)
    until("the name of the step", lambda: status(bundler) == "Preparing bundle…" or status(bundler).startswith("Compiling "))
    assert not any(control.enabled for control in (bundler.find("Edit", id="AppName"), bundler.find("Button", starts="Project: "), page(bundler, "Add mods…"), bundler.find("Button", id="Build")))
    bundler.go("Paged")
    assert not any(control.enabled for control in (button("Remove"), button("Move up"), bundler.find("Edit", "Name"), choice))
    bundler.go("Tray icon")
    assert not page(bundler, "Add mods…").enabled and not bundler.find("ListItem", "Quit app").enabled
    until("a mod being compiled", lambda: status(bundler).startswith("Compiling "), 20)
    assert button("Cancel").enabled and bundler.find("ProgressBar", id="Progress").exists
    window.shows("Bundle ready", 60)
    equals("the status", lambda: status(bundler), "5 modules")
    assert bundler.find("Text", id="PageTitle").name == "Tray icon" and not button("Cancel").exists and not bundler.find("ProgressBar", id="Progress").exists
    assert all(control.enabled for control in (bundler.find("Button", starts="Project: "), page(bundler, "Add mods…"), bundler.find("Button", id="Build"), bundler.find("ListItem", "Quit app")))
    bundler.go("App")
    assert bundler.find("Edit", id="AppName").enabled

    output = pathlib.Path(bundler.project()["output"])
    exported = {file.name for file in contents(output.parent / "out Windhawk")}
    assert {f"{id}.wh.cpp" for id in mods} | {f"{id}.dll" for id in mods} <= exported, exported
    assert sorted(file.name for file in output.parent.iterdir()) == ["Options.json", "out", "out Windhawk"]
    assert [file.name for file in output.glob("*.zip")] == [f"{bundler.project()['name']} 1.4.zip"]
    start_build(bundler)
    window.shows("Bundle ready. The version is still 1.4.", 60)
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

    # Keep bundling goes on, also if the build ends while the question is open.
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
def files_in_use(run):
    """A zip that another program has open stops the build before anything is changed. Files of the earlier build that are in use don't, and go with a later one."""
    bundler = run.bundler(run.project("Used", modules=[{"source": str(mod(run.folder, "used", "Used Mod"))}], zip=True, appVersion="1.0"))
    window, output = bundler.window, bundler.file.parent / "out"
    zips = lambda: sorted(file.name for file in output.glob("*.zip"))
    bundle(bundler)
    first, archive = pipeline.app_folder(output), output / "Used 1.0.zip"
    (output / "mine.zip").write_text("Mine", encoding="utf-8")
    before = contents(output)
    with archive.open("rb"):  # Python doesn't let others replace it meanwhile.
        start_build(bundler)
        window.shows(f"Cannot write {archive}. Close programs that use it", 60)
        until("the end of the build", lambda: bundler.find("Button", id="Build").enabled)
        assert contents(output) == before and not left_behind(bundler)

    bundler.find("Edit", id="AppVersion").set("1.1")
    library = first / "engine/1/64/windhawk.dll"
    with library.open("rb"):
        bundle(bundler)
        assert library.exists() and len(list((output / "app").iterdir())) == 2 and zips() == ["Used 1.1.zip", "mine.zip"]
        app = started_app(run, bundler)
        until("the module", lambda: app.state("used") == "running", 10)
        app.stop()
    bundler.find("Button", id="CreateZip").turn(False)
    start_build(bundler)
    until("the build", lambda: status(bundler).startswith("Compiling "), 20)
    window.shows("Bundle ready", 60)
    assert not first.exists() and pipeline.app_folder(output) and zips() == ["mine.zip"]


@scenario(limit=120)
def damaged_icon_of_a_module(run):
    """If the icon of a module can't be read any more, the build stops and names it, and the app from before is unchanged."""
    folder = run.folder / "damaged-icons"
    pictures(folder)
    bundler = run.bundler(run.project("Damaged", modules=[{"source": str(TRAY), "icon": str(folder / "green.png")}]))
    output = bundler.file.parent / "out"
    bundle(bundler)
    before = contents(output)
    (folder / "green.png").write_bytes(b"not a picture")
    start_build(bundler)
    bundler.window.shows("Could not convert the icon green.png", 60)
    until("the end of the build", lambda: bundler.find("Button", id="Build").enabled)
    assert contents(output) == before and not left_behind(bundler)


@scenario(limit=150)
def bundle_a_running_app(run):
    """Quit app and bundle ends the app first, and respects the answer about unsaved edits."""
    bundler = run.bundler(run.project("Busy", modules=[{"source": str(mod(run.folder, "busy", "Busy Mod", EDITORS))}]))
    window, output = bundler.window, bundler.file.parent / "out"
    bundle(bundler)
    app = started_app(run, bundler)
    until("the module", lambda: app.state("busy") == "running", 10)
    executable = lambda: pipeline.app_folder(output).name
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
def parts_of_windhawk(run):
    """The page of a mod that uses Windhawk's own settings or programs says so. One that only knows their names doesn't."""
    uses = {"key": r'L"SOFTWARE\\Windhawk\\Engine\\Mods\\" WH_MOD_ID', "ini": r'L"\\windhawk.ini"', "program": r'folder + L"\\Windhawk.exe"',
            "name": 'L"windhawk.exe"', "own": r'L"Software\\Windhawk_Mine"', "comment": 'L"" // See SOFTWARE\\Windhawk\\Engine'}
    sources = [mod(run.folder, id, id.title(), include="notepad.exe", body=f"#include <string>\nstd::wstring folder;\nauto value = std::wstring() + {code}\n;\n"
                   "BOOL Wh_ModInit() { return TRUE; }\n") for id, code in uses.items()]
    bundler = run.bundler(run.project("Parts", modules=[{"source": str(source)} for source in sources]))
    note = "This mod refers to Windhawk's own settings or programs. Some features may not work in the app, or may change an installed Windhawk."
    found = []
    for id in uses:
        bundler.go(id.title())
        bundler.window.shows("Settings preview")
        found.append(note in bundler.window.texts())
    assert found == [True, True, True, False, False, False], found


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


@scenario(limit=150)
def changes_that_cant_be_saved(run):
    """Every kind of change says that it wasn't saved and why. The Bundler goes on, and saves them all once it can."""
    images = run.folder / "unsaved-icons"
    pictures(images)
    file = three_mods(run, "Unsaved", tray=MENU)
    fourth = mod(run.folder, "fourth", "Fourth")
    (run.bundler_kit() / "data" / "compiler.json").unlink(missing_ok=True)
    bundler = run.bundler(file)
    window, notice = bundler.window, bundler.find(id="Notice")
    button = lambda name: bundler.find("Button", name)
    until("a compiler", lambda: button("Bundle").enabled, 20)
    before = file.read_bytes()

    def fails(what, change):
        change()
        until(f"the notice about {what}", lambda: any(text.startswith(f"Could not save your changes. Cannot write {file}") for text in window.texts()), 20)
        assert file.read_bytes() == before and bundler.alive, what
        bundler.find("Button", "Close", inside=notice).press()
        until("no notice", lambda: not any("Could not save" in text for text in window.texts()))

    def pick(open_picker, path):
        open_picker()
        bundler.pick(path)
        window.front()

    def from_menu(name, item):
        button(name).expand()
        window.menu(item)

    file.chmod(stat.S_IREAD)
    try:
        fails("a switch, with a file that is read-only", lambda: bundler.find("Button", id="Administrator").turn(True))
    finally:
        file.chmod(stat.S_IREAD | stat.S_IWRITE)
    with unwritable(file.parent):
        fails("the name", lambda: bundler.find("Edit", id="AppName").set("Renamed"))
        fails("the icon", lambda: pick(bundler.find("Button", id="ChooseIcon").press_and_go_on, images / "red.svg"))
        fails("ARM64", lambda: bundler.find("Button", id="Arm64").turn(True))
        fails("the export", lambda: bundler.find("Button", id="ExportWindhawk").turn(True))
        fails("the output folder", lambda: bundler.find("Edit", id="Output").set(str(run.folder / "elsewhere")))
        bundler.go("First")
        fails("the order", button("Move down").press)
        fails("a module's name", lambda: bundler.find("Edit", "Name").set("Mine"))
        fails("a combined module", lambda: from_menu("Combine with", "Third"))
        fails("the description", lambda: bundler.find("Edit", "Description").set("Both"))
        fails("the layout", lambda: bundler.find("ComboBox", "Settings layout").choose("Separate pages"))
        fails("a separated module", button("Separate").press)
        bundler.go("Second")
        fails("a removed module", button("Remove").press)
        fails("an added module", lambda: add(bundler, fourth))
        tray = Tray(bundler)
        fails("the tray menu", tray.action("Separator").click)
        assert file.read_bytes() == before and [other.name for other in file.parent.iterdir()] == [file.name]
    tray.icon("Renamed").click()  # Its options instead of those of the new item
    tray.option("Left click").choose("Do nothing")
    until("the saved changes", lambda: file.read_bytes() != before)
    project = bundler.project()
    assert project["administrator"] and project["arm64"] and project["exportWindhawk"] and project["name"] == "Renamed" and project["output"] == str(run.folder / "elsewhere"), project
    assert project["icon"] == str(images / "red.svg") and sorted(module["id"] for module in project["modules"]) == ["first", "fourth", "third"], project
    assert any(module.get("name") == "Mine" for module in project["modules"]) and not project.get("groups"), project
    assert project["tray"]["leftClick"] == "none" and "separator" in [item["action"] for item in project["tray"]["items"]], project
    assert not any("Could not save" in text for text in window.texts())


@scenario()
def folder_that_cannot_be_written(run):
    """Windstrap in a folder where it can't create its data says so at the start, and goes on."""
    run.saved_projects()
    kit = run.copied
    (kit / "data").rmdir()
    with unwritable(kit):
        bundler = run.bundler()
        bundler.window.shows("Windstrap can't save changes in its folder. Move it to another one.")
        bundler.window.shows("Drop .wh.cpp files here")
        add(bundler, mod(run.folder, "unwritten", "Unwritten"))
        until("the new module", lambda: page(bundler, "Unwritten").exists)
        until("the reason", lambda: any(text.startswith("Could not save your changes. Cannot write ") for text in bundler.window.texts()))
        assert bundler.alive and not (kit / "data").exists()
        bundler.stop()
    bundler = run.bundler()
    bundler.window.shows("Drop .wh.cpp files here")
    assert (kit / "data").is_dir() and not any("can't save" in text for text in bundler.window.texts())


@scenario(limit=120)
def drop_files(run):
    """Files dropped on any page are added as with Add mods…, but not while bundling."""
    folder = run.folder / "drop"
    folder.mkdir()
    names = ("One", "Two", "Three", "Four", "Five")
    files = [mod(folder, name.lower(), name) for name in names]
    text = folder / "notes.txt"
    text.write_text("Not a mod.", encoding="utf-8")
    bundler = run.bundler(run.project("Dropped", tray=MENU))
    window, title = bundler.window, lambda: bundler.find("Text", id="PageTitle").name

    def drop(*files, on=None, over="1"):  # 1: a copy
        """Drag files from the lower left of the window to the middle of a control, or of the window. Returns whether it took them."""
        window.front()
        left, top, right, bottom = on.area if on else frame()
        source = DragSource(window, frame()[0] + 40, frame()[3] - 90, *files)
        run.started.append(source)
        try:
            return source.drag((left + right) // 2, (top + bottom) // 2, over)
        finally:
            source.stop()

    def frame():
        area = W.RECT()
        user32.GetWindowRect(C.c_void_p(window.handle), C.byref(area))
        return area.left, area.top, area.right, area.bottom

    assert drop(files[0], files[1])  # On the empty window
    equals("the modules", lambda: sorted(named(bundler)), ["one.wh.cpp", "two.wh.cpp"])
    until("the page of a new module", lambda: title() in ("One", "Two"))
    assert drop(files[2])  # On a module's page
    equals("the page", title, "Three")
    bundler.go("App")
    assert drop(text, files[3])
    window.shows("notes.txt isn't a .wh.cpp file.")
    equals("the page", title, "Four")
    bundler.go("Tray icon")
    assert drop(files[4], on=bundler.find("List", "Menu preview"))
    equals("the page", title, "Five")
    equals("the modules", lambda: sorted(named(bundler)), sorted(file.name for file in files))
    assert drop(files[0])
    window.shows("One is already in this app.")

    before = bundler.project()["modules"]
    start_build(bundler)
    cancel = bundler.find("Button", id="Cancel")
    until("the build", lambda: cancel.exists)
    assert not drop(mod(folder, "late", "Late"), over="0")
    assert cancel.exists, "The build was over before the files were dropped"
    cancel.press()
    until("the end of the build", lambda: bundler.find("Button", id="Build").exists, 20)
    assert bundler.project()["modules"] == before


def color_in(handle, area, wanted):
    """How many pixels of a window have this color in an area of the screen."""
    left, top, right, bottom = area
    frame = W.RECT()
    user32.GetWindowRect(C.c_void_p(handle), C.byref(frame))
    width, height, pixels = picture(handle)
    close = lambda at: all(abs(pixels[at + 2 - channel] - wanted[channel]) < 40 for channel in range(3))
    scale = width / (frame.right - frame.left)  # The picture is in real pixels.
    return sum(close((int((y - frame.top) * scale) * width + int((x - frame.left) * scale)) * 4) for y in range(top, bottom) for x in range(left, right))


def color_near(window, control, wanted):
    """How many pixels of this color are in the 60 pixels to the left of a control."""
    left, top, _, bottom = control.area
    return color_in(window.handle, (left - 60, top - 8, left, bottom + 8), wanted)


def pictures(folder):
    """A red SVG, a green PNG, a blue ICO, and a damaged PNG."""
    folder.mkdir()
    (folder / "red.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><rect width="16" height="16" fill="#f00"/></svg>', encoding="utf-8")
    write_picture(folder / "green.png", 64, 64, b"\0\xff\0\0" * 64 * 64)
    write_picture(folder / "blue.png", 64, 64, b"\xff\0\0\0" * 64 * 64)
    image = (folder / "blue.png").read_bytes()
    (folder / "blue.ico").write_bytes(struct.pack("<HHHBBBBHHII", 0, 1, 1, 64, 64, 0, 0, 1, 24, len(image), 22) + image)
    (folder / "damaged.png").write_bytes(b"not a picture")
    return {"red.svg": (255, 0, 0), "green.png": (0, 255, 0), "blue.ico": (0, 0, 255)}


def reopen(window):
    """What makes the Bundler look at the files again."""
    window.minimize()
    window.restore()


@scenario()
def app_name(run):
    """The name is saved as typed, the Project button and the default output folder follow it, and one that can't be a file name is explained."""
    file, = run.saved_projects("Before", modules=[{"source": str(TRAY)}], customOutput=False)
    bundler = run.bundler()
    bundler.file = file
    window, name, output = bundler.window, bundler.find("Edit", id="AppName"), bundler.find("Edit", id="Output")
    caption = lambda: bundler.find("Button", starts="Project: ").name.removeprefix("Project: ")
    folder = lambda: output.value.rsplit("\\", 2)[1:]
    problem = "A name can't contain \\ / : * ? \" < > | or end with a space or period."
    build = bundler.find("Button", id="Build")
    until("a compiler", lambda: build.enabled, 20)

    window.replace(name, "My app")
    equals("the name in the project", lambda: bundler.project()["name"], "My app")
    equals("the caption of the button", caption, "My app")
    equals("the output folder", folder, ["Windstrap Bundles", "My app"])
    assert build.enabled and problem not in window.texts()
    window.type(" ")  # On its way to the next word.
    equals("the status", lambda: status(bundler), "Enter a valid app name")
    stays("no problem while typing", lambda: problem not in window.texts() and not build.enabled)
    window.keys("tab")
    window.shows(problem)
    window.replace(name, "One.")
    window.keys("tab")
    window.shows(problem)
    assert bundler.project()["name"] == "One." and not build.enabled
    window.replace(name, "One: two")
    window.shows(problem)
    assert name.focused and status(bundler) == "Enter a valid app name" and not build.enabled

    window.keys("ctrl+a", "delete")
    equals("the status", lambda: status(bundler), "Enter an app name")
    assert problem not in window.texts() and not build.enabled and caption() == "Untitled"
    window.keys("tab")
    equals("the name", lambda: name.value, "Tray Menu Test")
    equals("the name in the project", lambda: (bundler.project()["name"], bundler.project()["customName"]), ("Tray Menu Test", False))
    equals("the caption of the button", caption, "Tray Menu Test")
    equals("the output folder", folder, ["Windstrap Bundles", "Tray Menu Test"])
    until("Bundle to be enabled", lambda: build.enabled)


@scenario()
def app_icon(run):
    """The app's icon can be an SVG, PNG, or ICO file, a damaged one changes nothing, and a missing one is named until it is back."""
    folder = run.folder / "app-icons"
    colors = pictures(folder)
    bundler = run.bundler(run.project("Icon", modules=[{"source": str(TRAY)}]))
    window, caption, reset = bundler.window, bundler.find("Text", id="IconLabel"), bundler.find("Button", id="ResetIcon")
    build, lost = bundler.find("Button", id="Build"), "The file was moved or deleted."
    until("a compiler", lambda: build.enabled, 20)
    assert caption.name == "Default icon" and not reset.enabled

    def choose(file):
        bundler.find("Button", id="ChooseIcon").press_and_go_on()
        bundler.pick(folder / file)
        window.front()
    for file, color in colors.items():
        choose(file)
        equals("the caption", lambda: caption.name, file)
        equals("the icon in the project", lambda: bundler.project().get("icon"), str(folder / file))
        until("the picture", lambda: color_near(window, caption, color) > 100)
        assert reset.enabled
    choose("damaged.png")
    window.shows("Could not open damaged.png.")
    assert caption.name == "blue.ico" and bundler.project()["icon"] == str(folder / "blue.ico") and color_near(window, caption, colors["blue.ico"]) > 100

    (folder / "blue.ico").rename(folder / "away.ico")
    reopen(window)
    window.shows(lost)
    equals("the status", lambda: status(bundler), "The app icon is missing")
    assert not build.enabled and page(bundler, "App").help == "The app icon is missing"
    (folder / "away.ico").rename(folder / "blue.ico")
    reopen(window)
    until("the picture", lambda: color_near(window, caption, colors["blue.ico"]) > 100 and lost not in window.texts() and build.enabled)

    (folder / "blue.ico").unlink()
    bundler.stop()
    bundler = run.bundler(bundler.file)  # It went while the project was closed.
    window, caption, reset, build = bundler.window, bundler.find("Text", id="IconLabel"), bundler.find("Button", id="ResetIcon"), bundler.find("Button", id="Build")
    window.shows(lost)
    equals("the status", lambda: status(bundler), "The app icon is missing")
    choose("green.png")
    until("another icon", lambda: lost not in window.texts() and color_near(window, caption, colors["green.png"]) > 100)
    until("Bundle to be enabled", lambda: build.enabled, 20)
    reset.press()
    equals("the caption", lambda: caption.name, "Default icon")
    until("the default icon", lambda: not color_near(window, caption, colors["green.png"]) and not reset.enabled)
    assert "icon" not in bundler.project()


@scenario()
def icons_of_projects(run):
    """The Project button and the project menu show the icon of a project beside its name, and follow a change on the App page."""
    folder = run.folder / "project-icons"
    colors = pictures(folder)
    first, second = run.saved_projects("First", "Second", modules=[{"source": str(TRAY)}])
    pipeline.write_json(first, json.loads(first.read_text(encoding="utf-8")) | {"icon": str(folder / "red.svg")})
    bundler = run.bundler()
    bundler.file = first
    window, button, reset = bundler.window, bundler.find("Button", starts="Project: "), bundler.find("Button", id="ResetIcon")
    in_button = lambda file: color_in(window.handle, button.area, colors[file]) > 60

    def in_menu(name, file):
        area = bundler.find("MenuItem", name).area
        middle = W.POINT((area[0] + area[2]) // 2, (area[1] + area[3]) // 2)
        return color_in(user32.GetAncestor(user32.WindowFromPoint(middle), 2), area, colors[file]) > 60

    def check(file):
        until("the icon in the title bar", lambda: in_button(file))
        window.front()
        project_menu(bundler)
        until("the icon in the menu", lambda: in_menu("First", file))
        assert not any(in_menu("Second", other) for other in colors)
        window.keys("escape")
        until("a closed menu", lambda: not bundler.find("Menu").exists)
    equals("the project", lambda: button.name, "Project: First")
    check("red.svg")
    bundler.find("Button", id="ChooseIcon").press_and_go_on()
    bundler.pick(folder / "green.png")
    check("green.png")
    assert not in_button("red.svg")
    reset.press()
    until("no icon", lambda: not any(in_button(file) for file in colors))


@scenario()
def home_background(run):
    """The Home page background: none, the wallpaper, or a picture. Only apps with a Home page have one."""
    folder = run.folder / "backgrounds"
    colors = pictures(folder)
    bundler = run.bundler(run.project("Background", modules=[{"source": str(TRAY)}, {"source": str(mod(folder, "other", "Other"))}]))
    window, control, preview = bundler.window, bundler.find("ComboBox", id="Backdrop"), bundler.find(id="BackdropPreview")
    build, lost = bundler.find("Button", id="Build"), "The file was moved or deleted."
    until("a compiler", lambda: build.enabled, 20)
    chosen = lambda: control.read("choice", lambda element: control.need(element, "Selection").GetCurrentSelection().GetElement(0).CurrentName)
    assert chosen() == "None" and not preview.exists

    def choose(item, file=None):
        control.expand()
        bundler.find("ListItem", item, inside=control).select()
        if file:
            bundler.pick(folder / file)
    choose("Live wallpaper")
    equals("the choice", chosen, "Live wallpaper")
    equals("the background in the project", lambda: bundler.project().get("backdrop"), "wallpaper")
    until("the small picture", lambda: preview.exists)
    # With the list closed, the arrow keys stop at the last choice that isn't a command.
    picker = lambda: runtime.windows(window.pid, "#32770")
    window.front()
    control.focus()
    window.keys("down")
    stays("no file picker", lambda: not picker(), 1)
    equals("the choice", chosen, "Live wallpaper")
    control.expand()
    window.keys("down", "enter")
    user32.PostMessageW(window.wait_for_picker(), 0x111, 2, 0)  # Cancel
    until("a closed file picker", lambda: not picker(), 10)
    equals("the choice", chosen, "Live wallpaper")
    choose("Image…", "green.png")
    equals("the choice", chosen, "green.png")
    equals("the background in the project", lambda: bundler.project().get("backdrop"), str(folder / "green.png"))
    until("the small picture", lambda: color_near(window, control, colors["green.png"]) > 200)
    choose("Image…")
    user32.PostMessageW(window.wait_for_picker(), 0x111, 2, 0)  # Cancel
    until("a closed file picker", lambda: not runtime.windows(window.pid, "#32770"), 10)
    equals("the choice", chosen, "green.png")
    choose("Image…", "damaged.png")
    window.shows("Could not open damaged.png.")
    assert chosen() == "green.png" and bundler.project()["backdrop"] == str(folder / "green.png")

    (folder / "green.png").rename(folder / "away.png")
    reopen(window)
    window.shows(lost)
    equals("the status", lambda: status(bundler), "The Home page background is missing")
    assert not build.enabled and not preview.exists
    (folder / "away.png").rename(folder / "green.png")
    reopen(window)
    until("the small picture", lambda: preview.exists and lost not in window.texts() and build.enabled)
    (folder / "green.png").unlink()
    bundler.stop()
    bundler = run.bundler(bundler.file)  # It went while the project was closed.
    window, control, preview, build = bundler.window, bundler.find("ComboBox", id="Backdrop"), bundler.find(id="BackdropPreview"), bundler.find("Button", id="Build")
    window.shows(lost)
    equals("the status", lambda: status(bundler), "The Home page background is missing")
    choose("Image…", "blue.png")
    until("another picture", lambda: lost not in window.texts() and color_near(window, control, (0, 0, 255)) > 200)
    until("Bundle to be enabled", lambda: build.enabled, 20)
    choose("None")
    equals("the choice", chosen, "None")
    until("no small picture", lambda: not preview.exists)
    assert "backdrop" not in bundler.project()

    bundler.go("Other")
    bundler.find("Button", "Remove").press()
    bundler.go("App")
    until("no card", lambda: not control.exists)


@scenario()
def output_folder(run):
    """An output folder that can't be used is explained below the box, and Browse… and Reset find one that can."""
    used, empty, file = run.folder / "used", run.folder / "empty", run.folder / "file.txt"
    used.mkdir()
    empty.mkdir()
    (used / "mine.txt").write_text("Mine", encoding="utf-8")
    file.write_text("Mine", encoding="utf-8")
    bundler = run.bundler(run.project("Output", modules=[{"source": str(TRAY)}]))
    window, output, reset, build = bundler.window, bundler.find("Edit", id="Output"), bundler.find("Button", id="ResetOutput"), bundler.find("Button", id="Build")
    until("a compiler", lambda: build.enabled, 20)
    for path, reason in ((used.drive + "\\", "Choose a folder below the drive root."), (file, "Choose a regular folder: "), (used, "This folder already has other files: ")):
        window.replace(output, str(path))
        equals("the folder in the project", lambda: bundler.project()["output"], str(path))
        stays("no problem while typing", lambda: reason not in " ".join(window.texts()), 0.3)
        window.keys("tab")
        equals("the reason", lambda: bundler.find("Text", id="OutputFeedback").name, reason + (str(path) if reason.endswith(" ") else ""))
        equals("the status", lambda: status(bundler), "Choose another output folder")
        assert not build.enabled and reset.enabled
    assert contents(used) == {pathlib.Path("mine.txt"): b"Mine"} and file.read_text(encoding="utf-8") == "Mine"

    def browse(folder):
        bundler.find("Button", id="Browse").press_and_go_on()
        bundler.pick(folder)
        window.front()
    for folder, wanted in ((used, used / "Output"), (empty, empty)):
        browse(folder)
        equals("the output folder", lambda: output.value, str(wanted))
        equals("the folder in the project", lambda: bundler.project()["output"], str(wanted))
        until("no problem", lambda: not bundler.find("Text", id="OutputFeedback").exists and build.enabled)
    assert [entry.name for entry in used.iterdir()] == ["mine.txt"]

    documents = C.create_unicode_buffer(260)
    C.windll.shell32.SHGetFolderPathW(None, 5, None, 0, documents)
    reset.press()
    equals("the output folder", lambda: output.value, f"{documents.value}\\Windstrap Bundles\\Output")
    equals("the project", lambda: (bundler.project()["output"], bundler.project()["customOutput"]), (output.value, False))
    until("Reset to be disabled", lambda: not reset.enabled)


# A compiler that says what version.txt beside it says, once wait.txt is gone. For anything else, it starts the compiler that real.txt names, or fails.
COMPILER = r"""
#include <windows.h>
#include <stdio.h>
#include <string>
static std::wstring folder;
static std::string read(const wchar_t* name) {
    std::string text;
    if (FILE* file = _wfopen((folder + name).c_str(), L"rb")) {
        char part[1024];
        for (size_t size; (size = fread(part, 1, sizeof(part), file)) > 0;) text.append(part, size);
        fclose(file);
    }
    return text;
}
int main() {
    wchar_t path[32768];
    GetModuleFileNameW(nullptr, path, 32768);
    folder.assign(path, wcsrchr(path, L'\\') + 1);
    std::wstring line = GetCommandLineW();
    if (line.find(L"--version") != line.npos) {
        while (GetFileAttributesW((folder + L"wait.txt").c_str()) != INVALID_FILE_ATTRIBUTES) Sleep(20);
        fputs(read(L"version.txt").c_str(), stdout);
        return 0;
    }
    std::string real = read(L"real.txt");
    if (real.empty()) { fputs("nothing works\n", stdout); return 1; }
    line = L"\"" + std::wstring(real.begin(), real.end()) + L"\"" + line.substr(line[0] == L'"' ? line.find(L'"', 1) + 1 : line.find(L' '));
    STARTUPINFOW startup{sizeof(startup)};
    PROCESS_INFORMATION process{};
    if (!CreateProcessW(nullptr, line.data(), nullptr, nullptr, TRUE, 0, nullptr, nullptr, &startup, &process)) return 1;
    WaitForSingleObject(process.hProcess, INFINITE);
    DWORD code = 1;
    GetExitCodeProcess(process.hProcess, &code);
    return code;
}
"""


@scenario()
def compiler_choice(run):
    """The compiler that is found, typed, browsed for, reset, or missing."""
    data = run.bundler_kit() / "data"
    (data / "compiler.json").unlink(missing_ok=True)
    remembered = lambda: pathlib.Path(os.path.normpath(data / json.loads((data / "compiler.json").read_text(encoding="utf-8"))["compiler"])) if (data / "compiler.json").exists() else None
    bundler = run.bundler(run.project("Compiler", modules=[{"source": str(TRAY)}]))
    window, box, feedback = bundler.window, bundler.find("Edit", id="CompilerPath"), bundler.find("Text", id="CompilerFeedback")
    build, reset, link = bundler.find("Button", id="Build"), bundler.find("Button", id="ResetCompiler"), bundler.find("Hyperlink", id="GetWindhawk")
    usable = lambda: until("Bundle to be enabled", lambda: build.enabled, 20)
    usable()
    found = pathlib.Path(box.value)
    home = found.parents[2]
    assert found.is_file() and found.name == "clang++.exe" and not feedback.exists and not link.exists and not reset.enabled
    assert status(bundler) == "1 module" and remembered() is None

    window.replace(box, str(home))
    equals("the hint", lambda: feedback.name, "Press Enter to use this folder.")
    equals("the status", lambda: status(bundler), "Choose a compiler")
    assert not build.enabled and remembered() is None
    window.keys("enter")
    usable()
    assert pathlib.Path(box.value) == found and remembered() == found and reset.enabled and not feedback.exists
    window.replace(box, "")
    window.keys("delete", "enter")
    equals("what is remembered", remembered, None)
    usable()
    assert pathlib.Path(box.value) == found and not reset.enabled

    # A folder without a compiler, and what happens once it has one
    empty = run.folder / "no-compiler"
    empty.mkdir()

    def browse(folder):
        bundler.find("Button", id="SelectCompiler").press_and_go_on()
        bundler.pick(folder)
        window.front()
    browse(empty)
    equals("the reason", lambda: feedback.name, f"Windhawk's compiler was not found in {empty}")
    equals("the status", lambda: status(bundler), "Choose a compiler")
    assert link.exists and not build.enabled and reset.enabled and remembered() is None
    reset.press()
    usable()
    assert pathlib.Path(box.value) == found and not link.exists and not reset.enabled
    browse(home)
    equals("what is remembered", remembered, found)
    usable()
    browse(empty)
    until("the reason", lambda: link.exists)
    assert remembered() == found
    subprocess.run(["cmd", "/c", "mklink", "/J", empty / "Compiler", home / "Compiler"], check=True, capture_output=True)
    try:
        reopen(window)
        until("the compiler to be used", lambda: pathlib.Path(box.value) == empty / "Compiler/bin/clang++.exe" and not link.exists)
        usable()
        assert not feedback.exists and remembered() == empty / "Compiler/bin/clang++.exe"
        bundler.stop()
    finally:
        os.rmdir(empty / "Compiler")  # Only the link


@scenario()
def compiler_from_the_environment(run):
    """The environment names the compiler, and Windstrap says so and leaves it at that. A project can't name one."""
    (run.bundler_kit() / "data" / "compiler.json").unlink(missing_ok=True)
    empty = run.folder / "no-compiler-in-the-environment"
    empty.mkdir()
    bundler = run.bundler(run.project("Environment", modules=[{"source": str(TRAY)}], compiler=str(empty)))
    controls = lambda: [bundler.find(kind, id=name) for kind, name in (("Edit", "CompilerPath"), ("Text", "CompilerFeedback"), ("Button", "Build"),
                                                                      ("Button", "SelectCompiler"), ("Button", "ResetCompiler"))]
    box, feedback, build, browse, reset = controls()
    until("the installed compiler", lambda: build.enabled, 20)
    found = pathlib.Path(box.value)
    fixed = lambda: box.read("state", lambda element: bool(box.need(element, "Value").CurrentIsReadOnly))
    assert found.name == "clang++.exe" and not feedback.exists and browse.enabled and not reset.enabled and not fixed()
    bundler.stop()

    for named, shown, reason in ((found.parents[2], found, ""), (empty, empty, f" Windhawk's compiler was not found in {empty}")):
        bundler = run.bundler(bundler.file, WINDSTRAP_COMPILER=str(named))
        box, feedback, build, browse, reset = controls()
        equals("the note", lambda: feedback.name, "Set by WINDSTRAP_COMPILER." + reason, 20)
        until("the result", lambda: build.enabled == (not reason), 20)
        assert pathlib.Path(box.value) == shown and not browse.enabled and not reset.enabled and fixed()
        bundler.stop()


def own_compiler(run, name, real):
    """Build COMPILER in a new folder, with wait.txt beside it."""
    folder = run.folder / name
    (folder / "bin").mkdir(parents=True)
    source, program = folder / "compiler.cpp", folder / "bin" / "clang++.exe"
    source.write_text(COMPILER, encoding="utf-8")
    built = subprocess.run([real, "--driver-mode=g++", "-target", "x86_64-w64-mingw32", "-std=c++23", "-stdlib=libc++", "-static", source, "-o", program], capture_output=True, text=True, timeout=60)
    assert not built.returncode, built.stderr
    (folder / "bin" / "wait.txt").write_text("")
    return folder


@scenario()
def close_while_a_compiler_is_checked(run):
    """X just after the start or after a new path closes the Bundler as usual, and the compiler that was asked ends too."""
    (run.bundler_kit() / "data" / "compiler.json").unlink(missing_ok=True)
    bundler = run.bundler(run.project("Closing", modules=[{"source": str(TRAY)}]))
    box = bundler.find("Edit", id="CompilerPath")
    until("a compiler", lambda: bundler.find("Button", id="Build").enabled, 20)
    folder = own_compiler(run, "slow-compiler", box.value)
    bundler.window.replace(box, str(folder))
    bundler.window.keys("enter")
    for start in range(2):
        if start:
            bundler = run.bundler(bundler.file, WINDSTRAP_COMPILER=str(folder))
        equals("the status", lambda: status(bundler), "Checking compiler…")
        until("the compiler", lambda: len(run.processes.running()) > 1)
        bundler.window.close()
        until("the end of the Bundler", lambda: not bundler.alive)
        assert bundler.process.returncode == 0, f"It ended with {bundler.process.returncode:#x}"
        until("the end of the compiler", lambda: not run.processes.running())
    (run.bundler_kit() / "data" / "compiler.json").unlink(missing_ok=True)


@scenario()
def other_compilers(run):
    """A compiler that is being checked, isn't Windhawk's, doesn't work, or has another version."""
    bundler = run.bundler(run.project("Compilers", modules=[{"source": str(TRAY)}]))
    window, box, feedback, build = bundler.window, bundler.find("Edit", id="CompilerPath"), bundler.find("Text", id="CompilerFeedback"), bundler.find("Button", id="Build")
    until("a compiler", lambda: build.enabled, 20)
    real = box.value
    folder = own_compiler(run, "own-compiler", real)
    program, wait = folder / "bin" / "clang++.exe", folder / "bin" / "wait.txt"
    (folder / "bin" / "version.txt").write_text("Something else 1.0")
    window.replace(box, str(folder))
    window.keys("enter")
    equals("the status", lambda: status(bundler), "Checking compiler…")
    stays("Bundle is disabled meanwhile", lambda: not build.enabled and status(bundler) == "Checking compiler…")
    assert box.value == str(program)
    wait.unlink()
    equals("the reason", lambda: feedback.name, f"This isn't Windhawk's compiler: {program}", 20)
    equals("the status", lambda: status(bundler), "Choose a compiler")
    assert not build.enabled

    def check(expected, usable):
        window.front()
        box.click(15)
        until("the focus", lambda: box.focused)
        window.keys("enter")
        equals("the note", lambda: feedback.name, expected, 20)
        equals("Bundle", lambda: build.enabled, usable)
    (folder / "bin" / "version.txt").write_text("clang version 1.2.3 (somewhere)\nTarget: x86_64\n")
    check("This compiler could not build a Windows x64 DLL. Choose the one that comes with Windhawk.", False)
    (folder / "bin" / "real.txt").write_text(real)
    check("This isn't Windhawk's compiler. Mods that use WinRT won't compile.", True)
    header = folder / "include" / "winrt" / "base.h"
    header.parent.mkdir(parents=True)
    header.write_text("")
    check("Windstrap was tested with Clang 20.1.3. This is 1.2.3.", True)
    bundler.find("Button", id="ResetCompiler").press()
    equals("the compiler", lambda: box.value, real)


@scenario()
def show_in_explorer(run):
    """Open folder shows the finished app, and Show in folder shows the damaged file."""
    bundler = run.bundler(run.project("Explored", modules=[{"source": str(mod(run.folder, "explored", "Explored Mod"))}]))
    bundle(bundler)
    bundler.find("Button", "Open folder").press()
    explorer_shows(bundler.file.parent / "out")
    bundler.window.minimize()
    bundler.file.write_text("{", encoding="utf-8")
    bundler.window.restore()
    bundler.window.shows("Could not open Explored.json.")
    bundler.find("Button", "Show in folder").press()
    explorer_shows(bundler.file.parent, bundler.file)


@scenario(limit=120)
def marks(run):
    """Every page with a problem is marked with its reason, and a closed combined module stands for its members."""
    folder = run.folder / "marks"
    colors = pictures(folder)
    broken = mod(folder, "broken", "Broken")
    working = broken.read_text(encoding="utf-8")
    broken.write_text(working.replace("// @id              broken\n", ""), encoding="utf-8")
    lost = folder / "lost.svg"
    sources = [mod(folder, "plain", "Plain"), folder / "missing.wh.cpp", mod(folder, "pictured", "Pictured"), broken, mod(folder, "system", "System Mod", include="dwm.exe"), mod(folder, "failing", "Failing")]
    ids = ["plain", "missing", "pictured", "broken", "system", "failing"]
    modules = [{"id": id, "source": str(source)} for id, source in zip(ids, sources)]
    modules[2]["icon"] = str(lost)
    bundler = run.bundler(run.project("Marks", modules=modules, groups=[
        {"id": "group:one", "name": "One", "modules": ["plain", "missing"]}, {"id": "group:two", "name": "Two", "modules": ["system", "failing"], "icon": str(lost)}]))
    window, help = bundler.window, lambda name: page(bundler, name).help
    missing, system = "The source file of missing.wh is missing", "Loading into dwm.exe requires administrator privileges"
    wanted = {"Plain": "", "missing.wh": missing, "Pictured": "The icon of Pictured is missing", "broken.wh": "The source file of broken.wh can't be read",
              "System Mod": system, "Failing": "", "One": "", "Two": "The icon of Two is missing"}
    equals("the marks", lambda: {name: help(name) for name in wanted}, wanted)
    page(bundler, "One").expand(False)
    equals("the mark of the closed combined module", lambda: help("One"), missing)
    page(bundler, "One").expand()
    equals("no mark of the open one", lambda: help("One"), "")

    bundler.go("broken.wh")
    reason = "Mod id must be specified in the source code"
    window.shows(reason)
    assert not bundler.find("Button", id="Build").enabled
    bundler.find("Button", "Try again").press()
    stays("the reason", lambda: any(reason in text for text in window.texts()))
    broken.write_text(working, encoding="utf-8")
    bundler.find("Button", "Try again").press()
    equals("the title", lambda: bundler.find("Text", id="PageTitle").name, "Broken")
    window.shows("This module has no settings.")
    assert help("Broken") == "" and not any(reason in text for text in window.texts())
    broken.write_text(working.replace("// @id              broken\n", ""), encoding="utf-8")
    reopen(window)
    window.shows(reason)
    broken.write_text(working, encoding="utf-8")
    shutil.copy(folder / "red.svg", lost)
    mod(folder, "missing", "Missing")
    reopen(window)
    wanted = {"Plain": "", "Missing": "", "Pictured": "", "Broken": "", "System Mod": system, "Failing": "", "One": "", "Two": ""}
    equals("the marks", lambda: {name: help(name) for name in wanted}, wanted)
    assert not any(reason in text for text in window.texts())

    page(bundler, "Two").expand(False)
    equals("the mark of the closed combined module", lambda: help("Two"), system)
    with open(sources[-1], "a", encoding="utf-8") as text:
        text.write("\nint broken = missing_name;\n")
    reopen(window)
    start_build(bundler)
    failed = "failing.wh.cpp: Clang compilation failed for x64"
    window.shows(failed, 60)
    equals("the mark", lambda: (help("Failing"), help("Two")), (failed, ""))
    page(bundler, "Two").expand(False)
    equals("the mark of the closed combined module", lambda: help("Two"), failed)


@scenario()
def names(run):
    """The title and the sidebar follow a module's name while it is typed. Without one, it has the mod's name."""
    bundler = run.bundler(three_mods(run, "Naming", groups=[{"id": "group:pair", "name": "Pair", "modules": ["first", "second"]}]))
    window, box, title = bundler.window, bundler.find("Edit", "Name"), lambda: bundler.find("Text", id="PageTitle").name
    third = lambda: bundler.project()["modules"][2].get("name")
    pair = lambda: bundler.project()["groups"][0].get("name")
    for start, saved, others, default, emptied in (("Third", third, ["Pair", "First", "Second", None], "Third", None), ("Pair", pair, [None, "First", "Second", "Third"], "Combined module", "")):
        shown = lambda name: [entry or name for entry in others]
        bundler.go(start)
        page(bundler, "Pair").expand()  # Opening its page can close it.
        window.replace(box, "New")
        for text in ("New", "New name"):
            equals("the title", title, text)
            equals("the sidebar", lambda: entries(bundler), shown(text))
            equals("the name in the project", saved, text)
            if text == "New":
                window.type(" name")
        assert box.focused
        window.keys("ctrl+a", "delete")
        equals("the title", title, default)
        equals("the sidebar", lambda: entries(bundler), shown(default))
        equals("the name in the project", saved, emptied)


@scenario()
def modules_beside_icons(run):
    """While the sidebar only shows icons, one click on a combined module lists its modules beside it, also after the sidebar changed."""
    bundler = run.bundler(three_mods(run, "Icons only", groups=[{"id": "group:pair", "name": "Pair", "modules": ["first", "second"]}]))
    window, title = bundler.window, lambda: bundler.find("Text", id="PageTitle").name
    member = bundler.find("ListItem", "Second", inside=bundler.find(id="ChildrenFlyout"))

    def opens():
        page(bundler, "Pair").click()
        until("the modules", lambda: member.exists)
        member.select()
        equals("the title", title, "Second")
    icons = lambda: until("a sidebar with icons", lambda: page(bundler, "Pair").exists and not page(bundler, "Second").exists and page(bundler, "Pair").area[2] - page(bundler, "Pair").area[0] < 100)
    window.resize(700, 700)
    icons()
    opens()
    for direction in ("Move up", "Move down"):
        bundler.find("Button", direction).press()
        equals("the order", lambda: bundler.project()["groups"][0]["modules"], ["second", "first"] if direction == "Move up" else ["first", "second"])
        opens()
    window.resize(1250, 800)
    bundler.find("Button", "Move up").press()
    until("the modules in a wide sidebar", lambda: page(bundler, "Second").exists)
    bundler.find("Button", id="TogglePaneButton").press()
    icons()
    bundler.find("Button", "Move down").press()
    opens()


@scenario()
def settings_preview(run):
    """The preview shows the defaults and can be opened and closed, but not edited."""
    settings = groups("A") + "- Color: red\n  $name: Color\n- On: true\n  $name: On\n- Words: [one, two]\n  $name: Words\n"
    bundler = run.bundler(run.project("Preview", modules=[{"source": str(mod(run.folder, "previewed", "Previewed", settings))}]))
    window, before = bundler.window, bundler.file.read_bytes()
    bundler.go("Previewed")
    color, on, inner = bundler.find("Edit", "Color"), bundler.find("Button", "On"), bundler.find("Edit", "Text A")
    assert color.value == "red" and on.on and not color.enabled and not on.enabled
    group = bundler.find("Button", "Group A")
    opened = group.expanded
    for state in (not opened, opened, True):
        group.expand(state)
        equals("the group", lambda: inner.exists, state)
    assert inner.value == "first" and not inner.enabled and not bundler.find("Button", "Switch A").enabled
    words = bundler.find("Button", "Words")
    words.expand()
    until("the list", lambda: bundler.find("Edit", "Item 2").exists)
    assert [bundler.find("Edit", f"Item {number}").value for number in (1, 2)] == ["one", "two"] and not bundler.find("Edit", "Item 1").enabled
    assert not bundler.find("Button", "Add item").exists and not bundler.find("Button", "Clear list").exists
    data = run.copied / "data"
    assert bundler.file.read_bytes() == before and not list(data.rglob("sections.json")) and not list(data.rglob("settings.json"))


def look(window, left, top, right, bottom):
    """The pixels of a part of a window. Each has blue, green, and red."""
    frame = W.RECT()
    user32.GetWindowRect(C.c_void_p(window.handle), C.byref(frame))
    width, height, pixels = picture(window.handle)
    scale = width / (frame.right - frame.left)  # The picture is in real pixels.
    at = lambda x, y: (int((y - frame.top) * scale) * width + int((x - frame.left) * scale)) * 4
    return [tuple(pixels[at(x, y):at(x, y) + 3]) for y in range(int(top), int(bottom)) for x in range(int(left), int(right))]


@scenario()
def icon_picker(run):
    """Icons are found by name, other words, and code, and the chosen one or an imported image is shown everywhere and saved."""
    folder = run.folder / "module-icons"
    pictures(folder)
    bundler = run.bundler(three_mods(run, "Icon picker",groups=[{"id": "group:pair", "name": "Pair", "modules": ["first", "second"]}]))
    window, search = bundler.window, bundler.find("Edit", "Search icons")
    icon = lambda name: bundler.find("ListItem", name, inside=bundler.find("List", "Fluent icons"))
    red = lambda pixels: sum(p[2] > 200 and p[0] < 60 and p[1] < 60 for p in pixels)

    def picker():
        if not search.exists:
            bundler.find("Button", "Choose module icon").press()
        until("the picker", lambda: search.exists)


    def places(name):
        """The icon in the sidebar and on the page."""
        left, top, _, bottom = page(bundler, name).area
        x, y, _, end = bundler.find("Button", "Choose module icon").area
        return look(window, left, top, left + 40, bottom), look(window, x - 220, y, x, end)

    entry = lambda name: bundler.project()["groups"][0] if name == "Pair" else bundler.project()["modules"][2]
    for name in ("Third", "Pair"):
        bundler.go(name)
        picker()
        until("the common icons", lambda: icon("Settings").exists and icon("Volume").exists)
        reset = bundler.find("Button", "Reset module icon")
        assert not reset.enabled
        original = places(name)
        for text, wanted, other in (("volume", "Volume", "Settings"), ("gear options", "Settings", "Volume"), ("E74F", "Mute", "Volume"), ("U+E74F", "Mute", "Volume")):
            search.set(text)
            until(f"{wanted} for {text}", lambda: icon(wanted).exists and not icon(other).exists)
        search.set("no such icon")
        window.shows("No icons match your search.")
        bundler.find("Hyperlink", "Browse all").press()
        bundler.find("Hyperlink", "Show common").press()
        until("the common icons", lambda: icon("Settings").exists and icon("Volume").exists)
        assert bundler.find("Hyperlink", "Browse all").exists and search.value == ""

        icon("Volume").select()
        equals("the icon in the project", lambda: entry(name).get("glyph"), "\ue767")
        until("the icon in the window", lambda: all(now != then for now, then in zip(places(name), original)))
        window.shows("Volume")
        bundler.find("Button", "Import module image").press_and_go_on()
        bundler.pick(folder / "red.svg")
        window.front()
        equals("the image in the project", lambda: (entry(name).get("icon"), "glyph" in entry(name)), (str(folder / "red.svg"), False))
        until("the image in the window", lambda: all(red(part) > 100 for part in places(name)))
        picker()
        bundler.find("Button", "Import module image").press_and_go_on()
        bundler.pick(folder / "damaged.png")
        window.front()
        window.shows("Could not open damaged.png.")
        assert entry(name)["icon"] == str(folder / "red.svg")
        if search.exists:
            window.keys("escape")
            until("a closed picker", lambda: not search.exists)
        reset.press()
        until("no icon in the project", lambda: not {"icon", "glyph"} & set(entry(name)))
        until("the default icon", lambda: not any(red(part) for part in places(name)) and not reset.enabled)
        window.shows("Default")


class Tray:
    """The Tray icon page of a Bundler."""

    def __init__(self, bundler):
        self.bundler, self.window = bundler, bundler.window
        self.menu, self.icons, self.palette = (bundler.find("List", name) for name in ("Menu preview", "Tray icons", "Add to menu"))
        bundler.go("Tray icon")

    def row(self, name, nth=None):
        return self.bundler.find("ListItem", name, inside=self.menu, nth=nth)

    def select(self, name):
        """Click an item. Keys that are pressed before it is selected would do nothing."""
        self.row(name).click()
        until(f"{name} to be selected", lambda: self.row(name).selected and self.focused() == name)

    def action(self, name):
        return self.bundler.find("ListItem", name, inside=self.palette)

    def icon(self, name):
        return self.bundler.find("ListItem", name, inside=self.icons)

    def option(self, name, kind="ComboBox"):
        return self.bundler.find(kind, name, inside=self.bundler.find(id="PageScroll"))

    def rows(self):
        """The labels in the picture of the menu. A star marks the selected one, and brackets one that can't be selected."""
        found = self.bundler.find("ListItem", inside=self.menu).matches()
        chosen = lambda element: driver.pattern(element, "SelectionItem").CurrentIsSelected
        return [f"({element.CurrentName})" if not element.CurrentIsEnabled else element.CurrentName + "*" * bool(chosen(element)) for element in found]

    def saved(self, module=None):
        """The items in the project, as the action and what it is for or its label."""
        tray = self.bundler.project()["tray"]
        items = tray.get("menus", {}).get(module, []) if module else tray["items"]
        return [" ".join(filter(None, [item["action"], item.get("module"), item.get("label") and f"'{item['label']}'", item.get("at")])) for item in items]

    def expect(self, rows, saved, module=None):
        equals("the menu", self.rows, rows)
        equals("the project", lambda: self.saved(module), saved)

    def focused(self):
        """The name of the menu's item with the focus."""
        self.window.take_back()
        return next((element.CurrentName for element in self.bundler.find("ListItem", inside=self.menu).matches() if element.CurrentHasKeyboardFocus), None)


@scenario()
def tray_items(run):
    """Items are added by click and Enter, moved and removed with keys, and changed by their options."""
    bundler = run.bundler(three_mods(run, "Items", tray=MENU))
    tray = Tray(bundler)
    window = tray.window
    tray.expect(["Settings", "Quit"], ["settings", "quit"])
    tray.action("Restart module").click()
    tray.expect(["Settings", "Quit", "Restart First*"], ["settings", "quit", "restart first"])
    tray.select("Settings")
    equals("the selected item", tray.rows, ["Settings*", "Quit", "Restart First"])
    tray.action("Separator").click()
    tray.expect(["Settings", "Separator*", "Quit", "Restart First"], ["settings", "separator", "quit", "restart first"])
    tray.action("Enable / Disable module").focus()
    until("the focus", lambda: tray.action("Enable / Disable module").focused)
    window.keys("enter")
    tray.expect(["Settings", "Separator", "Disable First*", "Quit", "Restart First"], ["settings", "separator", "toggle first", "quit", "restart first"])

    # The options of an item
    label, module, remove = tray.option("Label", "Edit"), tray.option("Module"), tray.option("Remove", "Button")
    module.choose("Second")
    tray.expect(["Settings", "Separator", "Disable Second*", "Quit", "Restart First"], ["settings", "separator", "toggle second", "quit", "restart first"])
    window.replace(label, "Mine")
    tray.expect(["Settings", "Separator", "Disable Mine*", "Quit", "Restart First"], ["settings", "separator", "toggle second 'Mine'", "quit", "restart first"])
    assert label.focused
    window.keys("ctrl+a", "delete")
    tray.expect(["Settings", "Separator", "Disable Second*", "Quit", "Restart First"], ["settings", "separator", "toggle second", "quit", "restart first"])
    tray.select("Quit")
    until("the options of Quit", lambda: label.exists and remove.exists and not module.exists)
    label.set("Bye")
    tray.expect(["Settings", "Separator", "Disable Second", "Bye*", "Restart First"], ["settings", "separator", "toggle second", "quit 'Bye'", "restart first"])
    tray.select("Separator")
    until("only Remove", lambda: remove.exists and not label.exists and not module.exists)
    remove.press()
    tray.expect(["Settings", "Disable Second", "Bye", "Restart First"], ["settings", "toggle second", "quit 'Bye'", "restart first"])
    until("the options of the icon", lambda: tray.option("Show icon").exists and not remove.exists)

    # The keys
    tray.select("Disable Second")
    window.keys("ctrl+up")
    tray.expect(["Disable Second*", "Settings", "Bye", "Restart First"], ["toggle second", "settings", "quit 'Bye'", "restart first"])
    equals("the focus", tray.focused, "Disable Second")
    window.keys("ctrl+up")
    stays("the first one stays first", lambda: tray.rows() == ["Disable Second*", "Settings", "Bye", "Restart First"] and tray.focused() == "Disable Second", 0.3)
    window.keys("ctrl+down", "ctrl+down", "ctrl+down", "ctrl+down")
    tray.expect(["Settings", "Bye", "Restart First", "Disable Second*"], ["settings", "quit 'Bye'", "restart first", "toggle second"])
    equals("the focus", tray.focused, "Disable Second")
    window.keys("up", "delete")
    tray.expect(["Settings", "Bye", "Disable Second*"], ["settings", "quit 'Bye'", "toggle second"])
    equals("the focus", tray.focused, "Disable Second")
    window.keys("escape")
    equals("no selected item", tray.rows, ["Settings", "Bye", "Disable Second"])
    until("the options of the icon", lambda: tray.option("Show icon").exists)
    until("the focus in the menu", lambda: tray.focused() or tray.menu.focused)

    # The empty menu
    tray.select("Settings")
    window.keys("delete", "delete", "delete")
    tray.expect([], [])
    window.shows("Drop items here")
    until("the focus on the icon, as the menu has nothing to focus", lambda: tray.icon("Items").focused)
    tray.action("Quit app").click()
    tray.expect(["Quit*"], ["quit"])
    assert "Drop items here" not in window.texts()
    bundler.stop()

    # Without a module there is nothing to enable or restart.
    bundler = run.bundler(run.project("No module", modules=[{"source": "gone.wh.cpp"}], tray=MENU))
    tray = Tray(bundler)
    assert [tray.action(name).enabled for name in ("Open Settings", "Enable / Disable module", "Restart module", "Separator", "Quit app")] == [True, False, False, True, True]


@scenario()
def tray_icon_options(run):
    """When the app's own icon is shown, and what its clicks do."""
    bundler = run.bundler(three_mods(run, "Clicks", tray=MENU))
    tray = Tray(bundler)
    window, note = tray.window, "Neither click shows this menu."
    icon, left, right = (tray.option(name) for name in ("Show icon", "Left click", "Right click"))
    offered = lambda control: (control.expand(), [item.CurrentName for item in until("the choices", lambda: bundler.find("ListItem", inside=control).matches())], control.expand(False))[1]
    saved = lambda: {key: bundler.project()["tray"].get(key) for key in ("icon", "leftClick", "rightClick")}
    assert offered(icon) == ["Always", "Never"] and note not in window.texts()
    for choice, value in (("Do nothing", "none"), ("Show tray menu", "menu"), ("Open Settings", "settings")):
        left.choose(choice)
        equals("the project", saved, {"icon": None, "leftClick": value, "rightClick": "menu"})
    right.choose("Do nothing")
    equals("the project", saved, {"icon": None, "leftClick": "settings", "rightClick": "none"})
    window.shows(note)
    left.choose("Show tray menu")
    until("no note", lambda: note not in window.texts())

    icon.choose("Never")
    until("no other options", lambda: not left.exists and not right.exists and not tray.palette.exists)
    equals("the project", saved, {"icon": "never", "leftClick": "menu", "rightClick": "none"})
    window.shows("Starting the app again opens Settings.")
    icon.choose("Always")
    until("the other options", lambda: left.exists and right.exists and tray.palette.exists)
    equals("the project", saved, {"icon": None, "leftClick": "menu", "rightClick": "none"})
    bundler.stop()

    bundler = run.bundler(run.project("Fallback", modules=[{"source": str(TRAY)}], tray=MENU))
    tray = Tray(bundler)
    icon = tray.option("Show icon")
    assert offered(icon) == ["Always", "If no module has one", "Never"]
    icon.choose("If no module has one")
    equals("the project", lambda: bundler.project()["tray"].get("icon"), "fallback")
    assert tray.option("Left click").exists and tray.palette.exists


@scenario()
def tray_menu_of_a_mod(run):
    """The menu of a mod's own icon shows its items in gray, and others can be put above and below them."""
    bundler = run.bundler(run.project("Added", modules=[{"source": str(TRAY)}, {"source": str(HEADER)}], tray=MENU))
    tray = Tray(bundler)
    window = tray.window
    assert not tray.icon("Header Lifecycle Test").exists
    tray.icon("Tray Menu Test").click()
    own = ["(Say hello)", "(Separator)", "(Mod settings)"]
    equals("the menu", tray.rows, own)
    window.shows("Read from the mod's source. The actual menu can differ.")
    assert not tray.option("Show icon").exists
    tray.action("Open Settings").click()
    tray.expect([*own, "(Separator)", "Added settings*"], ["settings"], "tray-menu")
    tray.action("Quit app").click()
    tray.expect([*own, "(Separator)", "Added settings", "Quit Added*"], ["settings", "quit"], "tray-menu")
    tray.select("Added settings")
    window.keys("ctrl+up")
    tray.expect(["Added settings*", "(Separator)", *own, "(Separator)", "Quit Added"], ["settings top", "quit"], "tray-menu")
    equals("the focus", tray.focused, "Added settings")
    tray.action("Separator").click()
    tray.expect(["Added settings", "Separator*", *own, "(Separator)", "Quit Added"], ["settings top", "separator top", "quit"], "tray-menu")
    window.keys("tab")
    tray.select("Added settings")
    window.keys("ctrl+down", "ctrl+down")
    tray.expect(["Separator", *own, "(Separator)", "Added settings*", "Quit Added"], ["separator top", "settings", "quit"], "tray-menu")
    equals("the app's own menu", tray.saved, ["settings", "quit"])
    tray.icon("Added").click()
    equals("the app's own menu", tray.rows, ["Settings", "Quit"])


@scenario()
def drag_tray_items(run):
    """Items are dragged into the menu, inside it, out of it, and onto the icon of a mod. A line shows the place, and Escape changes nothing."""
    bundler = run.bundler(run.project("Dragging", modules=[{"source": str(TRAY)}], tray=MENU))
    tray = Tray(bundler)
    window = tray.window

    def line():
        """Where the line across the menu is, or None. The menu itself is gray."""
        left, top, right, bottom = tray.menu.area
        pixels, width = look(window, left + 20, top - 4, right - 20, bottom + 4), right - left - 40
        return next((top - 4 + y for y in range(len(pixels) // width) if all(max(color) - min(color) > 60 for color in pixels[y * width:(y + 1) * width])), None)

    def above(name):
        """A place in the upper half of an item."""
        left, top, right, bottom = tray.row(name).area
        return (left + right) // 2, top + 3

    def shows_line(name):
        top = tray.row(name).area[1]
        return lambda: (y := line()) is not None and abs(y - top) < 5

    unselect = lambda: (tray.icon("Dragging").click(), until("no selected item", lambda: not any("*" in row for row in tray.rows())))
    assert line() is None
    tray.action("Restart module").drag(*above("Quit"), shows_line("Quit"))
    tray.expect(["Settings", "Restart Tray Menu Test*", "Quit"], ["settings", "restart tray-menu", "quit"])
    unselect()
    until("no line", lambda: line() is None)
    tray.row("Quit").drag(*above("Settings"), shows_line("Settings"))
    tray.expect(["Quit*", "Settings", "Restart Tray Menu Test"], ["quit", "settings", "restart tray-menu"])
    unselect()

    # Escape, and an item of the list that is dropped outside
    tray.row("Quit").drag(*above("Restart Tray Menu Test"), shows_line("Restart Tray Menu Test"), drop=False)
    tray.action("Separator").drag(*above("Settings"), shows_line("Settings"), drop=False)
    left, top, right, bottom = bundler.find("Text", id="PageTitle").area
    outside = left + 10, (top + bottom) // 2
    tray.action("Separator").drag(*outside)
    stays("the menu", lambda: [row.strip("*") for row in tray.rows()] == ["Quit", "Settings", "Restart Tray Menu Test"] and tray.saved() == ["quit", "settings", "restart tray-menu"] and line() is None)
    tray.row("Restart Tray Menu Test").drag(*outside)
    tray.expect(["Quit", "Settings"], ["quit", "settings"])

    # Onto the icon of a mod, from the menu and from the list
    left, top, right, bottom = tray.icon("Tray Menu Test").area
    icon = (left + right) // 2, (top + bottom) // 2
    own = ["(Say hello)", "(Separator)", "(Mod settings)"]
    tray.row("Settings").drag(*icon)
    tray.expect([*own, "(Separator)", "Dragging settings*"], ["settings"], "tray-menu")
    equals("the app's own menu", tray.saved, ["quit"])
    tray.icon("Dragging").click()
    equals("the app's own menu", tray.rows, ["Quit"])
    tray.action("Quit app").drag(*icon)
    tray.expect([*own, "(Separator)", "Dragging settings", "Quit Dragging*"], ["settings", "quit"], "tray-menu")

    # Above the mod's own items
    tray.action("Separator").drag(*above("Say hello"), shows_line("Say hello"))
    tray.expect(["Separator*", *own, "(Separator)", "Dragging settings", "Quit Dragging"], ["separator top", "settings", "quit"], "tray-menu")
