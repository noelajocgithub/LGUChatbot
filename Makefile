PY  := .venv/bin/python
PIP := uv pip install --python .venv/bin/python
WEB := npm --prefix web

.DEFAULT_GOAL := help
.PHONY: help venv install install-web install-reranker probe test test-unit \
        test-adapters test-pipeline test-web lint lint-web fmt fixtures \
        validate-corpus hash-password session-secret test-db migrate dev-api \
        dev-web check clean

help:  ## Show available targets
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) \
		| awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

# -- setup -------------------------------------------------------------------
venv:  ## Create the virtualenv (Python 3.12)
	uv venv --python 3.12 .venv

install: venv  ## Install API runtime and dev dependencies
	$(PIP) -e ".[dev]"

install-web:  ## Install frontend dependencies
	$(WEB) install

install-reranker:  ## One-time ~2.2 GB download of the cross-encoder (§2.4)
	$(PIP) torch sentence-transformers
	$(PY) -c "from sentence_transformers import CrossEncoder; \
		CrossEncoder('BAAI/bge-reranker-v2-m3', max_length=512); print('reranker cached')"

# -- database ----------------------------------------------------------------
test-db:  ## Create the disposable test database (never touches lgu_kb)
	./scripts/test_db.sh

migrate:  ## Run Alembic migrations against the development database
	cd api && ../$(PY) -m alembic upgrade head

# -- run ---------------------------------------------------------------------
dev-api:  ## Start the API on :8000
	$(PY) -m uvicorn app.main:app --app-dir api --reload --port 8000

dev-web:  ## Start Vite on :5173 (proxies /api to :8000)
	$(WEB) run dev

probe:  ## Environment probe (§6.1)
	$(PY) api/scripts/probe_env.py

# -- tests -------------------------------------------------------------------
test-unit:  ## L1 — pure logic, no I/O
	$(PY) -m pytest tests/unit -q

test-adapters:  ## L2 — requires the test Postgres database
	$(PY) -m pytest tests/adapters -q

test-pipeline:  ## L3 — full service flow against fakes
	$(PY) -m pytest tests/pipeline -q

test:  ## All automated Python tiers
	$(PY) -m pytest -q

test-web:  ## Frontend tests (Vitest + RTL + MSW)
	$(WEB) run test

# -- quality -----------------------------------------------------------------
lint:  ## Ruff check + format check
	$(PY) -m ruff check api tests
	$(PY) -m ruff format --check api tests

lint-web:  ## TypeScript type check
	$(WEB) run lint

fmt:  ## Apply Ruff formatting
	$(PY) -m ruff format api tests
	$(PY) -m ruff check --fix api tests

# -- utilities ---------------------------------------------------------------
fixtures:  ## Regenerate the synthetic CSV/XLSX fixtures (deterministic)
	$(PY) api/scripts/make_fixtures.py

validate-corpus:  ## Validate the VLM corpus and report override staleness
	$(PY) api/scripts/validate_corpus.py

hash-password:  ## Generate ADMIN_PASSWORD_HASH and write it into .env
	$(PY) api/scripts/hash_password.py --write-env

session-secret:  ## Print a fresh SESSION_SECRET value
	@$(PY) -c "import secrets; print(secrets.token_urlsafe(48))"

check: lint lint-web test test-web  ## Everything: lint + all tests, both sides

clean:  ## Remove caches and build output
	find . -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
	rm -rf .pytest_cache .ruff_cache web/dist
