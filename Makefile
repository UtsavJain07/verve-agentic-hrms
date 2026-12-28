# Verve developer commands. Run `make help` to list them.

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help

ENV_FILE := .env
COMPOSE := docker compose --env-file $(ENV_FILE) -f infra/compose.yml
# The same stack with the recorded model answers mounted (infra/compose.cassettes.yml).
COMPOSE_CASSETTES := $(COMPOSE) -f infra/compose.cassettes.yml
# The same stack for load tests: telemetry off and k6 on its network (infra/compose.load.yml).
LOAD_COMPOSE := $(COMPOSE) -f infra/compose.load.yml
WEB := pnpm --dir frontend

# The frozen clock's start date, anchor_date in evals/anchor.yaml: replayed and recorded stacks
# run on it, so their dates match the recordings. Read on use; empty if the file sets none.
ANCHOR_DATE = $(shell sed -n 's/^anchor_date:[^0-9]*\([0-9-]\{10\}\).*/\1/p' evals/anchor.yaml 2>/dev/null)
check_anchor = test -n "$(ANCHOR_DATE)" || { echo "evals/anchor.yaml sets no anchor_date." >&2; exit 1; }
# What a replayed or recorded stack shares: the clock and the seed on the anchor date, and the
# recordings of the browser journeys.
FROZEN_STACK = APP_ANCHOR_DATE=$(ANCHOR_DATE) VERVE_SEED_ANCHOR_DATE=$(ANCHOR_DATE) LLM_CASSETTE_SUITE=e2e
# Who answers a model call the recordings lack in `make up-record`: fake (no keys) or live.
LLM_RECORD_SOURCE ?= fake
# The model settings `make e2e` restarts the API with, beside the fake trace receiver: strict replay
# by default (CI, after make up-replay). `make cassettes` passes its recording settings instead, so
# the journeys it runs can record what the recordings lack.
E2E_MODE ?= LLM_MODE=replay VERVE_CASSETTE_MOUNT=ro
# The same for `make cassettes` and `make eval-record`.
SOURCE ?= fake
# What `make eval` and `make eval-record` run: the suite (rag, agent, screening or text2sql), its
# split and how the models are reached.
SUITE ?= rag
SPLIT ?= dev
MODE ?= replay
# How `make memory-probe` mounts the recordings, and what it adds to the probe's command line:
# `make cassettes` records the probe's model calls with ro -> rw and --record.
PROBE_MOUNT ?= ro
PROBE_ARGS ?=

# Reads one value from .env without exporting the file's secrets to every command.
env_value = $(shell sed -n 's/^$(1)=//p' $(ENV_FILE) 2>/dev/null | tail -n 1)
# The same, but read by the recipe's shell when it runs, so make never prints a secret's value.
env_secret = $$(sed -n 's/^$(1)=//p' $(ENV_FILE) | tail -n 1)
# Host ports: the shell's value, then .env's, then the default, the order docker compose uses.
# Read on use (=, not :=), so a .env that `make up` has just created already counts.
API_PORT = $(or $(VERVE_API_PORT),$(call env_value,VERVE_API_PORT),8000)
WEB_PORT = $(or $(VERVE_WEB_PORT),$(call env_value,VERVE_WEB_PORT),3000)
PROMETHEUS_PORT = $(or $(VERVE_PROMETHEUS_PORT),$(call env_value,VERVE_PROMETHEUS_PORT),9090)
GRAFANA_PORT = $(or $(VERVE_GRAFANA_PORT),$(call env_value,VERVE_GRAFANA_PORT),3001)
DB_PORT = $(or $(VERVE_DB_PORT),$(call env_value,VERVE_DB_PORT),5432)
# The local database server's admin URL, where verve-eval creates and drops a database per run.
EVAL_ADMIN_URL = postgresql://postgres:$(call env_secret,POSTGRES_PASSWORD)@localhost:$(DB_PORT)/verve

# Docker Desktop may expose its socket only through the active docker context.
# Test containers need DOCKER_HOST to find it.
ifeq ($(origin DOCKER_HOST),undefined)
  DOCKER_CONTEXT_HOST := $(shell docker context inspect --format '{{.Endpoints.docker.Host}}' 2>/dev/null)
  ifneq ($(DOCKER_CONTEXT_HOST),)
    export DOCKER_HOST := $(DOCKER_CONTEXT_HOST)
  endif
endif

.PHONY: help env install up up-replay up-record memory-probe load obs obs-down cassettes eval eval-record eval-live eval-canary eval-smoke eval-retrieval eval-replay-all eval-planted verify-report verify-reports anchor-date down destroy logs ps migrate seed set-password dev lint fmt types test test-int gen-api e2e lighthouse clean

help: ## List the available commands
	@grep -E '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-13s %s\n", $$1, $$2}'

env: ## Create .env with fresh local secrets, or add any a newer version needs (keeps values)
	@sh infra/scripts/init-env.sh $(ENV_FILE)

install: ## Install backend and frontend dependencies
	uv sync --all-packages --locked
	$(WEB) install --frozen-lockfile

up: env ## Build and start the whole stack, then wait until it is healthy
	$(COMPOSE) up --detach --build --wait
	@echo "Verve is up: web http://localhost:$(WEB_PORT)  status http://localhost:$(WEB_PORT)/status  api http://localhost:$(API_PORT)/health/ready"

# The two frozen stacks seed only an empty database: after a stack seeded on another day, run
# `make destroy` first.
up-replay: env ## Start the stack on the anchor date, answering model calls from the recordings
	@$(check_anchor)
	mkdir -p evals/cassettes
	$(FROZEN_STACK) LLM_MODE=replay VERVE_CASSETTE_MOUNT=ro $(COMPOSE_CASSETTES) up --detach --build --wait
	@echo "Verve is up on $(ANCHOR_DATE), replaying recorded model answers: web http://localhost:$(WEB_PORT)  api http://localhost:$(API_PORT)/health/ready"

up-record: env ## The same, recording what the recordings lack: make up-record LLM_RECORD_SOURCE=fake|live
	@$(check_anchor)
	@case "$(LLM_RECORD_SOURCE)" in fake|live) ;; *) echo "LLM_RECORD_SOURCE must be fake or live." >&2; exit 1;; esac
	mkdir -p evals/cassettes
	$(FROZEN_STACK) LLM_MODE=replay_or_record LLM_RECORD_SOURCE=$(LLM_RECORD_SOURCE) VERVE_CASSETTE_MOUNT=rw $(COMPOSE_CASSETTES) up --detach --build --wait
	@echo "Verve is up on $(ANCHOR_DATE), recording model answers ($(LLM_RECORD_SOURCE)) into evals/cassettes: web http://localhost:$(WEB_PORT)  api http://localhost:$(API_PORT)/health/ready"

# The single-process demo's memory: on the anchor date, the API image under 512 MiB without swap
# uploads evals/memory/policy.md, ingests it, answers evals/memory/questions.json, takes one turn
# with Vera and asks Ask your data one question, from the recordings, all in one process, and fails
# above 450 MiB. It needs only the database and Redis; the worker is stopped so that it does not
# ingest the same upload. It adds a policy to the database, so run it on a stack you can reset
# (`make destroy`).
memory-probe: env ## Measure the API's memory under 512 MiB: an upload, its ingestion, answers, Vera and Ask your data
	@$(check_anchor)
	mkdir -p evals/cassettes
	-$(COMPOSE) stop worker
	$(FROZEN_STACK) LLM_MODE=replay VERVE_CASSETTE_MOUNT=ro $(COMPOSE_CASSETTES) up --detach --build --wait db redis
	$(FROZEN_STACK) LLM_MODE=replay VERVE_CASSETTE_MOUNT=ro $(COMPOSE_CASSETTES) run --build --rm -T migrate
	$(FROZEN_STACK) LLM_MODE=replay LLM_CASSETTE_SUITE=memory LLM_RECORD_SOURCE=$(SOURCE) \
	  VERVE_CASSETTE_MOUNT=$(PROBE_MOUNT) $(COMPOSE_CASSETTES) \
	  -f infra/compose.probe.yml run --rm -T --no-deps api probe memory \
	  --document evals/memory/policy.md --questions evals/memory/questions.json $(PROBE_ARGS)

# The load tests: a k6 scenario of load/k6 against a running stack started with the fake model and
# the load overlay (infra/compose.load.yml: telemetry off, as in production), for example
# `LLM_MODE=fake $(LOAD_COMPOSE) up --detach --build --wait`. It mints short-lived tokens for the
# run into load/results (never committed), runs k6 from its pinned image, then revokes the tokens
# and deletes the file whatever k6's result. VUS and DURATION reach the scenario as environment
# values; K6_ARGS go to `k6 run` as they are (such as `--out json=/out/points.json`).
load: ## Run a k6 scenario against the running stack: make load SCENARIO=browse [VUS=50] [DURATION=5m] [K6_ARGS=]
	mkdir -p load/results
	@status="$$($(LOAD_COMPOSE) exec -T api verve telemetry status)" || exit 1; echo "$$status"; \
	  echo "$$status" | grep -qx 'langfuse: off' && echo "$$status" | grep -qx 'metrics: off' || \
	  { echo "make load needs Langfuse and metrics off: start the stack with infra/compose.load.yml." >&2; exit 1; }
	$(LOAD_COMPOSE) exec -T api verve load tokens --personas --employees 150 --pats 10 --out /dev/stdout \
	  > load/results/tokens.json
	status=0; $(LOAD_COMPOSE) --profile load run --rm -T k6 run /scripts/$(SCENARIO).js \
	  -e TOKENS_FILE=/out/tokens.json $(if $(VUS),-e VUS=$(VUS)) $(if $(DURATION),-e DURATION=$(DURATION)) \
	  --summary-export /out/$(SCENARIO).json $(K6_ARGS) || status=$$?; \
	  $(LOAD_COMPOSE) exec -T api verve load tokens --revoke; rm -f load/results/tokens.json; exit $$status

# Prometheus and Grafana next to the stack, with the API's and the worker's metrics switched on.
obs: env ## Start the stack with metrics, Prometheus and Grafana (sign in as admin, password GRAFANA_ADMIN_PASSWORD in .env)
	@grep -q '^GRAFANA_ADMIN_PASSWORD=.' $(ENV_FILE) || { echo "GRAFANA_ADMIN_PASSWORD is empty in $(ENV_FILE): set one, or delete the line and run make env"; exit 1; }
	METRICS_ENABLED=true $(COMPOSE) --profile observability up --detach --build --wait
	@echo "Prometheus http://localhost:$(PROMETHEUS_PORT)  Grafana http://localhost:$(GRAFANA_PORT)"

obs-down: ## Stop Prometheus and Grafana and switch the metrics off again (the stack keeps running)
	$(COMPOSE) --profile observability rm --stop --force prometheus grafana
	$(COMPOSE) up --detach --wait api worker

# Records every suite in the order replay reads them, each from an empty database: the seed's
# chunk embeddings into corpus, the RAG dev split into rag-dev, the agent dev tasks into agent-dev,
# the screening, text-to-SQL and red-team dev splits into theirs, the whole browser suite into e2e (in file order, as replay runs it) and the memory probe into
# memory, merging each suite's spool files once its writers have stopped. Between the RAG dev split
# and the agent tasks, the abstention thresholds are calibrated on the dev split's recordings (and
# on the fake provider), since they decide which questions reach a chat model. What is recorded
# already is replayed, so an interrupted run resumes. SOURCE=live reads the keys in .env. It deletes the local database, like
# `make destroy`.
cassettes: env ## Record what every suite's recordings lack, then tidy them: make cassettes SOURCE=fake|live
	@$(check_anchor)
	@case "$(SOURCE)" in fake|live) ;; *) echo "SOURCE must be fake or live." >&2; exit 1;; esac
	mkdir -p evals/cassettes
	$(COMPOSE) down --volumes
	$(FROZEN_STACK) LLM_MODE=replay_or_record LLM_RECORD_SOURCE=$(SOURCE) LLM_CASSETTE_SUITE=corpus \
	  VERVE_CASSETTE_MOUNT=rw $(COMPOSE_CASSETTES) up --detach --build --wait db redis
	$(FROZEN_STACK) LLM_MODE=replay_or_record LLM_RECORD_SOURCE=$(SOURCE) LLM_CASSETTE_SUITE=corpus \
	  VERVE_CASSETTE_MOUNT=rw $(COMPOSE_CASSETTES) run --build --rm -T migrate
	uv run verve-eval cassettes tidy --suite corpus
	$(MAKE) eval-record SOURCE=$(SOURCE) SUITE=rag
	VERVE_EVAL_ADMIN_URL="$(EVAL_ADMIN_URL)" uv run verve-eval calibrate --mode replay
	VERVE_EVAL_ADMIN_URL="$(EVAL_ADMIN_URL)" uv run verve-eval calibrate --mode fake
	$(MAKE) eval-record SOURCE=$(SOURCE) SUITE=agent
	$(MAKE) eval-record SOURCE=$(SOURCE) SUITE=screening
	$(MAKE) eval-record SOURCE=$(SOURCE) SUITE=text2sql
	$(MAKE) eval-record SOURCE=$(SOURCE) SUITE=redteam
	$(COMPOSE) down --volumes
	$(MAKE) up-record LLM_RECORD_SOURCE=$(SOURCE)
	$(MAKE) e2e E2E_MODE="LLM_MODE=replay_or_record LLM_RECORD_SOURCE=$(SOURCE) VERVE_CASSETTE_MOUNT=rw"
	$(COMPOSE) down --volumes
	uv run verve-eval cassettes tidy --suite e2e
	$(MAKE) memory-probe SOURCE=$(SOURCE) PROBE_MOUNT=rw PROBE_ARGS=--record
	$(COMPOSE) down --volumes
	uv run verve-eval cassettes tidy --suite memory

eval: env ## Run an eval suite on the anchor date, in a database of its own: make eval SPLIT=dev MODE=replay|fake
	@$(check_anchor)
	$(COMPOSE) up --detach --wait db
	VERVE_EVAL_ADMIN_URL="$(EVAL_ADMIN_URL)" uv run verve-eval run --suite $(SUITE) --split $(SPLIT) --mode $(MODE)

# The dev split of SUITE (rag, agent, screening, text2sql or redteam) is recorded into its own
# recordings, such as rag-dev or redteam-dev; the screening, text2sql and redteam test splits are
# never recorded.
eval-record: env ## Record what replaying a suite's dev split lacks, resuming a stopped run: make eval-record SUITE=rag|agent|screening|text2sql|redteam|judge SOURCE=fake|live
	@$(check_anchor)
	@case "$(SOURCE)" in fake|live) ;; *) echo "SOURCE must be fake or live." >&2; exit 1;; esac
	@case "$(SUITE)" in rag|agent|screening|text2sql|redteam|judge) ;; *) echo "SUITE must be rag, agent, screening, text2sql, redteam or judge." >&2; exit 1;; esac
	@if [ "$(SUITE)" = judge ] && [ "$(SOURCE)" != live ]; then echo "The judge's recordings are live only: SOURCE=live." >&2; exit 1; fi
	mkdir -p evals/cassettes
	$(COMPOSE) up --detach --wait db
	VERVE_EVAL_ADMIN_URL="$(EVAL_ADMIN_URL)" LLM_RECORD_SOURCE=$(SOURCE) uv run verve-eval record --suite $(SUITE) --split dev
	uv run verve-eval cassettes tidy --suite $(SUITE)-dev

# A live run on the free models: pinned, within EVAL_LIVE_SHARE of each model's limits, resumable
# (progress and the day's usage in EVAL_RUNS_DIR). It reads the keys in .env.
eval-live: env ## Run a suite live within half of each free model's limits: make eval-live SUITE=rag SPLIT=dev [ONLY="id ..."] [RESUME=run-id] [MAX_REQUESTS=n] [MAX_TOKENS=n]
	@$(check_anchor)
	$(COMPOSE) up --detach --wait db
	VERVE_EVAL_ADMIN_URL="$(EVAL_ADMIN_URL)" uv run verve-eval live --suite $(SUITE) --split $(SPLIT) \
	  $(foreach id,$(ONLY),--only $(id)) $(if $(RESUME),--resume $(RESUME)) \
	  $(if $(MAX_REQUESTS),--max-requests $(MAX_REQUESTS)) $(if $(MAX_TOKENS),--max-tokens $(MAX_TOKENS)) \
  --out $(or $(OUT),evals/.runs/reports/$(SUITE)-$(SPLIT))

eval-canary: env ## A short live check of three suites, at most 20 requests and 20,000 tokens per model (needs GROQ_API_KEY and Workers AI)
	@$(check_anchor)
	$(COMPOSE) up --detach --wait db
	VERVE_EVAL_ADMIN_URL="$(EVAL_ADMIN_URL)" uv run verve-eval canary --max-requests 20 --max-tokens 20000 \
	  --out evals/.runs/canary

eval-smoke: env ## Replay the smoke sets against their thresholds; a prompt with no recording fails
	@$(check_anchor)
	$(COMPOSE) up --detach --wait db
	VERVE_EVAL_ADMIN_URL="$(EVAL_ADMIN_URL)" uv run verve-eval smoke --mode replay --on-miss fail --out evals/.runs/smoke

eval-retrieval: env ## Replay retrieval on the RAG dev split against its thresholds (no answer calls)
	@$(check_anchor)
	$(COMPOSE) up --detach --wait db
	VERVE_EVAL_ADMIN_URL="$(EVAL_ADMIN_URL)" uv run verve-eval run --suite rag --split dev --mode replay \
	  --retrieval-only --thresholds evals/thresholds.yaml --out evals/.runs/retrieval

# The six suites' dev splits from their recordings, one after another, with every HTTP request
# sent to a closed local port, so anything not recorded fails instead of reaching a provider.
# JUDGE_MODE=fake runs the judge on the fake provider until its recordings exist.
JUDGE_MODE ?= replay
# Until `verve-eval judge build` has written the judge's items, the judge runs on the fake over these.
JUDGE_SYNTHETIC = evals/tests/fixtures/judge/labels_synthetic.jsonl
eval-replay-all: env ## Replay the dev splits of all six suites offline, one after another
	@$(check_anchor)
	$(COMPOSE) up --detach --wait db
	@for suite in rag agent redteam text2sql screening judge; do \
	  mode=replay; items=""; note=""; \
	  if [ "$$suite" = judge ]; then \
	    if [ -f evals/datasets/judge/dev.jsonl ]; then mode=$(JUDGE_MODE); \
	    else mode=fake; items="--items $(JUDGE_SYNTHETIC)"; note=", on the synthetic labels until the judge's items are built"; fi; \
	  fi; \
	  echo "== $$suite ($$mode$$note)"; \
	  VERVE_EVAL_ADMIN_URL="$(EVAL_ADMIN_URL)" HTTP_PROXY=http://127.0.0.1:9 HTTPS_PROXY=http://127.0.0.1:9 \
	    NO_PROXY=localhost,127.0.0.1 uv run verve-eval run --suite $$suite --split dev --mode $$mode $$items \
	    --out evals/.runs/replay-all/$$suite || exit 1; \
	done

eval-planted: env ## Check that each planted regression is caught: make eval-planted [PLANT=P3] (default: none and P1 to P7)
	@$(check_anchor)
	$(COMPOSE) up --detach --wait db
	@status=0; for plant in $(or $(PLANT),none P1 P2 P3 P4 P5 P6 P7); do \
	  echo "== $$plant"; \
	  VERVE_EVAL_ADMIN_URL="$(EVAL_ADMIN_URL)" uv run verve-eval planted --plant $$plant \
	    --out evals/.runs/planted/$$plant || status=1; \
	done; exit $$status

verify-report: ## Check a report against the code and data it names: make verify-report REPORT=evals/reports/<dir> [REV=HEAD]
	@test -n "$(REPORT)" || { echo "Give REPORT=<report folder>." >&2; exit 1; }
	uv run verve-eval verify-report $(REPORT) --rev $(or $(REV),HEAD)

verify-reports: ## Check every committed report under evals/reports [REV=HEAD]
	@status=0; for report in evals/reports/*/; do \
	  [ -d "$$report" ] || continue; \
	  uv run verve-eval verify-report "$$report" --rev $(or $(REV),HEAD) || status=1; \
	done; exit $$status

anchor-date: ## Print the frozen clock's anchor date, from evals/anchor.yaml
	@$(check_anchor)
	@echo "$(ANCHOR_DATE)"

down: ## Stop the stack (data is kept)
	$(COMPOSE) --profile observability down --remove-orphans

destroy: ## Stop the stack and delete its database volume
	$(COMPOSE) --profile observability down --volumes --remove-orphans

logs: ## Follow the stack's logs
	$(COMPOSE) logs --follow --tail=100

ps: ## Show the stack's services and their health
	$(COMPOSE) ps

migrate: env ## Create database roles, apply migrations and seed an empty database
	$(COMPOSE) up --detach --wait db
	$(COMPOSE) run --rm --build migrate

seed: env ## Delete the demo company in the local database and seed it again
	$(COMPOSE) up --detach --wait db
	$(COMPOSE) run --rm --build migrate "verve seed --reset"

set-password: env ## Set a user's sign-in password (asks for it): make set-password EMAIL=...
	@test -n "$(EMAIL)" || { echo "Usage: make set-password EMAIL=priya.nair@example.com" >&2; exit 1; }
	$(COMPOSE) up --detach --wait db
	$(COMPOSE) run --rm --build migrate "verve users set-password '$(EMAIL)'"

dev: migrate ## Run the API, the worker and the web app on the host (database and Redis in Docker)
	$(COMPOSE) up --detach --wait redis
	trap 'kill 0' EXIT; \
	uv run verve serve --reload --port $(API_PORT) & \
	uv run verve worker & \
	API_BASE_URL=http://localhost:$(API_PORT) \
	  SESSION_SECRET="$(call env_secret,SESSION_SECRET)" \
	  BFF_SHARED_SECRET="$(call env_secret,BFF_SHARED_SECRET)" \
	  $(WEB) dev --port $(WEB_PORT) & \
	wait

lint: ## Lint the backend (ruff) and the frontend (eslint)
	uv run ruff check .
	uv run ruff format --check .
	$(WEB) lint

fmt: ## Format and auto-fix the backend
	uv run ruff format .
	uv run ruff check --fix .

types: ## Type-check the backend (mypy) and the frontend (tsc)
	uv run mypy
	$(WEB) typecheck

test: ## Run the fast tests (backend unit and property tests, frontend unit tests)
	uv run pytest backend/tests/unit backend/tests/property evals/tests
	$(WEB) test

test-int: ## Run the backend integration tests against real Postgres and Redis containers
	uv run pytest backend/tests/integration

gen-api: ## Regenerate the typed API client from the backend's OpenAPI schema
	uv run verve openapi --output frontend/src/lib/api/openapi.json
	$(WEB) gen-api

e2e: ## Run the browser tests against the replay stack (make up-replay first), with a fake Langfuse receiver for the trace link
	@$(check_anchor)
	$(FROZEN_STACK) $(E2E_MODE) $(COMPOSE_CASSETTES) -f infra/compose.e2e-trace.yml \
	  up --detach --wait --no-deps api fake-otlp
	E2E_BASE_URL=http://localhost:$(WEB_PORT) $(WEB) test:e2e

lighthouse: ## Audit the landing page with Lighthouse (desktop) against the running stack
	mkdir -p frontend/.lighthouse
	CHROME_PATH="$$($(WEB) exec node -e "console.log(require('@playwright/test').chromium.executablePath())")" \
	  $(WEB) dlx lighthouse@13.7.0 http://localhost:$(WEB_PORT)/ --preset=desktop \
	  --only-categories=performance,accessibility,best-practices,seo \
	  --chrome-flags="--headless=new" --quiet \
	  --output=json --output=html --output-path=$(CURDIR)/frontend/.lighthouse/landing

clean: ## Delete local caches and build output
	rm -rf .pytest_cache .mypy_cache .ruff_cache .hypothesis htmlcov .coverage coverage.xml
	rm -rf frontend/.next frontend/coverage frontend/playwright-report frontend/test-results frontend/.lighthouse
