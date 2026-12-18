SHELL := /bin/bash
.PHONY: help env infra-up infra-down infra-logs app-up app-down ps health migrate test lint e2e e2e-browser smoke preflight backup-db

ENV_FILE ?= deploy/prod/.env.prod

help:
	@echo "OpenListKit Makefile targets:"
	@echo "  make env         - Copy .env.example to .env if missing"
	@echo "  make infra-up    - Start postgres, redis, and mailpit"
	@echo "  make infra-down  - Stop infrastructure containers"
	@echo "  make app-up      - Build and start full stack (--profile app)"
	@echo "  make app-down    - Stop full stack"
	@echo "  make ps          - Show container status"
	@echo "  make health      - Check postgres, redis, and mailpit health"
	@echo "  make migrate     - Run Alembic migrations in services/api"
	@echo "  make test        - Run API, Go worker, and web tests"
	@echo "  make lint        - Run API, Go worker, and web linters"
	@echo "  make e2e         - Run full-stack API/worker E2E suite (no .env created)"
	@echo "  make e2e-browser - Run Playwright interactive browser E2E suite (no .env created)"
	@echo "  make smoke       - Run opt-in live-provider smoke tests"
	@echo "  make preflight   - Validate production env file (ENV_FILE=$(ENV_FILE))"
	@echo "  make backup-db   - Create compressed PostgreSQL backup"

env:
	@test -f .env || cp .env.example .env

infra-up:
	docker compose up -d postgres redis mailpit

infra-down:
	docker compose stop postgres redis mailpit

infra-logs:
	docker compose logs -f postgres redis mailpit

app-up: env
	docker compose --profile app up -d --build

app-down:
	docker compose --profile app down

ps:
	docker compose --profile app ps

health:
	docker compose exec -T postgres pg_isready -U openlistkit -d openlistkit
	docker compose exec -T redis redis-cli ping
	curl -sf http://localhost:8025/api/v1/info | head -c 300 && echo ""

migrate:
	cd services/api && alembic upgrade head

test:
	@if [ -d services/api ]; then (cd services/api && pytest); fi
	@if [ -d services/mail-worker ]; then (cd services/mail-worker && go test ./...); fi
	@if [ -d apps/web ]; then (cd apps/web && npm test --if-present); fi

lint:
	@if [ -d services/api ]; then (cd services/api && ruff check .); fi
	@if [ -d services/mail-worker ]; then (cd services/mail-worker && go vet ./...); fi
	@if [ -d apps/web ]; then (cd apps/web && npm run lint --if-present); fi

e2e:
	@if [ -x tests/e2e/.venv/bin/pytest ]; then \
		(cd tests/e2e && .venv/bin/pytest -v --ignore=playwright); \
	else \
		(cd tests/e2e && pytest -v --ignore=playwright); \
	fi

e2e-browser:
	@if [ -f tests/e2e/playwright/package.json ]; then \
		npm --prefix tests/e2e/playwright test; \
	elif [ -x tests/e2e/playwright/.venv/bin/pytest ]; then \
		(cd tests/e2e/playwright && .venv/bin/pytest -v); \
	elif [ -x tests/e2e/.venv/bin/pytest ] && tests/e2e/.venv/bin/python -c "import playwright" 2>/dev/null; then \
		(cd tests/e2e/playwright && ../.venv/bin/pytest -v); \
	else \
		(cd tests/e2e/playwright && pytest -v); \
	fi

smoke:
	@if [ -x tests/smoke/.venv/bin/pytest ]; then \
		(cd tests/smoke && .venv/bin/pytest -v); \
	elif [ -x tests/e2e/.venv/bin/pytest ]; then \
		(cd tests/smoke && ../e2e/.venv/bin/pytest -v); \
	else \
		(cd tests/smoke && pytest -v); \
	fi

preflight:
	./deploy/prod/scripts/preflight-check.sh "$(ENV_FILE)"

backup-db:
	./deploy/prod/scripts/backup-postgres.sh
