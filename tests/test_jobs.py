"""Kinds of jobs that a settings file describes: what they are about, what they say, and what becomes of them."""
import json
import re
from pathlib import Path

import laststand
import pytest
from conftest import clean, records, report, sh, write
from laststand import Result, build_tasks, scan
from test_settings import ours

BODY = "\n".join(f"def f{i}(x):\n    return x + {i}\n" for i in range(8))


@pytest.fixture
def shop(tmp_path):
    root = tmp_path / "shop"
    for name, times in (("api/orders.py", 3), ("stock.py", 1), ("web/cart.js", 2)):
        write(root, name, BODY * times)
    write(root, "locale/de.po", 'msgid "one"\nmsgstr ""\n')
    write(root, "locale/fr.po", 'msgid "one"\nmsgstr ""\n' * 9)
    write(root, ".github/workflows/ci.yml", "on: push\n")
    write(root, "README.md", "# Shop\n" * 200)
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    return root


def commit(root):
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "more")


def offered(root, *kinds, **options):
    """The jobs of these kinds that a run would choose from, with the settings files of now."""
    args = laststand.settings({"cmd": "scan"}, Path(root))
    s = scan(root, args.exclude)
    s.only, s.skip = args.only, args.skip
    laststand.find_targets(s)
    return [t for t in build_tasks(s, past=laststand.Past(s), **options) if t.kind in kinds]


def said(capsys, *args):
    """How laststand ends, and what it prints."""
    code = laststand.main([str(a) for a in args])
    out = capsys.readouterr()
    return code, out.out + out.err


# ----------------------------------------------------------------- what they are about

def test_one_job_for_each_file(shop, capsys):
    ours("""
        [job.docstrings]
        files = ["*.py"]
        prompt = "Add docstrings to `{path}`."
        write = true
        """)
    code, out = said(capsys, "scan", shop)
    lines = [line for line in out.splitlines() if "docstrings" in line and "settings" not in line]
    assert code == 0 and [line.split("tok  ")[1] for line in lines] == ["docstrings: api/orders.py",
                                                                         "docstrings: stock.py"]
    assert all(re.match(r"  docstrings-[0-9a-f]{6} +edit ", line) for line in lines)
    first, _ = offered(shop, "docstrings")
    assert first.prompt.startswith("Add docstrings to `api/orders.py`.\n\nRules: ") and first.write
    assert first.file == "api/orders.py" and first.target_tokens == len(BODY) * 3 // 4


@pytest.mark.parametrize("patterns, found", [
    ('"locale/"', ["locale/fr.po", "locale/de.po"]), ('"/*.md"', ["README.md"]), ('["*.vue"]', []), ("[]", []),
    ('["*.po", "*.js"]', ["web/cart.js", "locale/fr.po", "locale/de.po"]),
    ('".github/workflows/*.yml"', [".github/workflows/ci.yml"]),
])
def test_files_need_not_be_source(shop, patterns, found):
    """The longest and the busiest ones come first."""
    ours(f'[job.look]\nfiles = {patterns}\nprompt = "Look at {{path}}"\n')
    assert [t.file for t in offered(shop, "look")] == found


def test_one_job_for_each_thing_on_a_list(shop):
    ours("""
        [job.chore]
        items = ["Say hello", "stock.py\\tIt counts wrong\\t12", "Say hello", "nowhere.py\\tx", "./api/orders.py\\ty"]
        title = "Chore: {1}"
        prompt = "Do this: {1} ({2}, {3})"
        write = true
        """)
    jobs = offered(shop, "chore")
    assert [(t.title, t.file, t.prompt.split("\n")[0]) for t in jobs] == [
        ("Chore: Say hello", "", "Do this: Say hello ({2}, {3})"),
        ("Chore: stock.py", "stock.py", "Do this: stock.py (It counts wrong, 12)"),
        ("Chore: nowhere.py", "", "Do this: nowhere.py (x, {3})"),
        ("Chore: api/orders.py", "api/orders.py", "Do this: api/orders.py (y, {3})")]
    assert [t.target_tokens for t in jobs] == [20_000, len(BODY) // 4, 20_000, len(BODY) * 3 // 4]


def test_one_job_for_the_repository(shop):
    ours('[job.glossary]\nprompt = "Write a glossary of this project."\n')
    [job] = offered(shop, "glossary")
    assert (job.title, job.write, job.file) == ("glossary", False, "")
    assert job.prompt.startswith("Write a glossary of this project.\n\nRules: this is a read-only task")


def test_what_nobody_says(shop):
    ours('[job.a-b]\nprompt = "x"\n[job.c]\nprompt = "x"\nwrite = true\n[job.d]\nprompt = "x"\nwrite = true\n'
         'per-token = 2\nwords = ["zebra"]\nvalue = 70.5\ntokens = 3_000\ndifficulty = 2\n')
    assert offered(shop) == []
    ab, c, d = (laststand.KINDS[name] for name in ("a-b", "c", "d"))
    assert (ab.value, ab.tokens, ab.per_token, ab.difficulty, ab.words) == (50, 10_000, 1.0, 1.0, ["a", "b"])
    assert (c.per_token, c.write) == (4.0, True)  # who edits needs more
    assert (d.per_token, d.words, d.value, d.tokens, d.difficulty) == (2, ["zebra"], 70.5, 3_000, 2)


# ----------------------------------------------------------------- which files, and how many

def test_no_job_is_about_a_file_that_none_may_touch(shop, tmp_path, monkeypatch):
    """The user is working on it, it is off limits, it may hold secrets, or there is nothing in it to work on."""
    for name in ("mine.py", "gen/x.py", ".env.py", "keys/server.key/x.py", "ok.py"):
        write(shop, name, BODY)
    write(shop, "empty.py", "")
    write(shop, "big.py", "x = 1\n" * 80_000)
    if not laststand.WINDOWS:
        write(shop, "odd\x1b[2J.py", BODY)
        (shop / "link.py").symlink_to("ok.py")
    commit(shop)
    write(shop, "mine.py", BODY + "# more\n")
    names = [f.relative_to(shop).as_posix() for f in shop.rglob("*.py")]
    ours('[settings]\nexclude = ["gen/"]\n[job.look]\nfiles = ["*.py"]\nprompt = "{path}"\n'
         f'[job.list]\nitems = {[name for name in names if name.isprintable()]}\nprompt = "{{1}}"\n')
    assert {t.file for t in offered(shop, "look")} == {"api/orders.py", "ok.py", "stock.py"}
    assert {t.file for t in offered(shop, "list")} == {"api/orders.py", "ok.py", "stock.py"}


def test_a_submodule_is_no_file(shop, tmp_path):
    other = tmp_path / "other"
    write(other, "x.py", BODY)
    sh(other, "init", "-q")
    sh(other, "add", "-A")
    sh(other, "commit", "-q", "-m", "one")
    sh(shop, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(other), "lib")
    commit(shop)
    ours('[job.look]\nfiles = ["lib"]\nprompt = "{path}"\n[job.list]\nitems = ["lib"]\nprompt = "{1}"\n')
    assert offered(shop, "look", "list") == []


def test_small_files_and_long_lists(shop):
    for n in range(12):
        write(shop, f"many/m{n:02}.py", BODY + "x = 1\n" * n)
    commit(shop)

    def look(more=""):
        ours(f'[job.look]\nfiles = ["many/"]\nprompt = "{{path}}"\n{more}')
        return [t.file[-6:-3] for t in offered(shop, "look")]
    assert look() == ["m11", "m10", "m09", "m08", "m07"]  # as many as of the other kinds
    assert look("most = 2\n") == ["m11", "m10"] and len(look("most = 100\n")) == 12
    assert look(f"min-lines = {len((BODY + 'x').splitlines()) + 11}\n") == ["m11"]
    ours(f'[job.list]\nprompt = "{{1}}"\nitems = {[str(n) for n in range(30)]}\n')
    assert len(offered(shop, "list")) == 30  # somebody has written down all of them


def test_a_folder_further_down(shop):
    """Paths begin at the top of the repository, whatever folder laststand is run for. But no job is about a file
    outside of it: nobody could read that one."""
    ours('[job.look]\nfiles = ["/api/*.py", "stock.py"]\nprompt = "{path}"\n'
         '[job.list]\nitems = ["api/orders.py", "stock.py\\tx", "Other"]\nprompt = "{1}"\n')
    assert [(t.file, t.prompt.split("\n")[0]) for t in offered(shop / "api", "look")] == [("orders.py", "orders.py")]
    assert [(t.file, t.prompt.split("\n")[0]) for t in offered(shop / "api", "list")] == [
        ("orders.py", "orders.py"), ("", "Other")]


def test_without_git(tmp_path):
    write(tmp_path / "plain", "a.py", BODY)
    ours('[job.look]\nfiles = ["*.py"]\nprompt = "{path}"\n[job.all]\nprompt = "x"\n[job.list]\nitems = ["a.py", "b"]\n'
         'prompt = "{1}"\n')
    assert [t.file for t in offered(tmp_path / "plain", "look", "all", "list")] == ["a.py", "", "a.py", ""]


# ----------------------------------------------------------------- kinds that are built in

def test_a_built_in_kind_can_be_changed(shop):
    def jobs(kind, table):
        ours(f"[job.{kind}]\n{table}\n")
        return offered(shop, kind)
    before = {t.file: t for t in jobs("tests", "value = 60")}
    assert list(before) == ["api/orders.py", "web/cart.js", "stock.py"]
    assert [t.file for t in jobs("tests", "min-lines = 40")] == ["api/orders.py", "web/cart.js"]
    assert [t.file for t in jobs("tests", "most = 1")] == ["api/orders.py"]
    [job] = jobs("tests", 'most = 1\nprompt = "Write tests for `{path}` with hypothesis."\ntitle = "Test {path}"')
    assert job.prompt.startswith("Write tests for `api/orders.py` with hypothesis.\n\nRules: ")
    assert (job.title, job.id, job.write) == ("Test api/orders.py", before["api/orders.py"].id, True)
    assert jobs("bughunt", "min-lines = 10") and not jobs("bughunt", "min-lines = 1000")
    assert len(jobs("bughunt", "min-lines = 10\nmost = 1")) == 1
    assert jobs("refactor", "min-lines = 30\nmost = 1") and not jobs("refactor", "value = 1")
    assert laststand.KINDS["refactor"].value == 1 and laststand.KINDS["refactor"].tokens == 6_000
    jobs("custom", "value = 5")
    assert laststand.KINDS["custom"].value == 5


# ----------------------------------------------------------------- mistakes

@pytest.mark.parametrize("text, message", [
    ('[job.x]\npromt = "x"', '[job.x] promt: there is no such key. Did you mean "prompt"?'),
    ("[job.x]\nvalue = 3", "[job.x] needs a prompt, which says what is to be done"),
    ("[job.test]\nvalue = 90", "Or did you mean [job.tests]?"),
    ('[job.x]\nprompt = "x"\nfiles = 3', "[job.x] files takes a list of patterns, as in a .gitignore, not 3"),
    ('[job.x]\nprompt = "x"\nfiles = ["!x"]', "would allow something again"),
    ('[job.x]\nprompt = "{path}"\nfiles = ["*.py"]\nitems = ["x"]', "both files and items say what the jobs are about"),
    ('[job.x]\nprompt = "x"\nfiles = ["*.py"]', "the prompt has to say {path}, or no job would know what it is about"),
    ('[job.x]\nprompt = "{path}"\nitems = ["x"]', "the prompt has to say {1}"),
    ('[job.x]\nprompt = "Fix {path}"', "nothing stands for {path} here, unless there are files"),
    ('[job.x]\nprompt = "Fix {1}"', "nothing stands for {1} here, unless there are items"),
    ('[job.security]\nprompt = "Fix {path}"', "nothing stands for {path} here\n"),
    ('[job.tests]\nprompt = "Write tests"', "[job.tests]: the prompt has to say {path}"),
    ("[job.tests]\nwrite = false", "[job.tests] write: nobody can change that for a kind of job that is built in"),
    ('[job.docs]\nfiles = ["*.md"]', "[job.docs] files: nobody can change that"),
    ("[job.docs]\nmost = 3", "[job.docs] most: nobody can change that"),
    ('[job.x]\nprompt = "x"\nwrite = "yes"', '[job.x] write takes true or false, not "yes"'),
    ('[job.x]\nprompt = " "', "[job.x] prompt takes a text"), ('[job.x]\nprompt = "a\\u200bb"', "that nobody can see"),
    ('[job.x]\nprompt = "x"\ntitle = "a\\nb"', "[job.x] title: it has to fit on one line"),
    ('[job.x]\nprompt = "{1}"\nitems = ["a\\nb"]', "[job.x] items: it has to fit on one line"),
    ('[job.x]\nprompt = "{1}"\nitems = "a"', '[job.x] items takes a list of lines, not "a"'),
    ('[job.x]\nprompt = "{1}"\nitems = [3]', "[job.x] items takes a list of lines, not [3]"),
    ('[job.x]\nprompt = "x"\nvalue = -1', "[job.x] value takes a number from 0 to 1,000,000, not -1"),
    ('[job.x]\nprompt = "x"\nvalue = true', "[job.x] value takes a number"),
    ('[job.x]\nprompt = "x"\ndifficulty = 1000', "[job.x] difficulty takes a number from 0 to 10"),
    ('[job.x]\nprompt = "x"\nmost = 0', "[job.x] most takes a whole number from 1 on"),
    ('[job.x]\nprompt = "x"\nwords = [1]', "[job.x] words takes a list of words"),
    ('[job.x]\nprompt = "x"\nsource = "files"', "[job.x] source: there is no such key"),
    ('[job."a b"]\nprompt = "x"', "[job.a b]: a kind of job needs a short name of small letters"),
    ('[job.Docs]\nprompt = "x"', "a kind of job needs a short name"), ('[job.-x]\nprompt = "x"', "needs a short name"),
    ('[job.x-1a2b3c]\nprompt = "x"', "needs a short name"), ('[job.commits-run]\nprompt = "x"', "needs a short name"),
    ('[jobs.x]\nprompt = "x"', '[jobs]: Did you mean "job"?'),
    ('[job]\nprompt = "x"', "job has to be a table: [job.NAME]"),
])
def test_a_mistake_is_named(shop, capsys, text, message):
    ours(f"{text}\n")
    code, out = said(capsys, "scan", shop)
    assert code == 2 and out.startswith("error: ") and "config.toml: " in out and message in out
    assert out.count("\n") == 1


def test_a_prompt_can_have_other_braces(shop):
    ours('[job.x]\nprompt = """Dates look like \\\\d{4}-\\\\d{2} in ${HOME} and {name}."""\n'
         '[job.y]\nprompt = "Look for a{1} in {path}"\nfiles = ["stock.py"]\n')
    x, y = offered(shop, "x", "y")
    assert x.prompt.startswith("Dates look like \\d{4}-\\d{2} in ${HOME} and {name}.\n")
    assert y.prompt.startswith("Look for a{1} in stock.py\n")


# ----------------------------------------------------------------- what becomes of them

@pytest.fixture
def work(monkeypatch):
    """Sessions that do what `act(prompt, folder)` says. Returns the prompts of all of them."""
    prompts = []

    def begin(act=lambda prompt, folder: None):
        def session(prompt, cwd, model, write_, *_, **__):
            prompts.append(prompt)
            if write_:
                act(prompt, Path(cwd))
            return Result(True, tokens=10_000, usd=0.01, text="done")
        monkeypatch.setattr(laststand, "run_claude", session)
        prompts.clear()
        return prompts
    return begin


def go(root, *options):
    """A run without the kinds that are built in."""
    ours_only = ",".join(name for name in laststand.BUILT_IN["job"])
    assert laststand.main(["run", str(root), "-b", "3M", "-y", "--no-test", "--skip", ours_only, *options]) == 0
    return records(root)[-1]


def test_they_run_like_all_others(shop, work, capsys):
    ours('[job.docstrings]\nfiles = ["*.py"]\nprompt = "Add docstrings to {path}."\nwrite = true\n'
         '[job.glossary]\nprompt = "Write a glossary."\n')
    prompts = work(lambda prompt, folder: write(folder, re.search(r"to (\S+)\.\n", prompt)[1], '"""New."""\n'))
    r = go(shop)
    assert {j["title"]: j["verdict"] for j in r["jobs"]} == {
        "docstrings: api/orders.py": "unverified", "docstrings: stock.py": "unverified", "glossary": "report"}
    assert sh(shop, "show", f"{r['branch']}:stock.py") == '"""New."""' and clean(shop) and len(prompts) == 3
    assert "laststand: docstrings: stock.py" in sh(shop, "log", "--format=%s", r["branch"])
    assert "docstrings: stock.py" in report(shop)
    capsys.readouterr()
    code, out = said(capsys, "scan", shop)  # all of it waits for a review, or has been done
    later = [line.split(maxsplit=1)[1] for line in out.split("not offered again")[1].splitlines()[1:]]
    waiting = {f"docstrings: {name}: waits for your review on {r['branch']}" for name in ("stock.py", "api/orders.py")}
    assert code == 0 and " glossary: done on " in out and waiting <= {*later}


def test_a_line_is_done_until_it_changes(shop, work):
    def titles(*items):
        ours(f'[job.chore]\nprompt = "{{1}}: {{2}}"\nitems = {json.dumps(items)}\n')
        return [t.title for t in offered(shop, "chore")]
    before = ["Tidy up\tthe docs", "stock.py\tfaster"]
    assert titles(*before) == ["chore: Tidy up", "chore: stock.py"]
    work()
    go(shop)
    assert titles(*before) == []
    assert titles("Tidy up\tthe tests", *before) == ["chore: Tidy up"]
    write(shop, "stock.py", BODY.replace("x + ", "x - "))
    write(shop, "api/orders.py", "x = 1\n")
    commit(shop)
    assert titles(*before) == ["chore: stock.py"]  # this one is about a file, and that has changed


def test_a_job_for_the_repository_comes_back_once_much_has_changed(shop, work):
    def there(prompt="Write a glossary."):
        ours(f'[job.glossary]\nprompt = "{prompt}"\n')
        return bool(offered(shop, "glossary"))
    assert there()
    work()
    go(shop)
    assert not there() and there("Write a better glossary.") and not there()
    write(shop, "api/orders.py", BODY.replace("x + ", "x - ") * 3)
    commit(shop)
    assert there()


def test_two_at_a_time_never_work_on_the_same_file(shop, monkeypatch):
    """One that is not about a file could change any."""
    ours('[job.a]\nfiles = ["*.py"]\nprompt = "{path}"\nwrite = true\n'
         '[job.b]\nitems = ["stock.py\\tb", "web/cart.js\\tb", "Whatever\\tb"]\nprompt = "{1}"\nwrite = true\n')
    at_work, together = [], set()

    def session(prompt, cwd, *_, **__):
        name = prompt.split("\n")[0]
        at_work.append(name)
        laststand.time.sleep(0.2)
        together.add(tuple(sorted(at_work)))
        at_work.remove(name)
        return Result(True, tokens=10_000, usd=0.01, text="done")
    monkeypatch.setattr(laststand, "run_claude", session)
    r = go(shop, "-j", "4")
    assert len(r["jobs"]) == 5 and max(map(len, together)) == 3
    assert not any(names.count("stock.py") > 1 or "Whatever" in names and len(names) > 1 for names in together)


def test_a_goal_can_speak_for_them(shop, capsys):
    ours('[job.docstrings]\nprompt = "x"\nwords = ["docstring", "api"]\n[job.glossary]\nprompt = "x"\n')
    code, out = said(capsys, "plan", shop, "-b", "3M", "-g", "document the api, and a glossary", "--why",
                     "--only", "docstrings,glossary")
    assert code == 0 and out.count("x 2 for the goal") == 2 and "matched no kind" not in out


def test_they_go_by_their_names(shop, capsys):
    ours('[job.docstrings]\nfiles = ["*.py"]\nprompt = "{path}"\n[job.glossary]\nprompt = "x"\n')
    one, two = offered(shop, "docstrings")
    write(shop, "laststand.toml", '[settings]\nskip = ["glossary"]\n')
    assert [t.id for t in offered(shop, "docstrings", "glossary")] == [one.id, two.id]
    code, out = said(capsys, "scan", shop, "--only", f"docstrings,{two.id}", "--skip", one.id)
    assert code == 0 and [line.split()[0] for line in out.splitlines() if " tok  " in line] == [two.id]
    code, out = said(capsys, "scan", shop, "--only", "docstring")
    assert code == 2 and 'Did you mean "docstrings"?' in out
    code, out = said(capsys, "scan", shop, "--no-config")
    assert code == 0 and "docstrings" not in out


def test_long_lines_are_cut_in_a_title(shop):
    """But not the name of a file: it would be missed most."""
    deep = "/".join(["folder"] * 20) + "/stock.py"
    write(shop, deep, BODY)
    commit(shop)
    ours(f'[job.chore]\nitems = ["{"word " * 60}", "{deep}\\tx"]\nprompt = "{{1}}"\n')
    text, file = offered(shop, "chore")
    assert text.title == f"chore: {('word ' * 60)[:100]}..." and file.title == f"chore: {deep}"
    assert text.prompt.startswith(("word " * 60).strip() + "\n")
