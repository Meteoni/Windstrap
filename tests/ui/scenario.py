"""The list of scenarios. Each area has a file of its own, named after the area."""

import collections
import importlib

Scenario = collections.namedtuple("Scenario", "area name run apps limit")
SCENARIOS = []


def scenario(*apps, limit=90):
    """Add a function to the area that its file is named after. `apps` are the names of the apps in apps.py that it starts, `limit` its time in seconds."""
    def add(function):
        SCENARIOS.append(Scenario(function.__module__.rsplit(".", 1)[1], function.__name__.replace("_", "-"), function, apps, limit))
        return function
    return add


for area in ("settings", "advanced", "home", "bundler", "window"):
    importlib.import_module(f".{area}", __package__)
