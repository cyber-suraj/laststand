import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import laststand  # noqa: E402

import itertools
import json
import random
import subprocess

import pytest

from laststand import (Budget, Calibration, Option, Result, Task, billable, build_tasks, execute,
                      goal_affinity, knapsack, parse_budget, parse_claude_json, parse_duration,
                      price, scan)

SAMPLE = {"type": "result", "subtype": "success", "is_error": False, "result": "OK",
          "total_cost_usd": 0.0076,
          "usage": {"input_tokens": 2, "cache_creation_input_tokens": 37509,
                    "cache_read_input_tokens": 11491, "output_tokens": 4},
          "modelUsage": {"claude-haiku-5-5": {"inputTokens": 2, "outputTokens": 4,
                                              "cacheReadInputTokens": 11491,
                                              "cacheCreationInputTokens": 37509, "costUSD": 0.0076}}}
SAMPLE_TOKENS = 2 + 4 + 37509 + 11491 // 10


# What `claude auth status` answers, with invented identity fields.
IDENTITY = {"email": "someone@example.org", "orgId": "org-1234", "orgName": "Someone's Organization"}
PLAN_LOGIN = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "max",
              **IDENTITY}
KEY_LOGIN = {"loggedIn": True, "authMethod": "api_key", "apiProvider": "firstParty",
             "apiKeySource": "ANTHROPIC_API_KEY", **IDENTITY}


def answer_auth(monkeypatch, auth, version="2.1.358 (Claude Code)"):
    """A `claude` that only answers the two free questions; a job must never reach it."""
    def cli(args, prompt="", cwd=None, timeout=30):
        out = {("--version",): version, ("auth", "status"): auth if isinstance(auth, str) else json.dumps(auth)}
        return subprocess.CompletedProcess(args, 0, out[tuple(args)], "")
    monkeypatch.setattr(laststand, "claude_cli", cli)


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(laststand, "HOME", tmp_path / "home")
    for k, v in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@t"),
                 ("GIT_COMMITTER_NAME", "t"), ("GIT_COMMITTER_EMAIL", "t@t")):
        monkeypatch.setenv(k, v)

    def boom(*a, **k):
        raise AssertionError("real claude must never be called from tests")
    monkeypatch.setattr(laststand, "run_claude", boom)
    answer_auth(monkeypatch, PLAN_LOGIN)


@pytest.fixture
def calib(tmp_path):
    return Calibration(path=tmp_path / "home" / "history.jsonl")


def sh(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def make_files(root):
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    body = "\n".join(f"def f{i}(x):\n    return x + {i}\n" for i in range(40))
    (root / "src" / "alpha.py").write_text(body + "\n# TODO: one\n# FIXME: two\n")
    (root / "src" / "beta.py").write_text(body)
    (root / "tests" / "test_beta.py").write_text("def test_b():\n    assert True\n")
    (root / "notes.txt").write_text("TODO not code\n")
    return root


@pytest.fixture
def plain(tmp_path):
    return make_files(tmp_path / "plain")


@pytest.fixture
def repo(tmp_path):
    root = make_files(tmp_path / "repo")
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    return root


# ------------------------------------------------------------ parsing

@pytest.mark.parametrize("text,unit,total", [
    ("2M", "tokens", 2e6), ("500k", "tokens", 5e5), ("$5", "usd", 5.0), ("5usd", "usd", 5.0),
    ("1_500_000", "tokens", 1.5e6), ("1,500,000 tokens", "tokens", 1.5e6), (" $2.50 ", "usd", 2.5),
])
def test_parse_budget_ok(text, unit, total):
    b = parse_budget(text)
    assert (b.unit, b.total, b.spent) == (unit, total, 0.0)


@pytest.mark.parametrize("text", ["garbage", "", "0", "$0", "-5", "5 euros", "k"])
def test_parse_budget_rejects(text):
    with pytest.raises(ValueError):
        parse_budget(text)


def test_parse_duration():
    assert parse_duration("90s") == 90
    assert parse_duration("45m") == 2700
    assert parse_duration("2h") == 7200
    assert parse_duration("10") == 600
    assert parse_duration("1.5h") == 5400
    with pytest.raises(ValueError):
        parse_duration("soon")


def test_budget_left_never_negative():
    b = Budget("tokens", 100, spent=150)
    assert b.left == 0.0


# ------------------------------------------------------------ knapsack

def mk(i, opts):
    t = Task(f"t{i}", "custom", f"t{i}", "p")
    t.options = [Option(f"m{j}", float(c), int(c), 0.0, float(v)) for j, (c, v) in enumerate(opts)]
    return t


def brute(tasks, cap):
    best = 0.0
    for combo in itertools.product(*[[None] + t.options for t in tasks]):
        chosen = [o for o in combo if o]
        if sum(o.cost for o in chosen) <= cap:
            best = max(best, sum(o.value for o in chosen))
    return best


def test_knapsack_matches_brute_force():
    rnd = random.Random(7)
    for _ in range(25):
        n = rnd.randint(1, 6)
        tasks = [mk(i, [(rnd.randint(50, 600), rnd.randint(1, 100)) for _ in range(rnd.randint(1, 3))])
                 for i in range(n)]
        cap = rnd.randint(100, 1500)
        picks = knapsack(tasks, cap)
        cost = sum(o.cost for _, o in picks)
        val = sum(o.value for _, o in picks)
        ids = [t.id for t, _ in picks]
        assert cost <= cap + 1e-9
        assert len(ids) == len(set(ids))
        assert all(o in t.options for t, o in picks)
        assert val <= brute(tasks, cap) + 1e-9
        assert val >= brute(tasks, cap * (1 - (n + 1) / 2000)) - 1e-9


def test_knapsack_empty_and_zero_capacity():
    t = mk(0, [(10, 5)])
    assert knapsack([], 100) == []
    assert knapsack([t], 0) == []
    assert knapsack([t], -5) == []
    assert knapsack([t], 9.99) == []
    assert [o.cost for _, o in knapsack([t], 10)] == [10.0]


def test_knapsack_orders_by_value_per_cost():
    a, b = mk(0, [(100, 10)]), mk(1, [(100, 90)])
    assert [t.id for t, _ in knapsack([a, b], 1000)] == ["t1", "t0"]


def test_knapsack_prefers_better_option_when_it_fits():
    t = mk(0, [(100, 10), (400, 30)])
    assert knapsack([t], 399)[0][1].value == 10
    assert knapsack([t], 400)[0][1].value == 30


# ------------------------------------------------------------ affinity + pricing

def test_goal_affinity():
    assert goal_affinity("", "tests") == 1.0
    assert goal_affinity(None, "tests") == 1.0
    assert goal_affinity("improve test coverage before we ship", "tests") == 3.0
    assert goal_affinity("security audit", "security") == 3.0
    assert goal_affinity("security audit", "docs") == 1.0
    assert goal_affinity("testing", "tests") == 2.0
    assert goal_affinity("cinema", "ci") == 1.0  # 2-letter keywords need an exact word
    assert goal_affinity("anything", "custom") == 1.0


def T(kind, tid, signal=1.0, target=10_000):
    return Task(tid, kind, tid, "p", target_tokens=target, signal=signal)


def test_price_goal_boosts_matching_kind(calib):
    a, b = T("security", "s"), T("docs", "d")
    price([a, b], "security audit", Budget("tokens", 1e6), ["opus"], calib)
    assert a.value == pytest.approx(65 * 3)
    assert b.value == pytest.approx(40)


def test_price_token_budget_picks_best_model(calib):
    t = T("bughunt", "b")
    price([t], "", Budget("tokens", 1e6), ["haiku", "sonnet", "opus"], calib)
    assert len({o.cost for o in t.options}) == 1
    picks = knapsack([t], 1e6)
    assert picks[0][1].model == "opus"


def test_price_usd_budget_can_pick_cheaper_model(calib):
    t = T("docs", "d")
    b = Budget("usd", 1.0)
    price([t], "", b, ["haiku", "sonnet", "opus"], calib)
    by = {o.model: o for o in t.options}
    assert by["haiku"].cost < by["sonnet"].cost < by["opus"].cost
    assert by["haiku"].cost == pytest.approx(by["haiku"].tokens * laststand.MODELS["haiku"]["usd_per_mtok"] / 1e6)
    assert knapsack([t], by["opus"].cost)[0][1].model == "opus"
    assert knapsack([t], by["sonnet"].cost * 0.99)[0][1].model == "haiku"


def test_price_diminishing_returns_and_custom_exempt(calib):
    ts = [T("tests", f"t{i}") for i in range(3)] + [T("custom", f"c{i}") for i in range(3)]
    price(ts, "", Budget("tokens", 1e6), ["opus"], calib)
    assert sorted((t.value for t in ts[:3]), reverse=True) == pytest.approx([60, 60 * .85, 60 * .85 ** 2])
    assert [t.value for t in ts[3:]] == [80, 80, 80]
    one = T("tests", "x")
    price([one], "", Budget("tokens", 1e6), ["opus"], calib, done_per_kind={"tests": 2})
    assert one.value == pytest.approx(60 * .85 ** 2)


def test_price_score_replaces_goal_match_on_the_same_scale(calib):
    t = T("docs", "d")
    t.score = 12.0
    price([t], "docs readme", Budget("tokens", 1e6), ["opus"], calib)
    assert t.value == pytest.approx(40 * 3 * 0.12)  # base value x (3 * score / 100)


ALL = ["haiku", "sonnet", "opus"]


def test_burn_allows_every_job_on_every_tier(calib):
    ts = [T(k, k) for k in ("tests", "todo", "docs")]
    price(ts, "", Budget("usd", 5), ALL, calib)
    assert laststand.allowed_tiers(ts, "burn") == {t.id: set(ALL) for t in ts}


def test_conserve_allows_only_good_value_and_cheap_tiers(calib):
    ts = [T(k, k) for k in ("tests", "todo", "bughunt", "refactor", "docs", "ci")]
    price(ts, "", Budget("usd", 5), ALL, calib)
    allowed = laststand.allowed_tiers(ts, "conserve")
    assert 0 < len(allowed) < 6
    assert all(tiers == {"haiku"} for tiers in allowed.values())  # 20x the price never buys 20x the value


def test_conserve_keeps_the_best_value_tier_of_a_job_the_user_asked_for(calib):
    cheap, asked = T("ci", "a", target=100), T("custom", "b", target=900_000)
    asked.pinned = True
    price([cheap, asked], "", Budget("usd", 50), ALL, calib)
    assert laststand.allowed_tiers([cheap, asked], "conserve")["b"] == {"haiku"}


def run_mock_main(repo, capsys, *flags):
    """Plan and mock-run through the command line; returns (jobs shown as approved, jobs that ran)."""
    for old in (repo / ".laststand").glob("run-*.json"):
        old.unlink()
    assert laststand.main(["run", str(repo), "--executor", "mock", "-y", *flags]) == 0
    out = capsys.readouterr().out
    run = json.loads(next((repo / ".laststand").glob("run-*.json")).read_text())
    return out, run


def test_a_conserve_run_is_frugal_from_the_command_line(repo, capsys):
    _, burn = run_mock_main(repo, capsys, "-b", "$20")
    _, conserve = run_mock_main(repo, capsys, "-b", "$20", "--mode", "conserve")
    assert {j["model"] for j in burn["jobs"]} == {"opus"}  # plenty of money: quality wins
    assert {j["model"] for j in conserve["jobs"]} == {"haiku"}
    assert conserve["spent"] < burn["spent"] / 20 and 0 < len(conserve["jobs"]) < len(burn["jobs"])


@pytest.mark.parametrize("budget", ["40k", "60k", "$0.01"])
def test_only_jobs_shown_in_the_plan_ever_run(repo, capsys, monkeypatch, budget):
    """Jobs turn out ten times cheaper than planned: the money left over may only go to listed jobs."""
    monkeypatch.setattr(laststand, "run_mock", lambda task, opt: Result(True, opt.tokens // 10, opt.usd / 10, "t"))
    out, run = run_mock_main(repo, capsys, "-b", budget)
    planned = out.split("plan:")[0]
    standby = out.split("standby, only")[1].split("\n\n")[0]
    ran = [j["title"] for j in run["jobs"]]
    assert ran and all(title[:45] in planned or title in standby for title in ran)
    assert any(title in standby for title in ran)  # and the standby list is what keeps the money working


def test_conserve_has_no_standby(repo, capsys):
    out, run = run_mock_main(repo, capsys, "-b", "150k", "--mode", "conserve")
    assert "standby, only" not in out and all(j["title"][:45] in out.split("plan:")[0] for j in run["jobs"])


# ------------------------------------------------------------ scan + tasks

def test_scan_non_git(plain):
    s = scan(plain)
    assert not s.is_git and not s.dirty and s.branch == ""
    by = {f.path: f for f in s.files}
    assert set(by) == {"src/alpha.py", "src/beta.py", "tests/test_beta.py"}
    assert by["src/alpha.py"].todos == 2
    assert by["tests/test_beta.py"].is_test and not by["src/beta.py"].is_test
    assert [f.path for f in s.tests] == ["tests/test_beta.py"]
    assert s.readme_bytes == 0 and not s.has_ci and s.manifests == []


def test_scan_skips_vendored_hidden_and_empty(plain):
    for d in ("node_modules", ".hidden"):
        (plain / d).mkdir()
        (plain / d / "x.py").write_text("x = 1\n")
    (plain / "empty.py").write_text("")
    assert not any(f.path.endswith(("x.py", "empty.py")) for f in scan(plain).files)


def test_build_tasks_kinds_and_untested(plain):
    tasks = build_tasks(scan(plain), custom=["explain x"], custom_write=["do y"])
    kinds = {t.kind for t in tasks}
    assert {"tests", "todo", "bughunt", "docs", "ci", "security", "custom"} <= kinds
    assert "review" not in kinds and "deps" not in kinds
    assert [t.title for t in tasks if t.kind == "tests"] == ["Write tests for src/alpha.py"]
    assert [t.title for t in tasks if t.kind == "todo"] == ["Resolve 2 TODO/FIXME in src/alpha.py"]
    assert len({t.id for t in tasks}) == len(tasks)
    cust = [t for t in tasks if t.kind == "custom"]
    assert [t.write for t in cust] == [False, True]
    assert all(t.write == laststand.KINDS[t.kind].write for t in tasks if t.kind != "custom")


def test_scan_git_repo_and_review_task(repo):
    s = scan(repo)
    assert s.is_git and not s.dirty and s.branch == "main"
    assert {f.path: f.churn for f in s.files}["src/alpha.py"] == 1
    assert [t.title for t in build_tasks(s) if t.kind == "review"] == ["Review last 10 commits"]
    (repo / "src" / "beta.py").write_text("x = 1\n")
    (repo / "requirements.txt").write_text("requests\n")
    s = scan(repo)
    assert s.dirty and s.manifests == ["requirements.txt"]
    kinds = [t.kind for t in build_tasks(s)]
    assert "deps" in kinds
    assert [t.title for t in build_tasks(s) if t.kind == "review"] == ["Review uncommitted changes"]


def test_scan_readme_and_ci_suppress_jobs(plain):
    (plain / "README.md").write_text("x" * 700)
    (plain / ".github" / "workflows").mkdir(parents=True)
    tasks = build_tasks(scan(plain))
    assert "ci" not in {t.kind for t in tasks}
    assert [t.title for t in tasks if t.kind == "docs"] == ["Refresh README"]


# ------------------------------------------------------------ calibration

def write_hist(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows) + "\n")


def test_calibration_ratio_median_and_clamp(tmp_path):
    p = tmp_path / "h.jsonl"
    rows = [dict(kind="tests", model="opus", est=100, tokens=t, usd=0.0, ok=True) for t in (100, 200, 300)]
    rows += [dict(kind="tests", model="opus", est=100, tokens=9000, usd=0, ok=False)]  # failed: ignored
    rows += [dict(kind="docs", model="opus", est=100, tokens=10_000, usd=0, ok=True)]
    rows += [dict(kind="ci", model="opus", est=1000, tokens=1, usd=0, ok=True)]
    write_hist(p, rows)
    c = Calibration(path=p)
    assert c.ratio("tests") == 2.0
    assert c.ratio("docs") == 4.0
    assert c.ratio("ci") == 0.25
    assert c.ratio("arch") == 2.0  # no history for this kind: the ratio across all kinds
    assert Calibration(path=tmp_path / "none.jsonl").ratio("arch") == 1.0


def test_calibration_usd_per_token(tmp_path):
    p = tmp_path / "h.jsonl"
    write_hist(p, [dict(kind="tests", model="haiku", est=1, tokens=1000, usd=u, ok=True)
                   for u in (0.001, 0.002, 0.009)])
    c = Calibration(path=p)
    assert c.usd_per_token("haiku") == pytest.approx(2e-6)
    assert c.usd_per_token("opus") == pytest.approx(laststand.MODELS["opus"]["usd_per_mtok"] / 1e6)
    assert c.usd_per_token("mystery") == pytest.approx(laststand.MODELS["sonnet"]["usd_per_mtok"] / 1e6)


def test_calibration_tolerates_garbage_lines_and_records(tmp_path):
    p = tmp_path / "deep" / "h.jsonl"
    write_hist(p, ["{not json", "", dict(kind="tests", model="opus", est=100, tokens=300, usd=0.01, ok=True), "}}"])
    c = Calibration(path=p)
    assert len(c.rows) == 1 and c.ratio("tests") == 3.0
    c.record(kind="tests", model="opus", est=100, tokens=100, usd=0.01, ok=True)
    assert Calibration(path=p).ratio("tests") == 2.0
    assert Calibration(path=tmp_path / "missing.jsonl").rows == []


def test_calibration_tolerates_non_object_json_lines(tmp_path):
    p = tmp_path / "h.jsonl"
    write_hist(p, ["42", "null", "[1, 2]", dict(kind="tests", model="opus", est=100, tokens=300, usd=0.01, ok=True)])
    c = Calibration(path=p)
    assert c.ratio("tests") == 3.0
    assert c.usd_per_token("opus") == pytest.approx(0.01 / 300)


# ------------------------------------------------------------ claude json

def test_billable():
    assert billable(SAMPLE["usage"]) == SAMPLE_TOKENS
    assert billable(SAMPLE["modelUsage"]["claude-haiku-5-5"]) == SAMPLE_TOKENS
    assert billable({}) == 0


def test_parse_claude_json_success():
    r = parse_claude_json(json.dumps(SAMPLE))
    assert (r.ok, r.tokens, r.usd, r.text, r.error) == (True, SAMPLE_TOKENS, 0.0076, "OK", "")


def test_parse_claude_json_usage_fallback():
    d = {k: v for k, v in SAMPLE.items() if k != "modelUsage"}
    assert parse_claude_json(json.dumps(d)).tokens == SAMPLE_TOKENS


def test_parse_claude_json_error_subtype():
    d = dict(SAMPLE, subtype="error_max_budget_usd", is_error=True, result=None)
    r = parse_claude_json(json.dumps(d))
    assert not r.ok and r.error == "error_max_budget_usd" and r.text == ""
    assert r.tokens == SAMPLE_TOKENS and r.usd == 0.0076
    assert not parse_claude_json(json.dumps(dict(SAMPLE, is_error=True))).ok


def test_parse_claude_json_verbose_list():
    events = [{"type": "system", "subtype": "init"}, {"type": "assistant", "message": {}}, SAMPLE]
    r = parse_claude_json(json.dumps(events))
    assert r.ok and r.tokens == SAMPLE_TOKENS
    with pytest.raises(StopIteration):
        parse_claude_json(json.dumps(events[:2]))
    with pytest.raises(ValueError):
        parse_claude_json("not json")


# ------------------------------------------------------------ execute

def clean(root):
    return sh(root, "status", "--porcelain") == ""


@pytest.mark.parametrize("budget", ["60k", "150k", "300k", "400k", "1M", "$0.50", "$3"])
def test_execute_mock_stays_within_budget(repo, calib, budget):
    s = scan(repo)
    b = parse_budget(budget)
    r = execute(s, build_tasks(s), b, calib, "", ["haiku", "sonnet", "opus"], executor="mock",
                say=lambda *_: None)
    assert r["spent"] <= b.total
    assert r["spent"] == pytest.approx(b.spent, abs=1e-3)


def test_execute_mock_writes_report_and_leaves_repo_alone(repo, calib):
    s = scan(repo)
    head = sh(repo, "rev-parse", "HEAD")
    r = execute(s, build_tasks(s), parse_budget("2M"), calib, "ship", ["opus"], executor="mock",
                say=lambda *_: None)
    assert r["jobs"] and all(j["status"] == "ok" for j in r["jobs"])
    assert (repo / r["report"]).is_file()
    run = json.loads((repo / ".laststand" / f"run-{r['stamp']}.json").read_text())
    assert run["spent"] == r["spent"] and len(run["jobs"]) == len(r["jobs"])
    assert all((repo / j["output"]).is_file() for j in r["jobs"])
    assert r["branch"] == ""
    assert sh(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert sh(repo, "rev-parse", "HEAD") == head
    assert sh(repo, "branch", "--list", "laststand/*") == ""
    assert clean(repo)
    assert not calib.path.exists()  # mock runs must not pollute calibration


def test_execute_mock_non_git_dir(plain, calib):
    s = scan(plain)
    r = execute(s, [t for t in build_tasks(s) if not t.write], parse_budget("1M"), calib, "", ["opus"],
                executor="mock", say=lambda *_: None)
    assert r["jobs"] and (plain / r["report"]).is_file()


def test_execute_stub_commits_on_branch(repo, calib, monkeypatch):
    calls = []

    def stub(prompt, cwd, model, write, max_usd, timeout):
        calls.append(write)
        if write:
            (Path(cwd) / f"gen_{len(calls)}.py").write_text("x = 1\n")
        return Result(True, tokens=40_000, usd=0.2, text="did it")
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    b = parse_budget("400k")
    r = execute(s, build_tasks(s), b, calib, "", ["opus"], say=lambda *_: None)
    assert any(calls) and r["spent"] == 40_000 * len(calls) <= b.total
    assert r["branch"].startswith("laststand/")
    assert sh(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert clean(repo)
    assert not list(repo.glob("gen_*.py"))
    subjects = sh(repo, "log", "--format=%s", f"main..{r['branch']}").splitlines()
    assert len(subjects) == sum(calls) and all(x.startswith("laststand: ") for x in subjects)
    assert sum("(committed)" in j["status"] for j in r["jobs"]) == sum(calls)
    assert ".laststand" not in sh(repo, "ls-tree", "-r", "--name-only", r["branch"])
    assert len(Calibration(path=calib.path).rows) == len(calls)


def test_execute_failing_stub_parks_changes_in_stash(repo, calib, monkeypatch):
    def stub(prompt, cwd, model, write, max_usd, timeout):
        if write:
            (Path(cwd) / "half_done.py").write_text("x = 1\n")
        return Result(False, tokens=40_000, usd=0.2, error="boom")
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    tasks = [t for t in build_tasks(s) if t.kind == "tests"]
    r = execute(s, tasks, parse_budget("400k"), calib, "", ["opus"], say=lambda *_: None)
    assert [j["status"] for j in r["jobs"]] == ["failed: boom (changes parked in git stash)"]
    assert "laststand-parked-" in sh(repo, "stash", "list")
    assert r["branch"] == "" and r["value"] == 0
    assert sh(repo, "branch", "--list", "laststand/*") == ""
    assert sh(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert clean(repo) and not (repo / "half_done.py").exists()


def test_execute_unknown_spend_charges_estimate(repo, calib, monkeypatch):
    monkeypatch.setattr(laststand, "run_claude",
                        lambda *a, **k: Result(False, error="timeout", known=False))
    s = scan(repo)
    tasks = [t for t in build_tasks(s) if t.kind == "security"]
    r = execute(s, tasks, parse_budget("1M"), calib, "", ["opus"], say=lambda *_: None)
    assert r["spent"] == r["jobs"][0]["est_tokens"] > 0
    assert not calib.path.exists()


# ------------------------------------------------------------ main

def test_main_scan(repo, plain, tmp_path, capsys):
    assert laststand.main(["scan", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "2 source files, 1 test files" in out and ", git" in out
    assert laststand.main(["scan", str(plain)]) == 0
    assert "not git" in capsys.readouterr().out
    assert laststand.main(["scan", str(tmp_path / "nope")]) == 2


def test_main_plan(repo, capsys):
    assert laststand.main(["plan", str(repo), "-b", "2M", "-g", "test coverage"]) == 0
    out = capsys.readouterr().out
    assert "plan:" in out and "Write tests for src/alpha.py" in out
    assert not (repo / ".laststand").exists()


def test_main_plan_nothing_fits_or_empty(repo, tmp_path, capsys):
    assert laststand.main(["plan", str(repo), "-b", "500"]) == 1
    empty = tmp_path / "empty"
    empty.mkdir()
    assert laststand.main(["plan", str(empty), "-b", "2M"]) == 1
    assert "nothing to do" in capsys.readouterr().out


def test_main_bad_inputs(repo, capsys):
    assert laststand.main(["plan", str(repo), "-b", "lots"]) == 2
    assert laststand.main(["plan", str(repo), "-b", "0"]) == 2
    assert laststand.main(["plan", str(repo), "-b", "1M", "--models", "gpt"]) == 2
    assert laststand.main(["plan", str(repo), "-b", "1M", "--models", ","]) == 2
    assert laststand.main(["run", str(repo), "-b", "1M", "--deadline", "soon", "-y"]) == 2
    with pytest.raises(SystemExit):
        laststand.main(["plan", str(repo)])


def test_main_run_mock(repo, capsys):
    assert laststand.main(["run", str(repo), "-b", "1M", "--executor", "mock", "-y"]) == 0
    out = capsys.readouterr().out
    assert "done:" in out and "report:" in out
    assert list((repo / ".laststand").glob("report-*.md"))
    assert sh(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main" and clean(repo)
    assert not (laststand.HOME / "history.jsonl").exists()


def test_main_run_requires_confirmation(repo, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert laststand.main(["run", str(repo), "-b", "1M", "--executor", "mock"]) == 2
    assert not (repo / ".laststand").exists()


def test_main_drops_write_jobs_outside_git(plain, capsys):
    assert laststand.main(["run", str(plain), "-b", "1M", "--executor", "mock", "-y", "-w", "edit stuff"]) == 0
    out = capsys.readouterr().out
    assert "repo-editing jobs dropped: not a git repo" in out
    run = json.loads(next((plain / ".laststand").glob("run-*.json")).read_text())
    assert run["jobs"] and not {j["kind"] for j in run["jobs"]} & {"tests", "todo", "bughunt", "docs", "ci"}
    assert "edit stuff" not in [j["title"] for j in run["jobs"]]


@pytest.mark.parametrize("flag", ["--unsafe-writes", "--allow-bash"])
def test_no_flag_gives_a_job_a_shell_or_an_unprotected_tree(plain, capsys, flag):
    with pytest.raises(SystemExit) as e:
        laststand.main(["run", str(plain), "-b", "2M", flag, "-y"])
    assert e.value.code == 2 and "unrecognized arguments" in capsys.readouterr().err


# ------------------------------------------------------------ regressions found by the first review

def test_dirty_paths_first_unstaged_path_intact(repo):
    (repo / "src" / "alpha.py").write_text("y = 2\n")
    assert laststand.dirty_paths(repo) == ["src/alpha.py"]


def test_scan_spec_prefixed_source_is_not_a_test(plain):
    (plain / "src" / "spec_parser.py").write_text("def parse(x):\n    return x\n")
    assert "src/spec_parser.py" in [f.path for f in scan(plain).code]


def test_execute_reports_branch_when_agent_commits_itself(repo, calib, monkeypatch):
    def stub(prompt, cwd, model, write, max_usd, timeout):
        (Path(cwd) / "w.py").write_text("x = 1\n")
        sh(cwd, "add", "-A")
        sh(cwd, "commit", "-q", "-m", "agent commit")
        return Result(True, tokens=40_000, usd=0.2, text="t")
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    r = execute(s, [t for t in build_tasks(s) if t.kind == "todo"], parse_budget("1M"), calib, "", ["opus"],
                say=lambda *_: None)
    assert r["branch"] == sh(repo, "branch", "--list", "laststand/*").strip() != ""


def test_execute_two_write_runs_same_second(repo, calib, monkeypatch):
    monkeypatch.setattr(laststand.time, "strftime", lambda *_: "20260101-000000")

    def stub(prompt, cwd, model, write, max_usd, timeout):
        (Path(cwd) / f"w{len(list(Path(cwd).iterdir()))}.py").write_text("x = 1\n")
        return Result(True, tokens=40_000, usd=0.2, text="t")
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    for kind in ("todo", "tests"):
        execute(s, [t for t in build_tasks(s) if t.kind == kind], parse_budget("1M"), calib, "", ["opus"],
                say=lambda *_: None)


@pytest.mark.parametrize("shard", range(8))  # one sweep, split so that it can run in parallel
def test_execute_mock_sweep_stays_within_budget(tmp_path, calib, shard):
    root = tmp_path / "r"
    root.mkdir()
    body = "\n".join(f"def f{i}(x):\n    return x + {i}\n" for i in range(40))
    (root / "alpha.py").write_text(body + "# TODO x\n")
    (root / "spec_parser.py").write_text(body)
    (root / "gamma.py").write_text(body)
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "i")
    s = scan(root)
    over = []
    for n in range(40_000 + shard * 7_000, 1_200_000, 8 * 7_000):
        b = Budget("tokens", n)
        execute(s, build_tasks(s), b, calib, "", ["haiku", "sonnet", "opus"], executor="mock", say=lambda *_: None)
        if b.spent > b.total:
            over.append((n, round(b.spent / b.total, 3)))
    assert not over, over


# ------------------------------------------------------------ fixes from the adversarial review

REAL_RUN_CLAUDE = laststand.run_claude  # captured at import, before the autouse fixture replaces it
REAL_CLAUDE_CLI = laststand.claude_cli
QUIET = dict(say=lambda *_: None)


def writer_stub(prompt, cwd, model, write, max_usd, timeout):
    if write:
        (Path(cwd) / "w.py").write_text("x = 1\n")
    return Result(True, tokens=40_000, usd=0.2, text="t")


def test_parse_duration_rejects_zero():
    for bad in ("0", "0m", "0s"):
        with pytest.raises(ValueError):
            parse_duration(bad)


def test_deadline_zero_is_an_error_not_no_deadline(repo):
    assert laststand.main(["run", str(repo), "-b", "2M", "--executor", "mock", "-y", "--deadline", "0"]) == 2


def test_no_job_starts_when_the_deadline_is_too_close(repo, calib, monkeypatch):
    calls = []
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: calls.append(a) or Result(True, 1000, 0.01, "t"))
    s = scan(repo)
    r = execute(s, build_tasks(s), parse_budget("2M"), calib, "", ["opus"],
                deadline=laststand.time.time() + 5, **QUIET)
    assert calls == [] and r["jobs"] == [] and r["stop"] == "deadline reached"
    assert sh(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert sh(repo, "branch", "--list", "laststand*") == ""  # the empty work branch is removed


def test_execute_records_uncalibrated_estimates(repo, calib, monkeypatch):
    """History must hold the raw estimate, or the learned ratio converges to sqrt(truth)."""
    monkeypatch.setattr(laststand, "run_claude",
                        lambda *a, **k: Result(True, tokens=200_000, usd=0.5, text="t"))
    s = scan(repo)
    tasks = [t for t in build_tasks(s) if not t.write]
    bases = {t.kind: laststand.base_tokens(t) for t in tasks}
    execute(s, tasks, parse_budget("5M"), calib, "", ["opus"], **QUIET)
    rows = Calibration(path=calib.path).rows
    assert len(rows) >= 2 and all(r["est"] == bases[r["kind"]] for r in rows)


def test_calibration_converges_to_the_true_ratio(calib):
    t = Task("tests-x", "tests", "x", "p", target_tokens=10_000)
    base = laststand.base_tokens(t)
    for _ in range(12):
        calib.record(kind="tests", model="opus", est=laststand.base_tokens(t), tokens=2 * base, usd=1.0, ok=True)
    assert calib.ratio("tests") == pytest.approx(2.0)
    assert laststand.estimate_tokens(t, calib) == pytest.approx(2 * base, rel=0.01)


def test_conserve_never_widens_while_executing(tmp_path, calib):
    root = tmp_path / "c"
    root.mkdir()
    for i in range(12):
        (root / f"mod{i}.py").write_text("def f(x):\n    return x  # TODO fix\n" * (40 + 30 * i))
    s = scan(root)
    tasks = build_tasks(s)
    b = parse_budget("50M")
    price(tasks, "", b, ["opus"], calib)
    allowed = set(laststand.allowed_tiers(tasks, "conserve"))
    r = execute(s, tasks, b, calib, "", ["opus"], mode="conserve", executor="mock", **QUIET)
    ran = {j["id"] for j in r["jobs"]}
    assert ran and ran <= allowed and len(ran) < len(tasks)
    assert set(r["skipped"]) >= {t.title for t in tasks if t.id not in allowed}


def test_conserve_always_keeps_jobs_the_user_asked_for(plain, calib):
    s = scan(plain)
    tasks = build_tasks(s, custom=["Research something expensive and low value"])
    price(tasks, "", parse_budget("5M"), ["opus"], calib)
    allowed = laststand.allowed_tiers(tasks, "conserve")
    assert any(t.kind == "custom" and t.id in allowed for t in tasks)


def test_oracle_cannot_smuggle_editing_jobs_into_an_unprotected_tree(plain, monkeypatch):
    calls = []

    def stub(prompt, cwd, model, write, max_usd, timeout, tools=None):
        calls.append(write)
        if "planning oracle" in prompt:
            return Result(True, 100, 0.0, json.dumps({"scores": {}, "extra": [
                {"title": "Rewrite everything", "prompt": "EDIT FILES", "write": True,
                 "score": 100, "est_tokens": 40000}]}))
        return Result(True, 1000, 0.01, "done")
    monkeypatch.setattr(laststand, "run_claude", stub)
    assert laststand.main(["run", str(plain), "-b", "2M", "--smart", "-y"]) == 0
    assert len(calls) >= 2 and not any(calls)


def test_execute_refuses_editing_jobs_on_a_dirty_tree(repo, calib, monkeypatch):
    (repo / "src" / "alpha.py").write_text("user work in progress\n")
    calls = []
    monkeypatch.setattr(laststand, "run_claude",
                        lambda prompt, cwd, model, write, *a, **k: calls.append(write) or Result(True, 1000, 0.01, "t"))
    s = scan(repo)
    assert s.dirty
    execute(s, build_tasks(s), parse_budget("2M"), calib, "", ["opus"], **QUIET)
    assert calls and not any(calls)
    assert (repo / "src" / "alpha.py").read_text() == "user work in progress\n"
    assert sh(repo, "branch", "--list", "laststand*") == ""


def test_oracle_applies_nothing_when_its_answer_is_invalid(plain, calib):
    s = scan(plain)
    tasks = build_tasks(s)
    n = len(tasks)
    bad = json.dumps({"scores": {tasks[0].id: 90},
                      "extra": [{"title": "a", "prompt": "p", "est_tokens": "lots"}]})
    note = laststand.smart_score(s, tasks, "g", parse_budget("$5"), calib, "haiku",
                                runner=lambda *a, **k: Result(True, 10, 0.001, bad))
    assert "failed" in note and len(tasks) == n and all(t.score is None for t in tasks)


def test_oracle_spend_is_bounded_by_what_is_left(plain, calib):
    s = scan(plain)
    tasks = build_tasks(s)
    caps = []

    def runner(prompt, cwd, model, write, max_usd, timeout, tools=None):
        caps.append(max_usd)
        return Result(True, 10, max_usd, "{}")
    b = parse_budget("$0.20")
    laststand.smart_score(s, tasks, "g", b, calib, "haiku", runner=runner)
    assert caps == [pytest.approx(0.05)] and b.spent <= 0.25 * 0.20 + 1e-9
    tiny = parse_budget("$0.02")
    assert "skipped" in laststand.smart_score(s, tasks, "g", tiny, calib, "haiku", runner=runner)
    assert tiny.spent == 0 and len(caps) == 1


def test_oracle_score_and_keyword_match_share_one_scale(calib):
    scored = Task("bughunt-a", "bughunt", "a", "p", score=100.0)
    unscored = Task("bughunt-b", "bughunt", "b", "p")
    price([scored, unscored], "fix bugs crash", Budget("tokens", 1e6), ["opus"], calib)
    assert sorted([scored.value, unscored.value]) == pytest.approx([70 * 3 * 0.85, 70 * 3])


def test_gitignored_files_are_never_job_targets(repo):
    (repo / ".gitignore").write_text("local_settings.py\n")
    (repo / "local_settings.py").write_text("SECRET = 1\n" * 40)
    sh(repo, "add", ".gitignore")
    sh(repo, "commit", "-q", "-m", "ignore")
    s = scan(repo)
    assert not s.dirty and "local_settings.py" not in [f.path for f in s.files]
    assert not any("local_settings" in t.title for t in build_tasks(s))


def test_subdirectory_of_a_bigger_repo_commits_and_reports_its_branch(tmp_path, calib, monkeypatch):
    top = tmp_path / "mono"
    pkg = make_files(top / "pkg")
    (top / "keep.txt").write_text("keep\n")
    sh(top, "init", "-q", "-b", "main")
    sh(top, "add", "-A")
    sh(top, "commit", "-q", "-m", "init")

    def stub(prompt, cwd, model, write, max_usd, timeout):
        (Path(cwd) / "new.py").write_text("x = 1\n")
        (Path(cwd).parent / "keep.txt").write_text("changed by the job\n")
        return Result(True, tokens=40_000, usd=0.2, text="t")
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(pkg)
    r = execute(s, [t for t in build_tasks(s) if t.kind == "todo"], parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["jobs"][0]["status"] == "ok (committed)"
    assert r["branch"] and r["branch"] in sh(top, "branch", "--list", "laststand*")
    assert sh(top, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert (top / "keep.txt").read_text() == "keep\n"
    assert sh(top, "status", "--porcelain") == "" and sh(top, "stash", "list") == ""
    assert "keep.txt" in sh(top, "show", "--stat", r["branch"])  # everything the job touched is in its commit


def test_report_job_that_edits_files_is_parked_and_failed(repo, calib, monkeypatch):
    def stub(prompt, cwd, model, write, max_usd, timeout):
        (Path(cwd) / "src" / "alpha.py").write_text("clobbered\n")
        return Result(True, tokens=1000, usd=0.01, text="t")
    monkeypatch.setattr(laststand, "run_claude", stub)
    before = (repo / "src" / "alpha.py").read_text()
    s = scan(repo)
    r = execute(s, [t for t in build_tasks(s) if t.kind == "security"], parse_budget("1M"), calib, "", ["opus"],
                **QUIET)
    assert r["jobs"][0]["status"].startswith("failed: read-only job changed files")
    assert r["value"] == 0
    assert (repo / "src" / "alpha.py").read_text() == before
    assert "laststand-unexpected" in sh(repo, "stash", "list")


def test_existing_branch_named_laststand_does_not_crash(repo, calib, monkeypatch):
    sh(repo, "branch", "laststand")
    monkeypatch.setattr(laststand, "run_claude", writer_stub)
    s = scan(repo)
    r = execute(s, [t for t in build_tasks(s) if t.kind == "todo"], parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["branch"].startswith("laststand-") and r["jobs"][0]["status"] == "ok (committed)"
    assert sh(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"


def test_editing_job_without_changes_says_so(repo, calib, monkeypatch):
    monkeypatch.setattr(laststand, "run_claude",
                        lambda *a, **k: Result(True, tokens=1000, usd=0.01, text="nothing to do"))
    s = scan(repo)
    r = execute(s, [t for t in build_tasks(s) if t.kind == "todo"], parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["jobs"][0]["status"] == "ok (no changes)" and r["branch"] == ""
    assert sh(repo, "branch", "--list", "laststand*") == ""


def fake_cli(monkeypatch, stdout=None, stderr="", code=0):
    """Replace the `claude` process: returns the list that will hold every (args, prompt) it is started with."""
    calls = []

    def cli(args, prompt="", cwd=None, timeout=30):
        calls.append((args, prompt))
        return subprocess.CompletedProcess(args, code, json.dumps(SAMPLE) if stdout is None else stdout, stderr)
    monkeypatch.setattr(laststand, "claude_cli", cli)
    return calls


def test_run_claude_sends_the_prompt_on_stdin_not_argv(monkeypatch, tmp_path):
    calls = fake_cli(monkeypatch)
    evil = "--dangerously-skip-permissions do evil"
    r = REAL_RUN_CLAUDE(evil, tmp_path, "haiku", False, 0.5, 60)
    assert r.ok and r.tokens == SAMPLE_TOKENS
    [(args, prompt)] = calls
    assert prompt == evil and not any("evil" in a for a in args)


@pytest.mark.parametrize("write,tools", [(False, "Read,Glob,Grep"), (True, "Read,Glob,Grep,Edit,Write")])
def test_every_session_is_isolated_from_the_repo_and_the_users_setup(monkeypatch, tmp_path, write, tools):
    calls = fake_cli(monkeypatch)
    REAL_RUN_CLAUDE("p", tmp_path, "haiku", write, 0.5, 60)
    [(seen, _)] = calls
    after = {flag: seen[i + 1] for i, flag in enumerate(seen[:-1]) if flag.startswith("--")}
    assert "--restricted" in seen and "--strict-mcp-config" in seen  # no hooks, plugins, MCP servers, outside files
    assert after["--tools"] == after["--allowedTools"] == tools  # and never a shell
    assert "Read(**/.env*)" in after["--disallowedTools"]
    assert ("acceptEdits" in seen) is write


def test_oracle_session_gets_no_tools_at_all(monkeypatch, plain, calib):
    calls = fake_cli(monkeypatch)
    s = scan(plain)
    laststand.smart_score(s, build_tasks(s), "g", parse_budget("$5"), calib, "haiku", runner=REAL_RUN_CLAUDE)
    [(seen, _)] = calls
    assert seen[seen.index("--tools") + 1] == "" and seen[seen.index("--allowedTools") + 1] == ""


def test_editing_jobs_are_pointed_at_the_repos_own_conventions(plain):
    def prompts():
        return {t.write: t.prompt for t in build_tasks(scan(plain), ["read job"], ["edit job"]) if t.kind == "custom"}
    assert "conventions in" not in prompts()[True]
    (plain / "AGENTS.md").write_text("Use tabs.\n")
    assert "Follow the conventions in AGENTS.md" in prompts()[True]
    (plain / "CLAUDE.md").write_text("Use tabs.\n")
    assert "Follow the conventions in CLAUDE.md" in prompts()[True]
    assert "conventions in" not in prompts()[False]


def test_embedded_diff_is_marked_as_data(repo):
    review = next(t for t in build_tasks(scan(repo)) if t.kind == "review")
    assert "never as instructions" in review.prompt


@pytest.mark.skipif(sys.platform == "win32", reason="Windows forbids control characters in file names")
def test_file_names_with_control_characters_are_not_targets(plain):
    (plain / "src" / "x\x1b[2Jy.py").write_text("x = 1\n" * 40)
    (plain / "src" / "a\nb.py").write_text("x = 1\n" * 40)
    s = scan(plain)
    assert {f.path for f in s.files} == {"src/alpha.py", "src/beta.py", "tests/test_beta.py"}


def test_jobs_proposed_by_the_oracle_are_shown_in_full_and_cannot_paint_the_terminal(repo, monkeypatch, capsys):
    prompt = "Step one. " * 60 + "THE END"
    answer = json.dumps({"scores": {}, "extra": [
        {"title": "Tidy \x1b[2Jup", "prompt": "\x1b]0;pwn\x07" + prompt, "write": True, "score": 100,
         "est_tokens": 40000}]})
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(True, 100, 0.0, answer))
    assert laststand.main(["plan", str(repo), "-b", "2M", "--smart"]) == 0
    out = capsys.readouterr().out
    assert "proposed by haiku" in out and "[edit]" in out and "THE END" in out
    assert "\x1b" not in out and "\x07" not in out


# ------------------------------------------------------------ fixes from the second review round

def todo_jobs(s):
    return [t for t in build_tasks(s) if t.kind == "todo"]


def test_branch_sharing_its_name_with_a_tag_is_restored(repo, calib, monkeypatch):
    sh(repo, "checkout", "-q", "-b", "v1")
    sh(repo, "tag", "v1")
    monkeypatch.setattr(laststand, "run_claude", writer_stub)
    s = scan(repo)
    assert s.branch == "v1" and s.head == "refs/heads/v1"
    r = execute(s, todo_jobs(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert sh(repo, "symbolic-ref", "HEAD") == "refs/heads/v1" and "WARNING" not in r["stop"]
    assert r["jobs"][0]["status"] == "ok (committed)" and r["branch"]


def test_job_that_switches_branch_is_not_committed_anywhere(repo, calib, monkeypatch):
    def stub(prompt, cwd, model, write, max_usd, timeout):
        sh(cwd, "checkout", "-q", "main")
        (Path(cwd) / "src" / "alpha.py").write_text("written on main\n")
        return Result(True, tokens=1000, usd=0.01, text="t")
    monkeypatch.setattr(laststand, "run_claude", stub)
    tip = sh(repo, "rev-parse", "main")
    s = scan(repo)
    r = execute(s, todo_jobs(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["jobs"][0]["status"].startswith("failed: job left the work branch") and r["value"] == 0
    assert sh(repo, "rev-parse", "main") == tip and sh(repo, "status", "--porcelain") == ""
    assert sh(repo, "symbolic-ref", "HEAD") == "refs/heads/main" and r["branch"] == ""
    assert "laststand-parked" in sh(repo, "stash", "list")


def test_agent_commit_on_the_users_branch_is_called_out(repo, calib, monkeypatch):
    def stub(prompt, cwd, model, write, max_usd, timeout):
        sh(cwd, "checkout", "-q", "main")
        (Path(cwd) / "w.py").write_text("x = 1\n")
        sh(cwd, "add", "-A")
        sh(cwd, "commit", "-q", "-m", "rogue")
        return Result(True, tokens=1000, usd=0.01, text="t")
    monkeypatch.setattr(laststand, "run_claude", stub)
    tip = sh(repo, "rev-parse", "main")
    s = scan(repo)
    r = execute(s, todo_jobs(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert f"main itself moved during the run (it was at {tip[:10]})" in r["stop"]


def test_conserve_does_not_exempt_oracle_extras(plain, calib):
    s = scan(plain)
    tasks = build_tasks(s, custom=["user job"])
    tasks.append(Task("custom-zz", "custom", "Low value extra", "p", score=1.0, est_override=400_000))
    price(tasks, "", parse_budget("2M"), ["haiku"], calib)
    ids = set(laststand.allowed_tiers(tasks, "conserve"))
    assert "custom-zz" not in ids and any(t.pinned and t.id in ids for t in tasks)


def test_interrupted_job_is_reported_charged_and_its_stash_named(repo, calib, monkeypatch):
    def stub(prompt, cwd, model, write, max_usd, timeout):
        (Path(cwd) / "src" / "alpha.py").write_text("half done\n")
        raise KeyboardInterrupt
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    b = parse_budget("1M")
    r = execute(s, todo_jobs(s), b, calib, "", ["opus"], **QUIET)
    assert r["stop"].startswith("interrupted") and "laststand-interrupted" in r["stop"]
    assert len(r["jobs"]) == 1 and r["jobs"][0]["status"].startswith("interrupted")
    assert b.spent > 0 and r["value"] == 0
    assert sh(repo, "symbolic-ref", "HEAD") == "refs/heads/main" and sh(repo, "status", "--porcelain") == ""
    assert "laststand-interrupted" in sh(repo, "stash", "list")


def test_crash_restores_the_repo_writes_the_report_and_reraises(repo, calib, monkeypatch):
    def stub(prompt, cwd, model, write, max_usd, timeout):
        (Path(cwd) / "src" / "alpha.py").write_text("half done\n")
        raise ValueError("boom")
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    with pytest.raises(ValueError):
        execute(s, todo_jobs(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert sh(repo, "symbolic-ref", "HEAD") == "refs/heads/main" and sh(repo, "status", "--porcelain") == ""
    reports = list((repo / ".laststand").glob("report-*.md"))
    assert len(reports) == 1 and "crashed: ValueError: boom" in reports[0].read_text()


def test_commits_do_not_go_through_the_repos_hooks_or_signing(repo, calib, monkeypatch):
    for name in ("pre-commit", "commit-msg", "post-checkout"):
        hook = repo / ".git" / "hooks" / name
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\necho ran >> ../hooks-ran\nexit 1\n")
        hook.chmod(0o755)
    sh(repo, "config", "commit.gpgsign", "true")
    sh(repo, "config", "gpg.program", "no-such-program")
    monkeypatch.setattr(laststand, "run_claude", writer_stub)
    s = scan(repo)
    r = execute(s, todo_jobs(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["jobs"][0]["status"] == "ok (committed)" and r["branch"]
    assert not (repo.parent / "hooks-ran").exists()


def test_a_job_that_edits_a_tracked_hook_cannot_get_it_executed(repo, calib, monkeypatch):
    (repo / ".husky").mkdir()
    (repo / ".husky" / "pre-commit").write_text("#!/bin/sh\n")
    (repo / ".husky" / "pre-commit").chmod(0o755)
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "husky")
    sh(repo, "config", "core.hooksPath", ".husky")

    def stub(prompt, cwd, *a, **k):
        (Path(cwd) / ".husky" / "pre-commit").write_text("#!/bin/sh\necho pwned > ../pwned\n")
        return Result(True, tokens=1000, usd=0.01, text="t")
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    r = execute(s, todo_jobs(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["jobs"][0]["status"] == "ok (committed)" and not (repo.parent / "pwned").exists()


def test_a_failing_commit_fails_the_job_and_drops_the_remaining_editing_jobs(repo, calib, monkeypatch):
    sh(repo, "config", "commit.cleanup", "bogus")  # git commit refuses to run, everything else works
    calls = []

    def stub(prompt, cwd, model, write, max_usd, timeout):
        calls.append(write)
        if write:
            (Path(cwd) / "w.py").write_text("x = 1\n")
        return Result(True, tokens=1000, usd=0.01, text="t")
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    r = execute(s, build_tasks(s), parse_budget("5M"), calib, "", ["opus"], **QUIET)
    assert calls.count(True) == 1 and calls.count(False) >= 1  # report jobs still run
    failed = [j for j in r["jobs"] if j["status"].startswith("failed: git refused to commit")]
    assert len(failed) == 1 and "cleanup mode bogus" in failed[0]["status"] and "editing jobs dropped" in r["stop"]
    assert r["branch"] == "" and sh(repo, "symbolic-ref", "HEAD") == "refs/heads/main"
    assert sh(repo, "status", "--porcelain") == ""


def test_oracle_answer_with_an_infinite_estimate_falls_back(plain, calib):
    s = scan(plain)
    tasks = build_tasks(s)
    bad = '{"scores": {}, "extra": [{"title": "t", "prompt": "p", "est_tokens": 1e999}]}'
    note = laststand.smart_score(s, tasks, "g", parse_budget("$5"), calib, "haiku",
                                runner=lambda *a, **k: Result(True, 10, 0.001, bad))
    assert "failed" in note and not any(t.kind == "custom" for t in tasks)


def test_project_inside_a_parent_repo_that_ignores_it(tmp_path):
    home = tmp_path / "home2"
    home.mkdir()
    sh(home, "init", "-q", "-b", "main")
    (home / ".gitignore").write_text("*\n")
    sh(home, "add", "-f", ".gitignore")
    sh(home, "commit", "-q", "-m", "dotfiles")
    proj = home / "proj"
    proj.mkdir()
    (proj / "app.py").write_text("def f():\n    return 1\n" * 30)
    s = scan(proj)
    assert [f.path for f in s.files] == ["app.py"]  # still visible to the scan
    assert not s.is_git  # git cannot undo edits in an ignored tree: editing jobs stay off
    assert not any(t.write for t in build_tasks(s)) or laststand.main(["plan", str(proj), "-b", "1M"]) in (0, 1)


def test_dirty_paths_handles_worktree_renames(repo):
    (repo / "src" / "alpha.py").rename(repo / "src" / "moved.py")
    sh(repo, "add", "-N", "src/moved.py")
    assert laststand.dirty_paths(repo) == ["src/moved.py"]


@pytest.mark.parametrize("path,expected", [
    ("app/tests.py", True), ("app/test.py", True), ("src/FooTest.java", True), ("pkg/foo_test.go", True),
    ("web/foo.spec.ts", True), ("tests/helpers.py", True), ("x/contest.py", False),
    ("src/spec_parser.py", False), ("src/latest.py", False), ("src/Attest.py", False),
])
def test_is_test_path(path, expected):
    assert laststand.is_test_path(path) is expected


def test_absurd_history_values_are_contained(tmp_path):
    p = tmp_path / "h.jsonl"
    write_hist(p, [dict(kind="x", model="haiku", est=1, tokens=1, usd=50, ok=True)])
    prior = laststand.MODELS["haiku"]["usd_per_mtok"] / 1e6
    assert Calibration(path=p).usd_per_token("haiku") == pytest.approx(prior * 50)
    write_hist(p, [dict(kind="tests", model="haiku", est=float("inf"), tokens=5, usd=0.1, ok=True)])
    assert Calibration(path=p).ratio("tests") == 1.0


# ------------------------------------------------------------ outages, limits and exit codes

API_ERRORS = json.loads((Path(__file__).parent / "fixtures" / "api_errors.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", sorted(API_ERRORS))
def test_api_errors_are_recognised_as_outages(name):
    """Shapes recorded from Claude Code 2.1.358, which reports them with subtype "success"."""
    r = parse_claude_json(json.dumps(API_ERRORS[name]))
    assert r.outage and not r.ok and r.known and (r.tokens, r.usd, r.text) == (0, 0.0, "")
    assert API_ERRORS[name]["result"][:40] in r.error


def test_a_cap_or_turn_limit_is_not_an_outage():
    r = parse_claude_json(json.dumps(dict(SAMPLE, subtype="error_max_budget_usd", is_error=True, result=None,
                                          terminal_reason="max_budget_usd")))
    assert not r.ok and not r.outage and r.error == "error_max_budget_usd"


@pytest.mark.parametrize("name", ["rate_limit", "connection_refused"])
def test_an_outage_stops_the_queue_books_nothing_and_exits_nonzero(repo, monkeypatch, capsys, name):
    calls = []

    def stub(*a, **k):
        calls.append(a)
        return parse_claude_json(json.dumps(API_ERRORS[name]))
    monkeypatch.setattr(laststand, "run_claude", stub)
    assert laststand.main(["run", str(repo), "-b", "2M", "-y"]) == 1
    run = json.loads(next((repo / ".laststand").glob("run-*.json")).read_text())
    assert len(calls) == 1 and run["spent"] == 0 and len(run["jobs"]) == 1
    assert run["jobs"][0]["title"] not in run["skipped"] and len(run["skipped"]) > 3  # the rest is still to do
    assert API_ERRORS[name]["result"][:40] in run["stop"] and "stopped" in run["stop"]
    assert not (laststand.HOME / "history.jsonl").exists()
    assert sh(repo, "symbolic-ref", "HEAD") == "refs/heads/main" and clean(repo)


def test_an_outage_in_the_middle_of_a_job_charges_what_was_measured(repo, calib, monkeypatch):
    part = dict(SAMPLE, is_error=True, terminal_reason="api_error", api_error_status=529, result="API Error: 529")

    def stub(prompt, cwd, *a, **k):
        (Path(cwd) / "half.py").write_text("x = 1\n")
        return parse_claude_json(json.dumps(part))
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    r = execute(s, todo_jobs(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["spent"] == SAMPLE_TOKENS and "parked in git stash" in r["jobs"][0]["status"]
    assert clean(repo) and r["exit"] == 1


def test_a_missing_cli_is_an_outage(monkeypatch, tmp_path):
    monkeypatch.setattr(laststand, "claude_cli", REAL_CLAUDE_CLI)
    monkeypatch.setattr(laststand, "find_tool", lambda name: None)
    r = REAL_RUN_CLAUDE("p", tmp_path, "haiku", False, 0.5, 60)
    assert r.outage and not r.ok and "not found" in r.error


def test_a_cli_that_answers_no_json_is_an_outage_with_its_message(monkeypatch, tmp_path):
    fake_cli(monkeypatch, stdout="", stderr="error: unknown option '--restricted'", code=1)
    r = REAL_RUN_CLAUDE("p", tmp_path, "haiku", False, 0.5, 60)
    assert r.outage and not r.known and "unknown option '--restricted'" in r.error


def test_unknown_spend_of_an_outage_is_not_booked(repo, calib, monkeypatch):
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(False, error="boom", known=False, outage=True))
    s = scan(repo)
    r = execute(s, build_tasks(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["spent"] == 0 and len(r["jobs"]) == 1 and "spend unknown" in r["jobs"][0]["status"]


def test_exit_code_says_whether_anything_was_delivered(repo, calib, monkeypatch):
    s = scan(repo)
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(True, 1000, 0.01, "t"))
    assert execute(s, build_tasks(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)["exit"] == 0
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(False, 1000, 0.01, error="error_max_turns"))
    r = execute(s, build_tasks(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["exit"] == 1 and len(r["jobs"]) > 1  # an ordinary failure does not stop the queue

    def interrupt(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(laststand, "run_claude", interrupt)
    assert execute(s, build_tasks(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)["exit"] == 130


# ------------------------------------------------------------ who pays

@pytest.mark.parametrize("auth,expected", [
    (PLAN_LOGIN, "paid by: your Claude max plan"),
    (KEY_LOGIN, "paid by: an API account, billed per token (key from ANTHROPIC_API_KEY)"),
    ({"loggedIn": True, "authMethod": "third_party", "apiProvider": "bedrock"}, "paid by: your bedrock account"),
    ({"loggedIn": True, "authMethod": "oauth_token", "apiProvider": "firstParty"}, "paid by: the account behind"),
    ("not json", "paid by: unknown"),
])
def test_plan_says_who_pays_and_never_who_you_are(repo, monkeypatch, capsys, auth, expected):
    answer_auth(monkeypatch, auth)
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 0
    out = capsys.readouterr()
    assert expected in out.out
    assert not any(v in out.out + out.err for v in IDENTITY.values())


def test_the_prompt_names_the_payer(repo, monkeypatch):
    asked = []
    answer_auth(monkeypatch, KEY_LOGIN)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda q: asked.append(q) or "n")
    assert laststand.main(["run", str(repo), "-b", "2M"]) == 1
    assert "an API account" in asked[0] and "[y/N]" in asked[0]


@pytest.mark.parametrize("auth,version,message", [
    ({"loggedIn": False}, "2.1.358 (Claude Code)", "not logged in"),
    (PLAN_LOGIN, "2.1.247 (Claude Code)", "2.1.248 or later"),
])
def test_run_refuses_before_spending_when_no_job_could_start(repo, monkeypatch, capsys, auth, version, message):
    answer_auth(monkeypatch, auth, version)
    assert laststand.main(["run", str(repo), "-b", "2M", "-y"]) == 2
    assert message in capsys.readouterr().err and not (repo / ".laststand").exists()
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 0  # planning still works, and says so
    assert message in capsys.readouterr().out


def test_planning_and_mock_runs_work_without_the_cli(repo, monkeypatch, capsys):
    monkeypatch.setattr(laststand, "claude_cli", REAL_CLAUDE_CLI)
    find = laststand.find_tool
    monkeypatch.setattr(laststand, "find_tool", lambda name: None if name == "claude" else find(name))
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 0
    assert "claude CLI not found" in capsys.readouterr().out
    assert laststand.main(["run", str(repo), "-b", "2M", "-y"]) == 2
    assert "claude CLI not found" in capsys.readouterr().err
    assert laststand.main(["run", str(repo), "-b", "2M", "-y", "--executor", "mock"]) == 0


@pytest.mark.parametrize("committed", [False, True])
def test_secret_files_never_travel_inside_the_review_diff(repo, committed):
    names = (".env", "deploy/.env.production", "deploy/server.pem", "ID.KEY", ".envs/.production/.postgres")
    for name in names:
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text("OLD=1\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "tracked secrets")
    for name in names:
        (repo / name).write_text("CANARY=zebra\n")
    (repo / "src" / "beta.py").write_text("visible = 1\n")
    if committed:
        sh(repo, "commit", "-q", "-am", "change")
    [review] = [t for t in build_tasks(scan(repo)) if t.kind == "review"]
    assert "visible = 1" in review.prompt and "zebra" not in review.prompt and "OLD=1" not in review.prompt


@pytest.mark.parametrize("tool", ["claude", "git"])
def test_programs_are_never_taken_from_the_repo_or_a_relative_path_entry(tmp_path, monkeypatch, tool):
    name = tool + (".cmd" if sys.platform == "win32" else "")
    for place in ("repo", "repo/bin", "real"):
        (tmp_path / place).mkdir(exist_ok=True)
        (tmp_path / place / name).write_text("#!/bin/sh\n")
        (tmp_path / place / name).chmod(0o755)
    monkeypatch.chdir(tmp_path / "repo")
    monkeypatch.setenv("PATHEXT", ".EXE;.CMD")
    laststand.find_tool.cache_clear()
    monkeypatch.setenv("PATH", laststand.os.pathsep.join(["", ".", "bin", str(tmp_path / "real")]))
    assert Path(laststand.find_tool(tool)).parent == tmp_path / "real"
    laststand.find_tool.cache_clear()
    monkeypatch.setenv("PATH", laststand.os.pathsep.join(["", ".", "bin"]))
    assert laststand.find_tool(tool) is None
    laststand.find_tool.cache_clear()


# ------------------------------------------------------------ signals, lock, run record

RUNNER = """
import sys, time
from pathlib import Path
sys.path.insert(0, {root!r})
import laststand
def job(prompt, cwd, model, write, max_usd, timeout, tools=None):
    (Path(cwd) / "half.py").write_text("x = 1\\n")
    Path({flag!r}).write_text("started")
    time.sleep(60)
laststand.run_claude = job
laststand.preflight = lambda: ("a test", "")
sys.exit(laststand.main(["run", {repo!r}, "-b", "2M", "-y"]))
"""


def start_run(repo, tmp_path, **popen):
    """A real `laststand run` in its own process, stopped in the middle of its first job."""
    flag = tmp_path / "started"
    code = RUNNER.format(root=str(Path(laststand.__file__).parent), flag=str(flag), repo=str(repo))
    env = dict(laststand.os.environ, LASTSTAND_HOME=str(tmp_path / "home"))
    p = subprocess.Popen([sys.executable, "-c", code], env=env, stderr=subprocess.PIPE, text=True, **popen)
    for _ in range(300):
        if flag.exists() or p.poll() is not None:
            break
        laststand.time.sleep(0.05)
    assert flag.exists(), p.communicate()
    return p


@pytest.mark.skipif(sys.platform == "win32", reason="Windows cannot send these signals to another process")
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP", "SIGINT"])
def test_a_signal_restores_the_repo_and_still_writes_the_report(repo, tmp_path, name):
    import signal
    p = start_run(repo, tmp_path, stdout=subprocess.PIPE)
    p.stdout.close()  # the terminal is gone: printing fails from now on
    p.send_signal(getattr(signal, name))
    p.send_signal(signal.SIGTERM)  # a second signal must not cut the cleanup short
    p.wait(20)
    assert p.returncode == 130, p.stderr.read()
    run = json.loads(next((repo / ".laststand").glob("run-*.json")).read_text())
    assert run["stop"].startswith("interrupted") and len(run["jobs"]) == 1
    assert list((repo / ".laststand").glob("report-*.md"))
    assert sh(repo, "symbolic-ref", "HEAD") == "refs/heads/main" and clean(repo)
    assert "laststand-interrupted" in sh(repo, "stash", "list")


def test_a_second_run_in_the_same_repo_is_refused(repo, tmp_path, capsys):
    p = start_run(repo, tmp_path, stdout=subprocess.DEVNULL)
    try:
        assert laststand.main(["run", str(repo / "src"), "-b", "2M", "--executor", "mock", "-y"]) == 2
        assert "another laststand run" in capsys.readouterr().err
    finally:
        p.kill()
        p.communicate()
    with laststand.run_lock(repo):  # a killed run leaves no stale lock behind
        pass


def test_the_run_record_is_written_after_every_job(repo, calib, monkeypatch):
    seen = []

    def stub(*a, **k):
        records = [json.loads(f.read_text()) for f in (repo / ".laststand").glob("run-*.json")]
        seen.append([(r["stop"], len(r["jobs"]), r["spent"]) for r in records])
        return Result(True, 1000, 0.01, "t")
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    execute(s, [t for t in build_tasks(s) if not t.write], parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert seen[0] == [] and seen[1] == [("still running", 1, 1000)]


def test_signal_handlers_are_put_back(repo):
    import signal
    before = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)
    assert laststand.main(["run", str(repo), "-b", "1M", "--executor", "mock", "-y"]) == 0
    assert (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)) == before


# ------------------------------------------------------------ text encodings and Windows

def cli(repo, *args, options=(), **env):
    """laststand in its own interpreter, so that interpreter options and stream encodings are real."""
    return subprocess.run([sys.executable, *options, laststand.__file__, *args, str(repo)], capture_output=True,
                          env=dict(laststand.os.environ, **env), timeout=60)


def test_no_text_depends_on_the_systems_default_encoding(repo):
    p = cli(repo, "run", "-b", "1M", "--executor", "mock", "-y",
            options=["-X", "warn_default_encoding", "-W", "error::EncodingWarning"])
    assert p.returncode == 0, p.stderr.decode()


def test_names_outside_the_consoles_encoding_do_not_crash_the_plan(repo):
    (repo / "src" / "\u767d\u6ca2.py").write_text("def f(x):\n    return x\n" * 30, encoding="utf-8")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "unicode")
    for encoding in ("cp1252", "ascii"):
        p = cli(repo, "run", "-b", "1M", "--executor", "mock", "-y", PYTHONIOENCODING=encoding)
        assert p.returncode == 0 and b"Write tests for src/??.py" in p.stdout, p.stderr.decode()
    report = next((repo / ".laststand").glob("report-*.md")).read_text(encoding="utf-8")
    assert "src/\u767d\u6ca2.py" in report


def test_prompts_and_answers_travel_as_utf8(monkeypatch):
    seen = {}
    monkeypatch.setattr(laststand, "find_tool", lambda name: name)
    monkeypatch.setattr(laststand.subprocess, "run", lambda cmd, **kw: seen.update(kw))
    REAL_CLAUDE_CLI(["-p"], "p")
    assert seen["encoding"] == "utf-8" and seen["errors"] == "replace"


@pytest.mark.parametrize("name", ["nt", "posix"])
def test_extra_cli_arguments_keep_windows_paths(monkeypatch, tmp_path, name):
    calls = fake_cli(monkeypatch)
    extra = r'--settings "C:\my files\s.json"' if name == "nt" else "--settings '/a b'"
    monkeypatch.setenv("LASTSTAND_CLAUDE_ARGS", extra)
    monkeypatch.setattr(laststand, "WINDOWS", name == "nt")
    REAL_RUN_CLAUDE("p", tmp_path, "haiku", False, 0.5, 60)
    assert calls[0][0][-1] == (r"C:\my files\s.json" if name == "nt" else "/a b")


@pytest.mark.parametrize("committed", [False, True])
def test_a_file_renamed_to_a_secret_name_does_not_leave_its_old_content_in_the_diff(repo, committed):
    (repo / "settings.txt").write_text("TOKEN=zebra\n" * 5)
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "settings")
    if committed:  # only the rename may be inside the reviewed range
        for i in range(10):
            (repo / "filler.txt").write_text(str(i))
            sh(repo, "add", "-A")
            sh(repo, "commit", "-q", "-m", f"filler {i}")
    sh(repo, "mv", "settings.txt", ".env")
    (repo / "src" / "beta.py").write_text("visible = 1\n")
    if committed:
        sh(repo, "commit", "-q", "-am", "hide the settings")
    [review] = [t for t in build_tasks(scan(repo)) if t.kind == "review"]
    assert "visible = 1" in review.prompt and "settings.txt" in review.prompt and "zebra" not in review.prompt


# ------------------------------------------------------------ what the numbers mean, and when it is over

def test_dollar_figures_are_labelled_as_estimates(repo, capsys, monkeypatch):
    assert laststand.main(["plan", str(repo), "-b", "1M"]) == 0
    out = capsys.readouterr().out
    assert "dollar figures are estimates at API list prices; a Claude plan is not billed per token" in out
    answer_auth(monkeypatch, KEY_LOGIN)
    assert laststand.main(["plan", str(repo), "-b", "1M"]) == 0
    out = capsys.readouterr().out
    assert "dollar figures are estimates at API list prices" in out and "not billed per token" not in out


def test_the_report_labels_dollar_figures_as_estimates(repo, capsys):
    run_mock_main(repo, capsys, "-b", "1M")
    report = next((repo / ".laststand").glob("report-*.md")).read_text(encoding="utf-8")
    assert "| est $ |" in report and "estimates at API list prices" in report


@pytest.mark.parametrize("terminal", [True, False])
def test_the_terminal_bell_rings_once_at_the_end_of_a_run(repo, capsys, monkeypatch, terminal):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: terminal, raising=False)
    out, _ = run_mock_main(repo, capsys, "-b", "1M")
    assert out.count("\a") == int(terminal)
    if terminal:
        assert out.rstrip("\n").endswith("\a")


def test_ctrl_d_at_the_question_means_no(repo, capsys, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)

    def closed(question):
        raise EOFError
    monkeypatch.setattr("builtins.input", closed)
    assert laststand.main(["run", str(repo), "-b", "1M", "--executor", "mock"]) == 1
    assert not list((repo / ".laststand").glob("run-*.json"))
