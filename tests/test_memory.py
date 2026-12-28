"""What a run knows about those before it: nothing is bought twice, and kinds of jobs that go well here count more."""
import json
import math
import shutil
import sys
import time
from pathlib import Path

import pytest

import laststand
from conftest import QUIET, only_checkout, picture, records, sh, write
from laststand import Past, Result, Task, build_tasks, execute, parse_budget, price, scan
from test_parallel import Team

LONG = "".join(f"def f{n}(x):\n    return x + {n}\n\n\n" for n in range(50))  # 200 lines


@pytest.fixture
def shop(tmp_path):
    """Three long files, each without tests and with something to do."""
    root = tmp_path / "shop"
    for name in "abc":
        write(root, f"src/{name}.py", LONG + "# TODO: round\n" * 3)
    write(root, "README.md", "# Shop\n" + "All about it.\n" * 60)
    write(root, "requirements.txt", "".join(f"package{n}==1.0\n" for n in range(20)))
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    return root


def offered(root, **options):
    """The jobs that a run would choose from: their ids, and the reasons why others are not offered."""
    s = scan(root)
    past = Past(s)
    tasks = build_tasks(s, past=past, **options)
    return {t.id: t for t in tasks}, {tid: why for tid, (_, why) in past.skipped.items()}


def run(root, calib, tasks, **options):
    s = scan(root)
    return execute(s, tasks, parse_budget("20M"), calib, "", ["opus"], **{**QUIET, **options})


def works(folder, prompt, live):
    """Every editing job changes one line of the file it is about."""
    for name in "abc":
        if f"src/{name}.py" in prompt:
            file = folder / f"src/{name}.py"
            file.write_text(file.read_text().replace("return x + 1\n", f"return x + 1  # {len(prompt)}\n"))
            return


def do(root, calib, monkeypatch, *kinds, work=works, **options):
    """A run with all jobs of these kinds."""
    Team(monkeypatch, work=work)
    tasks = [t for t in offered(root)[0].values() if t.kind in kinds]
    assert tasks
    return run(root, calib, tasks, **options)


def commit(root, message="more"):
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", message)


def change(root, name, lines):
    """The user changes so many lines of a file."""
    file = root / name
    text = file.read_text().splitlines(keepends=True)
    file.write_text("".join([f"# {time.time_ns()} {n}\n" for n in range(lines)] + text[lines:]))
    commit(root)


# ------------------------------------------------------------ what is not offered again

def test_a_second_run_buys_nothing_that_waits_for_review(shop, calib, monkeypatch):
    r = do(shop, calib, monkeypatch, "bughunt", "docs", "security")
    done = {j["id"]: j["verdict"] for j in r["jobs"]}
    jobs, why = offered(shop)
    assert set(done.values()) == {"unverified", "unchanged", "report"}  # nothing was to be done about the README
    assert not set(done) & set(jobs) and set(done) <= set(why)
    assert {why[tid] for tid, verdict in done.items() if verdict == "unverified"} == {
        f"waits for your review on {r['branch']}"}


@pytest.mark.parametrize("how", ["fast-forward", "merge", "squash", "cherry-pick", "rebase", "throw away"])
def test_what_was_done_is_offered_again_once_a_tenth_of_it_has_changed(shop, calib, monkeypatch, how):
    r = do(shop, calib, monkeypatch, "bughunt")
    ids = [j["id"] for j in r["jobs"]]
    if how != "fast-forward":
        write(shop, "notes.md", "meanwhile\n")
        commit(shop, "meanwhile")
    if how in ("fast-forward", "merge"):
        sh(shop, "merge", "-q", "--no-edit", r["branch"])
    elif how == "squash":
        sh(shop, "merge", "-q", "--squash", r["branch"])
        sh(shop, "commit", "-q", "-m", "all of it")
    elif how == "cherry-pick":
        sh(shop, "cherry-pick", f"main..{r['branch']}")
    elif how == "rebase":
        sh(shop, "rebase", "-q", "main", r["branch"])
        sh(shop, "switch", "-q", "main")
        sh(shop, "merge", "-q", "--ff-only", r["branch"])
    sh(shop, "branch", "-D", r["branch"])
    jobs, why = offered(shop)
    assert not set(ids) & set(jobs)
    assert all(why[tid].startswith("done on 20") and "little has changed" in why[tid] for tid in ids)
    change(shop, "src/a.py", 19)
    assert not set(ids) & set(offered(shop)[0])
    change(shop, "src/a.py", 21)
    [again] = set(ids) & set(offered(shop)[0])
    assert offered(shop)[0][again].file == "src/a.py"


def test_more_than_the_last_run_is_remembered_but_not_all(shop, calib, monkeypatch):
    for kind in ("security", "docs", "deps"):
        do(shop, calib, monkeypatch, kind)
    assert not {"security", "docs", "deps"} & {t.kind for t in offered(shop)[0].values()}
    monkeypatch.setattr(laststand, "RUNS", 2)
    assert {"security", "docs", "deps"} & {t.kind for t in offered(shop)[0].values()} == {"security"}


@pytest.mark.parametrize("lines, back", [(0, False), (10, False), (30, True)])
def test_what_the_user_changes_in_a_file_that_the_run_has_rewritten(shop, calib, monkeypatch, lines, back):
    """Only that counts, and not what the run has made of it."""
    def rewrite(folder, prompt, live):
        write(folder, "src/a.py", LONG.replace("return", "yield"))
    [t] = [t for t in offered(shop)[0].values() if t.kind == "bughunt" and t.file == "src/a.py"]
    Team(monkeypatch, work=rewrite)
    r = run(shop, calib, [t])
    sh(shop, "merge", "-q", r["branch"])
    if lines:
        change(shop, "src/a.py", lines)
    assert (t.id in offered(shop)[0]) == back


def test_if_git_cannot_tell_what_has_changed_the_job_is_offered(shop, calib, monkeypatch):
    def forget():
        sh(shop, "reflog", "expire", "--expire=now", "--all")
        sh(shop, "gc", "-q", "--prune=now")
    [job] = do(shop, calib, monkeypatch, "security")["jobs"]
    assert job["id"] not in offered(shop)[0]
    sh(shop, "commit", "-q", "--amend", "-m", "nobody can compare this with what was there before")
    forget()
    assert job["id"] in offered(shop)[0]

    def rewrite(folder, prompt, live):
        write(folder, "src/a.py", LONG.replace("return", "yield"))
    r = do(shop, calib, monkeypatch, "bughunt", work=rewrite)
    [mine] = [j["id"] for j in r["jobs"] if j["files"]]
    sh(shop, "merge", "-q", "--squash", r["branch"])
    sh(shop, "commit", "-q", "-m", "all of it")
    sh(shop, "branch", "-D", r["branch"])
    change(shop, "src/a.py", 1)  # after the run has changed all the others
    assert mine not in offered(shop)[0]
    forget()
    assert mine in offered(shop)[0]


def test_lines_that_are_gone_count_as_well(shop, calib, monkeypatch):
    r = do(shop, calib, monkeypatch, "bughunt")
    sh(shop, "merge", "-q", r["branch"])
    text = (shop / "src/a.py").read_text().splitlines(keepends=True)
    write(shop, "src/a.py", "".join(text[30:]))
    commit(shop)
    assert [t.file for t in offered(shop)[0].values() if t.kind == "bughunt"] == ["src/a.py"]


def test_of_a_file_that_git_takes_for_a_picture_any_change_counts(shop, calib, monkeypatch):
    write(shop, ".gitattributes", "src/a.py -diff\n")
    commit(shop)
    do(shop, calib, monkeypatch, "bughunt", work=lambda *_: None)
    change(shop, "src/a.py", 1)
    change(shop, "src/b.py", 1)
    assert [t.file for t in offered(shop)[0].values() if t.kind == "bughunt"] == ["src/a.py"]


def test_a_job_of_the_user_is_never_left_out(shop, calib, monkeypatch):
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    s = scan(shop)
    tasks = [t for t in build_tasks(s, ["explain it"], ["do it"], past=Past(s)) if t.kind == "custom"]
    run(shop, calib, tasks)
    s = scan(shop)
    again = build_tasks(s, ["explain it"], ["do it"], past=Past(s))
    assert [t.title for t in again if t.kind == "custom"] == ["explain it", "do it"]


@pytest.mark.parametrize("end", ["failed", "parked"])
def test_what_has_not_worked_is_offered_again(shop, calib, monkeypatch, end):
    def job(folder, prompt, live):
        works(folder, prompt, live)
        if end == "failed":
            return Result(False, 1000, 0.01, error="broken")
    if end == "parked":
        monkeypatch.setattr(laststand.Worktree, "commit", lambda *_: (_ for _ in ()).throw(laststand.Misfit("no")))
    r = do(shop, calib, monkeypatch, "todo", work=job)
    assert {j["verdict"] for j in r["jobs"]} == {end}
    assert {j["id"] for j in r["jobs"]} <= set(offered(shop)[0])


def test_the_places_of_what_is_done_go_to_other_files(shop, calib, monkeypatch):
    """Otherwise the five hottest files would keep all others out for ever."""
    for n in range(12):
        write(shop, f"src/more{n:02}.py", LONG + "# TODO: x\n")
    commit(shop)
    first = {tid for tid, t in offered(shop)[0].items() if t.kind == "todo"}
    r = do(shop, calib, monkeypatch, "todo", work=lambda *_: None)
    second = {tid for tid, t in offered(shop)[0].items() if t.kind == "todo"}
    assert len(first) == len(second) == 5 and not first & second and {j["id"] for j in r["jobs"]} == first


def test_nobody_else_edits_a_file_that_waits_for_review(shop, calib, monkeypatch):
    """There would be two branches with changes to it, and a conflict. Reading it is fine."""
    r = do(shop, calib, monkeypatch, "todo")
    assert len(r["jobs"]) == 3
    jobs, why = offered(shop)
    assert not [t for t in jobs.values() if t.file.startswith("src/")] and "security" in [t.kind for t in jobs.values()]
    assert f"{r['branch']} has changed the same file, and waits for your review" in why.values()
    sh(shop, "branch", "-D", r["branch"])
    assert {t.kind for t in offered(shop)[0].values() if t.file == "src/a.py"} == {"tests", "bughunt"}


def test_only_new_commits_are_reviewed(shop, calib, monkeypatch):
    def title():
        return [t.title for t in offered(shop)[0].values() if t.kind == "review"]
    assert title() == ["Review last 10 commits"]
    do(shop, calib, monkeypatch, "review")
    assert title() == []
    for n in (1, 2):
        write(shop, f"note{n}.txt", "new\n")
        commit(shop, f"note {n}")
        assert title() == [f"Review last {n} commit{'s' * (n > 1)}"]
    [job] = [t for t in offered(shop)[0].values() if t.kind == "review"]
    assert "note1.txt" in job.prompt and "note2.txt" in job.prompt and "requirements.txt" not in job.prompt
    for n in range(3, 13):
        write(shop, f"note{n}.txt", "new\n")
        commit(shop, f"note {n}")
    assert title() == ["Review last 10 commits"]


def test_uncommitted_changes_are_reviewed_once(shop, calib, monkeypatch):
    def reviews():
        return [t.id for t in offered(shop)[0].values() if t.kind == "review"]
    write(shop, "src/a.py", "x = 1\n")
    first = reviews()
    do(shop, calib, monkeypatch, "review")
    assert len(first) == 1 and reviews() == []
    write(shop, "src/a.py", "x = 2\n")
    assert len(reviews()) == 1 and reviews() != first


def test_jobs_about_all_of_the_code_come_back_once_a_tenth_of_it_has_changed(shop, calib, monkeypatch):
    kinds = ("security", "deps")
    do(shop, calib, monkeypatch, *kinds)

    def back():
        return {t.kind for t in offered(shop)[0].values()} & set(kinds)
    assert back() == set()
    change(shop, "src/a.py", 59)
    assert back() == set()  # of 609 lines
    change(shop, "src/a.py", 63)
    assert back() == {"security"}
    change(shop, "requirements.txt", 3)
    assert back() == {"security", "deps"}


def test_what_a_run_has_changed_itself_does_not_count_even_if_git_has_forgotten_it(shop, calib, monkeypatch):
    """After a squash and two weeks, the commits of the run are gone."""
    def rewrite(folder, prompt, live):
        for name in "abc":
            if f"src/{name}.py" in prompt:
                write(folder, f"src/{name}.py", LONG.replace("return", "yield"))
    r = do(shop, calib, monkeypatch, "bughunt", work=rewrite)
    assert [j["verdict"] for j in r["jobs"]] == ["unverified"] * 3
    sh(shop, "merge", "-q", "--squash", r["branch"])
    sh(shop, "commit", "-q", "-m", "all of it")
    sh(shop, "branch", "-D", r["branch"])
    sh(shop, "reflog", "expire", "--expire=now", "--all")
    sh(shop, "gc", "-q", "--prune=now")
    assert not {j["id"] for j in r["jobs"]} & set(offered(shop)[0])


# ------------------------------------------------------------ which runs count

def test_a_run_that_only_pretended_does_not_count(shop, calib):
    s = scan(shop)
    r = execute(s, build_tasks(s), parse_budget("20M"), calib, "", ["opus"], executor="mock", **QUIET)
    assert {j["id"] for j in r["jobs"]} >= set(offered(shop)[0]) and not offered(shop)[1]


@pytest.mark.parametrize("text", [
    "", "{", "[]", "null", "{}", dict(began="soon"), dict(began=None), dict(jobs=3), dict(jobs=None), dict(jobs=[3]),
    dict(jobs=[{}]), dict(left=None), dict(base=5), dict(base="--output=x"), dict(tip="HEAD"), dict(branch=7),
])
def test_a_record_that_is_not_whole_does_not_matter(shop, calib, monkeypatch, text):
    """It is left out, and the others count."""
    r = do(shop, calib, monkeypatch, "security", "todo")
    folder = laststand.state_dir(shop)
    if isinstance(text, dict):
        text = json.dumps({**json.loads((folder / f"run-{r['stamp']}.json").read_text("utf-8")), **text})
    write(folder, "run-20990101-000000.json", text)
    jobs, why = offered(shop)
    assert {j["id"] for j in r["jobs"]} <= set(why) and not {"security", "todo"} & {t.kind for t in jobs.values()}
    assert not (shop / "x").exists()


def test_a_run_whose_commits_have_no_proper_name_is_not_believed(shop, calib, monkeypatch):
    """git would take the first one for an option."""
    r = do(shop, calib, monkeypatch, "security")
    [file] = laststand.state_dir(shop).glob("run-*.json")
    for name, value in (("base", "--output=x"), ("tip", "HEAD")):
        write(file.parent, file.name, json.dumps({**r, name: value}))
        assert r["jobs"][0]["id"] in offered(shop)[0] and not (shop / "x").exists()


def test_records_of_older_versions_are_left_alone(shop, calib, monkeypatch):
    """They do not say from which commit a run has started, nor whether it only pretended."""
    r = do(shop, calib, monkeypatch, "security")
    [file] = laststand.state_dir(shop).glob("run-*.json")
    old = json.loads(file.read_text())
    for name in ("base", "tip", "left", "began", "folder", "mock"):
        del old[name]
    file.write_text(json.dumps(old))
    assert r["jobs"][0]["id"] in offered(shop)[0]


def test_a_run_in_another_folder_of_the_repository_does_not_count(shop, calib, monkeypatch):
    write(shop, "web/src/a.py", LONG + "# TODO: x\n")
    commit(shop)
    do(shop / "web", calib, monkeypatch, "todo")
    assert "src/a.py" in [t.file for t in offered(shop)[0].values() if t.kind == "todo"]
    assert "src/a.py" not in [t.file for t in offered(shop / "web")[0].values()]


def test_a_file_that_waits_for_review_is_not_edited_from_another_folder_either(shop, calib, monkeypatch):
    write(shop, "web/src/a.py", LONG + "# TODO: x\n")
    commit(shop)
    do(shop / "web", calib, monkeypatch, "todo")
    files = {t.file for t in offered(shop)[0].values() if t.write}
    assert "src/a.py" in files and "web/src/a.py" not in files


def test_in_a_subfolder_a_tenth_is_a_tenth_as_well(shop, calib, monkeypatch):
    write(shop, "web/src/a.py", LONG + "# TODO: x\n")
    commit(shop)
    r = do(shop / "web", calib, monkeypatch, "todo", "security")
    ids = {j["id"] for j in r["jobs"]}
    sh(shop, "merge", "-q", r["branch"])
    change(shop, "src/a.py", 200)  # another one with the same name
    assert len(ids) == 2 and not ids & set(offered(shop / "web")[0])
    change(shop, "web/src/a.py", 30)
    write(shop, "web/src/a.py", (shop / "web/src/a.py").read_text() + "# TODO: y\n")
    commit(shop)
    assert ids <= set(offered(shop / "web")[0])


def test_the_newest_run_decides(shop, calib, monkeypatch):
    first = do(shop, calib, monkeypatch, "security")
    change(shop, "src/a.py", 150)
    second = do(shop, calib, monkeypatch, "security")
    assert first["jobs"][0]["id"] == second["jobs"][0]["id"] and "security" not in [
        t.kind for t in offered(shop)[0].values()]


def test_outside_git_there_is_no_memory(plain, calib, monkeypatch):
    s = scan(plain)
    Team(monkeypatch)
    r = execute(s, [t for t in build_tasks(s) if not t.write], parse_budget("2M"), calib, "", ["opus"], **QUIET)
    assert r["jobs"] and {j["id"] for j in r["jobs"]} <= set(offered(plain)[0])


def test_the_memory_of_a_busy_repository_is_quick(shop, calib, monkeypatch):
    r = do(shop, calib, monkeypatch, "todo")
    began = time.monotonic()
    offered(shop)
    assert r["jobs"] and records(shop) and time.monotonic() - began < 5


# ------------------------------------------------------------ what a kind of job is worth here

def past_with(*fared):
    past = Past()
    for kind, model, fate in fared:
        past.note(kind, model, fate)
    return past


@pytest.mark.parametrize("fates, worth", [
    ([], 1.0), (["parked"], 0.67), (["parked"] * 4, 0.33), (["verified"] * 4, 1.22), (["kept", "dropped"], 0.83),
    (["unverified", "unchanged", "report", "failed"] * 5, 1.0),
    (["parked"] * 30 + ["verified"] * 20, 1.3),  # only the last twenty count
])
def test_kinds_of_jobs_that_go_well_here_count_for_more(fates, worth):
    past = past_with(*(("bughunt", "opus", fate) for fate in fates))
    assert past.worth("bughunt", "opus") == pytest.approx(worth, abs=0.01)
    assert past.worth("bughunt", "haiku") == past.worth("bughunt", "opus")  # better than nothing
    assert past.worth("docs", "opus") == 1.0


def test_each_model_is_judged_by_its_own_work():
    past = past_with(*[("bughunt", "haiku", "parked")] * 4, *[("bughunt", "opus", "verified")] * 4)
    assert past.worth("bughunt", "haiku") < 0.4 and past.worth("bughunt", "opus") > 1.2
    assert past.worth("bughunt", "sonnet") == pytest.approx(0.73, abs=0.01)  # four of eight


def test_what_the_user_has_asked_for_says_nothing_about_the_next_thing_they_ask_for():
    assert past_with(*[("custom", "opus", "parked")] * 4).worth("custom", "opus") == 1.0


def order(root, calib, past):
    tasks = [t for t in build_tasks(scan(root)) if t.kind in ("bughunt", "todo")]
    price(tasks, "", parse_budget("20M"), ["opus"], calib, past=past)
    return [t.kind for t in sorted(tasks, key=lambda t: -t.options[0].value)]


def test_a_kind_with_none_of_four_verified_ranks_lower(shop, calib, monkeypatch):
    write(shop, "src/d.py", LONG)
    write(shop, "tests/check.py", "import pathlib\nassert not list(pathlib.Path('.').glob('src/*.bad'))\n"
                                  "for file in pathlib.Path('src').glob('*.py'):\n"
                                  "    compile(file.read_text(), str(file), 'exec')\n")
    commit(shop)
    assert order(shop, calib, Past(scan(shop)))[0] == "bughunt"

    def job(folder, prompt, live):
        write(folder, f"src/{len(list(folder.glob('src/*')))}.bad", "x\n")
    Team(monkeypatch, work=job)
    s = scan(shop)
    s.test = f'"{sys.executable}" tests/check.py'
    hunts = [t for t in build_tasks(s, per_kind=7) if t.kind == "bughunt"]
    r = execute(s, hunts, parse_budget("20M"), calib, "", ["opus"], **QUIET)
    assert [j["verdict"] for j in r["jobs"]] == ["parked"] * 4
    assert order(shop, calib, Past(scan(shop)))[0] == "todo"


@pytest.mark.parametrize("parked, order", [(False, "bughunt a, bughunt b, todo c"),
                                           (True, "bughunt a, todo c, bughunt b")])
def test_a_run_learns_from_its_own_jobs_too(shop, calib, monkeypatch, parked, order):
    """The second bug hunt is worth more than the TODOs, unless the first one could not land."""
    Team(monkeypatch, work=works)
    commit_as_usual = laststand.Worktree.commit

    def commit_or_not(copy, message, tip):
        if parked and message.endswith("bughunt a"):
            raise laststand.Misfit("no")
        return commit_as_usual(copy, message, tip)
    monkeypatch.setattr(laststand.Worktree, "commit", commit_or_not)
    r = run(shop, calib, [Task(f"{kind}-{n}", kind, f"{kind} {n}", f"src/{n}.py", 1000, write=True, file=f"src/{n}.py")
                          for kind, n in (("bughunt", "a"), ("bughunt", "b"), ("todo", "c"))])
    assert ", ".join(j["title"] for j in r["jobs"]) == order


@pytest.mark.parametrize("take", ["all", "one", "none"])
def test_what_the_user_takes_over_counts_and_what_they_throw_away_counts_against_it(shop, calib, monkeypatch, take):
    r = do(shop, calib, monkeypatch, "todo")
    assert Past(scan(shop)).fared == []  # nobody has judged it yet: there are no tests, and the branch is there
    if take == "all":
        sh(shop, "merge", "-q", "--squash", r["branch"])
        sh(shop, "commit", "-q", "-m", "all of it")
    elif take == "one":
        sh(shop, "cherry-pick", next(j["commit"] for j in r["jobs"] if "src/b.py" in j["title"]))
    sh(shop, "branch", "-D", r["branch"])
    good = [good for *_, good in Past(scan(shop)).fared]
    assert sorted(good) == {"all": [True] * 3, "one": [False, False, True], "none": [False] * 3}[take]


def test_work_that_was_taken_over_on_another_branch_or_waits_on_a_server_is_not_thrown_away(shop, calib, monkeypatch):
    r = do(shop, calib, monkeypatch, "todo")
    sh(shop, "update-ref", f"refs/remotes/origin/{r['branch']}", r["branch"])  # pushed, for a pull request
    sh(shop, "branch", "-D", r["branch"])
    assert not Past(scan(shop)).fared and set(offered(shop)[1].values()) >= {f"waits for your review on {r['branch']}"}
    sh(shop, "switch", "-q", "-c", "release")
    sh(shop, "merge", "-q", f"origin/{r['branch']}")
    sh(shop, "switch", "-q", "main")
    assert [good for *_, good in Past(scan(shop)).fared] == [True] * 3


def test_work_that_was_squashed_on_the_server_was_taken_over(shop, calib, monkeypatch):
    """The user has fetched that, but has not merged it yet. The branch of the run is deleted there and here."""
    r = do(shop, calib, monkeypatch, "todo")
    sh(shop, "switch", "-q", "-c", "elsewhere")
    sh(shop, "merge", "-q", "--squash", r["branch"])
    sh(shop, "commit", "-q", "-m", "all of it (#1)")
    sh(shop, "update-ref", "refs/remotes/origin/main", "elsewhere")
    sh(shop, "switch", "-q", "main")
    sh(shop, "branch", "-D", "elsewhere", r["branch"])
    assert [good for *_, good in Past(scan(shop)).fared] == [True] * 3


@pytest.mark.parametrize("take", ["first", "both", "second"])
def test_two_jobs_that_have_changed_the_same_file(shop, calib, monkeypatch, take):
    def job(folder, prompt, live):
        file = folder / "src/a.py"
        top, bottom = "return x + 1\n", "return x + 49\n"
        old = top if "Resolve" in prompt or "TODO" in prompt else bottom
        file.write_text(file.read_text().replace(old, f"return {len(prompt)}\n"))
    tasks = [t for t in offered(shop)[0].values() if t.kind in ("bughunt", "todo") and t.file == "src/a.py"]
    Team(monkeypatch, work=job)
    r = run(shop, calib, tasks)
    first, second = r["jobs"]
    assert first["files"].keys() == second["files"].keys() == {"src/a.py"} and first["files"] != second["files"]
    if take == "both":
        sh(shop, "merge", "-q", "--squash", r["branch"])
        sh(shop, "commit", "-q", "-m", "both")
    else:
        sh(shop, "cherry-pick", {"first": first, "second": second}[take]["commit"])
    sh(shop, "branch", "-D", r["branch"])
    fared = {kind: good for kind, _, good in Past(scan(shop)).fared}
    # Alone, the second one leaves a file that no run has seen. That is the price for not asking the user.
    assert fared == {first["kind"]: take != "second", second["kind"]: take == "both"}


def test_the_state_from_before_the_run_does_not_count_as_taken_over(shop, calib, monkeypatch):
    """A job has put a file back to what it was once."""
    write(shop, "src/a.py", LONG)
    sh(shop, "add", "-A")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2020-01-01T00:00:00Z")
    sh(shop, "commit", "-q", "-m", "without a TODO")
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    write(shop, "src/a.py", LONG + "# TODO: round\n")
    commit(shop)
    r = do(shop, calib, monkeypatch, "todo", work=lambda folder, prompt, live: write(folder, "src/a.py", LONG)
           if "src/a.py" in prompt else None)
    assert "unverified" in [j["verdict"] for j in r["jobs"]]
    assert f"waits for your review on {r['branch']}" in offered(shop)[1].values() and not Past(scan(shop)).fared


def test_all_runs_that_count_are_looked_at_from_their_beginning(shop, calib, monkeypatch):
    first = do(shop, calib, monkeypatch, "todo")
    sh(shop, "merge", "-q", first["branch"])
    sh(shop, "branch", "-D", first["branch"])
    second = do(shop, calib, monkeypatch, "security")
    file = laststand.state_dir(shop) / f"run-{second['stamp']}.json"
    file.write_text(json.dumps({**json.loads(file.read_text("utf-8")), "began": time.time() + 1000}), "utf-8")
    assert [good for *_, good in Past(scan(shop)).fared] == [True] * 3


def test_settings_that_change_how_git_names_files_change_nothing(shop, calib, monkeypatch):
    write(shop, "web/src/a.py", LONG + "# TODO: x\n")
    commit(shop)
    sh(shop, "config", "diff.relative", "true")
    sh(shop, "config", "diff.noprefix", "true")
    r = do(shop / "web", calib, monkeypatch, "todo")
    sh(shop, "merge", "-q", r["branch"])
    assert [j["files"].keys() for j in r["jobs"]] == [{"web/src/a.py"}]
    assert [good for *_, good in Past(scan(shop / "web")).fared] == [True]
    assert not {j["id"] for j in r["jobs"]} & set(offered(shop / "web")[0])


def test_a_repository_without_tests_does_not_drift_away_from_editing(shop, calib, monkeypatch):
    """What nobody has judged counts neither for nor against it, however often it happens."""
    def job(folder, prompt, live):
        for name in "abc":
            if f"src/{name}.py" in prompt:
                write(folder, f"src/{name}{time.time_ns()}.txt", "x\n")
    for _ in range(3):
        do(shop, calib, monkeypatch, "todo", "security", work=job)
        for name in "abc":
            change(shop, f"src/{name}.py", 150)
    past = Past(scan(shop))
    assert len(records(shop)) == 3 and past.worth("security", "opus") == past.worth("todo", "opus") == 1.0


def test_estimates_are_those_of_the_model(tmp_path):
    rows = [dict(kind="tests", model=m, est=1000, tokens=n, usd=0.01, ok=True)
            for m, n in (("haiku", 2000), ("haiku", 2000), ("opus", 500))]
    calib = laststand.Calibration(tmp_path / "history.jsonl")
    for row in rows:
        calib.record(**row)
    ratios = [calib.ratio("tests", m) for m in ("haiku", "opus", "sonnet", "")] + [calib.ratio("docs", "opus")]
    assert ratios == [2.0, 0.5, 2.0, 2.0, 2.0]
    [t] = [Task("t", "tests", "t", "p", 1000)]
    price([t], "", parse_budget("2M"), ["haiku", "opus"], calib)
    assert t.options[0].tokens == 4 * t.options[1].tokens


# ------------------------------------------------------------ the command line

def cli(capsys, *args):
    """What laststand prints, and its exit code."""
    code = laststand.main([str(arg) for arg in args])
    return code, capsys.readouterr().out


def test_a_second_run_buys_no_duplicates(shop, monkeypatch, capsys):
    Team(monkeypatch, work=works)
    assert cli(capsys, "run", shop, "-b", "20M", "-y")[0] == 0
    [first] = records(shop)
    assert {j["kind"] for j in first["jobs"]} == {"tests", "todo", "bughunt", "docs", "ci", "security", "deps",
                                                  "review", "commits"}
    code, out = cli(capsys, "run", shop, "-b", "20M", "-y")
    assert code == 1 and len(records(shop)) == 1 and out.endswith("nothing new to do here. Add jobs with --task.\n")
    note, done, waits, _ = out.splitlines()
    assert note == "note: not offered again, unless you say --again:"
    assert done.startswith("  11 jobs: done on 20") and done.endswith(", and little has changed since")
    assert waits == f"  3 jobs: waits for your review on {first['branch']}"
    write(shop, "src/new.py", LONG)
    commit(shop, "something new")
    assert cli(capsys, "run", shop, "-b", "20M", "-y")[0] == 0
    ids = [{j["id"] for j in r["jobs"]} - {"commits-run"} for r in records(shop)]
    assert {j["title"] for j in records(shop)[1]["jobs"]} >= {"Write tests for src/new.py", "Bug hunt in src/new.py",
                                                              "Review last 1 commit"}
    assert not {t for t in ids[0] & ids[1] if not t.startswith("review")} - {
        j["id"] for j in first["jobs"] if j["kind"] in ("security", "docs", "ci")}  # a quarter of the code is new


def test_all_jobs_are_offered_again_if_the_user_says_so(shop, calib, monkeypatch, capsys):
    before = cli(capsys, "plan", shop, "-b", "20M")[1]
    do(shop, calib, monkeypatch, "bughunt", "security", "review")
    assert "Bug hunt in" not in cli(capsys, "plan", shop, "-b", "20M")[1].split("not offered")[0]
    again = cli(capsys, "plan", shop, "-b", "20M", "--again")[1]
    assert "not offered" not in again
    titles = [t.title for t in build_tasks(scan(shop))]
    assert len(titles) > 10 and all((t in before) == (t in again) for t in titles)


def test_scan_shows_every_job_and_says_which_are_not_offered(shop, calib, monkeypatch, capsys):
    before = cli(capsys, "scan", shop)[1]
    assert "not offered" not in before
    r = do(shop, calib, monkeypatch, "bughunt", "security")
    offers, rest = cli(capsys, "scan", shop)[1].split("\nnot offered again, unless you say --again:\n")
    for j in r["jobs"]:
        assert j["id"] not in offers and j["title"] in rest
        assert ("done on 20" if j["verdict"] == "report" else f"waits for your review on {r['branch']}") in next(
            line for line in rest.splitlines() if j["id"] in line)
    assert {t.id for t in build_tasks(scan(shop))} <= set((offers + rest).split())


def test_why_a_job_has_its_value_and_its_size(shop, calib, monkeypatch, capsys):
    past = past_with(*[("todo", "haiku", "parked")] * 4)
    calib.record(kind="todo", model="haiku", est=1000, tokens=3000, usd=0.01, ok=True)
    tasks = build_tasks(scan(shop))
    price(tasks, "find bugs", parse_budget("20M"), ["haiku", "opus"], calib, past=past)
    for t in tasks:
        for o in t.options:
            assert math.prod(x for x, _ in o.factors) == pytest.approx(o.value)
    [first, second, _] = [t for t in tasks if t.kind == "todo"]
    laststand.show_why([(first, first.options[0]), (second, second.options[0]), (tasks[-2], tasks[-2].options[1])])
    out = capsys.readouterr().out
    assert out.startswith("\nwhy these values and sizes:\n 1  Resolve 3 TODO/FIXME in src/a.py (haiku)\n    value ")
    assert (" = 45 for a `todo` job, x 1.2 for what the scan has found there, x 0.6 for the model, "
            "x 0.333 for how such jobs have gone here so far\n") in out
    assert out.count("as number 2 of its kind") == 1 and "for the goal" not in out and "x 3 as measured" in out
    monkeypatch.setattr(laststand, "Past", lambda *a, **k: past)
    assert "x 0.333 for how such jobs have gone here so far\n" in cli(capsys, "plan", shop, "-b", "20M", "--why")[1]
    out = cli(capsys, "plan", shop, "-b", "20M", "-g", "fix the bugs", "--why")[1]
    assert out.count("\n    value ") == out.count(" tokens = ") >= 5 and "x 3 for the goal" in out  # `fix` and `bugs`


# ------------------------------------------------------------ what a killed run leaves behind

def killed(root, *jobs):
    """What a killed run leaves: a working copy for each of its jobs, with what they had done by then."""
    place = laststand.state_dir(root) / "work"
    place.mkdir(parents=True, exist_ok=True)
    copies = []
    for job in jobs:
        copies.append(laststand.Worktree(root, place, sh(root, "rev-parse", "HEAD")))
        job(copies[-1])
    return copies


def half_done(copy):
    write(copy.path, "src/a.py", "x = 1\n")
    write(copy.path, "src/new.py", "y = 2\n")
    write(copy.path, "notes.log", "ignored\n")


def next_run(root, calib, monkeypatch):
    Team(monkeypatch)
    said = []
    r = run(root, calib, [t for t in build_tasks(scan(root)) if t.kind == "security"], say=lambda *x: said.append(x))
    assert r["exit"] == 0
    return r, [str(x[0]) for x in said if "killed" in str(x)], sorted(
        f.name.replace(r["stamp"], "S") for f in (laststand.state_dir(root) / "out").glob("*left*"))


def test_what_a_killed_run_has_left_is_saved_before_it_is_deleted(shop, calib, monkeypatch):
    write(shop, ".gitignore", "*.log\n")
    commit(shop)
    start = sh(shop, "rev-parse", "HEAD")
    killed(shop, half_done, lambda copy: None)
    change(shop, "src/a.py", 50)
    before = picture(shop)
    r, said, kept = next_run(shop, calib, monkeypatch)
    assert picture(shop) == before and only_checkout(shop) and kept == ["S-left-1", "S-left-1.patch"]
    [line] = said
    assert f"an earlier run was killed and has left changes (its changes: out/{r['stamp']}-left-1.patch)" in line
    assert line.strip() in r["stop"]
    out = laststand.state_dir(shop) / "out"
    assert (out / f"{r['stamp']}-left-1" / "notes.log").read_text() == "ignored\n"
    sh(shop, "switch", "-q", "--detach", start)
    sh(shop, "apply", str(out / f"{r['stamp']}-left-1.patch"))
    assert (shop / "src/a.py").read_text() == "x = 1\n" and (shop / "src/new.py").read_text() == "y = 2\n"


def test_what_has_landed_is_not_saved_once_more(shop, calib, monkeypatch):
    """The run was killed while it cleaned up, or its last jobs were still at work."""
    with monkeypatch.context() as during:
        during.setattr(laststand, "drop_worktree", lambda *_: None)
        do(shop, calib, monkeypatch, "todo", workers=3)
    assert not only_checkout(shop)
    _, said, kept = next_run(shop, calib, monkeypatch)
    assert only_checkout(shop) and said == kept == []


@pytest.mark.parametrize("pointer", [None, "gitdir: {shop}/.git\n", "nonsense"])
def test_a_copy_cannot_lead_git_to_another_repository(shop, calib, monkeypatch, pointer):
    """A job may have changed the pointer in there. The user's home folder can be a repository as well."""
    [copy] = killed(shop, half_done)
    (copy.path / ".git").unlink()
    if pointer:
        write(copy.path, ".git", pointer.format(shop=shop))
    home = laststand.HOME
    sh(home, "init", "-q")
    before = picture(shop)
    _, said, kept = next_run(shop, calib, monkeypatch)
    assert picture(shop) == before and only_checkout(shop) and len(said) == 1 and "S-left-1.patch" in kept
    assert sh(home, "ls-files") == ""


def test_what_has_landed_only_in_part_is_saved(shop, calib, monkeypatch):
    with monkeypatch.context() as during:
        during.setattr(laststand, "drop_worktree", lambda *_: None)
        do(shop, calib, monkeypatch, "todo")
    [copy] = laststand.state_dir(shop).glob("work/*")  # the last job has changed a file in there, and it has landed
    write(copy, "src/late.py", "what the session has still written\n")
    _, said, kept = next_run(shop, calib, monkeypatch)
    assert len(said) == 1 and kept == ["S-left-1.patch"] and only_checkout(shop)


def test_a_filter_that_does_not_work_does_not_keep_the_work_from_being_saved(shop, calib, monkeypatch):
    write(shop, ".gitattributes", "*.bin filter=broken\n")
    commit(shop)
    sh(shop, "config", "filter.broken.clean", "false")
    sh(shop, "config", "filter.broken.required", "true")
    killed(shop, lambda copy: write(copy.path, "data.bin", "paid for\n"))
    r, said, kept = next_run(shop, calib, monkeypatch)
    assert len(said) == 1 and kept == ["S-left-1"] and only_checkout(shop)
    assert (laststand.state_dir(shop) / "out" / f"{r['stamp']}-left-1/data.bin").read_text() == "paid for\n"


def test_what_cannot_be_saved_stays_until_it_can(shop, calib, monkeypatch):
    [copy] = killed(shop, half_done)
    with monkeypatch.context() as during:
        during.setattr(laststand.Worktree, "keep", lambda *_: (_ for _ in ()).throw(OSError(28, "No space left")))
        _, [said], kept = next_run(shop, calib, monkeypatch)
    assert "they could not be saved: [Errno 28] No space left. They are in " + str(copy.path) in said
    assert kept == [] and (copy.path / "src/new.py").exists()
    _, said, kept = next_run(shop, calib, monkeypatch)
    assert len(said) == 1 and "S-left-1.patch" in kept and only_checkout(shop)


def test_git_was_killed_as_well(shop, calib, monkeypatch):
    def cut_off(copy):
        half_done(copy)
        (Path(copy.gitdir) / "index.lock").touch()
    killed(shop, cut_off)
    _, said, kept = next_run(shop, calib, monkeypatch)
    assert len(said) == 1 and "S-left-1.patch" in kept and only_checkout(shop)


def test_there_is_nothing_to_save_in_a_copy_that_no_job_has_seen(shop, calib, monkeypatch):
    """git was still making the first one, and has let go of the second one after a run was through with it."""
    def unfinished(copy):
        (Path(copy.gitdir) / "locked").write_text("initializing")
        (copy.path / "src/a.py").unlink()

    def let_go(copy):
        half_done(copy)
        shutil.rmtree(copy.gitdir)
    killed(shop, unfinished, let_go)
    bench = laststand.state_dir(shop) / "bench"
    bench.mkdir()
    half_done(laststand.Worktree(shop, bench, "HEAD"))  # only tests were at work in there
    _, said, kept = next_run(shop, calib, monkeypatch)
    assert said == kept == [] and only_checkout(shop) and not list(bench.iterdir())


# ------------------------------------------------------------ records that are whole

def test_a_full_disk_leaves_the_last_record_whole(shop, calib, monkeypatch):
    write_text, saved = Path.write_text, []

    def full(self, text, **options):
        if self.name.startswith(("run-", "report-")):
            saved.append(self.name)
            if len(saved) > 2:
                write_text(self, text[:100], **options)
                raise OSError(28, "No space left on device")
        return write_text(self, text, **options)
    monkeypatch.setattr(Path, "write_text", full)
    with pytest.raises(OSError, match="No space left"):
        do(shop, calib, monkeypatch, "todo")
    monkeypatch.undo()
    [r] = [json.loads(f.read_text("utf-8")) for f in (shop.parent / "home/repos").glob("*/run-*.json")]
    assert r["stop"] == "still running" and [j["verdict"] for j in r["jobs"]] == ["unverified"]
    assert not list((shop.parent / "home/repos").glob("*/*.new"))


def test_a_report_that_is_open_in_another_program_is_written_all_the_same(shop, calib, monkeypatch):
    """Windows does not let anybody put another file in its place then."""
    monkeypatch.setattr(laststand.os, "replace", lambda *_: (_ for _ in ()).throw(PermissionError(13, "in use")))
    r = do(shop, calib, monkeypatch, "security")
    assert records(shop)[0]["stop"] == "all jobs done" and "Security audit" in Path(r["report"]).read_text("utf-8")
    assert not list(laststand.state_dir(shop).glob("*.new"))
