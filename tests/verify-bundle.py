"""Exercise the x64 authoring pipeline and standalone worker on Windows."""

import argparse
import concurrent.futures
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import time
import uuid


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


def defaults(schema):
    result = {}
    for item in schema:
        value = item["value"]
        if isinstance(value, list) and value:
            if isinstance(value[0], dict):
                value = defaults(value)
            elif isinstance(value[0], list):
                value = [defaults(row) for row in value]
        result[item["key"]] = value
    return result


def flatten(value, name=""):
    if isinstance(value, dict):
        return {key: item for child, data in value.items() for key, item in flatten(data, f"{name}.{child}" if name else child).items()}
    if isinstance(value, list):
        return {key: item for index, data in enumerate(value) for key, item in flatten(data, f"{name}[{index}]").items()}
    return {name: value}


def wait_for(path, marker, process):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        try:
            if marker in path.read_text(encoding="utf-8", errors="replace"):
                return
        except (FileNotFoundError, PermissionError):
            pass  # The worker may be replacing status.json at this instant.
        if process.poll() is not None:
            break
        time.sleep(0.05)
    raise AssertionError(f"Missing {marker!r} in {path.read_text(encoding='utf-8', errors='replace')}")


def probe_worker(bundle, module, values, ready, edit, confirmation, *, artifacts=ARTIFACTS):
    state = artifacts / f"state-{module}"
    state.mkdir(exist_ok=True)
    settings = state / "settings.json"
    log = state / "worker.log"
    status = state / "status.json"
    write_json(settings, {"version": 1, "revision": "initial", "values": values})
    write_json(state / "preferences.json", {"logging": "mod"})
    worker = subprocess.Popen(
        [bundle / "runtime" / "Worker.exe", bundle / "modules" / f"{module}.dll", state],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        wait_for(log, ready, worker)
        write_json(settings, {"version": 1, "revision": "second", "values": values | edit})
        worker.stdin.write(b"reload stale\n")
        worker.stdin.flush()
        wait_for(log, "Settings revision was superseded", worker)
        wait_for(status, '"revision": "stale"', worker)
        assert json.loads(status.read_text(encoding="utf-8"))["state"] == "reload-failed"
        worker.stdin.write(b"reload second\n")
        worker.stdin.flush()
        wait_for(log, confirmation, worker)
        wait_for(status, '"revision": "second"', worker)
        assert json.loads(status.read_text(encoding="utf-8"))["state"] == "reloaded"
        worker.stdin.write(b"stop\n")
        worker.stdin.flush()
        assert worker.wait(12) == 0
    finally:
        if worker.poll() is None:
            worker.kill()
            worker.wait()
    assert "Worker stopped" in log.read_text(encoding="utf-8")
    print(f"Lifecycle passed for {module}")


def verify_logging(app, artifacts, module):
    state = artifacts / "logging-modes"
    state.mkdir()
    log = state / "worker.log"
    status = state / "status.json"
    write_json(state / "settings.json", {
        "version": 1, "revision": "current", "values": flatten(defaults(module["schema"])),
    })
    worker = subprocess.Popen(
        [app / "runtime" / "Worker.exe", app / "modules" / f'{module["id"]}.dll', state],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        wait_for(status, '"state": "ready"', worker)
        worker.stdin.write(b"reload off-before\n")
        worker.stdin.flush()
        wait_for(status, '"revision": "off-before"', worker)
        assert not log.exists(), "Off created a worker log"

        worker.stdin.write(b"logging errors\nreload current\n")
        worker.stdin.flush()
        wait_for(status, '"state": "reloaded"', worker)
        assert not log.exists(), "Errors only created a log on success"
        worker.stdin.write(b"reload errors-mode\n")
        worker.stdin.flush()
        wait_for(status, '"revision": "errors-mode"', worker)
        assert log.read_text(encoding="utf-8").splitlines() == [
            "Worker reload-failed Settings revision was superseded",
        ]

        worker.stdin.write(b"logging mod\nreload current\n")
        worker.stdin.flush()
        wait_for(status, '"state": "reloaded"', worker)
        assert "reloaded rule:" in log.read_text(encoding="utf-8")
        logged = log.read_bytes()
        worker.stdin.write(b"logging off\nreload off-after\n")
        worker.stdin.flush()
        wait_for(status, '"revision": "off-after"', worker)
        assert log.read_bytes() == logged, "Off changed an existing worker log"
        worker.stdin.write(b"stop\n")
        worker.stdin.flush()
        assert worker.wait(12) == 0
        assert log.read_bytes() == logged
    finally:
        if worker.poll() is None:
            worker.kill()
            worker.wait()
    print("Worker logging modes passed, including live switching and errors with logging Off")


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
        assert (app / f'{project["name"]}.exe').is_file()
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
    bundle = build(kit, artifacts, project)
    catalog_file = bundle / "app" / "resources" / "app-catalog.json"
    catalog = json.loads(catalog_file.read_text(encoding="utf-8"))
    assert catalog["groups"] == project["groups"] and catalog["tray"]["settingsIn"] == "tray-menu"
    assert not (bundle / "app" / "engine").exists(), "Tool mods don't need the engine"
    # A mod that uses Windstrap's API is built again without it for Windhawk.
    modules = {module["id"]: module for module in catalog["modules"]}
    assert "exportDllSha256" not in modules["header-lifecycle"]
    exported = digest(bundle.with_name("combined Windhawk") / "x64" / "tray-menu.dll")
    assert exported == modules["tray-menu"]["exportDllSha256"] != modules["tray-menu"]["dllSha256"]

    group = project["groups"][0]
    build(kit, artifacts, {**project, "groups": [{**group, "name": ""}], "backdrop": "missing.png"})
    catalog = json.loads(catalog_file.read_text(encoding="utf-8"))
    assert catalog["groups"][0]["name"] == "Combined module"
    assert "backdrop" not in catalog, "An app with a single entry has no Home page"

    picture, unsupported = artifacts / "Picture.PNG", artifacts / "picture.gif"
    for file in (picture, unsupported):
        file.write_bytes(b"any picture")
    separate = {**project, "groups": [], "tray": {**project["tray"], "items": [{"action": "quit"}]}}
    build(kit, artifacts, {**separate, "backdrop": str(picture)})
    shown = json.loads(catalog_file.read_text(encoding="utf-8"))["backdrop"]
    assert (bundle / "app" / shown).read_bytes() == picture.read_bytes()

    published = digest(catalog_file)
    for change, expected in (
        ({"groups": [{**group, "modules": ["tray-menu"]}]}, "Combine at least two modules"),
        ({"groups": [{**group, "modules": ["tray-menu", "missing"]}]}, "Combined module is not included"),
        ({"groups": [group, {**group, "id": "group:again"}]}, "A module can only be combined once"),
        ({"tray": {**project["tray"], "settingsIn": "header-lifecycle"}}, "doesn't open a tray menu"),
        ({"tray": {**project["tray"], "settingsAt": "middle"}}, "at the top or bottom"),
        ({**separate, "backdrop": str(unsupported)}, "must be a JPG or PNG"),
        ({**separate, "backdrop": "missing.png"}, "File not found: missing.png"),
        ({"icon": "missing.ico"}, "File not found: missing.ico"),
        ({"output": str(artifacts)}, "This folder already has other files"),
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
    """An injected mod is built for each architecture that it and the app support."""
    probe = (ROOT / "tests/fixtures/injected-probe.wh.cpp").read_text(encoding="utf-8")
    header = "// @version         1.0\n"
    machines = {"32": 0x14C, "64": 0x8664, "arm64": 0xAA64}
    cases = ((None, False, ["64", "32"]), (None, True, ["64", "32", "arm64"]), ("x86-64", True, ["64", "arm64"]), ("amd64", True, ["64"]), ("x86", True, ["32"]))

    def check(case):
        index, (declared, arm64, expected) = case
        folder = artifacts / f"arch-{index}"
        folder.mkdir()
        source = folder / "probe.wh.cpp"
        source.write_text(probe.replace(header, header + f"// @architecture    {declared}\n") if declared else probe, encoding="utf-8")
        bundle = build(kit, folder, {"version": 1, "appId": str(uuid.uuid4()), "name": "Architectures", "output": str(folder / "app"),
                                     "arm64": arm64, "exportWindhawk": True, "modules": [{"source": str(source)}]})
        module = json.loads((bundle / "app/resources/app-catalog.json").read_text(encoding="utf-8"))["modules"][0]
        assert sorted(module["libraries"]) == sorted(expected), module["libraries"]
        for name, expected_hash in module["libraries"].items():
            files = [bundle / "app/modules" / ("" if name == "64" else name) / "injected-probe.dll", bundle / "app/engine/1" / name / "windhawk.dll"]
            assert digest(files[0]) == expected_hash
            assert (folder / "app Windhawk" / {"32": "x86", "64": "x64", "arm64": "arm64"}[name] / "injected-probe.dll").is_file()
            for file in files:
                data = file.read_bytes()
                assert int.from_bytes(data[(pe := int.from_bytes(data[60:64], "little")) + 4:pe + 6], "little") == machines[name], file
        engines = {entry.name for entry in (bundle / "app/engine/1").iterdir() if entry.is_dir()}
        assert engines == {"64", *expected}, engines

    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        list(pool.map(check, enumerate(cases)))
    print("Injected mods were built for x64, x86, and ARM64 as their metadata and the project ask")


def verify_reference_mods(kit, artifacts):
    standard, catalog = verify_variants(kit, artifacts, ROOT / "examples" / "desktop-tools.json", "desktop-tools")
    mod = next(module for module in catalog["modules"] if module["id"] == "virtual-desktop-helper")
    values = flatten(defaults(mod["schema"]))
    for key in ("EnableSwitchDesktop", "EnableMoveWindow", "EnablePrevNextDesktop", "EnablePinWindow"):
        values[key] = False
    probe_worker(standard, mod["id"], values, "Hotkey thread ready", {"SwitchDesktopModifier": "ctrl"}, 'value="ctrl"',
                 artifacts=artifacts)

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
    assert module["workerLifecycle"] == "header" and "fr" in module["translations"]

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
    probe_worker(bundle / "app", module["id"], flatten(defaults(module["schema"])), "entry thread matches loader: 1",
                 {"General.Rules[0].Title": "updated"}, "reloaded rule: updated", artifacts=artifacts)
    state = artifacts / "state-header-lifecycle"
    log = (state / "worker.log").read_text(encoding="utf-8")
    order = [log.index(event) for event in ("fixture after init", "entry thread", "entry loop returned", "fixture before uninit", "fixture uninitialized")]
    assert order == sorted(order), log
    assert json.loads((state / "storage.json").read_text(encoding="utf-8"))["::wh_select_option::General.Device::first"] == "First device (online)"
    verify_logging(app, artifacts, module)
    invalid_tray = {"leftClick": "none", "rightClick": "menu", "items": [{"action": "toggle", "module": "missing"}]}
    build(kit, artifacts, {**fixture_project, "tray": invalid_tray}, "Select an included module")

    fixture_bytes = fixture.read_text(encoding="utf-8")
    good_catalog = digest(catalog_file)
    bad_source = artifacts / "invalid.wh.cpp"
    fixture_project["modules"][0]["source"] = str(bad_source)
    for changed, expected in (
        (fixture_bytes.replace("#! $min: 0", "#! $min: nope"), "$min"),
        (fixture_bytes.replace("@architecture    x86-64", "@architecture    x86"), "does not allow x64"),
        (fixture_bytes.replace("Wh_Log(L\"fixture uninitialized\");", "Wh_ApplyHookOperations();"), "Unsupported Windhawk API import"),
        (fixture_bytes.replace("#include <windhawk_tool_mod.h>", "#define WH_TOOL_MOD_HYBRID\n#include <windhawk_tool_mod.h>"), "Hybrid tool mods are not supported"),
    ):
        bad_source.write_text(changed, encoding="utf-8")
        build(kit, artifacts, fixture_project, expected)
        assert digest(catalog_file) == good_catalog
    print("Malformed settings, incompatible architecture, and unsupported API were rejected; last bundle stayed usable")
    verify_source_encoding(kit, artifacts, example, fixture)
    verify_combined(kit, artifacts)
    verify_architectures(kit, artifacts)
    if args.reference_mods:
        verify_reference_mods(kit, artifacts)


if __name__ == "__main__":
    main()
