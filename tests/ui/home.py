"""Scenarios for Home, the sidebar, the tray menu, and the progress window."""

import json
import os
import pathlib
import stat
import subprocess
import time

from .apps import TARGET
from .driver import C, CLOSE, LEFT_CLICK, RIGHT_CLICK, TRAY_MESSAGE, equals, kernel32, picture, runtime, send, stays, until, user32, write_picture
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
        window.find(id="Startup").click()
        items = until("the menu", lambda: window.find("MenuItem", "Off").exists and [item for item in ("Off", "On", "Normal", "Administrator") if window.find("MenuItem", item).exists])
        assert window.find("MenuItem", "Off").on and not any(window.find("MenuItem", item).on for item in items[1:])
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
    everyone = "*S-1-1-0"
    subprocess.run(["icacls", bundle / "data", "/deny", f"{everyone}:(OI)(CI)(WD,AD)"], check=True, capture_output=True)
    try:
        process = subprocess.Popen([bundle / f"{name}.exe"])
        box = until("the message", lambda: runtime.windows(process.pid, "#32770"), 15)[0]
        text = C.create_unicode_buffer(1024)
        send(user32.GetDlgItem(C.c_void_p(box), 0xFFFF), 0xD, 1024, C.addressof(text))
        assert text.value == "Several can't save changes in its folder. Move it to another one.", text.value
        user32.PostMessageW(box, CLOSE, 0, 0)
        until("the end of every process", lambda: not run.processes.running())
    finally:
        subprocess.run(["icacls", bundle / "data", "/remove:d", everyone], check=True, capture_output=True)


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
    folder = bundle / "app" / "resources"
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
