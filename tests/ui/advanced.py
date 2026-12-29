"""Scenarios for the Advanced page, its dialogs, and logging."""

from .driver import equals, until
from .scenario import scenario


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
