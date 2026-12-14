SHELL := /bin/bash
.PHONY: help env infra-up infra-down infra-logs app-up app-down ps health migrate test lint

help:
	@echo "OpenListKit Makefile targets:"
	@echo "  make env        - Copy .env.example to .env if missing"
	@echo "  make infra-up   - Start postgres, redis, and mailpit"
	@echo "  make infra-down - Stop infrastructure containers"
	@echo "  make app-up     - Build and start full stack (--profile app)"
	@echo "  make app-down   - Stop full stack"
	@echo "  make ps         - Show container status"
	@echo "  make health     - Check postgres, redis, and mailpit health"
	@echo "  make migrate    - Run Alembic migrations in services/api"
	@echo "  make test       - Run API, Go worker, and web tests"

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
