"""Exercise the authoring pipeline on Windows. verify-runtime.py runs what it builds."""

import argparse
import concurrent.futures
import ctypes
import hashlib
import json
import pathlib
import struct
import subprocess
import sys
import tempfile
import uuid
import zlib


ROOT = pathlib.Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "build" / "verification"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def build(kit, artifacts, project, expected_failure=None):
    project_file = artifacts / "test-project.json"
    write_json(project_file, project)
    process = subprocess.run(
        [kit / "app" / "Bundle.exe", project_file], capture_output=True, encoding="utf-8", errors="replace"
    )
    print(process.stdout, end="")
    if expected_failure:
        assert process.returncode and expected_failure in process.stderr, process.stderr
    else:
        assert process.returncode == 0, process.stderr
    return pathlib.Path(project["output"])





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
            module = json.loads((bundle / "app/resources/app-catalog.json").read_text(encoding="utf-8"))["modules"][0]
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
        app = bundle / "app"
        export = bundle.with_name(bundle.name + " Windhawk")
        catalog = json.loads((app / "resources" / "app-catalog.json").read_text(encoding="utf-8"))
        variants.append((app, catalog))
        assert (bundle / f'{project["name"]}.exe').is_file()
        assert (app / "ui" / f'{project["name"]}.exe').is_file()
        for program in (bundle / f'{project["name"]}.exe', app / "ui" / f'{project["name"]}.exe', app / "runtime/ModHost.exe"):
            assert ctypes.windll.shell32.ExtractIconExW(str(program), -1, None, None, 0) == 1, f"{program} has no icon"
        assert {entry.name for entry in app.iterdir()} == {"engine", "licenses", "modules", "resources", "runtime", "ui"}
        assert not (bundle / "Microsoft.UI.Xaml.dll").exists()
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
    catalog_file = bundle / "app" / "resources" / "app-catalog.json"
    catalog = json.loads(catalog_file.read_text(encoding="utf-8"))
    assert catalog["groups"] == project["groups"] and catalog["tray"] == project["tray"]
    assert {entry.name for entry in (bundle / "app/engine/1").iterdir()} == {"64", "engine.ini"}, "Tool mods only need the x64 engine"
    # A mod that uses Windstrap's API is built again without it for Windhawk.
    modules = {module["id"]: module for module in catalog["modules"]}
    assert [module.get("settingsLayout") for module in catalog["modules"]] == ["single"] + [None] * (len(modules) - 1)
    assert "exportDllSha256" not in modules["header-lifecycle"]
    exported = digest(bundle.with_name("combined Windhawk") / "x64" / "tray-menu.dll")
    assert exported == modules["tray-menu"]["exportDllSha256"] != modules["tray-menu"]["dllSha256"]

    # Projects from before the menus of modules could hold more than Settings.
    earlier = {key: value for key, value in project["tray"].items() if key not in ("icon", "menus")}
    earlier |= {"settingsIn": "tray-menu", "settingsLabel": "Demo settings", "settingsAt": "top"}
    build(kit, artifacts, {**project, "tray": earlier})
    tray = json.loads(catalog_file.read_text(encoding="utf-8"))["tray"]
    assert tray["menus"] == {"tray-menu": [{"action": "settings", "label": "Demo settings", "at": "top"}]}
    assert tray["icon"] == "fallback" and "settingsIn" not in tray

    group = project["groups"][0]
    build(kit, artifacts, {**project, "groups": [{**group, "name": ""}], "backdrop": "missing.png"})
    catalog = json.loads(catalog_file.read_text(encoding="utf-8"))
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
    build(kit, artifacts, {**separate, "backdrop": str(picture), "icon": str(red), "modules": with_icon})
    catalog = json.loads(catalog_file.read_text(encoding="utf-8"))
    assert (bundle / "app" / catalog["backdrop"]).read_bytes() == picture.read_bytes()
    assert (bundle / "app" / catalog["modules"][0]["icon"]).read_bytes() == module_icon.read_bytes()
    program = bundle / f'{project["name"]}.exe'
    assert digest(program) != before and ctypes.windll.shell32.ExtractIconExW(str(program), -1, None, None, 0) == 1

    published = digest(catalog_file)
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
        ({"output": str(artifacts)}, "This folder already has other files"),
        ({"output": str(artifacts / "long".ljust(220 - len(str(artifacts)), "-"))}, "with a shorter path"),
        ({"output": str(artifacts / "100% mine" / "app")}, "with % in its name"),
        ({"compiler": str(artifacts)}, "compiler was not found"),
        ({"compiler": str(pathlib.Path(sys.executable))}, "compiler was not found"),
    ):
        build(kit, artifacts, {**project, **change}, expected)
        assert digest(catalog_file) == published
    print("Combined modules, Settings in a module's tray menu, and the Windhawk build of an API user passed")

    # A build that ends abruptly while publishing leaves the earlier app under another name. The next one puts it back.
    exported = bundle.with_name("combined Windhawk")
    work = bundle.with_name(f'.windstrap-{project["appId"]}')
    (work / "portable").mkdir(parents=True)
    for folder in (bundle, exported):
        folder.rename(bundle.with_name(f"{work.name}-old-{folder.name}"))
    build(kit, artifacts, {**project, "icon": "missing.ico"}, "File not found")
    assert digest(catalog_file) == published and (exported / "build-identity.json").is_file()
    assert not list(artifacts.glob(".windstrap-*")), "Leftovers must be cleaned up"
    print("An interrupted build was recovered")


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
        module = json.loads((bundle / "app/resources/app-catalog.json").read_text(encoding="utf-8"))["modules"][0]
        assert sorted(module["libraries"]) == sorted(expected), module["libraries"]
        assert module["ownProcess"] == (probe is hybrid) and module["targets"] == ([] if probe is unnamed else ["windstrap-probe-target.exe"]), module
        for name, expected_hash in module["libraries"].items():
            files = [bundle / "app/modules" / ("" if name == "64" else name) / f"{module['id']}.dll", bundle / "app/engine/1" / name / "windhawk.dll"]
            assert digest(files[0]) == expected_hash
            assert (folder / "app Windhawk" / {"32": "x86", "64": "x64", "arm64": "arm64"}[name] / f"{module['id']}.dll").is_file()
            for file in files:
                data = file.read_bytes()
                assert int.from_bytes(data[(pe := int.from_bytes(data[60:64], "little")) + 4:pe + 6], "little") == machines[name], file
        engines = {entry.name for entry in (bundle / "app/engine/1").iterdir() if entry.is_dir()}
        assert engines == {"64", *expected}, engines

    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        list(pool.map(check, enumerate(cases)))
    print("Injected and hybrid mods were built for x64, x86, and ARM64 as their metadata and the project ask")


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

    example = ROOT / "examples" / "settings-demo.json"
    app, catalog = verify_variants(kit, artifacts, example, "fixture")
    bundle = app.parent
    fixture_project = json.loads(example.read_text(encoding="utf-8"))
    fixture_project["appId"] = catalog["appId"]
    fixture_project["output"] = str(bundle)
    fixture = (example.parent / fixture_project["modules"][0]["source"]).resolve()
    fixture_project["modules"][0]["source"] = str(fixture)
    catalog_file = app / "resources" / "app-catalog.json"
    module = catalog["modules"][0]
    assert module["ownProcess"] and not module["targets"] and "fr" in module["translations"]

    user_file = bundle / "app" / "resources" / "user-notes.txt"
    user_file.write_text("Keep this file when rebuilding.", encoding="utf-8")
    preferences = bundle / "data" / module["id"] / "preferences.json"
    preferences.parent.mkdir(parents=True)
    write_json(preferences, {"enabled": False, "logging": "errors"})
    build(kit, artifacts, fixture_project)
    assert user_file.read_text(encoding="utf-8") == "Keep this file when rebuilding."
    assert json.loads(preferences.read_text(encoding="utf-8")) == {"enabled": False, "logging": "errors"}
    collision = bundle / "Unrelated.exe"
    collision.write_bytes(b"user-owned contents")
    build(kit, artifacts, {**fixture_project, "name": "Unrelated"}, "Bundle would overwrite your file")
    assert collision.read_bytes() == b"user-owned contents"
    assert (bundle / "Settings Fixture.exe").is_file()
    collision.unlink()
    print("Rebundling kept user files and portable preferences and rolled back a filename collision")

    with user_file.open("rb"):
        build(kit, artifacts, fixture_project, "Close programs that use files in it")
    assert user_file.is_file() and json.loads(preferences.read_text(encoding="utf-8"))["enabled"] is False
    print("A file in use kept the last bundle in place, with the reason")

    invalid_tray = {"leftClick": "none", "rightClick": "menu", "items": [{"action": "toggle", "module": "missing"}]}
    build(kit, artifacts, {**fixture_project, "tray": invalid_tray}, "Select an included module")

    fixture_bytes = fixture.read_text(encoding="utf-8")
    good_catalog = digest(catalog_file)
    bad_source = artifacts / "invalid.wh.cpp"
    fixture_project["modules"][0]["source"] = str(bad_source)
    for changed, expected in (
        (fixture_bytes.replace("#! $min: 0", "#! $min: nope"), "$min"),
        (fixture_bytes.replace("@architecture    x86-64", "@architecture    x86"), "does not allow x64"),
        (fixture_bytes.replace("void WhTool_ModUninit()", "int WhTool_ModUninit()"), "Clang compilation failed"),
    ):
        bad_source.write_text(changed, encoding="utf-8")
        build(kit, artifacts, fixture_project, expected)
        assert digest(catalog_file) == good_catalog
    print("Malformed settings, an incompatible architecture, and code that doesn't compile were rejected; last bundle stayed usable")
    verify_source_encoding(kit, artifacts, example, fixture)
    verify_combined(kit, artifacts)
    verify_architectures(kit, artifacts)
    if args.reference_mods:
        verify_variants(kit, artifacts, ROOT / "examples" / "desktop-tools.json", "desktop-tools")


if __name__ == "__main__":
    main()
