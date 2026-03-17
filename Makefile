PYTHON ?= python3

.PHONY: install lint format typecheck test seed demo-happy demo-approval demo-retry reset

install:
	$(PYTHON) -m pip install -e ".[dev]"

lint:
	$(PYTHON) -m ruff check .

format:
	$(PYTHON) -m ruff format .

typecheck:
	$(PYTHON) -m mypy app tests scripts

test:
	$(PYTHON) -m pytest

seed:
	$(PYTHON) -m scripts.seed_data

demo-happy:
	bash scripts/demo_happy_path.sh

demo-approval:
	bash scripts/demo_approval.sh

demo-retry:
	bash scripts/demo_retry.sh

reset:
	bash scripts/reset_local_state.sh

