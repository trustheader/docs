"""Contract tests for the documentation build.

These cover the parts that can fail silently: a navigation entry that points at
a page the manifest also excluded, and a manifest that tries to relax the
validation gates this repository owns.
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from argparse import Namespace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import build_docs
from scripts.build_docs import (
    ManifestError,
    collect_nav_paths,
    load_manifest,
    render_command,
    render_env,
    render_site,
    site_config,
    stage,
)

SOURCE = {"name": "trustheader", "url": "https://github.com/trustheader/trustheader"}
BRAND_CSS = Path(__file__).resolve().parents[1] / "assets/brand.css"


def base_config() -> dict:
    root = Path(__file__).resolve().parents[1]
    return tomllib.loads((root / "shared/base.toml").read_text(encoding="utf-8"))


def write_source(tmp_path: Path, manifest: str, pages: dict[str, str]) -> Path:
    source = tmp_path / "source"
    (source / "docs").mkdir(parents=True)
    (source / "docs.toml").write_text(manifest, encoding="utf-8")
    for name, body in pages.items():
        page = source / "docs" / name
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(body, encoding="utf-8")
    return source


MINIMAL_MANIFEST = """
[site]
name = "TrustHeader documentation"
description = "Example documentation."

[[site.nav]]
Home = "index.md"
"""


def test_nav_paths_are_collected_from_nested_structures():
    nav = [{"Home": "index.md"}, {"Group": [{"One": "a/one.md"}, {"Two": "a/two.md"}]}]
    assert collect_nav_paths(nav) == {Path("index.md"), Path("a/one.md"), Path("a/two.md")}


@pytest.mark.parametrize(
    "target",
    ["../outside.md", "/absolute.md", "https://example.invalid/page/", "notes.txt"],
)
def test_nav_targets_outside_the_docs_tree_are_rejected(target):
    with pytest.raises(ManifestError):
        collect_nav_paths([{"Bad": target}])


def test_manifest_requires_identity_and_navigation(tmp_path):
    path = tmp_path / "docs.toml"
    path.write_text('[site]\nname = "x"\n', encoding="utf-8")
    with pytest.raises(ManifestError):
        load_manifest(path)


def test_manifest_rejects_unknown_top_level_tables(tmp_path):
    path = tmp_path / "docs.toml"
    path.write_text(MINIMAL_MANIFEST + '\n[deploy]\nworker = "somewhere"\n', encoding="utf-8")
    with pytest.raises(ManifestError):
        load_manifest(path)


def test_a_manifest_cannot_relax_the_validation_gates(tmp_path):
    path = tmp_path / "docs.toml"
    path.write_text(
        MINIMAL_MANIFEST
        + """
[overrides]
strict = false

[overrides.validation]
invalid_links = false
""",
        encoding="utf-8",
    )
    with pytest.raises(ManifestError, match=r"unsupported \[overrides\] keys"):
        load_manifest(path)


def test_allowed_presentational_overrides_apply_without_weakening_gates(tmp_path):
    path = tmp_path / "docs.toml"
    path.write_text(
        MINIMAL_MANIFEST
        + """
[overrides]
site_name = "Overridden"
site_description = "Updated description."
copyright = "Custom notice"

[overrides.theme]
language = "en"
logo = "images/logo.svg"
favicon = "images/favicon.png"
features = ["navigation.top"]

[overrides.theme.icon]
repo = "fontawesome/brands/github"

[overrides.extra]
homepage = "https://docs.trustheader.app/"
""",
        encoding="utf-8",
    )
    generated = site_config(base_config(), load_manifest(path), SOURCE)["project"]
    assert generated["strict"] is True
    assert generated["validation"]["invalid_links"] is True
    assert generated["validation"]["invalid_link_anchors"] is True
    assert generated["theme"]["custom_dir"] == "overrides"
    assert generated["site_name"] == "Overridden"
    assert generated["site_description"] == "Updated description."
    assert generated["copyright"] == "Custom notice"
    assert generated["theme"]["logo"] == "images/logo.svg"
    assert generated["theme"]["favicon"] == "images/favicon.png"
    assert generated["theme"]["features"] == ["navigation.top"]
    assert generated["theme"]["icon"]["repo"] == "fontawesome/brands/github"
    assert generated["extra"]["homepage"] == "https://docs.trustheader.app/"


def test_navigation_target_removed_by_an_exclusion_fails_the_build(tmp_path):
    source = write_source(
        tmp_path,
        """
[site]
name = "TrustHeader documentation"
description = "Example documentation."
exclude = ["internal/**"]

[[site.nav]]
Home = "index.md"

[[site.nav]]
Internal = "internal/notes.md"
""",
        {"index.md": "# Home\n", "internal/notes.md": "# Notes\n"},
    )
    with pytest.raises(ManifestError, match="internal/notes.md"):
        stage(source, tmp_path / "work", SOURCE, base_config(), BRAND_CSS)


def test_working_state_is_always_excluded_even_when_the_manifest_is_silent(tmp_path):
    source = write_source(
        tmp_path,
        MINIMAL_MANIFEST,
        {"index.md": "# Home\n", "superpowers/plan.md": "# Scratch plan\n"},
    )
    work = tmp_path / "work"
    stage(source, work, SOURCE, base_config(), BRAND_CSS)
    assert (work / "docs/index.md").is_file()
    assert not (work / "docs/superpowers").exists()


def test_staging_writes_a_generated_config_and_the_brand_stylesheet(tmp_path):
    source = write_source(tmp_path, MINIMAL_MANIFEST, {"index.md": "# Home\n"})
    work = tmp_path / "work"
    stage(source, work, SOURCE, base_config(), BRAND_CSS)
    generated = tomllib.loads((work / "zensical.toml").read_text(encoding="utf-8"))["project"]
    assert generated["site_url"] == "https://docs.trustheader.app/"
    assert generated["repo_name"] == "trustheader/trustheader"
    assert generated["extra_css"] == ["stylesheets/brand.css"]
    assert (work / "docs/stylesheets/brand.css").is_file()
    fonts = work / "docs/fonts"
    for subset in ("latin", "latin-ext", "vietnamese"):
        assert (fonts / f"space-grotesk-{subset}.woff2").read_bytes().startswith(b"wOF2")
    licence = (fonts / "space-grotesk-LICENCE.txt").read_text(encoding="utf-8")
    assert "SIL OPEN FONT LICENSE" in licence


def test_a_source_without_a_manifest_is_rejected(tmp_path):
    source = tmp_path / "source"
    (source / "docs").mkdir(parents=True)
    with pytest.raises(ManifestError, match="docs.toml"):
        stage(source, tmp_path / "work", SOURCE, base_config(), BRAND_CSS)


def test_mermaid_fence_survives_into_the_generated_config(tmp_path):
    """A ```mermaid block must reach the theme as `pre.mermaid`, not a code listing.

    Declaring superfences replaces the theme's default fence set, so losing this
    entry degrades every diagram on the site silently — the build still passes.
    """
    path = tmp_path / "docs.toml"
    path.write_text(MINIMAL_MANIFEST, encoding="utf-8")
    generated = site_config(base_config(), load_manifest(path), SOURCE)["project"]
    fences = generated["markdown_extensions"]["pymdownx"]["superfences"]["custom_fences"]
    assert {
        "name": "mermaid",
        "class": "mermaid",
        "format": "pymdownx.superfences.fence_code_format",
    } in fences


@pytest.mark.parametrize(
    "pattern",
    ["../outside/**", "/etc/**", "internal/../../secrets/**", r"..\outside\**"],
)
def test_exclusion_patterns_that_escape_the_docs_tree_are_rejected(tmp_path, pattern):
    """An exclusion becomes a glob and then a delete, so it must stay inside the tree."""
    path = tmp_path / "docs.toml"
    # A TOML literal string, so a backslash in the pattern reaches the parser intact.
    path.write_text(
        MINIMAL_MANIFEST.replace(
            'description = "Example documentation."',
            'description = "Example documentation."\nexclude = [\'' + pattern + "']",
        ),
        encoding="utf-8",
    )
    with pytest.raises(ManifestError, match="escapes the docs tree"):
        load_manifest(path)


def test_a_symbolic_link_in_the_docs_tree_fails_the_build(tmp_path):
    """A link would publish content from outside docs/, or loop the copy."""
    source = write_source(tmp_path, MINIMAL_MANIFEST, {"index.md": "# Home\n"})
    outside = tmp_path / "outside.md"
    outside.write_text("# Not for publication\n", encoding="utf-8")
    (source / "docs" / "leak.md").symlink_to(outside)
    with pytest.raises(ManifestError, match="symbolic link"):
        stage(source, tmp_path / "work", SOURCE, base_config(), BRAND_CSS)


@pytest.mark.parametrize("table", ["assets", "overrides"])
def test_a_scalar_where_a_table_is_expected_is_rejected(tmp_path, table):
    """A string here would surface as an AttributeError instead of a clear error."""
    path = tmp_path / "docs.toml"
    path.write_text(
        f'{table} = "not-a-table"\n' + MINIMAL_MANIFEST,
        encoding="utf-8",
    )
    with pytest.raises(ManifestError, match=rf"\[{table}\] must be a table"):
        load_manifest(path)


def test_a_literal_attribute_span_fails_the_build(tmp_path):
    """`[text]{.class}` renders as visible markup — attr_list needs a real element."""
    source = write_source(
        tmp_path,
        MINIMAL_MANIFEST,
        {"index.md": "# Home\n\nStatus: [Implemented]{.status-implemented}\n"},
    )
    with pytest.raises(ManifestError, match="cannot create a span"):
        stage(source, tmp_path / "work", SOURCE, base_config(), BRAND_CSS)


def test_an_attribute_list_on_a_real_element_is_allowed(tmp_path):
    """The guard must not fire on the legitimate uses of attr_list."""
    source = write_source(
        tmp_path,
        MINIMAL_MANIFEST,
        {
            "index.md": '# Home\n\nA `code`{.x} span, a table {.y}, and <span class="z">HTML</span>.\n'
        },
    )
    stage(source, tmp_path / "work", SOURCE, base_config(), BRAND_CSS)
    assert (tmp_path / "work/docs/index.md").is_file()


@pytest.mark.parametrize(
    ("target", "diagnostic"),
    [
        ("guide/usage.md#usage", None),
        ("guide/missing.md", "page does not exist"),
        ("guide/usage.md#missing", "anchor does not exist"),
    ],
)
def test_staged_build_checks_internal_links(
    tmp_path: Path, target: str, diagnostic: str | None
) -> None:
    """Strict link and anchor checks run in Zensical under the isolated render command."""
    source = write_source(
        tmp_path,
        """
[site]
name = "TrustHeader documentation"
description = "Example documentation."

[[site.nav]]
Home = "index.md"

[[site.nav]]
Usage = "guide/usage.md"
""",
        {
            "index.md": f"# Fixture\n\n[Usage]({target})\n",
            "guide/usage.md": "# Usage\n\nDetails.\n",
        },
    )
    staged = tmp_path / "staged"
    stage(source, staged, SOURCE, base_config(), BRAND_CSS)

    result = subprocess.run(
        render_command(),
        cwd=staged,
        env=render_env(),
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    output = result.stdout + result.stderr
    if diagnostic is None:
        assert result.returncode == 0, output
        assert (staged / "site/guide/usage/index.html").is_file()
    else:
        assert result.returncode == 1, output
        assert diagnostic in output, output


@pytest.mark.parametrize(
    "override_block",
    [
        '[overrides.markdown_extensions."docs.custom_ext"]\n',
        "[overrides.plugins.custom]\n",
        '[overrides]\nhooks = ["docs/hook.py"]\n',
        '[overrides]\nextra_javascript = ["js/extra.js"]\n',
        '[overrides]\nextra_templates = ["custom.html"]\n',
        '[overrides.theme]\ncustom_dir = "docs/templates"\n',
        '[overrides.theme]\nname = "custom"\n',
        '[overrides.theme]\nstatic_templates = ["custom.html"]\n',
        '[overrides.extra]\npolyfills = ["js/polyfill.js"]\n',
        "[overrides]\nstrict = false\n",
        "[overrides.validation]\ninvalid_links = false\n",
        '[overrides]\ndocs_dir = "other"\n',
        '[overrides]\nsite_dir = "other"\n',
        '[overrides]\nunknown_option = "value"\n',
    ],
)
def test_disallowed_overrides_are_rejected(tmp_path: Path, override_block: str) -> None:
    """Only allowlisted presentational keys may appear under [overrides]."""
    path = tmp_path / "docs.toml"
    path.write_text(MINIMAL_MANIFEST + "\n" + override_block, encoding="utf-8")
    with pytest.raises(ManifestError):
        manifest = load_manifest(path)
        site_config(base_config(), manifest, SOURCE)


def test_staging_only_copies_supported_documentation_files(tmp_path: Path) -> None:
    """Non-documentation files in source docs/ are omitted from the staged tree."""
    source = write_source(
        tmp_path,
        MINIMAL_MANIFEST,
        {
            "index.md": "# Home\n",
            "api/schema.json": '{"ok": true}\n',
            "images/logo.svg": "<svg></svg>\n",
            "__init__.py": "",
            "helper.py": "VALUE = 1\n",
            "scripts/check.sh": "#!/bin/sh\n",
            "scripts/widget.js": "console.log(1);\n",
        },
    )
    work = tmp_path / "work"
    stage(source, work, SOURCE, base_config(), BRAND_CSS)

    assert (work / "docs/index.md").is_file()
    assert (work / "docs/api/schema.json").is_file()
    assert (work / "docs/images/logo.svg").is_file()
    assert not (work / "docs/__init__.py").exists()
    assert not (work / "docs/helper.py").exists()
    assert not (work / "docs/scripts/check.sh").exists()
    assert not (work / "docs/scripts/widget.js").exists()


def test_site_config_enforces_override_allowlist_directly() -> None:
    """Calling site_config directly still validates overrides without load_manifest."""
    manifest = {
        "site": {
            "name": "TrustHeader documentation",
            "description": "Example documentation.",
            "nav": [{"Home": "index.md"}],
        },
        "overrides": {
            "markdown_extensions": {"docs.custom_ext": {}},
        },
    }
    with pytest.raises(ManifestError, match="markdown_extensions"):
        site_config(base_config(), manifest, SOURCE)


@pytest.mark.parametrize(
    "override_block",
    [
        '[overrides]\ntheme = "material"\n',
        '[overrides]\nextra = "invalid"\n',
        "[overrides]\nsite_name = 123\n",
    ],
)
def test_override_type_mismatches_are_rejected(tmp_path: Path, override_block: str) -> None:
    """Nested tables and scalar overrides must match their expected types."""
    path = tmp_path / "docs.toml"
    path.write_text(MINIMAL_MANIFEST + "\n" + override_block, encoding="utf-8")
    with pytest.raises(ManifestError):
        load_manifest(path)


@pytest.mark.parametrize(
    "assets_block",
    [
        '[assets]\nunknown_key = ["stylesheets/custom.css"]\n',
        '[assets]\nextra_css = ["https://example.invalid/style.css"]\n',
        '[assets]\nextra_css = ["../outside.css"]\n',
        '[assets]\nextra_css = ["scripts/custom.js"]\n',
    ],
)
def test_assets_rejects_unsupported_keys_and_paths(tmp_path: Path, assets_block: str) -> None:
    """[assets] only accepts local relative .css paths under extra_css."""
    path = tmp_path / "docs.toml"
    path.write_text(MINIMAL_MANIFEST + "\n" + assets_block, encoding="utf-8")
    with pytest.raises(ManifestError):
        load_manifest(path)


def test_public_source_clone_does_not_inject_authorization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Staging clones the public source even if a legacy token is set."""
    repo = Path(build_docs.__file__).resolve().parents[1]
    for directory in ("assets", "shared"):
        (tmp_path / directory).symlink_to(repo / directory, target_is_directory=True)
    monkeypatch.setattr(build_docs, "__file__", str(tmp_path / "scripts/build_docs.py"))
    monkeypatch.setenv("DOCS_READ_TOKEN", "placeholder-token")
    monkeypatch.delenv("GIT_CONFIG_KEY_0", raising=False)

    def fake_git(command: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> None:
        assert command[:2] == ["git", "clone"]
        assert command[-2:] == [SOURCE["url"], str(cwd / "source")]
        if env is not None and env.get("GIT_CONFIG_KEY_0") == "http.extraHeader":
            pytest.fail(
                "public source clone must not inject an HTTP authorization header", pytrace=False
            )
        write_source(cwd, MINIMAL_MANIFEST, {"index.md": "# Home\n"})

    monkeypatch.setattr(build_docs, "run", fake_git)
    build_docs.build(
        Namespace(
            config=str(repo / "docs-source.json"),
            render_staged=False,
            source_root=None,
            stage_only=True,
        )
    )
    assert (tmp_path / "build-work/staged/docs/index.md").is_file()


def test_render_command_uses_python_safe_path_mode() -> None:
    """The Zensical invocation enables -P so the staged working directory is not on sys.path."""
    cmd = render_command()
    assert cmd[:4] == [sys.executable, "-P", "-m", "zensical"]


def test_render_env_keeps_only_allowlisted_variables() -> None:
    """Ambient tokens, OIDC variables and Python path overrides are excluded from rendering."""
    filtered = render_env(
        {
            "PATH": "/usr/bin:/bin",
            "HOME": "/tmp/home",
            "LANG": "C.UTF-8",
            "DOCS_READ_TOKEN": "placeholder-token",
            "ACTIONS_ID_TOKEN_REQUEST_URL": "https://example.invalid/oidc",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "placeholder-oidc",
            "PYTHONPATH": "/tmp/staged",
            "CLOUDFLARE_API_TOKEN": "placeholder-cf",
        }
    )
    assert filtered == {
        "PATH": "/usr/bin:/bin",
        "HOME": "/tmp/home",
        "LANG": "C.UTF-8",
    }


def test_render_site_requires_staged_config(tmp_path: Path) -> None:
    """Rendering an unstaged directory fails clearly with ManifestError."""
    with pytest.raises(ManifestError, match="staged configuration not found"):
        render_site(tmp_path)
