# Verve developer commands. Run `make help` to list them.

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help

ENV_FILE := .env
COMPOSE := docker compose --env-file $(ENV_FILE) -f infra/compose.yml
WEB := pnpm --dir frontend

# Reads one value from .env without exporting the file's secrets to every command.
env_value = $(shell sed -n 's/^$(1)=//p' $(ENV_FILE) 2>/dev/null | tail -n 1)
# The same, but read by the recipe's shell when it runs, so make never prints a secret's value.
env_secret = $$(sed -n 's/^$(1)=//p' $(ENV_FILE) | tail -n 1)
# Host ports: the shell's value, then .env's, then the default, the order docker compose uses.
# Read on use (=, not :=), so a .env that `make up` has just created already counts.
API_PORT = $(or $(VERVE_API_PORT),$(call env_value,VERVE_API_PORT),8000)
WEB_PORT = $(or $(VERVE_WEB_PORT),$(call env_value,VERVE_WEB_PORT),3000)

# Docker Desktop may expose its socket only through the active docker context.
# Test containers need DOCKER_HOST to find it.
ifeq ($(origin DOCKER_HOST),undefined)
  DOCKER_CONTEXT_HOST := $(shell docker context inspect --format '{{.Endpoints.docker.Host}}' 2>/dev/null)
  ifneq ($(DOCKER_CONTEXT_HOST),)
    export DOCKER_HOST := $(DOCKER_CONTEXT_HOST)
  endif
endif

.PHONY: help env install up down destroy logs ps migrate seed set-password dev lint fmt types test test-int gen-api e2e lighthouse clean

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

down: ## Stop the stack (data is kept)
	$(COMPOSE) down

destroy: ## Stop the stack and delete its database volume
	$(COMPOSE) down --volumes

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

e2e: ## Run the browser smoke tests against the running stack (make up first)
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
