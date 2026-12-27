.DEFAULT_GOAL := help


################
# Help
################

.PHONY: help
help:
	@grep -E '^[a-zA-Z0-9 -]+:.*## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*## "}; {printf "\033[36m%-30s\033[0m %s\n", $$1, $$2}'


##############
# Dependencies
##############

.PHONY: install install-deps install-precommit update update-deps update-precommit lock outdated

install-deps:  ## Install python dependencies
	uv sync --all-groups

install-precommit:  ## Install pre-commit hooks
	uv run pre-commit install

install: install-deps install-precommit ## Install python dependencies and pre-commit hooks

update-deps:  ## Update python dependencies
	uv lock --upgrade
	uv sync --all-groups

update-precommit:  ## Update pre-commit hooks
	uv run pre-commit autoupdate

update: update-deps update-precommit ## Update python dependencies and pre-commit hooks

lock:  ## Lock dependencies
	uv lock

outdated: ## List outdated dependencies
	uv pip list --outdated


############
# Versioning
############

BUMP_TARGETS = bump-patch bump-minor bump-major

# This "phantom" target exists only to appear in 'make help'
bump: ## Bump version (options: bump-patch, bump-minor, bump-major)

.PHONY: $(BUMP_TARGETS) bump
$(BUMP_TARGETS): bump-%:
	uvx bump-my-version bump $*
	uv sync


########
# Docker
########

.PHONY: ps logs up up-db up-broker up-redis up-wiremock up-mailpit up-garage up-telemetry up-test down restart reload reset

ps:  ## List containers
	docker compose ps --all

logs:  ## Follow the container logs: all, or some services (make logs s=app, make logs s="app redis")
	docker compose logs -f $(s)

up: up-mailpit up-telemetry ## Start the development stack, telemetry on: Mailpit http://127.0.0.1:8025, Grafana http://127.0.0.1:3001, RabbitMQ http://127.0.0.1:15672
	MUSEFLOW_TELEMETRY_ENABLED=true docker compose up --detach --build --wait

up-db:  ## Start database container only
	docker compose up --detach --wait db

up-broker:  ## Start the RabbitMQ container only
	docker compose up --detach --wait rabbitmq

up-redis:  ## Start the Redis container only
	docker compose up --detach --wait redis

up-wiremock:  ## Start wiremock containers only
	docker compose up --detach --wait wiremock-spotify wiremock-openrouter

up-mailpit:  ## Start the Mailpit container only, which catches the emails: http://127.0.0.1:8025
	docker compose up --detach --wait mailpit

up-garage:  ## Start the Garage container only, the S3 bucket of the integration tests
	docker compose up --detach --wait garage

up-telemetry:  ## Start the Grafana container only, which receives the traces and metrics (MUSEFLOW_TELEMETRY_ENABLED=true): http://127.0.0.1:3001
	docker compose up --detach --wait lgtm

up-test: up-db up-broker up-redis up-wiremock up-mailpit up-garage  ## Start the DB, RabbitMQ, Redis, Wiremock, Mailpit and Garage containers

down: ## Stop containers
	docker compose --profile "*" down --remove-orphans

restart: ## Restart containers
	docker compose restart

reload: down up ## Stop and start containers

reset:  ## Remove volumes and images
	docker compose --profile "*" down --remove-orphans --volumes --rmi local


#####
# App
#####

.PHONY: run run-worker run-relay run-beat app-shell openapi

run: ## Run the application
	uv run fastapi dev museflow/infrastructure/entrypoints/api/main.py

openapi: ## Write the API contract the web client is built against (openapi.json); a test fails when it is stale
	uv run python -m museflow.infrastructure.entrypoints.api.openapi

run-worker: up-db up-broker ## Run a Celery worker on the host, which consumes the tasks waiting in both queues
	uv run celery --app museflow.infrastructure.entrypoints.worker.main worker

run-relay: up-db up-broker ## Run the relay on the host, which publishes the jobs the API commits
	uv run museflow-relay

run-beat: up-broker ## Run Celery beat on the host, which sends the periodic tasks (the job sweep)
	uv run celery --app museflow.infrastructure.entrypoints.worker.main beat

app-shell: up ## Connect to the application shell
	docker compose exec app /bin/bash


########
# Broker
########

.PHONY: broker-queues broker-dead-letters worker-inspect

broker-queues: up-broker ## List the queues, with their messages waiting, delivered but not acknowledged, and consumers
	docker compose exec rabbitmq rabbitmqctl list_queues --quiet name messages_ready messages_unacknowledged consumers

broker-dead-letters: up-broker ## Show the first 10 dead-lettered messages, left in their queue
	docker compose exec rabbitmq sh -c 'rabbitmqadmin --username "$$RABBITMQ_DEFAULT_USER" --password "$$RABBITMQ_DEFAULT_PASS" \
		get messages --queue museflow.dead_letter --count 10 --ack-mode ack_requeue_true'

worker-inspect: ## Show the tasks the workers of `make up` run, hold in their prefetch, and wait to retry
	@# Through one worker: the control commands reach every worker, of both queues
	docker compose exec worker-batch celery --app museflow.infrastructure.entrypoints.worker.main inspect active
	docker compose exec worker-batch celery --app museflow.infrastructure.entrypoints.worker.main inspect reserved
	docker compose exec worker-batch celery --app museflow.infrastructure.entrypoints.worker.main inspect scheduled


##########
# Database
##########

# A backup is a dated directory holding the full SQL dump (db-dump) and the YAML exports (backup-export).
# Each value can be overridden on the command line or by an environment variable.
BACKUPS_ROOT ?= external_data/backups
BACKUP_DIR ?=
HISTORY_DIR ?= external_data/spotify_history
# Computed once per make call: the dump and the exports of one backup-export share the directory.
NEW_BACKUP_DIR := $(or $(BACKUP_DIR),$(BACKUPS_ROOT)/$(shell date +%Y%m%d-%H%M%S))
LATEST_BACKUP_DIR = $(or $(BACKUP_DIR),$(patsubst %/,%,$(firstword $(shell ls -td $(BACKUPS_ROOT)/*/ 2>/dev/null))))

.PHONY: db-upgrade db-downgrade db-revision db-shell db-dump db-restore

db-upgrade: up-db  ## Upgrade database
	uv run alembic upgrade head

db-downgrade: up-db  ## Downgrade database
	uv run alembic downgrade base

db-revision: up-db ## Create a new migration
	uv run alembic revision --autogenerate

db-shell: up-db ## Connect to the database shell
	docker compose exec db sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

db-dump: up-db  ## Dump database to BACKUP_DIR/db.sql (default: a new dated directory)
	@mkdir -p "$(NEW_BACKUP_DIR)"
	@docker compose exec -T db sh -c 'pg_dump -U "$$POSTGRES_USER" --no-acl --no-owner "$$POSTGRES_DB"' > "$(NEW_BACKUP_DIR)/db.sql"
	@echo "Database dumped to $(NEW_BACKUP_DIR)/db.sql"

db-restore: down up-db  ## Restore the latest dump, same schema only (or FILE=path)
	@FILE=$${FILE:-$$(ls -t $(BACKUPS_ROOT)/*/db.sql 2>/dev/null | head -1)} && \
	test -n "$$FILE" || (echo "No dump found in $(BACKUPS_ROOT)/" && exit 1) && \
	echo "Restoring $$FILE" && \
	docker compose exec -T db sh -c 'psql -q -U "$$POSTGRES_USER" -d postgres -c "DROP DATABASE IF EXISTS $$POSTGRES_DB" > /dev/null' && \
	docker compose exec -T db sh -c 'psql -q -U "$$POSTGRES_USER" -d postgres -c "CREATE DATABASE $$POSTGRES_DB" > /dev/null' && \
	docker compose exec -T db sh -c 'psql -q -U "$$POSTGRES_USER" -d "$$POSTGRES_DB" > /dev/null' < "$$FILE"


#########
# Backups
#########

# A schema change resets the database: export with the current code, reset, then import with the new one.

.PHONY: backup-export backup-import

backup-export: db-dump  ## Dump the database, then export ratings, blacklist, taste profiles, playlists, enrichment and LLM usage next to it
	@uv run museflow rate export --output "$(NEW_BACKUP_DIR)/ratings.yaml"
	@uv run museflow blacklist export --output "$(NEW_BACKUP_DIR)/blacklist.yaml"
	@uv run museflow taste export --output "$(NEW_BACKUP_DIR)/taste.yaml"
	@uv run museflow playlist export --output "$(NEW_BACKUP_DIR)/playlists.yaml"
	@uv run museflow enrich export --output "$(NEW_BACKUP_DIR)/enrichment.yaml"
	@uv run museflow llm export --output "$(NEW_BACKUP_DIR)/llm-usage.yaml"
	@echo "Backup written to $(NEW_BACKUP_DIR)"

# The order matters: a playlist finds its profile by name, the enrichment only tags the tracks there, those the playlists
# recreate included, and the LLM usage finds its profile and its playlist.
backup-import: db-upgrade  ## Migrate, import the streaming history (HISTORY_DIR), then the latest backup (or BACKUP_DIR)
	@test -n "$(LATEST_BACKUP_DIR)" || (echo "No backup found in $(BACKUPS_ROOT)/" && exit 1)
	@echo "Importing $(LATEST_BACKUP_DIR)"
	uv run museflow tracks history --directory "$(HISTORY_DIR)"
	uv run museflow rate import --input "$(LATEST_BACKUP_DIR)/ratings.yaml"
	uv run museflow blacklist import --input "$(LATEST_BACKUP_DIR)/blacklist.yaml"
	uv run museflow taste import --input "$(LATEST_BACKUP_DIR)/taste.yaml"
	uv run museflow playlist import --input "$(LATEST_BACKUP_DIR)/playlists.yaml"
	uv run museflow enrich import --input "$(LATEST_BACKUP_DIR)/enrichment.yaml"
	uv run museflow llm import --input "$(LATEST_BACKUP_DIR)/llm-usage.yaml"


################
# Testing
################

.PHONY: test test-unit test-integration eval-enricher

test: up-test ## Run all the testsuite
	uv run pytest ./tests -n auto --dist=loadgroup || ($(MAKE) down && exit 1)
	@$(MAKE) down

test-unit: ## Run unit tests
	uv run pytest ./tests/unit -n auto --dist=loadgroup -v

test-integration: up-test ## Run integration tests
	uv run pytest ./tests/integration -n auto --dist=loadgroup -v || ($(MAKE) down && exit 1)
	@$(MAKE) down

eval-enricher: ## Score the enricher's model on public tracks, a paid call per run (make eval-enricher runs=1)
	uv run pytest ./tests/evals/enricher --openrouter-eval $(if $(runs),--eval-runs $(runs)) --no-cov


#####
# E2E
#####

# The offline stack of a web client's e2e tests: a compose project of its own, next to the development stack
E2E_COMPOSE = docker compose -p museflow-e2e -f docker-compose.yml -f e2e/compose.yml

.PHONY: e2e-up e2e-up-telemetry e2e-down e2e-ps e2e-logs e2e-enrich e2e-journey

e2e-up: ## Start the offline e2e stack: API http://127.0.0.1:8010, Mailpit http://127.0.0.1:8035, WireMock http://127.0.0.1:8090
	$(E2E_COMPOSE) up --detach --build --wait

e2e-up-telemetry: ## Start the e2e stack, telemetry on, to count the series of a journey: Grafana http://127.0.0.1:3011
	MUSEFLOW_TELEMETRY_ENABLED=true $(E2E_COMPOSE) --profile telemetry up --detach --build --wait

e2e-down: ## Stop the e2e stack and drop its data
	$(E2E_COMPOSE) --profile telemetry down --remove-orphans --volumes

e2e-ps: ## List the containers of the e2e stack
	$(E2E_COMPOSE) ps --all

e2e-logs: ## Follow the e2e stack's logs: all, or some services (make e2e-logs s=worker-batch)
	$(E2E_COMPOSE) logs -f $(s)

e2e-enrich: ## Tag the tracks of the e2e streaming history, once it is imported
	$(E2E_COMPOSE) exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"' < e2e/assets/enrichment.sql

e2e-journey: ## Run a user's first journey against the e2e stack, from the registration to a discovery playlist
	uv run python e2e/journey.py


###################
# Local Development
###################

.PHONY: lint lint-format lint-check precommit

lint-format:  ## Lint and format code
	uv run ruff check museflow tests e2e
	uv run ruff format museflow tests e2e
	uv run mypy
	uv run deptry .
	uv run lint-imports --no-logo

lint: lint-format

lint-check: ## Lint and check code
	uv run ruff check --no-fix museflow tests e2e
	uv run ruff format --check museflow tests e2e
	uv run mypy
	uv run deptry .
	uv run lint-imports --no-logo

precommit: ## Run pre-commit hooks
	uv run pre-commit run --all-files

########
# Docs
########

.PHONY: docs-serve docs-build

docs-serve:  ## Serve the documentation locally with live reload
	uv run zensical serve

docs-build:  ## Build the documentation site (strict mode)
	uv run zensical build --clean --strict


clean: ## Cleanup cache files
	rm -rf .pytest_cache
	rm -rf .mypy_cache
	rm -rf .ruff_cache
	rm -rf htmlcov coverage.xml junit.xml site
	rm -f .coverage
	find . -type d -name "__pycache__" -exec rm -rf {} +
