"""Run only the tests that a code change can affect, and run everything when that is not certain."""
import argparse
import ast
import fnmatch
import json
import os
import subprocess
import sys
from pathlib import Path

from coverage import CoverageData

MAP = Path(".tia/map.json")
IGNORED = ("*.md", "*.rst", "LICENSE", ".gitignore")
TEST_FILES = ("test_*.py", "*_test.py")
FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)


def git(*args):
    return subprocess.run(["git", "-c", "core.quotepath=off", *args], check=True,
                          capture_output=True, text=True, encoding="utf-8").stdout


def pytest(*args, **kwargs):
    return subprocess.run([sys.executable, "-m", "pytest", *args], check=False, **kwargs)


def matches(path, patterns):
    return any(fnmatch.fnmatch(Path(path).name, p) for p in patterns)


def functions(tree):
    """Yield (qualified name, node) for functions and methods. Nested functions belong to their parent."""
    def walk(body, prefix):
        for node in body:
            if isinstance(node, FUNCTION):
                yield prefix + node.name, node
            elif isinstance(node, ast.ClassDef):
                yield from walk(node.body, f"{prefix}{node.name}.")
    yield from walk(tree.body, "")


def split(source):
    """Return ({function: body}, everything else), both as text without comments or layout."""
    tree = ast.parse(source)
    bodies = {}
    for name, node in functions(tree):
        # Two functions with one name (property setters, overloads) share an entry.
        bodies[name] = bodies.get(name, "") + ast.dump(ast.Module(node.body, []))
        node.body = []
    return bodies, ast.dump(tree)


def record(source):
    if git("status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("uncommitted changes: commit first, the map must match a commit")
    MAP.parent.mkdir(exist_ok=True)
    (MAP.parent / ".gitignore").write_text("*\n", encoding="utf-8")
    data_file = MAP.parent / "coverage"
    data_file.unlink(missing_ok=True)
    done = pytest("-q", f"--cov={source}", "--cov-context=test", "--cov-report=",
                  env={**os.environ, "COVERAGE_FILE": str(data_file)})
    if done.returncode:
        raise SystemExit("the suite failed: a map recorded on a red suite is incomplete")

    data = CoverageData(str(data_file))
    data.read()
    files, covered = {}, set()
    for file in data.measured_files():
        path = Path(file)
        contexts = data.contexts_by_lineno(file)
        covered.update(c.split("|")[0] for cs in contexts.values() for c in cs if c)
        if path.suffix != ".py":  # compiled templates; any change to them runs everything
            continue
        entry = files.setdefault(path.resolve().relative_to(Path.cwd().resolve()).as_posix(), {})
        for name, node in functions(ast.parse(path.read_text(encoding="utf-8-sig"))):
            seen = {c for line in range(node.body[0].lineno, node.end_lineno + 1) for c in contexts.get(line, [])}
            # Import and fixtures run once but serve many tests: their code cannot be tied to one test.
            shared = any(not c or not c.endswith("|run") for c in seen)
            entry[name] = "all" if shared or entry.get(name) == "all" else sorted(
                {c.split("|")[0] for c in seen} | set(entry.get(name, [])))

    listed = pytest("--collect-only", "-q", "--no-cov", capture_output=True, text=True, encoding="utf-8").stdout
    tests = [line for line in listed.splitlines() if "::" in line]
    MAP.write_text(json.dumps({"commit": git("rev-parse", "HEAD").strip(), "source": Path(source).as_posix(),
                               "tests": tests, "untraced": sorted(set(tests) - covered), "files": files},
                              indent=1), encoding="utf-8")
    print(f"{len(tests)} tests mapped on {len(files)} files")


def everything(reason):
    return {"mode": "all", "tests": [], "reasons": [reason]}


def select():
    if not MAP.exists():
        return everything("no map: run `tia.py record` first")
    known = json.loads(MAP.read_text(encoding="utf-8"))
    try:
        changed = git("diff", "--name-only", "--no-renames", known["commit"]).splitlines()
    except subprocess.CalledProcessError:
        return everything(f"commit {known['commit'][:8]} of the map is not in this clone")
    changed += git("ls-files", "--others", "--exclude-standard").splitlines()

    tests, reasons = set(), []
    for path in changed:
        if matches(path, IGNORED):
            continue
        if matches(path, TEST_FILES):
            if Path(path).exists():
                tests.add(path)
                reasons.append(f"{path}: test file changed")
            continue
        if not path.endswith(".py") or not path.startswith(known["source"] + "/"):
            return everything(f"{path}: effect unknown")
        if path not in known["files"] or not Path(path).exists():
            return everything(f"{path}: added or deleted")
        try:
            old, old_rest = split(git("show", f"{known['commit']}:{path}"))
            new, new_rest = split(Path(path).read_text(encoding="utf-8-sig"))
        except SyntaxError:
            return everything(f"{path}: cannot be parsed")
        if old_rest != new_rest:
            return everything(f"{path}: code executed at import changed")
        for name in (n for n in old if old[n] != new[n]):
            users = known["files"][path].get(name, "all")
            if users == "all":
                return everything(f"{path}: {name} is used at import or by a fixture")
            tests.update(users, known["untraced"])
            reasons.append(f"{path}: {name} changed, {len(users)} test(s) ran it")
    whole = {t for t in tests if "::" not in t}
    return {"mode": "subset", "reasons": reasons,
            "tests": sorted(t for t in tests if t in whole or t.split("::")[0] not in whole)}


def arguments(selection):
    """Return the pytest arguments for a selection, or None when there is nothing to run."""
    if selection["mode"] == "all":
        return []
    if not selection["tests"]:
        return None
    listing = MAP.parent / "selected.txt"  # a file, because Windows limits the command line
    listing.write_text("\n".join(selection["tests"]), encoding="utf-8")
    return [f"@{listing}"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("record", help="run the whole suite and save the map").add_argument("--source", required=True)
    commands.add_parser("select", help="print the selection as JSON")
    commands.add_parser("run", help="run the selected tests")
    args = parser.parse_args()
    if args.command == "record":
        record(args.source)
        return 0
    selection = select()
    if args.command == "select":
        print(json.dumps(selection, indent=1))
        return 0
    print("\n".join(selection["reasons"]) or "no change that matters", flush=True)
    targets = arguments(selection)
    return 0 if targets is None else pytest(*targets).returncode


if __name__ == "__main__":
    sys.exit(main())
