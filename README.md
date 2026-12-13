# dmarc-reporties-docs

Build and deployment for the private TrustHeader documentation site at
<https://docs.trustheader.app>.

This repository owns the **presentation**: the theme, the strict build, the validation tests, the
Cloudflare Worker configuration and the deployment workflow. It carries no product documentation.

The **content** lives in [`m7kni/dmarc-reporties`](https://github.com/m7kni/dmarc-reporties), under
`docs/`, alongside a `docs.toml` manifest that declares the site's identity, its navigation and its
exclusions. The source repository never learns how the site is built; this repository never authors
what the product does.

## The seam

```
m7kni/dmarc-reporties          m7kni/dmarc-reporties-docs
├── docs/**.md   ── content ──▶ scripts/build_docs.py
└── docs.toml    ── manifest ─▶ shared/base.toml + assets/brand.css
                                └─▶ site/  ──▶ Cloudflare Worker (static assets)
                                                └─▶ docs.trustheader.app (Cloudflare Access)
```

`docs.toml` may set identity, navigation, exclusions and presentational overrides. It **cannot**
relax `strict`, the validation block, or the docs and site directories — those are stripped from any
override before the generated configuration is written, so a content change can never turn a gate
off. `tests/test_build_docs.py` pins that.

## Build it locally

```bash
uv sync --locked
just check

# Against a local checkout of the source repository:
uv run --locked python scripts/build_docs.py --source-root ../dmarc-reporties

# Or clone the source repository (needs DOCS_READ_TOKEN):
uv run --locked python scripts/build_docs.py
```

uv uses Python 3.15 and the checked-in lockfile. `just check` checks formatting, lints,
type-checks and runs the tests. `just fmt` applies formatting. `just cloud-fixture` runs the
strict build against a synthetic local source without a source token.

The build is strict. A navigation entry pointing at a file that does not exist, a navigation entry
pointing at a file the manifest also excluded, a broken internal link, or a dangling heading anchor
all fail the build rather than shipping a sidebar that goes nowhere.

Output lands in `site/`, which is gitignored — the deployed artifact is always rebuilt, never
committed.

## Deployment

`.github/workflows/deploy.yml`, on push to `main`, on a `docs-update` repository dispatch, daily at
06:00 UTC, and on manual dispatch. It runs on the self-hosted `runner-x64-medium` runner pool,
minting both credentials per run from the OpenBao broker.

The scheduled run builds and validates the site, then skips the Wrangler deploy when the complete
rendered asset tree, Worker configuration and Wrangler toolchain match a verified publication.
Cloudflare must still be serving that exact Worker version at 100%, with matching Worker settings,
the configured custom domain and alternate URLs disabled. Missing evidence or an API failure runs
the full deployment. Main pushes, manual runs and documentation dispatches always deploy after
passing validation.

**There is no durable credential in this repository.** No personal access token, no repository
secret. Both credentials are minted per run against the job's GitHub OIDC token:

| Step | Mechanism | Scope |
|---|---|---|
| Clone the source repository | GitHub App installation token from the OpenBao broker | `contents: read` on `m7kni/dmarc-reporties` alone, valid minutes |
| Deploy the Worker | KV read from OpenBao | one path; the token it returns is scoped to one account and one zone |

Both credentials are bound to this repository and to the main branch.

The deploy token carries only the permissions this Worker needs.

Deployment depends on the credential broker being available. That is the accepted
trade for having no durable secret anywhere. The daily scheduled run is the backstop.

## Access

See [`ACCESS.md`](ACCESS.md).

## Rebuilding when the content changes

The source repository dispatches `docs-update` to this repository via
`.github/workflows/trigger-docs-sync.yml` whenever `docs/**` or `docs.toml` changes on `main`, and
the daily scheduled build acts as a backstop. To publish manually at any time:

```bash
gh workflow run deploy.yml --repo m7kni/dmarc-reporties-docs
```

## Layout

| Path | Owns |
|---|---|
| `scripts/build_docs.py` | Manifest validation, staging, generated configuration, the build |
| `shared/base.toml` | Theme, strict mode, validation gates, Markdown extensions |
| `assets/brand.css` | Brand palette and the status badges the content uses |
| `docs-source.json` | Which repository the content comes from |
| `wrangler.jsonc` | The static-assets Worker, its custom domain and its telemetry |
| `tests/test_build_docs.py` | The build contract |
