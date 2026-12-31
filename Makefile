.PHONY: check-auth load load-heavy e2e screens e5 e5-table e6 figures experiment-data experiments-all setup check check-fast lint typecheck imports test test-fast web-check data etl run run-api run-web bench experiments openapi api-types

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

# Worker processes of pytest: `auto` is one per physical core, `logical` one per hardware thread, 0
# runs in one process. A file stays in one process, so its module fixtures are built once.
PYTEST_WORKERS ?= auto
PYTEST_PARALLEL := -n $(PYTEST_WORKERS) --dist loadfile

test-fast:
	uv run pytest -m "not slow and not load" -x -q $(PYTEST_PARALLEL)

test:
	uv run pytest -q $(PYTEST_PARALLEL)

# Load and stress tests of the ingest on a server of their own (ADR-0027). Their files go to
# .claude-tmp/load and are removed; the table goes to experiments/results/history/.
load: export LOAD_REPORT ?= experiments/results/history/ingest_load
load:
	uv run pytest tests/load -m "load and not heavy" -q -s

# The same with 15 million rows: about 5 GB of disk and some minutes.
load-heavy: export LOAD_REPORT ?= experiments/results/history/ingest_load_15m
load-heavy:
	uv run pytest tests/load -m heavy -q -s

web-check:
	@if [ -f $(WEB_DIR)/package.json ]; then \
	  pnpm --dir $(WEB_DIR) typecheck && pnpm --dir $(WEB_DIR) lint \
	  && pnpm --dir $(WEB_DIR) format:check && pnpm --dir $(WEB_DIR) test; \
	else echo "web/ not scaffolded yet, skipping"; fi

# Browser tests on all pages (axe included); running servers are reused, missing ones are started.
# E2E_ARGS goes to Playwright, such as --shard=1/2.
e2e:
	pnpm --dir $(WEB_DIR) test:e2e $(E2E_ARGS)

# The same, and refresh docs/screens/ from the published database.
screens:
	SCREENS=1 pnpm --dir $(WEB_DIR) test:e2e smoke ingest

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

e5-table:  ## E5: the last run of each tier side by side
	uv run python experiments/e5_scale.py table

figures:  ## Draw the figures of E1 to E6 from the stored results
	uv run python experiments/figures.py

experiments:  ## E1 to E4 and the What-If check on the published tier (E5: make e5, E6: make e6)
	uv run python experiments/e3_methods.py --db $(EXP_DEMO)
	uv run python experiments/e1_events.py --tier $(TIER) --seed $(SEED)
	uv run python experiments/e2_pit_audit.py
	uv run python experiments/e4_backtest.py
	uv run python experiments/whatif_check.py

# The other five data sets of E1 to E4: M-42 and S-1 to S-4, each with its own database. The
# published demo is not touched. EXP_ROOT is the data root; another one is good for a trial build,
# but experiments-all reads the ground truth in data/ and needs the default.
EXP_ROOT ?= data
EXP_SEEDS := 1 2 3 4
EXP_M := $(EXP_ROOT)/gold/analytic_M.duckdb
EXP_S := $(foreach s,$(EXP_SEEDS),$(EXP_ROOT)/tmp/whatif/S-$(s).duckdb)
experiment-data: export KPITREE_DATA_DIR := $(EXP_ROOT)
experiment-data: export KPITREE_APP_STATE_DB := $(EXP_ROOT)/tmp/whatif/app_state.sqlite
experiment-data:
	mkdir -p "$(EXP_ROOT)/gold" "$(EXP_ROOT)/tmp/whatif"
	set -e; for s in $(EXP_SEEDS); do \
	  uv run kpitree-gen generate --tier S --seed $$s --out "$(EXP_ROOT)" --force --verify; \
	  KPITREE_ANALYTIC_DB="$(EXP_ROOT)/tmp/whatif/S-$$s.duckdb" \
	    uv run kpitree-etl run --tier S --seed $$s --mode full --verify; \
	done
	uv run kpitree-gen generate --tier M --seed 42 --out "$(EXP_ROOT)" --force --verify
	KPITREE_ANALYTIC_DB="$(EXP_M)" uv run kpitree-etl run --tier M --seed 42 --mode full --verify

# E1 to E4 as stored: the published S-42 and the five data sets of `make experiment-data`.
EXP_DEMO := data/gold/analytic.duckdb
experiments-all:
	uv run python experiments/e3_methods.py --db $(EXP_DEMO) $(EXP_M)
	uv run python experiments/e1_events.py --tier S --seed 42
	uv run python experiments/e1_events.py --tier M --seed 42 --db $(EXP_M)
	uv run python experiments/e2_pit_audit.py --db $(EXP_DEMO) $(EXP_M)
	uv run python experiments/e4_backtest.py --db $(EXP_DEMO) $(EXP_M) $(EXP_S)
	uv run python experiments/whatif_check.py
	uv run python experiments/figures.py

# API on :8000 and web on :5173 (Ctrl+C stops both).
run:
	$(MAKE) -j2 run-api run-web

run-api:
	uv run kpitree-api

# What the sign-in is set up for; EMAIL=you@example.com sends a real test message.
check-auth:
	uv run python scripts/check_auth_config.py $(if $(EMAIL),--send-test-email "$(EMAIL)",)

run-web:
	pnpm --dir $(WEB_DIR) dev

# Write docs/openapi.json from the application (the drift test compares against it).
openapi:
	uv run python -m kpitree.api.openapi

# Regenerate web/src/api/generated/ from docs/openapi.json (never edit by hand).
api-types:
	pnpm --dir $(WEB_DIR) exec openapi-typescript ../docs/openapi.json -o src/api/generated/schema.d.ts
