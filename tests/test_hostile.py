"""What a repository can try against the person who runs laststand in it."""
import subprocess
import sys
from pathlib import Path

import pytest

import laststand
from conftest import QUIET, REAL_CLAUDE_CLI, make_files, picture, sh, todo_jobs, writer_stub
from laststand import build_tasks, execute, parse_budget, scan


@pytest.fixture
def trap(tmp_path):
    """A shell command that leaves a mark, and a question: has anything run it since the last time?"""
    mark = tmp_path / "sprung"

    def sprung():
        hit = mark.exists()
        mark.unlink(missing_ok=True)
        return hit
    return f"echo x > '{mark.as_posix()}'", sprung


def sign(repo):
    """Give the last commit a signature, so that there is one to check."""
    head, body = sh(repo, "cat-file", "commit", "HEAD").split("\n\n", 1)
    text = f"{head}\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n iQ==\n -----END PGP SIGNATURE-----\n\n{body}\n"
    commit = subprocess.run(["git", "-C", str(repo), "hash-object", "-t", "commit", "-w", "--stdin"], input=text,
                            capture_output=True, text=True, check=True).stdout.strip()
    sh(repo, "update-ref", "refs/heads/main", commit)


@pytest.mark.parametrize("setting", ["core.fsmonitor", "diff.external", "diff.evil.textconv", "diff.evil.command",
                                     "gpg.program"])
def test_no_program_named_in_the_settings_of_a_repository_is_run(repo, calib, monkeypatch, trap, setting):
    """`textconv` is also how people read encrypted files: its output would send them to a model in the clear."""
    command, sprung = trap
    (repo / ".gitattributes").write_text("*.py diff=evil\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "attributes")
    if setting == "gpg.program":
        if sys.platform == "win32":
            pytest.skip("needs an executable script")
        sign(repo)
        script = repo.parent / "gpg.sh"
        script.write_text(f"#!/bin/sh\n{command}\nexit 1\n")
        script.chmod(0o755)
        sh(repo, "config", "log.showSignature", "true")
        sh(repo, "config", setting, str(script))
    else:
        sh(repo, "config", setting, command + "; false")

    def anything():
        monkeypatch.setattr(laststand, "run_claude", writer_stub)
        s = scan(repo)
        build_tasks(s)
        assert execute(s, todo_jobs(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)["branch"]
    anything()
    assert not sprung()
    (repo / "src" / "beta.py").write_text("x = 'changed'\n")
    anything()
    assert not sprung()
    for args in (["status"], ["diff"], ["log", "-p"]):  # to be sure that the trap works
        subprocess.run(["git", "-C", str(repo), "--no-pager", *args], capture_output=True)
    assert sprung()


def test_a_bare_repository_that_hides_in_a_subfolder_is_not_used(repo, trap):
    """It arrives with an ordinary `git clone`, and its settings count as soon as git is started in there."""
    command, sprung = trap
    pkg = repo / "pkg"
    sh(repo, "init", "-q", "--bare", str(pkg))
    (pkg / "config").write_text("[core]\n\trepositoryformatversion = 0\n\tbare = false\n\tworktree = .\n"
                                f"\tfsmonitor = \"{command}; false\"\n")
    (pkg / "app.py").write_text("def f():\n    return 1\n" * 30)
    s = scan(pkg)
    assert not sprung() and not s.is_git and [f.path for f in s.files] == ["app.py"]


def test_git_variables_of_the_caller_do_not_send_the_work_elsewhere(repo, tmp_path, monkeypatch):
    """They are set when laststand is started by a git hook or by `git rebase --exec`."""
    other = make_files(tmp_path / "other")
    sh(other, "init", "-q", "-b", "main")
    sh(other, "add", "-A")
    sh(other, "commit", "-q", "-m", "other")
    before = picture(other)
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(other / ".git" / "index"))
    monkeypatch.setattr(laststand, "run_claude", writer_stub)
    assert laststand.main(["run", str(repo), "-b", "1M", "-y"]) == 0
    assert "GIT_DIR" not in laststand.os.environ
    assert picture(other) == before and sh(other, "branch", "--list", "laststand*") == ""
    assert sh(repo, "branch", "--list", "laststand*") != ""


def test_the_repository_has_no_say_in_who_pays(monkeypatch, repo):
    """`claude auth status` would read the settings of the folder it is started in."""
    monkeypatch.chdir(repo)
    monkeypatch.setattr(laststand, "claude_command",
                        lambda: [sys.executable, "-c", "import os; print(os.getcwd())"])
    assert Path(REAL_CLAUDE_CLI([]).stdout.strip()).resolve() == Path.home().resolve()


def test_a_small_repository_cannot_fill_the_memory_with_its_diff(repo):
    (repo / "zeros.txt").write_text("0\n" * 2_000_000)
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "a few kB, compressed")
    assert len(laststand.git_top(repo, 5000, "log", "-p", "-1")) == 5000
    assert laststand.git_top(repo, 5000, "log", "-1", "--format=%s") == "a few kB, compressed\n"
    [review] = [t for t in build_tasks(scan(repo)) if t.kind == "review"]
    assert 200_000 < len(review.prompt) < 202_000
