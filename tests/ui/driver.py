"""What verify-ui.py uses to see and use windows. Every wait and every call into another program has a time limit.

Nothing here looks for windows by title or program name: other copies of Windstrap can be running.
"""

import contextlib
import ctypes as C
import ctypes.wintypes as W
import importlib.util
import json
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import threading
import time
import zlib

sys.coinit_flags = 0  # Controls are used from more than one thread.
import comtypes
import comtypes.client

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("verify_runtime", ROOT / "tests" / "verify-runtime.py")
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)
pipeline = runtime.pipeline
user32, kernel32 = runtime.user32, runtime.kernel32
gdi32, ntdll = C.WinDLL("gdi32"), C.WinDLL("ntdll")

for name in ("IsWindowVisible", "IsIconic", "IsWindow", "SetForegroundWindow", "GetForegroundWindow", "ShowWindowAsync", "GetDC", "GetWindowRect",
             "PrintWindow", "ReleaseDC", "GetClassNameW", "SendMessageTimeoutW", "WindowFromPoint", "GetAncestor", "SetWindowPos", "SetThreadDpiAwarenessContext"):
    getattr(user32, name).restype = C.c_void_p
user32.SendMessageTimeoutW.argtypes = [C.c_void_p, W.UINT, C.c_size_t, C.c_ssize_t, W.UINT, W.UINT, C.c_void_p]
user32.WindowFromPoint.argtypes = [W.POINT]
user32.GetAncestor.argtypes = [C.c_void_p, W.UINT]
for name in ("CreateCompatibleDC", "CreateCompatibleBitmap", "SelectObject"):
    getattr(gdi32, name).restype = C.c_void_p
gdi32.GetDIBits.argtypes = [C.c_void_p, C.c_void_p, W.UINT, W.UINT, C.c_void_p, C.c_void_p, W.UINT]
kernel32.CreateJobObjectW.restype = kernel32.GetCurrentProcess.restype = C.c_void_p

CLOSE, COPY_DATA, GET_MENU = 0x10, 0x4A, 0x1E1
TRAY_MESSAGE, RIGHT_CLICK, LEFT_CLICK = 0x8000 + 8, 0x205, 0x202


# Processes

class Processes:
    """Everything that this process starts, and what that starts, belongs to one job. It ends with this process, however that ends."""
    KILL_ON_CLOSE = 0x2000
    BREAKAWAY_OK = 0x800  # Only for a program that is started with CREATE_BREAKAWAY_FROM_JOB. See windows_settings.py.
    current = None

    def __init__(self):
        self.job = C.c_void_p(kernel32.CreateJobObjectW(None, None))
        self.limit(self.KILL_ON_CLOSE | self.BREAKAWAY_OK)
        if not kernel32.AssignProcessToJobObject(self.job, C.c_void_p(kernel32.GetCurrentProcess())):
            raise C.WinError(C.get_last_error())
        Processes.current = self

    @classmethod
    def started(cls, pid):
        """Whether the test started this process."""
        return pid in cls.current.running() if cls.current else False

    def limit(self, flags):
        information = (C.c_byte * 144)()  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        struct.pack_into("<I", information, 16, flags)
        if not kernel32.SetInformationJobObject(self.job, 9, information, C.sizeof(information)):
            raise C.WinError(C.get_last_error())

    def running(self):
        """The IDs of the processes that the test started and that still run."""
        found = (C.c_size_t * 1025)()  # JOBOBJECT_BASIC_PROCESS_ID_LIST
        kernel32.QueryInformationJobObject(self.job, 3, found, C.sizeof(found), None)
        count = found[0] >> 32
        return [pid for pid in found[1:1 + count] if pid != kernel32.GetCurrentProcessId()]

    def stop_all(self, limit=10):
        deadline = time.monotonic() + limit
        while (left := self.running()) and time.monotonic() < deadline:
            for pid in left:
                if process := kernel32.OpenProcess(1, False, pid):
                    kernel32.TerminateProcess(C.c_void_p(process), 1)
                    kernel32.CloseHandle(process)
            time.sleep(0.05)
        return left


def send(window, message, w=0, l=0, limit=3000):
    result = C.c_size_t()
    if not user32.SendMessageTimeoutW(window, message, w, l, 2, limit, C.byref(result)):
        raise OSError(f"The window did not answer message {message:#x} within {limit} ms")
    return result.value


# Waiting

deadline = None  # Of the current scenario. The runner sets it.


class NotYet(Exception):
    """A control isn't there, or can't be used yet."""


passing = (NotYet, OSError, ValueError, IndexError, KeyError, comtypes.COMError)  # Files and controls can be replaced at any instant.


def until(what, check, limit=5):
    """Wait until check() returns something true, and return that."""
    end = time.monotonic() + limit
    reason = ""
    while True:
        try:
            if result := check():
                return result
            reason = ""
        except passing as error:
            reason = f" ({error})"
        if deadline and time.monotonic() > deadline:
            raise AssertionError(f"The scenario took too long, while waiting for: {what}{reason}")
        if time.monotonic() > end:
            raise AssertionError(f"Timed out after {limit} s: {what}{reason}")
        time.sleep(0.05)


def equals(what, read, wanted, limit=5):
    """Wait until read() returns the wanted value."""
    seen = []

    def check():
        seen[:] = [read()]
        return seen[0] == wanted
    try:
        until(what, check, limit)
    except AssertionError as error:
        raise AssertionError(f"{error}\n    wanted: {wanted!r}\n    found:  {seen[0] if seen else 'nothing'!r}") from None


def stays(what, check, seconds=0.8):
    """Make sure that check() is true and stays true for a moment. For actions that must change nothing."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        assert check(), f"This must stay true: {what}"
        time.sleep(0.05)


def in_time(what, action, limit=5):
    """Run something that has no time limit of its own."""
    result = []

    def run():
        comtypes.CoInitializeEx(0)
        try:
            result.append((action(), None))
        except Exception as error:
            result.append((None, error))
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(limit)
    if not result:
        raise OSError(f"{what} took more than {limit} s")
    if result[0][1]:
        raise result[0][1]
    return result[0][0]


# UI Automation

UIA = comtypes.client.GetModule("UIAutomationCore.dll")
uia = comtypes.client.CreateObject("{e22ad333-b25f-460c-83d0-0581107395c9}", interface=UIA.IUIAutomation2)
uia.ConnectionTimeout, uia.TransactionTimeout = 3000, 5000
uia.AutoSetFocus = False  # Otherwise using a control would move the focus to it first.
everything = uia.CreateCacheRequest()  # Also finds what screen readers skip.
everything.TreeFilter = uia.RawViewCondition
KINDS = {getattr(UIA, name): name.removeprefix("UIA_").removesuffix("ControlTypeId") for name in dir(UIA) if name.endswith("ControlTypeId")}
KIND_IDS = {name: number for number, name in KINDS.items()}
PATTERNS = {"press": "Invoke", "toggle": "Toggle", "set": "Value", "select": "SelectionItem", "expand": "ExpandCollapse", "range": "RangeValue"}


def pattern(element, name):
    found = element.GetCurrentPattern(getattr(UIA, f"UIA_{name}PatternId"))
    return found.QueryInterface(getattr(UIA, f"IUIAutomation{name}Pattern")) if found else None


class Control:
    """A control that is looked up again each time it is used, so it can be kept while the page is drawn again.

    Actions wait until the control is there and enabled. Properties wait until it is there. `exists` doesn't wait.
    """

    def __init__(self, window, kind=None, name=None, id=None, inside=None, nth=None, starts=None, mouse_only=False):
        self.mouse_only = mouse_only  # A part that is hidden from screen readers.
        self.window, self.kind, self.wanted, self.id, self.inside, self.nth, self.starts = window, kind, name, id, inside, nth, starts

    def __repr__(self):
        what = " ".join(filter(None, [self.kind or "control", repr(self.wanted) if self.wanted is not None else "", f"id={self.id}" if self.id else "",
                                      f"that starts with {self.starts!r}" if self.starts else "", f"number {self.nth}" if self.nth is not None else ""]))
        return what + (f" in {self.inside!r}" if self.inside else "")

    def matches(self):
        parts = [uia.CreatePropertyCondition(UIA.UIA_IsControlElementPropertyId, not self.mouse_only)]
        if self.kind:
            parts.append(uia.CreatePropertyCondition(UIA.UIA_ControlTypePropertyId, KIND_IDS[self.kind]))
        if self.wanted is not None:
            parts.append(uia.CreatePropertyCondition(UIA.UIA_NamePropertyId, self.wanted))
        if self.id:
            parts.append(uia.CreatePropertyCondition(UIA.UIA_AutomationIdPropertyId, self.id))
        condition = parts[0]
        for part in parts[1:]:
            condition = uia.CreateAndCondition(condition, part)
        found = {}
        for root in [self.inside.element()] if self.inside else self.window.roots():
            elements = root.FindAllBuildCache(UIA.TreeScope_Descendants, condition, everything) if self.mouse_only else root.FindAll(UIA.TreeScope_Descendants, condition)
            for index in range(elements.Length):
                element = elements.GetElement(index)
                if self.starts is None or element.CurrentName.startswith(self.starts):
                    found[tuple(element.GetRuntimeId())] = element  # A flyout can be found from two windows.
        return list(found.values())

    def element(self):
        """The control as it is now. Raises NotYet if it isn't there."""
        found = self.matches()
        if self.nth is None and len(found) > 1:
            raise NotYet(f"{len(found)} controls match {self!r}. Use inside= or nth=")
        if len(found) <= (self.nth or 0):
            raise NotYet(f"there is no {self!r}")
        return found[self.nth or 0]

    def read(self, what, get, limit=5):
        result = []
        until(f"{what} of {self!r}", lambda: result.append(get(self.element())) or True, limit)
        return result[0]

    @property
    def exists(self):
        with contextlib.suppress(comtypes.COMError):
            return bool(self.matches())
        return False

    @property
    def name(self):
        return self.read("name", lambda element: element.CurrentName)

    @property
    def help(self):
        return self.read("help text", lambda element: element.CurrentHelpText)

    @property
    def enabled(self):
        return self.read("state", lambda element: bool(element.CurrentIsEnabled))

    @property
    def focused(self):
        self.window.take_back()  # Nothing has the focus in a window that isn't in front.
        return self.read("focus", lambda element: bool(element.CurrentHasKeyboardFocus))

    @property
    def value(self):
        """The text of a box, or the number of a slider, progress bar, or number box."""
        def get(element):
            if text := pattern(element, "Value"):
                return text.CurrentValue
            if not (number := pattern(element, "RangeValue")):
                raise NotYet(f"{self!r} has no value")
            return number.CurrentValue
        return self.read("value", get)

    @property
    def on(self):
        """Whether a switch, a check box, or a radio item in a menu is on."""
        def get(element):
            if toggle := pattern(element, "Toggle"):
                return toggle.CurrentToggleState == 1
            return bool(self.need(element, "SelectionItem").CurrentIsSelected)
        return self.read("state", get)

    @property
    def selected(self):
        return self.read("selection", lambda element: bool(self.need(element, "SelectionItem").CurrentIsSelected))

    @property
    def expanded(self):
        def get(element):
            if expand := pattern(element, "ExpandCollapse"):
                return expand.CurrentExpandCollapseState == 1
            return self.need(element, "Toggle").CurrentToggleState == 1
        return self.read("state", get)

    @property
    def area(self):
        """Left, top, right, and bottom on the screen."""
        def get(element):
            area = element.CurrentBoundingRectangle
            return area.left, area.top, area.right, area.bottom
        return self.read("place", get)

    def need(self, element, name):
        found = pattern(element, name)
        if not found:
            raise NotYet(f"{self!r} doesn't support {name}")
        return found

    def act(self, what, action, limit=5):
        def attempt():
            element = self.element()
            if not element.CurrentIsEnabled:
                raise NotYet(f"{self!r} is disabled")
            action(element)
            return True
        until(f"{what} {self!r}", attempt, limit)
        return self

    def press(self):
        return self.act("press", lambda element: self.need(element, "Invoke").Invoke())

    def press_and_go_on(self):
        """Press a button that opens a file picker. The window doesn't answer UI Automation until the picker is closed, so use pick() next."""
        until(f"{self!r} to be enabled", lambda: self.element().CurrentIsEnabled)

        def press():
            with contextlib.suppress(Exception):  # The call fails after a while, although the button worked.
                self.need(self.element(), "Invoke").Invoke()
        threading.Thread(target=press, daemon=True).start()

    def set(self, value):
        """Put text in a box, or a number in a slider or number box, without the keyboard. The focus doesn't move."""
        if isinstance(value, str):
            return self.act("fill in", lambda element: self.need(element, "Value").SetValue(value))
        return self.act("set", lambda element: self.need(element, "RangeValue").SetValue(value))

    def turn(self, on):
        """Use a switch or a check box, unless it is in that state already."""
        def change(element):
            toggle = self.need(element, "Toggle")
            if (toggle.CurrentToggleState == 1) != on:
                toggle.Toggle()
        return self.act("use", change)

    def select(self):
        self.act("select", lambda element: self.need(element, "SelectionItem").Select())
        return self

    def expand(self, on=True):
        def change(element):
            if expand := pattern(element, "ExpandCollapse"):
                if (expand.CurrentExpandCollapseState == 1) != on:
                    expand.Expand() if on else expand.Collapse()
            elif (toggle := self.need(element, "Toggle")) and (toggle.CurrentToggleState == 1) != on:
                toggle.Toggle()
        self.act("expand" if on else "collapse", change)
        return self

    def choose(self, option):
        """Choose an item of a combo box."""
        self.expand()
        Control(self.window, "ListItem", option, inside=self).select()
        with contextlib.suppress(AssertionError):  # Choosing closes the list, and may redraw the page.
            self.act("close", lambda element: self.need(element, "ExpandCollapse").Collapse(), 1)
        return self

    def context_menu(self):
        """What a right-click opens, without the mouse."""
        return self.act("right-click", lambda element: element.QueryInterface(UIA.IUIAutomationElement3).ShowContextMenu())

    def scroll_to(self):
        return self.act("scroll to", lambda element: self.need(element, "ScrollItem").ScrollIntoView())

    def focus(self):
        return self.act("focus", lambda element: element.SetFocus())

    def click(self, x=None, count=1, button="left"):
        """Really click with the left, right, or back button, in the middle or x pixels from the left. Brings the window to the front, and only clicks if the window is at that place.

        A click that another program kept from getting there is stopped before any window gets it, and only then repeated.
        """
        until(f"a click on {self!r} that gets there", lambda: self._click(x, count, button))
        return self

    def drag(self, x, y, during=None, drop=True):
        """Really drag this to a place on the screen, wait there until during() is true, and then release the button or press Escape.

        If another program moves the mouse meanwhile, Escape ends the drag before anything is dropped, and only then it is repeated.
        """
        def attempt():
            start = self._place(None)
            real_input.before()
            witness.note(f"drag {self!r} from {start.x}, {start.y} to {x}, {y}")
            return gate.drag(start, W.POINT(int(x), int(y)), self.window.pid, during, drop)
        until(f"a drag of {self!r} that nothing disturbs", attempt, 20)

    def _click(self, x, count, button):
        point = self._place(x)
        real_input.before()
        witness.note(f"click {self!r} at {point.x}, {point.y}")
        return gate.click(point, self.window.pid, count, *{"left": (2, 4, 0), "right": (8, 16, 0), "back": (0x80, 0x100, 1)}[button])

    def _place(self, x):
        """Bring this to the screen, and return where to click on it."""
        self.window.front()

        def scroll(element):
            if shown := pattern(element, "ScrollItem"):
                shown.ScrollIntoView()
            if element.CurrentIsOffscreen:
                element.SetFocus()  # Some parts of controls only scroll into view this way.
        self.act("scroll to", scroll)
        places, point = [None], W.POINT()

        def settled():
            places.append(self.area)
            left, top, right, bottom = places[-1]
            if right <= left:  # It is still moving, such as in a list that is being opened.
                self.act("scroll to", scroll)
                raise NotYet("it isn't on the screen")
            point.x, point.y = int(left + x if x is not None else (left + right) / 2), int((top + bottom) / 2)
            self.window.take_back()
            if process_at(point) != self.window.pid:
                raise NotYet(f"{owner(user32.WindowFromPoint(point))} is at {point.x}, {point.y}")
            return places[-1] == places[-2]
        until(f"a place to click {self!r}", settled)
        return point


class Window:
    """A window of a process, with its menus, flyouts, and dialogs."""

    def __init__(self, pid, handle):
        self.pid, self.handle = pid, handle

    def roots(self):
        shown = [window for window in runtime.windows(self.pid) if user32.IsWindowVisible(C.c_void_p(window)) and class_name(window) != "#32770"]
        found = []
        for window in shown:
            with contextlib.suppress(comtypes.COMError):  # It closed just now.
                found.append(uia.ElementFromHandle(window))
        return found

    def find(self, kind=None, name=None, **how):
        """A control by its kind and accessible name, or by id=. Narrow it down with inside=, nth=, or starts=."""
        return Control(self, kind, name, **how)

    def texts(self):
        """Every text on the window, for checks such as "no error is shown"."""
        condition = uia.CreatePropertyCondition(UIA.UIA_ControlTypePropertyId, KIND_IDS["Text"])
        cache = uia.CreateCacheRequest()
        cache.AddProperty(UIA.UIA_NamePropertyId)
        found = []
        for root in self.roots():
            texts = root.FindAllBuildCache(UIA.TreeScope_Descendants, condition, cache)
            found += [texts.GetElement(index).CachedName for index in range(texts.Length)]
        return [text for text in dict.fromkeys(found) if text]

    def shows(self, text, limit=5):
        """Wait until a text on the window contains this."""
        until(f"the text {text!r}", lambda: any(text in shown for shown in self.texts()), limit)

    def dialog(self):
        """The title of the open dialog, or None."""
        names = [element.CurrentName for element in self.find("Window").matches()]
        return next((name for name in names if name not in ("", "Popup")), None)

    def expect_dialog(self, title):
        equals("the open dialog", self.dialog, title)

    def answer(self, yes):
        """Press the first button of the open dialog, or the one that closes it."""
        dialog = self.find("Window", until("the dialog", self.dialog))
        self.find("Button", id="PrimaryButton" if yes else "CloseButton", inside=dialog).press()

    def menu(self, item):
        """Choose an item of an open menu, without the mouse."""
        def use(element):
            found = pattern(element, "Toggle")
            found.Toggle() if found else pattern(element, "SelectionItem").Select() if pattern(element, "SelectionItem") else pattern(element, "Invoke").Invoke()
        self.find("MenuItem", item, inside=self.find("Menu")).act("choose", use)
        until("a closed menu", lambda: not self.find("Menu").exists)

    def menu_items(self):
        """The labels of an open menu, in order."""
        return until("the menu", lambda: [item.CurrentName for item in self.find("MenuItem", inside=self.find("Menu")).matches()])

    @property
    def open(self):
        return bool(user32.IsWindow(C.c_void_p(self.handle)))

    def close(self):
        """What the window's X does."""
        user32.PostMessageW(self.handle, CLOSE, 0, 0)

    def minimize(self):
        user32.ShowWindowAsync(C.c_void_p(self.handle), 6)
        until("a minimized window", lambda: user32.IsIconic(C.c_void_p(self.handle)))

    def restore(self):
        user32.ShowWindowAsync(C.c_void_p(self.handle), 9)
        until("a restored window", lambda: not user32.IsIconic(C.c_void_p(self.handle)))
        self.front()

    def resize(self, width, height):
        user32.SetWindowPos(C.c_void_p(self.handle), None, 0, 0, width, height, 0x4016)

    @property
    def in_front(self):
        return user32.GetForegroundWindow() == self.handle

    def front(self):
        """Make this the active window. Only for checks that need that."""
        if self.in_front:
            return
        real_input.before()
        witness.note(f"bring to the front: {owner(self.handle)}")

        def attempt():
            user32.SetForegroundWindow(C.c_void_p(self.handle))
            time.sleep(0.1)
            if not self.in_front:
                # Windows only lets the program that got the last input do this.
                user32.keybd_event(0x12, 0, 0, 0)
                user32.keybd_event(0x12, 0, 2, 0)
                user32.SetForegroundWindow(C.c_void_p(self.handle))
                time.sleep(0.1)
            return self.in_front
        until("the window in front. Is someone using the PC?", attempt)

    def take_back(self):
        """Make this the active window again if a program that isn't part of the test took its place. If the app itself did that, it stays that way."""
        window = user32.GetForegroundWindow()
        if window and not Processes.started(process_of(window)):
            self.front()

    def type(self, text):
        """Really type text into the control that has the focus."""
        for character in text:
            data = character.encode("utf-16-le")
            for unit in struct.unpack(f"<{len(data) // 2}H", data):
                self._send((0, unit, 4), (0, unit, 6))

    def keys(self, *keys):
        """Really press keys, such as keys("ctrl+a", "delete")."""
        for combination in keys:
            *modifiers, _ = codes = key_codes(combination)
            assert not modifiers or not is_hotkey(codes), f"{combination} is a hotkey of another program on this PC, so the window never gets it. Use deliver()"
            self._send(*[(code, 0, 1 if code in EXTENDED else 0) for code in codes], *[(code, 0, 3 if code in EXTENDED else 2) for code in reversed(codes)])

    def deliver(self, combination, what, check):
        """Give a key, such as "alt+left", straight to the window, and wait until check() is true. For keys that a hotkey of another program can take."""
        self.front()
        *modifiers, key = key_codes(combination)
        thread, own = user32.GetWindowThreadProcessId(C.c_void_p(self.handle), None), kernel32.GetCurrentThreadId()
        focus = GuiThread(C.sizeof(GuiThread))
        assert user32.GetGUIThreadInfo(thread, C.byref(focus)) and focus.focus, "Nothing in the window has the focus"
        state, system = (C.c_ubyte * 256)(), 4 if 0x12 in modifiers else 0  # WM_SYSKEYDOWN
        for modifier in modifiers:
            state[modifier] = 0x80
        position = 1 | user32.MapVirtualKeyW(key, 0) << 16 | (key in EXTENDED) << 24 | (system and 1 << 29)
        assert user32.AttachThreadInput(own, thread, True), "The window did not share its keyboard state"
        try:
            user32.SetKeyboardState(state)
            user32.PostMessageW(C.c_void_p(focus.focus), 0x100 + system, key, position)
            until(what, check)
        finally:
            user32.PostMessageW(C.c_void_p(focus.focus), 0x101 + system, key, C.c_ssize_t(position | 3 << 30))
            user32.SetKeyboardState((C.c_ubyte * 256)())
            user32.AttachThreadInput(own, thread, False)

    def _send(self, *events):
        self.take_back()
        assert self.in_front, "The window isn't in front any more, so nothing was typed. Is someone using the PC?"
        real_input.before()
        inputs = (KeyInput * len(events))(*[KeyInput(1, 0, key, scan, flags) for key, scan, flags in events])
        assert user32.SendInput(len(events), inputs, C.sizeof(KeyInput)) == len(events), "Windows refused the input"

    def replace(self, control, text):
        """Click in a box and type over what it holds."""
        control.click(15)
        until(f"the focus in {control!r}", lambda: control.focused)
        self.keys("ctrl+a")
        self.type(text)

    def wait_for_picker(self):
        return until("the file picker", lambda: runtime.windows(self.pid, "#32770"))[0]

    def pick(self, path):
        """Choose a file or folder in the open file picker."""
        picker = self.wait_for_picker()

        def box():
            found = []

            def visit(child, _):
                # The box for a file's name, or for a folder's
                if class_name(child) == "Edit" and user32.IsWindowVisible(C.c_void_p(child)) and user32.GetDlgCtrlID(C.c_void_p(child)) in (1148, 1152):
                    found.append(child)
                return True
            user32.EnumChildWindows(C.c_void_p(picker), C.WINFUNCTYPE(W.BOOL, C.c_void_p, C.c_ssize_t)(visit), 0)
            return found[0]

        def written():
            text = C.create_unicode_buffer(1024)
            send(box(), 0xD, 1024, C.addressof(text))
            return text.value

        def fill():
            text = C.create_unicode_buffer(str(path))
            send(box(), 0xC, 0, C.addressof(text))
            return written() == str(path)
        until("the box for the path", fill, 10)
        user32.PostMessageW(picker, 0x111, 1, 0)  # Its default button
        if pathlib.Path(path).is_dir():  # That only opened the folder.
            until("the folder in the file picker", lambda: written() == pathlib.Path(path).name, 10)
            user32.PostMessageW(picker, 0x111, 1, 0)
        until("a closed file picker", lambda: not runtime.windows(self.pid, "#32770"), 10)
    def tree(self):
        """All controls, as (depth, kind, name, automation ID, enabled, what it can do, value)."""
        cache = uia.CreateCacheRequest()
        cache.TreeScope = UIA.TreeScope_Subtree
        for name in ("Name", "AutomationId", "ControlType", "IsEnabled", "ValueValue", "ToggleToggleState",
                     *(f"Is{name}PatternAvailable" for name in PATTERNS.values())):
            cache.AddProperty(getattr(UIA, f"UIA_{name}PropertyId"))
        lines = []

        def visit(element, depth):
            can = [action for action, name in PATTERNS.items() if element.GetCachedPropertyValue(getattr(UIA, f"UIA_Is{name}PatternAvailablePropertyId"))]
            value = element.GetCachedPropertyValue(UIA.UIA_ValueValuePropertyId) if "set" in can else \
                element.GetCachedPropertyValue(UIA.UIA_ToggleToggleStatePropertyId) if "toggle" in can else None
            lines.append((depth, KINDS.get(element.CachedControlType, "?"), element.CachedName, element.CachedAutomationId, bool(element.CachedIsEnabled), can, value))
            children = element.GetCachedChildren()
            for index in range(children.Length if children else 0):
                visit(children.GetElement(index), depth + 1)
        for root in self.roots():
            visit(root.BuildUpdatedCache(cache), 0)
        return lines

    def unnamed(self, id_counts=True):
        """Controls that someone can use but that have neither a name nor an automation ID, or that have no name if id_counts is False."""
        usable = {"Button", "CheckBox", "ComboBox", "Edit", "Hyperlink", "ListItem", "MenuItem", "RadioButton", "Slider", "Spinner", "SplitButton", "TabItem", "TreeItem"}
        return [line for line in self.tree() if line[1] in usable and not line[2] and not (id_counts and line[3])]


class KeyInput(C.Structure):
    _fields_ = [("type", W.DWORD), ("_", W.DWORD), ("key", W.WORD), ("scan", W.WORD), ("flags", W.DWORD), ("time", W.DWORD), ("extra", C.c_size_t), ("_union", C.c_byte * 8)]


KEYS = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "enter": 13, "escape": 27, "tab": 9, "space": 32, "backspace": 8, "delete": 46, "insert": 45,
        "home": 36, "end": 35, "pageup": 33, "pagedown": 34, "left": 37, "up": 38, "right": 39, "down": 40} | {f"f{n}": 0x6F + n for n in range(1, 13)}
EXTENDED = {33, 34, 35, 36, 37, 38, 39, 40, 45, 46, 0x5B}


class GuiThread(C.Structure):
    _fields_ = [("size", W.DWORD), ("flags", W.DWORD), *((name, C.c_void_p) for name in ("active", "focus", "capture", "menu", "moving", "caret")), ("area", W.RECT)]


def key_codes(combination):
    return [KEYS.get(key) or ord(key.upper()) for key in combination.split("+")]


def is_hotkey(codes):
    """Whether another program has registered this combination for the whole desktop."""
    *modifiers, key = codes
    if user32.RegisterHotKey(None, 1, sum({0x12: 1, 0x11: 2, 0x10: 4, 0x5B: 8}[modifier] for modifier in modifiers), key):
        user32.UnregisterHotKey(None, 1)
        return False
    return True


class MouseEvent(C.Structure):
    _fields_ = [("place", W.POINT), ("data", W.DWORD), ("flags", W.DWORD), ("time", W.DWORD), ("extra", C.c_size_t)]


class Gate:
    """Sees the test's own clicks before any window gets them, and stops those that wouldn't get to the window under test.

    Another program can move the mouse or put its window there at any instant, even right before a click. Clicks of others are left alone.
    """
    MARK = 0x57535549

    @contextlib.contextmanager
    def watching(self):
        """Only during a click, because every mouse event on this PC waits for it."""
        user32.SetWindowsHookExW.restype = C.c_void_p
        user32.CallNextHookEx.argtypes = [C.c_void_p, C.c_int, C.c_size_t, C.c_void_p]
        user32.CallNextHookEx.restype = C.c_ssize_t
        callback = C.WINFUNCTYPE(C.c_ssize_t, C.c_int, C.c_size_t, C.c_void_p)(self.check)
        hooks, ready = [], threading.Event()

        def listen():
            hooks.append(user32.SetWindowsHookExW(14, callback, None, 0))
            ready.set()
            user32.GetMessageW(C.byref(W.MSG()), None, 0, 0)  # Returns at WM_QUIT. The hook is called meanwhile.
            user32.UnhookWindowsHookEx(C.c_void_p(hooks[0]))
        thread = threading.Thread(target=listen, daemon=True)
        thread.start()
        try:
            assert ready.wait(5) and hooks[0], "Windows doesn't let the test check its clicks"
            yield
        finally:
            user32.PostThreadMessageW(thread.native_id, 0x12, 0, 0)
            thread.join(5)

    def check(self, code, message, event):
        if code == 0 and message != 0x200 and C.cast(event, C.POINTER(MouseEvent))[0].extra == self.MARK:
            place, (wanted, pid) = W.POINT(), self.target
            user32.GetCursorPos(C.byref(place))
            arrives = abs(place.x - wanted.x) <= 1 and abs(place.y - wanted.y) <= 1 and process_at(place) == pid
            if message in (0x202, 0x205, 0x20C):  # The button goes up. A window that got the press must get this too.
                arrives = self.results[-1]
            else:
                self.results.append(arrives)
                if not arrives:
                    witness.note(f"stopped a click that would have gone to {owner(user32.WindowFromPoint(place))} at {place.x}, {place.y}")
            if not arrives:
                return 1
        return user32.CallNextHookEx(None, code, message, event)

    def click(self, place, pid, count, down, up, data):
        """Returns whether the clicks got to a window of this process. False only if none of them did."""
        self.results, self.target = [], (place, pid)
        with self.watching():
            user32.SetCursorPos(place.x, place.y)
            for _ in range(count):
                user32.mouse_event(down, 0, 0, data, C.c_size_t(self.MARK))
                user32.mouse_event(up, 0, 0, data, C.c_size_t(self.MARK))
            until("the clicks to be seen", lambda: len(self.results) == count, 2)
        assert all(self.results) or not any(self.results), f"Another program kept some of {count} clicks from the window"
        return all(self.results)

    def drag(self, start, end, pid, during, drop, onto=None, cancel=None):
        """Returns whether nothing disturbed it. A window of `pid` must be at the start, and one of `onto`, or else of `pid` too, at the end. `cancel` ends a drag that must not drop anything."""
        place = W.POINT()
        here = lambda wanted: user32.GetCursorPos(C.byref(place)) and abs(place.x - wanted.x) <= 1 and abs(place.y - wanted.y) <= 1
        left, top, width, height = map(user32.GetSystemMetrics, (76, 77, 78, 79))  # Of all screens

        def move(to):  # Windows only sees a drag in movements like those of a mouse, not in SetCursorPos.
            across, down = ((value * 65536 + 32768) // size for value, size in ((to.x - left, width), (to.y - top, height)))
            user32.mouse_event(0xC001, across, down, 0, C.c_size_t(self.MARK))
        self.results, self.target = [], (start, pid)
        with self.watching():
            user32.SetCursorPos(start.x, start.y)
            user32.mouse_event(2, 0, 0, 0, C.c_size_t(self.MARK))
            until("the button to be seen", lambda: self.results, 2)
            done = False
            try:
                steps, wanted = 25, start
                for step in range(1, steps + 1):
                    if not self.results[0] or not here(wanted):
                        return False
                    wanted = W.POINT(start.x + (end.x - start.x) * step // steps, start.y + (end.y - start.y) * step // steps)
                    move(wanted)
                    time.sleep(0.015)
                time.sleep(0.03)
                arrived, limit = len(witness.places), time.monotonic() + 5
                moved = lambda: not here(end) or any(abs(x - end.x) > 1 or abs(y - end.y) > 1 for x, y in witness.places[arrived:])
                while during and not during() and not moved():
                    assert time.monotonic() < limit, "The drag didn't show what it should"
                    time.sleep(0.02)
                done = not moved() and process_at(end) == (onto or pid)
                return done
            finally:
                try:
                    if self.results[0] and not (done and drop):
                        move(end)  # Going up where it went down would be a click.
                        time.sleep(0.2)  # A drag that starts only now has to be seen.
                        cancel() if cancel else self.cancel(pid)
                finally:
                    user32.mouse_event(4, 0, 0, 0, C.c_size_t(self.MARK))

    def cancel(self, pid):
        """End a drag before the button goes up. Press Escape only if a window of the test is in front, as any other program would get the key. Otherwise end the program that drags."""
        def dragging():
            """Whether a thread of the program waits for the end of a drag."""
            hidden, info = None, GuiThread(C.sizeof(GuiThread))
            while hidden := user32.FindWindowExW(C.c_void_p(-3), C.c_void_p(hidden), "OleMainThreadWndClass", None):  # -3: windows that only get messages
                if process_of(hidden) == pid and user32.GetGUIThreadInfo(user32.GetWindowThreadProcessId(C.c_void_p(hidden), None), C.byref(info)) \
                        and info.capture and class_name(info.capture) == "DragWindow":
                    return True

        def ended(limit):
            limit += time.monotonic()
            while dragging() and time.monotonic() < limit:
                time.sleep(0.02)
            return not dragging()
        if not dragging():
            return
        if Processes.started(process_of(user32.GetForegroundWindow())):
            witness.note("cancel the drag with Escape")
            user32.keybd_event(0x1B, 1, 0, 0)
            canceled = ended(1)  # Windows looks now and then whether the key is down.
            user32.keybd_event(0x1B, 1, 2, 0)
            if canceled:
                return
        assert Processes.started(pid), "Only a program of the test may be ended"
        witness.note("cancel the drag by ending its program")
        process = C.c_void_p(kernel32.OpenProcess(0x100001, False, pid))
        kernel32.TerminateProcess(process, 1)
        kernel32.WaitForSingleObject(process, 3000)
        kernel32.CloseHandle(process)
        raise AssertionError("Another program got in the way of a drag, so the program under test was ended before anything could be dropped")


def process_of(window):
    pid = W.DWORD()
    user32.GetWindowThreadProcessId(C.c_void_p(window), C.byref(pid))
    return pid.value


def process_at(place):
    return process_of(user32.WindowFromPoint(place))


class RealInput:
    """Remembers where the user was before the test used the mouse, the keyboard, or the foreground."""
    earlier = None

    def before(self):
        if not self.earlier:
            place = W.POINT()
            user32.GetCursorPos(C.byref(place))
            self.earlier = user32.GetForegroundWindow(), place

    def restore(self):
        if self.earlier:
            window, place = self.earlier
            self.earlier = None
            user32.SetCursorPos(place.x, place.y)
            if window and user32.IsWindow(C.c_void_p(window)):
                user32.SetForegroundWindow(C.c_void_p(window))


real_input = RealInput()


def class_name(window):
    name = C.create_unicode_buffer(256)
    user32.GetClassNameW(C.c_void_p(window), name, 256)
    return name.value


def has_desktop():
    """Whether windows can be shown and used: not in a service, over SSH, or on a locked PC."""
    user32.OpenInputDesktop.restype = C.c_void_p
    desktop = user32.OpenInputDesktop(0, False, 1)
    if not desktop:
        return False
    name, needed = C.create_unicode_buffer(256), W.DWORD()
    user32.GetUserObjectInformationW(C.c_void_p(desktop), 2, name, 512, C.byref(needed))
    user32.CloseDesktop(C.c_void_p(desktop))
    return name.value == "Default"


# Task Scheduler

# Like the one that an app creates for Startup: Normal, but for a program that does nothing.
TASK = """<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task"><Triggers><LogonTrigger><UserId>{user}</UserId></LogonTrigger></Triggers>
<Principals><Principal><UserId>{user}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
<Actions><Exec><Command>where.exe</Command></Exec></Actions></Task>"""


def task(name):
    """The definition of a scheduled task as XML, or None."""
    found = subprocess.run(["schtasks", "/query", "/tn", name, "/xml"], capture_output=True, timeout=20)
    return None if found.returncode else found.stdout.decode("utf-16" if found.stdout.startswith(b"\xff\xfe") else "oem", "replace")


# Folders

def explorer_shows(folder, selected=None):
    """Wait for an Explorer window with this folder, which must be one of the test, and with this file selected. Closes only this window."""

    def close():
        for window in comtypes.client.CreateObject("Shell.Application", dynamic=True).Windows():
            with contextlib.suppress(comtypes.COMError, AttributeError, TypeError):  # Closing just now, or not a folder
                if pathlib.Path(window.Document.Folder.Self.Path) == folder and (not selected or [pathlib.Path(item.Path) for item in window.Document.SelectedItems()] == [selected]):
                    window.Quit()
                    return True
    until(f"an Explorer window with {selected or folder}", close, 15)


@contextlib.contextmanager
def unwritable(folder):
    """Nothing new can be written to this folder."""
    subprocess.run(["icacls", folder, "/deny", "*S-1-1-0:(OI)(CI)(WD,AD)"], check=True, capture_output=True)
    try:
        yield
    finally:
        subprocess.run(["icacls", folder, "/remove:d", "*S-1-1-0"], check=True, capture_output=True)


# Evidence

class Witness:
    """Notes which window is in front, where the mouse is, and what the test does with both, to tell other programs on this PC from the test."""

    def __init__(self):
        self.lines, self.places, self.seen = [], [], None
        threading.Thread(target=self.watch, daemon=True).start()

    def note(self, text):
        self.lines.append(f"{time.strftime('%H:%M:%S')}.{int(time.time() * 1000) % 1000:03} {text}")

    def watch(self):
        while True:
            place = W.POINT()
            user32.GetCursorPos(C.byref(place))
            seen = user32.GetForegroundWindow(), place.x, place.y
            if seen != self.seen:
                self.seen = seen
                self.places.append(seen[1:])
                self.note(f"in front: {owner(seen[0])}, mouse: {place.x}, {place.y}")
            time.sleep(0.01)


def owner(window):
    """The program and the kind of a window. Not its title, which can be private."""
    if not window:
        return "nothing"
    pid, path, size = process_of(window), C.create_unicode_buffer(1024), W.DWORD(1024)
    if process := kernel32.OpenProcess(0x1000, False, pid):
        process = C.c_void_p(process)
        kernel32.QueryFullProcessImageNameW(process, 0, path, C.byref(size))
        kernel32.CloseHandle(process)
    return f"{pathlib.Path(path.value).name} {pid} {class_name(window)} {window:#x}"


witness = Witness()
gate = Gate()


def picture(window):
    """The width, the height, and the pixels of a window, also if something covers it. A pixel has 4 bytes: blue, green, red, and an empty one."""
    area = W.RECT()
    earlier = user32.SetThreadDpiAwarenessContext(C.c_void_p(-4))  # The size in real pixels, which is what PrintWindow draws.
    user32.GetWindowRect(C.c_void_p(window), C.byref(area))
    user32.SetThreadDpiAwarenessContext(C.c_void_p(earlier))
    width, height = area.right - area.left, area.bottom - area.top
    if width <= 0 or height <= 0:
        return 0, 0, b""
    screen = user32.GetDC(None)
    canvas = gdi32.CreateCompatibleDC(C.c_void_p(screen))
    bitmap = gdi32.CreateCompatibleBitmap(C.c_void_p(screen), width, height)
    earlier = gdi32.SelectObject(C.c_void_p(canvas), C.c_void_p(bitmap))
    user32.PrintWindow(C.c_void_p(window), C.c_void_p(canvas), 2)
    gdi32.SelectObject(C.c_void_p(canvas), C.c_void_p(earlier))
    header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
    pixels = C.create_string_buffer(width * height * 4)
    gdi32.GetDIBits(canvas, bitmap, 0, height, pixels, C.create_string_buffer(header, 44), 0)
    gdi32.DeleteObject(C.c_void_p(bitmap))
    gdi32.DeleteDC(C.c_void_p(canvas))
    user32.ReleaseDC(None, C.c_void_p(screen))
    return width, height, pixels.raw


def save_picture(window, file):
    """Save a window as PNG."""
    width, height, pixels = picture(window)
    if pixels:
        write_picture(file, width, height, pixels)


def write_picture(file, width, height, pixels):
    colors = bytearray(width * height * 3)
    for channel in range(3):
        colors[channel::3] = pixels[2 - channel::4]
    rows = b"".join(b"\0" + colors[row * width * 3:(row + 1) * width * 3] for row in range(height))
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    file.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def describe(window):
    lines = []
    for depth, kind, name, id, enabled, can, value in window.tree():
        lines.append("  " * depth + f"{kind} {name!r}" + (f" id={id}" if id else "") + ("" if enabled else " DISABLED") +
                     (f" [{', '.join(can)}]" if can else "") + (f" = {value!r}" if value is not None else ""))
    return "\n".join(lines)


# The programs under test

class App(runtime.App):
    """A bundled app that is running. verify-runtime.py's App has the host's side: ask, state, read, apply, log, pid."""

    def ask(self, action, body=""):
        payload = body.encode()
        request = runtime.CopyData(action, len(payload), payload)
        return send(self.host, COPY_DATA, 0, C.addressof(request))

    @property
    def alive(self):
        return self.process.poll() is None

    def key(self, module):
        """How messages name a module."""
        hash = 2166136261
        for character in module:
            hash = (hash ^ ord(character)) * 16777619 & 0xFFFFFFFF
        return hash

    def request_settings(self, module=None):
        user32.PostMessageW(self.host, user32.RegisterWindowMessageW("Windstrap.OpenSettings"), self.key(module) if module else 0, 0)

    def open_settings(self, module=None):
        """Open Settings, on the page of a module if one is given, and return its window."""
        self.request_settings(module)
        handle = until("the Settings window", self.settings_window, 15)[0]
        owner = W.DWORD()
        user32.GetWindowThreadProcessId(handle, C.byref(owner))
        window = Window(owner.value, handle)
        until("the page in Settings", lambda: window.find("Text", id="ModuleTitle").exists, 15)
        return window

    def saved(self, module):
        """The settings that are saved for a module, or None."""
        try:
            return self.read(module, "settings.json")["values"]
        except FileNotFoundError:
            return None

    def options(self, module):
        """What is saved on a module's Advanced page, and whether it is on."""
        try:
            return self.read(module, "preferences.json")
        except FileNotFoundError:
            return {}

    def open_menu(self, click=RIGHT_CLICK):
        """Right-click the tray icon. Returns the menu's window and its labels. A separator has an empty label. `gray` has the labels that can't be chosen."""
        user32.PostMessageW(self.host, TRAY_MESSAGE, 0, click)
        popup = until("the tray menu", lambda: runtime.windows(self.process.pid, "#32768"))[0]
        menu = until("the contents of the tray menu", lambda: send(popup, GET_MENU))
        self.gray, labels, label = set(), [], C.create_unicode_buffer(256)
        for index in range(user32.GetMenuItemCount(menu)):
            user32.GetMenuStringW(menu, index, label, 256, 0x400)
            labels.append(label.value)
            if label.value and user32.GetMenuState(C.c_void_p(menu), index, 0x400) & 3:
                self.gray.add(label.value)
        return popup, labels

    def tray_menu(self, choose=None, click=RIGHT_CLICK):
        """Right-click the tray icon, and choose the item with this label or close the menu. Returns the labels."""
        popup, labels = self.open_menu(click)
        steps = [label for label in labels if label].index(choose) + 1 if choose else 0
        for key in [runtime.DOWN] * steps + [runtime.ENTER if choose else runtime.ESCAPE]:
            user32.PostMessageW(popup, 0x100, key, 0)
        until("a closed tray menu", lambda: not runtime.windows(self.process.pid, "#32768"))
        return labels

    @contextlib.contextmanager
    def hanging(self):
        """Keep the host from doing anything, as if it hangs."""
        process = C.c_void_p(int(self.process._handle))
        assert ntdll.NtSuspendProcess(process) == 0
        try:
            yield
        finally:
            ntdll.NtResumeProcess(process)

    def stop(self):
        if self.alive:
            self.process.kill()
            self.process.wait(10)


class Bundler:
    """A Bundler window with a project file."""

    def __init__(self, kit, file, environment):
        self.file = file
        self.process = subprocess.Popen([kit / "app" / "ui" / "Windstrap.exe", *([file] if file else [])], env=os.environ | environment)
        pid = self.process.pid
        handle = until("the Bundler's window", lambda: [window for window in runtime.windows(pid, "WinUIDesktopWin32WindowClass")
                                                        if user32.IsWindowVisible(C.c_void_p(window))], 20)[0]
        self.window = Window(pid, handle)
        until("the Bundler's page", lambda: self.find("Button", id="Build").exists, 15)

    def find(self, *arguments, **how):
        return self.window.find(*arguments, **how)

    def project(self):
        return json.loads(self.file.read_text(encoding="utf-8"))

    def go(self, page):
        """Open a page from the sidebar: "App", "Tray icon", or a module's name."""
        self.find("ListItem", page, inside=self.find(id="MenuItemsHost")).select()
        equals("the title", lambda: self.find("Text", id="PageTitle").name, page)

    def edit_file(self, **changes):
        """Change the project file as another program would."""
        pipeline.write_json(self.file, self.project() | changes)

    @property
    def alive(self):
        return self.process.poll() is None

    def wait_for_picker(self):
        return self.window.wait_for_picker()

    def pick(self, path):
        self.window.pick(path)

    def stop(self):
        if self.alive:
            self.process.kill()
            self.process.wait(10)


class DragSource:
    """Files that can be dragged onto a window of the test, as from Explorer. The small window they come from is on top of that window, so nothing else is on the way.

    The files are only dropped on that window's process, whatever happens to the mouse. See drag_source.py.
    """

    def __init__(self, window, left, top, *files):
        self.window, self.said = window, []
        packages = str(pathlib.Path(comtypes.__file__).parents[1])  # The program of a virtual environment only starts another one.
        self.process = subprocess.Popen([sys._base_executable, pathlib.Path(__file__).with_name("drag_source.py"), str(left), str(top), str(window.pid), *map(str, files)],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=os.environ | {"PYTHONPATH": packages})
        threading.Thread(target=lambda: self.said.extend(line.strip() for line in self.process.stdout), daemon=True).start()
        until("the window with the files", lambda: "ready" in self.said, 10)
        self.start = W.POINT(left + 30, top + 15)

    def drag(self, x, y, over, drop=True):
        """Drag the files to a place of the window. Wait there until the window says `over`, and drop them. Returns whether the window took them."""
        def cancel():
            """From now on, the source drops nothing, wherever the button goes up."""
            self.process.stdin.write("cancel\n")
            self.process.stdin.flush()
            until("a canceled drag", lambda: "canceled" in self.said)

        def attempt():
            self.window.front()
            until("the window with the files on top", lambda: process_at(self.start) == self.process.pid)
            self.said.clear()
            real_input.before()
            witness.note(f"drag files to {x}, {y}")
            try:
                undisturbed = gate.drag(self.start, W.POINT(int(x), int(y)), self.process.pid, lambda: self.said and self.said[-1] == over, drop, self.window.pid, cancel)
            finally:
                witness.note(f"the source of the files said {self.said}")
            if not undisturbed and not self.said:
                return False  # It didn't even start.
            until("the end of the drag", lambda: {"dropped", "not dropped"} & set(self.said))
            assert undisturbed or "dropped" not in self.said, "Another program disturbed the drag, but the files were dropped"
            return undisturbed
        until("a drag that nothing disturbs", attempt, 20)
        return "dropped" in self.said

    def stop(self):
        self.process.kill()
        self.process.wait(10)


def copy_kit(kit, folder):
    """The Bundler keeps projects and its compiler beside its app folder, so give it a folder of its own."""
    shutil.copytree(kit / "app", folder / "app")
    return folder
