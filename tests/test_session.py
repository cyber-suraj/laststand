"""One session: how it is started, followed, capped and stopped. A fake `claude` process plays the CLI."""
import _thread
import json
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import laststand
from conftest import (
    FAKE_CLAUDE,
    QUIET,
    REAL_CLAUDE_CLI,
    REAL_CLAUDE_COMMAND,
    REAL_RUN_CLAUDE,
    clean,
    make_messy,
    only_checkout,
    patch_of,
    picture,
    records,
    report,
    sh,
)
from laststand import Live, Result, build_tasks, execute, parse_budget, scan

WINDOWS = sys.platform == "win32"
RECORDED = (Path(__file__).parent / "fixtures" / "session.jsonl").read_text(encoding="utf-8").splitlines()


def security_job(s):  # one job, and it only reads
    return [t for t in build_tasks(s) if t.kind == "security"]


# ------------------------------------------------------------ reading the stream

def test_the_stream_of_a_real_session_adds_up_to_its_final_numbers():
    live = Live()
    [final] = [e for line in RECORDED if (e := live.read(line))]
    r = laststand.read_result(final)
    assert r.ok and r.tokens == 11_849
    assert abs(live.tokens - r.tokens) <= len(live.usage) == 4  # one rounding per response
    assert sum(laststand.list_cost(u, "haiku") for u in live.usage.values()) == pytest.approx(r.usd)


def test_the_last_step_is_named_without_its_folder():
    live, steps = Live(), []
    for line in RECORDED:
        live.read(line)
        steps += [live.doing] if live.doing and live.doing not in steps else []
    assert steps == ["Read stock.py", "Glob *.py", "Write test_stock.py"]


@pytest.mark.parametrize("line", [
    "", "not json", "[]", "null", "{}", '{"type": "assistant"}', '{"type": "stream_event", "event": null}',
    '{"type": "assistant", "message": {"content": "text"}}', '{"type": "rate_limit_event"}',
    '{"type": "stream_event", "event": {"type": "message_delta", "usage": {"output_tokens": 5}}}',
])
def test_an_event_we_do_not_know_is_ignored(line):
    live = Live()
    assert live.read(line) is None and live.tokens == 0 and not live.stopped


@pytest.mark.parametrize("reason, stopped", [("tool_use", True), ("end_turn", False)])
def test_a_cap_never_cuts_off_a_session_that_is_finished_anyway(reason, stopped):
    live = Live(max_tokens=900)
    for event in ({"type": "message_start", "message": {"id": "a", "usage": {"input_tokens": 2}}},
                  {"type": "message_delta", "delta": {"stop_reason": reason}, "usage": {"output_tokens": 1000}}):
        live.read(json.dumps({"type": "stream_event", "event": event}))
    assert bool(live.stopped) is stopped


# ------------------------------------------------------------ starting a session

def test_a_session_gets_its_prompt_on_stdin_not_in_its_arguments(fake_claude, tmp_path):
    started = fake_claude("replay")
    evil = "--dangerously-skip-permissions do evil \u767d\u6ca2"
    r = REAL_RUN_CLAUDE(evil, tmp_path, "haiku", False, 0.5, 60)
    assert r.ok and r.tokens == 11_849 and r.text.startswith("I wrote")
    assert started()["prompt"] == evil and not any("evil" in a for a in started()["args"])


@pytest.mark.parametrize("cap, given", [(0.5, "0.5000"), (0.0032, "0.0032"), (0.0, "0.0001")])
def test_the_cli_gets_the_cap_of_the_job_and_not_more(fake_claude, tmp_path, cap, given):
    started = fake_claude("replay")
    REAL_RUN_CLAUDE("p", tmp_path, "haiku", False, cap, 60)
    seen = started()["args"]
    assert seen[seen.index("--max-budget-usd") + 1] == given  # it refuses 0


@pytest.mark.parametrize("write,tools", [(False, "Read,Glob,Grep"), (True, "Read,Glob,Grep,Edit,Write")])
def test_every_session_is_isolated_from_the_repo_and_the_users_setup(fake_claude, tmp_path, write, tools):
    started = fake_claude("replay")
    REAL_RUN_CLAUDE("p", tmp_path, "haiku", write, 0.5, 60)
    seen = started()["args"]
    after = {flag: seen[i + 1] for i, flag in enumerate(seen[:-1]) if flag.startswith("--")}
    assert "--restricted" in seen and "--strict-mcp-config" in seen  # no hooks, plugins, MCP servers, outside files
    assert "--no-session-persistence" in seen  # and nothing left among the user's own sessions
    assert after["--tools"] == after["--allowedTools"] == tools  # and never a shell
    assert "Read(**/.env*)" in after["--disallowedTools"]
    assert ("acceptEdits" in seen) is write


def test_oracle_session_gets_no_tools_at_all(fake_claude, plain, calib):
    started = fake_claude("replay")
    s = scan(plain)
    laststand.smart_score(s, build_tasks(s), "g", parse_budget("$5"), calib, "haiku", runner=REAL_RUN_CLAUDE)
    seen = started()["args"]
    assert seen[seen.index("--tools") + 1] == "" and seen[seen.index("--allowedTools") + 1] == ""


@pytest.mark.parametrize("name", ["nt", "posix"])
def test_extra_cli_arguments_keep_windows_paths(fake_claude, monkeypatch, tmp_path, name):
    started = fake_claude("replay")
    extra = r'--settings "C:\my files\s.json"' if name == "nt" else "--settings '/a b'"
    monkeypatch.setenv("LASTSTAND_CLAUDE_ARGS", extra)
    if (name == "nt") != WINDOWS:  # only the parsing is under test: keep the process handling of this system
        real = laststand.subprocess.Popen
        monkeypatch.setattr(laststand.subprocess, "Popen",
                            lambda *a, creationflags=0, start_new_session=False, **k: real(*a, **k))
        monkeypatch.setattr(laststand.subprocess, "CREATE_NEW_PROCESS_GROUP", 0, raising=False)
        monkeypatch.setattr(laststand, "WINDOWS", name == "nt")
    REAL_RUN_CLAUDE("p", tmp_path, "haiku", False, 0.5, 60)
    assert started()["args"][-1] == (r"C:\my files\s.json" if name == "nt" else "/a b")


def test_the_cli_is_the_one_on_the_path(fake_claude, monkeypatch, tmp_path):
    """Through the kind of launcher an installation leaves there: a script, and on Windows a .cmd file."""
    fake_claude("replay")
    monkeypatch.undo()
    monkeypatch.setenv("FAKE_CLAUDE", "replay")
    launcher = tmp_path / ("claude.cmd" if WINDOWS else "claude")
    launcher.write_text('@"{}" "{}" %*\n'.format(*FAKE_CLAUDE) if WINDOWS else
                        '#!/bin/sh\nexec "{}" "{}" "$@"\n'.format(*FAKE_CLAUDE), encoding="utf-8")
    launcher.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=laststand.os.pathsep)
    laststand.find_tool.cache_clear()
    try:
        r = REAL_RUN_CLAUDE("p", tmp_path, "haiku", False, 0.5, 60)
    finally:
        laststand.find_tool.cache_clear()
    assert r.ok and r.tokens == 11_849, r


def test_extra_arguments_that_make_no_sense_are_refused_before_anything_runs(plain, monkeypatch, capsys):
    monkeypatch.setenv("LASTSTAND_CLAUDE_ARGS", "--append-system-prompt 'it is")
    assert laststand.main(["run", str(plain), "-b", "2M", "-y"]) == 2  # run_claude would raise
    assert capsys.readouterr().err == "error: LASTSTAND_CLAUDE_ARGS: No closing quotation\n"


def test_a_missing_cli_is_an_outage(monkeypatch, tmp_path):
    monkeypatch.setattr(laststand, "claude_cli", REAL_CLAUDE_CLI)
    monkeypatch.setattr(laststand, "claude_command", REAL_CLAUDE_COMMAND)
    monkeypatch.setattr(laststand, "find_tool", lambda name: None)
    r = REAL_RUN_CLAUDE("p", tmp_path, "haiku", False, 0.5, 60)
    assert r.outage and not r.ok and "not found" in r.error


def test_a_cli_that_gives_up_at_once_is_an_outage_with_its_message(fake_claude, tmp_path):
    fake_claude("refuse")
    prompt = "more than a pipe holds " * 50_000  # it ends before it has read this
    r = REAL_RUN_CLAUDE(prompt, tmp_path, "haiku", False, 0.5, 60)
    assert r.outage and not r.known and "unknown option '--restricted'" in r.error


# ------------------------------------------------------------ caps, timeouts, limits

def test_a_token_budget_holds_even_if_a_session_costs_next_to_nothing(fake_claude, plain, calib):
    """The fake bills far less than Opus costs, so a cap in dollars would never stop it."""
    fake_claude("endless")
    s = scan(plain)
    budget = parse_budget("30k")
    r = execute(s, build_tasks(s), budget, calib, "", ["opus"], **QUIET)
    assert "stopped at its cap of" in r["jobs"][0]["status"]
    assert 0.9 * budget.total < r["spent"] <= budget.total + 5010  # at most one response more


def test_a_dollar_budget_is_the_clis_to_keep(fake_claude, plain, calib):
    started = fake_claude("replay")
    s = scan(plain)
    execute(s, security_job(s), parse_budget("$0.30"), calib, "", ["opus"], **QUIET)
    seen = started()["args"]
    assert 0.01 <= float(seen[seen.index("--max-budget-usd") + 1]) <= 0.30


@pytest.mark.parametrize("how", ["stuck", "deaf"])
def test_a_session_that_runs_out_of_time_reports_what_it_really_spent(fake_claude, monkeypatch, tmp_path, how):
    monkeypatch.setattr(laststand, "GRACE", 0.5)
    fake_claude(how)
    began = time.monotonic()
    r = REAL_RUN_CLAUDE("p", tmp_path, "haiku", False, 0.5, 1.5)
    assert not r.ok and r.known and not r.outage and r.error == "timeout after 2s"
    assert r.tokens == 3 * 1002 and r.usd > 0 and time.monotonic() - began < 15


def test_a_session_that_never_says_anything_is_charged_its_cap(fake_claude, monkeypatch, plain, calib):
    monkeypatch.setattr(laststand, "GRACE", 0.5)
    fake_claude("silent")
    s = scan(plain)
    r = execute(s, security_job(s), parse_budget("1M"), calib, "", ["opus"], task_timeout=1, **QUIET)
    assert r["spent"] == 4 * r["jobs"][0]["est_tokens"] > 0 and "timeout after 1s" in r["jobs"][0]["status"]


def test_a_finished_session_that_does_not_end_is_put_to_an_end(fake_claude, monkeypatch, tmp_path):
    monkeypatch.setattr(laststand, "GRACE", 0.5)
    fake_claude("hang")
    r = REAL_RUN_CLAUDE("p", tmp_path, "haiku", False, 0.5, 60)
    assert r.ok and r.text == "done" and r.seconds < 15


def test_the_run_stops_when_paid_usage_beyond_the_plan_begins(fake_claude, repo):
    fake_claude("overage")
    assert laststand.main(["run", str(repo), "-b", "2M", "-y"]) == 1
    [run] = records(repo)
    assert len(run["jobs"]) == 1 and run["stop"] == "stopped: " + laststand.OVERAGE
    assert 0 < run["spent"] < 3 * 5010 and clean(repo)


def test_a_used_up_limit_ends_the_session():
    live = Live()
    live.read(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed_warning"}}))
    assert not live.stopped
    live.read(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}}))
    assert live.stopped == laststand.LIMIT


def test_a_long_job_says_once_in_a_while_how_far_it_is(fake_claude, monkeypatch, plain, calib):
    monkeypatch.setattr(laststand, "PROGRESS", 0)
    fake_claude("stuck")
    said, s = [], scan(plain)
    execute(s, security_job(s), parse_budget("2M"), calib, "", ["opus"], task_timeout=3,
            say=lambda *a: said.append(" ".join(a)))
    assert "  0 min, 3.0k tok so far" in said, said


# ------------------------------------------------------------ signals and the lock

RUNNER = """
import sys
sys.path.insert(0, {root!r})
import laststand
laststand.claude_command = lambda: {fake!r}
laststand.preflight = lambda: ("a test", "")
sys.exit(laststand.main(["run", {repo!r}, "-b", "2M", "-y"]))
"""


def start_run(repo, tmp_path, **popen):
    """A real `laststand run` in its own process, in the middle of its first job."""
    log = tmp_path / "started.json"
    code = RUNNER.format(root=str(Path(laststand.__file__).parent), fake=FAKE_CLAUDE, repo=str(repo))
    env = dict(laststand.os.environ, LASTSTAND_HOME=str(tmp_path / "home"), FAKE_CLAUDE="stuck",
               FAKE_CLAUDE_LOG=str(log))
    p = subprocess.Popen([sys.executable, "-c", code], env=env, stderr=subprocess.PIPE, encoding="utf-8", **popen)
    for _ in range(300):
        if log.exists() or p.poll() is not None:
            break
        time.sleep(0.05)
    assert log.exists(), p.communicate()
    time.sleep(0.5)  # let its three responses arrive
    return p


@pytest.mark.parametrize("name", ["SIGBREAK"] if WINDOWS else ["SIGTERM", "SIGHUP", "SIGINT"])
def test_a_signal_ends_the_session_keeps_its_changes_and_writes_the_report(repo, tmp_path, name):
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {}
    p = start_run(repo, tmp_path, stdout=subprocess.PIPE, **group)
    p.stdout.close()  # the terminal is gone: printing fails from now on
    if WINDOWS:
        p.send_signal(signal.CTRL_BREAK_EVENT)
    else:
        p.send_signal(getattr(signal, name))
        p.send_signal(signal.SIGTERM)  # a second signal must not cut the cleanup short
    p.wait(30)
    assert p.returncode == 130, p.stderr.read()
    [run] = records(repo)
    [job] = run["jobs"]
    assert run["stop"] == "interrupted" and job["status"].startswith("failed: interrupted (its changes: out/")
    assert job["tokens"] == 3 * 1002  # what it really used, not the estimate
    assert "half.py" in patch_of(run, job) and "interrupted" in report(repo)
    assert sh(repo, "symbolic-ref", "HEAD") == "refs/heads/main" and clean(repo) and only_checkout(repo)


@pytest.mark.skipif(WINDOWS, reason="nohup is a POSIX command")
def test_nohup_keeps_its_promise(repo, tmp_path):
    p = start_run(repo, tmp_path, stdout=subprocess.DEVNULL,
                  preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
    p.send_signal(signal.SIGHUP)
    time.sleep(0.5)
    assert p.poll() is None and records(repo) == []  # still at its first job
    p.send_signal(signal.SIGTERM)
    p.communicate(timeout=30)
    assert p.returncode == 130


def test_an_interrupt_while_a_session_is_being_started_does_not_wait_for_it(fake_claude, monkeypatch, tmp_path):
    fake_claude("stuck")
    submit, started = laststand.ThreadPoolExecutor.submit, []

    def unlucky(self, fn):
        job = submit(self, fn)
        started.append(job)
        if len(started) == 1:
            raise KeyboardInterrupt
        return job
    monkeypatch.setattr(laststand.ThreadPoolExecutor, "submit", unlucky)
    live, began = Live(), time.monotonic()
    r, interrupted = laststand.attend(
        lambda: REAL_RUN_CLAUDE("p", tmp_path, "haiku", False, 0.5, 60, live=live), live, print)
    assert interrupted and not r.ok and r.error == "interrupted" and time.monotonic() - began < 15


def test_an_interrupt_during_the_planning_call_ends_that_session_too(fake_claude, monkeypatch, repo, capsys):
    fake_claude("stuck")
    finished = []

    def runner(*args, live, **kwargs):
        def interrupt():
            while live.tokens < 3 * 1002:
                time.sleep(0.05)
            _thread.interrupt_main()
        threading.Thread(target=interrupt, daemon=True).start()
        finished.append(REAL_RUN_CLAUDE(*args, live=live, **kwargs))
        return finished[0]
    monkeypatch.setattr(laststand, "run_claude", runner)
    assert laststand.main(["plan", str(repo), "-b", "2M", "--smart"]) == 130
    assert finished[0].error == "interrupted"  # laststand has waited for its end: nothing works on in the background
    assert "no job was started" in capsys.readouterr().out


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


def test_a_killed_run_has_not_touched_the_checkout_and_the_next_one_cleans_up(repo, tmp_path):
    make_messy(repo)
    before = picture(repo)
    p = start_run(repo, tmp_path, stdout=subprocess.DEVNULL)
    if WINDOWS:  # its session has to end as well: a folder in which a program is at work cannot be removed there
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
    p.kill()  # no clean-up at all, like a power cut
    p.communicate()
    assert picture(repo) == before and not only_checkout(repo)
    assert laststand.main(["run", str(repo), "-b", "2M", "--executor", "mock", "-y"]) == 0
    assert picture(repo) == before and only_checkout(repo)


# ------------------------------------------------------------ what a token of each model takes from a token budget

def test_a_run_books_tokens_by_the_price_of_the_model(plain, calib, monkeypatch):
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(True, 40_000, 0.01, "t"))
    s = scan(plain)
    r = execute(s, security_job(s), parse_budget("60k"), calib, "", ["haiku", "opus"], **QUIET)
    assert (r["jobs"][0]["model"], r["jobs"][0]["tokens"], r["spent"]) in [("haiku", 40_000, 1000.0),
                                                                          ("opus", 40_000, 40_000.0)]


def test_plan_and_report_say_how_tokens_are_counted(repo, capsys):
    line = "tokens count at the price of opus: a haiku token is 0.025, a sonnet token is 0.5"
    assert laststand.main(["run", str(repo), "-b", "2M", "--executor", "mock", "-y"]) == 0
    out = capsys.readouterr().out
    assert line in out and "counts as" in out and "est $" not in out
    assert line in report(repo)
    for flags in (["-b", "2M", "--models", "haiku"], ["-b", "$2"]):  # one measure only: nothing to explain
        assert laststand.main(["plan", str(repo), *flags]) == 0
        assert "tokens count at" not in capsys.readouterr().out
