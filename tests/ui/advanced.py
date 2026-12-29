"""Scenarios for the Advanced page, its dialogs, and logging."""

import configparser
import contextlib

from .apps import TARGET
from .driver import C, equals, kernel32, runtime, stays, until
from .scenario import scenario
from .settings import apply, saves, status

kernel32.CreateEventW.restype = kernel32.OpenFileMappingW.restype = C.c_void_p


def go(window, page):
    """Open a page from the sidebar."""
    window.find("ListItem", page, inside=window.find(id="MenuItemsHost")).select()
    equals("the title", lambda: window.find("Text", id="ModuleTitle").name, page)


def advanced(window, page=None):
    if page:
        go(window, page)
    window.find("ListItem", "Advanced").select()
    until("the Advanced page", lambda: window.find("ComboBox", "Debug logging").exists)


def log_modes(window):
    return window.find("ComboBox", "Debug logging")


def chosen(control):
    """What a combo box shows."""
    return control.read("choice", lambda element: control.need(element, "Selection").GetCurrentSelection())


def noted(app, module):
    """What a mod of the app "talk" stored: its Word, and how often it was started, changed, and ended."""
    file = app.data / "engine" / "ModsWritable" / f"{module}.ini"
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    if file.exists():
        parser.read_string(file.read_text(encoding="utf-16"))
    return dict(parser["LocalStorage"]) if parser.has_section("LocalStorage") else {}


def hears(app, module, word):
    """Change a module's Word outside of Settings, and wait until the mod has it."""
    assert app.apply(module, Word=word) == 5
    equals(f"the word that {module} got", lambda: noted(app, module).get("Word"), word)


def logs(window, app, module, title):
    """Choose what is logged, and wait until the module's process does so. The engine changes that after it has told the mod about new settings."""
    log_modes(window).choose(title)
    equals("the saved mode", lambda: app.options(module).get("logging"), {"None": "off", "Mod logs": "mod", "Detailed debug logs": "detailed"}[title])
    hears(app, module, f"before {title}")


def inside(app, process, module):
    """Whether a mod is loaded in a program."""
    return any(f"\\{module}_" in library for library in runtime.loaded(process.pid, app.data / "engine"))


@contextlib.contextmanager
def other_reader():
    """Read the debug output in place of the app, as DebugView does."""
    event = C.c_void_p(kernel32.CreateEventW(None, False, False, "DBWIN_DATA_READY"))
    try:
        yield
    finally:
        kernel32.CloseHandle(event)


def read_by_someone():
    """Whether a program receives the debug output. While the app waits for another reader, only the event is there."""
    if buffer := kernel32.OpenFileMappingW(4, False, "DBWIN_BUFFER"):
        kernel32.CloseHandle(C.c_void_p(buffer))
    return bool(buffer)


@scenario("editors")
def logging(run):
    """Debug logging is saved at once, and Show log output joins the page's button only while a module logs."""
    app = run.app("editors")
    window = app.open_settings()
    window.find("ListItem", "Advanced").select()
    logging = window.find("ComboBox", "Debug logging")
    for mode, title in (("mod", "Mod logs"), ("detailed", "Detailed debug logs"), ("off", "None")):
        logging.choose(title)
        equals("the saved mode", lambda: app.options("editors").get("logging"), mode)
        equals("the status", lambda: window.find("Text", id="Status").name, "Saved.")
    assert app.state("editors") == "running" and not window.find("Button", id="Apply").exists


@scenario("editors")
def load_and_save_json(run):
    """Load shows every setting as JSON, and Save applies what was changed in it. Invalid JSON changes nothing."""
    app = run.app("editors")
    window = app.open_settings()
    window.find("ListItem", "Advanced").select()
    box, save = window.find("Edit", "Settings of Editors Mod as JSON"), window.find("Button", "Save")
    status = lambda: window.find("Text", id="Status").name
    assert not save.enabled
    window.find("Button", "Load").press()
    until("the settings as JSON", lambda: '"Color": "red"' in box.value)
    whole = box.value
    box.set("{")
    save.press()
    equals("the status", status, "Invalid JSON data")
    assert app.saved("editors")["Color"] == "red"
    before = app.saved("editors")
    box.set(whole.replace('"Color": "red"', '"Color": "green"'))
    save.press()
    equals("the saved settings", lambda: app.saved("editors"), before | {"Color": "green"})
    equals("the status", status, "Settings saved.")


@scenario("talk")
def log_of_a_tool_mod(run):
    """Each kind of logging adds what it should to the log. Without a log, a message says why. The sidebar has the log while a module logs."""
    app = run.app("talk")
    log = app.data / "log.txt"
    window = app.open_settings("talker")
    item, show = window.find(id="ShowLog"), window.find("Button", "Show log output")
    advanced(window)
    assert not item.exists
    show.press()
    window.expect_dialog("There is no log yet")
    window.shows("Turn on debug logging first.")
    window.answer(False)
    equals("the open dialog", window.dialog, None)

    hears(app, "talker", "quiet")
    assert not log.exists()
    log_modes(window).choose("Mod logs")
    until("the log in the sidebar", lambda: item.exists)
    show.press()
    window.expect_dialog("There is no log yet")
    window.shows("Nothing has been logged so far.")
    window.front()
    window.keys("escape")
    equals("the open dialog", window.dialog, None)
    logs(window, app, "talker", "Mod logs")
    hears(app, "talker", "loud")
    assert "changed loud" in app.log("talker") and "[talker] [WH]" not in app.log("talker"), app.log("talker")

    logs(window, app, "talker", "None")
    until("no log in the sidebar", lambda: not item.exists)
    before = log.read_text(encoding="utf-8")
    hears(app, "talker", "hush")
    assert log.read_text(encoding="utf-8") == before

    logs(window, app, "talker", "Detailed debug logs")
    until("the log in the sidebar", lambda: item.exists)
    hears(app, "talker", "deep")
    assert "changed deep" in app.log("talker") and "hush" not in app.log("talker")
    until("messages of the engine", lambda: "[talker] [WH]" in app.log("talker"))


@scenario("talk")
def log_of_an_injected_mod(run):
    """The same for a mod inside another program, whose messages come through the debug output."""
    app, program = run.app("talk"), run.program("C:\\Windows\\System32\\cmd.exe", TARGET)
    log = app.data / "log.txt"
    until("the mod in the program", lambda: inside(app, program, "visitor"))
    window = app.open_settings("visitor")
    advanced(window)
    with other_reader():
        log_modes(window).choose("Mod logs")
        until("the message about another reader", lambda: "Another program, such as DebugView or Windhawk, is reading the debug output." in log.read_text(encoding="utf-8"))
    until("the app to read the debug output", read_by_someone)
    hears(app, "visitor", "before loud")
    hears(app, "visitor", "loud")
    until("the message of the mod", lambda: "changed loud" in app.log("visitor"))
    hears(app, "guest", "stranger")
    logs(window, app, "visitor", "None")
    until("nobody who reads the debug output", lambda: not read_by_someone())
    before = log.read_text(encoding="utf-8")
    assert "stranger" not in before
    hears(app, "visitor", "hush")
    assert log.read_text(encoding="utf-8") == before
    logs(window, app, "visitor", "Detailed debug logs")
    until("the app to read the debug output", read_by_someone)
    hears(app, "visitor", "deep")
    until("messages of the mod and the engine", lambda: "changed deep" in app.log("visitor") and
          any("[WH]" in line and "[WH] [visitor]" not in line for line in log.read_text(encoding="utf-8").splitlines()))


@scenario("talk")
def log_in_the_sidebar_and_when_full(run):
    """The log stays in the sidebar on every page until the last module stops logging. A full log starts over."""
    app = run.app("talk")
    window = app.open_settings("talker")
    item = window.find(id="ShowLog")
    advanced(window)
    log_modes(window).choose("Mod logs")
    until("the log in the sidebar", lambda: item.exists)
    advanced(window, "Visitor")
    log_modes(window).choose("Detailed debug logs")
    for page in ("Talk", "Talker", "Trio"):
        window.find("ListItem", "Home" if page == "Talk" else page, inside=window.find(id="MenuItemsHost")).select()
        equals("the title", lambda: window.find("Text", id="ModuleTitle").name, page)
        assert item.exists
    advanced(window, "Talker")
    log_modes(window).choose("None")
    equals("the saved mode", lambda: app.options("talker")["logging"], "off")
    assert item.exists
    advanced(window, "Visitor")
    log_modes(window).choose("None")
    until("no log in the sidebar", lambda: not item.exists)

    advanced(window, "Talker")
    logs(window, app, "talker", "Mod logs")
    hears(app, "talker", "early")
    log, previous = app.data / "log.txt", app.data / "log-previous.txt"
    with log.open("ab") as file:
        file.write(b"x" * 2 * 1024 * 1024 + b"\r\n")
    assert not previous.exists()
    hears(app, "talker", "last")
    until("the earlier log", lambda: "changed early" in (text := previous.read_text(encoding="utf-8")) and "changed last" in text)
    hears(app, "talker", "fresh")
    assert "changed fresh" in app.log("talker") and "early" not in app.log("talker") and log.stat().st_size < 65536


@scenario("talk")
def restart_modules(run):
    """Restart gives a tool mod a new process and loads an injected mod again. It does nothing twice, and nothing while the module is off."""
    app, program = run.app("talk"), run.program("C:\\Windows\\System32\\cmd.exe", TARGET)
    window = app.open_settings("talker")
    counts = lambda module: [int(noted(app, module).get(name, 0)) for name in ("Starts", "Ends")]
    advanced(window)
    window.shows("talker · version 1.0 · by Author of Talker")
    restart, pid = window.find("Button", "Restart Talker"), app.pid("talker")
    equals("starts and ends", lambda: counts("talker"), [1, 0])
    restart.press()
    until("a new process", lambda: app.pid("talker") not in (0, pid) and app.state("talker") == "running", 10)
    equals("starts and ends", lambda: counts("talker"), [2, 1])
    equals("the status", lambda: status(window), "Running")

    window.find("Button", id="EntryEnabled").turn(False)
    equals("the status", lambda: status(window), "Off")
    restart.press()
    equals("the status", lambda: status(window), "Turn the module on before restarting it.")
    stays("the module off", lambda: app.state("talker") == "stopped" and app.options("talker")["enabled"] is False)
    assert counts("talker") == [2, 2]

    advanced(window, "Visitor")
    running = f"Running in {TARGET}"
    equals("the status", lambda: status(window), running)
    restart = window.find("Button", "Restart Visitor")
    restart.press()
    equals("the status", lambda: status(window), "Stopping…")
    until("a mod that is unloaded", lambda: not inside(app, program, "visitor"))
    restart.press()
    assert app.state("visitor") == "stopping" and status(window) == "Stopping…"
    equals("the status", lambda: status(window), running, 10)
    stays("one restart", lambda: counts("visitor") == [2, 1] and status(window) == running)
    assert inside(app, program, "visitor")


@scenario("talk")
def members_of_a_combined_module(run):
    """Each member has its own switch, Restart, JSON, and details. Debug logging and the process lists are shared."""
    app = run.app("talk", files={"own/preferences.json": {"logging": "mod"}, "guest/preferences.json": {"include": ["a.exe", "b.exe"]},
                                 "other/preferences.json": {"include": ["b.exe", "c.exe"], "logging": "off"}})
    program = run.program("C:\\Windows\\System32\\cmd.exe", TARGET)
    window = app.open_settings("own")
    advanced(window)
    for id, name in (("own", "Own"), ("guest", "Guest"), ("other", "Other")):
        window.shows(f"{id} · version 1.0 · by Author of {name}")
    until("the modules in the program", lambda: inside(app, program, "guest") and inside(app, program, "other"))

    assert chosen(log_modes(window)).Length == 0
    log_modes(window).choose("Detailed debug logs")
    equals("the saved modes", lambda: [app.options(id).get("logging") for id in ("own", "guest", "other")], ["detailed"] * 3)

    pids = app.pid("own"), noted(app, "guest")["Starts"]
    window.find("Button", "Turn on Other").turn(False)
    until("a member that is off", lambda: app.state("other") == "stopped" and not inside(app, program, "other"))
    assert (app.pid("own"), noted(app, "guest")["Starts"]) == pids and inside(app, program, "guest")
    whole = window.find("Button", id="EntryEnabled")
    equals("the status", lambda: status(window), "2 of 3 modules on")
    assert whole.on
    window.find("Button", "Restart Guest").press()
    until("a restarted member", lambda: noted(app, "guest")["Starts"] == "2" and app.state("guest") == "running", 10)
    assert app.pid("own") == pids[0] and app.state("other") == "stopped" and noted(app, "other")["Starts"] == "1"
    window.find("Button", "Turn on Own").turn(False)
    equals("the state", lambda: app.state("own"), "stopped")
    assert whole.on
    window.find("Button", "Turn on Guest").turn(False)
    until("a switch at the top that is off", lambda: not whole.on)
    equals("the status", lambda: status(window), "Off")

    others = [app.saved(id) for id in ("own", "other")]
    box = window.find("Edit", "Settings of Guest as JSON")
    window.find("Button", "Load", nth=1).press()
    until("the settings as JSON", lambda: '"Word": "one"' in box.value)
    box.set(box.value.replace("one", "json"))
    window.find("Button", "Save", nth=1).press()
    equals("the saved settings", lambda: app.saved("guest"), {"Word": "json", "Size": 7})
    assert [app.saved(id) for id in ("own", "other")] == others

    # Last, because the modules can't report their status after a program is added.
    box = window.find("Edit", "Custom process inclusion list")
    assert box.value.splitlines() == ["a.exe", "b.exe", "c.exe"]
    box.set("b.exe\rd.exe")
    window.find("Button", "Save Custom process inclusion list").press()
    equals("the saved lists", lambda: [app.options(id).get("include") for id in ("own", "guest", "other")], [None, ["b.exe", "d.exe"], ["b.exe", "d.exe"]])
