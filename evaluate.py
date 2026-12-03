"""Measure how safe the selection is: inject small bugs and compare it with the full suite."""
import argparse
import ast
import contextlib
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

import tia

TIMEOUT = 120  # seconds for one pytest run; raise it for a slow suite
SWAPS = {ast.Gt: ast.LtE, ast.LtE: ast.Gt, ast.Lt: ast.GtE, ast.GtE: ast.Lt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq,
         ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is,
         ast.Add: ast.Sub, ast.Sub: ast.Add, ast.And: ast.Or, ast.Or: ast.And}


def points(tree):
    for name, function in tia.functions(tree):
        for node in (n for statement in function.body for n in ast.walk(statement)):
            if isinstance(node, ast.Compare) and type(node.ops[0]) in SWAPS:
                yield name, node
            elif isinstance(node, (ast.BinOp, ast.BoolOp)) and type(node.op) in SWAPS:
                yield name, node
            elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
                yield name, node


def mutants(source):
    """Yield (description, mutated source), one change at a time, inside functions only."""
    for index in range(len(list(points(ast.parse(source))))):
        tree = ast.parse(source)
        name, node = list(points(tree))[index]
        if isinstance(node, ast.Compare):
            node.ops[0] = SWAPS[type(node.ops[0])]()
        elif isinstance(node, ast.Constant):
            node.value = not node.value
        else:
            node.op = SWAPS[type(node.op)]()
        yield f"{name}:{node.lineno}", ast.unparse(tree)


def kill_tree(process):
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], check=False, capture_output=True)
    else:
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def detected(selection):
    """True when pytest fails, whatever the way: assertion, crash, broken import, endless loop."""
    targets = tia.arguments(selection)
    if targets is None:
        return False
    process = subprocess.Popen([sys.executable, "-m", "pytest", "-x", "-q", "--no-cov", "-p", "no:cacheprovider",
                                "--no-header", "--tb=no", *targets], start_new_session=os.name != "nt")
    try:
        return process.wait(TIMEOUT) != 0
    except subprocess.TimeoutExpired:
        kill_tree(process)
        return True


def evaluate(limit, seed):
    known = json.loads(tia.MAP.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        clone = Path(folder) / "clone"
        subprocess.run(["git", "clone", "-q", "-c", "core.longpaths=true", ".", str(clone)], check=True)
        shutil.copytree(tia.MAP.parent, clone / tia.MAP.parent)
        previous = os.environ.get("PYTHONPATH")
        os.environ["PYTHONPATH"] = str(clone)  # before any editable install of the original
        try:
            with contextlib.chdir(clone):
                subprocess.run(["git", "checkout", "-q", known["commit"]], check=True)
                return measure(known, limit, seed)
        finally:
            os.environ.pop("PYTHONPATH")
            if previous is not None:
                os.environ["PYTHONPATH"] = previous


def measure(known, limit, seed):
    if detected({"mode": "all"}):
        raise SystemExit("the suite fails in a clean clone: nothing can be measured")
    candidates = [(path, label, code) for path in sorted(known["files"])
                  for label, code in mutants(Path(path).read_text(encoding="utf-8-sig"))]
    sample = random.Random(seed).sample(candidates, min(limit, len(candidates)))
    shares, killed, caught, missed, fallbacks = [], 0, 0, [], 0
    for path, label, code in sample:
        file = Path(path)
        original = file.read_bytes()
        file.write_text(code, encoding="utf-8")
        selection = tia.select()
        fallbacks += selection["mode"] == "all"
        shares.append(1 if selection["mode"] == "all" else len(selection["tests"]) / len(known["tests"]))
        if detected({"mode": "all"}):
            killed += 1
            if selection["mode"] == "all" or detected(selection):
                caught += 1
            else:
                missed.append(f"{path}:{label}")
        file.write_bytes(original)
    if detected({"mode": "all"}):
        raise SystemExit("the suite now fails without any bug: the environment changed, the figures are worthless")
    return {"commit": known["commit"], "seed": seed, "tests": len(known["tests"]),
            "possible_mutants": len(candidates), "mutants": len(sample),
            "killed_by_full_suite": killed, "killed_by_selection": caught, "missed": missed,
            "ran_everything": fallbacks,
            "average_selected_pct": round(100 * sum(shares) / len(shares), 1) if shares else 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=60)
    parser.add_argument("--seed", type=int, default=1)
    options = parser.parse_args()
    report = json.dumps(evaluate(options.limit, options.seed), indent=1)
    Path(".tia/evaluation.json").write_text(report, encoding="utf-8")
    print(report)
