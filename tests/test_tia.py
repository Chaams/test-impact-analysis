import contextlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import tia

SHOP = '''RATE = 0.19


def price(net):
    return net * (1 + RATE)


def stock(quantity):
    return quantity > 0


def at_import():
    return 1


READY = at_import()


class Cart:
    def total(self, items):
        return sum(price(i) for i in items)
'''
TESTS = '''import pytest
from shop import Cart, price, stock


def test_price():
    assert price(100) == pytest.approx(119)


def test_stock():
    assert stock(1)


def test_cart():
    assert Cart().total([100]) == pytest.approx(119)


def test_nothing_from_shop():
    assert True
'''
ALWAYS = "tests/test_shop.py::test_nothing_from_shop"


def git(repo, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   cwd=repo, check=True, capture_output=True)


@pytest.fixture(scope="session")
def recorded(tmp_path_factory):
    """Recording runs pytest twice, so it happens once and each test works on a copy."""
    root = tmp_path_factory.mktemp("recorded")
    (root / "shop").mkdir()
    (root / "tests").mkdir()
    (root / "shop/__init__.py").write_text(SHOP, encoding="utf-8")
    (root / "tests/test_shop.py").write_text(TESTS, encoding="utf-8")
    (root / "README.md").write_text("shop", encoding="utf-8")
    (root / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n", encoding="utf-8")
    (root / "pytest.ini").write_text("[pytest]\npythonpath = .\n", encoding="utf-8")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    with contextlib.chdir(root):
        tia.record("shop")
    return root


@pytest.fixture
def repo(recorded, tmp_path, monkeypatch):
    copy = shutil.copytree(recorded, tmp_path / "repo")
    monkeypatch.chdir(copy)
    return copy


def edit(repo, old, new, path="shop/__init__.py"):
    file = repo / path
    text = file.read_text(encoding="utf-8")
    assert old in text
    file.write_text(text.replace(old, new, 1), encoding="utf-8")


def names(selection):
    return {t.split("::")[-1] for t in selection["tests"]}


def test_no_change_selects_nothing(repo):
    assert tia.select() == {"mode": "subset", "tests": [], "reasons": []}


def test_changed_function_selects_the_tests_that_ran_it(repo):
    edit(repo, "quantity > 0", "quantity >= 0")
    selection = tia.select()
    assert selection["mode"] == "subset"
    assert names(selection) == {"test_stock", "test_nothing_from_shop"}


def test_indirect_callers_are_selected(repo):
    edit(repo, "net * (1 + RATE)", "net + net * RATE")
    assert names(tia.select()) == {"test_price", "test_cart", "test_nothing_from_shop"}


def test_test_without_recorded_coverage_is_always_kept(repo):
    edit(repo, "quantity > 0", "quantity >= 0")
    assert ALWAYS in tia.select()["tests"]


@pytest.mark.parametrize("old,new", [
    ("RATE = 0.19", "RATE = 0.20"),                       # module constant
    ("def stock(quantity)", "def stock(quantity=1)"),     # default evaluated at import
    ("return 1\n", "return 2\n"),                         # function called during import
    ("class Cart:", "def extra():\n    pass\n\n\nclass Cart:"),
])
def test_import_time_changes_run_everything(repo, old, new):
    edit(repo, old, new)
    assert tia.select()["mode"] == "all"


def test_comment_only_change_selects_nothing(repo):
    edit(repo, "    return quantity > 0", "    # in stock?\n    return quantity > 0")
    assert tia.select()["tests"] == []


def test_docs_are_ignored_but_config_is_not(repo):
    edit(repo, "shop", "docs", "README.md")
    assert tia.select()["tests"] == []
    edit(repo, "pythonpath = .", "pythonpath = . src", "pytest.ini")
    assert tia.select()["mode"] == "all"


def test_changed_test_file_runs_whole(repo):
    edit(repo, "assert stock(1)", "assert stock(2)", "tests/test_shop.py")
    assert tia.select()["tests"] == ["tests/test_shop.py"]


def test_new_untracked_test_file_runs(repo):
    (repo / "tests/test_new.py").write_text("def test_x(): pass\n", encoding="utf-8")
    assert tia.select()["tests"] == ["tests/test_new.py"]


def test_deleted_test_file_is_not_passed_to_pytest(repo):
    (repo / "tests/test_shop.py").unlink()
    assert tia.select()["tests"] == []


def test_deleted_source_runs_everything(repo):
    (repo / "shop/__init__.py").unlink()
    assert tia.select()["mode"] == "all"


def test_syntax_error_runs_everything(repo):
    edit(repo, "return quantity > 0", "return quantity >")
    assert tia.select()["mode"] == "all"


def test_code_used_by_a_fixture_runs_everything(repo):
    # A shared fixture is recorded under the first test that asked for it only.
    (repo / "tests/test_shop.py").write_text(
        "import pytest\nfrom shop import stock\n\n@pytest.fixture(scope='module')\ndef s():\n    return stock(1)\n\n"
        "def test_a(s):\n    assert s\n\ndef test_b(s):\n    assert s\n", encoding="utf-8")
    git(repo, "commit", "-qam", "fixture")
    tia.record("shop")
    edit(repo, "quantity > 0", "quantity >= 0")
    assert tia.select()["mode"] == "all"


def test_without_a_map_everything_runs(repo):
    (repo / ".tia/map.json").unlink()
    assert tia.select()["mode"] == "all"


def test_record_refuses_a_dirty_tree(repo):
    edit(repo, "quantity > 0", "quantity >= 0")
    with pytest.raises(SystemExit, match="uncommitted"):
        tia.record("shop")


def test_record_refuses_a_red_suite(repo):
    edit(repo, "quantity > 0", "quantity > 5")
    git(repo, "commit", "-qam", "bug")
    with pytest.raises(SystemExit, match="failed"):
        tia.record("shop")


def test_run_fails_when_a_selected_test_fails(repo):
    edit(repo, "quantity > 0", "quantity > 5")
    done = subprocess.run([sys.executable, str(Path(tia.__file__)), "run"], cwd=repo, capture_output=True, text=True)
    assert done.returncode == 1
    assert "1 failed, 1 passed" in done.stdout


def test_compiled_templates_in_the_coverage_data_are_skipped(repo):
    # Found on Qistas: Jinja compiles templates under their .html file name.
    (repo / "shop/page.html").write_text("<p>·</p>", encoding="utf-8")
    (repo / "tests/test_page.py").write_text(
        "from pathlib import Path\nimport shop\n\ndef test_page():\n"
        "    page = Path(shop.__file__).with_name('page.html')\n"
        "    exec(compile('x = 1', str(page), 'exec'))\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "page")
    tia.record("shop")
    edit(repo, "quantity > 0", "quantity >= 0")
    assert "test_stock" in names(tia.select())
    edit(repo, "<p>", "<b>", "shop/page.html")
    assert tia.select()["mode"] == "all"
