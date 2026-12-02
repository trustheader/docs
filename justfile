check: fmt-check lint typecheck test

fmt:
    uv run --locked ruff format

fmt-check:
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
    npm_config_audit=false npm_config_fund=false just cloud-node npx --yes wrangler@4 --version

[positional-arguments]
cloud-node command *args:
    WRANGLER_SEND_METRICS=false fnm exec --using=26 -- "$@"

[script('bash')]
cloud-fixture:
    set -euo pipefail
    src="$(mktemp -d)"
    trap 'rm -rf -- "$src"' EXIT
    mkdir -p "$src/docs"
    printf '[site]\nname = "Fixture documentation"\ndescription = "CI fixture."\n\n[[site.nav]]\nHome = "index.md"\n' > "$src/docs.toml"
    printf '# Fixture\n\nA page so the strict build has something to render.\n' > "$src/docs/index.md"
    uv run --locked python scripts/build_docs.py --source-root "$src"
    test -s site/index.html

cloud-check: check cloud-fixture
    just cloud-node npx --yes wrangler@4 deploy --dry-run
