"""Print CHANGELOG.md's notes for a tag. Fails if the tag, the code and the changelog disagree."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def release_notes(tag: str) -> str:
    version = re.search(r'^VERSION = "(.+)"', (ROOT / "laststand.py").read_text(encoding="utf-8"), re.M)[1]
    if tag != f"v{version}":
        sys.exit(f"tag {tag} does not match VERSION {version} in laststand.py")
    section = re.search(rf"^## \[{re.escape(version)}\] - \d{{4}}-\d\d-\d\d\n(.*?)(?=^## \[|^\[|\Z)",
                        (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M | re.S)
    if not section or not section[1].strip():
        sys.exit(f"CHANGELOG.md has no notes for {version}")
    return section[1].strip() + "\n"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(release_notes(sys.argv[1]), end="")
