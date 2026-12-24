.PHONY: e2e screens e5 e6 setup check check-fast lint typecheck imports test test-fast web-check data etl run run-api run-web bench experiments openapi api-types

TIER ?= S
WEB_DIR := web

# Temporary files and tool caches stay inside the repository (CLAUDE.md, file system rule).
TMP_ROOT := $(CURDIR)/.claude-tmp
$(shell mkdir -p "$(TMP_ROOT)")
export TEMP := $(TMP_ROOT)
export TMP := $(TMP_ROOT)
export TMPDIR := $(TMP_ROOT)
export UV_CACHE_DIR ?= $(TMP_ROOT)/uv-cache
export PRE_COMMIT_HOME ?= $(TMP_ROOT)/pre-commit
export pnpm_config_cache_dir ?= $(TMP_ROOT)/pnpm-cache
export pnpm_config_state_dir ?= $(TMP_ROOT)/pnpm-state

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

# Browser tests on all pages (axe included); running servers are reused, missing ones are started.
e2e:
	pnpm --dir $(WEB_DIR) test:e2e

# The same, and refresh docs/screens/ from the published database.
screens:
	SCREENS=1 pnpm --dir $(WEB_DIR) test:e2e smoke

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

# Latency of every API endpoint on the published database (real HTTP, writes experiments/results/).
# E6 on a real booking file; needs the file, which is not part of the repository.
HOTEL_CSV ?= .claude-tmp/external/hotel_bookings.csv
e6:
	uv run kpitree-etl flat --profile hotel_bookings --source $(HOTEL_CSV)
	uv run python experiments/e6_hotel_bookings.py

bench:
	uv run python experiments/api_latency.py

# E5: generate, ETL, verify and API of one tier in data/bench (idle machine; tier L takes long).
REPEATS ?= 1
e5:
	uv run python experiments/e5_scale.py run --tier $(TIER) --seed $(SEED) --repeats $(REPEATS)

experiments:  ## E1 to E4 and the What-If check on the published tier (E5: make e5, E6: make e6)
	uv run python experiments/e3_methods.py
	uv run python experiments/e1_events.py --tier $(TIER) --seed $(SEED)
	uv run python experiments/e2_pit_audit.py
	uv run python experiments/e4_backtest.py
	uv run python experiments/whatif_check.py

# API on :8000 and web on :5173 (Ctrl+C stops both).
run:
	$(MAKE) -j2 run-api run-web

run-api:
	uv run kpitree-api

run-web:
	pnpm --dir $(WEB_DIR) dev

# Write docs/openapi.json from the application (the drift test compares against it).
openapi:
	uv run python -m kpitree.api.openapi

# Regenerate web/src/api/generated/ from docs/openapi.json (never edit by hand).
api-types:
	pnpm --dir $(WEB_DIR) exec openapi-typescript ../docs/openapi.json -o src/api/generated/schema.d.ts
