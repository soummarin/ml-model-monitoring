.PHONY: install db-upgrade api worker web demo test lint format e2e up down

install:
	cd backend && uv sync
	cd frontend && npm ci

db-upgrade:
	cd backend && uv run alembic upgrade head && uv run modelpulse bootstrap

api:
	cd backend && uv run uvicorn modelpulse.asgi:app --reload --port 8000

worker:
	cd backend && uv run modelpulse worker

web:
	cd frontend && npm run dev

demo:
	cd backend && uv run modelpulse demo

test:
	cd backend && uv run pytest
	cd frontend && npm test

lint:
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy modelpulse
	cd frontend && npm run lint && npm run typecheck && npm run format:check

format:
	cd backend && uv run ruff check --fix . && uv run ruff format .
	cd frontend && npm run format

e2e:
	cd frontend && npm run e2e

up:
	docker compose up --build -d

down:
	docker compose --profile demo --profile streaming --profile airflow down
