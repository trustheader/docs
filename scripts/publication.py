"""Compare a complete render with a verified Cloudflare Workers deployment."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib import error as urlerror
from urllib import request

CONFIG = Path("wrangler.jsonc")
ID = re.compile(r"[a-f0-9]{32}")
UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
WORKER = re.compile(r"[a-z0-9][a-z0-9-]*")
SHA256 = re.compile(r"[a-f0-9]{64}")
SEMVER = re.compile(r"4\.\d+\.\d+")
MESSAGE_PREFIX = "docs-publication-v1-"
READ_ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError)


def digest(value):
    encoded = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def fingerprint(site, config, wrangler_version, node_version):
    """Hash each path and its bytes, along with the exact publication config and toolchain."""
    if site.is_symlink() or not site.is_dir() or config.is_symlink():
        raise ValueError("Expected an ordinary asset directory and Worker configuration")
    files = []
    for path in sorted(site.rglob("*")):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError("Expected ordinary paths in the generated site")
        if path.is_file():
            with path.open("rb") as stream:
                files.append(
                    (
                        path.relative_to(site).as_posix(),
                        hashlib.file_digest(stream, "sha256").hexdigest(),
                    )
                )
    if not files:
        raise ValueError("Generated site is empty")
    return digest(
        [1, files, hashlib.sha256(config.read_bytes()).hexdigest(), wrangler_version, node_version]
    )


class SameOriginRequests(request.HTTPRedirectHandler):
    """Refuse redirects so an API credential can only go to the chosen host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class PublicationDiagnosticError(ValueError):
    """Sanitised stage and HTTP status for publication verification warnings."""

    def __init__(self, message, *, stage, http_status=None):
        super().__init__(message)
        self.stage = stage
        self.http_status = http_status


def cloudflare_stage(path):
    base = path.partition("?")[0]
    if base.endswith("/deployments"):
        return "cloudflare-deployments"
    if base.endswith("/script-settings"):
        return "cloudflare-script-settings"
    if base.endswith("/settings"):
        return "cloudflare-settings"
    if base.endswith("/subdomain"):
        return "cloudflare-subdomain"
    if base.endswith("/workers/domains"):
        return "cloudflare-domains"
    if base.endswith("/workers/routes"):
        return "cloudflare-routes"
    return "cloudflare-api"


def read_cloudflare(path):
    stage = cloudflare_stage(path)
    query = request.Request(
        f"https://api.cloudflare.com/client/v4/{path}",
        headers={"Authorization": "Bearer " + os.environ["CLOUDFLARE_API_TOKEN"]},
    )
    try:
        with request.build_opener(SameOriginRequests()).open(query, timeout=4) as response:
            envelope = json.load(response)
    except urlerror.HTTPError as err:
        raise PublicationDiagnosticError(
            f"Cloudflare API returned HTTP {err.code}",
            stage=stage,
            http_status=err.code,
        ) from None
    except OSError:
        raise PublicationDiagnosticError(
            "Cloudflare API request failed",
            stage=stage,
        ) from None
    errors = envelope.get("errors")
    # Cloudflare returns null errors for a successful custom-domain list.
    empty_domain_errors = (
        path.partition("?")[0].endswith("/workers/domains")
        and "errors" in envelope
        and errors is None
        and isinstance(envelope.get("result"), list)
    )
    if envelope.get("success") is not True or (errors != [] and not empty_domain_errors):
        raise PublicationDiagnosticError(
            "Cloudflare did not return a successful result",
            stage=f"{stage}-envelope",
        )
    return envelope["result"]


def active_deployment(read, prefix, fingerprint):
    # Cloudflare documents the first deployment as the one serving traffic.
    latest = read(f"{prefix}/deployments")["deployments"][0]
    deployment = latest["id"]
    versions = latest["versions"]
    if (
        not UUID.fullmatch(deployment)
        or len(versions) != 1
        or versions[0]["percentage"] != 100
        or not UUID.fullmatch(versions[0]["version_id"])
        or latest["annotations"]["workers/message"] != MESSAGE_PREFIX + fingerprint
    ):
        raise ValueError("No single deployment of this fingerprint serves traffic")
    return deployment, versions[0]["version_id"]


def includes(actual, desired):
    """Check configured settings while allowing provider-added defaults."""
    if isinstance(desired, dict):
        return isinstance(actual, dict) and all(
            key in actual and includes(actual[key], value) for key, value in desired.items()
        )
    return actual == desired


def snapshot(read, account, worker, fingerprint, config):
    """Read the active version and the Worker settings that can change outside that version."""
    if (
        not ID.fullmatch(account)
        or not WORKER.fullmatch(worker)
        or not SHA256.fullmatch(fingerprint)
    ):
        raise ValueError("Invalid publication coordinates")
    prefix = f"accounts/{account}/workers/scripts/{worker}"
    active = active_deployment(read, prefix, fingerprint)
    paths = [f"{prefix}/{name}" for name in ("settings", "script-settings", "subdomain")]
    paths.append(f"accounts/{account}/workers/domains?service={worker}")
    with ThreadPoolExecutor(max_workers=len(paths)) as pool:
        settings, script_settings, subdomain, domains = pool.map(read, paths)
    if (
        not settings
        or not script_settings
        or subdomain != {"enabled": False, "previews_enabled": False}
    ):
        raise ValueError("Worker settings are incomplete or alternate URLs are enabled")
    if not includes(settings, {"compatibility_date": config["compatibility_date"]}) or not includes(
        script_settings, {"observability": config["observability"]}
    ):
        raise ValueError("Worker settings differ from the checked configuration")
    if not isinstance(domains, list) or len(domains) != 1 or domains[0]["service"] != worker:
        raise ValueError("Worker does not have a single custom domain")
    domain = domains[0]
    if domain["hostname"] != config["routes"][0]["pattern"]:
        raise ValueError("Worker custom domain differs from the configuration")
    zone = domain["zone_id"]
    if not ID.fullmatch(zone):
        raise ValueError("Missing custom-domain zone")
    routes = read(f"zones/{zone}/workers/routes")
    if not isinstance(routes, list) or any(route.get("script") == worker for route in routes):
        raise ValueError("Unexpected Worker routes")
    if active != active_deployment(read, prefix, fingerprint):
        raise ValueError("Deployment changed during the read-back")
    return {
        "schema": 1,
        "fingerprint": fingerprint,
        "deployment_id": active[0],
        "version_id": active[1],
        "settings_digest": digest([settings, script_settings, subdomain, domains]),
    }


def matches(receipt, read, account, worker, fingerprint, config):
    try:
        if receipt.is_symlink():
            return False
        expected = json.loads(receipt.read_text())
        if expected["fingerprint"] != fingerprint:
            return False
        return expected == snapshot(read, account, worker, fingerprint, config)
    except READ_ERRORS:
        return False


def output_record(path, kind):
    records = [json.loads(line) for line in path.read_text().splitlines()]
    return next(record for record in records if record["type"] == kind and record["version"] == 1)


def target():
    # This repository's JSONC uses whole-line comments. Other forms are safe misses.
    lines = (line for line in CONFIG.read_text().splitlines() if not line.lstrip().startswith("//"))
    config = json.loads("\n".join(lines))
    routes = config["routes"]
    if (
        config.keys()
        - {
            "$schema",
            "name",
            "compatibility_date",
            "workers_dev",
            "preview_urls",
            "routes",
            "assets",
            "observability",
        }
        or config.get("workers_dev") is not False
        or config.get("preview_urls") is not False
        or config["assets"]["directory"] != "./site"
        or len(routes) != 1
        or routes[0].get("custom_domain") is not True
    ):
        raise ValueError("Unsupported Worker publication configuration")
    return config


def emit(name, value):
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"{name}={value}", file=output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["fingerprint", "check", "record"])
    args = parser.parse_args()
    stage = args.mode
    try:
        if args.mode == "fingerprint":
            stage = "wrangler-session"
            session = output_record(
                Path(os.environ["WRANGLER_OUTPUT_FILE_PATH"]), "wrangler-session"
            )
            version = session["wrangler_version"]
            if not SEMVER.fullmatch(version):
                raise ValueError("Unexpected Wrangler release")
            stage = "fingerprint"
            value = fingerprint(Path("site"), CONFIG, version, os.environ["NODE_VERSION"])
            emit("wrangler", version)
            emit("fingerprint", value)
            return

        stage = "environment"
        account = os.environ["CLOUDFLARE_ACCOUNT_ID"]
        value = os.environ["FINGERPRINT"]
        receipt = Path(os.environ["PUBLICATION_RECEIPT"])
        stage = "target-config"
        config = target()
        worker = config["name"]
        if args.mode == "check":
            stage = "receipt-match"
            if matches(receipt, read_cloudflare, account, worker, value, config):
                print(
                    "The exact asset tree and configuration are serving on the verified Worker deployment."
                )
                emit("skip", "true")
            else:
                print("No matching verified deployment. Continuing with publication.")
            return

        output_path = Path(os.environ["WRANGLER_OUTPUT_FILE_PATH"])
        stage = "wrangler-session"
        if (
            output_record(output_path, "wrangler-session")["wrangler_version"]
            != os.environ["WRANGLER_VERSION"]
        ):
            raise ValueError("The running Wrangler version differs from the validated version")
        stage = "wrangler-deploy-record"
        deployment = output_record(output_path, "deploy")
        if deployment["worker_name"] != worker:
            raise ValueError("Wrangler deployed an unexpected Worker")
        stage = "provider-snapshot"
        state = snapshot(read_cloudflare, account, worker, value, config)
        stage = "version-verification"
        if state["version_id"] != deployment["version_id"]:
            raise ValueError("The version just published is no longer active")
        stage = "write-receipt"
        with NamedTemporaryFile(mode="w", dir=receipt.parent, delete_on_close=False) as output:
            print(json.dumps(state), file=output)
            output.close()
            Path(output.name).replace(receipt)
        emit("recorded", "true")
    except (*READ_ERRORS, StopIteration) as err:
        failed_stage = err.stage if isinstance(err, PublicationDiagnosticError) else stage
        http_status = err.http_status if isinstance(err, PublicationDiagnosticError) else None
        status_note = f", http_status={http_status}" if http_status is not None else ""
        print(
            f"::warning::Unable to prove publication state during {args.mode}"
            f" (stage={failed_stage}{status_note})."
            " A full deploy is required for the next applicable run."
        )


if __name__ == "__main__":
    main()
