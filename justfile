default:
    @just --list

setup:
    uv sync --locked

check: fmt-check lint typecheck test cloud-fixture

fmt:
    just --fmt
    uv run --locked ruff format

fmt-check:
    just --fmt --check
    uv run --locked ruff format --check

lint:
    uv run --locked ruff check

typecheck:
    uv run --locked ty check

test:
    uv run --locked python -m pytest -q

cloud-bootstrap:
    uv sync --locked
    if ! fnm exec --using=26 -- node --version >/dev/null 2>&1; then fnm install 26; fi
    npm_config_audit=false npm_config_fund=false just cloud-node npm ci
    just cloud-node ./node_modules/.bin/wrangler --version

[positional-arguments]
cloud-node command *args:
    WRANGLER_SEND_METRICS=false fnm exec --using=26 -- "$@"

[script('bash')]
cloud-fixture:
    set -euo pipefail
    src="$(mktemp -d)"
    trap 'rm -rf -- "$src"' EXIT
    mkdir -p "$src/docs/guide" "$src/docs/history" "$src/docs/superpowers"
    printf '[site]\nname = "Fixture documentation"\ndescription = "CI fixture."\n\n[[site.nav]]\nHome = "index.md"\n\n[[site.nav]]\nUsage = "guide/usage.md"\n' > "$src/docs.toml"
    printf '# Fixture\n\nA page so the strict build has something to render: [Usage](guide/usage.md#usage).\n' > "$src/docs/index.md"
    printf '# Usage\n\nTarget heading for strict anchor validation.\n' > "$src/docs/guide/usage.md"
    printf '# History\n\nMust be excluded.\n' > "$src/docs/history/draft.md"
    printf '# Plan\n\nMust be excluded.\n' > "$src/docs/superpowers/plan.md"
    uv run --locked python scripts/build_docs.py --source-root "$src"
    test -s site/index.html
    test -f site/guide/usage/index.html
    test ! -e site/history
    test ! -e site/superpowers

cloud-check: check
    just cloud-node ./node_modules/.bin/wrangler deploy --dry-run
