# sparql-snap

A lightweight CLI for exporting large SPARQL SELECT results to JSONL, CSV, or TSV with automatic LIMIT/OFFSET pagination, retries, and atomic file writes.

## Features

- Automatic pagination — Appends LIMIT/OFFSET automatically (skips if your query already has top-level LIMIT/OFFSET, and warns if ORDER BY is missing).
- Resilient retries — Exponential backoff on 408, 429, 500, 502, 503, 504, 509, and network timeouts, respecting Retry-After headers.
- Silent-truncation checks — Surfaces warnings when an endpoint hits X-SPARQL-MaxRows or returns partial results from a query timeout (S1TAT).
- Constant-memory streaming & atomic writes — Writes page-by-page to a .part file and swaps it into place only on success.

## Install

poetry install

## Usage

poetry run sparql-snap examples/languages.sparql -o languages.jsonl --page-size 1000

Export as CSV or TSV against any SPARQL 1.1 endpoint:

poetry run sparql-snap query.sparql -e https://dbpedia.org/sparql -o results.csv -f csv --page-size 5000 --delay 0.5

## Development

poetry run ruff check src tests
poetry run pytest -v
