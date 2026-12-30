"""Run a generated app: tool mods, injected mods, both in one, combined modules, and Settings inside a module's tray menu.

This shows real tray icons and Settings windows for about a minute. Injected mods only enter the test's own process.
The timing checks run on a desktop of their own, where nobody sees their windows. --timing runs only those.
"""

import argparse
import concurrent.futures
import contextlib
import ctypes as C
import ctypes.wintypes as W
import faulthandler
import http.server
import importlib.util
import json
import msvcrt
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import winreg

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("verify_bundle", ROOT / "tests" / "verify-bundle.py")
pipeline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pipeline)

user32 = C.WinDLL("user32", use_last_error=True)
shell32 = C.WinDLL("shell32")
kernel32 = C.WinDLL("kernel32", use_last_error=True)
psapi = C.WinDLL("psapi", use_last_error=True)
user32.FindWindowExW.restype = user32.SendMessageW.restype = user32.GetDlgItem.restype = C.c_void_p
user32.FindWindowExW.argtypes = [C.c_void_p, C.c_void_p, C.c_wchar_p, C.c_wchar_p]
user32.SendMessageW.argtypes = user32.PostMessageW.argtypes = [C.c_void_p, W.UINT, C.c_size_t, C.c_ssize_t]
user32.GetWindowThreadProcessId.argtypes = [C.c_void_p, C.c_void_p]
user32.GetPropW.argtypes = [C.c_void_p, C.c_wchar_p]
user32.GetPropW.restype = C.c_void_p
user32.GetMenuItemCount.argtypes = [C.c_void_p]
user32.GetMenuStringW.argtypes = [C.c_void_p, W.UINT, C.c_wchar_p, C.c_int, W.UINT]
kernel32.OpenProcess.restype = C.c_void_p
psapi.EnumProcessModulesEx.argtypes = [C.c_void_p, C.c_void_p, W.DWORD, C.c_void_p, W.DWORD]
psapi.GetModuleFileNameExW.argtypes = [C.c_void_p, C.c_void_p, C.c_wchar_p, W.DWORD]
kernel32.CloseHandle.argtypes = [C.c_void_p]
advapi32 = C.WinDLL("advapi32")

ENABLE, DISABLE, APPLY, QUIT, SETTINGS_CLOSED, LOGGING, RESTART, PROCESSES, RESUME = 1, 2, 3, 4, 5, 6, 7, 8, 9
EXPLORER_CRASHED = 0x8000 + 12


class CopyData(C.Structure):
    _fields_ = [("action", C.c_size_t), ("size", W.DWORD), ("data", C.c_char_p)]


class IconId(C.Structure):
    _fields_ = [("size", W.DWORD), ("window", C.c_void_p), ("id", W.UINT), ("guid", C.c_byte * 16)]


def windows(pid, name=None):
    found, window = [], None
    while window := user32.FindWindowExW(None, window, name, None):
        owner = W.DWORD()
        user32.GetWindowThreadProcessId(window, C.byref(owner))
        if owner.value == pid:
            found.append(window)
    return found


def message_of(box):
    """The text of a message box."""
    text = C.create_unicode_buffer(2048)
    user32.SendMessageW(user32.GetDlgItem(C.c_void_p(box), 0xFFFF), 0xD, len(text), C.addressof(text))
    return text.value


def until(what, check, limit=10):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        try:
            if result := check():
                return result
        except (OSError, ValueError, IndexError, KeyError):
            pass  # The app may be replacing the file at this instant.
        time.sleep(0.05)
    raise AssertionError(f"Timed out: {what}")


def passed(what):
    print(f"PASS {what}", flush=True)


def loaded(pid, folder):
    process = kernel32.OpenProcess(0x410, False, pid)
    modules, needed = (C.c_void_p * 1024)(), W.DWORD()
    psapi.EnumProcessModulesEx(process, modules, C.sizeof(modules), C.byref(needed), 3)
    names, name = [], C.create_unicode_buffer(1024)
    for module in modules[:needed.value // C.sizeof(C.c_void_p)]:
        psapi.GetModuleFileNameExW(process, module, name, 1024)
        names.append(name.value.lower())
    kernel32.CloseHandle(process)
    return [name for name in names if name.startswith(str(folder).lower())]


class App:
    def __init__(self, bundle, name, *arguments):
        self.data = bundle / "data"
        self.process = subprocess.Popen([bundle / f"{name}.exe", *arguments])
        self.host = until("tray host window", lambda: windows(self.process.pid, "Windstrap.TrayHost"))[0]

    def read(self, module, file):
        return json.loads((self.data / module / file).read_text(encoding="utf-8"))

    def ask(self, action, body=""):
        payload = body.encode()
        request = CopyData(action, len(payload), payload)
        return user32.SendMessageW(self.host, 0x4A, 0, C.addressof(request))

    def state(self, module):
        return self.read(module, "controller.json")["state"]

    def apply(self, module, **values):
        settings = self.read(module, "settings.json")
        settings["values"] |= values
        settings["draft"] |= values
        pipeline.write_json(self.data / module / "settings.json", settings)
        return self.ask(APPLY, module)

    def log(self, module):
        try:
            lines = (self.data / "log.txt").read_text(encoding="utf-8").splitlines()
            return "\n".join(line for line in lines if f" [{module}]" in line)
        except FileNotFoundError:
            return ""

    def pid(self, module):
        return self.read(module, "controller.json")["pid"]

    def reported(self):
        """The modules that the engine reports as loaded, which Settings shows. Without administrator rights it uses a file."""
        modules, stores = set(), []
        for file in (self.data / "engine" / "Sessions").glob(f"{self.process.pid}_*.hiv"):
            store = W.HKEY()
            if not advapi32.RegLoadAppKeyW(str(file), C.byref(store), winreg.KEY_READ | winreg.KEY_WRITE, 0, 0):
                stores.append(winreg.OpenKey(store.value, ""))
                advapi32.RegCloseKey(store)
        try:
            stores.append(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WindhawkSessions", 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY))
        except OSError:
            pass
        for store in stores:
            with store:
                for session in range(winreg.QueryInfoKey(store)[0]):
                    if (name := winreg.EnumKey(store, session)).startswith(f"{self.process.pid}_"):
                        with winreg.OpenKey(store, name + r"\mod-status") as status:
                            values = [winreg.EnumValue(status, index) for index in range(winreg.QueryInfoKey(status)[1])]
                            modules |= {value[0].split("_", 1)[1] for value in values if value[1].endswith("|Loaded")}
        return modules

    def has_icon(self):
        icon, area = IconId(C.sizeof(IconId), self.host, 1), W.RECT()
        return shell32.Shell_NotifyIconGetRect(C.byref(icon), C.byref(area)) == 0

    def settings_window(self):
        windows_with_property = []

        def visit(window, _):
            if user32.GetPropW(window, "Windstrap.Settings"):
                owner = W.DWORD()
                user32.GetWindowThreadProcessId(window, C.byref(owner))
                if self.owns(owner.value):
                    windows_with_property.append(window)
            return True
        user32.EnumWindows(C.WINFUNCTYPE(W.BOOL, C.c_void_p, C.c_ssize_t)(visit), 0)
        return windows_with_property

    def progress_window(self):
        """The window about modules that load symbols. It belongs to the same program as Settings."""
        found, window = [], None
        while window := user32.FindWindowExW(None, window, "WinUIDesktopWin32WindowClass", None):
            owner = W.DWORD()
            user32.GetWindowThreadProcessId(window, C.byref(owner))
            if user32.IsWindowVisible(C.c_void_p(window)) and self.owns(owner.value) and not user32.GetPropW(window, "Windstrap.Settings"):
                found.append(window)
        return found

    def owns(self, pid):
        process = kernel32.OpenProcess(0x1000, False, pid)
        name, size = C.create_unicode_buffer(1024), W.DWORD(1024)
        kernel32.QueryFullProcessImageNameW(C.c_void_p(process), 0, name, C.byref(size))
        kernel32.CloseHandle(process)
        return name.value.lower().startswith(str(self.data.parent).lower())

    def close_settings(self):
        for window in self.settings_window():
            user32.PostMessageW(window, 0x10, 0, 0)
        until("Settings closed", lambda: not self.settings_window())
        time.sleep(0.5)  # The host still has to notice that the process ended.


def click(app, keys):
    """Right-click the fixture's icon, then press keys in the menu it opens. Returns the menu's labels."""
    worker = until("tray module's process", lambda: app.pid("tray-menu"))
    window = until("fixture window", lambda: windows(worker, "WindstrapTrayMenuTest"))[0]
    user32.PostMessageW(window, 0x8001, 0, 0x205)
    popup = until("tray menu", lambda: windows(worker, "#32768"))[0]
    menu = until("menu contents", lambda: user32.SendMessageW(popup, 0x1E1, 0, 0))
    labels, label = [], C.create_unicode_buffer(256)
    for index in range(user32.GetMenuItemCount(menu)):
        user32.GetMenuStringW(menu, index, label, 256, 0x400)
        labels.append(label.value)
    for key in keys:
        user32.PostMessageW(popup, 0x100, key, 0)
    until("menu closed", lambda: not windows(worker, "#32768"))
    return labels


UP, DOWN, ENTER, ESCAPE = 0x26, 0x28, 0x0D, 0x1B


def verify_tray(app):
    logged = lambda text: text in app.log("tray-menu")
    until("module icon replaced the app's icon", lambda: logged("icon 1: 1") and not app.has_icon())
    passed("the module's tray icon is the only one")

    for style in ("command", "returned"):
        count = app.log("tray-menu").count("settings changed")
        app.apply("tray-menu", Style=style)
        until("style applied", lambda: app.log("tray-menu").count("settings changed") > count)
        labels = click(app, [UP, ENTER])
        assert labels == ["Say &hello", "", "Mod settings\tF2", "", "App settings"], labels
        until("Settings from the added item", app.settings_window)
        app.close_settings()
        count = app.log("tray-menu").count("chose 1")
        click(app, [DOWN, ENTER])
        until("the module's own item", lambda: app.log("tray-menu").count("chose 1") == count + 1)
        passed(f"Settings item and the module's own items work ({style})")

    click(app, [DOWN, DOWN, ENTER])
    until("Windstrap_OpenSettings", lambda: logged("opened settings: 1") and app.settings_window())
    app.close_settings()
    passed("a tool mod opened Settings through the API")

    worker = app.pid("tray-menu")
    app.apply("tray-menu", Restart=1)
    until("restarted with the new settings", lambda: app.pid("tray-menu") not in (0, worker) and app.state("tray-menu") == "running")
    app.apply("tray-menu", Restart=0)
    until("module icon after the restart", lambda: not app.has_icon())
    passed("a tool mod restarted itself for new settings")

    app.apply("tray-menu", Hidden=1)
    until("app icon after the module hid its icon", app.has_icon)
    app.apply("tray-menu", Hidden=0)
    until("module icon again", lambda: not app.has_icon())
    assert app.ask(DISABLE, "tray-menu") == 1
    until("app icon after disabling", app.has_icon)
    assert app.ask(ENABLE, "tray-menu") == 1
    until("module icon after enabling", lambda: not app.has_icon())
    subprocess.run(["taskkill", "/f", "/pid", str(app.read("tray-menu", "controller.json")["pid"])], check=True, capture_output=True)
    until("app icon after the module crashed", app.has_icon)
    app.ask(RESTART, "tray-menu")
    until("module icon after restarting", lambda: not app.has_icon())
    passed("the app's icon returns when the module hides its icon, is disabled, or crashes")


def verify_tool_mods(app):
    """The engine loads tool mods into their own processes, whichever way they are written."""
    until("legacy tool mod", lambda: "asked=42 count=7 text=[ kept ] bytes=1,171,255 file=1 library=1" in app.log("legacy-tool"))
    app.apply("legacy-tool", Answer=9)
    until("legacy settings", lambda: "answer=9" in app.log("legacy-tool"))
    passed("an older tool mod hooked a function, used a DLL that it brings, and read what was stored")

    header = "header-lifecycle"
    until("entry point", lambda: "entry thread" in app.log(header))
    ini = app.data / "engine" / "ModsWritable" / f"{header}.ini"
    until("dynamic options", lambda: "::wh_select_option::General.Device::first=First device (online)" in ini.read_text(encoding="utf-16"))
    app.apply(header, **{"General.Rules[0].Title": "updated"})
    until("reload", lambda: "reloaded rule: updated" in app.log(header))
    assert app.ask(LOGGING, f"{header} off") == 1
    time.sleep(1)
    quiet = app.log(header)
    assert quiet.count("reloaded rule") == 1, "Changing an option must not look like changed settings"
    app.apply(header, **{"General.Rules[0].Title": "unseen"})
    time.sleep(1)
    assert app.log(header) == quiet, "Off must not write to the log"
    assert not app.ask(LOGGING, f"{header} errors") and app.ask(LOGGING, f"{header} mod") == 1
    time.sleep(1)
    app.ask(DISABLE, header)
    until("stopped", lambda: app.state(header) == "stopped")
    log = app.log(header)
    order = [log.index(event) for event in ("fixture after init", "entry thread", "fixture before uninit", "fixture uninitialized")]
    assert order == sorted(order) and app.read(header, "controller.json")["detail"] == "", log
    app.ask(ENABLE, header)
    until("enabled again", lambda: app.state(header) == "running")
    passed("a tool mod's callbacks, dynamic options, and logging")


def verify_hybrid(app, output):
    lines = lambda: output.read_text(encoding="utf-8").splitlines()
    until("both halves", lambda: lines() == ["loaded 5"] and "own process 5" in app.log("hybrid-probe"))
    app.apply("hybrid-probe", Answer=6)
    until("both halves changed", lambda: lines()[-1] == "changed 6" and "own process changed 6" in app.log("hybrid-probe"))
    pid = app.pid("hybrid-probe")
    assert app.ask(RESTART, "hybrid-probe") == 1
    assert app.ask(RESTART, "hybrid-probe") == 1, "A second click must not look like a failure"
    until("both halves restarted", lambda: lines()[-2:] == ["unloaded 6", "loaded 6"] and app.pid("hybrid-probe") not in (0, pid))
    app.ask(DISABLE, "hybrid-probe")
    until("both halves stopped", lambda: lines()[-1] == "unloaded 6" and app.state("hybrid-probe") == "stopped")
    app.ask(ENABLE, "hybrid-probe")
    until("both halves again", lambda: lines()[-1] == "loaded 6" and app.state("hybrid-probe") == "running")
    passed("a hybrid mod ran in its own process and inside another program")


def verify_new_program(app):
    """Reaching a program that no module named restarts the engine, which must not disturb the tool mods."""
    tools = ("tray-menu", "header-lifecycle", "legacy-tool", "hybrid-probe")
    before = {module: app.pid(module) for module in tools}
    assert app.ask(PROCESSES, 'injected-probe {"include": ["windstrap-other.exe"]}') == 1
    count = app.log("tray-menu").count("settings changed")
    app.apply("tray-menu", Style="command")
    until("settings after the engine restarted", lambda: app.log("tray-menu").count("settings changed") > count)
    app.ask(RESTART, "legacy-tool")
    until("a new process", lambda: app.pid("legacy-tool") not in (0, before.pop("legacy-tool", None)) and app.state("legacy-tool") == "running")
    assert before == {module: app.pid(module) for module in before}, "The other tool mods must keep running"
    assert app.ask(PROCESSES, 'injected-probe {"include": []}') == 1
    passed("tool mods kept running while the engine restarted")


def verify_engine(app, target, output, bundle):
    lines = lambda: output.read_text(encoding="utf-8").splitlines()
    last = lambda event, answer, label="quoted text": until(
        f"{event} {answer}", lambda: lines()[-1] == f"{event} answer={answer} label=[{label}]")
    unloaded = lambda: until("unloaded", lambda: lines()[-1].startswith("unloaded answer=") and "4321" not in lines()[-1])
    last("loaded", 1234)
    assert app.state("injected-probe") == "running"
    passed("an injected mod loaded and hooked its target")

    for label in ('"quoted"', "  padded  ", "a;b=c|d", "Grüße 日本"):
        assert app.apply("injected-probe", Answer=77, Label=label) == 5
        last("changed", 77, label)
    app.apply("injected-probe", Label="line\nbreak")
    assert app.state("injected-probe") == "stopped" and "line breaks" in app.read("injected-probe", "controller.json")["detail"]
    assert app.ask(PROCESSES, 'injected-probe {"exclude": []}') == 1, "Other options must still be saved"
    app.ask(DISABLE, "injected-probe")
    unloaded()
    app.apply("injected-probe", Label="quoted text")
    app.ask(ENABLE, "injected-probe")
    last("loaded", 77)
    passed("settings changes reached the target, and a line break was reported without keeping the module on")

    app.ask(DISABLE, "injected-probe")
    unloaded()
    assert app.state("injected-probe") == "stopped"
    app.ask(ENABLE, "injected-probe")
    last("loaded", 77)
    count = len(lines())
    assert app.ask(RESTART, "injected-probe") == 1
    until("restart", lambda: len(lines()) == count + 2 and lines()[-1].startswith("loaded"))
    passed("disable, enable, and restart")

    lists = lambda **changes: "injected-probe " + json.dumps({"include": [], "exclude": [], "customOnly": False} | changes)
    assert app.ask(PROCESSES, lists(exclude=["windstrap-probe-target.exe"])) == 1
    unloaded()
    assert app.ask(PROCESSES, lists(include=["windstrap-probe-target.exe"], customOnly=True)) == 1
    last("loaded", 77)
    assert app.ask(PROCESSES, lists()) == 1
    ini = lambda: (app.data / "engine" / "Mods" / "injected-probe.ini").read_text(encoding="utf-16")
    assert app.ask(PROCESSES, "injected-probe " + json.dumps({"exclude": ["other.exe"]})) == 1
    assert app.ask(PROCESSES, "injected-probe " + json.dumps({"criticalPatterns": True})) == 1
    assert "ExcludeCustom=other.exe" in ini() and "PatternsMatchCriticalSystemProcesses=1" in ini(), "Options must be saved one at a time"
    assert app.ask(PROCESSES, lists(criticalPatterns=False)) == 1
    assert "PatternsMatchCriticalSystemProcesses=0" in ini()
    passed("custom process lists and options")

    app.apply("injected-probe", Answer=4321)
    app.ask(RESTART, "injected-probe")
    last("opened", 4321)
    until("Settings from the target process", app.settings_window)
    app.close_settings()
    passed("an injected mod opened Settings through the API")

    user32.PostMessageW(app.host, EXPLORER_CRASHED, 0, 0)
    time.sleep(0.5)
    assert app.state("injected-probe") == "running", "One crash must not pause modules"
    user32.PostMessageW(app.host, EXPLORER_CRASHED, 0, 0)
    unloaded()
    assert app.read("injected-probe", "controller.json")["detail"] == "Paused"
    until("hybrid mod paused", lambda: app.state("hybrid-probe") == "stopped" and app.read("hybrid-probe", "controller.json")["detail"] == "Paused")
    assert app.state("header-lifecycle") == "running", "Only modules inside other programs are paused"
    assert json.loads((app.data / "host.json").read_text())["enginePaused"]
    until("Settings after repeated crashes", app.settings_window)
    app.close_settings()
    app.apply("injected-probe", Answer=55)
    assert app.ask(RESUME) == 1
    last("loaded", 55)
    until("hybrid mod resumed", lambda: app.state("hybrid-probe") == "running")
    passed("two reported Explorer crashes paused injected mods until they were resumed")


def verify_log(app):
    """All modules write to one log, wherever they run, and it doesn't grow forever."""
    module = "injected-probe"
    log, previous = app.data / "log.txt", app.data / "log-previous.txt"
    app.apply(module, Answer=61)
    until("message from another program", lambda: app.log(module).count("changed 61") == 1)
    assert all(app.ask(LOGGING, f"{name} off") == 1 for name in (module, "hybrid-probe"))
    app.apply(module, Answer=62)
    time.sleep(1)
    assert "changed 62" not in app.log(module), "Off must not write to the log"

    # Only one program can read the debug output.
    kernel32.CreateEventW.restype = C.c_void_p
    other = kernel32.CreateEventW(None, False, False, "DBWIN_DATA_READY")
    assert other and all(app.ask(LOGGING, f"{name} mod") == 1 for name in (module, "hybrid-probe"))
    until("another reader", lambda: "Another program" in log.read_text(encoding="utf-8"))
    kernel32.CloseHandle(C.c_void_p(other))
    time.sleep(2.5)
    app.apply(module, Answer=63)
    until("reading again", lambda: app.log(module).count("changed 63") == 1)

    with log.open("ab") as file:
        file.write(b"x" * 2 * 1024 * 1024)
        file.flush()
        app.apply(module, Answer=66)
        until("message while another program has the log open", lambda: "changed 66" in app.log(module))
        assert not previous.exists()
    app.apply(module, Answer=64)
    until("a new log", lambda: previous.stat().st_size > 2 * 1024 * 1024 and "changed 64" in previous.read_text(encoding="utf-8"))
    app.apply(module, Answer=65)
    until("message in the new log", lambda: "changed 65" in app.log(module) and log.stat().st_size < 65536)
    passed("one log for every module, which waits for other readers and starts over when it is full")


def verify_damaged_preferences(bundle):
    """A module whose saved options can't be read might be off, or kept out of a program. It must not run, and nothing may replace the file."""
    module, folder = "header-lifecycle", bundle / "data" / "header-lifecycle"
    damaged = '{"enabled": false, "exclude": ["other.exe"'
    (folder / "preferences.json").write_text(damaged)
    app = App(bundle, "Runtime Test")
    try:
        until("damaged options", lambda: "can't be read" in app.read(module, "controller.json")["detail"])
        until("the other modules", lambda: app.state("legacy-tool") == "running")
        assert app.state(module) == "stopped" and not app.ask(LOGGING, f"{module} mod") and not app.ask(RESTART, module)
        assert (folder / "preferences.json").read_text() == damaged
        assert app.ask(DISABLE, module) == 1 and app.ask(ENABLE, module) == 1
        until("starting over", lambda: app.state(module) == "running")
        assert (folder / "preferences-damaged.json").read_text() == damaged and app.read(module, "preferences.json") == {"enabled": True}
        assert app.ask(QUIT) == 1 and app.process.wait(15) == 0
    finally:
        if app.process.poll() is None:
            app.process.kill()
    passed("a module with damaged options stays stopped until the user turns it off and on")


def verify_32_bit(artifacts, bundle):
    """The same module also enters a 32-bit program, with its own engine and build."""
    folder = artifacts / "32"
    folder.mkdir()
    output, executable = folder / "probe.txt", folder / "windstrap-probe-target.exe"
    shutil.copy(pathlib.Path(os.environ["SystemRoot"]) / "SysWOW64/cmd.exe", executable)
    target = subprocess.Popen([executable, "/k"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              env=os.environ | {"WINDSTRAP_PROBE_OUTPUT": str(output)}, creationflags=subprocess.CREATE_NO_WINDOW)
    last = lambda text: until(f"32-bit {text}", lambda: output.read_text(encoding="utf-8").splitlines()[-1].startswith(text))
    app = App(bundle, "Runtime Test")
    try:
        last("loaded")
        app.ask(DISABLE, "injected-probe")
        last("unloaded")
        app.ask(ENABLE, "injected-probe")
        last("loaded")
        assert any("\\engine\\1\\32\\" in name for name in loaded(target.pid, bundle))
        assert app.ask(QUIT) == 1
        until("32-bit engine unloaded", lambda: not loaded(target.pid, bundle))
        assert target.poll() is None
        passed("an injected mod loaded into and left a 32-bit program")
    finally:
        if app.process.poll() is None:
            app.process.kill()
        target.kill()


def verify_upgrade(kit, artifacts):
    """Copying a new version over an app replaces it, whatever is still in use, and keeps what was saved."""
    folder, module = artifacts / "upgrade", "upgrade-probe"
    folder.mkdir()
    source = folder / f"{module}.wh.cpp"
    source.write_text((ROOT / "tests/fixtures/header-lifecycle.wh.cpp").read_text(encoding="utf-8").replace("header-lifecycle", module), encoding="utf-8")
    project = {"version": 1, "appId": str(uuid.uuid4()), "name": "Upgrade Test", "modules": [{"source": str(source)}]}
    bundle, update, before = (folder / name for name in ("app", "update", "before"))
    pipeline.build(kit, folder, project | {"output": str(bundle)})
    shutil.copytree(bundle, before)
    first = pipeline.app_folder(bundle)
    pipeline.build(kit, folder, project | {"output": str(update), "appVersion": "2", "zip": True})
    second = bundle / "app" / pipeline.app_folder(update).name
    assert second.name > first.name

    def run(check):
        app = App(bundle, "Upgrade Test", "-tray-only")
        try:
            until("the module", lambda: app.state(module) == "running" and app.reported() == {module})
            check(app)
            assert app.ask(QUIT) == 1 and app.process.wait(15) == 0
        finally:
            if app.process.poll() is None:
                app.process.kill()

    def change(app):
        settings = app.read(module, "settings.json")
        settings["values"]["General.Strength"] = settings["draft"]["General"]["Strength"] = "0.75"
        pipeline.write_json(app.data / module / "settings.json", settings)
        assert app.ask(APPLY, module) == 5
    run(change)
    library = first / "engine/1/64/windhawk.dll"
    with library.open("rb"):  # As if a program still had it loaded
        shutil.unpack_archive(update / "Upgrade Test 2.zip", bundle)
        run(lambda app: until("only what is in use to be left", lambda: {file for file in first.rglob("*") if file.is_file()} == {library, first / "resources/app-catalog.json"}))
    saved = json.loads((bundle / "data" / module / "settings.json").read_text(encoding="utf-8"))
    assert saved["values"]["General.Strength"] == "0.75", saved
    run(lambda app: until("the earlier build to be gone", lambda: not first.exists()))
    assert pipeline.app_folder(bundle) == second, "Nothing else belongs in this folder"

    shutil.copytree(before, bundle, dirs_exist_ok=True)
    run(lambda app: time.sleep(1))
    assert {entry.name for entry in (bundle / "app").iterdir()} == {"runtime", first.name, second.name}, "An earlier build must not remove a later one"
    passed("a new version copied over the app replaced it, with a library of the old one in use")


def verify_icon_records(kit, artifacts, first_kit=None):
    """Windows remembers a tray icon by its program's path, so a module's icon keeps its place only if that path survives updates."""
    folder, module = artifacts / "icon-records", "icon-record-probe"
    folder.mkdir()
    bundle, name, source = folder / "app", "Icon Record Test", folder / f"{module}.wh.cpp"
    # A tool mod runs only once for each user, and another app of this test has the same one.
    source.write_text((ROOT / "tests/fixtures/tray-menu.wh.cpp").read_text(encoding="utf-8").replace("tray-menu", module), encoding="utf-8")
    project = {"version": 1, "appId": str(uuid.uuid4()), "name": name, "modules": [{"source": str(source)}]}
    pipeline.build(first_kit or kit, folder, project | {"output": str(bundle)})
    for update in ("second", "third"):
        pipeline.build(kit, folder, project | {"output": str(folder / update)})
    (bundle / "data" / module).mkdir(parents=True)
    pipeline.write_json(bundle / "data" / module / "preferences.json", {"logging": "mod"})
    shared = bundle / "app/runtime"

    def records():
        found = {}
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\NotifyIconSettings") as icons:
            for index in range(winreg.QueryInfoKey(icons)[0]):
                with winreg.OpenKey(icons, winreg.EnumKey(icons, index)) as icon:
                    values = {value[0]: value[1] for value in (winreg.EnumValue(icon, number) for number in range(winreg.QueryInfoKey(icon)[1]))}
                path = pathlib.Path(values.get("ExecutablePath", ""))
                if path.name == "ModHost.exe" and bundle in path.parents:
                    found[winreg.EnumKey(icons, index)] = values.get("IsPromoted", 0)
        return found

    def promote(record, shown):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Control Panel\NotifyIconSettings\{record}", 0, winreg.KEY_SET_VALUE) as icon:
            winreg.SetValueEx(icon, "IsPromoted", 0, winreg.REG_DWORD, shown)

    def run():
        shown = (bundle / "data/log.txt").read_text(encoding="utf-8").count("icon 1: 1") if (bundle / "data/log.txt").exists() else 0
        app = App(bundle, name, "-tray-only")
        try:
            until("the module's icon", lambda: app.state(module) == "running" and app.log(module).count("icon 1: 1") > shown)
            until("a record of the icon", records)
            time.sleep(2)  # Explorer adds a record shortly after the icon.
            assert app.ask(QUIT) == 1 and app.process.wait(15) == 0
        finally:
            if app.process.poll() is None:
                app.process.kill()
        return records()

    def is_current(build):
        brought = {file.name: file.read_bytes() for file in (bundle / "app" / build / "runtime").iterdir()}
        return brought == {file.name: file.read_bytes() for file in shared.iterdir()}

    record, = run()
    promote(record, 1)  # As if the user had chosen to show it in the taskbar
    try:
        second, third = (pipeline.app_folder(folder / update).name for update in ("second", "third"))
        shutil.copytree(folder / "second", bundle, dirs_exist_ok=True)
        assert run() == {record: 1}, f"An update gave the icon another record: {records()}"
        until("only what the build brings", lambda: is_current(second))
        until("the first build to be gone", lambda: {entry.name for entry in (bundle / "app").iterdir()} == {"runtime", second})
        files = lambda: {file.name: file.stat().st_ino for file in shared.iterdir()}
        before = files()
        assert run() == {record: 1} and files() == before, "The same files were copied again"

        # Another version of the program, which still runs. It can't be replaced then.
        program = shared / "ModHost.exe"
        program.write_bytes(program.read_bytes() + b"other")
        earlier = subprocess.Popen([program], creationflags=4)  # Suspended
        try:
            shutil.copytree(folder / "third", bundle, dirs_exist_ok=True)
            assert run() == {record: 1}, f"An update gave the icon another record: {records()}"
            assert program.read_bytes() == (bundle / "app" / third / "runtime/ModHost.exe").read_bytes() and earlier.poll() is None
        finally:
            earlier.kill()
            earlier.wait()
        assert run() == {record: 1}
        until("the program that was moved aside to be gone", lambda: is_current(third))
    finally:
        promote(record, 0)
    passed("a module's tray icon kept its record through updates, also with its earlier program still running")


def verify_two_apps(kit, artifacts):
    """Two apps hook the same function of one program, and the first to start also quits first."""
    executable = artifacts / "windstrap-shared-target.exe"  # The other checks run at the same time.
    shutil.copy(pathlib.Path(os.environ["SystemRoot"]) / "System32/cmd.exe", executable)
    probe = (ROOT / "tests/fixtures/injected-probe.wh.cpp").read_text(encoding="utf-8").replace("windstrap-probe-target.exe", executable.name)

    def build(answer):
        folder = artifacts / f"app-{answer}"
        folder.mkdir()
        source = folder / f"probe-{answer}.wh.cpp"
        source.write_text(probe.replace("injected-probe", f"probe-{answer}").replace("Answer: 1234", f"Answer: {answer}"), encoding="utf-8")
        return pipeline.build(kit, folder, {"version": 1, "appId": str(uuid.uuid4()), "name": f"App {answer}",
                                            "output": str(folder / "app"), "modules": [{"source": str(source)}]})

    with concurrent.futures.ThreadPoolExecutor() as pool:
        bundles = list(pool.map(build, (1111, 2222)))
    output = artifacts / "two-apps.txt"
    target = subprocess.Popen([executable, "/k"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              env=os.environ | {"WINDSTRAP_PROBE_OUTPUT": str(output)}, creationflags=subprocess.CREATE_NO_WINDOW)
    apps = []
    event = lambda text: until(text, lambda: output.read_text(encoding="utf-8").splitlines()[-1].startswith(text))
    try:
        for bundle, answer in zip(bundles, (1111, 2222)):
            apps.append(App(bundle, f"App {answer}"))
            event(f"loaded answer={answer}")
        assert all(loaded(target.pid, bundle) for bundle in bundles)
        assert apps[0].ask(QUIT) == 1
        until("first app unloaded", lambda: not loaded(target.pid, bundles[0]))
        apps[1].apply("probe-2222", Label="still here")
        event("changed answer=2222 label=[still here]")
        until("status", lambda: apps[1].reported() == {"probe-2222"})
        apps[1].ask(DISABLE, "probe-2222")
        event("unloaded")
        apps[1].ask(ENABLE, "probe-2222")
        event("loaded answer=2222")
        until("status after turning the only module off and on", lambda: apps[1].reported() == {"probe-2222"})
        assert apps[1].ask(QUIT) == 1
        until("second app unloaded", lambda: not loaded(target.pid, bundles[1]))
        event("unloaded answer=")
        assert "2222" not in output.read_text(encoding="utf-8").splitlines()[-1] and target.poll() is None
        passed("two apps shared a program and a hooked function, and quit in the order they started")
    finally:
        for app in apps:
            if app.process.poll() is None:
                app.process.kill()
        target.kill()


class SymbolServer(http.server.BaseHTTPRequestHandler):
    """Sends part of a file slowly and then gives up, or says right away that it has none."""
    slow, requests = True, 0

    def do_GET(self):
        if not self.path.endswith(".pdb"):
            return self.send_error(404)
        SymbolServer.requests += 1
        if not SymbolServer.slow:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Length", "1000000")
        self.end_headers()
        try:
            for _ in range(80):
                self.wfile.write(bytes(10000))
                time.sleep(0.1)
        except OSError:
            pass  # The mod was turned off.

    def log_message(self, *_):
        pass


def verify_symbols(kit, artifacts):
    """A module downloads symbols slowly and fails, is tried again, and then loads without them."""
    folder = artifacts / "symbols"
    folder.mkdir()
    executable = folder / "windstrap-symbol-target.exe"
    shutil.copy(pathlib.Path(os.environ["SystemRoot"]) / "System32/cmd.exe", executable)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SymbolServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    source = folder / "symbol-probe.wh.cpp"
    source.write_text((ROOT / "tests/fixtures/symbol-probe.wh.cpp").read_text(encoding="utf-8").replace(
        'Server: ""', f"Server: http://127.0.0.1:{server.server_port}"), encoding="utf-8")
    bundle = pipeline.build(kit, folder, {"version": 1, "appId": str(uuid.uuid4()), "name": "Symbol Test", "output": str(folder / "app"),
                                          "modules": [{"source": str(source)}]})
    target = subprocess.Popen([executable, "/k"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    app = App(bundle, "Symbol Test")
    module = "symbol-probe"
    try:
        until("download", lambda: SymbolServer.requests)
        activity = C.c_int()
        shell32.SHQueryUserNotificationState(C.byref(activity))
        interruptible = activity.value not in (1, 2, 3)  # Nobody is here, or something fills the screen.
        if interruptible:
            window = until("progress window", app.progress_window)[0]
            assert app.state(module) == "running" and user32.GetForegroundWindow() != window, "It must not take the focus"
            open_page = user32.RegisterWindowMessageW("Windstrap.OpenSettings")
            user32.PostMessageW(app.host, open_page, 0, 0)
            until("Settings during the download", lambda: app.settings_window() and not app.progress_window())
            app.close_settings()
            until("the progress window again", app.progress_window)
            assert app.state(module) == "running", "The download ended too early for this check"
        until("failure", lambda: app.state(module) == "failed", 20)
        assert app.read(module, "controller.json")["detail"] == "Couldn't load into windstrap-symbol-target.exe"
        assert app.apply(module, Required=1) and app.state(module) == "failed", "Saving settings must not hide the failure"

        SymbolServer.slow = False
        count = SymbolServer.requests
        assert app.ask(RESTART, module) == 1
        until("another try", lambda: SymbolServer.requests > count and app.state(module) == "failed")
        if interruptible:
            assert app.progress_window(), "The window must stay open after a failure"
        user32.PostMessageW(app.host, user32.RegisterWindowMessageW("Windstrap.OpenSettings"), 0, 0)
        until("Settings in its place", lambda: app.settings_window() and not app.progress_window())
        app.close_settings()

        app.apply(module, Required=0)
        count = SymbolServer.requests
        app.ask(RESTART, module)
        until("loaded without symbols", lambda: SymbolServer.requests > count and app.reported() == {module} and app.state(module) == "running")
        time.sleep(2.5)
        assert not app.progress_window(), "A short download must not open the window"
        assert app.ask(QUIT) == 1 and app.process.wait(15) == 0
        passed("a slow symbol download, its failure, and another try" + ("" if interruptible else " (without the window, because Windows reports that nobody is watching)"))
    finally:
        if app.process.poll() is None:
            app.process.kill()
        target.kill()
        server.shutdown()


class StartupInfo(C.Structure):
    _fields_ = [("size", W.DWORD), ("reserved", W.LPWSTR), ("desktop", W.LPWSTR), ("title", W.LPWSTR), ("place", W.DWORD * 7), ("flags", W.DWORD),
                ("show", W.WORD), ("reserved_size", W.WORD), ("reserved_data", C.c_void_p), ("handles", C.c_void_p * 3)]


class ProcessInfo(C.Structure):
    _fields_ = [("process", C.c_void_p), ("thread", C.c_void_p), ("pid", W.DWORD), ("thread_id", W.DWORD)]


def run_unseen(command, log, limit):
    """Run a command on a desktop of its own, so that nothing it opens shows or takes the focus. Whatever it starts ends with it."""
    user32.CreateDesktopW.restype = kernel32.CreateJobObjectW.restype = C.c_void_p
    name = f"windstrap-test-{os.getpid()}"
    desktop = C.c_void_p(user32.CreateDesktopW(name, None, None, 0, 0x10000000, None))
    job = C.c_void_p(kernel32.CreateJobObjectW(None, None))
    limits = (C.c_byte * 144)()  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    C.c_uint32.from_buffer(limits, 16).value = 0x2000  # End everything in the job when its handle is closed.
    assert desktop and job and kernel32.SetInformationJobObject(job, 9, limits, len(limits)), C.WinError(C.get_last_error())
    with open(log, "w+b") as output, open(os.devnull, "rb") as nothing:
        handles = [msvcrt.get_osfhandle(file.fileno()) for file in (nothing, output, output)]
        for handle in handles:
            os.set_handle_inheritable(handle, True)
        startup = StartupInfo(size=C.sizeof(StartupInfo), desktop=name, flags=0x100, handles=(C.c_void_p * 3)(*handles))
        child, line = ProcessInfo(), C.create_unicode_buffer(subprocess.list2cmdline(map(str, command)))
        try:
            # Suspended until it is in the job, and without a console window.
            assert kernel32.CreateProcessW(None, line, None, None, True, 0x08000004, None, None, C.byref(startup), C.byref(child)), C.WinError(C.get_last_error())
            process, code = C.c_void_p(child.process), W.DWORD(1)
            assert kernel32.AssignProcessToJobObject(job, process), C.WinError(C.get_last_error())
            kernel32.ResumeThread(C.c_void_p(child.thread))
            if not kernel32.WaitForSingleObject(process, limit * 1000):
                kernel32.GetExitCodeProcess(process, C.byref(code))
            else:
                output.write(b"\nStopped, because it took too long\n")
        finally:
            kernel32.CloseHandle(job)
            user32.CloseDesktop(desktop)
        output.seek(0)
        return code.value, output.read().decode("utf-8", "replace")


HYBRID, TOOL, INJECTED, OTHER = "timing-hybrid", "timing-tool", "timing-injected", "timing-other"


class TimingApp(App):
    """An app with a module of each kind, and the program that they enter."""

    def __init__(self, bundle, target):
        super().__init__(bundle, "Timing Test", "-tray-only")
        self.target = target

    def enters(self, module):
        return any(pathlib.Path(name).name.startswith(f"{module}_") for name in loaded(self.target.pid, self.data))

    def situation(self, module):
        """What is saved, reported, and told to the engine, and which halves of the module really run."""
        report, preferences = self.read(module, "controller.json"), self.data / module / "preferences.json"
        saved = not preferences.exists() or json.loads(preferences.read_text(encoding="utf-8")).get("enabled", True)
        ini = self.data / "engine/Mods" / f"{module}.ini"  # A module that couldn't be installed has none.
        return {"saved": saved, "reported": report["state"], "detail": report["detail"], "told": ini.exists() and "Disabled=0" in ini.read_text(encoding="utf-16"),
                "inside": self.enters(module), "own": bool(report["pid"])}

    def runs(self, module):
        return self.situation(module) == {"saved": True, "reported": "running", "detail": "", "told": True,
                                          "inside": module != TOOL, "own": module in (HYBRID, TOOL)}

    def rests(self, module):
        return self.situation(module) == {"saved": False, "reported": "stopped", "detail": "", "told": False, "inside": False, "own": False}

    def wait(self, what, check, module, limit=12):
        try:
            until(what, lambda: check(module), limit)
        except AssertionError as error:
            raise AssertionError(f"{error}: {self.situation(module)}") from None

    @contextlib.contextmanager
    def held(self, *files, share=3):
        """Keep the host from replacing these files, as a program that has them open does. Without sharing, it can't read them either."""
        kernel32.CreateFileW.restype = C.c_void_p
        handles = [C.c_void_p(kernel32.CreateFileW(str(self.data / file), 0x80000000, share, None, 3, 0, None)) for file in files]
        assert all(handle.value != C.c_void_p(-1).value for handle in handles), C.WinError(C.get_last_error())
        try:
            yield
        finally:
            for handle in handles:
                kernel32.CloseHandle(handle)

    def ask_until_answered(self, action, body=""):
        """Like ask, but close the message boxes that the host shows about it. Returns the answer and the number of boxes."""
        answers, boxes = [], 0
        request = threading.Thread(target=lambda: answers.append(self.ask(action, body)), daemon=True)
        request.start()
        while request.is_alive():
            for box in windows(self.process.pid, "#32770"):
                user32.PostMessageW(box, 0x10, 0, 0)
                boxes += 1
                until("message box closed", lambda: not user32.IsWindow(C.c_void_p(box)))
            request.join(0.05)
        return answers[0], boxes

    def start_again(self):
        """After the app has ended, in the same folder."""
        self.__init__(self.data.parent, self.target)

    def quit(self):
        assert self.ask(QUIT) == 1 and self.process.wait(15) == 0

    def pause(self):
        for _ in range(2):
            user32.PostMessageW(self.host, EXPLORER_CRASHED, 0, 0)


def timing_resume(app):
    app.apply(HYBRID, Delay=2000)
    for delay in (0, 0.1, 1):
        app.pause()
        until("stopping", lambda: app.state(HYBRID) == "stopping")
        time.sleep(delay)
        assert app.ask(RESUME) == 1
        app.wait(f"running after resuming {delay} s after the pause", app.runs, HYBRID)
    app.apply(HYBRID, Delay=0)
    passed("a hybrid mod that was still stopping when its pause ended runs again")


def timing_host_file(app):
    with app.held("host.json"):
        for module in (TOOL, INJECTED, HYBRID):
            assert app.ask(DISABLE, module) == 1, f"{module}: {app.situation(module)}"
            app.wait("off while host.json is in use", app.rests, module)
            assert app.ask(ENABLE, module) == 1
            app.wait("on while host.json is in use", app.runs, module)
            assert app.ask_until_answered(RESTART, module) == (1, 0)
            app.wait("restarted while host.json is in use", app.runs, module)
            assert app.apply(module, Answer=2) == 5
    passed("modules start, stop, and change while another program has host.json open")


def timing_failed_restart(app):
    ini = f"engine/Mods/{INJECTED}.ini"
    with app.held(ini):
        app.ask_until_answered(RESTART, INJECTED)
    app.wait("running after a restart that failed", app.runs, INJECTED)
    count = pathlib.Path(os.environ["WINDSTRAP_TIMING_OUTPUT"]).read_text().count(f"{INJECTED} inside loaded")
    assert app.ask(RESTART, INJECTED) == 1
    until("the next restart", lambda: pathlib.Path(os.environ["WINDSTRAP_TIMING_OUTPUT"]).read_text().count(f"{INJECTED} inside loaded") > count)
    app.wait("running after the next restart", app.runs, INJECTED)
    passed("an injected mod runs again after a restart that failed")


def timing_busy_restart(app):
    """The engine unloads and loads one module after the other, so a slow one holds up the rest in the same program."""
    loads = lambda: pathlib.Path(os.environ["WINDSTRAP_TIMING_OUTPUT"]).read_text().count(f"{INJECTED} inside loaded")
    app.apply(OTHER, Delay=2500)
    time.sleep(1)
    count = loads()
    assert app.ask(DISABLE, OTHER) == 1
    time.sleep(1)
    assert app.ask(RESTART, INJECTED) == 1
    until("loaded anew", lambda: loads() > count)
    app.wait("running after the restart", app.runs, INJECTED)
    app.apply(OTHER, Delay=0)
    assert app.ask(ENABLE, OTHER) == 1
    app.wait("the slow module again", app.runs, OTHER)
    passed("an injected mod restarts in a program that is busy with another one")


def timing_start_while_quitting(app):
    app.apply(TOOL, Delay=1000)
    time.sleep(0.5)
    first = app.process
    assert app.ask(QUIT) == 1
    app.process = subprocess.Popen([app.data.parent / "Timing Test.exe"])
    assert first.wait(15) == 0
    try:
        app.host = until("the app that was started last", lambda: windows(app.process.pid, "Windstrap.TrayHost"))[0]
    except AssertionError as error:  # Seen once on a busy PC.
        said, code = [message_of(box) for box in windows(app.process.pid, "#32770")], app.process.poll()
        raise AssertionError(f"{error}. Exit code: {code}. Message boxes: {said}") from None
    for module in (INJECTED, TOOL, HYBRID):
        app.wait("running after the new start", app.runs, module)
    until("Settings, because it has no icon", app.settings_window)
    app.close_settings()
    app.apply(TOOL, Delay=0)
    passed("the app runs if it is started while it quits")


def timing_end_of_session(app):
    """Windows may end the app as soon as it has answered, and the processes of its tool mods end with it."""
    ended = lambda module: pathlib.Path(os.environ["WINDSTRAP_TIMING_OUTPUT"]).read_text().count(f"{module} own unloaded")
    for module in (TOOL, HYBRID):
        app.apply(module, Delay=700)
    time.sleep(1)
    before = {module: ended(module) for module in (TOOL, HYBRID)}
    began = time.monotonic()
    user32.SendMessageW(app.host, 0x16, 1, 0)  # WM_ENDSESSION
    took = time.monotonic() - began
    app.process.kill()
    app.process.wait(5)
    time.sleep(1.5)
    assert {module: ended(module) - count for module, count in before.items()} == {TOOL: 1, HYBRID: 1}, "Tool mods were ended before they had stopped"
    assert took < 4.5, f"Windows calls a program hung after 5 s, and the app took {took:.1f}"
    app.start_again()
    for module in (TOOL, HYBRID):
        app.apply(module, Delay=0)
        app.wait("running at the next start", app.runs, module)
    passed("tool mods stop properly when the session ends")


def timing_other_error(app):
    for module in (INJECTED, HYBRID):
        app.apply(module, Label="line\nbreak")
        assert "line breaks" in app.situation(module)["detail"]
        assert app.ask(LOGGING, f"{OTHER} mod") == 1 and app.ask(LOGGING, f"{OTHER} off") == 1
        assert "line breaks" in app.situation(module)["detail"], f"A change of another module hid the error: {app.situation(module)}"
        if module == HYBRID:
            app.pause()
            until("paused", lambda: app.situation(module)["detail"] == "Paused")
            assert app.ask(RESUME) == 1
            until("its own process", lambda: app.pid(module))
            assert "line breaks" in app.situation(module)["detail"], "Starting the module hid the error"
        app.apply(module, Label="")
        app.wait("running with usable settings", app.runs, module)
    passed("a change of one module keeps the error of another")


def timing_error_of_one(app):
    with app.held(f"engine/Mods/{INJECTED}.ini"):
        assert not app.ask(DISABLE, INJECTED)
        assert app.runs(OTHER), f"It got the error of the module before it: {app.situation(OTHER)}"
    app.wait("off once its file is free", app.rests, INJECTED)
    assert app.ask(ENABLE, INJECTED) == 1
    app.wait("on again", app.runs, INJECTED)
    passed("the error of a module isn't reported for the ones after it")


def timing_failed_disable(app):
    with app.held(f"engine/Mods/{INJECTED}.ini"):
        assert not app.ask(DISABLE, INJECTED)
        assert "Write engine settings" in app.situation(INJECTED)["detail"]
    app.wait("off once its file is free", app.rests, INJECTED)
    assert app.ask(ENABLE, INJECTED) == 1
    app.wait("on again", app.runs, INJECTED)
    with app.held(f"engine/Mods/{INJECTED}.ini", f"engine/Mods/{HYBRID}.ini"):
        app.pause()
        until("Settings after the pause", app.settings_window)
    paused = {"saved": True, "reported": "stopped", "detail": "Paused", "told": False, "inside": False, "own": False}
    for module in (INJECTED, HYBRID):
        app.wait("paused once its file is free", lambda module: app.situation(module) == paused, module)
    app.close_settings()
    assert app.ask(RESUME) == 1
    for module in (INJECTED, HYBRID):
        app.wait("resumed", app.runs, module)
    passed("modules that couldn't be turned off or paused because of a file in use are unloaded once it is free")


def timing_lost_report(app):
    with app.held(f"{TOOL}/controller.json"):
        assert app.ask(DISABLE, TOOL) == 1
        time.sleep(1)  # It has stopped by now.
        assert app.state(TOOL) == "running"
    app.wait("the report once its file is free", app.rests, TOOL)
    assert app.ask(ENABLE, TOOL) == 1
    app.wait("on again", app.runs, TOOL)
    passed("a report that couldn't be saved arrives later")


def timing_needless_reports(app):
    """Saving a report takes long while the disk is busy, so one change mustn't save those of all modules again."""
    saved = lambda: {module: (app.data / module / "controller.json").stat().st_mtime_ns for module in (HYBRID, TOOL, INJECTED, OTHER)}
    before = saved()
    assert app.apply(INJECTED, Answer=3) == 5 and app.ask(LOGGING, f"{TOOL} mod") == 1 and app.ask(LOGGING, f"{TOOL} off") == 1
    assert saved() == before, "Reports were saved again although nothing in them changed"
    assert app.ask(DISABLE, OTHER) == 1
    app.wait("off", app.rests, OTHER)
    assert {module for module, time in saved().items() if time != before[module]} == {OTHER}
    assert app.ask(ENABLE, OTHER) == 1
    app.wait("on again", app.runs, OTHER)
    passed("a change of one module saves only its own report")


def timing_locked_options(app):
    assert app.ask(LOGGING, f"{INJECTED} mod") == 1
    app.quit()
    with app.held(f"{INJECTED}/preferences.json", share=0):
        app.start_again()
        until("options in use", lambda: "can't be read" in app.read(INJECTED, "controller.json")["detail"])
    assert app.ask(DISABLE, INJECTED) == 1 and app.ask(ENABLE, INJECTED) == 1
    app.wait("running with its options", app.runs, INJECTED)
    app.apply(INJECTED, Answer=5)
    log = app.data / "log.txt"
    until("messages in the log", lambda: "inside changed" in app.log(INJECTED) or "Another program" in log.read_text(encoding="utf-8"))
    assert app.ask(LOGGING, f"{INJECTED} off") == 1
    passed("a module logs again after its options were in use when the app started")


def timing_debug_flood(app):
    """A program that writes debug output without a pause must not stand still when logging changes. This floods the whole session, but briefly."""
    log = app.data / "log.txt"
    blamed = lambda: log.read_text(encoding="utf-8").count("Another program") if log.exists() else 0
    assert app.ask(LOGGING, f"{INJECTED} mod") == 1
    time.sleep(0.5)
    before, longest = blamed(), {}
    for mode in ("detailed", "mod", "off"):
        stop, calls = threading.Event(), []

        def write():
            while not stop.is_set():
                began = time.monotonic()
                kernel32.OutputDebugStringA(f"[WH] [{INJECTED}] flood".encode())
                calls.append(time.monotonic() - began)
        writers = [threading.Thread(target=write) for _ in range(2)]
        for writer in writers:
            writer.start()
        time.sleep(0.1)
        try:
            assert app.ask(LOGGING, f"{INJECTED} {mode}") == 1
            time.sleep(0.1)
        finally:
            stop.set()
            for writer in writers:
                writer.join()
        longest[mode] = round(max(calls), 2)
    assert max(longest.values()) < 1, f"Seconds that writing took: {longest}"
    assert blamed() == before, "The app took a program that writes for one that reads"
    passed("changing logging doesn't stop programs that write debug output")


def timing_damaged_options(app):
    app.quit()
    until("the old copy unloaded", lambda: not app.enters(INJECTED), 15)  # Its program may still wait to write debug output.
    preferences = app.data / INJECTED / "preferences.json"
    damaged = '{"enabled": true, "exclude": ["windstrap-timing-target.exe"'
    preferences.write_text(damaged)
    app.start_again()
    until("damaged options", lambda: "can't be read" in app.read(INJECTED, "controller.json")["detail"])
    blocked = preferences.with_name("preferences.json.tmp")
    blocked.mkdir()  # Saving fails.
    assert not app.ask(DISABLE, INJECTED)
    app.ask(RESTART, INJECTED)
    time.sleep(2.5)
    assert not app.enters(INJECTED), "It entered a program that it may be kept out of"
    assert preferences.read_text() == damaged
    blocked.rmdir()
    assert app.ask(DISABLE, INJECTED) == 1 and app.ask(ENABLE, INJECTED) == 1
    app.wait("starting over", app.runs, INJECTED)
    assert preferences.with_name("preferences-damaged.json").read_text() == damaged
    passed("a module with damaged options stays out of programs while starting over fails")


def exclude(app, *programs):
    assert app.ask(PROCESSES, f"{INJECTED} " + json.dumps({"exclude": programs})) == 1


def timing_excluded_in_use(app):
    with app.held(f"engine/Mods/{INJECTED}.ini"):
        exclude(app, "windstrap-timing-target.exe")
    app.wait("out of the program once its file is free", lambda module: not app.enters(module), INJECTED)
    exclude(app)
    app.wait("back in the program", app.runs, INJECTED)
    passed("a module leaves a program that was excluded while its file was in use")


def timing_excluded_unusable(app):
    app.apply(INJECTED, Label="line\nbreak")
    time.sleep(1)
    assert app.enters(INJECTED), "It must go on with the settings that it had"
    exclude(app, "windstrap-timing-target.exe")
    app.wait("out of the program despite unusable settings", lambda module: not app.enters(module), INJECTED)
    app.quit()
    app.start_again()
    until("the reason", lambda: "line breaks" in app.situation(INJECTED)["detail"])
    time.sleep(2.5)
    assert not app.enters(INJECTED), "It entered a program that it is excluded from"
    exclude(app)
    app.apply(INJECTED, Label="")
    app.wait("back in the program with usable settings", app.runs, INJECTED)
    passed("a module leaves a program that is excluded while its settings can't be used")


def timing_library_in_use(app):
    """An antivirus can have a new DLL open for a moment, or for longer than the app waits."""
    app.quit()
    installed = {module: next((app.data / "engine/Mods/64").glob(f"{module}_*.dll")) for module in (INJECTED, TOOL, HYBRID)}
    for library in installed.values():
        until("the DLL unloaded", lambda: library.write_bytes(b"damaged"))
    with app.held(*installed.values()):
        starting = threading.Thread(target=app.start_again)
        starting.start()
        time.sleep(1)
    starting.join()
    for module in installed:
        app.wait("running once its DLL is free", app.runs, module)
    app.quit()
    blocked = [library.with_name(f"{library.name}.tmp") for library in installed.values()]
    for library, file in zip(installed.values(), blocked):
        until("the DLL unloaded", lambda: library.write_bytes(b"damaged"))
        library.unlink()
        file.write_bytes(b"")
    with app.held(*blocked, share=0):
        app.start_again()
        for module in installed:
            until("a module that can't be installed", lambda: app.state(module) == "stopped" and app.read(module, "controller.json")["detail"])
    for module in installed:
        assert app.ask_until_answered(RESTART, module) == (1, 0)
        app.wait("running after Restart", app.runs, module)
    passed("modules whose new DLL was in use run once it is free, at the latest after Restart")


def timing_damaged_settings(app):
    """Settings offers to start over, and applying that must be enough."""
    app.quit()
    saved = {module: app.data / module / "settings.json" for module in (TOOL, HYBRID, INJECTED)}
    before = {module: file.read_bytes() for module, file in saved.items()}
    for file in saved.values():
        file.write_bytes(bytes(300))  # What losing power during a save can leave.
    app.start_again()
    for module, file in saved.items():
        until("the reason", lambda: app.state(module) == "stopped" and "saved settings can't be read" in app.read(module, "controller.json")["detail"])
    time.sleep(1.5)  # A process that has nothing to load ends by now.
    for module, file in saved.items():
        assert "saved settings can't be read" in app.read(module, "controller.json")["detail"], app.situation(module)
        assert file.read_bytes() == bytes(300)
        file.write_bytes(before[module])
        assert app.ask(APPLY, module) == 5
        app.wait("running with usable settings", app.runs, module)
    passed("modules with damaged settings say so, and run once usable ones are applied")


def timing_wrong_types(app):
    """Valid JSON that no version of the app has saved. The options are damaged then, and the rest doesn't matter."""
    app.quit()
    preferences = app.data / TOOL / "preferences.json"
    preferences.write_text('{"enabled": true, "logging": 1}')
    (app.data / "host.json").write_text('{"enginePaused": 1}')
    app.start_again()
    until("damaged options", lambda: "can't be read" in app.read(TOOL, "controller.json")["detail"])
    app.wait("running beside it", app.runs, INJECTED)
    assert app.ask(DISABLE, TOOL) == 1 and app.ask(ENABLE, TOOL) == 1
    app.wait("starting over", app.runs, TOOL)
    passed("saved values of the wrong type don't keep the app from starting")


def timing_host_file_at_start(app):
    app.quit()
    with app.held("host.json"):
        app.start_again()
        app.wait("running while host.json is in use", app.runs, INJECTED)
    passed("the app starts while another program has host.json open")


def timing_incomplete_app(app):
    app.quit()
    catalog = pipeline.app_folder(app.data.parent) / "resources/app-catalog.json"
    contents = catalog.read_bytes()
    for damaged in (None, contents[:200]):
        catalog.unlink() if damaged is None else catalog.write_bytes(damaged)
        process = subprocess.Popen([app.data.parent / "Timing Test.exe", "-tray-only"])
        box = until("message box", lambda: windows(process.pid, "#32770"))[0]
        text = until("its text", lambda: message_of(box))
        user32.PostMessageW(box, 0x10, 0, 0)
        assert process.wait(10) == 1 and "app-catalog.json" in text and "json.exception" not in text, text
    catalog.write_bytes(contents)
    app.start_again()
    app.wait("running once it is complete", app.runs, INJECTED)
    passed("an app without its catalog says which file is the problem")


def cpu_time(pid):
    process, times = C.c_void_p(kernel32.OpenProcess(0x1000, False, pid)), [W.FILETIME() for _ in range(4)]
    kernel32.GetProcessTimes(process, *map(C.byref, times))
    kernel32.CloseHandle(process)
    return sum(time.dwHighDateTime << 32 | time.dwLowDateTime for time in times[2:]) / 1e7


def timing_cost_of_waiting(app):
    """Settings looks for the programs of modules that wait for one. Listing them is slow, so it must not depend on the number of modules."""
    app.quit()
    bundle = app.data.parent
    file = pipeline.app_folder(bundle) / "resources/app-catalog.json"
    contents = file.read_bytes()
    catalog = json.loads(contents)
    module = next(module for module in catalog["modules"] if module["id"] == OTHER)
    added = [f"timing-waiting-{index}" for index in range(12)]
    for name in added:
        catalog["modules"].append(module | {"id": name, "name": name, "targets": ["windstrap-nowhere.exe"]})
        shutil.copy(pipeline.app_folder(bundle) / f"modules/{OTHER}.dll", pipeline.app_folder(bundle) / f"modules/{name}.dll")
    pipeline.write_json(file, catalog)
    app.start_again()
    until("modules without a program", lambda: all(app.state(name) == "running" for name in added), 20)
    kernel32.CreateToolhelp32Snapshot.restype = C.c_void_p
    began = time.process_time()
    for _ in range(20):
        kernel32.CloseHandle(kernel32.CreateToolhelp32Snapshot(2, 0))
    listing = (time.process_time() - began) / 20
    user32.PostMessageW(app.host, user32.RegisterWindowMessageW("Windstrap.OpenSettings"), 0, 0)
    window, owner = C.c_void_p(until("Settings", app.settings_window)[0]), W.DWORD()
    user32.GetWindowThreadProcessId(window, C.byref(owner))
    used = {}
    for state, command in (("open", 9), ("minimized", 6)):
        user32.ShowWindow(window, command)
        time.sleep(3)
        before = cpu_time(owner.value)
        time.sleep(6)
        used[state] = (cpu_time(owner.value) - before) / 15  # For each of the 15 times that it looks.
    costs = f"Listing the programs takes {listing * 1000:.0f} ms. Each look took " + ", ".join(f"{cost * 1000:.0f} ms {state}" for state, cost in used.items())
    assert used["open"] < 4 * listing + 0.015 and used["minimized"] < listing / 2 + 0.015, costs
    app.close_settings()
    app.quit()
    file.write_bytes(contents)
    app.start_again()
    app.wait("running without the added modules", app.runs, INJECTED)
    passed("Settings lists the running programs once for all modules, and not while it is minimized. " + costs)


def timing_open_while_closing(app):
    open_page = user32.RegisterWindowMessageW("Windstrap.OpenSettings")
    user32.PostMessageW(app.host, open_page, 0, 0)
    for attempt in range(6):
        window = until("Settings", app.settings_window)[0]
        time.sleep(1)
        user32.PostMessageW(window, 0x10, 0, 0)
        user32.PostMessageW(app.host, open_page, 0, 0)
        until(f"Settings again at try {attempt + 1}", lambda: any(new != window for new in app.settings_window()))
    app.close_settings()
    passed("Settings opens again if it is asked for while it closes")


def timing_hanging_settings(app):
    """A program that hooks into Settings can keep its process from ending."""
    open_page = user32.RegisterWindowMessageW("Windstrap.OpenSettings")
    user32.PostMessageW(app.host, open_page, 0, 0)
    window, owner = until("Settings", app.settings_window)[0], W.DWORD()
    user32.GetWindowThreadProcessId(C.c_void_p(window), C.byref(owner))
    process = C.c_void_p(kernel32.OpenProcess(0x800, False, owner.value))
    assert not C.WinDLL("ntdll").NtSuspendProcess(process)
    kernel32.CloseHandle(process)
    assert app.ask(SETTINGS_CLOSED) == 1  # What Settings says right before it ends
    user32.PostMessageW(app.host, open_page, 0, 0)
    until("Settings again", lambda: any(new != window for new in app.settings_window()), 15)
    app.close_settings()
    passed("Settings opens again after its last process hung while it closed")


def timing_half_ended(app):
    """If the own process of a hybrid mod ends by itself, its other half goes too, until the user starts it again."""
    def end():
        app.wait("running", app.runs, HYBRID)
        os.kill(app.pid(HYBRID), 15)
        app.wait("out of the other program", ended, HYBRID)

    def ended(module):
        return app.situation(module) == {"saved": True, "reported": "stopped", "detail": "The module exited (15)", "told": False, "inside": False, "own": False}

    end()
    assert app.apply(TOOL, Answer=3) == 5 and app.apply(HYBRID, Answer=3) == 5
    time.sleep(1)
    assert ended(HYBRID), app.situation(HYBRID)
    assert app.ask(RESTART, HYBRID) == 1
    end()
    assert app.ask(DISABLE, HYBRID) == 1
    app.wait("off", app.rests, HYBRID)
    assert app.ask(ENABLE, HYBRID) == 1
    end()
    app.pause()
    until("paused", lambda: app.state(INJECTED) == "stopped")
    assert app.ask(RESUME) == 1
    app.wait("running after resuming", app.runs, HYBRID)

    assert app.apply(HYBRID, Label="line\nbreak") == 4
    os.kill(app.pid(HYBRID), 15)
    app.wait("out of the other program despite unusable settings", ended, HYBRID)
    app.apply(HYBRID, Label="")
    assert app.ask(RESTART, HYBRID) == 1
    app.wait("running with usable settings", app.runs, HYBRID)
    passed("a hybrid mod whose own process ended leaves other programs until it is started again")


def timing_long_path(app):
    app.quit()
    bundle, target = app.data.parent, app.target
    # Too long for the DLL of a module, but not for the files that the app itself needs
    distant = bundle.with_name("app".ljust(209 - len(str(bundle.parent)), "-"))
    until("the DLLs unloaded", lambda: bundle.rename(distant))
    app.__init__(distant, target)
    until("the reason", lambda: "path of the app's folder is too long" in app.read(INJECTED, "controller.json")["detail"])

    def refused_settings(what):
        user32.PostMessageW(app.host, user32.RegisterWindowMessageW("Windstrap.OpenSettings"), 0, 0)
        box = until(f"the reason why Settings doesn't open {what}", lambda: windows(app.process.pid, "#32770"))[0]
        text = until("its text", lambda: message_of(box))
        user32.PostMessageW(box, 0x10, 0, 0)
        assert "path of the app's folder is too long" in text, text
        until("the message closed", lambda: not windows(app.process.pid, "#32770"))
    for _ in range(2):
        refused_settings("because of its libraries")
    app.quit()
    catalog = pipeline.app_folder(distant) / "resources/app-catalog.json"
    contents = catalog.read_bytes()
    pipeline.write_json(catalog, json.loads(contents) | {"name": "Timing Test".ljust(60, "-")})
    app.start_again()
    refused_settings("because of the app's name")
    app.quit()
    catalog.write_bytes(contents)
    until("the app at its place", lambda: distant.rename(bundle))
    app.__init__(bundle, target)
    for module in (INJECTED, TOOL, HYBRID):
        app.wait("running in a folder with a shorter path", app.runs, module)
    passed("an app in a folder with a long path says so, and works once it is moved")


class Taskbar:
    """Stands in for Explorer's taskbar, which isn't on this desktop, and refuses icons when it is told to."""
    accepts, added = True, 0

    def __init__(self):
        assert not user32.FindWindowW("Shell_TrayWnd", None), "This would take the place of the real taskbar"
        self.ready = threading.Event()
        threading.Thread(target=self.run, daemon=True).start()
        assert self.ready.wait(5)

    def run(self):
        procedure = C.WINFUNCTYPE(C.c_ssize_t, C.c_void_p, W.UINT, C.c_size_t, C.c_ssize_t)
        user = C.WinDLL("user32")
        user.DefWindowProcW.argtypes, user.DefWindowProcW.restype = [C.c_void_p, W.UINT, C.c_size_t, C.c_ssize_t], C.c_ssize_t
        user.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD] + [C.c_int] * 4 + [C.c_void_p] * 4

        class Kind(C.Structure):
            _fields_ = [("style", W.UINT), ("procedure", procedure), ("extra", C.c_int * 2), ("instance", C.c_void_p), ("icon", C.c_void_p),
                        ("cursor", C.c_void_p), ("brush", C.c_void_p), ("menu", W.LPCWSTR), ("name", W.LPCWSTR)]

        def answer(window, message, w, l):
            if message != 0x4A:
                return user.DefWindowProcW(window, message, w, l)
            data = C.cast(l, C.POINTER(CopyData)).contents
            contents = C.cast(C.c_void_p.from_address(l + CopyData.data.offset), C.POINTER(W.DWORD))
            if data.action == 1 and contents[1] == 0 and self.accepts:  # NIM_ADD
                self.added += 1
            return self.accepts
        self.answer = procedure(answer)
        assert user.RegisterClassW(C.byref(Kind(procedure=self.answer, name="Shell_TrayWnd")))
        user.CreateWindowExW(0, "Shell_TrayWnd", None, 0x80000000, 0, 0, 0, 0, None, None, None, None)
        self.ready.set()
        message = W.MSG()
        while user.GetMessageW(C.byref(message), None, 0, 0) > 0:
            user.DispatchMessageW(C.byref(message))


def timing_refused_icon(app):
    """The taskbar may not take icons yet right after signing in, or after Explorer has restarted."""
    app.quit()
    file = pipeline.app_folder(app.data.parent) / "resources/app-catalog.json"
    contents = file.read_bytes()
    catalog = json.loads(contents)
    catalog["tray"]["icon"] = "always"
    pipeline.write_json(file, catalog)
    taskbar = Taskbar()

    def close_settings(what):
        app.close_settings()
        time.sleep(0.5)
        assert app.process.poll() is None, f"Closing Settings quit the app {what}"
    taskbar.accepts = False
    app.start_again()  # As Windows does.
    user32.PostMessageW(app.host, user32.RegisterWindowMessageW("Windstrap.OpenSettings"), 0, 0)
    until("Settings", app.settings_window)
    close_settings("before it had an icon")
    taskbar.accepts = True
    until("the icon at a later try", lambda: taskbar.added)
    app.quit()

    App.__init__(app, app.data.parent, "Timing Test")
    until("the icon at the start", lambda: taskbar.added == 2)
    taskbar.accepts = False
    user32.PostMessageW(app.host, user32.RegisterWindowMessageW("TaskbarCreated"), 0, 0)
    time.sleep(1)
    taskbar.accepts = True
    until("the icon after Explorer restarted", lambda: taskbar.added == 3)
    assert not app.settings_window() and app.process.poll() is None
    app.quit()
    file.write_bytes(contents)
    app.start_again()
    app.wait("running without an icon", app.runs, INJECTED)
    passed("the app tries again when the taskbar refuses its icon, and runs meanwhile")


def timing_group(app):
    with app.held(f"engine/Mods/{INJECTED}.ini"):
        user32.PostMessageW(app.host, 0x8000 + 8, 0, 0x205)
        popup = until("tray menu", lambda: windows(app.process.pid, "#32768"))[0]
        for key in (DOWN, ENTER):
            user32.PostMessageW(popup, 0x100, key, 0)
        box = until("message box", lambda: windows(app.process.pid, "#32770"))[0]
        user32.PostMessageW(box, 0x10, 0, 0)
    for module in (OTHER, INJECTED):
        app.wait("off", app.rests, module)
        assert app.ask(ENABLE, module) == 1
        app.wait("on again", app.runs, module)
    passed("a module that can't be turned off from the tray menu doesn't keep the rest of its group on")


TIMING = {name.removeprefix("timing_"): check for name, check in list(globals().items()) if name.startswith("timing_")}
TIMING_LIMIT = 300


def tell_what_hangs(app):
    """Shortly before the timing checks are ended: what they wait for, and what the app is doing. What could hang as well comes last."""
    print("\nThe timing checks take too long. What they are doing:", flush=True)
    faulthandler.dump_traceback(file=sys.stdout, all_threads=True)
    if app.process.poll() is not None:
        return print(f"The app has ended with {app.process.returncode}", flush=True)
    dump = app.data.parent.with_name("app.dmp")  # With the stack of each thread
    with dump.open("wb") as file:
        saved = C.WinDLL("dbghelp").MiniDumpWriteDump(C.c_void_p(int(app.process._handle)), app.process.pid, C.c_void_p(msvcrt.get_osfhandle(file.fileno())), 0, None, None, None)
    print(f"{'Saved' if saved else 'Could not save'} {dump}. The app's windows:", flush=True)
    name = C.create_unicode_buffer(256)
    for window in windows(app.process.pid):
        user32.GetClassNameW(C.c_void_p(window), name, 256)
        print(f"  {window:#x} {name.value}, visible: {bool(user32.IsWindowVisible(C.c_void_p(window)))}, enabled: {bool(user32.IsWindowEnabled(C.c_void_p(window)))}", flush=True)
    for module in (HYBRID, TOOL, INJECTED, OTHER):
        try:
            print(f"  {module}: {app.situation(module)}", flush=True)
        except (OSError, ValueError, KeyError) as error:
            print(f"  {module}: {error!r}", flush=True)
    result = C.c_size_t()
    answers = user32.SendMessageTimeoutW(C.c_void_p(app.host), 0, 0, 0, 0, 3000, C.byref(result))
    print(f"The app {'answers' if answers else 'does not answer'} a message", flush=True)
    for box in windows(app.process.pid, "#32770"):
        print(f"  {box:#x} says: {message_of(box)}", flush=True)


def verify_timing(kit, artifacts, names):
    """Requests that overlap, or that come while something else goes wrong."""
    began = time.monotonic()
    fixture = (ROOT / "tests/fixtures/timing-hybrid.wh.cpp").read_text(encoding="utf-8")
    sources = []
    for module, unwanted in ((HYBRID, None), (TOOL, "windstrap-timing-target.exe"), (INJECTED, "windhawk-mod.exe"), (OTHER, "windhawk-mod.exe")):
        text = "\n".join(line for line in fixture.split("\n") if not (unwanted and line.startswith("// @include") and line.endswith(unwanted)))
        sources.append(artifacts / f"{module}.wh.cpp")
        sources[-1].write_text(text.replace(HYBRID, module), encoding="utf-8")
    bundle = pipeline.build(kit, artifacts, {
        "version": 1, "appId": str(uuid.uuid4()), "name": "Timing Test", "output": str(artifacts / "app"),
        "modules": [{"source": str(source)} for source in sources],
        "groups": [{"id": "group:pair", "name": "Pair", "description": "", "modules": [INJECTED, OTHER]}],
        "tray": {"icon": "never", "leftClick": "settings", "rightClick": "menu", "items": [{"action": "toggle", "module": "group:pair"}]}})
    os.environ["WINDSTRAP_TIMING_OUTPUT"] = str(artifacts / "timing.txt")
    executable = artifacts / "windstrap-timing-target.exe"
    shutil.copy(pathlib.Path(os.environ["SystemRoot"]) / "System32/cmd.exe", executable)
    target = subprocess.Popen([executable, "/k"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    app = TimingApp(bundle, target)
    witness = threading.Timer(TIMING_LIMIT - 15 - (time.monotonic() - began), tell_what_hangs, (app,))
    witness.daemon = True
    witness.start()
    try:
        for module in (HYBRID, TOOL, INJECTED, OTHER):
            app.wait("first start", app.runs, module)
        for name in names or TIMING:
            TIMING[name](app)
        app.quit()
    finally:
        witness.cancel()
        if app.process.poll() is None:
            app.process.kill()
        target.kill()


def verify_timing_unseen(kit, artifacts, names=()):
    command = [sys.executable, "-X", "utf8", __file__, kit, "--on-this-desktop", artifacts, "--timing", *names]
    code, output = run_unseen(command, artifacts / "timing.log", TIMING_LIMIT)
    print(output, end="", flush=True)
    assert code == 0, "The timing checks failed"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kit", nargs="?", type=pathlib.Path, default=ROOT / "dist" / "Windstrap")
    parser.add_argument("--timing", nargs="*", choices=TIMING, metavar="CHECK", help=f"run only the timing checks, or only some: {', '.join(TIMING)}")
    parser.add_argument("--on-this-desktop", type=pathlib.Path, help=argparse.SUPPRESS)  # How the test starts itself.
    options = parser.parse_args()
    kit = options.kit.resolve()
    if options.on_this_desktop:
        return verify_timing(kit, options.on_this_desktop, options.timing)
    artifacts = pathlib.Path(tempfile.mkdtemp(prefix="windstrap-runtime-")).resolve()
    print(f"Test output: {artifacts}")
    (artifacts / "timing").mkdir()
    if options.timing is not None:
        return verify_timing_unseen(kit, artifacts / "timing", options.timing)
    fixtures = ROOT / "tests" / "fixtures"
    project = {
        "version": 1, "appId": str(uuid.uuid4()), "name": "Runtime Test", "output": str(artifacts / "app"), "exportWindhawk": True,
        "modules": [{"source": str(fixtures / f"{name}.wh.cpp")} for name in ("tray-menu", "injected-probe", "header-lifecycle", "legacy-tool", "hybrid-probe")],
        "groups": [{"id": "group:probes", "name": "Combined probes", "description": "Two modules shown as one.",
                    "modules": ["tray-menu", "injected-probe"]}],
        "tray": {"leftClick": "settings", "rightClick": "menu", "icon": "fallback", "menus": {"tray-menu": [{"action": "settings", "label": "App settings"}]},
                 "items": [{"action": "settings"}, {"action": "toggle", "module": "group:probes"}, {"action": "quit"}]},
    }
    two_apps = concurrent.futures.ThreadPoolExecutor().submit(verify_two_apps, kit, artifacts)
    symbols = concurrent.futures.ThreadPoolExecutor().submit(verify_symbols, kit, artifacts)
    upgrade = concurrent.futures.ThreadPoolExecutor().submit(verify_upgrade, kit, artifacts)
    icons = concurrent.futures.ThreadPoolExecutor().submit(verify_icon_records, kit, artifacts)
    bundle = pipeline.build(kit, artifacts, project)
    catalog = json.loads((pipeline.app_folder(bundle) / "resources/app-catalog.json").read_text(encoding="utf-8"))
    kinds = {module["id"]: (module["ownProcess"], bool(module["targets"])) for module in catalog["modules"]}
    assert kinds == {"tray-menu": (True, False), "injected-probe": (False, True), "header-lifecycle": (True, False),
                     "legacy-tool": (True, False), "hybrid-probe": (True, True)}, kinds
    for module in kinds:
        (bundle / "data" / module).mkdir(parents=True)
        pipeline.write_json(bundle / "data" / module / "preferences.json", {"logging": "mod"})
    # What a tool mod stored under an earlier build of the app.
    writable = bundle / "data/engine/ModsWritable"
    (writable / "mod-storage/legacy-tool").mkdir(parents=True)
    (writable / "legacy-tool.ini").write_text('[LocalStorage]\ncount=7\ntext=" kept "\nbytes=01ABFF\n', encoding="utf-16")
    (writable / "mod-storage/legacy-tool/note.txt").write_text("kept")

    output = artifacts / "probe.txt"
    executable = artifacts / "windstrap-probe-target.exe"
    shutil.copy(pathlib.Path(os.environ["SystemRoot"]) / "System32/cmd.exe", executable)
    target = subprocess.Popen([executable, "/k"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              env=os.environ | {"WINDSTRAP_PROBE_OUTPUT": str(output), "WINDSTRAP_HYBRID_OUTPUT": str(artifacts / "hybrid.txt")},
                              creationflags=subprocess.CREATE_NO_WINDOW)
    app = None
    try:
        time.sleep(1)
        assert not output.exists(), "Quit the other running app that contains this test's mods"
        app = App(bundle, "Runtime Test")
        pipeline.build(kit, artifacts, project, "The app is running")
        verify_tool_mods(app)
        verify_hybrid(app, artifacts / "hybrid.txt")
        verify_engine(app, target, output, bundle)
        verify_tray(app)
        verify_new_program(app)
        verify_log(app)
        assert app.ask(QUIT) == 1
        assert app.process.wait(15) == 0
        until("unloaded after quitting", lambda: not loaded(target.pid, bundle))
        for module, event in (("legacy-tool", "legacy uninitialized"), ("header-lifecycle", "fixture uninitialized"), ("hybrid-probe", "own process ended")):
            assert app.log(module).rstrip().endswith(event), f"{module} was not unloaded: {app.log(module)[-300:]}"
        assert not any("did not stop" in app.log(module) for module in kinds)
        passed("quitting unloaded everything from the target and ended the tool mods")

        catalog["tray"] |= {"icon": "never", "menus": {"tray-menu": [
            {"action": "toggle", "module": "header-lifecycle", "at": "top"}, {"action": "settings"}, {"action": "separator"},
            {"action": "restart", "module": "tray-menu", "label": "Start R&D again"}, {"action": "quit"}]}}
        for module in catalog["modules"]:
            if module["id"] in ("injected-probe", "hybrid-probe"):
                module["metadata"]["exclude"] = ["windhawk.exe", "Windhawk-Mod.exe", "windhawk-ui.exe", "other.exe"]
        pipeline.write_json(pipeline.app_folder(bundle) / "resources/app-catalog.json", catalog)
        # Off at launch, and the only module that names this program.
        pipeline.write_json(bundle / "data" / "header-lifecycle" / "preferences.json",
                            {"enabled": False, "logging": "mod", "include": ["windstrap-other.exe"]})
        installed = next((bundle / "data/engine/Mods/64").glob("legacy-tool_*.dll"))
        installed.write_bytes(b"damaged")
        # Another version of a DLL that the mod brings, which a program still has loaded. It can't be replaced then.
        brought = next(module for module in catalog["modules"] if module["id"] == "legacy-tool")["dependencies"][0]
        library = installed.with_name(brought)
        original = library.read_bytes()
        library.write_bytes(original + b"other")
        kernel32.LoadLibraryExW.restype = C.c_void_p
        in_use = C.c_void_p(kernel32.LoadLibraryExW(str(library), None, 1))  # Without what it needs itself
        assert in_use, C.WinError(C.get_last_error())
        app = App(bundle, "Runtime Test")
        until("the module with its own version", lambda: app.state("legacy-tool") == "running" and library.read_bytes() == original)
        kernel32.FreeLibrary(in_use)
        until("second start", lambda: output.read_text(encoding="utf-8").splitlines()[-1].startswith("loaded"))
        until("module icon", lambda: "icon 1: 1" in app.log("tray-menu") and not app.has_icon())
        running = {"tray-menu", "injected-probe", "legacy-tool", "hybrid-probe"}
        until("status", lambda: app.reported() == running)
        own = {"windhawk.exe", "Windhawk-Mod.exe", "windhawk-ui.exe", "other.exe", str(bundle / "Runtime Test.exe"), str(pipeline.app_folder(bundle) / "ui/Runtime Test.exe")}
        for module, programs in (("injected-probe", own | {str(bundle / "app/runtime/ModHost.exe")}), ("hybrid-probe", own)):
            ini = (bundle / "data/engine/Mods" / f"{module}.ini").read_text(encoding="utf-16")
            excluded = next(line for line in ini.splitlines() if line.startswith("Exclude=")).removeprefix("Exclude=")
            assert set(excluded.split("|")) == programs, excluded
        passed("mods that exclude Windhawk's programs exclude the app's, except a tool mod's own process")
        added = ["Say &hello", "", "Mod settings\tF2", "", "Runtime Test settings", "", "Start R&&D again", "Quit Runtime Test"]
        labels = click(app, [DOWN, ENTER])
        assert labels == ["Enable Header Lifecycle Test", "", *added], labels
        until("status after turning on another module", lambda: app.reported() == running | {"header-lifecycle"})
        passed("the status of every module after turning on one that was off at launch, and a repaired DLL")
        worker = app.pid("tray-menu")
        labels = click(app, [UP, UP, ENTER])
        assert labels == ["Disable Header Lifecycle Test", "", *added], labels
        until("restarted from its own menu", lambda: app.pid("tray-menu") not in (0, worker) and app.state("tray-menu") == "running")
        passed("items for the app in the module's menu, above and below its own")
        assert subprocess.run([bundle / "Runtime Test.exe", "-tray-only"], timeout=10).returncode == 0
        time.sleep(1)
        assert not app.settings_window(), "Settings opened when the user signed in"
        passed("starting with Windows leaves a running app alone")
        app.process.kill()
        until("unloaded after a crash", lambda: not loaded(target.pid, bundle))
        assert output.read_text(encoding="utf-8").splitlines()[-1].startswith("unloaded") and target.poll() is None
        passed("killing the app unloaded everything from the target")

        # The user chooses whether starting with Windows opens Settings.
        app = App(bundle, "Runtime Test", "-tray-only")
        until("started with Windows", lambda: app.reported() >= {"injected-probe"})
        time.sleep(1)
        assert not app.settings_window(), "Settings must stay closed by default"
        assert app.ask(QUIT) == 1 and app.process.wait(15) == 0
        layout = bundle / "data" / "window.json"
        pipeline.write_json(layout, json.loads(layout.read_text(encoding="utf-8")) | {"startInTray": False})
        app = App(bundle, "Runtime Test", "-tray-only")
        until("Settings when starting with Windows", app.settings_window)
        app.close_settings()
        assert app.process.poll() is None and json.loads(layout.read_text(encoding="utf-8"))["startInTray"] is False
        user32.PostMessageW(app.host, user32.RegisterWindowMessageW("Windstrap.OpenSettings"), 0, 0)
        until("Settings again", app.settings_window)
        assert app.ask(QUIT) == 1 and app.process.wait(15) == 0, "Settings without unsaved changes must not hold up quitting"
        assert not list(library.parent.glob(f"{brought}.*")), "The DLL that was moved aside must go once it is free"
        passed("starting with Windows opens Settings only if the user wants that")

        # Without any icon, starting the app opens Settings, and closing Settings leaves the app running.
        pipeline.write_json(bundle / "data" / "tray-menu" / "preferences.json", {"enabled": False, "logging": "mod"})
        app = App(bundle, "Runtime Test")
        until("Settings at launch", app.settings_window)
        app.close_settings()
        time.sleep(1)
        assert app.process.poll() is None and not app.has_icon()
        app.ask(ENABLE, "tray-menu")
        shown = app.log("tray-menu").count("icon 1: 1")
        until("the module's icon", lambda: app.log("tray-menu").count("icon 1: 1") > shown or windows(app.pid("tray-menu"), "WindstrapTrayMenuTest"))
        time.sleep(0.5)
        assert not app.settings_window() and not app.has_icon()
        click(app, [UP, ENTER])
        assert app.process.wait(15) == 0
        passed("an app without its own icon stays usable, and quits from the module's menu")
        pipeline.build(kit, artifacts, project)
        passed("rebundled over the used app")
        verify_damaged_preferences(bundle)
    finally:
        if app and app.process.poll() is None:
            app.process.kill()
        target.kill()
    verify_32_bit(artifacts, bundle)
    two_apps.result()
    symbols.result()
    upgrade.result()
    icons.result()
    verify_timing_unseen(kit, artifacts / "timing")  # Not at the same time, because only one program can read the debug output.
    print("All runtime checks passed")


if __name__ == "__main__":
    main()