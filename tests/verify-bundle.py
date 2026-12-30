"""Exercise the authoring pipeline on Windows. verify-runtime.py runs what it builds."""

import argparse
import concurrent.futures
import ctypes
import hashlib
import json
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile
import zlib


ROOT = pathlib.Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "build" / "verification"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def build(kit, artifacts, project, expected_failure=None, **environment):
    project_file = artifacts / "test-project.json"
    write_json(project_file, project)
    process = subprocess.run(
        [kit / "app" / "Bundle.exe", project_file], capture_output=True, encoding="utf-8", errors="replace", env=os.environ | environment
    )
    print(process.stdout, end="")
    if expected_failure:
        assert process.returncode and expected_failure in process.stderr, process.stderr
    else:
        assert process.returncode == 0, process.stderr
    return pathlib.Path(project["output"])


def app_folder(bundle):
    """The folder of the app's only build. An app that has run also has the copy of ModHost.exe that it runs."""
    folder, = (entry for entry in (bundle / "app").iterdir() if entry.name != "runtime")
    return folder


def verify_source_encoding(kit, artifacts, example, fixture):
    cli = kit / "app" / "Bundle.exe"
    source_bytes = fixture.read_bytes()
    baseline = json.loads(subprocess.check_output([cli, "--inspect", fixture]))
    for byte_order, bom in (("le", b"\xff\xfe"), ("be", b"\xfe\xff")):
        source = artifacts / f"utf16-{byte_order}.wh.cpp"
        encoded = bom + source_bytes.decode("utf-8").encode(f"utf-16-{byte_order}")
        source.write_bytes(encoded)
        assert json.loads(subprocess.check_output([cli, "--inspect", source])) == baseline
        if byte_order == "le":
            project = json.loads(example.read_text(encoding="utf-8"))
            project.update(appId=str(uuid.uuid4()), output=str(artifacts / "utf16"), exportWindhawk=True)
            project["modules"][0]["source"] = str(source)
            bundle = build(kit, artifacts, project)
            export = bundle.with_name(bundle.name + " Windhawk")
            module = json.loads((app_folder(bundle) / "resources/app-catalog.json").read_text(encoding="utf-8"))["modules"][0]
            exported_source = export / f'{module["id"]}.wh.cpp'
            assert exported_source.read_bytes() == source_bytes
            assert digest(exported_source) == module["sourceSha256"]
            assert digest(export / "x64" / f'{module["id"]}.dll') == module["dllSha256"]
            assert "fr" in module["translations"]
        assert source.read_bytes() == encoded
    malformed = artifacts / "malformed-encoding.wh.cpp"
    for data, error in ((b"\xff", "Mod source must be UTF-8"),
                        (b"\xff\xfe/", "incomplete UTF-16")):
        malformed.write_bytes(data)
        failed = subprocess.run([cli, "--inspect", malformed], capture_output=True, text=True)
        assert failed.returncode != 0 and error in failed.stderr, failed.stderr
    print("UTF-16 LE and BE inspect matched UTF-8, and the UTF-16 build exported its UTF-8 snapshot")


def verify_list_items(kit, artifacts):
    """As in Windhawk, each item of a list of groups has the fields of the first one, in its order. What a later item leaves out isn't set."""
    source = artifacts / "list-items.wh.cpp"
    source.write_text("""// ==WindhawkMod==
// @id list-items
// @name List items
// @include notepad.exe
// ==/WindhawkMod==
// ==WindhawkModSettings==
/*
- Rows:
  - - Title: first
      $name: Row title
    - Size: 3
    - Bold: true
    - Words: [a, b]
    - Inner:
      - Depth: 4
    - Parts:
      - - Part: x
        - Count: 2
  - - Size: 5
      $name: Ignored
    - Title: second
*/
// ==/WindhawkModSettings==
""", encoding="utf-8")
    settings, = json.loads(subprocess.check_output([kit / "app" / "Bundle.exe", "--inspect", source]))["initialSettings"]
    first, second = settings["value"]
    values = lambda fields: [(field["key"], field.get("name"), field["value"]) for field in fields]
    assert [field[:2] for field in values(second)] == [field[:2] for field in values(first)], second
    words, inner, parts = (field["value"] for field in second[3:])
    assert [field["value"] for field in second[:3]] == ["second", 5, False] and words == [""], second
    assert [field["value"] for field in inner] == [0] and [[field["value"] for field in part] for part in parts] == [["", 0]], second
    assert [field["value"] for field in first[:4]] == ["first", 3, True, ["a", "b"]], first
    print("Items of a list of groups had the fields of the first one")


def verify_variants(kit, artifacts, sample_file, output_name):
    project = json.loads(sample_file.read_text(encoding="utf-8"))
    project["appId"] = str(uuid.uuid4())
    source_hashes = set()
    for module in project["modules"]:
        source = (sample_file.parent / module["source"]).resolve()
        if not source.is_file():
            raise SystemExit(f"Missing local mod source: {source}")
        source_hashes.add(digest(source))
        module["source"] = str(source)
    variants = []
    for admin in (False, True):
        folder = f"{output_name}-administrator" if admin else output_name
        bundle = build(kit, artifacts, {**project, "administrator": admin, "exportWindhawk": True,
                                       "output": str(artifacts / folder)})
        app = app_folder(bundle)
        export = bundle.with_name(bundle.name + " Windhawk")
        catalog = json.loads((app / "resources" / "app-catalog.json").read_text(encoding="utf-8"))
        variants.append((app, catalog))
        assert (bundle / f'{project["name"]}.exe').is_file()
        assert (app / "ui" / f'{project["name"]}.exe').is_file()
        for program in (bundle / f'{project["name"]}.exe', app / "ui" / f'{project["name"]}.exe', app / "runtime/ModHost.exe"):
            assert ctypes.windll.shell32.ExtractIconExW(str(program), -1, None, None, 0) == 1, f"{program} has no icon"
        assert {entry.name for entry in app.iterdir()} == {"engine", "licenses", "modules", "resources", "runtime", "ui"}
        assert not (bundle / "Microsoft.UI.Xaml.dll").exists()
        assert b"wevtapi.dll" not in (bundle / f'{project["name"]}.exe').read_bytes().lower(), "Windows would look for it beside the app first"
        assert not (bundle / "windhawk").exists()
        assert catalog["tray"]["items"][1]["module"] == project["tray"]["items"][1]["module"]
        assert catalog["administrator"] == admin
        bundled_sources = set()
        for module in catalog["modules"]:
            mod_id = module["id"]
            assert digest(app / "modules" / f"{mod_id}.dll") == module["dllSha256"]
            assert digest(export / "x64" / f"{mod_id}.dll") == module.get("exportDllSha256", module["dllSha256"])
            assert digest(export / f"{mod_id}.wh.cpp") == module["sourceSha256"]
            bundled_sources.add(module["sourceSha256"])
        assert bundled_sources == source_hashes
        for notice in ("GPL-3.0.txt", "LibYAML.txt", "nlohmann-json-MIT.txt", "WindowsAppSDK-License.txt",
                       "WindowsAppSDK-Notice.txt", "THIRD-PARTY.md"):
            assert (app / "licenses" / notice).is_file(), notice
    print(f'Both {project["name"]} packages preserve the source and match their Windhawk-channel DLLs')
    return variants[0]


def verify_combined(kit, artifacts):
    example = ROOT / "examples" / "combined-demo.json"
    project = json.loads(example.read_text(encoding="utf-8"))
    project.update(appId=str(uuid.uuid4()), output=str(artifacts / "combined"), exportWindhawk=True)
    for module in project["modules"]:
        module["source"] = str((example.parent / module["source"]).resolve())
    project["modules"][0]["settingsLayout"], project["groups"][0]["settingsLayout"] = "single", "pages"
    bundle = build(kit, artifacts, project)
    read_catalog = lambda: json.loads((app_folder(bundle) / "resources/app-catalog.json").read_text(encoding="utf-8"))
    catalog = read_catalog()
    assert catalog["groups"] == project["groups"] and catalog["tray"] == project["tray"]
    assert {entry.name for entry in (app_folder(bundle) / "engine/1").iterdir()} == {"64", "engine.ini"}, "Tool mods only need the x64 engine"
    # A mod that uses Windstrap's API is built again without it for Windhawk.
    modules = {module["id"]: module for module in catalog["modules"]}
    assert [module.get("settingsLayout") for module in catalog["modules"]] == ["single"] + [None] * (len(modules) - 1)
    assert "exportDllSha256" not in modules["header-lifecycle"]
    exported = digest(bundle.with_name("combined Windhawk") / "x64" / "tray-menu.dll")
    assert exported == modules["tray-menu"]["exportDllSha256"] != modules["tray-menu"]["dllSha256"]

    group = project["groups"][0]
    build(kit, artifacts, {**project, "groups": [{**group, "name": ""}], "backdrop": "missing.png"})
    catalog = read_catalog()
    assert catalog["groups"][0]["name"] == "Combined module"
    assert "backdrop" not in catalog, "An app with a single entry has no Home page"

    picture, unsupported = artifacts / "Picture.PNG", artifacts / "picture.gif"
    for file in (picture, unsupported):
        file.write_bytes(b"any picture")
    separate = {**project, "groups": [], "tray": {**project["tray"], "items": [{"action": "quit"}]}}
    chunks = ((b"IHDR", struct.pack(">IIBBBBB", 40, 20, 8, 2, 0, 0, 0)), (b"IDAT", zlib.compress((b"\0" + b"\xff\0\0" * 40) * 20)), (b"IEND", b""))
    red, module_icon = artifacts / "red.png", ROOT / "src/ui/kit.ico"
    red.write_bytes(b"\x89PNG\r\n\x1a\n" + b"".join(
        struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data)) for kind, data in chunks))
    with_icon = [{**project["modules"][0], "icon": str(module_icon)}, *project["modules"][1:]]
    before = digest(bundle / f'{project["name"]}.exe')
    # A project can't name the program that compiles it.
    build(kit, artifacts, {**separate, "backdrop": str(picture), "icon": str(red), "modules": with_icon, "compiler": sys.executable})
    catalog = read_catalog()
    assert (app_folder(bundle) / catalog["backdrop"]).read_bytes() == picture.read_bytes()
    assert (app_folder(bundle) / catalog["modules"][0]["icon"]).read_bytes() == module_icon.read_bytes()
    program = bundle / f'{project["name"]}.exe'
    assert digest(program) != before and ctypes.windll.shell32.ExtractIconExW(str(program), -1, None, None, 0) == 1

    published = read_catalog()  # With the names of its files, which contain the build
    for change, expected in (
        ({"groups": [{**group, "modules": ["tray-menu"]}]}, "Combine at least two modules"),
        ({"groups": [{**group, "modules": ["tray-menu", "missing"]}]}, "Combined module is not included"),
        ({"groups": [group, {**group, "id": "group:again"}]}, "A module can only be combined once"),
        ({"groups": [{**group, "settingsLayout": "tabs"}]}, "Unknown settings layout: tabs"),
        ({"tray": {**project["tray"], "menus": {"header-lifecycle": [{"action": "quit"}]}}}, "doesn't open a tray menu"),
        ({"tray": {**project["tray"], "menus": {"missing": [{"action": "quit"}]}}}, "Select an included module for every tray menu"),
        ({"tray": {**project["tray"], "menus": {"tray-menu": [{"action": "quit", "at": "middle"}]}}}, "at the top or bottom"),
        ({"tray": {**project["tray"], "icon": "sometimes"}}, "always, as a fallback, or never"),
        ({**separate, "backdrop": str(unsupported)}, "must be a JPG or PNG"),
        ({**separate, "backdrop": "missing.png"}, "File not found: missing.png"),
        ({"icon": "missing.ico"}, "File not found: missing.ico"),
        ({"icon": str(unsupported)}, "Icons must be SVG, PNG, or ICO files"),
        ({"icon": str(picture)}, "Could not convert the app icon"),
        ({"modules": [{**with_icon[0], "icon": str(unsupported)}, *with_icon[1:]]}, "Icons must be SVG, PNG, or ICO files"),
        ({"modules": [{**with_icon[0], "icon": str(picture)}, *with_icon[1:]]}, f"Could not convert the icon {picture.name}"),
        ({"output": str(artifacts)}, "This folder already has other files"),
        ({"output": str(artifacts / "long".ljust(220 - len(str(artifacts)), "-"))}, "with a shorter path"),
        ({"output": str(artifacts / "100% mine" / "app")}, "with % in its name"),
    ):
        build(kit, artifacts, {**project, **change}, expected)
        assert read_catalog() == published
    for compiler in (artifacts, sys.executable):
        build(kit, artifacts, project, "compiler was not found", WINDSTRAP_COMPILER=str(compiler))
        assert read_catalog() == published
    print("Combined modules, Settings in a module's tray menu, and the Windhawk build of an API user passed")

    # A build that ends abruptly while publishing has at most added a folder, and the app doesn't use that yet.
    work, unused = bundle.with_name(f'.windstrap-{project["appId"]}'), bundle / "app" / "29990101-000000"
    (work / "portable").mkdir(parents=True)
    earlier = app_folder(bundle)
    shutil.copytree(earlier, unused)
    catalog = json.loads((unused / "resources/app-catalog.json").read_text(encoding="utf-8"))
    catalog["inventory"] = [file.replace(earlier.name, unused.name) for file in catalog["inventory"]]
    write_json(unused / "resources/app-catalog.json", catalog)
    build(kit, artifacts, project)
    assert app_folder(bundle).name == "29990101-000001", "A new build must be higher than any other"
    assert not list(artifacts.glob(".windstrap-*")), "Leftovers must be cleaned up"
    print("An interrupted build was cleaned up")

    # An app from before each build had its own folder.
    current = app_folder(bundle)
    for file in current.iterdir():
        file.rename(bundle / "app" / file.name)
    current.rmdir()
    catalog_file = bundle / "app/resources/app-catalog.json"
    catalog = json.loads(catalog_file.read_text(encoding="utf-8"))
    catalog["inventory"] = [file.replace(f"{current.name}/", "") for file in catalog["inventory"]]
    write_json(catalog_file, catalog)
    build(kit, artifacts, project)
    assert app_folder(bundle).name < current.name and program.is_file() and not (bundle / "app/runtime").exists()
    print("An app with the earlier layout was replaced")


def verify_architectures(kit, artifacts):
    """A mod that loads into other programs, even if it names none, is built for each architecture that it and the app support."""
    injected, hybrid = ((ROOT / f"tests/fixtures/{name}-probe.wh.cpp").read_text(encoding="utf-8") for name in ("injected", "hybrid"))
    unnamed = injected.replace("// @include         windstrap-probe-target.exe\n", "")
    header = "// @version         1.0\n"
    machines = {"32": 0x14C, "64": 0x8664, "arm64": 0xAA64}
    cases = ((injected, None, False, ["64", "32"]), (injected, None, True, ["64", "32", "arm64"]), (injected, "x86-64", True, ["64", "arm64"]),
             (injected, "amd64", True, ["64"]), (injected, "x86", True, ["32"]), (hybrid, None, True, ["64", "32", "arm64"]),
             (unnamed, None, False, ["64", "32"]))

    def check(case):
        index, (probe, declared, arm64, expected) = case
        folder = artifacts / f"arch-{index}"
        folder.mkdir()
        source = folder / "probe.wh.cpp"
        source.write_text(probe.replace(header, header + f"// @architecture    {declared}\n") if declared else probe, encoding="utf-8")
        bundle = build(kit, folder, {"version": 1, "appId": str(uuid.uuid4()), "name": "Architectures", "output": str(folder / "app"),
                                     "arm64": arm64, "exportWindhawk": True, "modules": [{"source": str(source)}]})
        module = json.loads((app_folder(bundle) / "resources/app-catalog.json").read_text(encoding="utf-8"))["modules"][0]
        assert sorted(module["libraries"]) == sorted(expected), module["libraries"]
        assert module["ownProcess"] == (probe is hybrid) and module["targets"] == ([] if probe is unnamed else ["windstrap-probe-target.exe"]), module
        for name, expected_hash in module["libraries"].items():
            files = [app_folder(bundle) / "modules" / ("" if name == "64" else name) / f"{module['id']}.dll", app_folder(bundle) / "engine/1" / name / "windhawk.dll"]
            assert digest(files[0]) == expected_hash
            assert (folder / "app Windhawk" / {"32": "x86", "64": "x64", "arm64": "arm64"}[name] / f"{module['id']}.dll").is_file()
            for file in files:
                data = file.read_bytes()
                assert int.from_bytes(data[(pe := int.from_bytes(data[60:64], "little")) + 4:pe + 6], "little") == machines[name], file
        engines = {entry.name for entry in (app_folder(bundle) / "engine/1").iterdir() if entry.is_dir()}
        assert engines == {"64", *expected}, engines

    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        list(pool.map(check, enumerate(cases)))
    print("Injected and hybrid mods were built for x64, x86, and ARM64 as their metadata and the project ask")


def verify_zip(kit, artifacts, fixture):
    """The zip for sharing has the app and nothing else, under names that Explorer shows."""
    folder = artifacts / "zip"
    folder.mkdir()
    # tar gives names that begin with @ or - another meaning, and needs to be told to write others as UTF-8.
    name, version = "@\u00dcberblick \u65e5\u672c", "1.4.0-beta 2"
    project = {"version": 1, "appId": str(uuid.uuid4()), "name": name, "output": str(folder / "app"), "modules": [{"source": str(fixture)}]}
    bundle = build(kit, folder, project | {"zip": True})
    assert (bundle / f"{name}.zip").is_file()
    for private in ("data/log.txt", "Mine.exe", "app/mine.txt"):
        (bundle / private).parent.mkdir(exist_ok=True)
        (bundle / private).write_text("private", encoding="utf-8")
    mine = bundle / f"{name} {version}.zip"
    mine.write_bytes(b"user-owned contents")
    build(kit, folder, project | {"zip": True, "appVersion": version}, "Bundle would overwrite your file")
    assert mine.read_bytes() == b"user-owned contents"
    mine.unlink()
    for attempt in range(2):  # The second one replaces the first.
        build(kit, folder, project | {"zip": True, "appVersion": version})
    (bundle / "app/mine.txt").unlink()
    assert {file.name for file in bundle.glob("*.zip")} == {mine.name}
    app = app_folder(bundle)
    before = {file: file.read_bytes() for file in bundle.rglob("*") if file.is_file()}
    with mine.open("rb"):  # Python doesn't let others replace it meanwhile.
        build(kit, folder, project | {"zip": True, "appVersion": version}, f"{mine.name}. Close programs that use it")
    assert {file: file.read_bytes() for file in bundle.rglob("*") if file.is_file()} == before, "A failed build changed the app"
    with (bundle / f"{name}.exe").open("rb"):
        build(kit, folder, project | {"zip": True, "appVersion": version}, "Close programs that use it")
    assert {file: file.read_bytes() for file in bundle.rglob("*") if file.is_file()} == before, "A failed build changed the app or its zip"
    with zipfile.ZipFile(mine) as archive:
        files = {entry.filename: archive.read(entry) for entry in archive.infolist() if not entry.is_dir()}
    catalog_name = f"app/{app.name}/resources/app-catalog.json"
    catalog, shared = json.loads((bundle / catalog_name).read_text(encoding="utf-8")), json.loads(files.pop(catalog_name))
    assert catalog["appVersion"] == version and catalog["inventory"] == [*shared["inventory"], mine.name], "The zip itself isn't in the zip"
    assert {*files, catalog_name} == {*shared["inventory"]}, files.keys() ^ {*shared["inventory"]}
    assert all((bundle / file).read_bytes() == data for file, data in files.items())

    program = str(bundle / f"{name}.exe")
    api = ctypes.WinDLL("version")
    info = ctypes.create_string_buffer(api.GetFileVersionInfoSizeW(program, None))
    assert api.GetFileVersionInfoW(program, 0, len(info), info)
    value, size = ctypes.c_void_p(), ctypes.c_uint()

    def query(path):
        assert api.VerQueryValueW(info, path, ctypes.byref(value), ctypes.byref(size)), path
        return value.value
    details = {key: ctypes.wstring_at(query(f"\\StringFileInfo\\040904B0\\{key}")) for key in ("FileDescription", "FileVersion", "ProductName", "ProductVersion")}
    assert details == {"FileDescription": name, "FileVersion": version, "ProductName": name, "ProductVersion": version}, details
    assert struct.unpack_from("<2I", ctypes.string_at(query("\\"), 16), 8) == (0x10004, 0)
    build(kit, folder, project | {"appVersion": "1:0"}, "Enter a version")
    build(kit, folder, project)
    assert not mine.exists() and (bundle / "Mine.exe").exists() and (bundle / "data/log.txt").exists()
    return "The zip for sharing had the whole app, and no settings, logs, or other files"


def verify_failed_publish(kit, artifacts, fixture):
    """If a build can't be published, the app, its zip, and the export for Windhawk stay as they were."""
    folder = artifacts / "publish"
    folder.mkdir()
    text = fixture.read_text(encoding="utf-8")
    module, = (line.split()[-1] for line in text.splitlines() if line.startswith("// @id"))
    first, second = folder / "first.wh.cpp", folder / "second.wh.cpp"
    first.write_text(text, encoding="utf-8")
    second.write_text(text.replace(module, "added"), encoding="utf-8")
    project = {"version": 1, "appId": str(uuid.uuid4()), "name": "Publish", "output": str(folder / "app"), "exportWindhawk": True, "zip": True,
               "modules": [{"source": str(first)}]}
    bundle, export = folder / "app", folder / "app Windhawk"
    contents = lambda: {file: file.read_bytes() for root in (bundle, export) for file in root.rglob("*") if file.is_file()}
    program, library = bundle / "Publish.exe", export / "x64" / f"{module}.dll"

    build(kit, folder, project)
    before = contents()
    first.write_text(text + "\n// Changed\n", encoding="utf-8")
    project["modules"].append({"source": str(second)})
    for used in (program, library, bundle / "Publish.zip"):
        with used.open("rb"):  # Python doesn't let others replace it meanwhile.
            build(kit, folder, project, f"{used.name}. Close programs that use it")
        assert contents() == before, f"A build that failed because of {used.name} left changes"
    print("A build that couldn't be published left the app, its zip, and the export for Windhawk as they were")

    with concurrent.futures.ThreadPoolExecutor() as pool, program.open("rb"):
        attempt = pool.submit(build, kit, folder, project, f"keeps these new files in place:\n{export / 'x64' / 'added.dll'}\n")
        while not (export / "x64/added.dll").exists():
            assert not attempt.done(), attempt.result()
            time.sleep(0.01)
        with (export / "x64/added.dll").open("rb"):
            attempt.result()
    left = contents()
    assert {file for file in left if left[file] != before.get(file)} == {export / "x64/added.dll", export / "build-identity.json"} and before.keys() <= left.keys()
    build(kit, folder, project)
    assert library.is_file() and (export / "added.wh.cpp").is_file()
    print("A build that couldn't put a file of the export back named it, and the next one went on from there")


def verify_long_paths(kit, artifacts, fixture):
    """Every file of an app has a path that programs can open, up to the longest output folder that the Bundler accepts."""
    folder, longest = artifacts / "paths", 259
    folder.mkdir()
    ui = len("/app/20261229-153012/ui/")

    def inside(parent, length):
        return parent / "o".ljust(length - len(str(parent)) - 1, "-")

    def check(case):
        index, (name, source, output) = case
        place = artifacts / f"paths-{index}"
        place.mkdir()
        project = {"version": 1, "appId": str(uuid.uuid4()), "name": name, "modules": [{"source": str(source)}], "zip": True, "exportWindhawk": True}
        build(kit, place, project | {"output": str(output(1))}, "with a shorter path")
        assert not output(1).exists()
        for _ in range(2):  # The second one has to remove the first.
            bundle = build(kit, place, project | {"output": str(output(0))})
        # The files for the zip have longer paths than those of the app. They have to go as well when the build fails after that.
        taken = bundle / f"{name} 2.zip"
        taken.write_text("mine")
        build(kit, place, project | {"output": str(output(0)), "appVersion": "2"}, "Bundle would overwrite your file")
        assert not bundle.with_name(f".windstrap-{project['appId']}").exists(), "The work folder of a build that failed is left"
        taken.unlink()
        app = app_folder(bundle)
        inventory = json.loads((app / "resources/app-catalog.json").read_text(encoding="utf-8"))["inventory"]
        assert {str(file.relative_to(bundle).as_posix()) for file in bundle.rglob("*") if file.is_file()} == set(inventory)
        with zipfile.ZipFile(bundle / f"{name}.zip") as archive:
            assert {entry for entry in archive.namelist() if not entry.endswith("/")} == {*inventory} - {f"{name}.zip"}
        return max(len(str(bundle / file)) for file in inventory)

    long_id = "m" * 60
    text = fixture.read_text(encoding="utf-8")
    module, = (line.split()[-1] for line in text.splitlines() if line.startswith("// @id"))
    long_module = folder / "long.wh.cpp"
    long_module.write_text(text.replace(module, long_id), encoding="utf-8")
    fixed = ui + len("Microsoft.UI.Xaml/Assets/NoiseAsset_256x256_PNG.png")
    work = len("/.windstrap-/portable/app/ui/") + 36 + fixed - ui
    installed = len(f"/data/engine/Mods/64/{long_id}_0123456789ab.dll.tmp")

    def beside(more):  # A short name in a folder with a long path. The build works beside the output.
        return folder / "p".ljust(longest - work + more - len(str(folder)) - 1, "-") / "app"
    cases = (("Long", fixture, lambda more: inside(folder, longest - fixed + more)),
             ("N" * 90, fixture, lambda more: inside(folder, longest - ui - 94 + more)),
             ("Long", fixture, beside),
             ("Long", long_module, lambda more: inside(folder, longest - installed + more)))
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        lengths = list(pool.map(check, enumerate(cases)))
    assert lengths[:2] == [longest] * 2 and max(lengths) == longest, lengths
    print("Apps in the longest folders that the Bundler accepts had all their files, and longer ones were refused")


def verify_saving(artifacts):
    """Settings are saved while the last ones are still being written to the disk."""
    folder = artifacts / "saving"
    done = subprocess.run([ROOT / "build/native/Saving.exe", folder], capture_output=True, text=True)
    assert done.returncode == 10, f"It ended with {done.returncode}: {done.stdout}"
    assert json.loads((folder / "settings.json").read_text(encoding="utf-8")) == "last"
    print("Settings that were saved one after the other were all there")


def verify_protection(artifacts):
    """Settings asks before an app starts as administrator if others can change anything of it that runs."""
    def answer(program, rights="others"):
        done = subprocess.run([ROOT / "build/native/Protection.exe", rights, program], capture_output=True, text=True)
        assert done.returncode in (10, 11), f"It ended with {done.returncode}: {done.stdout}"
        return "unprotected" if done.returncode == 11 else "protected"

    def permit(path, *arguments):
        subprocess.run(["icacls", path, *arguments], check=True, capture_output=True)
    folder = artifacts / "protection"
    folder.mkdir()
    permit(folder, "/inheritance:r", "/grant", rf"{os.environ['USERDOMAIN']}\{os.environ['USERNAME']}:(OI)(CI)F", "/grant", "*S-1-1-0:(OI)(CI)RX")
    program = folder / "Tool.exe"
    assert answer(program) == "unprotected", "Without its program"
    files = ["Tool.exe", "notes.txt", "app/20261230-120000/ui/Tool.exe", "app/20261230-120000/engine/1/64/windhawk.dll", "app/runtime/ModHost.exe"]
    stored = ["data/window.json", "data/engine/settings.ini", "data/engine/Mods/64/tool.dll"]
    for name in files:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text("")
    assert answer(program) == "protected", "Before its first start"
    for name in stored:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text("")
    assert answer(program) == "protected" and answer(program, "ordinary") == "unprotected"
    system = pathlib.Path(os.environ["SystemRoot"]) / "System32/cmd.exe"
    assert answer(system, "ordinary") == "protected", "A program of Windows"

    change = ("WD", "AD", "DE", "WDAC", "WO")  # Write or add a file, append or add a folder, delete, and change the permissions or the owner
    wrong = []
    for name, rights, expected in (
        (".", (*change, "DC"), "unprotected"), ("Tool.exe", change, "unprotected"),
        ("app", (*change, "DC"), "unprotected"), ("app/20261230-120000/ui", ("WD", "DC"), "unprotected"),
        ("app/20261230-120000/ui/Tool.exe", change, "unprotected"), ("app/20261230-120000/engine/1/64/windhawk.dll", ("WD",), "unprotected"),
        ("app/runtime", ("WD",), "unprotected"), ("app/runtime/ModHost.exe", ("WD", "DE"), "unprotected"),
        ("data", ("DE", "DC", "WDAC", "WO"), "unprotected"), ("data/engine", ("DE", "DC", "WDAC", "WO"), "unprotected"),
        ("data/engine/Mods", ("WD", "DC"), "unprotected"), ("data/engine/Mods/64", ("WD",), "unprotected"), ("data/engine/Mods/64/tool.dll", change, "unprotected"),
        ("notes.txt", change, "protected"), ("data/window.json", change, "protected"), ("data", ("WD",), "protected"),
    ):
        for right in rights:
            permit(folder / name, "/grant", f"*S-1-1-0:({right})")
            if (found := answer(program)) != expected:
                wrong.append(f"{name} with {right}: {found}")
            permit(folder / name, "/remove:g", "*S-1-1-0")
            if name == ".":  # The others inherit this.
                permit(folder, "/grant", "*S-1-1-0:(OI)(CI)RX")
            assert answer(program) == "protected", f"{name} after {right}"
    assert not wrong, wrong
    print("Changeable programs, libraries, and folders of an app were found, whichever right allows it")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kit", nargs="?", type=pathlib.Path, default=ROOT / "dist" / "Windstrap")
    parser.add_argument("--reference-mods", action="store_true", help="also test locally supplied Desktop Tools sources")
    args = parser.parse_args()
    kit = args.kit.resolve()
    if not (kit / "app" / "Bundle.exe").is_file():
        parser.error(f"build Windstrap first; could not find {kit / 'app' / 'Bundle.exe'}")
    # Keep the runtime's longest filenames within Windows path limits in nested checkouts.
    artifacts = pathlib.Path(tempfile.mkdtemp(prefix="windstrap-tests-")).resolve()
    print(f"Test output: {artifacts}")

    verify_protection(artifacts)
    verify_saving(artifacts)
    verify_list_items(kit, artifacts)
    example = ROOT / "examples" / "settings-demo.json"
    app, catalog = verify_variants(kit, artifacts, example, "fixture")
    bundle = app.parents[1]
    fixture_project = json.loads(example.read_text(encoding="utf-8"))
    fixture_project["appId"] = catalog["appId"]
    fixture_project["output"] = str(bundle)
    fixture = (example.parent / fixture_project["modules"][0]["source"]).resolve()
    fixture_project["modules"][0]["source"] = str(fixture)
    module = catalog["modules"][0]
    assert module["ownProcess"] and not module["targets"] and "fr" in module["translations"]

    user_file = bundle / "notes" / "user-notes.txt"
    user_file.parent.mkdir()
    user_file.write_text("Keep this file when rebuilding.", encoding="utf-8")
    preferences = bundle / "data" / module["id"] / "preferences.json"
    preferences.parent.mkdir(parents=True)
    write_json(preferences, {"enabled": False, "logging": "errors"})
    build(kit, artifacts, fixture_project)
    assert app_folder(bundle).name > app.name
    assert user_file.read_text(encoding="utf-8") == "Keep this file when rebuilding."
    assert json.loads(preferences.read_text(encoding="utf-8")) == {"enabled": False, "logging": "errors"}
    collision = bundle / "Unrelated.exe"
    collision.write_bytes(b"user-owned contents")
    build(kit, artifacts, {**fixture_project, "name": "Unrelated"}, "Bundle would overwrite your file")
    assert collision.read_bytes() == b"user-owned contents"
    assert (bundle / "Settings Fixture.exe").is_file()
    collision.unlink()
    print("Rebundling kept user files and portable preferences and rolled back a filename collision")

    # Python opens files so that they can't be deleted meanwhile, as if a program still had them loaded.
    current = app_folder(bundle)
    with (bundle / "Settings Fixture.exe").open("rb"):
        build(kit, artifacts, fixture_project, "Close programs that use it")
        assert app_folder(bundle) == current
    print("A program in use kept the last bundle in place, with the reason")
    library = current / "engine/1/64/windhawk.dll"
    with library.open("rb"):
        build(kit, artifacts, fixture_project)
        assert {file for file in current.rglob("*") if file.is_file()} == {library, current / "resources/app-catalog.json"}
    build(kit, artifacts, fixture_project)
    assert not current.exists() and app_folder(bundle)
    print("A library in use didn't stop the next build, and went with the one after it")

    invalid_tray = {"leftClick": "none", "rightClick": "menu", "items": [{"action": "toggle", "module": "missing"}]}
    build(kit, artifacts, {**fixture_project, "tray": invalid_tray}, "Select an included module")

    fixture_bytes = fixture.read_text(encoding="utf-8")
    good_catalog = app_folder(bundle) / "resources/app-catalog.json"
    good_digest = digest(good_catalog)
    bad_source = artifacts / "invalid.wh.cpp"
    fixture_project["modules"][0]["source"] = str(bad_source)
    for changed, expected in (
        (fixture_bytes.replace("#! $min: 0", "#! $min: nope"), "$min"),
        (fixture_bytes.replace("@architecture    x86-64", "@architecture    x86"), "does not allow x64"),
        (fixture_bytes.replace("void WhTool_ModUninit()", "int WhTool_ModUninit()"), "Clang compilation failed"),
    ):
        bad_source.write_text(changed, encoding="utf-8")
        build(kit, artifacts, fixture_project, expected)
        assert digest(good_catalog) == good_digest and app_folder(bundle) in good_catalog.parents
    print("Malformed settings, an incompatible architecture, and code that doesn't compile were rejected; last bundle stayed usable")
    with concurrent.futures.ThreadPoolExecutor() as pool:
        zipped = pool.submit(verify_zip, kit, artifacts, fixture)
        others = [pool.submit(check, kit, artifacts, fixture) for check in (verify_failed_publish, verify_long_paths)]
        verify_source_encoding(kit, artifacts, example, fixture)
        verify_combined(kit, artifacts)
        verify_architectures(kit, artifacts)
        print(zipped.result())
        for check in others:
            check.result()
    if args.reference_mods:
        verify_variants(kit, artifacts, ROOT / "examples" / "desktop-tools.json", "desktop-tools")


if __name__ == "__main__":
    main()
