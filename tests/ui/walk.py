"""Random walks through a window: verify-ui.py --walk settings or --walk bundler.

A model of the app says which actions are possible at any moment and what must be true after each. It needs no window, so the whole walk is planned first,
and the same seed always gives the same actions. A step that the model doesn't allow is skipped, which makes it possible to leave out earlier steps.
"""

import json
import random
import threading
import time

from .driver import C, W, NotYet, contextlib, kernel32, passing, pathlib, until, user32

# What must hold after every action.
RULES = {
    0: "an action can be done",
    1: "no window crashes, freezes for more than a second, or is empty",
    2: "the window shows what is saved and what the app does, within 3 seconds",
    3: "unsaved edits are only lost after the user confirms it",
    4: "an error names what failed, and the user can get out of that state",
    5: "nothing of the app is left after Quit"}
PATIENCE = 3


class Broken(AssertionError):
    """One of the rules doesn't hold."""

    def __init__(self, rule, what):
        super().__init__(f"Rule {rule}, {RULES[rule]}: {what}")
        self.rule, self.what = rule, what


class Action:
    def __init__(self, name, weight, options, change, use):
        self.name, self.weight, self.options, self.change, self.use = name, weight, options, change, use


class Actions(dict):
    """The actions of a window, in the order in which they are written down."""

    def add(self, name, weight, options, change):
        """`options(model)` lists what can be chosen now, `change(model, choice)` is what it does to the model, and the function itself does it in the window."""
        def register(use):
            self[name] = Action(name, weight, options, change, use)
            return use
        return register


def plan(kind, seed, count):
    """The steps of a walk, as [action, choice]."""
    chance, model, steps = random.Random(f"{kind.name} {seed}"), kind.Model(), []
    while len(steps) < count:
        possible = [(action, options) for action in kind.actions.values() if (options := action.options(model))]
        action, options = chance.choices(possible, [action.weight for action, _ in possible])[0]
        choice = chance.choice(options)
        steps.append([action.name, choice])
        action.change(model, choice)
    return json.loads(json.dumps(steps))


def possible(kind, steps):
    """The steps that are left when some were taken out: only those that the model still allows."""
    model, left = kind.Model(), []
    for name, choice in steps:
        action = kind.actions[name]
        if choice in json.loads(json.dumps(action.options(model))):
            action.change(model, choice)
            left.append([name, choice])
    return left


class Pulse:
    """Finds out whether a window answers within a second, all the time."""

    def __init__(self):
        self.windows, self.frozen, self.lasted, self.ended = [], [], 0, threading.Event()
        threading.Thread(target=self.watch, daemon=True).start()

    def watch(self):
        result = C.c_size_t()
        while not self.ended.wait(0.1):
            for name, window in list(self.windows):
                began = time.monotonic()
                if not user32.SendMessageTimeoutW(window, 0, 0, 0, 0, 1000, C.byref(result)) and time.monotonic() - began > 0.9 and user32.IsWindow(C.c_void_p(window)):
                    self.frozen.append(name)
                    # How long it lasts helps to find the cause.
                    user32.SendMessageTimeoutW(window, 0, 0, 0, 0, 10000, C.byref(result))
                    self.lasted = time.monotonic() - began

    def check(self):
        if self.frozen:
            until("the end of the freeze", lambda: self.lasted, 12)
            raise Broken(1, f"{self.frozen[0]} didn't answer for {self.lasted:.1f} s")


class Page:
    """What a window shows, read at once."""

    def __init__(self, window):
        self.lines = window.tree()

    def names(self, kind, starts=""):
        return [line[2] for line in self.lines if line[1] == kind and line[2].startswith(starts)]

    @property
    def texts(self):
        return self.names("Text")

    def line(self, kind=None, name=None, id=None, starts=None):
        found = next((line for line in self.lines if (not kind or line[1] == kind) and (name is None or line[2] == name) and (not id or line[3] == id) and
                      (starts is None or line[2].startswith(starts))), None)
        return found

    def has(self, *what, **how):
        return bool(self.line(*what, **how))

    def value(self, *what, **how):
        """The text of a box, also of the one in a number box, or whether a switch is on."""
        line = self.line(*what, **how)
        if not line:
            raise NotYet(f"there is no {what} {how}")
        if line[1] == "Spinner":
            line = next((part for part in self.lines[self.lines.index(line) + 1:] if part[3] == "InputBox"), None)
            if not line: # The page is still being drawn.
                raise NotYet(f"there is no box in {what} {how}")
            return line[6]
        return bool(line[6]) if "toggle" in line[5] else (line[6] or "").replace("\r", "\n")

    def inside(self, *what, **how):
        """The names of the items in a list."""
        line = self.line(*what, **how)
        found = []
        for part in self.lines[self.lines.index(line) + 1:] if line else []:
            if part[0] <= line[0]:
                break
            if part[1] == "ListItem":
                found.append(part[2])
        return found

    def dialog(self):
        return next((line[2] for line in self.lines if line[0] and line[1] == "Window" and line[2] not in ("", "Popup")), None)


def settle(find, patience=PATIENCE):
    """Wait until find() has nothing to object to. It returns (rule, what is wrong) pairs."""
    end = time.monotonic() + patience
    while True:
        try:
            wrong = find()
        except passing as error:
            wrong = [(1, f"the window can't be read: {error}")]
        if not wrong:
            return
        if time.monotonic() > end:
            raise Broken(wrong[0][0], "; ".join(what for _, what in wrong[:4]))
        time.sleep(0.05)


def in_sidebar(window, use):
    """Do something in the sidebar, use(its list). In a small window a button opens it, and it closes by itself after something else was chosen, so it can disappear at first."""
    pages = window.find(id="MenuItemsHost")
    for last in (False, False, True):
        try:
            if not pages.exists:
                window.find("Button", id="TogglePaneButton").press()
                until("the sidebar", lambda: pages.exists)
            return use(pages)
        except (AssertionError, *passing):
            if last or pages.exists:
                raise
    return None


def place(window, size):
    """Give a window a size, at the corner of the screen so that all of it can be clicked."""
    if user32.IsZoomed(C.c_void_p(window.handle)):
        user32.ShowWindowAsync(C.c_void_p(window.handle), 9)
        until("a window that isn't maximized", lambda: not user32.IsZoomed(C.c_void_p(window.handle)))
    user32.SetWindowPos(C.c_void_p(window.handle), None, 10, 10, *size, 0x4014)


def put_away(window):
    """Minimize a window and wait until another one is active. Windows does that a moment later, and it would close a menu that opens meanwhile."""
    window.minimize()
    until("another active window", lambda: user32.GetForegroundWindow() not in (None, 0, window.handle))


def image(pid):
    path, size = C.create_unicode_buffer(1024), W.DWORD(1024)
    if process := kernel32.OpenProcess(0x1000, False, pid):
        kernel32.QueryFullProcessImageNameW(C.c_void_p(process), 0, path, C.byref(size))
        kernel32.CloseHandle(C.c_void_p(process))
    return path.value


def left_over(run, *names):
    """Programs from the test's folder that still run, except the ones with these names."""
    files = [pathlib.Path(image(pid) or ".") for pid in run.processes.running()]
    return [file.name for file in files if run.folder in file.parents and file.name not in names]


def walk(kind, steps, note):
    """Returns a scenario that does these steps and checks the rules after each."""
    def run_it(run):
        model, pulse = kind.Model(), Pulse()
        driver = kind.Driver(run, pulse)
        try:
            for number, (name, choice) in enumerate(steps, 1):
                action = kind.actions[name]
                note(f"{number} {name} {json.dumps(choice)}")
                began, stage = time.monotonic(), "do"
                try:
                    action.use(driver, model, choice)
                    action.change(model, choice)
                    stage = "check"
                    settle(lambda: driver.wrong(model))
                    pulse.check()
                except Broken as error:
                    raise Broken(error.rule, f"{error.what}\n    after step {number}: {name} {json.dumps(choice)}") from error
                except (AssertionError, OSError) as error:
                    pulse.check()
                    driver.check_alive(model)
                    raise Broken(0, f"{error}\n    in step {number}: {name} {json.dumps(choice)}") from error
                note(f"    {time.monotonic() - began:.1f} s")
        finally:
            pulse.ended.set()
            with contextlib.suppress(Exception):
                driver.done()
    return run_it


def shorten(steps, fails):
    """The fewest steps that still fail. `fails(steps)` runs them. Takes out ever smaller parts, from the end to the start."""
    size = max(len(steps) // 2, 1)
    while True:
        end, shorter = len(steps), False
        while end > 0:
            part = steps[:max(end - size, 0)] + steps[end:]
            if part and fails(part):
                steps, shorter = part, True
            end -= size
        if size == 1 and not shorter:
            return steps
        size = max(size // 2, 1)
