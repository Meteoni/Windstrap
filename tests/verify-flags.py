"""Compare the compiler flags in src/authoring.cpp with those in Windhawk's flags.rs, and check the list of files in UPDATING-WINDHAWK.md."""

import argparse
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]

# Windhawk reads the source from standard input, names the target separately, and keeps a precompiled header.
ONLY_WINDHAWK = {"-", "-x", "-target", "-include-pch"}
# Windstrap links the C++ library into the mod and finds headers beside the original source. It only looks for -g and -g0.
ONLY_WINDSTRAP = {"-g", "-g0", "-lkernel32", "--driver-mode=g++", "-fuse-ld=lld", "-stdlib=libc++", "-static", "-I", "-iquote", "-DWINDSTRAP=1"}


def body(text, start, end):
    begin = text.index(start)
    return text[begin:text.index(end, begin)]


def flags(code):
    """Every flag in the code's string literals, without the values that are filled in at run time."""
    literals = re.findall(r'"((?:[^"\\]|\\.)*)"', code)
    return {re.sub(r'(=)(?:L\\"|\{).*$|(?<=WINDHAWK_VERSION=).*$', r"\1", literal) for literal in literals if literal.startswith("-")}


def compatibility(code, statement):
    """The extra flags of each mod version that needs them."""
    found = {}
    for part in re.split(statement, code)[1:]:
        literals = re.findall(r'"((?:[^"\\]|\\.)*)"', part.split("}\n" if statement == r"\bif\b" else "\n")[0])
        for key in (literal for literal in literals if r"\n" in literal):
            found.setdefault(key, []).extend(literal for literal in literals if r"\n" not in literal)
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("windhawk", nargs="?", type=pathlib.Path, help="Windhawk's source, by default the pinned one in build/deps")
    header = (ROOT / "src/authoring.hpp").read_text(encoding="utf-8")
    pinned = dict(re.findall(r'(upstream_\w+) = "([^"]+)"', header))
    source = parser.parse_args().windhawk or ROOT / "build/deps" / f"windhawk-{pinned['upstream_commit']}"
    upstream = (source / "src/windhawk-core/core/src/services/compiler/flags.rs").read_text(encoding="utf-8")
    windhawk = "\n".join(line for line in upstream[:upstream.index("#[cfg(test)]")].splitlines() if not line.lstrip().startswith("//"))
    windstrap = body((ROOT / "src/authoring.cpp").read_text(encoding="utf-8"), "std::vector<std::wstring> args{", "\n}\n")

    constants = windhawk[:windhawk.index("fn requests_debug_info")]
    theirs = flags(constants) | flags(body(windhawk, "fn wh_macro_defines", "\n}\n")) | flags(body(windhawk, "fn build_compile_args", "\n}\n"))
    theirs |= flags(body(windhawk, "fn backward_compatibility_flags", "\n}\n"))
    ours = flags(windstrap)
    major, minor, patch = re.match(r"(\d+)\.(\d+)\.(\d+)", pinned["upstream_tag"]).groups()
    problems = [f"Only in Windhawk: {flag}" for flag in sorted(theirs - ours - ONLY_WINDHAWK)]
    problems += [f"Only in Windstrap: {flag}" for flag in sorted(ours - theirs - ONLY_WINDSTRAP)]
    version = f"-DWH_WINDHAWK_VERSION=0x{int(major):02x}{int(minor):02x}{int(patch):02x}00"
    if version not in windstrap:
        problems.append(f"Expected {version}")
    upstream_mods = compatibility(body(windhawk, "fn backward_compatibility_flags", "\n}\n"), r"\bif\b")
    bundled_mods = compatibility(windstrap, r"\n    if \(identity")
    for key in sorted(upstream_mods.keys() | bundled_mods.keys()):
        if upstream_mods.get(key) != bundled_mods.get(key):
            problems.append(f"{key}: Windhawk adds {upstream_mods.get(key)}, Windstrap adds {bundled_mods.get(key)}")
    assert len(theirs) > 15 and upstream_mods, "flags.rs has changed. Update this check"
    if problems:
        raise SystemExit("The compiler flags differ from Windhawk's:\n" + "\n".join(problems))
    print(f"{len(theirs)} compiler flags and the extra flags of {len(upstream_mods)} mod versions match Windhawk's")
    listed = re.findall(r"`([^`]+)`", "\n".join(re.findall(r"^\| .*`windhawk.*$", (ROOT / "UPDATING-WINDHAWK.md").read_text(encoding="utf-8"), re.M)))
    missing = [file for file in listed if "/" in file and not any((folder / file).is_file() for folder in (source / "src", ROOT))]
    assert len(listed) > 40 and not missing, f"UPDATING-WINDHAWK.md names files that aren't there: {missing}"


if __name__ == "__main__":
    main()
