"""Bundle every mod in a folder, such as a copy of Windhawk's collection, and list the ones that can't be.

The whole collection takes a while. Name some mods to check only those. Nothing that is built gets run.
"""

import argparse
import collections
import concurrent.futures
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mods", type=pathlib.Path, help="the folder with the .wh.cpp files")
    parser.add_argument("names", nargs="*", help="only these mods, such as taskbar-* (default: all)")
    parser.add_argument("--kit", type=pathlib.Path, default=ROOT / "dist" / "Windstrap")
    parser.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    args = parser.parse_args()
    sources = sorted({file for name in args.names or ["*"] for file in args.mods.resolve().glob(f"{name}.wh.cpp")})
    if not sources:
        parser.error("no mods were found")

    # The Windows App SDK is most of an app and doesn't matter here, so use a copy of Windstrap without it.
    folder = pathlib.Path(tempfile.mkdtemp(prefix="windstrap-mods-")).resolve()
    kit, app = folder / "kit", args.kit.resolve() / "app"
    for name in ("authoring", "runtime", "engine"):
        shutil.copytree(app / name, kit / name)
    (kit / "templates" / "standard").mkdir(parents=True)
    for name in ("Launcher.exe", "Launcher.pri"):
        shutil.copy(app / "templates" / "standard" / name, kit / "templates" / "standard")
    shutil.copy(app / "Bundle.exe", kit)

    def check(source):
        work = folder / source.name.removesuffix(".wh.cpp")
        work.mkdir()
        project = {"version": 1, "appId": str(uuid.uuid4()), "name": "Check", "output": str(work / "app"), "modules": [{"source": str(source)}]}
        (work / "project.json").write_text(json.dumps(project), encoding="utf-8")
        built = subprocess.run([kit / "Bundle.exe", work / "project.json"], capture_output=True, encoding="utf-8", errors="replace")
        if not built.returncode:
            shutil.rmtree(work)
            return None
        return built.stderr.strip().removeprefix(f"{source.name}: ")

    failures = collections.defaultdict(list)
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        for done, (source, error) in enumerate(zip(sources, pool.map(check, sources)), 1):
            if error:
                reason, _, log = error.partition("\nBuild log: ")
                failures[reason].append((source.name.removesuffix(".wh.cpp"), log))
            if done % 50 == 0:
                print(f"{done} of {len(sources)}", flush=True)
    failed = sum(map(len, failures.values()))
    for reason, mods in sorted(failures.items(), key=lambda item: -len(item[1])):
        print(f"\n{reason}")
        for name, log in mods:
            print(f"  {name}  {log}")
    print(f"\n{len(sources) - failed} of {len(sources)} mods can be bundled")
    if not failed:
        shutil.rmtree(folder)
    raise SystemExit(bool(failed))


if __name__ == "__main__":
    main()
