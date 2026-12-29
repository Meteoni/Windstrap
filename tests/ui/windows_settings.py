"""Changes the light or dark theme and the text size of Windows for a scenario, and puts back what the user had.

They belong to whoever uses this PC, so putting them back can't be left to the test, which may fail, hang, or be ended.
This file therefore also runs as a program of its own, the guard: it notes the settings before the test may change them,
waits until the test says that it is done or no longer runs, and then restores them. If even the guard is ended, its note
stays in build\\windows-settings.json, and the next run starts with restoring that.
"""

import contextlib
import ctypes as C
import json
import pathlib
import subprocess
import sys
import time
import winreg

RECORD = pathlib.Path(__file__).resolve().parents[2] / "build" / "windows-settings.json"
LOG = RECORD.with_suffix(".log")
THEME, ACCESS = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", r"Software\Microsoft\Accessibility"
PLACES = {"apps_light": (THEME, "AppsUseLightTheme"), "taskbar_light": (THEME, "SystemUsesLightTheme"), "text_size": (ACCESS, "TextScaleFactor")}
EVERYONE = 0xFFFF

user32 = C.WinDLL("user32")
user32.SendMessageTimeoutW.argtypes = [C.c_void_p, C.c_uint, C.c_size_t, C.c_wchar_p, C.c_uint, C.c_uint, C.c_void_p]


def read():
    """The settings as they are now. None is one that doesn't exist, which is how Windows keeps a text size of 100%."""
    found = {}
    for name, (key, value) in PLACES.items():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as opened:
                found[name] = winreg.QueryValueEx(opened, value)[0]
        except FileNotFoundError:
            found[name] = None
    return found


def write(values):
    """Write the settings that differ, and return their names."""
    now = read()
    changed = [name for name in values if values[name] != now[name]]
    for name in changed:
        key, value = PLACES[name]
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as opened:
            if values[name] is None:
                winreg.DeleteValue(opened, value)
            else:
                winreg.SetValueEx(opened, value, 0, winreg.REG_DWORD, int(values[name]))
    return changed


def announce(window):
    """Tell a window, or everyone, that the colors of Windows changed."""
    user32.SendMessageTimeoutW(window, 0x1A, 0, "ImmersiveColorSet", 2, 100 if window == EVERYONE else 1000, None)  # The limit is for each window.


class WindowsSettings:
    """The settings, guarded from now on until restore()."""

    def __init__(self):
        flags = subprocess.CREATE_BREAKAWAY_FROM_JOB | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS  # It must outlive the test.
        self.guard = subprocess.Popen([sys._base_executable, __file__], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, creationflags=flags)
        assert self.guard.stdout.readline() == "ready\n", "The settings of Windows aren't guarded, so they weren't changed"

    def change(self, **values):
        assert RECORD.exists(), "The settings of Windows aren't guarded any more"
        write(values)

    def restore(self):
        self.guard.stdin.close()
        assert self.guard.stdout.readline() == "restored\n", f"The settings of Windows weren't restored. See {RECORD}"


def recover():
    """Restore what an earlier run left behind if its guard was ended too."""
    if RECORD.exists():
        WindowsSettings().restore()


def guard():
    def log(what):
        with LOG.open("a", encoding="utf-8") as file:
            file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {what} {read()}\n")
    if RECORD.exists():
        before = json.loads(RECORD.read_text(encoding="utf-8"))
        log(f"an earlier run left {before}, and now there is")
    else:
        before = read()
        new = RECORD.with_suffix(".tmp")
        new.write_text(json.dumps(before), encoding="utf-8")
        new.replace(RECORD)
        log("guarding")
    print("ready", flush=True)
    sys.stdin.read()  # Ends when the test closes its side, or when the test ends in any way.
    log("the test is done and left")
    for _ in range(5):
        if write(before):
            announce(EVERYONE)  # Programs that started meanwhile have the wrong colors.
        if read() == before:
            RECORD.unlink()
            log("restored")
            with contextlib.suppress(OSError):  # Nobody listens if the test was ended.
                print("restored", flush=True)
            return
        time.sleep(0.5)
    log("COULD NOT RESTORE")


if __name__ == "__main__":
    if sys.argv[1:] == ["guard"]:
        guard()
    else:  # The guard's parent ends at once, so that ending the test with everything it started doesn't find the guard.
        subprocess.Popen([sys.executable, __file__, "guard"], stdin=sys.stdin, stdout=sys.stdout, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS)
