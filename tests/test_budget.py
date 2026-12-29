"""What may be spent is a promise: the question names it, and no job, model or accident goes beyond it."""
import re
import sys

import pytest

import laststand
from conftest import QUIET, records
from laststand import MODES, Budget, Option, Result, Task, build_tasks, execute, parse_budget, run_mock, scan


@pytest.mark.parametrize("text", ["$2,50", "2,50usd", "1,5M", "0,5M", "12,34", "1,,2", "1,500k", "1,5000", ",500"])
def test_a_comma_that_is_not_a_thousands_separator_is_refused(text):
    """Half the world writes 2.50 as 2,50. Dropping the comma would make it a hundred times as much."""
    with pytest.raises(ValueError, match="cannot read .* as a budget"):
        parse_budget(text)


@pytest.mark.parametrize("text, total", [("$1,250.50", 1250.5), ("1,500,000", 1.5e6), ("12,000 tokens", 12_000)])
def test_thousands_separators_are_fine(text, total):
    assert parse_budget(text).total == total


@pytest.mark.parametrize("text, meant", [("5", "$5"), ("0.05", "$0.05"), ("999 tokens", "$999")])
def test_a_handful_of_tokens_was_meant_to_be_dollars(text, meant):
    with pytest.raises(ValueError, match=re.escape(f" tokens buy nothing. Did you mean {meant}? ")):
        parse_budget(text)
    assert parse_budget("1000").total == 1000 and parse_budget("$5").total == 5


def greedy(prompt, cwd, model, write, max_usd, timeout, live, **_):
    """A session that always uses all it may, by whichever limit it is given."""
    tokens = min(live.max_tokens, 10**12)
    return Result(True, int(tokens), max_usd, "t") if tokens < 10**12 else Result(True, 1000, max_usd, "t")


@pytest.mark.parametrize("mode", ["burn", "conserve"])
@pytest.mark.parametrize("budget", ["$0.05", "$1", "$20", "60k", "400k", "5M"])
def test_the_question_names_the_most_that_can_be_spent(repo, monkeypatch, capsys, mode, budget):
    asked = []
    monkeypatch.setattr(laststand, "run_claude", greedy)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda q: asked.append(q) or "y")
    laststand.main(["run", str(repo), "-b", budget, "--mode", mode])
    b = parse_budget(budget)
    most = b.total * (1 - MODES[mode]["reserve"])
    [r] = records(repo)
    assert f"Spend up to {b.fmt(most)} now, paid by your Claude max plan? [y/N]" in asked[0]
    assert r["jobs"] and r["spent"] <= most + 0.0001  # the record is rounded


@pytest.mark.parametrize("budget", ["$5", "5M"])
def test_no_job_may_cost_more_than_four_times_its_estimate(repo, calib, monkeypatch, budget):
    monkeypatch.setattr(laststand, "run_claude", greedy)
    s = scan(repo)
    r = execute(s, build_tasks(s)[:3], parse_budget(budget), calib, "", ["opus"], **QUIET)
    first = r["jobs"][0]  # later estimates have learned from this one
    assert first["usd"] <= 4 * first["est_tokens"] * calib.usd_per_token("opus") * (5 if budget == "5M" else 1.01)
    assert budget != "5M" or first["tokens"] == 4 * first["est_tokens"]


def test_spend_that_nobody_knows_counts_as_the_most_it_can_be(plain, calib, monkeypatch):
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(False, error="timeout", known=False))
    s = scan(plain)
    audit = [t for t in build_tasks(s) if t.kind == "security"]
    r = execute(s, audit, parse_budget("5M"), calib, "", ["opus"], **QUIET)
    assert r["spent"] == 4 * r["jobs"][0]["est_tokens"]
    assert r["jobs"][0]["status"] == "failed: timeout (spend unknown, its cap is booked)"
    assert not calib.path.exists()  # and nothing is learned from it


def test_a_mock_job_stops_at_its_cap_like_a_real_one():
    task = Task("tests-000011", "tests", "t", "p")
    free, tight = (run_mock(task, Option("opus", 1000, 1000, 0.01, 1.0), share) for share in (4.0, 0.5))
    assert free.ok and 600 <= free.tokens <= 1400
    assert not tight.ok and tight.tokens == 500 and tight.usd == pytest.approx(0.005)


@pytest.mark.parametrize("unit", ["tokens", "usd"])
def test_the_most_a_run_can_cost_is_known_before_it_starts(plain, calib, unit):
    """Many budgets, a mock executor that only knows the cap it is given, and every spend below the limit."""
    s = scan(plain)
    for i in range(40):
        budget = Budget(unit, 20_000 * 1.2 ** i if unit == "tokens" else 0.02 * 1.2 ** i)
        for mode in MODES:
            budget.spent = 0.0
            execute(s, build_tasks(s), budget, calib, "", list(laststand.MODELS), mode, executor="mock", **QUIET)
            assert budget.spent <= budget.total * (1 - MODES[mode]["reserve"]) * (1 + 1e-9), (budget.total, mode)


@pytest.mark.parametrize("budget", ["$5", "2M"])
def test_a_planning_call_that_never_reports_its_spend_is_booked_at_its_cap(repo, calib, budget):
    s, b, caps = scan(repo), parse_budget(budget), []

    def silent(prompt, cwd, model, write, max_usd, timeout, **_):
        caps.append(max_usd)
        return Result(False, error="timeout", known=False)
    laststand.smart_score(s, build_tasks(s), "", b, calib, "haiku", runner=silent)
    rate = 1 if b.unit == "usd" else b.top * laststand.TYPICAL / 1e6
    assert b.spent == pytest.approx(caps[0] / rate) and b.spent > 0


def test_a_planning_call_that_was_refused_costs_nothing(repo, calib):
    s, b = scan(repo), parse_budget("$5")
    refused = Result(False, error="not logged in", known=False, outage=True)
    laststand.smart_score(s, build_tasks(s), "", b, calib, "haiku", runner=lambda *a, **k: refused)
    assert b.spent == 0
