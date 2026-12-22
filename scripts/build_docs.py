"""Build the TrustHeader documentation site from the source repository.

The source repository owns docs/ and a docs.toml manifest declaring site
identity, navigation and exclusions. This repository owns everything else:
theme, validation strictness, the build and the deployment. The generated
Zensical configuration is written into a disposable work tree so the source
repository never carries site tooling and this repository never carries
product content.
"""

from __future__ import annotations

import argparse
import base64
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path, PurePosixPath
from typing import Any

import tomli_w

SITE_URL = "https://docs.trustheader.app/"

# Working state that is never publishable, whatever a manifest says. These are
# applied before the manifest's own exclusions and cannot be overridden by it.
MANDATORY_EXCLUDES = (
    "superpowers/**",
    "history/**",
    "**/superpowers/**",
)

ALLOWED_MANIFEST_TABLES = {"site", "assets", "overrides"}
REQUIRED_SITE_FIELDS = ("name", "description", "nav")


class ManifestError(Exception):
    """The source manifest is incomplete, or points outside its docs directory."""


def collect_nav_paths(value: Any) -> set[Path]:
    """Return every Markdown source path referenced by a navigation value.

    External URLs are rejected outright. A single-project site has no reason to
    navigate off itself, and a nav entry that leaves the site is the shape that
    silently produces an unreachable page.
    """
    found: set[Path] = set()
    if isinstance(value, str):
        if "://" in value:
            raise ManifestError(f"navigation target is not a local page: {value}")
        candidate = PurePosixPath(value)
        if candidate.is_absolute() or ".." in candidate.parts:
            raise ManifestError(f"navigation path points outside docs: {value}")
        if candidate.suffix != ".md":
            raise ManifestError(f"navigation target is not Markdown: {value}")
        found.add(Path(*candidate.parts))
    elif isinstance(value, list):
        for item in value:
            found.update(collect_nav_paths(item))
    elif isinstance(value, dict):
        for item in value.values():
            found.update(collect_nav_paths(item))
    else:
        raise ManifestError(f"unsupported navigation value: {value!r}")
    return found


def load_manifest(path: Path) -> dict[str, Any]:
    """Parse and validate the source repository's docs.toml."""
    try:
        manifest = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ManifestError(f"{path}: {exc}") from exc

    unknown = set(manifest) - ALLOWED_MANIFEST_TABLES
    if unknown:
        raise ManifestError(f"{path}: unsupported top-level tables: {', '.join(sorted(unknown))}")

    for table in ("assets", "overrides"):
        if table in manifest and not isinstance(manifest[table], dict):
            raise ManifestError(f"{path}: [{table}] must be a table")

    site = manifest.get("site")
    if not isinstance(site, dict):
        raise ManifestError(f"{path}: missing [site] table")
    for field in REQUIRED_SITE_FIELDS:
        if not site.get(field):
            raise ManifestError(f"{path}: [site] is missing required field '{field}'")
    if not isinstance(site["nav"], list):
        raise ManifestError(f"{path}: [site].nav must be an array")
    collect_nav_paths(site["nav"])

    excludes = site.get("exclude", [])
    if not isinstance(excludes, list) or not all(isinstance(item, str) for item in excludes):
        raise ManifestError(f"{path}: [site].exclude must be an array of glob strings")
    for pattern in excludes:
        # An exclusion becomes a Path.glob() against the staging tree and then a
        # delete. An absolute pattern or one containing a ".." segment would
        # reach outside that tree, so reject it here rather than at the unlink.
        # A backslash is a literal filename character on this runtime, so a
        # pattern like "..\\outside\\**" survives the parts check as one
        # component. Reject the separator outright rather than reason about it.
        candidate = PurePosixPath(pattern)
        if "\\" in pattern or candidate.is_absolute() or ".." in candidate.parts:
            raise ManifestError(f"{path}: [site].exclude pattern escapes the docs tree: {pattern}")
    return manifest


def deep_merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    """Deep-copy and merge dictionaries; lists and scalars replace."""
    result = copy.deepcopy(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def site_config(
    base: dict[str, Any], manifest: dict[str, Any], source: dict[str, str]
) -> dict[str, Any]:
    """Compose the generated Zensical config from site defaults and source identity."""
    site = manifest["site"]
    derived: dict[str, Any] = {
        "site_name": site["name"],
        "site_description": site["description"],
        "site_author": site.get("author", "Rob Knight"),
        "site_url": SITE_URL,
        "repo_name": f"trustheader/{source['name']}",
        "repo_url": source["url"],
        "edit_uri": "edit/main/docs/",
        "nav": site["nav"],
        "extra_css": ["stylesheets/brand.css", *manifest.get("assets", {}).get("extra_css", [])],
    }
    project = deep_merge(base.get("project", {}), derived)
    # A manifest may adjust presentation, but never the validation gates: a
    # content change must not be able to turn strict mode or link checking off.
    overrides = copy.deepcopy(manifest.get("overrides", {}))
    for locked in ("strict", "validation", "docs_dir", "site_dir"):
        overrides.pop(locked, None)
    project = deep_merge(project, overrides)
    return {"project": project}


def run(command: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> None:
    """Run one build command and fail with its original exit status."""
    subprocess.run(command, cwd=cwd, env=env, check=True)


def clone_source(source: dict[str, str], destination: Path, token: str | None) -> Path:
    """Clone the source repository without putting the token in the URL or argv."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
        env.update(
            {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "http.extraHeader",
                "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
            }
        )
    run(
        ["git", "clone", "--depth", "1", "--filter=blob:none", source["url"], str(destination)],
        cwd=destination.parent,
        env=env,
    )
    return destination


# `attr_list` attaches attributes to an element that already exists. A bare
# `[text]{.class}` is not one, so Python-Markdown emits it verbatim and the page
# ships with markup as prose — a defect the build otherwise passes cleanly.
LITERAL_ATTR_SPAN = re.compile(r"(?<!`)\[[^\]\[\n]+\]\{[.#][^}\n]+\}")


def assert_no_literal_attr_spans(docs_dir: Path) -> None:
    """Reject `[text]{.class}`, which renders as visible markup rather than a span."""
    offences: list[str] = []
    for page in sorted(docs_dir.rglob("*.md")):
        for number, line in enumerate(page.read_text(encoding="utf-8").splitlines(), start=1):
            match = LITERAL_ATTR_SPAN.search(line)
            if match:
                offences.append(f"{page.relative_to(docs_dir)}:{number}: {match.group(0)}")
    if offences:
        raise ManifestError(
            'attribute lists cannot create a span; use <span class="..."> instead:\n  '
            + "\n  ".join(offences)
        )


def assert_no_symlinks(docs_dir: Path) -> None:
    """Refuse to stage a docs tree containing symbolic links.

    A link inside the source tree would be followed into whatever it points at,
    publishing content from outside `docs/` — or, pointed at a directory above
    itself, sending the copy into a loop. Documentation has no legitimate use
    for one, so this is a hard failure rather than a skip.
    """
    for entry in docs_dir.rglob("*"):
        if entry.is_symlink():
            raise ManifestError(
                f"symbolic link in the docs tree is not allowed: {entry.relative_to(docs_dir)}"
            )


def remove_excluded_docs(docs_dir: Path, patterns: list[str]) -> None:
    """Remove excluded Markdown from the disposable build tree."""
    for pattern in patterns:
        for target in docs_dir.glob(pattern):
            if target.is_dir():
                shutil.rmtree(target)
            elif target.is_file():
                target.unlink()


def stage(
    source_dir: Path, work: Path, source: dict[str, str], base: dict[str, Any], stylesheet: Path
) -> None:
    """Create a disposable docs-only tree and its generated configuration."""
    manifest_path = source_dir / "docs.toml"
    docs_source = source_dir / "docs"
    if not manifest_path.is_file() or not docs_source.is_dir():
        raise ManifestError(
            f"{source['name']}: expected docs.toml and docs/ at the repository root"
        )
    manifest = load_manifest(manifest_path)

    assert_no_symlinks(docs_source)
    assert_no_literal_attr_spans(docs_source)

    work.mkdir(parents=True)
    docs_destination = work / "docs"
    shutil.copytree(docs_source, docs_destination, symlinks=False)
    remove_excluded_docs(
        docs_destination,
        [*MANDATORY_EXCLUDES, *manifest["site"].get("exclude", [])],
    )

    missing = sorted(
        str(nav_path)
        for nav_path in collect_nav_paths(manifest["site"]["nav"])
        if not (docs_destination / nav_path).is_file()
    )
    if missing:
        raise ManifestError("navigation targets are missing or excluded: " + ", ".join(missing))

    styles = docs_destination / "stylesheets"
    styles.mkdir(parents=True, exist_ok=True)
    shutil.copy2(stylesheet, styles / "brand.css")
    shutil.copytree(stylesheet.parent / "fonts", docs_destination / "fonts", dirs_exist_ok=True)
    # Beside docs/, not inside it, so the templates are never published.
    shutil.copytree(Path(__file__).resolve().parents[1] / "shared/overrides", work / "overrides")
    generated = site_config(base, manifest, source)
    (work / "zensical.toml").write_text(tomli_w.dumps(generated), encoding="utf-8")


def build(args: argparse.Namespace) -> None:
    root = Path(__file__).resolve().parents[1]
    config = json.loads((root / args.config).read_text(encoding="utf-8"))
    source = config.get("source")
    if not isinstance(source, dict) or not source.get("name") or not source.get("url"):
        raise ManifestError(f"{args.config} must contain a source object with 'name' and 'url'")

    work = root / "build-work"
    output = root / "site"
    if work.exists():
        shutil.rmtree(work)
    if output.exists():
        shutil.rmtree(output)
    work.mkdir()

    if args.source_root:
        source_dir = Path(args.source_root).resolve()
    else:
        source_dir = clone_source(source, work / "source", os.environ.get("DOCS_READ_TOKEN"))

    staged = work / "staged"
    stage(
        source_dir,
        staged,
        source,
        tomllib.loads((root / "shared/base.toml").read_text(encoding="utf-8")),
        root / "assets/brand.css",
    )
    run([sys.executable, "-m", "zensical", "build", "--clean", "-f", "zensical.toml"], cwd=staged)
    shutil.copytree(staged / "site", output)

    pages = sum(1 for _ in output.rglob("index.html"))
    print(f"Built {pages} pages into {output}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="docs-source.json")
    parser.add_argument(
        "--source-root",
        help="path to a local checkout of the source repository; omit to clone it",
    )
    return parser.parse_args()


def main() -> int:
    try:
        build(parse_args())
    except (
        ManifestError,
        OSError,
        subprocess.CalledProcessError,
        KeyError,
        json.JSONDecodeError,
    ) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
