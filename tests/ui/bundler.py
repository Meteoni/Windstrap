"""Scenarios for the Bundler."""

import json
import shutil
import uuid

from .apps import FIXTURES, MENU, mod
from .driver import ROOT, equals, runtime, stays, until, user32
from .scenario import scenario

HEADER, TRAY = FIXTURES / "header-lifecycle.wh.cpp", FIXTURES / "tray-menu.wh.cpp"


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
