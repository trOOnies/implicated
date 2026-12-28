.PHONY: help
default: help

help: ## Display this help screen
	@grep -hE '^[a-zA-Z0-9_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'
install: ## Install dependencies (needs uv: https://docs.astral.sh/uv/)
	uv sync
build: ## Build the library version
	uv build
serve: ## Run the web app on http://127.0.0.1:8000 (never imports on its own)
	uv run python -m implicated.web --reload
seed: ## Fill the local library with demo data
	uv run python -m implicated.seed
import: ## Preview the info/ inbox, then import and archive it if you say yes
	uv run python -m implicated.importer info
import-preview: ## Only show what importing the info/ inbox would change
	uv run python -m implicated.importer info --preview
migrate-info: ## Once: move an older info/'s lyrics, tabs and concerts into local/
	uv run python -m implicated.migrate info
backup: ## Zip the whole library folder: make backup [FILE=...]
	uv run python -m implicated.backup backup $(FILE)
restore: ## Put a backup back, with the app stopped: make restore FILE=...
	uv run python -m implicated.backup restore "$(FILE)"
export: ## Zip the library as an inbox to import elsewhere: make export [FILE=...] [OWNER=...]
	uv run python -m implicated.backup export $(FILE) $(if $(OWNER),--owner "$(OWNER)")
export-data: ## Download your own data to a JSON file (OWNER=name to add yours)
	uv run python -m implicated.userdata export $(if $(OWNER),--owner "$(OWNER)")
import-data: ## Import your own data from a JSON file: make import-data FILE=...
	uv run python -m implicated.userdata import "$(FILE)"
test: ## Run the test suite
	uv run pytest --cov
lint: ## Apply the linter
	uv run ruff check --fix
format: ## Format the code
	uv run ruff format
check: ## Lint, format check and tests (no changes made)
	uv run ruff check && uv run ruff format --check && uv run pytest
