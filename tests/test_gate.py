"""The gate: what the jobs have made lands only if the user's tests pass with all of it together."""
import json
import os
import signal
import sys
import threading
import time
import venv
from pathlib import Path

import pytest

import laststand
from conftest import QUIET, clean, only_checkout, patch_of, picture, records, report, sh, until, write
from laststand import WINDOWS, Result, Task, execute, parse_budget, scan
from test_parallel import Team, edits, reports, statuses

PYTHON = f'"{sys.executable}"'
# A test suite of the user's: every *.py below src has to compile, and a file must not say what `never.txt` forbids.
CHECK = """import pathlib, sys
for f in sorted(pathlib.Path("src").rglob("*.py")):
    compile(f.read_text(encoding="utf-8"), str(f), "exec")
for line in pathlib.Path("never.txt").read_text(encoding="utf-8").splitlines():
    name, text = line.split(" ", 1)
    if text in pathlib.Path(name).read_text(encoding="utf-8"):
        sys.exit("FAILED " + line)
print("all well")
"""


@pytest.fixture
def tested(repo):
    """A repository with such a suite, and the command that runs it."""
    write(repo, "tests/check.py", CHECK)
    write(repo, "never.txt", "src/beta.py broken\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "suite")
    return repo


SUITE = f"{PYTHON} tests/check.py"


def run(root, calib, tasks, workers=1, test=SUITE, budget="2M", **options):
    s = scan(root)
    s.test = test
    return execute(s, tasks, parse_budget(budget), calib, "", ["opus"], workers=workers, **{**QUIET, **options})


def verdicts(r):
    return {j["title"]: j["verdict"] for j in r["jobs"]}


def heard():
    """What a run says, and the function that takes it in."""
    lines = []
    return lines, lambda text="": lines.append(text)


def no_session(folder, prompt, live):
    raise AssertionError("nothing may be spent")


# ------------------------------------------------------------ it proves itself first

def test_tests_that_fail_before_any_job_stop_the_run(tested, calib, monkeypatch):
    """They could not tell good work from bad."""
    write(tested, "never.txt", "src/beta.py def f0\n")
    sh(tested, "commit", "-q", "-a", "-m", "red")
    team, (said, say) = Team(monkeypatch, work=no_session), heard()
    r = run(tested, calib, edits("a") + reports(1), say=say)
    assert r["exit"] == 2 and r["stop"] == "needs setup: the tests fail on your last commit (exit code 1)"
    assert not r["jobs"] and not team.together and r["spent"] == 0
    assert "FAILED src/beta.py def f0" in "\n".join(said) and only_checkout(tested)


@pytest.mark.parametrize("command", [f'{PYTHON} -c "pass"', f"{SUITE} || exit 0"])
def test_tests_that_do_not_notice_broken_code_stop_the_run(tested, calib, monkeypatch, command):
    Team(monkeypatch, work=no_session)
    before = picture(tested)
    r = run(tested, calib, edits("a"), test=command)
    assert r["exit"] == 2 and r["stop"].startswith("needs setup: the tests pass even with broken code")
    assert not r["jobs"] and picture(tested) == before


def test_a_broken_configuration_proves_nothing(tested, calib, monkeypatch):
    """A runner that cannot start fails as well. That does not say that it looks at the code."""
    write(tested, "run.config.py", "ready = True\n")
    write(tested, "tests/run.py", "exec(open('run.config.py').read())\n")
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "runner")
    Team(monkeypatch, work=no_session)
    r = run(tested, calib, edits("a"), test=f"{PYTHON} tests/run.py")
    assert r["stop"].startswith("needs setup: the tests pass even with broken code")


def test_where_no_source_file_is_known_the_run_says_that_nobody_has_checked_the_tests(tmp_path, calib, monkeypatch):
    root = tmp_path / "elixir"
    write(root, "lib/shop.ex", "defmodule Shop do\nend\n")
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    Team(monkeypatch, work=lambda folder, *_: write(folder, "lib/new.ex"))
    said, say = heard()
    r = run(root, calib, edits("a"), test=f'{PYTHON} -c "pass"', say=say)
    assert verdicts(r) == {"edit 1": "verified"} and "knows no source file here" in "\n".join(said)


@pytest.fixture
def editable(tmp_path):
    """A project that is installed with `pip install -e .` into a virtual environment that lies beside it: a file in
    there leads every import to the checkout."""
    root = tmp_path / "project"
    write(root, "src/shop/__init__.py", "def total(x):\n    return x + 1\n")
    write(root, "tests/check.py", "import shop\nassert shop.total(1) == 2\n")
    write(root, ".gitignore", ".venv/\n")
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    venv.create(root / ".venv", symlinks=not WINDOWS)
    [packages] = (root / ".venv").glob("Lib/site-packages" if WINDOWS else "lib/python*/site-packages")
    write(packages, "shop.pth", str(root / "src") + "\n")
    return root


def break_the_shop(folder, prompt, live):
    write(folder, "src/shop/__init__.py", "def total(x):\n    return x + 2\n")


def test_an_installed_project_is_tested_as_it_is_in_the_copy(editable, calib, monkeypatch):
    """And with the virtual environment of the checkout, which nobody has to activate."""
    Team(monkeypatch, work=break_the_shop)
    r = run(editable, calib, edits("a"), test="python tests/check.py")
    assert verdicts(r) == {"edit 1": "parked"} and not r["branch"]


def test_tests_that_look_at_the_checkout_instead_are_found_out(editable, calib, monkeypatch):
    """`-E` makes Python ignore what we tell it about the copy."""
    Team(monkeypatch, work=no_session)
    r = run(editable, calib, edits("a"), test="python -E tests/check.py")
    assert r["stop"].startswith("needs setup: the tests pass even with broken code")


def test_a_run_that_only_reads_needs_no_tests(tested, calib, monkeypatch):
    Team(monkeypatch)
    r = run(tested, calib, reports(2), test="exit 1")
    assert verdicts(r) == {"read 1": "report", "read 2": "report"} and r["exit"] == 0


# ------------------------------------------------------------ what lands

def test_only_work_that_passes_the_tests_lands(tested, calib, monkeypatch):
    def job(folder, prompt, live):
        write(folder, f"src/{prompt[-1]}.py", "def (\n" if prompt == "edit 2" else "x = 1\n")
    Team(monkeypatch, work=job)
    before = picture(tested)
    r = run(tested, calib, edits(*"abc") + reports(1))
    assert verdicts(r) == {"edit 1": "verified", "edit 2": "parked", "edit 3": "verified", "read 1": "report"}
    files = sh(tested, "ls-tree", "-r", "--name-only", r["branch"]).splitlines()
    assert "src/1.py" in files and "src/2.py" not in files and "src/3.py" in files
    bad = next(j for j in r["jobs"] if j["verdict"] == "parked")
    assert bad["status"].startswith("parked: the tests fail with it") and "src/2.py" in patch_of(r, bad)
    output = laststand.state_dir(tested) / "out" / f"{r['stamp']}-{bad['id']}-tests.txt"
    assert "SyntaxError" in output.read_text("utf-8") and output.name in bad["status"]
    assert r["value"] == round(sum(j["value"] for j in r["jobs"] if j is not bad), 1)
    assert picture(tested) == before and only_checkout(tested)


def test_the_report_opens_with_the_counts(tested, calib, monkeypatch):
    Team(monkeypatch, work=lambda folder, prompt, live: write(folder, f"src/{prompt[-1]}.py",
                                                              "def (\n" if prompt == "edit 2" else "x = 1\n"))
    run(tested, calib, edits(*"abc") + reports(1))
    assert report(tested).splitlines()[2].startswith("**2 verified, 0 unverified, 1 parked, 1 report.**")


def test_without_tests_all_work_lands_and_is_called_unverified(repo, calib, monkeypatch):
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "def (\n"))
    r = run(repo, calib, edits("a"), test="")
    assert verdicts(r) == {"edit 1": "unverified"} and statuses(r) == {"edit 1": "ok (committed, not tested)"}
    assert report(repo).splitlines()[2].startswith("**0 verified, 1 unverified, 0 parked.**")


def fixes_the_bug(folder):
    write(folder, "src/shop.py", "def total(x):\n    return x + 1\n")


def takes_it_for_granted(folder):
    write(folder, "never.txt", "src/shop.py x + 1\n")


@pytest.mark.parametrize("first, second", [(fixes_the_bug, takes_it_for_granted),
                                           (takes_it_for_granted, fixes_the_bug)])
def test_work_that_passes_alone_but_not_with_the_others_is_parked(tested, calib, monkeypatch, first, second):
    """What a real run did: one job wrote a test that took a bug for granted, and another one fixed that bug. The one
    that comes first lands, whichever it is."""
    write(tested, "src/shop.py", "def total(x):\n    return x + 2\n")
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "shop")
    begun = threading.Barrier(2)

    def job(folder, prompt, live):
        begun.wait(20)  # both start from the same commit
        if prompt == "edit 2":
            assert until(lambda: any("[1] ok" in line for line in said))
        {"edit 1": first, "edit 2": second}[prompt](folder)
    Team(monkeypatch, work=job)
    said, say = heard()
    r = run(tested, calib, edits("a", "b"), 2, say=say)
    assert verdicts(r) == {"edit 1": "verified", "edit 2": "parked"}
    assert "FAILED src/shop.py x + 1" in statuses(r)["edit 2"]


def test_a_job_that_has_changed_nothing_needs_no_test(tested, calib, monkeypatch):
    Team(monkeypatch)
    r = run(tested, calib, edits("a"))
    assert statuses(r) == {"edit 1": "ok (nothing to commit)"} and verdicts(r) == {"edit 1": "unchanged"}
