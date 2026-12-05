# FiscalLens AR

A mobile-first static site that makes 2027 Arkansas General Assembly bills easier to search and understand.

## Run locally

Serve the directory over HTTP because the browser loads `data/bills.json` with `fetch`:

```bash
python -m http.server 8000
```

Open `http://localhost:8000`.

## Update live bill data

Set `LEGISCAN_API_KEY` and `LLM_API_KEY`, install dependencies, and run:

```bash
pip install -r requirements.txt
python scripts/fetch_bills.py
```

GitHub Actions runs the sync every six hours using repository secrets named `LEGISCAN_API_KEY` and `LLM_API_KEY`.

## Calculator validation

The live calculators are educational models, not legal or tax advice. Validate proposed bill values and formulas against the enacted text before publication.
