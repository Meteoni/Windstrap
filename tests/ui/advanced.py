"""Scenarios for the Advanced page, its dialogs, and logging."""

import configparser
import contextlib

from .apps import TARGET
from .driver import C, equals, kernel32, runtime, stays, until
from .scenario import scenario
from .settings import apply, as_text, saves, status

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
    """Each kind of logging adds what it should to the log. It can be opened once it exists. The sidebar has the log while a module logs."""
    app = run.app("talk")
    log = app.data / "log.txt"
    window = app.open_settings("talker")
    item, show = window.find(id="ShowLog"), window.find("Button", "Show log output")
    advanced(window)
    assert not item.exists
    assert not show.enabled

    hears(app, "talker", "quiet")
    assert not log.exists()
    log_modes(window).choose("Mod logs")
    until("the log in the sidebar", lambda: item.exists)
    assert log.exists() or not (show.enabled or item.enabled)
    logs(window, app, "talker", "Mod logs")
    hears(app, "talker", "loud")
    until("a log that can be opened", lambda: show.enabled and item.enabled)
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
    build = runtime.pipeline.app_folder(app.data.parent).name
    assert [text for text in window.texts() if text.endswith(f" · build {build}")], window.texts()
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


@scenario("states")
def restart_a_tool_mod_twice(run):
    """A second click on Restart while a tool mod's process is ending changes nothing. The module starts once."""
    app = run.app("states")
    window = app.open_settings("moody")
    advanced(window)
    until("the module in its process", lambda: "moody" in app.reported())
    restart, pid = window.find("Button", "Restart Moody"), app.pid("moody")
    assert app.apply("moody", Wait=1500) == 5
    restart.press()
    equals("the status", lambda: status(window), "Stopping…")
    restart.press()
    assert app.state("moody") == "stopping" and app.pid("moody") == pid and status(window) == "Stopping…"
    until("a new process", lambda: app.pid("moody") not in (0, pid) and app.state("moody") == "running", 10)
    new = app.pid("moody")
    stays("one restart", lambda: app.pid("moody") == new and app.state("moody") == "running" and status(window) in ("Stopping…", "Running"), 2)
    equals("the status", lambda: status(window), "Running")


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


INCLUDE, EXCLUDE = "Custom process inclusion list", "Custom process exclusion list"
OWN_LISTS, CRITICAL = "Ignore mod inclusion/exclusion lists", "Consider inclusion list patterns for critical system processes"
OTHER = "windstrap-ui-other.exe"  # Another program that only the test starts.


@scenario("talk")
def process_lists(run):
    """The process lists and options are saved and decide which programs a mod loads into. Each list has its own Save button."""
    app = run.app("talk")
    target, other = (run.program("C:\\Windows\\System32\\cmd.exe", name) for name in (TARGET, OTHER))
    until("the mod in its program", lambda: inside(app, target, "visitor"))
    window = app.open_settings("talker")
    advanced(window)
    assert not any(window.find(name=name).exists for name in (INCLUDE, EXCLUDE, OWN_LISTS, CRITICAL))
    advanced(window, "Visitor")
    include, exclude = window.find("Edit", INCLUDE), window.find("Edit", EXCLUDE)
    save_include, save_exclude = window.find("Button", f"Save {INCLUDE}"), window.find("Button", f"Save {EXCLUDE}")
    saved = lambda name: app.options("visitor").get(name)
    assert not save_include.enabled and not save_exclude.enabled

    include.set(f"  {OTHER}  \r\r \t \rwindstrap-ui-<none>.exe")
    window.shows("The process list contains invalid characters which will be stripped: < >")
    assert save_include.enabled and not save_exclude.enabled and saved("include") is None
    save_include.press()
    equals("the saved list", lambda: saved("include"), [OTHER, "windstrap-ui-none.exe"])
    equals("the box", lambda: include.value.splitlines(), [OTHER, "windstrap-ui-none.exe"])
    equals("the status", lambda: status(window), "Saved.")
    equals("Save", lambda: save_include.enabled, False)
    until("no warning", lambda: not any("invalid characters" in text for text in window.texts()))
    until("the mod in the added program too", lambda: inside(app, other, "visitor"), 10)
    assert inside(app, target, "visitor") and not inside(app, other, "guest")

    kept = include.value
    include.set("typed.exe")
    equals("Save", lambda: save_include.enabled, True)
    window.replace(exclude, TARGET)
    equals("Save", lambda: save_exclude.enabled, True)
    window.keys("ctrl+s")
    equals("the saved list", lambda: saved("exclude"), [TARGET])
    until("the excluded program without the mod", lambda: not inside(app, target, "visitor"))
    assert inside(app, other, "visitor") and saved("include") == [OTHER, "windstrap-ui-none.exe"] and include.value == "typed.exe"
    equals("Save", lambda: (save_include.enabled, save_exclude.enabled), (True, False))
    include.set(kept)
    equals("Save", lambda: save_include.enabled, False)
    exclude.set("")
    save_exclude.press()
    equals("the saved list", lambda: saved("exclude"), [])
    until("the mod in its program again", lambda: inside(app, target, "visitor"))

    window.find("Button", OWN_LISTS).turn(True)
    equals("the saved option", lambda: saved("customOnly"), True)
    until("the mod only in the custom list's program", lambda: not inside(app, target, "visitor") and inside(app, other, "visitor"))
    window.find("Button", OWN_LISTS).turn(False)
    until("the mod in both programs", lambda: inside(app, target, "visitor") and inside(app, other, "visitor"))
    include.set("")
    save_include.press()
    until("the mod only in its own program", lambda: inside(app, target, "visitor") and not inside(app, other, "visitor"))
    ini = lambda: (app.data / "engine" / "Mods" / "visitor.ini").read_text(encoding="utf-16").splitlines()
    for on in (True, False):
        window.find("Button", CRITICAL).turn(on)
        equals("the saved option", lambda: saved("criticalPatterns"), on)
        until("the engine's option", lambda: f"PatternsMatchCriticalSystemProcesses={on:d}" in ini())
    assert app.options("visitor") == {"include": [], "exclude": [], "customOnly": False, "criticalPatterns": False}


@scenario("talk")
def unsaved_process_list(run):
    """A process list that isn't saved is kept while other pages are open, and closing the window asks."""
    app = run.app("talk")
    window = app.open_settings("visitor")
    advanced(window)
    box = window.find("Edit", EXCLUDE)
    box.set("typed.exe")
    advanced(window, "Talker")
    advanced(window, "Visitor")
    assert box.value == "typed.exe" and window.find("Button", f"Save {EXCLUDE}").enabled and not window.find("Edit", INCLUDE).value
    window.close()
    window.expect_dialog("Unsaved settings")
    window.answer(False)
    equals("the open dialog", window.dialog, None)
    assert box.value == "typed.exe" and app.options("visitor").get("exclude") is None
    box.set("")
    equals("Save", lambda: window.find("Button", f"Save {EXCLUDE}").enabled, False)
    window.close()
    until("closed Settings", lambda: not window.open)


@scenario("talk")
def options_that_can_not_be_saved(run):
    """After a failed save, the controls show what is saved, typed text stays, and so does the error. Other messages go."""
    damaged = '{"enabled": true, "include": ["a.exe"'
    app = run.app("talk", files={"visitor/preferences.json": damaged})
    file = app.data / "visitor" / "preferences.json"
    window = app.open_settings("visitor")
    failed = "Could not save this option."
    advanced(window)
    log_modes(window).choose("Mod logs")
    equals("the status", lambda: status(window), failed)
    until("the saved choice", lambda: chosen(log_modes(window)).GetElement(0).CurrentName == "None")
    for name in (OWN_LISTS, CRITICAL):
        window.find("Button", name).turn(True)
        equals("the status", lambda: status(window), failed)
        until("the saved state", lambda: not window.find("Button", name).on)
    box, save = window.find("Edit", INCLUDE), window.find("Button", f"Save {INCLUDE}")
    box.set("typed.exe")
    save.press()
    stays("the error, the text, and Save", lambda: status(window) == failed and box.value == "typed.exe" and save.enabled, 4.6)  # Others go after 4 seconds.
    assert file.read_text(encoding="utf-8") == damaged

    advanced(window, "Talker")
    log_modes(window).choose("Mod logs")
    equals("the status", lambda: status(window), "Saved.")
    equals("the status after a while", lambda: status(window), "Running", 6)


@scenario("talk")
def drafts_on_advanced(run):
    """Advanced keeps the draft, has Apply only while something is unsaved, and keeps text in the JSON box that isn't saved."""
    app = run.app("talk")
    window = app.open_settings("talker")
    word, button = window.find("Edit", "Word"), window.find("Button", id="Apply")
    views = [window.find("ListItem", name) for name in ("Settings", "Advanced")]
    advanced(window)
    assert not button.exists and not window.find("Button", id="Restore").exists
    views[0].select()
    word.set("draft")
    advanced(window)
    assert button.enabled and not window.find("Button", id="Restore").exists
    views[0].select()
    equals("the draft", lambda: word.value, "draft")
    assert app.saved("talker")["Word"] == "one"
    advanced(window)
    go(window, "Visitor")
    assert views[0].selected and not views[1].selected and word.value == "one"
    advanced(window, "Talker")
    button.press()
    saves(app, "talker", Word="draft")
    until("no Apply", lambda: not button.exists)
    equals("the word that the mod got", lambda: noted(app, "talker").get("Word"), "draft")

    box = window.find("Edit", "Settings of Talker as JSON")
    window.find("Button", "Load").press()
    until("the settings as JSON", lambda: '"draft"' in box.value)
    whole = box.value
    typed = whole.replace("draft", "typed")
    box.set(typed)
    advanced(window, "Visitor")
    advanced(window, "Talker")
    assert box.value == typed and window.find("Button", "Save").enabled
    window.close()
    window.expect_dialog("Unsaved settings")
    window.answer(False)
    equals("the open dialog", window.dialog, None)
    assert box.value == typed and app.saved("talker")["Word"] == "draft"
    window.find("Button", "Load").press()
    equals("the settings as JSON", lambda: box.value, whole)
    for text in (typed, "", whole):  # Save shows when the window has seen the text.
        box.set(text)
        equals("Save", lambda: window.find("Button", "Save").enabled, bool(text))
    window.close()
    until("closed Settings", lambda: not window.open)


@scenario("editors")
def mistakes_in_json_and_yaml(run):
    """Text that doesn't fit the mod changes nothing, and the message names the setting or the line."""
    app = run.app("editors")
    window = app.open_settings()
    before = app.saved("editors")
    advanced(window)
    box, save = window.find("Edit", "Settings of Editors Mod as JSON"), window.find("Button", "Save")
    untouched = lambda: app.saved("editors") == before and not window.find("Button", id="Apply").exists
    for text, message in (('{"Color": "blue", "Nope": 1}', "Unknown or duplicate setting Nope"), ('{"Color": "blue", "Size": "big"}', "Size expects an integer"),
                          ("[1]", "Settings must be a JSON object"),
                          ('{"Color": {"a": 1}}', "Color expects a single value")):
        box.set(text)
        save.press()
        equals("the status", lambda: status(window), message)
        assert untouched() and box.value == text
    window.find("Button", "Load").press()

    window.find("ListItem", "Settings").select()
    yaml = as_text(window)
    whole, shown = yaml.value, lambda name: window.find("RadioButton", name).selected
    marked = lambda: yaml.read("selection", lambda element: yaml.need(element, "Text").GetSelection().GetElement(0).GetText(-1))
    for text, message in (('Color: blue\nSize: "x', "YAML line "), ("Color: blue\nNope: 1", "Unknown or duplicate setting Nope"),
                          ("Color: blue\nSize: big", "Size expects an integer"), ("Color: blue\nSlide: 500", "Slide expects an integer between 0 and 100")):
        for leave in (lambda: apply(window), window.find("RadioButton", "Visual").select):
            yaml.set("Color: green")  # Another change takes the message away.
            equals("the status", lambda: status(window), "Unsaved changes")
            yaml.set(text)
            leave()
            until(f"the message {message!r}", lambda: status(window).startswith(message))
            until("the settings as text", lambda: shown("Text") and not shown("Visual"))
            assert yaml.value.splitlines() == text.splitlines() and app.saved("editors") == before
            equals("the selected line", marked, text.splitlines()[1])
    # The text is also kept on the way to Advanced and back.
    advanced(window)
    window.find("ListItem", "Settings").select()
    assert yaml.value.splitlines() == text.splitlines() and shown("Text") and app.saved("editors") == before
    yaml.set(whole)
    window.find("RadioButton", "Visual").select()
    equals("the color", lambda: window.find("Edit", "Color").value, "red")
    assert not window.find("Button", id="Apply").enabled
    # As in Windhawk, JSON can go beyond the range of a number.
    advanced(window)
    box.set('{"Slide": 500}')
    save.press()
    equals("the saved number", lambda: app.saved("editors").get("Slide"), 500)


@scenario("talk")
def yaml_drafts(run):
    """Settings as text show the draft of the form and the other way around, and keep comments until the form is used."""
    app = run.app("talk")
    window = app.open_settings("talker")
    word, form = window.find("Edit", "Word"), window.find("RadioButton", "Visual")
    lines = lambda: as_text(window).value.splitlines()
    word.set("unsaved")
    assert lines() == ["Word: unsaved", "Size: 7"]
    text = ["# Mine", "Word: written # here", "Size: 8"]
    as_text(window).set("\r".join(text))
    form.select()
    equals("the editor", lambda: word.value, "written")
    assert app.saved("talker")["Word"] == "one"
    apply(window)
    saves(app, "talker", Word="written", Size=8)
    equals("the word that the mod got", lambda: noted(app, "talker").get("Word"), "written")
    assert lines() == text

    # Apply takes the text as it is, and the page stays as it is.
    text[1] = "Word: again # here"
    as_text(window).set("\r".join(text))
    apply(window)
    saves(app, "talker", Word="again", Size=8)
    equals("the word that the mod got", lambda: noted(app, "talker").get("Word"), "again")
    assert window.find("RadioButton", "Text").selected and lines() == text
    window.close()
    until("closed Settings", lambda: not window.open)
    window = app.open_settings("talker")
    word, form = window.find("Edit", "Word"), window.find("RadioButton", "Visual")
    assert word.value == "again" and lines() == text

    form.select()
    word.set("form")
    assert lines() == ["Word: form", "Size: 8"]


@scenario("editors", "talk")
def options_of_a_single_module(run):
    """An app with one module has the app's options on Advanced, because it has no sidebar. Quit there asks and ends everything."""
    names = [("Button", "Start in tray"), ("ComboBox", "Run at startup"), ("Button", "Quit")]
    app = run.app("talk")
    window = app.open_settings("talker")
    advanced(window)
    assert window.find(id="Startup").exists and not any(window.find(kind, name).exists for kind, name in names)
    app.stop()
    until("the end of the first app", lambda: not run.processes.running())

    app = run.app("editors")
    window = app.open_settings()
    assert not any(window.find(id=id).exists for id in ("StartInTray", "Startup", "ShowLog"))
    advanced(window)
    tray, startup, quit = (window.find(kind, name) for kind, name in names)
    assert chosen(startup).GetElement(0).CurrentName == "Off" and not tray.enabled and quit.enabled
    quit.press()
    window.expect_dialog("Quit Editors?")
    window.answer(False)
    equals("the open dialog", window.dialog, None)
    stays("the app", lambda: app.alive and window.open and app.state("editors") == "running")
    quit.press()
    window.expect_dialog("Quit Editors?")
    window.answer(True)
    until("the end of all its processes", lambda: not app.alive and not run.processes.running(), 15)
