import ast
import time

import pytest

import evaluate
from test_tia import recorded, repo  # noqa: F401


@pytest.mark.parametrize("before,after", [
    ("return a > 1", "return a <= 1"),
    ("return a == 1", "return a != 1"),
    ("return a + 1", "return a - 1"),
    ("if a and b:\n        return 1", "if a or b:\n        return 1"),
    ("return True", "return False"),
])
def test_each_mutation_changes_one_operator(before, after):
    source = f"def f(a, b):\n    {before}\n"
    mutants = list(evaluate.mutants(source))
    assert len(mutants) == 1
    assert ast.dump(ast.parse(mutants[0][1])) == ast.dump(ast.parse(f"def f(a, b):\n    {after}\n"))


def test_module_level_code_is_not_mutated():
    assert list(evaluate.mutants("A = 1 + 1\n")) == []


def test_evaluation_on_a_small_repo(repo):  # noqa: F811
    result = evaluate.evaluate(limit=10, seed=1)
    # stock: ">" ; price: "*" is left alone, "+" is mutated
    assert result["mutants"] == 2
    assert result["killed_by_full_suite"] == 2
    assert result["killed_by_selection"] == 2
    assert result["missed"] == []
    assert 0 < result["average_selected_pct"] < 100


def test_no_figure_when_the_environment_breaks_during_the_run(repo, monkeypatch):  # noqa: F811
    # Happened on Qistas: another program took the port one test needs, and every mutant looked "detected".
    answers = iter([False])
    monkeypatch.setattr(evaluate, "detected", lambda selection: next(answers, True))
    with pytest.raises(SystemExit, match="without any bug"):
        evaluate.evaluate(limit=10, seed=1)


def test_endless_loop_counts_as_detected_and_leaves_no_process(repo, monkeypatch):  # noqa: F811
    # Happened on Qistas: a flipped comparison made a retry loop endless.
    (repo / "tests/test_shop.py").write_text(
        "import subprocess, sys, time\n\ndef test_loop():\n"
        "    subprocess.run([sys.executable, '-c', \"import time; time.sleep(12); open('alive', 'w')\"])\n",
        encoding="utf-8")
    monkeypatch.setattr(evaluate, "TIMEOUT", 6)
    start = time.monotonic()
    assert evaluate.detected({"mode": "all"})
    assert time.monotonic() - start < 11
    time.sleep(10)
    assert not (repo / "alive").exists()
