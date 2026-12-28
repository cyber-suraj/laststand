"""Jobs run in a working copy of their own. Whatever they do there, the user's checkout stays as it is."""
import sys
from pathlib import Path

import pytest

import laststand
from conftest import (
    QUIET,
    clean,
    make_messy,
    only_checkout,
    patch_of,
    picture,
    records,
    sh,
    todo_jobs,
    writer_stub,
)
from laststand import Result, build_tasks, execute, parse_budget, scan


def use(monkeypatch, behave):
    """Let `behave(folder, prompt)` play every job. What it returns is the job's result; None means it went well."""
    def stub(prompt, cwd, *a, **k):
        return behave(Path(cwd), prompt) or Result(True, 40_000, 0.2, "done")
    monkeypatch.setattr(laststand, "run_claude", stub)


def run(repo, calib, jobs=todo_jobs, budget="1M"):
    s = scan(repo)
    return execute(s, jobs(s), parse_budget(budget), calib, "", ["opus"], **QUIET)


def titles(repo):
    return [t.title for t in build_tasks(scan(repo))]


# ------------------------------------------------------------ the checkout

def wreck(folder):
    """The worst that a job can do to the folder it is given."""
    for f in list(folder.rglob("*")):
        if f.is_file() and f.name != ".git":
            f.write_text("overwritten\n") if f.suffix == ".py" else f.unlink()
    (folder / "new.py").write_text("x = 1\n")


@pytest.mark.parametrize("ending", ["ok", "failed", "outage", "crash", "interrupt"])
def test_a_run_does_not_touch_the_checkout_however_it_ends(repo, calib, monkeypatch, ending):
    make_messy(repo)
    before = picture(repo)

    def job(folder, prompt):
        wreck(folder)
        if ending == "crash":
            raise ValueError("boom")
        if ending == "interrupt":
            raise KeyboardInterrupt
        return Result(ending == "ok", 40_000, 0.2, "t", error=ending, outage=ending == "outage")
    use(monkeypatch, job)
    if ending == "crash":
        with pytest.raises(ValueError):
            run(repo, calib, build_tasks)
    else:
        run(repo, calib, build_tasks)
    assert picture(repo) == before and only_checkout(repo)
    [r] = records(repo)
    edits = [j for j in r["jobs"] if laststand.KINDS[j["kind"]].write]
    if ending == "ok":  # and the work is on a branch
        assert len(edits) > 3 and all(j["status"].startswith("ok") for j in edits)
        assert "new.py" in sh(repo, "ls-tree", "-r", "--name-only", r["branch"])
    else:  # and nothing that was changed is lost
        assert r["branch"] == "" and "new.py" in patch_of(r, edits[0])


def test_a_mock_run_leaves_the_repository_alone(repo):
    make_messy(repo)
    before = picture(repo)
    assert laststand.main(["run", str(repo), "-b", "2M", "--executor", "mock", "-y"]) == 0
    assert picture(repo) == before


@pytest.mark.skipif(sys.platform == "win32", reason="needs the right to create symlinks")
def test_a_repository_cannot_choose_where_a_run_writes(repo, tmp_path):
    """0.1.0 kept its files in the repository, which could turn them into links to any file of the user's."""
    victim = tmp_path / "bashrc"
    victim.write_text("mine\n")
    (repo / ".laststand").symlink_to(tmp_path)
    (tmp_path / "out").symlink_to(victim)
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "links")
    before = sorted(tmp_path.iterdir())
    assert laststand.main(["run", str(repo), "-b", "2M", "--executor", "mock", "-y"]) == 0
    assert victim.read_text() == "mine\n" and set(tmp_path.iterdir()) - set(before) == {tmp_path / "home"}


# ------------------------------------------------------------ what a job sees

def test_a_job_sees_the_last_commit_and_nothing_else(repo, calib, monkeypatch):
    make_messy(repo)
    seen = {}

    def look(folder, prompt):
        seen.update({f.relative_to(folder).as_posix(): f.read_text() for f in folder.rglob("*") if f.is_file()})
    use(monkeypatch, look)
    run(repo, calib)
    seen.pop(".git")
    assert set(seen) == set(sh(repo, "ls-tree", "-r", "--name-only", "HEAD").splitlines())
    assert seen["config.py"] == "HOST = 'prod'\n" and seen["staged.py"] == "x = 1\n" and "old.py" in seen


def test_the_next_job_sees_finished_work_but_not_failed_work(repo, calib, monkeypatch):
    seen = []

    def job(folder, prompt):
        n = len(seen)
        seen.append({f.name for f in folder.glob("step*")} | {f.name for f in folder.glob("trash/*")})
        (folder / f"step{n}").write_text("x\n")
        (folder / ".gitignore").write_text("trash/\n")
        (folder / "trash").mkdir()
        (folder / "trash" / f"left{n}").write_text("x\n")
        return Result(n != 1, 1000, 0.01, "t", error="boom")
    use(monkeypatch, job)
    r = run(repo, calib, lambda s: [t for t in build_tasks(s) if t.write][:3])
    assert seen == [set(), {"step0"}, {"step0"}]
    assert r["jobs"][0]["status"] == "ok (committed) (not kept, because git ignores them: trash/left0)"


def test_a_review_sees_the_files_without_the_work_of_other_jobs(repo, calib, monkeypatch):
    seen = {}

    def job(folder, prompt):
        kind = "review" if "Code-review" in prompt else "edit"
        seen[kind] = (folder / "w.py").exists() or seen.get(kind, False)
        (folder / "w.py").write_text(f"{len(seen)}\n")
    use(monkeypatch, job)
    run(repo, calib, lambda s: [t for t in build_tasks(s) if t.write or t.kind == "review"], budget="3M")
    assert seen == {"edit": True, "review": False}


def test_what_a_report_job_changes_goes_nowhere(repo, calib, monkeypatch):
    before = picture(repo)
    use(monkeypatch, lambda folder, prompt: wreck(folder))
    r = run(repo, calib, lambda s: [t for t in build_tasks(s) if t.kind == "security"])
    assert r["jobs"][0]["status"] == "ok" and r["branch"] == "" and picture(repo) == before


def test_a_job_that_stops_ignoring_private_files_cannot_deliver_them(repo, calib, monkeypatch):
    make_messy(repo)
    use(monkeypatch, lambda folder, prompt: (folder / ".gitignore").unlink())
    r = run(repo, calib)
    delivered = sh(repo, "ls-tree", "-r", "--name-only", r["branch"]).splitlines()
    assert r["jobs"][0]["status"] == "ok (committed)" and not {"key.local", "private/data.txt"} & set(delivered)


# ------------------------------------------------------------ what jobs are made for

def test_files_with_uncommitted_changes_are_nobodys_target(repo):
    assert any("src/beta.py" in t for t in titles(repo)) and "Write README" in titles(repo)
    (repo / "src" / "beta.py").write_text((repo / "src" / "beta.py").read_text() + "# TODO mine\n")
    (repo / "src" / "gamma.py").write_text((repo / "src" / "beta.py").read_text())  # not committed yet
    (repo / "README.md").write_text("a draft\n")
    jobs = titles(repo)
    assert any("src/alpha.py" in t for t in jobs) and "Review uncommitted changes" in jobs
    assert not any("beta" in t or "gamma" in t or "README" in t for t in jobs)


def review_prompt(repo):
    return next(t.prompt for t in build_tasks(scan(repo)) if t.kind == "review")


def test_the_review_of_uncommitted_changes_has_new_files_but_no_secrets(repo):
    make_messy(repo)
    (repo / ".env").write_text("TOKEN=hunter2\n")
    before = picture(repo)
    prompt = review_prompt(repo)
    assert all(text in prompt for text in ("staged, then changed", "x = 'changed'", "x = 'new'", "old.py"))
    assert "hunter2" not in prompt and "ignored\n" not in prompt
    assert "in the state before these changes" in prompt and picture(repo) == before


def test_a_repository_told_not_to_show_new_files_does_not_get_them_read(repo):
    """Such as one in the home folder, where every private file is a new file."""
    sh(repo, "config", "status.showUntrackedFiles", "no")
    (repo / "diary.txt").write_text("dear diary\n")
    assert scan(repo).dirty == set() and "dear diary" not in review_prompt(repo)
    (repo / "notes.txt").write_text("changed\n")
    assert scan(repo).dirty == {"notes.txt"} and "dear diary" not in review_prompt(repo)


def test_the_plan_says_that_uncommitted_work_is_left_alone(repo, capsys):
    (repo / "src" / "beta.py").write_text("x = 1\n")
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 0
    assert "They do not see your uncommitted changes, and leave those 1 files alone" in capsys.readouterr().out


# ------------------------------------------------------------ the branch and the patches

def test_a_patch_of_failed_work_can_be_applied(repo, calib, monkeypatch):
    def job(folder, prompt):
        (folder / "src" / "alpha.py").write_text("half done\n")
        (folder / "logo.bin").write_bytes(bytes(range(256)))
        return Result(False, 40_000, 0.2, error="boom")
    use(monkeypatch, job)
    r = run(repo, calib)
    status = r["jobs"][0]["status"]
    assert status.startswith("failed: boom (its changes: out/") and r["value"] == 0
    assert sh(repo, "branch", "--list", "laststand*") == ""
    sh(repo, "apply", str(Path(r["report"]).parent / status.split("its changes: ")[1].rstrip(")")))
    assert (repo / "src" / "alpha.py").read_text() == "half done\n"
    assert (repo / "logo.bin").read_bytes() == bytes(range(256))


def test_an_interrupted_job_is_charged_and_its_changes_are_kept(repo, calib, monkeypatch):
    def job(folder, prompt):
        (folder / "src" / "alpha.py").write_text("half done\n")
        raise KeyboardInterrupt
    use(monkeypatch, job)
    r = run(repo, calib)
    [j] = r["jobs"]
    assert r["stop"] == "interrupted" and r["exit"] == 130 and r["spent"] > 0 and r["value"] == 0
    assert j["status"].startswith("interrupted (spend unknown") and "half done" in patch_of(r, j)


def test_a_crash_is_reported_before_it_is_raised(repo, calib, monkeypatch):
    def job(folder, prompt):
        raise ValueError("boom")
    use(monkeypatch, job)
    with pytest.raises(ValueError):
        run(repo, calib)
    assert records(repo)[0]["stop"] == "crashed: ValueError: boom"


def test_the_branch_can_be_checked_out_while_the_run_goes_on(repo, calib, monkeypatch):
    def job(folder, prompt):
        name = f"{len(list(folder.glob('step*')))}"
        if name == "1":
            sh(repo, "checkout", "-q", sh(repo, "branch", "--list", "laststand/*", "--format=%(refname:short)"))
        (folder / f"step{name}").write_text("x\n")
    use(monkeypatch, job)
    r = run(repo, calib, lambda s: [t for t in build_tasks(s) if t.write][:3])
    assert [j["status"] for j in r["jobs"]] == ["ok (committed)"] * 3
    assert sh(repo, "rev-parse", "--abbrev-ref", "HEAD") == f"laststand/{r['stamp']}" and clean(repo)
    assert r["branch"] == f"laststand-{r['stamp']}"  # git does not move a branch that somebody has checked out
    assert {"step0", "step1", "step2"} <= set(sh(repo, "ls-tree", "--name-only", r["branch"]).splitlines())


def test_a_working_copy_that_was_deleted_by_hand_is_no_obstacle(repo, calib, monkeypatch):
    left = laststand.state_dir(repo) / "work" / "1"
    sh(repo, "worktree", "add", "-q", "--detach", str(left))
    laststand.shutil.rmtree(left)
    monkeypatch.setattr(laststand, "run_claude", writer_stub)
    assert run(repo, calib)["jobs"][0]["status"] == "ok (committed)" and only_checkout(repo)


def test_a_run_can_start_in_a_worktree_of_the_users(repo, tmp_path, calib, monkeypatch):
    mine = tmp_path / "mine"
    sh(repo, "worktree", "add", "-q", "-b", "topic", str(mine))
    assert laststand.state_dir(mine) == laststand.state_dir(repo) == laststand.state_dir(repo / "src")  # so: one lock
    monkeypatch.setattr(laststand, "run_claude", writer_stub)
    r = run(mine, calib)
    assert r["jobs"][0]["status"] == "ok (committed)" and clean(mine) and clean(repo)
    assert sh(mine, "rev-parse", "--abbrev-ref", "HEAD") == "topic"
    assert len(sh(repo, "worktree", "list").splitlines()) == 2  # theirs is still there, ours is gone


def test_a_folder_that_was_never_committed_gets_reports_only(repo, calib):
    fresh = repo / "fresh"
    fresh.mkdir()
    (fresh / "app.py").write_text("def f():\n    return 1\n" * 30)
    s = scan(fresh)
    assert not s.is_git and [f.path for f in s.files] == ["app.py"]


def test_git_that_fails_is_not_taken_for_a_clean_checkout(repo, capsys):
    (repo / ".git" / "index").write_bytes(b"garbage")
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 2
    assert "error: git status failed" in capsys.readouterr().err


def test_without_git_no_editing_job_ever_starts(plain, calib, monkeypatch):
    """There is no copy to work in: it would edit the user's own files."""
    use(monkeypatch, lambda folder, prompt: pytest.fail("an editing job was started"))
    s = scan(plain)
    r = execute(s, todo_jobs(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert todo_jobs(s) and r["jobs"] == []


def test_a_run_that_git_ends_still_says_where_its_work_is(repo, monkeypatch, capsys):
    """A lock that nobody will ever remove: git refuses to go on in this copy."""
    def job(prompt, cwd, model, write, *_, **__):
        if write and not (Path(cwd) / "made.py").exists():
            (Path(cwd) / "made.py").write_text("x = 1\n")
        elif not write:
            Path(sh(cwd, "rev-parse", "--absolute-git-dir"), "index.lock").write_text("")
        return Result(True, 1000, 0.01, "t")
    monkeypatch.setattr(laststand, "run_claude", job)
    assert laststand.main(["run", str(repo), "-b", "2M", "-w", "make it", "-t", "read it", "-y"]) == 1
    out = capsys.readouterr().out
    [r] = records(repo)
    assert "| stopped: git reset failed: " in out and r["stop"].startswith("stopped: git reset failed: ")
    assert f"changes on branch {r['branch']}" in out and "made.py" in sh(repo, "ls-tree", "--name-only", r["branch"])
    assert "\nreport: " in out and clean(repo)
