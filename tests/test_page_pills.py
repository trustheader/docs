"""The kind, reader, status and topic pills under each page title."""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.build_docs import stage

ROOT = Path(__file__).resolve().parents[1]
SOURCE = {"name": "trustheader", "url": "https://github.com/trustheader/trustheader"}
PAGES = {
    "index.md": "# Home\n",
    "all.md": "---\nkind: guide\nreader: operator\ntags: [Prometheus]\n---\n\n# All\n",
    "design.md": "---\nkind: design\nreader: contributor\ndesign_status: approved\n---\n\n# Design\n",
    "none.md": "# None\n",
    "tags.md": "# Tags\n\n<!-- material/tags -->\n",
}


def pills(page: Path) -> list[str]:
    """The visible and hidden text of each pill, only if the row follows the h1."""
    row = re.search(r'</h1>\s*<ul class="page-pills".*?</ul>', page.read_text(), re.DOTALL)
    if row is None:
        return []
    items = re.findall(r"<li>(.*?)</li>", row[0], re.DOTALL)
    return [re.sub(r"<[^>]+>", "", item).strip() for item in items]


def test_pages_show_their_pills_under_the_title(tmp_path: Path) -> None:
    source = tmp_path / "source"
    (source / "docs").mkdir(parents=True)
    for name, body in PAGES.items():
        (source / "docs" / name).write_text(body, encoding="utf-8")
    nav = ", ".join(f'{{ {name[:-3]} = "{name}" }}' for name in PAGES)
    (source / "docs.toml").write_text(
        f'[site]\nname = "fixture"\ndescription = "Fixture docs."\nnav = [{nav}]\n',
        encoding="utf-8",
    )
    staged = tmp_path / "staged"
    base = tomllib.loads((ROOT / "shared/base.toml").read_text(encoding="utf-8"))
    stage(source, staged, SOURCE, base, ROOT / "assets/brand.css")

    subprocess.run(
        [sys.executable, "-m", "zensical", "build", "--clean", "-f", "zensical.toml"],
        cwd=staged,
        check=True,
        timeout=60,
    )

    site = staged / "site"
    assert pills(site / "all/index.html") == ["Kind: Guide", "For operators", "Topic: Prometheus"]
    assert pills(site / "design/index.html") == [
        "Kind: Design record",
        "For contributors",
        "Status: Approved",
    ]
    assert 'class="page-pills"' not in (site / "none/index.html").read_text()
    tagged = (site / "all/index.html").read_text()
    assert 'class="md-tags"' not in tagged
    link = re.search(r'<a class="page-pill page-pill-topic" href="([^"]+)"', tagged)
    assert link and "tags" in link[1]
