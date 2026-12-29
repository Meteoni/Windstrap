"""Scenarios for window sizes, themes, and keyboard and mouse input."""

from .driver import equals, until
from .scenario import scenario


@scenario("several")
def back_to_the_overview(run):
    """The mouse's Back button and Alt+Left go from a section's page to the link that opened it, wherever the focus is."""
    app = run.app("several")
    window = app.open_settings("paged")
    title, link, box = window.find("Text", id="ModuleTitle"), window.find("Button", "Group B"), window.find("Edit", "Text B")
    crumb = window.find("Button", "Paged", inside=window.find(id="Crumbs"))
    returned = lambda: title.exists and title.name == "Paged" and link.focused
    equals("the title", lambda: title.name, "Paged")

    link.press()
    box.click(button="back")
    until("the overview, with the focus on the link", returned)
    for control in (box, crumb):
        link.press()
        control.focus()
        until(f"the focus on {control!r}", lambda: control.focused)
        window.deliver("alt+left", "the overview, with the focus on the link", returned)
    assert app.alive
