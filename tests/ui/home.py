"""Scenarios for Home, the sidebar, the tray menu, and the progress window."""

from .driver import equals, runtime, until
from .scenario import scenario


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
