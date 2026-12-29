"""Scenarios for the settings of a module: editors, Apply, Restore defaults, lists, section pages, and unsaved edits."""

from .driver import equals, stays, until
from .scenario import scenario


def status(window):
    return window.find("Text", id="Status").name


@scenario("editors")
def apply_text(run):
    """A changed text is only saved by Apply."""
    app = run.app("editors")
    window = app.open_settings()
    apply = window.find("Button", id="Apply")
    assert not apply.enabled
    window.find("Edit", "Color").set("blue")
    equals("Apply", lambda: apply.enabled, True)
    equals("the status", lambda: status(window), "Unsaved changes")
    assert app.saved("editors")["Color"] == "red"
    apply.press()
    equals("the saved color", lambda: app.saved("editors")["Color"], "blue")
    equals("the status", lambda: status(window), "Settings saved.")
    assert not apply.enabled and app.state("editors") == "running"
