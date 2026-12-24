# TrustHeader documentation site

Presentation and deployment for <https://docs.trustheader.app>. `README.md` has the build and the
layout. The product is [`trustheader/trustheader`](https://github.com/trustheader/trustheader).

This repository is public. Keep credentials, account and zone identifiers, private host names and
personal data out of code, commits, issues and pull requests.

## Product documentation does not live here

Content belongs in `trustheader/trustheader` under `docs/`, declared in that repository's
`docs.toml`. A change that adds a Markdown page describing what the product does is in the wrong
repository. This repository owns the build script, the theme base, the brand stylesheet, the Worker
configuration, the deployment workflow, and the tests that pin the build contract.

## Do not weaken the gates

`shared/base.toml` sets `strict = true` and the link and anchor validation block, and a manifest
override cannot relax them: `validate_overrides()` in `scripts/build_docs.py` (invoked from both
`load_manifest()` and `site_config()`) restricts `[overrides]` to an explicit allowlist of
presentational keys and raises `ManifestError` for any other key, including `strict`, `validation`,
`docs_dir` and `site_dir`, and `tests/test_build_docs.py` pins that behaviour. Removing that
allowlist would let a content change turn link checking off or alter the renderer configuration.

`MANDATORY_EXCLUDES` in `scripts/build_docs.py` removes working state that must never publish,
regardless of what a manifest says. It is applied before the manifest's own exclusions.

## Do not rename the Worker

The Worker name and its custom domain in `wrangler.jsonc` are live. Deploying under another name
moves the domain to a new Worker. `workers_dev` and `preview_urls` stay off, so the custom domain is
the only address of the site and any access rule on it covers everything.

## Credentials

The deployment workflow mints its credentials for each run against the job's OIDC token. Never add a
stored access token. Pull request jobs get no secret and no `id-token` permission. Only jobs guarded
to `main` may have either. Never print, log or commit a secret value.

The source read token exists because the product repository is private for now. Once that repository
is public the clone needs no token, and the minting step can go.

## Task interface

```bash
just setup
just check
uv run --locked python scripts/build_docs.py --source-root ../trustheader
npx --yes wrangler@4 deploy --dry-run
```

Run `just` with stdin from `/dev/null`. `just check` runs formatting, lint, type checks, the
build-contract tests and a strict build of a synthetic source. The build is the link checker: if it
passes, navigation, internal links and heading anchors all resolve.

Land changes by pull request. The required check is `ci-success`, and a skipped job is not a pass.
Use Conventional Commit titles.
