VENV = $(CURDIR)/.venv
PYTHON = $(VENV)/bin/python3
.DEFAULT_GOAL := build

.PHONY: install format lint comments test-build test build

$(VENV)/.installed: pyproject.toml
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install -q -e ".[dev]"
	touch $@

install: $(VENV)/.installed

format: install
	$(PYTHON) -m ruff check --select I --fix src tests
	$(PYTHON) -m ruff format src tests

comments:
	commentcensor src tests

lint: install comments
	$(PYTHON) -m ruff check src tests
	$(PYTHON) -m ruff format --check src tests
	$(VENV)/bin/actions-audit --config example.yaml --check-config

test-build: install
	$(PYTHON) -m compileall -q src tests

test: install
	$(PYTHON) -m pytest -q

build: lint test-build test
