"""The documents say what the code does."""
import re
import subprocess
import sys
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


def test_install_commands_and_citation_name_this_version():
    assert set(re.findall(r"laststand@v([\d.]+)", README)) == {laststand.VERSION}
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
        assert [float(x) for x in cells[-3:]] == [kind.value, kind.overhead, kind.mult], name


@pytest.mark.parametrize("page", sorted(p.relative_to(ROOT).as_posix() for p in
                                        [*ROOT.glob("*.md"), *ROOT.glob("docs/*.md")]))
def test_links_between_documents_lead_somewhere(page):
    text = (ROOT / page).read_text(encoding="utf-8")
    for link in re.findall(r"\]\(([^)\s]+)\)|(?:src|href)=\"([^\"]+)\"", text):
        target = "".join(link)
        if re.match(r"[a-z]+:", target):
            continue
        path, _, anchor = target.partition("#")
        file = (ROOT / page).parent / path if path else ROOT / page
        assert file.exists(), f"{page} links to {target}"
        if anchor:
            heads = re.findall(r"^#+ (.+)$", file.read_text(encoding="utf-8"), re.M)
            slugs = {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in heads}
            assert anchor in slugs, f"{page} links to {target}"
