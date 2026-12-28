"""What the test files share: a sandbox, sample repositories, and a stand-in for the `claude` CLI."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import laststand  # noqa: E402
from laststand import Calibration  # noqa: E402

REAL_RUN_CLAUDE = laststand.run_claude  # captured at import, before the autouse fixture replaces it
REAL_CLAUDE_CLI = laststand.claude_cli
FAKE_CLAUDE = [sys.executable, str(Path(__file__).with_name("fake_claude.py"))]
QUIET = dict(say=lambda *_: None)

# What `claude auth status` answers, with invented identity fields.
IDENTITY = {"email": "someone@example.org", "orgId": "org-1234", "orgName": "Someone's Organization"}
PLAN_LOGIN = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "max",
              **IDENTITY}
KEY_LOGIN = {"loggedIn": True, "authMethod": "api_key", "apiProvider": "firstParty",
             "apiKeySource": "ANTHROPIC_API_KEY", **IDENTITY}


def answer_auth(monkeypatch, auth, version="2.1.358 (Claude Code)"):
    """A `claude` that only answers the two free questions; a job must never reach it."""
    def cli(args, timeout=30):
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


@pytest.fixture
def fake_claude(monkeypatch, tmp_path):
    """Let sessions run for real, but with fake_claude.py in the place of the CLI. Call it with the
    behaviour you want; what it returns tells you the arguments and the prompt of the last session."""
    log = tmp_path / "session.json"

    def behave(how):
        monkeypatch.setenv("FAKE_CLAUDE", how)
        monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
        monkeypatch.setattr(laststand, "run_claude", REAL_RUN_CLAUDE)
        monkeypatch.setattr(laststand, "claude_command", lambda: FAKE_CLAUDE)
        return lambda: json.loads(log.read_text(encoding="utf-8"))
    return behave


def clean(root):
    return sh(root, "status", "--porcelain") == ""
