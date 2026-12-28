"""The documents say what the code does."""
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import laststand

ROOT = Path(laststand.__file__).resolve().parent
README = (ROOT / "README.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("tag, ok", [(f"v{laststand.VERSION}", True), ("v9.9.9", False)])
def test_release_notes_exist_for_this_version_only(tag, ok):
    p = subprocess.run([sys.executable, ROOT / "scripts" / "release_notes.py", tag],
                       capture_output=True, encoding="utf-8")
    assert (p.returncode == 0) == ok and bool(p.stdout.strip()) == ok, p.stderr
    assert "## [" not in p.stdout  # one version's notes, not the whole file


def test_citation_names_this_version():
    assert f"\nversion: {laststand.VERSION}\n" in (ROOT / "CITATION.cff").read_text(encoding="utf-8")


def test_readme_documents_every_option(capsys):
    with pytest.raises(SystemExit):
        laststand.main(["run", "--help"])
    options = set(re.findall(r"(?<!\w)--[a-z][a-z-]+", capsys.readouterr().out)) - {"--help", "--smart-model"}
    table = README.split("## Options")[1].split("\n## ")[0]
    assert options and {o for o in options if o not in table} == set()


def test_documented_costs_and_worths_are_the_ones_in_the_code():
    page = (ROOT / "docs" / "how-it-works.md").read_text(encoding="utf-8")
    rows = {k: rest for k, rest in re.findall(r"^\| `(\w+)` \|(.*)\|$", page, re.M)}
    assert set(rows) == set(laststand.KINDS)
    for name, kind in laststand.KINDS.items():
        cells = [cell.strip().replace(",", "") for cell in rows[name].split("|")]
        assert [float(x) for x in cells[-3:]] == [kind.value, kind.tokens, kind.per_token], name


SETTINGS_PAGE = (ROOT / "docs" / "settings.md").read_text(encoding="utf-8")


def table(page, heading):
    """The cells of the table below a heading, by what is in the first one."""
    rows = re.findall(r"^\| `([\w-]+)` \|(.*)\|$", page.split(f"\n## {heading}\n")[1].split("\n## ")[0], re.M)
    return {name: [cell.strip() for cell in rest.split(" | ")] for name, rest in rows}


def test_every_setting_is_documented_with_what_it_is_by_default():
    rows, built_in = table(SETTINGS_PAGE, "All settings"), laststand.BUILT_IN["settings"]
    assert set(rows) == set(laststand.SETTINGS)
    assert [name for name in rows if rows[name][1] != "no"] == list(laststand.FOR_REPOSITORIES)
    assert {name for name in rows if rows[name][1] == "yes"} == set(laststand.ADD_UP)  # others only narrow
    assert {rows[name][1] for name in rows} == {"yes", "no", "fewer"}
    for name, (*_, unless) in rows.items():
        if unless.startswith("`"):
            assert tomllib.loads(f"it = {unless.strip('`')}")["it"] == built_in[name], name
        else:
            assert not built_in.get(name) or name == "code", name


def test_every_mode_is_documented_with_its_settings():
    rows = table(SETTINGS_PAGE, "Modes")
    assert set(rows) == set(laststand.MODES)
    for name, (_, reserve, jobs, more) in rows.items():
        said = f"reserve = {reserve}\njobs = {jobs}\n{more}".replace("`", "")
        assert tomllib.loads(said) == laststand.MODES[name], name


@pytest.mark.parametrize("example", [block for page in (README, SETTINGS_PAGE)
                                     for block in re.findall(r"^```toml\n(.*?)^```$", page, re.M | re.S)])
def test_the_examples_of_settings_can_be_copied(repo, capsys, example):
    yours = any(word in example for word in ("[mode.", "[model.", "models ="))
    file = laststand.HOME / "config.toml" if yours else repo / "laststand.toml"
    file.parent.mkdir(exist_ok=True)
    file.write_text(example, encoding="utf-8")
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 0
    assert file.name in capsys.readouterr().out or "[settings]" not in example


# An address of a file in this repository, for pages that are also read in other places
OURS = re.compile(r"https://(?:github\.com/d3vn0mi/laststand/blob|raw\.githubusercontent\.com/d3vn0mi/laststand)/main/")


def links(page) -> list[str]:
    text = (ROOT / page).read_text(encoding="utf-8")
    return ["".join(link) for link in re.findall(r"\]\(([^)\s]+)\)|(?:src|href)=\"([^\"]+)\"", text)]


@pytest.mark.parametrize("page", sorted(p.relative_to(ROOT).as_posix() for p in
                                        [*ROOT.glob("*.md"), *ROOT.glob("docs/*.md")]))
def test_links_between_documents_lead_somewhere(page):
    for target in links(page):
        ours = OURS.match(target)
        if re.match(r"[a-z]+:", target) and not ours:
            continue
        path, _, anchor = target[ours.end() if ours else 0:].partition("#")
        file = (ROOT if ours else (ROOT / page).parent) / path if path else ROOT / page
        assert file.exists(), f"{page} links to {target}"
        if anchor:
            heads = re.findall(r"^#+ (.+)$", file.read_text(encoding="utf-8"), re.M)
            slugs = {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in heads}
            assert anchor in slugs, f"{page} links to {target}"


def test_readme_can_be_read_without_the_files_next_to_it():
    """PyPI shows it too, and a relative link leads nowhere there."""
    assert [target for target in links("README.md") if not re.match(r"https://|#", target)] == []
