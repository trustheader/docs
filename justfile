cloud-bootstrap:
    uv python install --no-bin 3.15
    uv venv --allow-existing --managed-python --python 3.15 .venv
    uv pip install --python .venv/bin/python -r pyproject.toml --group dev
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
    .venv/bin/python scripts/build_docs.py --source-root "$src"
    test -s site/index.html

cloud-check:
    .venv/bin/python -m pytest -q
    just cloud-fixture
    just cloud-node npx --yes wrangler@4 deploy --dry-run
