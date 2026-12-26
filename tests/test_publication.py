"""Scheduled publication requires matching artifacts and live Worker state."""

import json
import os
import re
import subprocess
import sys
from email.message import Message
from io import BytesIO, StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import publication
from scripts.publication import fingerprint, matches, snapshot


def test_wrangler_uses_a_single_locked_version():
    root = Path(__file__).resolve().parents[1]
    for name in (".github/workflows/ci.yml", ".github/workflows/deploy.yml", "justfile"):
        assert "wrangler@" not in (root / name).read_text(), (
            f"{name} must use the locally installed Wrangler"
        )

    manifest = json.loads((root / "package.json").read_text())
    packages = json.loads((root / "package-lock.json").read_text())["packages"]
    version = manifest["devDependencies"]["wrangler"]
    assert publication.SEMVER.fullmatch(version)
    assert packages[""]["devDependencies"]["wrangler"] == version
    assert packages["node_modules/wrangler"]["version"] == version


def _workflow_job_steps(workflow: str, job_name: str) -> list[dict[str, object]]:
    """Extract parsed steps (uses, with, run) for a named job in a GitHub Actions workflow."""
    lines = workflow.splitlines()
    in_jobs = False
    in_job = False
    in_steps = False
    steps: list[dict[str, object]] = []
    current: dict[str, object] | None = None
    in_with = False
    in_run_block = False

    def strip_comment(value: str) -> str:
        return re.sub(r"\s+#.*$", "", value).strip()

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            in_jobs = stripped == "jobs:"
            in_job = False
            in_steps = False
            continue
        if not in_jobs:
            continue
        if indent == 2 and stripped.endswith(":"):
            in_job = stripped[:-1] == job_name
            in_steps = False
            current = None
            in_with = False
            in_run_block = False
            continue
        if not in_job:
            continue
        if indent == 4:
            in_steps = stripped == "steps:"
            current = None
            in_with = False
            in_run_block = False
            continue
        if not in_steps:
            continue
        if indent == 6 and stripped.startswith("- "):
            current = {"uses": "", "with": {}, "run": ""}
            steps.append(current)
            in_with = False
            in_run_block = False
            entry = stripped[2:].strip()
            key, _, val = entry.partition(":")
            if key == "uses":
                current["uses"] = strip_comment(val)
            elif key == "run":
                val = val.strip()
                if val in ("|", ">", "|-", ">-"):
                    in_run_block = True
                else:
                    current["run"] = val
            continue
        if current is None:
            continue
        if in_run_block:
            if indent >= 10:
                existing = str(current["run"])
                current["run"] = f"{existing}\n{stripped}" if existing else stripped
                continue
            in_run_block = False
        if indent == 8:
            in_with = False
            key, _, val = stripped.partition(":")
            if key == "uses":
                current["uses"] = strip_comment(val)
            elif key == "with":
                in_with = True
            elif key == "run":
                val = val.strip()
                if val in ("|", ">", "|-", ">-"):
                    in_run_block = True
                else:
                    current["run"] = val
        elif in_with and indent == 10:
            key, _, val = stripped.partition(":")
            with_map = current["with"]
            assert isinstance(with_map, dict)
            with_map[key.strip()] = strip_comment(val).strip("'\"")
    return steps


def test_deploy_job_runs_publication_script_with_setup_python():
    """The deploy job runs stdlib-only scripts/publication.py via setup-python without uv."""
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github/workflows/deploy.yml").read_text(encoding="utf-8")
    deploy_steps = _workflow_job_steps(workflow, "deploy")
    assert deploy_steps, "deploy job must have steps"

    uses_values = [str(step["uses"]) for step in deploy_steps if step["uses"]]
    assert not any("setup-uv" in uses for uses in uses_values), (
        f"deploy job must not use setup-uv: {uses_values}"
    )

    setup_python_steps = [
        step for step in deploy_steps if str(step["uses"]).startswith("actions/setup-python@")
    ]
    assert len(setup_python_steps) == 1, (
        f"deploy job must configure actions/setup-python once: {uses_values}"
    )
    python_uses = str(setup_python_steps[0]["uses"])
    assert re.fullmatch(r"actions/setup-python@[0-9a-f]{40}", python_uses), (
        f"actions/setup-python must be SHA-pinned: {python_uses}"
    )
    python_with = setup_python_steps[0]["with"]
    assert isinstance(python_with, dict)
    assert python_with.get("python-version-file") == ".python-version"
    assert not python_with.get("cache"), (
        f"deploy job setup-python must not enable a package cache: {python_with}"
    )
    assert not python_with.get("cache-dependency-path"), (
        f"deploy job setup-python must not set cache-dependency-path: {python_with}"
    )

    runs = [str(step["run"]) for step in deploy_steps if step["run"]]
    for cmd in runs:
        assert not re.search(r"\buv\b", cmd), f"deploy job must not invoke uv: {cmd!r}"
    for mode in ("fingerprint", "check", "record"):
        assert any(f"python3 scripts/publication.py {mode}" in cmd for cmd in runs), (
            f"deploy job must run scripts/publication.py {mode} with python3"
        )

    assert any(uses.startswith("actions/cache/restore@") for uses in uses_values), (
        "deploy job must keep the publication receipt restore cache step"
    )
    assert any(uses.startswith("actions/cache/save@") for uses in uses_values), (
        "deploy job must keep the publication receipt save cache step"
    )

    for job_name in ("stage", "build"):
        job_steps = _workflow_job_steps(workflow, job_name)
        assert any("setup-uv" in str(step["uses"]) for step in job_steps), (
            f"{job_name} job must keep setup-uv"
        )
        assert any("uv sync --locked" in str(step["run"]) for step in job_steps), (
            f"{job_name} job must keep uv sync --locked"
        )


def test_publication_script_runs_with_plain_python_stdlib(tmp_path):
    """scripts/publication.py must execute cleanly with stdlib-only Python and no virtualenv."""
    root = Path(__file__).resolve().parents[1]
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("fixture docs", encoding="utf-8")
    config = tmp_path / "wrangler.jsonc"
    config.write_text('{"assets":{"directory":"./site"}}', encoding="utf-8")
    wrangler_output = tmp_path / "wrangler.jsonl"
    wrangler_output.write_text(
        json.dumps({"type": "wrangler-session", "version": 1, "wrangler_version": "4.100.0"}),
        encoding="utf-8",
    )
    github_output = tmp_path / "github-output"
    env = {key: value for key, value in os.environ.items() if key != "VIRTUAL_ENV"}
    env.update(
        {
            "WRANGLER_OUTPUT_FILE_PATH": str(wrangler_output),
            "NODE_VERSION": "v26.0.0",
            "GITHUB_OUTPUT": str(github_output),
        }
    )

    subprocess.run(
        [sys.executable, "-I", "-S", str(root / "scripts/publication.py"), "fingerprint"],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    expected = fingerprint(site, config, "4.100.0", "v26.0.0")
    assert (
        github_output.read_text(encoding="utf-8") == f"wrangler=4.100.0\nfingerprint={expected}\n"
    )


@pytest.fixture
def tree(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("original")
    config = tmp_path / "wrangler.jsonc"
    config.write_text('{"assets":{"directory":"./site"}}')
    return site, config


def test_fingerprint_includes_assets_paths_config_and_toolchain(tree):
    site, config = tree
    original = fingerprint(site, config, "4.100.0", "v26.0.0")
    assert fingerprint(site, config, "4.100.0", "v26.0.0") == original
    assert fingerprint(site, config, "4.101.0", "v26.0.0") != original
    assert fingerprint(site, config, "4.100.0", "v26.1.0") != original
    (site / "index.html").rename(site / "other.html")
    assert fingerprint(site, config, "4.100.0", "v26.0.0") != original
    (site / "other.html").rename(site / "index.html")
    (site / "_headers").write_text("/*\n  X-Test: enabled\n")
    assert fingerprint(site, config, "4.100.0", "v26.0.0") != original
    (site / "_headers").unlink()
    (site / "index.html").write_text("new content")
    assert fingerprint(site, config, "4.100.0", "v26.0.0") != original
    (site / "index.html").write_text("original")
    config.write_text('{"workers_dev":false}')
    assert fingerprint(site, config, "4.100.0", "v26.0.0") != original


def test_symlink_cannot_be_used_as_skip_proof(tree):
    site, config = tree
    (site / "link").symlink_to(config)
    with pytest.raises(ValueError):
        fingerprint(site, config, "4.100.0", "v26.0.0")


ACCOUNT = "a" * 32
VERSION = "ecff4ddc-3f2a-4aac-80c4-3b289d8b18b8"
DEPLOYMENT = "4450807f-740e-4ea6-bca2-1b323a66cb44"
WORKER = "fixture-docs"
DIGEST = "b" * 64
PREFIX = f"accounts/{ACCOUNT}/workers/scripts/{WORKER}"
DOMAINS = f"accounts/{ACCOUNT}/workers/domains?service={WORKER}"
SOURCE_PREFIX = f"zones/{'c' * 32}/workers/routes"
ROUTE = {"pattern": "docs.example.invalid"}
CONFIG = {
    "compatibility_date": "2026-01-01",
    "observability": {"enabled": True},
    "routes": [ROUTE],
}


@pytest.fixture
def api():
    return {
        PREFIX + "/deployments": {
            "deployments": [
                {
                    "id": DEPLOYMENT,
                    "annotations": {"workers/message": "docs-publication-v1-" + DIGEST},
                    "versions": [{"version_id": VERSION, "percentage": 100}],
                }
            ]
        },
        PREFIX + "/script-settings": {"observability": {"enabled": True}},
        PREFIX + "/settings": {"compatibility_date": "2026-01-01"},
        PREFIX + "/subdomain": {"enabled": False, "previews_enabled": False},
        DOMAINS: [{"service": WORKER, "hostname": "docs.example.invalid", "zone_id": "c" * 32}],
        SOURCE_PREFIX: [],
    }


def write_receipt(tmp_path, api):
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps(snapshot(api.__getitem__, ACCOUNT, WORKER, DIGEST, CONFIG)))
    return receipt


def cloudflare_envelopes(monkeypatch, lookup):
    def open_response(query, timeout):
        assert timeout == 4
        path = query.full_url.removeprefix("https://api.cloudflare.com/client/v4/")
        return StringIO(json.dumps(lookup(path)))

    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "fixture-token")
    monkeypatch.setattr(
        publication.request, "build_opener", lambda *_: SimpleNamespace(open=open_response)
    )


@pytest.mark.parametrize(
    "path, envelope",
    [
        (DOMAINS, {"success": False, "errors": None, "result": []}),
        (DOMAINS, {"success": True, "result": []}),
        (DOMAINS, {"success": True, "errors": [{"code": 1000}], "result": []}),
        (DOMAINS, {"success": True, "errors": None, "result": {}}),
        (PREFIX + "/settings", {"success": True, "errors": None, "result": {}}),
    ],
)
def test_uncertain_provider_envelopes_still_fail_closed(monkeypatch, path, envelope):
    cloudflare_envelopes(monkeypatch, lambda _: envelope)
    with pytest.raises(ValueError, match="successful result"):
        publication.read_cloudflare(path)


def test_same_snapshot_is_required_for_skip(tmp_path, api):
    receipt = write_receipt(tmp_path, api)
    assert matches(receipt, api.__getitem__, ACCOUNT, WORKER, DIGEST, CONFIG)
    assert not matches(receipt, api.__getitem__, ACCOUNT, WORKER, "d" * 64, CONFIG)


@pytest.mark.parametrize(
    "path, value",
    [
        ("/settings", {"compatibility_date": "2026-02-01"}),
        ("/script-settings", {"observability": {"enabled": False}}),
        ("/subdomain", {"enabled": False, "previews_enabled": True}),
        (DOMAINS, []),
        (
            SOURCE_PREFIX,
            [{"id": "new-route", "script": WORKER, "pattern": "other.example.invalid/*"}],
        ),
        ("/deployments", {"deployments": []}),
    ],
)
def test_drift_runs_full_deploy(tmp_path, api, path, value):
    receipt = write_receipt(tmp_path, api)
    api[PREFIX + path if path.startswith("/") else path] = value
    assert not matches(receipt, api.__getitem__, ACCOUNT, WORKER, DIGEST, CONFIG)


def test_missing_corrupt_and_api_unavailable_are_full_deploys(tmp_path, api):
    receipt = tmp_path / "missing.json"
    assert not matches(receipt, api.__getitem__, ACCOUNT, WORKER, DIGEST, CONFIG)
    receipt.write_text("{")
    assert not matches(receipt, api.__getitem__, ACCOUNT, WORKER, DIGEST, CONFIG)
    receipt = write_receipt(tmp_path, api)

    def unavailable(_):
        raise TimeoutError

    assert not matches(receipt, unavailable, ACCOUNT, WORKER, DIGEST, CONFIG)


def test_split_or_changed_deployment_is_not_proof(tmp_path, api):
    receipt = write_receipt(tmp_path, api)
    deployment = api[PREFIX + "/deployments"]["deployments"][0]
    deployment["versions"][0]["percentage"] = 99
    assert not matches(receipt, api.__getitem__, ACCOUNT, WORKER, DIGEST, CONFIG)
    deployment["versions"][0]["percentage"] = 100
    deployment["id"] = VERSION
    assert not matches(receipt, api.__getitem__, ACCOUNT, WORKER, DIGEST, CONFIG)


def test_deployment_change_during_snapshot_is_uncertain(tmp_path, api):
    receipt = write_receipt(tmp_path, api)
    requests = 0

    def race(path):
        nonlocal requests
        if path == PREFIX + "/deployments":
            requests += 1
            if requests == 2:
                return {"deployments": []}
        return api[path]

    assert not matches(receipt, race, ACCOUNT, WORKER, DIGEST, CONFIG)


def test_unsuccessful_settings_update_cannot_establish_a_receipt(api):
    api[PREFIX + "/script-settings"] = {"observability": {"enabled": False}}
    with pytest.raises(ValueError, match="differ from the checked configuration"):
        snapshot(api.__getitem__, ACCOUNT, WORKER, DIGEST, CONFIG)


def test_only_the_version_just_deployed_can_be_recorded(tmp_path, api, monkeypatch):
    config = {
        **CONFIG,
        "name": WORKER,
        "workers_dev": False,
        "preview_urls": False,
        "assets": {"directory": "./site"},
        "routes": [{**ROUTE, "custom_domain": True}],
    }
    (tmp_path / "wrangler.jsonc").write_text("// Fixture\n" + json.dumps(config))
    output = tmp_path / "step-output"
    receipt = tmp_path / "receipt.json"
    wrangler_output = tmp_path / "wrangler.jsonl"
    monkeypatch.chdir(tmp_path)
    cloudflare_envelopes(
        monkeypatch,
        lambda path: {
            "success": True,
            "errors": None if path == DOMAINS else [],
            "result": api[path],
        },
    )
    monkeypatch.setattr(sys, "argv", ["publication.py", "record"])
    for name, value in {
        "CLOUDFLARE_ACCOUNT_ID": ACCOUNT,
        "FINGERPRINT": DIGEST,
        "GITHUB_OUTPUT": str(output),
        "PUBLICATION_RECEIPT": str(receipt),
        "WRANGLER_OUTPUT_FILE_PATH": str(wrangler_output),
        "WRANGLER_VERSION": "4.100.0",
    }.items():
        monkeypatch.setenv(name, value)

    def wrangler_result(version):
        records = [
            {"type": "wrangler-session", "version": 1, "wrangler_version": "4.100.0"},
            {"type": "deploy", "version": 1, "worker_name": WORKER, "version_id": version},
        ]
        wrangler_output.write_text("\n".join(map(json.dumps, records)))

    wrangler_result(DEPLOYMENT)
    publication.main()
    assert not receipt.exists()
    wrangler_result(VERSION)
    publication.main()
    assert output.read_text() == "recorded=true\n"
    monkeypatch.setattr(sys, "argv", ["publication.py", "check"])
    publication.main()
    assert output.read_text() == "recorded=true\nskip=true\n"


def test_record_warning_reports_sanitised_stage_and_http_status(tmp_path, monkeypatch, capsys):
    config = {
        **CONFIG,
        "name": WORKER,
        "workers_dev": False,
        "preview_urls": False,
        "assets": {"directory": "./site"},
        "routes": [{**ROUTE, "custom_domain": True}],
    }
    (tmp_path / "wrangler.jsonc").write_text("// Fixture\n" + json.dumps(config))
    output = tmp_path / "step-output"
    receipt = tmp_path / "receipt.json"
    wrangler_output = tmp_path / "wrangler.jsonl"
    wrangler_output.write_text(
        "\n".join(
            [
                json.dumps(
                    {"type": "wrangler-session", "version": 1, "wrangler_version": "4.100.0"}
                ),
                json.dumps(
                    {
                        "type": "deploy",
                        "version": 1,
                        "worker_name": WORKER,
                        "version_id": VERSION,
                    }
                ),
            ]
        )
    )
    monkeypatch.chdir(tmp_path)
    secret_token = "super-secret-cf-token-value"
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", secret_token)
    for name, value in {
        "CLOUDFLARE_ACCOUNT_ID": ACCOUNT,
        "FINGERPRINT": DIGEST,
        "GITHUB_OUTPUT": str(output),
        "PUBLICATION_RECEIPT": str(receipt),
        "WRANGLER_OUTPUT_FILE_PATH": str(wrangler_output),
        "WRANGLER_VERSION": "4.100.0",
    }.items():
        monkeypatch.setenv(name, value)

    def fail_http(query, timeout):
        raise publication.urlerror.HTTPError(
            query.full_url, 403, "Forbidden", hdrs=Message(), fp=BytesIO(b"secret payload")
        )

    monkeypatch.setattr(
        publication.request, "build_opener", lambda *_: SimpleNamespace(open=fail_http)
    )
    monkeypatch.setattr(sys, "argv", ["publication.py", "record"])
    publication.main()
    captured = capsys.readouterr().out
    assert "stage=cloudflare-deployments" in captured
    assert "http_status=403" in captured
    assert ACCOUNT not in captured
    assert secret_token not in captured
    assert "secret payload" not in captured
    assert not receipt.exists()
