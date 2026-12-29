"""Which files the jobs are about, if the user has only some of them in mind."""
import pytest

import laststand
from conftest import sh, write
from laststand import Pattern, build_tasks, scan

BODY = "\n".join(f"def f{i}(x):\n    return x + {i}\n" for i in range(40)) + "\n# TODO: one\n"


@pytest.fixture
def shop(tmp_path):
    root = tmp_path / "shop"
    for name in ("api/gen/client.py", "api/orders.py", "gen/schema.py", "stock.py", "tests/test_stock.py"):
        write(root, name, BODY)
    write(root, "requirements.txt", "x\n")
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    return root


def ours(text):
    write(laststand.HOME, "config.toml", text)


def focused(root, *patterns, exclude=(), **typed):
    args = laststand.settings({"cmd": "scan", "exclude": list(exclude), **typed,
                               **({"focus": list(patterns)} if patterns else {})}, root)
    s = scan(root, args.exclude, args.focus)
    s.only, s.skip = args.only, args.skip
    return s


def about(root, *patterns, **more):
    """What the jobs are about, by the file, with their kinds. Without the last job: it reads what the others do."""
    found: dict = {}
    for t in build_tasks(focused(root, *patterns, **more)):
        if t.kind != "commits":
            found.setdefault(t.file, set()).add(t.kind)
    return found


def said(capsys, *args):
    code = laststand.main(list(args))
    out, err = capsys.readouterr()
    return code, out, err


def test_all_jobs_are_about_these_files(shop):
    everything = about(shop)
    assert {"api/orders.py", "gen/schema.py", "stock.py", "", "README.md"} <= {*everything}
    assert {"security", "deps", "review"} <= everything[""]  # these are about no single file
    found = about(shop, "api/")
    assert {*found} == {"api/gen/client.py", "api/orders.py"}
    assert found["api/orders.py"] == {"tests", "todo", "bughunt"} == everything["api/orders.py"]
    assert {*about(shop, "orders.py")} == {"api/orders.py"}


def test_a_file_can_be_chosen_that_would_not_have_had_its_turn(shop):
    """There are only a few jobs of each kind, about the files that change the most."""
    for i in range(12):
        write(shop, f"src/m{i}.py", BODY)
    write(shop, "src/zeta.py", "\n".join(f"def g{i}(x):\n    return x + {i}\n" for i in range(12)))
    sh(shop, "add", "-A")
    sh(shop, "commit", "-q", "-m", "more")
    assert "src/zeta.py" not in about(shop) and "tests" in about(shop, "zeta.py")["src/zeta.py"]


@pytest.mark.parametrize("pattern, kind", [("README.md", "docs"), (".github/", "ci"), ("/*.md", "docs")])
def test_files_that_are_not_there_yet_can_be_meant(shop, pattern, kind):
    assert [*about(shop, pattern).values()] == [{kind}]


def test_what_is_off_limits_stays_so(shop):
    assert {*about(shop, "api/", exclude=["gen/"])} == {"api/orders.py"}
    s = focused(shop, "api/gen/", exclude=["gen/"])
    assert (s.focus, build_tasks(s)) == (set(), [])


def test_the_tests_elsewhere_still_count(shop):
    """stock.py has its tests, and that is known even though nobody has asked about tests/."""
    assert "tests" not in about(shop, "stock.py")["stock.py"]


def test_more_than_one_pattern_and_kinds(shop):
    found = about(shop, "/stock.py", "schema.*", only=["todo"])
    assert found == {"gen/schema.py": {"todo"}, "stock.py": {"todo"}}


def test_typed_jobs_are_there_too(shop):
    jobs = build_tasks(focused(shop, "stock.py"), ["read all"], ["write all"])
    assert [t.title for t in jobs if t.kind == "custom"] == ["read all", "write all"]


def test_it_begins_at_the_folder_that_is_named(shop):
    assert {*about(shop / "api", "/gen/")} == {"gen/client.py"}
    assert {*about(shop / "api", "gen/")} == {"gen/client.py"}
    ours('[settings]\nfocus = ["/gen/"]\n')  # at the top of the repository, as with exclude
    assert about(shop / "api") == {} and {*about(shop)} == {"gen/schema.py"}


def test_what_is_typed_replaces_the_file_and_a_mode_does_too(shop):
    ours('[settings]\nfocus = ["gen/"]\n[mode.mine]\nfocus = ["stock.py"]\n')
    assert {*about(shop)} == {"api/gen/client.py", "gen/schema.py"}
    assert {*about(shop, mode="mine")} == {"stock.py"}
    assert {*about(shop, "orders.py", mode="mine")} == {"api/orders.py"}


def test_a_repository_has_no_say_in_it(shop, capsys):
    write(shop, "laststand.toml", '[settings]\nfocus = ["gen/"]\n')
    code, _, err = said(capsys, "scan", str(shop))
    assert code == 2 and "laststand.toml: focus is for you to decide, not for a repository" in err


def test_without_git(plain):
    assert {*about(plain, "beta.py")} == {"src/beta.py"}


def test_in_a_big_repository_these_files_are_looked_at_first(shop, monkeypatch, capsys):
    monkeypatch.setattr(laststand, "MAX_FILES", 2)
    assert "stock.py" not in about(shop) and "stock.py" in about(shop, "/stock.py")


def test_the_user_is_told(shop, capsys):
    code, out, _ = said(capsys, "scan", str(shop), "--focus", "api/", "--focus", "stok.py", "--exclude", "nope")
    assert code == 0 and "\nfiles in focus: 2\n" in out
    assert [line for line in out.splitlines() if line.startswith("note: ")] == [
        'note: no file here matches "nope" (--exclude)', 'note: no file here matches "stok.py" (--focus)']
    code, out, _ = said(capsys, "plan", str(shop), "-b", "2M", "--focus", "api/")
    assert code == 0 and "\nfiles in focus: 2\n" in out and "stock.py" not in out
    assert "files in focus" not in said(capsys, "plan", str(shop), "-b", "2M")[1]
    assert "\nfiles in focus: 0\n" in said(capsys, "scan", str(shop), "--focus", "stok.py")[1]
    code, out, _ = said(capsys, "plan", str(shop), "-b", "2M", "--focus", "stok.py")
    assert code == 1 and out.endswith("\nplan: only, skip, focus and exclude leave nothing to do here. Add jobs with "
                                      "--task\n")


def test_a_pattern_of_your_own_file_need_not_match_here(shop, capsys):
    ours('[settings]\nfocus = ["nowhere/", "stock.py"]\n')
    assert "note: " not in said(capsys, "scan", str(shop))[1]


def test_each_unused_pattern_is_found_by_itself(shop):
    """Two patterns can match the same file, and git only names one of them."""
    s = focused(shop, "stock.py", "/stock.py", "*.py", "x")
    assert s.unused == [Pattern("x", "", "--focus")]


@pytest.mark.parametrize("options, asked", [([], True), (["--focus", "api/"], False),
                                            (["--focus", "nowhere/", "-t", "read all"], False)])
def test_no_model_proposes_jobs_about_other_files(shop, monkeypatch, options, asked):
    prompts = []
    monkeypatch.setattr(laststand, "run_claude", lambda prompt, *_, **__: prompts.append(prompt)
                        or laststand.Result(True, 100, 0.001, "{}"))
    laststand.main(["plan", str(shop), "-b", "2M", "-g", "x", "--smart", *options])
    assert len(prompts) == 1 and ("Optionally add up to 4 extra jobs" in prompts[0]) == asked
