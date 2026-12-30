"""The apps that the scenarios of verify-ui.py use. Each is bundled once per run, when a chosen scenario names it."""

import ctypes

from .driver import ROOT

FIXTURES = ROOT / "tests" / "fixtures"
TARGET = "windstrap-ui-target.exe"  # A program that only the test starts.
SYMBOL_TARGET = "windstrap-symbol-target.exe"
MENU = {"leftClick": "settings", "rightClick": "menu", "items": [{"action": "settings"}, {"action": "quit"}]}


def mod(folder, id, name, settings="", include="windhawk-mod.exe", body=None, more=""):
    """Write a mod that does nothing without a body, and return its source file. Tool mods include windhawk-mod.exe, others the program they enter."""
    tool = include == "windhawk-mod.exe"
    block = f"// ==WindhawkModSettings==\n/*\n{settings.strip()}\n*/\n// ==/WindhawkModSettings==\n" if settings else ""
    body = body or ("""#include <windhawk_tool_mod.h>
void WhTool_ModEntryPoint() {
    MSG message;
    while (GetMessageW(&message, nullptr, 0, 0) > 0) DispatchMessageW(&message);
}
""" if tool else "BOOL Wh_ModInit() { return TRUE; }\nvoid Wh_ModSettingsChanged() {}\n")
    source = folder / f"{id}.wh.cpp"
    source.write_text(f"""// ==WindhawkMod==
// @id              {id}
// @name            {name}
// @description     For verify-ui.py.
// @version         1.0
{include and f'// @include         {include}'}
// @architecture    x86-64
{more}// ==/WindhawkMod==
{block}{body}""", encoding="utf-8")
    return source


# Every kind of setting.
EDITORS = r"""
- Color: red
  $name: Color
- Size: 12
  $name: Size
- Ratio: "0.5"
  $name: Ratio
  #! $float: true
- Slide: 5
  $name: Slide
  #! $min: 0
  #! $max: 100
  #! $format: slider
- On: true
  $name: On
- Extra: more
  $name: Extra
  $description: Only while On is on.
  #! $showIf: {On: true}
- Mode: calm
  $name: Mode
  $options:
    - calm: Calm mode
    - fast: Fast mode
- Key: ctrl+alt+75
  $name: Key
  #! $format: hotkey
- Rgb: "#4090E0"
  $name: Rgb
  #! $format: colorRgb
- Argb: "#FF4090E0"
  $name: Argb
  #! $format: colorArgb
- File: ""
  $name: File
  #! $format: filePath
- Folder: 'C:\Windows'
  $name: Folder
  #! $format: folderPath
- Face: Arial
  $name: Face
  #! $format: fontFamily
- Many: ['#112233', '#445566']
  $name: Many
  #! $format: colorRgb
- Words: [one, two, three]
  $name: Words
- Numbers: [1, 2, 3]
  $name: Numbers
- Fonts: [Arial, Consolas]
  $name: Fonts
  #! $format: fontFamily
"""


def groups(*names):
    return "".join(f"- {name}:\n  - Text{name}: first\n    $name: Text {name}\n  - Switch{name}: false\n    $name: Switch {name}\n  $name: Group {name}\n" for name in names)


def editors(folder):
    """One module with every kind of setting. An app with one module has no Home page and no sidebar."""
    return {"name": "Editors", "modules": [{"source": str(mod(folder, "editors", "Editors Mod", EDITORS))}], "tray": MENU}


def several(folder):
    """Home with four entries: a module without settings, one with a page per group, one inside another program, and two that are combined."""
    sources = [mod(folder, "plain", "Plain"), mod(folder, "paged", "Paged", groups("A", "B", "C")), mod(folder, "inside", "Inside", "- Text: here\n  $name: Text", TARGET),
               mod(folder, "first", "First", groups("D")), mod(folder, "second", "Second", "- Word: two\n  $name: Word\n- Key: ctrl+alt+75\n  $name: Key\n  #! $format: hotkey")]
    return {"name": "Several", "modules": [{"source": str(source)} | ({"settingsLayout": "pages"} if source.name.startswith("paged") else {}) for source in sources],
            "groups": [{"id": "group:pair", "name": "Pair", "description": "Two modules as one.", "modules": ["first", "second"]}],
            "tray": MENU | {"items": [{"action": "settings"}, {"action": "toggle", "module": "plain"}, {"action": "restart", "module": "plain"},
                                      {"action": "separator"}, {"action": "quit"}]}}


def language():
    """The language of Windows without its region, such as "en"."""
    name = ctypes.create_unicode_buffer(85)
    ctypes.windll.kernel32.GetUserDefaultLocaleName(name, 85)
    return name.value.split("-")[0]


# Groups in groups, a list of groups, settings that depend on others, a drop-down that the mod fills, and names in other languages.
NESTED = r"""
- Kind: plain
  $name: Kind
  $options:
    - plain: Plain kind
    - rich: Rich kind
- Pick: ""
  $name: Pick
  #! $dynamicSelect: true
- General:
  - Enabled: true
    $name: Enabled
  - Detail: fine
    $name: Detail
    #! $showIf: {Enabled: true}
  - Inner:
    - Depth: 4
      $name: Depth
    $name: Inner
  $name: General
- Rich:
  - Color: gold
    $name: Rich color
    #! $showIf: {Kind: rich}
  $name: Rich only
- Rows:
  - - Title: first
      $name: Row title
    - More: false
      $name: Row switch
    - Extra: x
      $name: Extra
      #! $hideIf: {More: false}
  - - Title: second
    - More: true
    - Extra: y
  $name: Rows
- Greeting: hi
  $name: Untranslated greeting
  $name:LANGUAGE: Greeting in the language of Windows
  $options:
    - hi: Untranslated hi
    - bye: Untranslated bye
  $options:LANGUAGE:
    - hi: Hi in the language of Windows
    - bye: Bye in the language of Windows
- Other: text
  $name: Name in the default language
  $name:OTHER: Name in another language
"""

ARRANGED = "".join(f"- {name}: {name.lower()}\n  $name: {name} setting\n" for name in ("One", "Two", "Three", "Four"))
MANY = "ABCDEFGHIJK"


def forms(folder):
    """Every way to lay out settings. Many has more than 20 settings in groups, Few has fewer, and Flat has the ones of Many on one page."""
    needle = "- Needle: here\n  $name: Needle\n  $description: Hides in a haystack.\n"
    nested = NESTED.replace("LANGUAGE", language()).replace("OTHER", "fr" if language() == "de" else "de")
    sections = [{"title": "Second things", "cards": [{"fields": ["Three"]}, {"title": "Closed card", "fields": ["Two"]}]},
                {"title": "First things", "cards": [{"title": "Open card", "collapsed": False, "fields": ["One"]}]}]
    module = lambda id, name, settings, **values: {"source": str(mod(folder, id, name, settings))} | values
    return {"name": "Forms", "modules": [
        module("nested", "Nested", nested, settingsLayout="single"),
        module("arranged", "Arranged", ARRANGED, presentation={"sections": sections, "fields": {"One": {"name": "Renamed", "description": "By the author."}}}),
        module("many", "Many", needle + groups(*MANY)),
        module("flat", "Flat", groups(*MANY), settingsLayout="single"),
        module("few", "Few", groups("A", "B", "C")),
        module("left", "Left", groups("L", "M")),
        module("right", "Right", "".join(f"- Loose{index}: text\n  $name: Loose {index}\n" for index in range(1, 5)))],
        "groups": [{"id": "group:both", "name": "Both", "modules": ["left", "right"], "settingsLayout": "pages"}], "tray": MENU}


# Logs and stores what happens to it. The stored values show it while nothing is logged, and are written after the log.
TALKING = r"""
static void Tell(PCWSTR event, PCWSTR count) {
    PCWSTR word = Wh_GetStringSetting(L"Word");
    Wh_Log(L"%s %s", event, word);
    Wh_SetStringValue(L"Word", word);
    Wh_FreeStringSetting(word);
    Wh_SetIntValue(count, Wh_GetIntValue(count, 0) + 1);
}
BOOL PREFIX_ModInit() { Tell(L"started", L"Starts"); return TRUE; }
void PREFIX_ModSettingsChanged() { Tell(L"changed", L"Changes"); }
void PREFIX_ModUninit() { Tell(L"ended", L"Ends"); }
"""


def talk(folder):
    """Modules that log: one in its own process, one inside another program, and three that are combined, of which two are inside that program."""
    def talking(id, name, include="windhawk-mod.exe"):
        tool = include == "windhawk-mod.exe"
        body = ("#include <windhawk_tool_mod.h>\n" if tool else "") + TALKING.replace("PREFIX", "WhTool" if tool else "Wh")
        return {"source": str(mod(folder, id, name, "- Word: one\n  $name: Word\n- Size: 7\n  $name: Size", include, body, f"// @author          Author of {name}\n"))}
    return {"name": "Talk", "modules": [talking("talker", "Talker"), talking("visitor", "Visitor", TARGET), talking("own", "Own"),
                                        talking("guest", "Guest", TARGET), talking("other", "Other", TARGET)],
            "groups": [{"id": "group:trio", "name": "Trio", "modules": ["own", "guest", "other"]}], "tray": MENU}


# Tool mods that end slowly, end by themselves, or refuse to load, depending on their settings.
MOODY = r"""#include <windhawk_tool_mod.h>
BOOL WhTool_ModInit() { return Wh_GetIntSetting(L"Load"); }
void WhTool_ModSettingsChanged() { if (int code = Wh_GetIntSetting(L"Exit")) ExitProcess(code); }
void WhTool_ModUninit() { Sleep(Wh_GetIntSetting(L"Wait")); }
"""


def states(folder):
    """Modules for the states that Home and the tray menu show. Slow and Quitter are combined, and the menu has its own labels."""
    moody = lambda id, name, body=MOODY: {"source": str(mod(folder, id, name, "- Load: 1\n- Exit: 0\n- Wait: 0\n", body=body))}
    picky = "BOOL Wh_ModInit() { return Wh_GetIntSetting(L\"Load\"); }\nvoid Wh_ModSettingsChanged() {}\n"
    inside = lambda id, name, include, load=1: {"source": str(mod(folder, id, name, f"- Load: {load}\n", include, picky))}
    return {"name": "States", "modules": [moody("slow", "Slow"), moody("quitter", "Quitter"), moody("moody", "Moody"), moody("refuser", "Refuser", "BOOL Wh_ModInit() { return FALSE; }\n"),
                                          inside("guest", "Guest", TARGET), inside("stranger", "Stranger", TARGET, 0), inside("aimless", "Aimless", "")],
            "groups": [{"id": "group:crew", "name": "Crew", "modules": ["slow", "quitter"]}],
            "tray": MENU | {"items": [{"action": "settings", "label": "Open R&D"}, {"action": "separator"}, {"action": "toggle", "module": "group:crew", "label": "Q&A"},
                                      {"action": "restart", "module": "group:crew", "label": "Again && again"}, {"action": "toggle", "module": "moody"},
                                      {"action": "restart", "module": "moody"}, {"action": "separator"}, {"action": "quit"}]}}


def icons(folder):
    """Tray Menu Test has a tray icon with a menu of its own. The app adds items to that menu, and shows its own icon only while the module has none."""
    added = [{"action": "toggle", "module": "plain", "at": "top"}, {"action": "restart", "module": "tray-menu"}, {"action": "settings"}, {"action": "quit"}]
    return {"name": "Icons", "modules": [{"source": str(FIXTURES / "tray-menu.wh.cpp")}, {"source": str(mod(folder, "plain", "Plain"))}],
            "tray": MENU | {"icon": "fallback", "menus": {"tray-menu": added}}}


def halves(folder):
    """A module that runs in its own process and inside another program, and one that is only inside."""
    hybrid = folder / "hybrid-probe.wh.cpp"
    hybrid.write_text((FIXTURES / "hybrid-probe.wh.cpp").read_text(encoding="utf-8").replace("windstrap-probe-target.exe", TARGET), encoding="utf-8")
    return {"name": "Halves", "modules": [{"source": str(hybrid)}, {"source": str(mod(folder, "guest", "Guest", include=TARGET))}], "tray": MENU}


def symbols(folder):
    """Two modules that load symbols from the test's own server, each inside a program of its own, and one that needs none."""
    probe = (FIXTURES / "symbol-probe.wh.cpp").read_text(encoding="utf-8")
    other = folder / "symbol-other.wh.cpp"
    other.write_text(probe.replace("symbol-probe", "symbol-other").replace("Symbol Probe", "Symbol Other").replace(SYMBOL_TARGET, TARGET), encoding="utf-8")
    return {"name": "Symbols", "modules": [{"source": str(FIXTURES / "symbol-probe.wh.cpp")}, {"source": str(other)}, {"source": str(mod(folder, "plain", "Plain"))}],
            "tray": MENU}


LONG = "A name that goes on and on until no window is wide enough to show the whole of it in one line, whatever its size"


def sizes(folder):
    """For window sizes: every kind of setting, separate pages, a combined module, and long names.

    It is named like Windstrap itself, which window managers can have a rule for. They change the size of other windows.
    """
    long = f"- Text: {LONG}\n  $name: {LONG}\n  $description: {LONG}\n- Mode: a\n  $name: Mode\n  $options:\n    - a: {LONG}\n    - b: Short\n- Group:\n  - Inner: x\n    $name: Inner\n  $name: Group {LONG}\n"
    rows = "- Rows:\n  - - Title: first\n      $name: Title\n    - Kind: a\n      $name: Kind\n      $options:\n        - a: A\n        - b: B\n  $name: Rows\n"
    sources = [mod(folder, "editors", "Editors Mod", EDITORS + rows), mod(folder, "paged", "Paged", groups("A", "B", "C")), mod(folder, "plain", "Plain"),
               mod(folder, "long", LONG, long), mod(folder, "first", "First", groups("D")), mod(folder, "second", "Second", groups("E"))]
    return {"name": "Windstrap", "modules": [{"source": str(source)} | ({"settingsLayout": "pages"} if source.name.startswith(("paged", "long")) else {}) for source in sources],
            "groups": [{"id": "group:pair", "name": "Pair", "description": LONG, "modules": ["first", "second"]}], "tray": MENU}


def walk(folder):
    """For the random walks: the entries of Several, one with every kind of setting, and a tray menu that also switches the combined module."""
    app = several(folder)
    menu = app["tray"]["items"]
    return app | {"name": "Walk", "modules": app["modules"] + [{"source": str(mod(folder, "editors", "Editors Mod", EDITORS))}],
                  "tray": app["tray"] | {"items": [*menu[:3], {"action": "toggle", "module": "group:pair"}, *menu[3:]]}}


APPS = {recipe.__name__: recipe for recipe in (sizes, editors, several, forms, talk, states, icons, halves, symbols, walk)}
