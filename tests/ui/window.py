"""Scenarios for window sizes, themes, and keyboard and mouse input."""

from .driver import equals, until
from .scenario import scenario


@scenario("several")
def back_to_the_overview(run):
    """Alt+Left goes back from a section's page to the page that links to it. Real keyboard."""
    app = run.app("several")
    window = app.open_settings("paged")
    equals("the title", lambda: window.find("Text", id="ModuleTitle").name, "Paged")
    window.find("Button", "Group B").press()
    until("the section's page", lambda: window.find("Edit", "Text B").exists)
    window.front()
    window.keys("alt+left")
    equals("the title", lambda: window.find("Text", id="ModuleTitle").name, "Paged")
    until("the focus on the link that was used", lambda: window.find("Button", "Group B").focused)
