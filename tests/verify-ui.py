"""Use the Bundler and the Settings window of generated apps through Windows UI Automation.

This shows real windows, and some scenarios use the mouse and the keyboard. Leave the PC alone while it runs.
"""

import argparse
import concurrent.futures
import contextlib
import faulthandler
import importlib
import importlib.util
import json
import os
import pathlib
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[1]
VENV = ROOT / "build" / "venv"
FAILURES = ROOT / "build" / "ui-failures"
WALKS = ROOT / "build" / "walks"
AREAS = ("settings", "advanced", "home", "bundler", "window")

if not importlib.util.find_spec("comtypes"):
    python = VENV / "Scripts" / "python.exe"
    if pathlib.Path(sys.prefix) != VENV and python.is_file() and (VENV / "Lib/site-packages/comtypes").is_dir():
        raise SystemExit(subprocess.run([python, *sys.argv]).returncode)
    raise SystemExit("verify-ui.py needs the Python package comtypes. Install it for this folder only:\n"
                     "  python -m venv build\\venv\n  build\\venv\\Scripts\\python -m pip install comtypes")

sys.path.insert(0, str(ROOT / "tests"))
from ui import driver, walk, windows_settings
from ui.apps import APPS
from ui.scenario import SCENARIOS, Scenario


class Run:
    """One run of the script. Scenarios get it as `run`, start programs with it, and never have to stop them."""

    def __init__(self, kit, folder, processes):
        self.kit, self.folder, self.processes = kit, folder, processes
        self.bundles, self.started = {}, []
        self.copied = None
        self.tasks = []  # Startup tasks that a scenario may create.
        self.settings = None  # Of Windows, while a scenario changes them.

    def bundle(self, name):
        folder = self.folder / name
        folder.mkdir()
        project = {"version": 1, "appId": str(uuid.uuid4()), "output": str(folder / "app")} | APPS[name](folder)
        self.bundles[name] = driver.pipeline.build(self.kit, folder, project), project["name"]

    def app(self, name, *arguments, clean=True, files=None, catalog=None):
        """Start an app of apps.py. It starts with nothing saved, unless clean is False. `files` are JSON values or text to put in its data folder first, and `arguments` its command line.

        `catalog` is a function that changes what the Bundler wrote about the app, for this start only.
        """
        bundle, title = self.bundles[name]
        data = bundle / "data"
        resources = driver.pipeline.app_folder(bundle) / "resources"
        written = resources / "app-catalog.json"
        original = resources / "app-catalog.original.json"
        if not original.exists():
            shutil.copy(written, original)
        described = json.loads(original.read_text(encoding="utf-8"))
        if catalog:
            catalog(described)
        driver.pipeline.write_json(written, described)
        if clean and data.exists():
            driver.until("the earlier app's data to be free", lambda: shutil.rmtree(data) or True, 10)
        for file, value in (files or {}).items():
            (data / file).parent.mkdir(parents=True, exist_ok=True)
            (data / file).write_text(value, encoding="utf-8") if isinstance(value, str) else driver.pipeline.write_json(data / file, value)
        app = driver.App(bundle, title, *arguments)
        self.started.append(app)
        return app

    def project(self, name, **values):
        """Write a project file for the Bundler, in a new folder."""
        file = pathlib.Path(tempfile.mkdtemp(prefix="project-", dir=self.folder)) / f"{name}.json"
        driver.pipeline.write_json(file, {"version": 1, "appId": str(uuid.uuid4()), "name": name, "customName": True, "customOutput": True,
                                          "output": str(file.parent / "out"), "modules": []} | values)
        return file

    def bundler(self, file=None, **environment):
        """Start the Bundler with a project file, or with its last project. It is a copy with its own data folder."""
        bundler = driver.Bundler(self.bundler_kit(), file, environment)
        self.started.append(bundler)
        return bundler

    def bundler_kit(self):
        if not self.copied:
            self.copied = driver.copy_kit(self.kit, self.folder / "kit")
        return self.copied

    def saved_projects(self, *names, **values):
        """Give the Bundler these projects and no others. Returns their files. A Bundler without a project file opens the first one."""
        data = self.bundler_kit() / "data"
        if data.exists():
            driver.until("the earlier projects to be free", lambda: shutil.rmtree(data) or True, 10)
        data.mkdir()
        files = [data / f"project-{uuid.uuid4()}.json" for _ in names]
        for file, name in zip(files, names):
            driver.pipeline.write_json(file, {"version": 1, "appId": file.stem.removeprefix("project-"), "name": name, "customName": True, "modules": []} | values)
        if files:
            driver.pipeline.write_json(data / "window.json", {"profile": files[0].name})
        return files

    def program(self, executable, name):
        """Start a harmless program under another name, for modules to load into."""
        file = self.folder / name
        if not file.exists():
            shutil.copy(executable, file)
        process = subprocess.Popen([file, "/k"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        return process

    def startup_task(self, title):
        """The name of an app's startup task, which is removed after the scenario in any case. Fails if Windows wouldn't let the app create it without a prompt."""
        name = f"\\Windstrap\\{title} for {os.environ['USERNAME']}"
        assert driver.task(name) is None, f"The task {name} is there already. Turn off Startup in that app first"
        probe = f"\\Windstrap\\verify-ui for {os.environ['USERNAME']}"
        self.tasks += [probe, name]
        definition = pathlib.Path(tempfile.mkdtemp(prefix="task-", dir=self.folder)) / "task.xml"
        definition.write_text(driver.TASK.format(user=f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}"), encoding="utf-16")
        created = subprocess.run(["schtasks", "/create", "/tn", probe, "/xml", definition], capture_output=True)
        assert not created.returncode, f"Windows doesn't allow a startup task here, so the app would show a prompt: {created.stderr}"
        return name

    def remove_tasks(self):
        for name in self.tasks:
            subprocess.run(["schtasks", "/delete", "/tn", name, "/f"], capture_output=True, timeout=20)
        self.tasks.clear()

    def change_windows(self, **values):
        """Change the theme or the text size of Windows until the scenario ends: apps_light, taskbar_light, text_size. Only the windows of the test are told.

        The user's own settings come back in any case. See windows_settings.py.
        """
        self.settings = self.settings or windows_settings.WindowsSettings()
        self.settings.change(**values)
        for pid in self.processes.running():
            for window in driver.runtime.windows(pid):
                windows_settings.announce(window)

    def restore_windows(self):
        if self.settings:
            settings, self.settings = self.settings, None
            settings.restore()

    def evidence(self, scenario, error):
        folder = FAILURES / f"{scenario.area}-{scenario.name}"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        (folder / "error.txt").write_text(error, encoding="utf-8")
        (folder / "input.txt").write_text("\n".join(driver.witness.lines), encoding="utf-8")
        for pid in self.processes.running():
            for index, handle in enumerate(driver.runtime.windows(pid)):
                if not driver.user32.IsWindowVisible(driver.C.c_void_p(handle)):
                    continue
                file = folder / f"{pid}-{index}"
                with contextlib.suppress(Exception):
                    driver.in_time("a picture", lambda: driver.save_picture(handle, file.with_suffix(".png")))
                with contextlib.suppress(Exception):
                    window = driver.Window(pid, handle)
                    window.roots = lambda: [driver.uia.ElementFromHandle(handle)]
                    file.with_suffix(".txt").write_text(driver.in_time("the UI tree", lambda: driver.describe(window), 10), encoding="utf-8")
        for bundle, _ in self.bundles.values():
            for file in (bundle / "data").rglob("*"):
                if file.suffix in (".json", ".txt") and "engine" not in file.parts:
                    with contextlib.suppress(OSError):
                        copy = folder / "data" / bundle.parent.name / file.relative_to(bundle / "data")
                        copy.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy(file, copy)
        return folder

    def finish(self):
        """Stop what the scenario started."""
        self.restore_windows()
        self.remove_tasks()
        self.started.clear()
        left = self.processes.stop_all()
        assert not left, f"These processes can't be stopped: {left}"
        driver.real_input.restore()


def give_up(run, reason):
    """End everything, whatever the other threads are doing."""
    print(f"FAIL {reason}. What it was doing:", flush=True)
    faulthandler.dump_traceback(all_threads=True)
    run.remove_tasks()
    run.processes.stop_all()
    shutil.rmtree(run.folder, ignore_errors=True)
    if not run.processes.stop_all():  # Another thread may have started something meanwhile.
        run.processes.limit(0)  # See main().
    os._exit(3)


def perform(run, scenario):
    """Run a scenario. Returns what went wrong and where the evidence is, or None."""
    result = []

    def work():
        driver.comtypes.CoInitializeEx(0)
        try:
            scenario.run(run)
            result.append(None)
        except BaseException as error:  # A scenario that ends early in any way has failed.
            result.append(error)
    shutil.rmtree(FAILURES / f"{scenario.area}-{scenario.name}", ignore_errors=True)  # From an earlier run
    driver.deadline = time.monotonic() + scenario.limit
    driver.witness.lines = []
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(scenario.limit + 15)
    if result and not result[0]:
        return None
    if result:
        error, details = result[0], "".join(traceback.format_exception(result[0]))
        steps = traceback.extract_tb(error.__traceback__)
    else:  # A call into another program doesn't return. It does once that program is gone.
        steps = traceback.extract_stack(sys._current_frames()[thread.ident])
        error, details = "This step never returned", "".join(traceback.format_list(steps))
    evidence = run.evidence(scenario, details)
    run.processes.stop_all()
    thread.join(20)
    if thread.is_alive():
        give_up(run, f"{scenario.area}/{scenario.name} can't be ended")
    own = [step for step in steps if pathlib.Path(step.filename).stem in AREAS]
    where = f"{pathlib.Path(own[-1].filename).name}:{own[-1].lineno}: {own[-1].line}" if own else "see error.txt"
    return f"    {where}\n    {error}\n    {evidence}"


def walk_scenario(kind, label, steps):
    """The steps of a walk as a scenario. What it did is noted in build\\walks, also if the run ends early."""
    WALKS.mkdir(parents=True, exist_ok=True)
    log = WALKS / f"{kind.name}-{label}.txt"
    log.write_text("", encoding="utf-8")

    def note(line):
        with log.open("a", encoding="utf-8") as file:
            file.write(line + "\n")
    return Scenario("walk", f"{kind.name}-{label}", walk.walk(kind, steps, note), kind.apps, 120 + 12 * len(steps))


def shorten_walk(run, kind, label, steps, reached):
    """Leave out steps of a walk while it still breaks the same rule. Writes down what is left, for --steps."""
    def failure(steps):
        outcome = perform(run, walk_scenario(kind, f"{label}-shorter", steps))
        driver.deadline = None
        run.finish()
        return re.search(r"Rule (\d)", outcome)[1] if outcome and "Rule " in outcome else None
    steps = steps[:reached]
    if not (rule := failure(steps)):
        return "    It passes when it is repeated up to that step"

    def fails(part):
        left = walk.possible(kind, part)
        print(f"    {len(left)} steps", flush=True)
        return len(left) < len(steps) and failure(left) == rule
    least = walk.possible(kind, walk.shorten(steps, fails))
    file = WALKS / f"{kind.name}-{label}.json"
    file.write_text(json.dumps(least, ensure_ascii=False, indent=1), encoding="utf-8")
    return "\n".join([f"    Fewest steps, also in {file}:", *(f"      {name} {json.dumps(choice, ensure_ascii=False)}" for name, choice in least)])


def walks(args):
    """The walks that were asked for, as (kind, label, steps)."""
    kind = importlib.import_module(f"ui.walk_{args.walk}")
    if args.steps:
        return [(kind, args.steps.stem, json.loads(args.steps.read_text(encoding="utf-8")))]
    first = random.randrange(100000) if args.seed is None else args.seed
    print(f"Seeds {first} to {first + args.seeds - 1}, {args.actions} actions each", flush=True)
    return [(kind, f"seed-{seed}", walk.plan(kind, seed, args.actions)) for seed in range(first, first + args.seeds)]


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kit", nargs="?", type=pathlib.Path, default=ROOT / "dist" / "Windstrap")
    parser.add_argument("--only", action="append", metavar="AREA[/NAME]", help=f"run one area ({', '.join(AREAS)}) or scenario. Can be repeated")
    parser.add_argument("--list", action="store_true", help="list the scenarios instead of running them")
    parser.add_argument("--limit", type=int, default=2700, help="seconds after which the whole run is ended (default: 2700)")
    parser.add_argument("--keep", action="store_true", help="keep the bundled apps in build\\ui-*")
    parser.add_argument("--walk", choices=("settings", "bundler"), help="take random actions in this window instead of running scenarios. See walk.py")
    parser.add_argument("--seed", type=int, help="the first seed of the walks. The same seed gives the same actions (default: a random one)")
    parser.add_argument("--seeds", type=int, default=1, help="how many walks to take, each with the next seed (default: 1)")
    parser.add_argument("--actions", type=int, default=200, help="how many actions a walk has (default: 200)")
    parser.add_argument("--steps", type=pathlib.Path, help="take the steps in this file, which --shorten wrote")
    parser.add_argument("--shorten", action="store_true", help="repeat a walk that failed with fewer steps, until none can be left out")
    parser.add_argument("--plan", action="store_true", help="print the steps instead of taking them")
    args = parser.parse_args()

    names = lambda scenario: (scenario.area, f"{scenario.area}/{scenario.name}")
    if unknown := [only for only in args.only or [] if not any(only in names(scenario) for scenario in SCENARIOS)]:
        parser.error(f"no scenario matches {', '.join(unknown)}. See --list")
    chosen = [scenario for scenario in SCENARIOS if not args.only or set(args.only) & set(names(scenario))]
    if args.list:
        for scenario in chosen:
            print(f"{scenario.area}/{scenario.name}  {(scenario.run.__doc__ or '').strip().splitlines()[0] if scenario.run.__doc__ else ''}")
        return 0
    planned = {}
    if args.walk:
        planned = {f"walk/{kind.name}-{label}": (kind, label, steps) for kind, label, steps in walks(args)}
        if args.plan:
            for label, (_, _, steps) in planned.items():
                print(label, *(f"{name} {json.dumps(choice, ensure_ascii=False)}" for name, choice in steps), sep="\n")
            return 0
        chosen = [walk_scenario(*how) for how in planned.values()]
    kit = args.kit.resolve()
    if not (kit / "app" / "Bundle.exe").is_file():
        parser.error(f"build Windstrap first; could not find {kit / 'app' / 'Bundle.exe'}")
    if not driver.has_desktop():
        print("FAIL This needs a desktop that is unlocked and in use by this session. Nothing was tested.")
        return 2

    (ROOT / "build").mkdir(exist_ok=True)
    windows_settings.recover()
    processes = driver.Processes()
    folder = pathlib.Path(tempfile.mkdtemp(prefix="ui-", dir=ROOT / "build")).resolve()
    run = Run(kit, folder, processes)
    watchdog = threading.Timer(args.limit, give_up, (run, f"The run took more than {args.limit} s"))
    watchdog.daemon = True
    watchdog.start()
    began, failed = time.monotonic(), []
    try:
        needed = list(dict.fromkeys(name for scenario in chosen for name in scenario.apps))
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            list(pool.map(run.bundle, needed))
        print(f"Bundled {len(needed)} apps in {time.monotonic() - began:.0f} s", flush=True)
        for scenario in chosen:
            label, start = f"{scenario.area}/{scenario.name}", time.monotonic()
            problem = perform(run, scenario)
            print(f"{'FAIL' if problem else 'PASS'} {label} ({time.monotonic() - start:.1f} s)", *filter(None, [problem]), sep="\n", flush=True)
            if problem:
                failed.append(label)
            driver.deadline = None
            run.finish()
            if problem and args.shorten and (reached := re.search(r"(?:after|in) step (\d+):", problem)):
                print(shorten_walk(run, *planned[label], int(reached[1])), flush=True)
    finally:
        run.restore_windows()
        run.remove_tasks()
        processes.stop_all()
        processes.limit(0)  # Otherwise closing the job would end this process before it returns its result.
        if not args.keep:
            shutil.rmtree(folder, ignore_errors=True)
    print(f"{len(chosen) - len(failed)} of {len(chosen)} {'walks' if args.walk else 'scenarios'} passed in {time.monotonic() - began:.0f} s")
    if failed:
        print("Failed: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
