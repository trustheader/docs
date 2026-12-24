# TrustHeader documentation site

Build and deployment for <https://docs.trustheader.app>, the documentation of
[TrustHeader](https://github.com/trustheader/trustheader), a self-hosted email-security reporting
and posture platform.

This repository owns the **presentation**: the theme, the strict build, the validation tests, the
Cloudflare Worker configuration and the deployment workflow. It carries no product documentation.

The **content** lives in [`trustheader/trustheader`](https://github.com/trustheader/trustheader),
under `docs/`, alongside a `docs.toml` manifest that declares the site's identity, its navigation
and its exclusions. To correct a page, open a pull request there.

TrustHeader is in active development. The site may ask you to sign in until it opens to everyone.

## How it fits together

```
trustheader/trustheader        trustheader/docs
├── docs/**.md   ── content ──▶ scripts/build_docs.py
└── docs.toml    ── manifest ─▶ shared/base.toml + assets/brand.css
                                └─▶ site/  ──▶ Cloudflare Worker (static assets)
                                                └─▶ docs.trustheader.app
```

`docs.toml` may set identity, navigation, exclusions and allowlisted presentational overrides. It
**cannot** relax `strict`, the validation block, or the docs and site directories, nor supply
extensions, plugins or scripts. Any non-allowlisted `[overrides]` key raises `ManifestError` before
the generated configuration is written, so a content change can never turn a gate off.
`tests/test_build_docs.py` pins that.

## Build it locally

You need [uv](https://docs.astral.sh/uv/) and [`just`](https://just.systems/). uv fetches
Python 3.15 and the locked dependencies.

```bash
just setup
just check

# Build the real pages from a checkout of the main repository:
uv run --locked python scripts/build_docs.py --source-root ../trustheader
```

`just check` checks formatting, lints, type-checks, runs the tests and runs the strict build against
a small synthetic source. `just fmt` applies formatting.

Without `--source-root` the script clones the main repository. While that repository is private, the
clone needs a token in `DOCS_READ_TOKEN`.

The build is strict. A navigation entry pointing at a file that does not exist or is excluded, a
broken internal link, or a dangling heading anchor fails the build. Output lands in `site/`, which is
ignored by git and always rebuilt.

## Deployment

`.github/workflows/deploy.yml` runs on push to `main`, on a `docs-update` repository dispatch from
the main repository, daily at 06:00 UTC, and by hand. It deploys from `main` only.

Separate jobs stage the source content, render the site without OIDC or repository tokens, and
deploy it. The scheduled run skips the deploy when the rendered files, the Worker configuration and
the Wrangler toolchain match a verified publication that Cloudflare is still serving. Missing
evidence or an API failure runs the full deployment.

Only the staging and deploy jobs mint credentials from the maintainer's credential broker, against
each job's GitHub OIDC token. The repository stores no access token. Pull requests and the
rendering job get no secret and no OIDC token.

## Layout

| Path | Owns |
|---|---|
| `scripts/build_docs.py` | Manifest validation, staging, generated configuration, the build |
| `scripts/publication.py` | The check that lets a scheduled run skip an unchanged deploy |
| `shared/base.toml` | Theme, strict mode, validation gates, Markdown extensions |
| `shared/overrides/main.html` | The pills under each page title, from `kind`, `reader`, `design_status` and `tags` front matter |
| `assets/brand.css` | Brand palette and the status badges the content uses |
| `docs-source.json` | Which repository the content comes from |
| `wrangler.jsonc` | The static-assets Worker, its custom domain and its telemetry |
| `tests/` | The build and publication contracts |

## Contributing, security and licence

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

Licensed under the [GNU Affero General Public License, version 3](LICENSE). The Space Grotesk font
files under `assets/fonts/` keep their own licence, the SIL Open Font License.
