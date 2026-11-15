.PHONY: help test lint format check dry-run clean

help:
	@echo "make test      run the unit suite"
	@echo "make lint      ruff check + format check"
	@echo "make format    apply ruff fixes and formatting"
	@echo "make dry-run   search every watch and print, send nothing"

test:
	python3 -m unittest discover -s tests -t . -v

lint:
	ruff check .
	ruff format --check .

format:
	ruff check . --fix
	ruff format .

dry-run:
	PYTHONPATH=src python3 -m flightwatch check --dry-run -v

clean:
	rm -rf .state .ruff_cache **/__pycache__ build dist *.egg-info
