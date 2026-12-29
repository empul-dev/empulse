.PHONY: lint fix test dev translations

RUN = uv run --locked --extra dev

# Run the linter
lint:
	$(RUN) ruff check

# Fix what the linter can fix on its own
fix:
	$(RUN) ruff check --fix

# Run tests
test:
	$(RUN) pytest tests/

# Run dev server
dev:
	$(RUN) uvicorn empulse.app:create_app --factory --reload --port 8189

# Collect new texts for the translation files
translations:
	$(RUN) python tools/translations.py
