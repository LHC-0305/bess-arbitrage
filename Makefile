.PHONY: install dev web test lint check demo clean

install:
	python -m pip install -e .

dev:
	python -m pip install -e ".[dev]"

web:
	python -m streamlit run app.py

test:
	python -m pytest -q

lint:
	python -m ruff check .

check: lint test

demo:
	python -m bess_arbitrage run --config examples/demo_two_charge_two_discharge.json --output-dir outputs/demo --sensitivity

clean:
	rm -rf build dist *.egg-info .pytest_cache .ruff_cache
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
