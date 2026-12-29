"""Scenarios for Home, the sidebar, the tray menu, and the progress window."""

import json
import os
import pathlib
import stat
import subprocess
import time

from .apps import TARGET
from .driver import LEFT_CLICK, TRAY_MESSAGE, equals, runtime, stays, until, user32
from .scenario import scenario

CMD = pathlib.Path(os.environ["SystemRoot"]) / "System32/cmd.exe"


def go(window, page):
    """Open a page from the sidebar: "Home", or an entry of the app."""
    window.find("ListItem", page, inside=window.find(id="MenuItemsHost")).select()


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
    until("Off on Home", lambda: "Off" in window.texts() and not home.on)
    assert app.options("plain")["enabled"] is False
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
    for count in (2, 5, 4):
        switch.click(count=count)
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
    pid = app.pid("plain")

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


@scenario("several")
def quit_from_the_sidebar(run):
    """Quit in the sidebar asks first. Cancel changes nothing, and Quit ends every process. If the app doesn't answer, Settings says so and goes on."""
    app = run.app("several")
    window = app.open_settings()
    item = window.find(id="Quit")
    equals("the module's state", lambda: app.state("plain"), "running")
    pid = app.pid("plain")
    item.click()
    window.expect_dialog("Quit Several?")
    window.answer(False)
    until("a closed dialog", lambda: not window.dialog())
    stays("nothing happened", lambda: app.alive and window.open and app.pid("plain") == pid)

    with app.hanging():
        item.click()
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
    item.click()
    window.expect_dialog("Quit Several?")
    window.answer(True)
    until("the end of every process", lambda: not run.processes.running(), 15)
