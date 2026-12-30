"""Scenarios for Home, the sidebar, the tray menu, and the progress window."""

import contextlib
import http.server
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import threading
import time
import uuid

from .apps import MENU, SYMBOL_TARGET, TARGET, mod
from .driver import C, CLOSE, LEFT_CLICK, RIGHT_CLICK, TRAY_MESSAGE, W, App, Window, equals, kernel32, ntdll, picture, runtime, send, stays, task, until, unwritable, user32, write_picture
from .scenario import scenario

CMD = pathlib.Path(os.environ["SystemRoot"]) / "System32/cmd.exe"


def go(window, page):
    """Open a page from the sidebar: "Home", or an entry of the app."""
    window.find("ListItem", page, inside=window.find(id="MenuItemsHost")).select()


def card(window, name):
    """What the card of an entry on Home says about its state. The sidebar has some of the same texts."""
    lines = [line for line in window.tree() if line[1] == "Text"]
    texts = [line[2] for line in lines[next(index for index, line in enumerate(lines) if line[3] == "ModuleTitle") + 1:]]
    return texts[texts.index(name) + 1]


@scenario("several")
def visit_every_page(run):
    """Every page of an app with several modules opens, has something on it, and has no control without a name."""
    app = run.app("several")
    window = app.open_settings()
    title = lambda: window.find("Text", id="ModuleTitle").name
    checked = []

    def check(page, *expected):
        for text in expected:
            window.shows(text)
        assert not window.unnamed(), f"{page}: {window.unnamed()}"
        checked.append(page)
    equals("the title", title, "Several")
    for name in ("Plain", "Paged", "Inside", "Pair"):
        assert window.find("Button", f"Open {name}").enabled and window.find("Button", f"Turn on {name}").on
    assert [line[2] for line in window.tree() if line[1] == "Button" and line[2].startswith("Open ")] == ["Open Plain", "Open Paged", "Open Inside", "Open Pair"]
    until("the state of each entry on Home", lambda: {"Running", "Waiting for windstrap-ui-target.exe"} <= set(window.texts()))
    check("Home", "Two modules as one.")
    for page, *expected in (("Plain", "This module has no settings."), ("Paged", "Group A"), ("Inside", "Text"), ("Pair", "First", "Second", "Group D")):
        go(window, page)
        equals("the title", title, page)
        check(page, *expected)
        window.find("ListItem", "Advanced").select()
        check(f"{page}, Advanced", "Debug logging")
    go(window, "Paged")
    for group in "ABC":
        window.find("Button", f"Group {group}").press()
        until("the settings of the group", lambda: window.find("Edit", f"Text {group}").exists)
        check(f"Group {group}", f"Switch {group}")
        window.find("Button", "Paged", inside=window.find(id="Crumbs")).press()
        equals("the title", title, "Paged")
    go(window, "Home")
    equals("the title", title, "Several")
    window.find("Button", "Open Paged").press()
    equals("the title", title, "Paged")
    assert len(checked) == 12 and app.alive


@scenario("several")
def damaged_options(run):
    """Finding 5: Home and the module's page say that its saved options can't be read, and turning it off and on starts over."""
    damaged = '{"enabled": false, "exclude": ["other.exe"'
    app = run.app("several", files={"plain/preferences.json": damaged})
    window = app.open_settings()
    window.shows("The saved options can't be read. Turn the module off and on to start over.")
    assert "Running" in window.texts() and app.state("plain") == "stopped"
    go(window, "Plain")
    status = lambda: window.find("Text", id="Status").name
    window.find("ListItem", "Advanced").select()
    window.find("ComboBox", "Debug logging").choose("Mod logs")
    equals("the status", status, "Could not save this option.")
    file = app.data / "plain" / "preferences.json"
    assert file.read_text() == damaged
    switch = window.find("Button", id="EntryEnabled")
    switch.turn(False)
    equals("the module's options", lambda: app.options("plain"), {"enabled": False})
    until("a switch that is off", lambda: switch.enabled and not switch.on)
    switch.turn(True)
    equals("the module's state", lambda: app.state("plain"), "running")
    equals("the status", status, "Running")
    assert app.options("plain") == {"enabled": True} and (app.data / "plain" / "preferences-damaged.json").read_text() == damaged


@scenario("several")
def turn_off_and_on(run):
    """The switches on Home, on a module's page, and in the tray menu show and change the same state."""
    app = run.app("several")
    window = app.open_settings()
    home = window.find("Button", "Turn on Plain")
    equals("the module's state", lambda: app.state("plain"), "running")
    home.turn(False)
    equals("the module's state", lambda: app.state("plain"), "stopped")
    equals("the card", lambda: (card(window, "Plain"), home.on), ("Off", False))
    assert app.options("plain")["enabled"] is False
    home.turn(True)
    equals("the module's state", lambda: app.state("plain"), "running")
    equals("the card", lambda: (card(window, "Plain"), home.on), ("Running", True))
    assert app.options("plain")["enabled"] is True
    app.tray_menu("Disable Plain")
    equals("the card", lambda: (card(window, "Plain"), home.on), ("Off", False))
    assert app.tray_menu("Enable Plain")[1:3] == ["Enable Plain", "Restart Plain"]
    equals("the module's state", lambda: app.state("plain"), "running")
    until("the switch on Home", lambda: home.on)
    pid = app.pid("plain")
    assert "Disable Plain" in app.tray_menu("Restart Plain")
    until("another process", lambda: app.pid("plain") not in (0, pid) and app.state("plain") == "running", 10)
    app.tray_menu("Disable Plain")
    go(window, "Plain")
    until("the switch on the module's page", lambda: not window.find("Button", id="EntryEnabled").on)
    equals("the status", lambda: window.find("Text", id="Status").name, "Off")
    assert app.ask(runtime.QUIT) == 1
    until("the end of the app", lambda: not app.alive and not window.open, 15)


def left_click(app):
    """Left-click the tray icon. Like Windows, this lets the app come to the front."""
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    user32.AllowSetForegroundWindow(app.process.pid)
    user32.PostMessageW(app.host, TRAY_MESSAGE, 0, LEFT_CLICK)


def start_again(app, *arguments):
    """Start the app's program while it is already running, and wait until that second process has ended."""
    return subprocess.run([app.process.args[0], *arguments], timeout=15).returncode


@scenario("several")
def open_and_quit_from_the_tray(run):
    """The tray icon opens Settings or brings it back, X closes only Settings, a second start finds the first one, and Quit ends every process."""
    app = run.app("several")
    equals("the module's state", lambda: app.state("plain"), "running")
    until("the tray icon", app.has_icon)
    host = run.processes.running()
    left_click(app)
    handle = until("Settings", app.settings_window, 15)[0]
    window = app.open_settings()
    assert window.handle == handle
    go(window, "Paged")
    title = lambda: window.find("Text", id="ModuleTitle").name
    equals("the title", title, "Paged")
    window.minimize()
    left_click(app)
    until("Settings in front", lambda: window.in_front)
    assert title() == "Paged" and app.settings_window() == [handle]

    pid = app.pid("plain")
    window.close()
    until("the end of the Settings process", lambda: set(run.processes.running()) == set(host))
    assert app.alive and app.has_icon() and app.pid("plain") == pid and app.state("plain") == "running"

    assert app.tray_menu() == ["Settings", "Disable Plain", "Restart Plain", "", "Quit"]  # Escape
    stays("nothing happened", lambda: app.alive and not app.settings_window() and app.pid("plain") == pid)
    assert start_again(app, "-tray-only") == 0
    stays("nothing happened", lambda: app.alive and not app.settings_window())
    assert start_again(app) == 0
    until("Settings in the first app", app.settings_window, 15)
    window = app.open_settings()
    window.close()
    until("the end of the Settings process", lambda: set(run.processes.running()) == set(host))
    app.tray_menu("Settings")
    until("Settings", app.settings_window, 15)
    app.open_settings()

    app.tray_menu("Quit")
    until("the end of every process", lambda: not run.processes.running(), 15)
    app = run.app("several")
    equals("the module's state", lambda: app.state("plain"), "running")
    app.tray_menu("Quit")
    until("the end of every process", lambda: not run.processes.running(), 15)


def status(window, page):
    """What a module's page says about it."""
    go(window, page)
    equals("the title", lambda: window.find("Text", id="ModuleTitle").name, page)
    return lambda: window.find("Text", id="Status").name


@scenario("states")
def combined_modules(run):
    """The switch, the tray menu, and the state of a combined module stand for all its members."""
    app = run.app("states")
    window = app.open_settings()
    switch, members = window.find("Button", "Turn on Crew"), ("slow", "quitter")
    states = lambda: [app.state(module) for module in members]
    saved = lambda: [app.options(module).get("enabled", True) for module in members]
    equals("the members' states", states, ["running"] * 2)
    window.shows("Slow \u00b7 Quitter")  # The description, which the author didn't write.
    until("the module in its process", lambda: "quitter" in app.reported())
    assert app.apply("quitter", Exit=3)
    window.shows("Quitter: The module exited (3)")
    equals("the status", status(window, "Crew"), "Quitter: The module exited (3)")
    assert app.state("slow") == "running"
    go(window, "Home")
    switch.turn(False)
    equals("the members' states", states, ["stopped"] * 2)
    assert saved() == [False] * 2
    until("the switch", lambda: switch.enabled and not switch.on)
    switch.turn(True)
    equals("the members' states", states, ["running"] * 2)
    assert saved() == [True] * 2 and app.ask(runtime.DISABLE, "slow") == 1
    window.shows("1 of 2 modules on")
    until("the switch", lambda: switch.enabled and switch.on)

    # The menu says Disable while any member is on.
    labels = ["Open R&&D", "", "Disable Q&&A", "Again &&&& again", "Disable Moody", "Restart Moody", "", "Quit"]
    assert app.tray_menu("Disable Q&&A") == labels
    equals("the members' states", states, ["stopped"] * 2)
    assert saved() == [False] * 2
    assert app.tray_menu("Enable Q&&A") == [label.replace("Disable Q", "Enable Q") for label in labels]
    equals("the members' states", states, ["running"] * 2)
    assert saved() == [True] * 2
    before = [app.pid(module) for module in members]
    app.tray_menu("Again &&&& again")
    until("a new process for each member", lambda: states() == ["running"] * 2 and not {0, *before} & {app.pid(module) for module in members}, 10)



@scenario("states")
def stopping(run):
    """While a module stops, its switch and its items in the tray menu can't be used. One that doesn't end is ended after 6.5 seconds."""
    app = run.app("states")
    window = app.open_settings()
    switch = window.find("Button", "Turn on Moody")
    equals("the module's state", lambda: app.state("moody"), "running")
    assert app.apply("moody", Wait=2500) == 5
    switch.turn(False)
    until("a disabled switch", lambda: not switch.enabled and "Stopping\u2026" in window.texts())
    assert app.state("moody") == "stopping"
    app.tray_menu()
    assert app.gray == {"Enable Moody", "Restart Moody"}, app.gray
    until("the end of the module", lambda: app.state("moody") == "stopped" and switch.enabled and not switch.on)
    app.tray_menu()
    assert app.gray == {"Restart Moody"}, app.gray

    switch.turn(True)
    equals("the module's state", lambda: app.state("moody"), "running")
    until("the switch", lambda: switch.enabled and switch.on)
    app.tray_menu()
    assert not app.gray, app.gray
    assert app.apply("moody", Wait=60000) == 5
    began = time.monotonic()
    switch.turn(False)
    until("a disabled switch", lambda: not switch.enabled)
    until("a switch that works again", lambda: switch.enabled and app.state("moody") == "stopped", 8)
    assert 5 < time.monotonic() - began < 8.5
    assert app.options("moody")["enabled"] is False
    switch.turn(True)
    equals("the module's state", lambda: app.state("moody"), "running")


@scenario("several")
def quick_clicks(run):
    """After several quick clicks on a switch, it shows what is saved and what the module does."""
    app = run.app("several")
    window = app.open_settings()
    switch = window.find("Button", "Turn on Plain")
    equals("the module's state", lambda: app.state("plain"), "running")
    agree = lambda: switch.enabled and app.state("plain") == ("running" if app.options("plain").get("enabled", True) else "stopped") and \
        switch.on == app.options("plain").get("enabled", True)
    preferences = app.data / "plain" / "preferences.json"
    saved = lambda: preferences.stat().st_mtime_ns if preferences.exists() else 0
    for count in (2, 5, 4):
        before = saved()
        switch.click(count=count)
        until("a click to arrive", lambda: saved() != before)  # Until then, everything still agrees as before.
        until("agreement", agree, 10)
        stays("the switch, the file, and the module agree", agree)
        assert "enabled" in app.options("plain"), "No click arrived"


@scenario("states")
def failures(run):
    """A module that ended by itself or couldn't load says so as an error, and starts again when it is asked to."""
    app = run.app("states")
    target = run.program(CMD, TARGET)
    window = app.open_settings()
    window.shows("The module could not be loaded")
    window.shows(f"Couldn't load into {TARGET}")
    window.shows("No target processes")
    shown = status(window, "Refuser")
    equals("the status", shown, "The module could not be loaded")
    switch = window.find("Button", id="EntryEnabled")
    assert switch.on

    shown = status(window, "Moody")
    equals("the status", shown, "Running")
    until("the module in its process", lambda: "moody" in app.reported())
    pid = app.pid("moody")
    app.apply("moody", Exit=7)
    equals("the status", shown, "The module exited (7)")
    assert app.pid("moody") == 0 and switch.on
    switch.turn(False)
    equals("the status", shown, "Off")
    switch.turn(True)
    equals("the status", shown, "Running")
    assert app.pid("moody") not in (0, pid) and app.state("moody") == "running"
    # Windhawk's header for tool mods ends the process itself if WhTool_ModInit refuses.
    app.apply("moody", Exit=0, Load=0)
    window.find("ListItem", "Advanced").select()
    restart = window.find("Button", "Restart Moody")
    restart.press()
    equals("the status", shown, "The module exited (1)")
    app.apply("moody", Load=1)
    restart.press()
    equals("the status", shown, "Running")
    shown = status(window, "Stranger")
    equals("the status", shown, f"Couldn't load into {TARGET}")
    app.apply("stranger", Load=1)
    switch.turn(False)
    equals("the status", shown, "Off")
    switch.turn(True)
    equals("the status", shown, f"Running in {TARGET}")

    shown = status(window, "Guest")
    equals("the status", shown, f"Running in {TARGET}")
    second = run.program(CMD, TARGET)
    equals("the status", shown, f"Running in {TARGET} (2 processes)")
    for process in (target, second):
        process.kill()
        process.wait(5)
    equals("the status", shown, f"Waiting for {TARGET}")

    shown = status(window, "Aimless")
    equals("the status", shown, "No target processes")
    assert app.ask(runtime.PROCESSES, 'aimless {"include": ["' + TARGET + '"]}') == 1
    third = run.program(CMD, TARGET)  # It ends when this is forgotten, because that closes its input.
    equals("the status", shown, f"Running in {TARGET}")
    assert third.poll() is None


@scenario("several")
def switch_that_cannot_be_saved(run):
    """If the choice can't be saved, Home and the module's page say so, the switch goes back, and the module goes on."""
    app = run.app("several", files={"plain/preferences.json": {"enabled": True}})
    window = app.open_settings()
    equals("the module's state", lambda: app.state("plain"), "running")
    pid, file = app.pid("plain"), app.data / "plain" / "preferences.json"
    refused = "Could not change whether the module is enabled."
    file.chmod(stat.S_IREAD)
    try:
        for name in ("Turn on Plain", None):
            if not name:
                go(window, "Plain")
            switch = window.find("Button", name, id=None if name else "EntryEnabled")
            switch.turn(False)
            window.shows(refused)
            until("the switch goes back", lambda: switch.on)
            assert app.pid("plain") == pid and app.state("plain") == "running" and app.options("plain") == {"enabled": True}
    finally:
        file.chmod(stat.S_IWRITE)
    switch.turn(False)
    equals("the module's state", lambda: app.state("plain"), "stopped")
    until("no message", lambda: refused not in window.texts())


@scenario("several")
def paused_after_crashes(run):
    """After two crashes of Explorer within a minute, the modules inside other programs are paused until Resume, also after another start."""
    app = run.app("several")
    target = run.program(CMD, TARGET)
    until("the module in the program", lambda: "inside" in app.reported())
    pid = until("the other module", lambda: app.pid("plain"))

    def crash():
        """What the host gets when Windows logs a crash of Explorer."""
        user32.PostMessageW(app.host, runtime.EXPLORER_CRASHED, 0, 0)
    crash()
    stays("one crash changes nothing", lambda: app.state("inside") == "running" and not app.settings_window())
    crash()
    until("Settings", app.settings_window, 15)
    window = app.open_settings()
    title, resume = "Some modules are paused", window.find("Button", "Resume")
    window.shows(title)
    window.shows("Paused")
    until("the module out of the program", lambda: not runtime.loaded(target.pid, app.data / "engine" / "Mods"))
    assert app.state("plain") == "running" and app.pid("plain") == pid
    equals("the status", status(window, "Plain"), "Running")
    window.shows(title)
    equals("the status", status(window, "Inside"), "Paused")
    window.find("ListItem", "Advanced").select()
    window.shows(title)

    app.tray_menu("Quit")
    until("the end of the app", lambda: not app.alive and not window.open, 15)
    app = run.app("several", clean=False)
    equals("the module's state", lambda: app.state("plain"), "running")
    window = app.open_settings()
    window.shows(title)
    shown = status(window, "Inside")
    equals("the status", shown, "Paused")
    assert json.loads((app.data / "host.json").read_text())["enginePaused"] is True
    switch, resume = window.find("Button", id="EntryEnabled"), window.find("Button", "Resume")
    switch.turn(False)
    equals("the status", shown, "Off")
    resume.press()
    until("no bar", lambda: title not in window.texts())
    assert json.loads((app.data / "host.json").read_text())["enginePaused"] is False
    stays("the module that is off stays off", lambda: shown() == "Off" and not runtime.loaded(target.pid, app.data / "engine" / "Mods"))
    switch.turn(True)
    equals("the status", shown, f"Running in {TARGET}")

    crash()
    crash()
    equals("the status", shown, "Paused")
    resume.press()
    equals("the status", shown, f"Running in {TARGET}")
    until("no bar", lambda: title not in window.texts())


@scenario("halves")
def half_that_ended(run):
    """If the own process of a module ends by itself, the module also leaves the other programs, until Restart, off and on, or Resume."""
    app, target = run.app("halves"), run.program(CMD, TARGET)
    id, name = "hybrid-probe", "Hybrid Tool Mod Test"
    window = app.open_settings(id)
    shown = lambda: window.find("Text", id="Status").name
    inside = lambda: any(id in library for library in runtime.loaded(target.pid, app.data / "engine" / "Mods"))

    def end():
        until("both halves", lambda: app.state(id) == "running" and app.pid(id) and inside(), 10)
        os.kill(app.pid(id), 15)
        equals("the status", shown, "The module exited (15)")
        until("the module out of the other program", lambda: not inside())
        stays("the module is stopped", lambda: app.state(id) == "stopped" and not inside() and shown() == "The module exited (15)")
    end()
    window.find("ListItem", "Advanced").select()
    window.find("Button", f"Restart {name}").press()
    end()
    switch = window.find("Button", id="EntryEnabled")
    switch.turn(False)
    equals("the status", shown, "Off")
    switch.turn(True)
    end()
    for _ in range(2):
        user32.PostMessageW(app.host, runtime.EXPLORER_CRASHED, 0, 0)
    window.shows("Some modules are paused")
    window.find("Button", "Resume").press()
    until("both halves", lambda: app.state(id) == "running" and app.pid(id) and inside(), 10)
    assert target.poll() is None


@scenario(limit=120)
def update_copied_over_the_app(run):
    """A later build that is copied over the app replaces it. It keeps the settings, says its version on Advanced, and the earlier build's folder goes."""
    folder = run.folder / "update"
    folder.mkdir()
    project = {"version": 1, "appId": str(uuid.uuid4()), "name": "Updated", "modules": [{"source": str(mod(folder, "updated", "Updated Mod", "- Word: one\n  $name: Word"))}], "tray": MENU}
    for version, name in (("1.4", "app"), ("1.5 beta", "new")):
        runtime.pipeline.build(run.kit, folder, project | {"output": str(folder / name), "appVersion": version})
    first, second = (runtime.pipeline.app_folder(folder / name) for name in ("app", "new"))
    assert first.name < second.name

    def start(version, build):
        app = App(folder / "app", "Updated")
        run.started.append(app)
        window = app.open_settings()
        window.find("ListItem", "Advanced").select()
        until("the version", lambda: f"Updated {version} \u00b7 build {build.name}" in window.texts())
        window.find("ListItem", "Settings").select()
        return app, window
    app, window = start("1.4", first)
    window.find("Edit", "Word").set("mine")
    window.find("Button", id="Apply").press()
    equals("the saved word", lambda: app.saved("updated")["Word"], "mine")
    app.tray_menu("Quit")
    until("the end of the app", lambda: not app.alive and not run.processes.running(), 15)
    shutil.copytree(folder / "new", folder / "app", dirs_exist_ok=True)
    app, window = start("1.5 beta", second)
    assert window.find("Edit", "Word").value == "mine" and app.saved("updated")["Word"] == "mine"
    equals("the module's state", lambda: app.state("updated"), "running")
    until("the earlier build to be gone", lambda: not first.exists(), 10)


@scenario("several")
def settings_that_hangs(run):
    """Settings that hangs while it closes is ended after 5 seconds, and the app goes on. If it hangs while it's open, Quit ends it with the app."""
    def suspend(window):
        process = C.c_void_p(kernel32.OpenProcess(0x800, False, window.pid))
        assert not ntdll.NtSuspendProcess(process)
        kernel32.CloseHandle(process)
        return time.monotonic()
    app = run.app("several")
    window = app.open_settings()
    equals("the module's state", lambda: app.state("plain"), "running")
    pid, began = app.pid("plain"), suspend(window)
    assert app.ask(runtime.SETTINGS_CLOSED) == 1  # What Settings says right before it ends
    until("the end of Settings", lambda: window.pid not in run.processes.running(), 10)
    assert 4.5 < time.monotonic() - began < 8 and app.alive and app.pid("plain") == pid, time.monotonic() - began

    suspend(app.open_settings())
    app.tray_menu("Quit")
    until("the end of every process", lambda: not app.alive and not run.processes.running(), 10)


@scenario("several")
def quit_from_the_sidebar(run):
    """Quit in the sidebar asks first. Cancel changes nothing, and Quit ends every process. If the app doesn't answer, Settings says so and goes on."""
    app = run.app("several")
    window = app.open_settings()
    item = window.find(id="Quit")
    equals("the module's state", lambda: app.state("plain"), "running")
    pid = app.pid("plain")
    item.select()
    window.expect_dialog("Quit Several?")
    window.answer(False)
    until("a closed dialog", lambda: not window.dialog())
    stays("nothing happened", lambda: app.alive and window.open and app.pid("plain") == pid)

    with app.hanging():
        item.select()
        window.expect_dialog("Quit Several?")
        window.answer(True)
        window.expect_dialog("The app did not respond")
        window.answer(False)
        until("a closed dialog", lambda: not window.dialog())
        go(window, "Paged")
        equals("the title", lambda: window.find("Text", id="ModuleTitle").name, "Paged")
        window.find("Button", "Group A").press()
        assert window.find("Edit", "Text A").value == "first"
    stays("the app goes on", lambda: app.alive and window.open and app.pid("plain") == pid)

    window.find("Button", "Paged", inside=window.find(id="Crumbs")).press()
    item.select()
    window.expect_dialog("Quit Several?")
    window.answer(True)
    until("the end of every process", lambda: not run.processes.running(), 15)


@scenario("several", "editors")
def app_with_a_single_entry(run):
    """An app with one module, or with one combined module, has no Home and no sidebar."""
    def one_group(catalog):
        catalog["modules"] = [module for module in catalog["modules"] if module["id"] in ("first", "second")]
        catalog["tray"] = {"leftClick": "settings", "rightClick": "menu", "items": [{"action": "quit"}]}
    for name, catalog, title, setting in (("editors", None, "Editors Mod", "Color"), ("several", one_group, "Pair", "Word")):
        app = run.app(name, catalog=catalog)
        window = app.open_settings()
        equals("the title", lambda: window.find("Text", id="ModuleTitle").name, title)
        assert window.find("Edit", setting).exists and window.find("Button", id="EntryEnabled").on
        assert not any(window.find("ListItem", page).exists for page in ("Home", title)), "There is a sidebar"
        assert not any(window.find(id=id).exists for id in ("StartInTray", "Startup"))
        app.stop()


@scenario("several")
def clicks_on_the_tray_icon(run):
    """Each mouse button does what the project says: open Settings, open the menu, or nothing."""
    def tray(left, right):
        return lambda catalog: catalog["tray"].update(leftClick=left, rightClick=right)
    quiet = lambda app: app.alive and not app.settings_window() and not runtime.windows(app.process.pid, "#32768")
    app = run.app("several", catalog=tray("menu", "none"))
    user32.PostMessageW(app.host, TRAY_MESSAGE, 0, RIGHT_CLICK)
    stays("nothing opens", lambda: quiet(app))
    app.tray_menu("Disable Plain", click=LEFT_CLICK)
    equals("the module's state", lambda: app.state("plain"), "stopped")
    app.stop()
    app = run.app("several", catalog=tray("none", "settings"))
    user32.PostMessageW(app.host, TRAY_MESSAGE, 0, LEFT_CLICK)
    stays("nothing opens", lambda: quiet(app))
    user32.PostMessageW(app.host, TRAY_MESSAGE, 0, RIGHT_CLICK)
    until("Settings", app.settings_window, 15)


@scenario("several")
def app_without_an_icon(run):
    """An app that never has an icon opens Settings when it is started, also a second time, and goes on when Settings is closed."""
    app = run.app("several", catalog=lambda catalog: catalog["tray"].update(icon="never"))
    until("Settings", app.settings_window, 15)
    window = app.open_settings()
    assert window.find(id="StartInTray").name == "Start hidden: On"
    window.close()
    until("Settings closed", lambda: not app.settings_window() and len(runtime.windows(app.process.pid, "Windstrap.TrayHost")) == 1)
    stays("the app goes on", lambda: app.alive and not app.has_icon() and app.state("plain") == "running")
    assert start_again(app) == 0
    until("Settings", app.settings_window, 15)
    assert app.alive and not app.has_icon()


@scenario("several")
def start_with_windows(run):
    """With -tray-only, as the startup task starts it, the app only shows its icon, or also Settings if Start in tray is off."""
    app = run.app("several", "-tray-only")
    until("the tray icon", app.has_icon)
    equals("the module's state", lambda: app.state("plain"), "running")
    stays("Settings closed", lambda: not app.settings_window())
    assert app.open_settings().find(id="StartInTray").name == "Start in tray: On"
    app.stop()
    app = run.app("several", "-tray-only", files={"window.json": {"startInTray": False}})
    until("Settings", app.settings_window, 15)
    assert app.has_icon() and app.open_settings().find(id="StartInTray").name == "Start in tray: Off"


@scenario("several")
def startup_menu(run):
    """Startup offers each way to start with Windows and marks the current one. Escape changes nothing. Nothing is chosen here."""
    def choices(window):
        window.find(id="Startup").select()
        items = until("the menu", lambda: window.find("MenuItem", "Off").exists and [item for item in ("Off", "On", "Normal", "Administrator") if window.find("MenuItem", item).exists])
        assert window.find("MenuItem", "Off").on and not any(window.find("MenuItem", item).on for item in items[1:])
        window.front()
        window.keys("escape")
        until("a closed menu", lambda: not window.find("MenuItem", "Off").exists)
        assert window.find(id="Startup").name == "Run at startup: Off" and not window.find(id="StartInTray").enabled
        return items
    app = run.app("several")
    assert choices(app.open_settings()) == ["Off", "Normal", "Administrator"]
    app.stop()
    app = run.app("several", catalog=lambda catalog: catalog.update(administrator=True))
    assert choices(app.open_settings()) == ["Off", "On"]


@scenario("several")
def folder_that_cannot_be_written(run):
    """An app in a folder where it can't save says so and ends."""
    bundle, name = run.bundles["several"]
    run.app("several").stop()  # Without data of an earlier scenario
    with unwritable(bundle / "data"):
        process = subprocess.Popen([bundle / f"{name}.exe"])
        box = until("the message", lambda: runtime.windows(process.pid, "#32770"), 15)[0]
        text = C.create_unicode_buffer(1024)
        until("the text of the message", lambda: send(user32.GetDlgItem(C.c_void_p(box), 0xFFFF), 0xD, 1024, C.addressof(text)))  # The window exists before its text.
        assert text.value == "Several can't save changes in its folder. Move it to another one.", text.value
        user32.PostMessageW(box, CLOSE, 0, 0)
        until("the end of every process", lambda: not run.processes.running())


@scenario("several")
def program_of_an_administrator(run):
    """A module for a program that runs with more rights than the app says what is missing. Windows itself keeps the app out of dwm.exe."""
    assert not C.windll.shell32.IsUserAnAdmin(), "Run this without administrator rights. Otherwise the module would really load into dwm.exe"

    def for_dwm(catalog):
        module = next(module for module in catalog["modules"] if module["id"] == "inside")
        module["targets"] = module["metadata"]["include"] = ["dwm.exe"]
    app = run.app("several", catalog=for_dwm)
    window = app.open_settings()
    window.shows("Loading into dwm.exe requires administrator privileges")
    equals("the status", status(window, "Inside"), "Loading into dwm.exe requires administrator privileges")


@scenario("several")
def picture_behind_home(run):
    """The picture is only on Home. If it can't be opened, Home looks as it does without one."""
    bundle, _ = run.bundles["several"]
    folder = runtime.pipeline.app_folder(bundle) / "resources"
    write_picture(folder / "red.png", 64, 64, b"\0\0\xff\0" * 64 * 64)
    (folder / "broken.png").write_bytes(b"not a picture")

    def reds(window):
        """How many pixels are clearly red."""
        width, height, pixels = picture(window.handle)
        return sum(red - green > 100 and red - blue > 100 for blue, green, red in zip(pixels[0::4], pixels[1::4], pixels[2::4]))
    plain = height = None
    for file in (None, "resources/broken.png", "resources/red.png", "wallpaper"):
        app = run.app("several", catalog=lambda catalog: catalog.update(backdrop=file) if file else None)
        window = app.open_settings()
        until("the state of each entry", lambda: {"Running", f"Waiting for {TARGET}"} <= set(window.texts()))
        title, top = window.find("Text", id="ModuleTitle"), window.find(id="TitleBar")
        place = lambda: title.area[1] - top.area[1]
        if file is None:
            plain, height = reds(window), place()
        elif file == "wallpaper":
            path = C.create_unicode_buffer(1024)
            user32.SystemParametersInfoW(0x73, 1024, path, 0)  # The user's own wallpaper, if there is one
            until("room for the wallpaper", lambda: place() == (lower if pathlib.Path(path.value).is_file() else height))
        elif file == "resources/broken.png":
            until("the same Home as without a picture", lambda: place() == height and abs(reds(window) - plain) < 50)
        else:
            shown = lambda: reds(window) > plain + 5000
            until("the picture", shown)
            lower = place()
            assert lower > height
            go(window, "Plain")
            until("a page without the picture", lambda: not shown())
            go(window, "Home")
            until("the picture", shown)
        app.stop()


@scenario("editors", "several")
def question_from_a_minimized_window(run):
    """Quit in the tray menu brings Settings to the front with its question, if it is minimized or behind another window."""
    app = run.app("editors")
    window = app.open_settings()
    window.find("Edit", "Color").set("UNSAVED")
    equals("the status", lambda: window.find("Text", id="Status").name, "Unsaved changes")
    window.minimize()

    def quit():
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0x12, 0, 2, 0)
        user32.AllowSetForegroundWindow(app.process.pid)
        app.tray_menu("Quit")
        window.expect_dialog("Quit Editors?")
        until("Settings in front", lambda: window.in_front and not user32.IsIconic(C.c_void_p(window.handle)))
        window.answer(False)
        until("a closed dialog", lambda: not window.dialog())
    quit()
    other = run.app("several").open_settings()
    other.front()
    assert not window.in_front
    quit()
    assert app.alive and window.find("Edit", "Color").value == "UNSAVED"


@scenario("icons")
def icon_and_menu_of_a_module(run):
    """The app's icon is only there while the module has none. The items that the app adds to the module's menu work like in its own menu."""
    app = run.app("icons", files={"tray-menu/preferences.json": {"logging": "mod"}})
    window = app.open_settings()
    switch = window.find("Button", "Turn on Tray Menu Test")
    own_icon = lambda: until("only the module's icon", lambda: "icon 1: 1" in app.log("tray-menu") and not app.has_icon(), 10)
    own_icon()
    added = ["Say &hello", "", "Mod settings\tF2", "", "Restart Tray Menu Test", "Icons settings", "Quit Icons"]
    assert runtime.click(app, [runtime.DOWN, runtime.ENTER]) == ["Disable Plain", "", *added]
    until("Off on Home", lambda: app.state("plain") == "stopped" and not window.find("Button", "Turn on Plain").on)
    assert runtime.click(app, [runtime.DOWN, runtime.DOWN, runtime.ENTER]) == ["Enable Plain", "", *added]
    until("the mod's own item", lambda: "chose 1" in app.log("tray-menu"))
    assert app.state("plain") == "stopped"

    pid = app.pid("tray-menu")
    runtime.click(app, [runtime.UP] * 3 + [runtime.ENTER])
    until("another process", lambda: app.pid("tray-menu") not in (0, pid) and app.state("tray-menu") == "running", 10)
    until("the icon of the new process", lambda: app.log("tray-menu").count("icon 1: 1") == 2 and not app.has_icon(), 10)
    window.close()
    until("Settings closed", lambda: not app.settings_window())
    runtime.click(app, [runtime.UP] * 2 + [runtime.ENTER])
    until("Settings", app.settings_window, 15)
    window = app.open_settings()

    switch.window = window
    switch.turn(False)
    until("the app's icon", app.has_icon)
    switch.turn(True)
    until("the module's icon", lambda: app.log("tray-menu").count("icon 1: 1") == 3 and not app.has_icon(), 10)
    process = kernel32.OpenProcess(1, False, app.pid("tray-menu"))
    assert kernel32.TerminateProcess(C.c_void_p(process), 9)
    kernel32.CloseHandle(process)
    window.shows("The module exited (9)")
    until("the app's icon", app.has_icon)
    assert app.tray_menu("Quit") == ["Settings", "Quit"]
    until("the end of every process", lambda: not run.processes.running(), 15)


class SymbolServer(http.server.ThreadingHTTPServer):
    """Sends a file slowly until finish() is called, and then gives up. With slow = False it says at once that it has none."""
    slow, requests = True, 0

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            server = self.server
            if not self.path.endswith(".pdb"):
                return self.send_error(404)
            server.requests += 1
            if not server.slow:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Length", "1000000")
            self.end_headers()
            finished = server.finished
            with contextlib.suppress(OSError):  # The mod was turned off.
                for step in range(900):
                    self.wfile.write(bytes(10000 if step < 60 else 100))
                    if finished.wait(0.1):
                        break

        def log_message(self, *_):
            pass

    def __init__(self):
        super().__init__(("127.0.0.1", 0), self.Handler)
        self.finished = threading.Event()

    def finish(self):
        self.finished.set()
        self.finished = threading.Event()

    def settings(self, required):
        """The saved settings of a module that uses this server."""
        values = {"Server": f"http://127.0.0.1:{self.server_port}", "Required": int(required)}
        return {"version": 1, "values": values, "draft": values, "yaml": ""}


@contextlib.contextmanager
def symbol_server():
    server = SymbolServer()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server
    finally:
        server.finish()
        server.shutdown()
        server.server_close()


def activity():
    """What Windows says about the user: 1 is away, 2 and 3 are busy with something that fills the screen."""
    state = C.c_int()
    C.windll.shell32.SHQueryUserNotificationState(C.byref(state))
    return state.value


def window_of(handle):
    owner = W.DWORD()
    user32.GetWindowThreadProcessId(handle, C.byref(owner))
    return Window(owner.value, handle)


def progress(app, limit=8):
    """The progress window, once it is there."""
    assert activity() not in (1, 2, 3), "Someone's program fills the screen, or nobody is signed in, so the app doesn't show this window"
    return window_of(until("the progress window", app.progress_window, limit)[0])


PROBE, OTHER = "Symbol Probe Test", "Symbol Other Test"
OFF = {"symbol-other/preferences.json": {"enabled": False}}


@scenario("symbols")
def progress_of_a_long_download(run):
    """A long download shows a small window in the corner. Settings takes its place while it is open. At the end it says so and closes itself."""
    with symbol_server() as server:
        programs = [run.program(CMD, SYMBOL_TARGET), run.program(CMD, TARGET)]
        before = user32.GetForegroundWindow()
        app = run.app("symbols", files={f"{id}/settings.json": server.settings(False) for id in ("symbol-probe", "symbol-other")})
        until("the downloads", lambda: server.requests)
        assert not app.progress_window(), "It came at once"
        window = progress(app)
        window.shows("Loading symbols")
        # The engine loads them for one module at a time, in any order.
        until("a bar that grows", lambda: any(bar.exists and bar.value > 0 for bar in (window.find("ProgressBar", name) for name in (PROBE, OTHER))), 10)
        window.shows("Waiting for symbols")
        assert {PROBE, OTHER} <= set(window.texts()) and len(window.find("ProgressBar").matches()) == 2
        assert "Plain" not in window.texts() and not window.in_front and user32.GetForegroundWindow() == before, "It took the focus"
        assert not window.find("Button", f"Restart {PROBE}").exists
        place, free, taskbar = W.RECT(), W.RECT(), W.RECT()
        user32.GetWindowRect(C.c_void_p(window.handle), C.byref(place))
        user32.SystemParametersInfoW(0x30, 0, C.byref(free), 0)
        user32.GetWindowRect(C.c_void_p(user32.FindWindowExW(None, None, "Shell_TrayWnd", None)), C.byref(taskbar))
        bottom = min(free.bottom, user32.GetSystemMetrics(1) - (taskbar.bottom - taskbar.top))  # The taskbar can be hidden until it is needed.
        assert 0 < free.right - place.right < 40 and 0 < bottom - place.bottom < 40, (place.right, place.bottom, free.right, bottom)

        busy = next(name for name in (PROBE, OTHER) if window.find("ProgressBar", name).exists)
        window.find("Button", "Open settings").press()
        settings = app.open_settings()
        until("no progress window", lambda: not app.progress_window())
        shown = status(settings, busy)
        ring = settings.find("ProgressBar", inside=settings.find(id="Footer")) if settings.find(id="Footer").exists else settings.find("ProgressBar")

        def follows():
            text = shown()
            return "symbols" in text and "%" in text and ring.value == float(text.split("%")[0].split()[-1].strip("(")) > 0
        until("a ring that follows the percentage", follows, 10)
        settings.close()
        until("Settings closed", lambda: not settings.open)
        window = progress(app)
        window.shows("Loading symbols")

        server.slow = False
        server.finish()
        window.shows("Everything is loaded", 10)
        began = time.monotonic()
        until("the window closes itself", lambda: not app.progress_window())
        assert 1 < time.monotonic() - began < 4
        assert app.reported() >= {"symbol-probe", "symbol-other"} and all(program.poll() is None for program in programs)


@scenario("symbols")
def close_the_progress_window(run):
    """Close keeps the window away for this download, which goes on. A short download shows no window at all."""
    with symbol_server() as server:
        program = run.program(CMD, SYMBOL_TARGET)
        app = run.app("symbols", files=OFF | {"symbol-probe/settings.json": server.settings(False)})
        window = progress(app)
        window.find("Button", "Close").press()
        until("no progress window", lambda: not app.progress_window())
        stays("the window stays away", lambda: not app.progress_window(), 3)
        assert "symbol-probe" not in app.reported() and server.requests == 1
        server.finish()
        until("the module in its program", lambda: "symbol-probe" in app.reported(), 10)
        stays("the window stays away", lambda: not app.progress_window(), 1)

        server.slow = False
        assert app.ask(runtime.RESTART, "symbol-probe") == 1
        until("another try", lambda: server.requests > 1, 10)
        until("the module in its program", lambda: "symbol-probe" in app.reported() and app.state("symbol-probe") == "running", 10)
        stays("no window", lambda: not app.progress_window(), 2.5)
        assert program.poll() is None


@scenario("symbols")
def failed_download(run):
    """If a module can't load without its symbols, the window says why and stays. Restart tries again, also after the host didn't answer."""
    failed, reason = "Not everything could be loaded", f"Couldn't load into {SYMBOL_TARGET}"
    with symbol_server() as server:
        program = run.program(CMD, SYMBOL_TARGET)
        app = run.app("symbols", files=OFF | {"symbol-probe/settings.json": server.settings(True)})
        window = progress(app)
        server.finish()
        window.shows(failed, 10)
        window.shows(reason)
        stays("the window", lambda: window.open and failed in window.texts(), 3)
        window.find("Button", "Open settings").press()
        until("Settings", app.settings_window, 15)
        settings = window_of(app.settings_window()[0])
        equals("the module that failed", lambda: settings.find("Text", id="ModuleTitle").name, PROBE)
        equals("the status", lambda: settings.find("Text", id="Status").name, reason)
        until("no progress window", lambda: not app.progress_window())
        go(settings, "Home")
        settings.shows(reason)
        settings.close()
        until("Settings closed", lambda: not settings.open)

        assert app.ask(runtime.RESTART, "symbol-probe") == 1
        window = progress(app, 12)
        # The window can see the failure before the host reports it, and must not say that everything is loaded.
        with app.hanging():
            server.finish()
            window.shows(reason, 10)
            stays("the title fits", lambda: window.open and failed in window.texts(), 2.5)
        window.shows(failed, 10)
        restart = window.find("Button", f"Restart {PROBE}")
        until("Restart, once the host has reported the failure too", lambda: restart.exists)
        with app.hanging():
            restart.press()
            window.shows("Could not restart the module.")
        tries = server.requests
        restart.press()
        until("another try", lambda: server.requests > tries, 10)
        window.shows("Loading symbols")
        until("no message", lambda: "Could not restart the module." not in window.texts() and not restart.exists)
        server.finish()
        window.shows(failed, 10)

        app.apply("symbol-probe", Required=0)
        server.slow = False
        restart.press()
        until("the module in its program", lambda: "symbol-probe" in app.reported() and app.state("symbol-probe") == "running", 10)
        until("the window closes itself", lambda: not app.progress_window(), 8)
        assert program.poll() is None


@scenario("symbols")
def progress_behind_a_full_screen(run):
    """If the app started with Windows, the progress window waits until no program fills the screen."""
    with symbol_server() as server:
        program = run.program(CMD, SYMBOL_TARGET)
        assert activity() not in (1, 2, 3), "Another program fills the screen"
        cover = subprocess.Popen([sys._base_executable, "-c", "import tkinter; window = tkinter.Tk(); window.attributes('-fullscreen', True); window.mainloop()"])
        handle = until("a window that fills the screen", lambda: [found for found in runtime.windows(cover.pid, "TkTopLevel") if user32.IsWindowVisible(C.c_void_p(found))], 15)[0]
        Window(cover.pid, handle).front()
        until("Windows to notice it", lambda: activity() in (2, 3), 10)
        app = run.app("symbols", "-tray-only", files=OFF | {"symbol-probe/settings.json": server.settings(False)})
        until("the download", lambda: server.requests, 10)
        stays("no window", lambda: not app.progress_window(), 4)
        assert "symbol-probe" not in app.reported()
        cover.kill()
        cover.wait(5)
        until("an uncovered screen", lambda: activity() not in (1, 2, 3), 10)
        progress(app).shows("Loading symbols")
        assert program.poll() is None


def choose(window, item, choice):
    """Open the menu of an item of the sidebar, and choose from it by name, without the mouse."""
    window.find(id=item).select()
    window.menu(choice)


@scenario("several")
def startup_task(run):
    """Startup: Normal creates a task that starts this copy with -tray-only and without more rights, and Off removes it. Start in tray can be used meanwhile."""
    name = run.startup_task("Several")
    try:
        app = run.app("several")
        window = app.open_settings()
        startup, tray = window.find(id="Startup"), window.find(id="StartInTray")
        assert startup.name == "Run at startup: Off" and not tray.enabled
        choose(window, "Startup", "Normal")
        equals("the choice", lambda: startup.name, "Run at startup: Normal")
        definition = until("the task", lambda: task(name))
        assert f"<Command>{app.process.args[0]}</Command>" in definition and "<Arguments>-tray-only</Arguments>" in definition, definition
        assert "HighestAvailable" not in definition and "<LogonTrigger>" in definition and "<Enabled>false</Enabled>" not in definition, definition
        startup.select()
        until("the menu", lambda: window.find("MenuItem", "Normal").exists and window.find("MenuItem", "Normal").on)
        window.front()
        window.keys("escape")
        until("a closed menu", lambda: not window.find("MenuItem", "Normal").exists)
        assert task(name) == definition and startup.name == "Run at startup: Normal"

        layout = lambda: json.loads((app.data / "window.json").read_text())
        equals("the option", lambda: tray.enabled and tray.name, "Start in tray: On")
        tray.select()
        equals("the option", lambda: tray.name, "Start in tray: Off")
        assert layout()["startInTray"] is False
        with unwritable(app.data):
            tray.select()
            window.expect_dialog("Could not save this option")
            window.answer(False)
            until("a closed dialog", lambda: not window.dialog())
            equals("the option", lambda: tray.name, "Start in tray: Off")
        assert layout()["startInTray"] is False
        tray.select()
        equals("the option", lambda: tray.name, "Start in tray: On")
        assert layout()["startInTray"] is True

        choose(window, "Startup", "Off")
        equals("the choice", lambda: startup.name, "Run at startup: Off")
        assert task(name) is None and not tray.enabled
    finally:
        run.remove_tasks()


@scenario("several")
def startup_as_administrator(run):
    """Before the app becomes something that any program can use to get administrator rights, it says so. Windows isn't asked here."""
    name = run.startup_task("Several")
    try:
        app = run.app("several")
        window = app.open_settings()
        choose(window, "Startup", "Administrator")
        window.expect_dialog("Other programs can change this app")
        window.answer(False)
        until("a closed dialog", lambda: not window.dialog())
        assert task(name) is None and window.find(id="Startup").name == "Run at startup: Off"
    finally:
        run.remove_tasks()


@scenario("editors")
def startup_of_a_single_module(run):
    """On the Advanced page of an app with one module, Start in tray can be used while Run at startup is on."""
    name = run.startup_task("Editors")
    try:
        app = run.app("editors")
        window = app.open_settings()
        window.find("ListItem", "Advanced").select()
        startup, tray = window.find("ComboBox", "Run at startup"), window.find("Button", "Start in tray")
        assert not tray.enabled
        startup.choose("Normal")
        until("the task", lambda: "<Arguments>-tray-only</Arguments>" in task(name))
        until("Start in tray", lambda: tray.enabled and tray.on)
        tray.turn(False)
        equals("the saved choice", lambda: json.loads((app.data / "window.json").read_text())["startInTray"], False)
        startup.choose("Administrator")
        window.expect_dialog("Other programs can change this app")
        window.answer(False)
        until("the choice from before", lambda: not window.dialog() and startup.read("choice", lambda element: startup.need(element, "Selection").GetCurrentSelection().GetElement(0).CurrentName) == "Normal")
        startup.choose("Off")
        until("Start in tray that can't be used", lambda: not tray.enabled)
        assert task(name) is None
    finally:
        run.remove_tasks()
