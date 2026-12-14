.PHONY: install test lint typecheck check server demo

install:
	uv sync

test:
	uv run pytest -v

lint:
	uv run ruff check .

typecheck:
	uv run mypy src

check: lint typecheck test

server:
	MOCK_MODE=true uv run enterprise-mcp-hub

demo:
	MOCK_MODE=true uv run enterprise-mcp-demo
