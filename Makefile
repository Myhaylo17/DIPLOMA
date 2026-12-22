.PHONY: setup check check-fast lint typecheck imports test test-fast web-check data etl run bench experiments

TIER ?= S
WEB_DIR := web

setup:
	uv sync --all-groups
	@if [ -f $(WEB_DIR)/package.json ]; then pnpm --dir $(WEB_DIR) install --frozen-lockfile; fi
	@if [ -d .git ]; then uv run pre-commit install; fi

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run actionlint

typecheck:
	uv run mypy

imports:
	uv run lint-imports

test-fast:
	uv run pytest -m "not slow" -x -q

test:
	uv run pytest -q

web-check:
	@if [ -f $(WEB_DIR)/package.json ]; then \
	  pnpm --dir $(WEB_DIR) typecheck && pnpm --dir $(WEB_DIR) lint \
	  && pnpm --dir $(WEB_DIR) format:check && pnpm --dir $(WEB_DIR) test; \
	else echo "web/ not scaffolded yet, skipping"; fi

check-fast: lint typecheck imports test-fast

check: lint typecheck imports test web-check

# Phase 1+ targets: fail loudly until implemented, never pretend.
SEED ?= 42

data:
	uv run kpitree-gen generate --tier $(TIER) --seed $(SEED) --force --verify

# Rebuild bronze/silver/gold for the run of TIER and SEED, replaying the extract in STEP-sized
# batches (month, quarter, year; empty = one batch), publish data/gold/analytic.duckdb and
# verify against the ground truth.
STEP ?= quarter

etl:
	uv run kpitree-etl run --tier $(TIER) --seed $(SEED) --mode full $(if $(STEP),--step $(STEP),) --verify

bench:
	@echo "make bench: not implemented (Phase 2+)"; exit 1

experiments:  ## E3 (methods, synthetic scenarios), preliminary E1 and the What-If check on the published tier
	uv run python experiments/e3_methods.py
	uv run python experiments/e1_events.py --tier $(TIER) --seed $(SEED)
	uv run python experiments/whatif_check.py

run:
	@echo "make run: not implemented (Phase 5/6)"; exit 1
