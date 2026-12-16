.DEFAULT_GOAL := help
PYTHON ?= python3
VENV   ?= .venv
BIN    := $(VENV)/bin

.PHONY: help venv install lint format typecheck test check run migrate revision up down logs clean

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

venv: ## Create a virtualenv in .venv
	$(PYTHON) -m venv $(VENV)

install: venv ## Install the app with dev extras + pre-commit hooks
	$(BIN)/pip install -U pip
	$(BIN)/pip install -e '.[dev]'
	$(BIN)/pre-commit install

lint: ## Ruff lint + format check
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .

format: ## Auto-fix lint issues and format
	$(BIN)/ruff check --fix .
	$(BIN)/ruff format .

typecheck: ## mypy (strict)
	$(BIN)/mypy app tests

test: ## Run tests with coverage
	$(BIN)/pytest

check: lint typecheck test ## Everything CI runs

run: ## Run the API locally with auto-reload (SQLite by default)
	$(BIN)/alembic upgrade head
	LOG_JSON=false $(BIN)/uvicorn app.main:create_app --factory --reload

migrate: ## Apply migrations
	$(BIN)/alembic upgrade head

revision: ## Create a migration: make revision m="add something"
	$(BIN)/alembic revision --autogenerate -m "$(m)"

up: ## Start app + PostgreSQL with docker compose
	docker compose up --build -d

down: ## Stop docker compose services
	docker compose down

logs: ## Tail API logs
	docker compose logs -f api

clean: ## Remove caches and local SQLite DB
	rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov dev.db
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
