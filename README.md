# GROWW-project

A facts-only FAQ assistant for five HDFC Direct-Growth mutual fund schemes. For the current pre-chunk extraction, the five configured Groww scheme pages are allowlisted for scheme attributes; AMFI and SEBI pages provide supporting investor/regulatory information. HDFC AMC URLs remain in the scheme manifest but are not fetched because datacenter requests return HTTP 403.

## Phase 1 scope

Phase 1 establishes the repository layout, source and scheme manifests, environment contract, FastAPI models and routes, and security baseline.

Supported facts:

- Expense ratio
- Exit load
- Minimum SIP
- ELSS lock-in
- Riskometer
- Benchmark index
- Statement download process

Policy behavior:

- Advisory and comparison questions are refused.
- Performance questions return the official scheme factsheet without calculations or projections.
- Ambiguous scheme questions request one clarification.
- Sensitive or out-of-scope questions use a safe scoped response.
- Insufficient evidence or model failure uses the verification fallback.

## Repository layout

```text
app/
  api/
  rag/
  models/
data/
scripts/
tests/
web/
.github/workflows/
```

## Local setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000/docs`.

## Environment variables

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY` | Gemini credential; backend-only |
| `GEMINI_MODEL` | Gemini model name, default `gemini-3.5-flash` |
| `GEMINI_BASE_URL` | Gemini API base URL |
| `CORPUS_REFRESH_SECRET` | Bearer secret for protected refresh |
| `ALLOWED_ORIGINS` | Comma-separated preview and production Vercel origins |
| `ACTIVE_INDEX_PATH` | Active index directory |
| `EMBEDDING_MODEL` | Embedding model identifier |
| `LOG_LEVEL` | Application log level |
| `MAX_REQUEST_BYTES` | Maximum JSON request body size |

Never commit secret values or `.env` files.

## API contract

- `POST /api/chat`
- `POST /internal/corpus/refresh`
- `GET /health`
- `GET /health/corpus`

Chat requests contain only a thread ID and current question. The backend does not retain thread history or collect personal identifiers.

## Source and scheme manifests

The five schemes and their Groww reference URLs are declared in `data/schemes.json`. The source allowlist is in `data/source_allowlist.json`. The current six-field scheme snapshot and field-level provenance are in `data/fixtures/hdfc_scheme_facts.json`; values are third-party source data, not official HDFC AMC facts. Expense ratios are dated, and unavailable lock-in duration is represented as “No lock-in duration reported” rather than inferred.

The policy routing manifest is `data/policy.json`.

## Testing

```bash
pytest -q
```

## Phase 2 inspection

Run source discovery and extraction inspection without generating chunks:

```bash
python scripts/refresh_corpus.py
python scripts/refresh_corpus.py --json
```

Extracted blocks and inspection reports are saved to
`data/processed/extracted_documents.json` by default. Override the destination with
`--processed-output PATH`. Use `--offline` to re-inspect that saved extraction without
making network requests.

The live command is fail-safe: unapproved redirects, private addresses, non-HTTPS URLs,
unsupported content types, malformed tables, empty documents, login-gated content, and
corrupt extraction results are reported as failed or quarantined. Raw document text is
not printed or written to health endpoints. Use `INSPECTION_CACHE_PATH` to reuse a
previously approved report when the source checksum is unchanged.

Groww pages are parsed from their structured `__NEXT_DATA__` payload and visible riskometer
badge. Step 7.1 requires all six scheme fields, source evidence, the expected scheme identity,
and an allowlisted Groww URL. SEBI's CAS page is included as supporting information; its
current content describes CAS and PAN updates but does not document capital-gains-report
download steps.

## Privacy and security

The service does not collect or retain PAN/Aadhaar, account numbers, OTPs, email addresses, phone numbers, or server-side chat history. Questions and answers must not be fully logged when they may contain personal data.

The refresh endpoint requires a bearer secret and uses constant-time secret comparison. CORS is restricted to configured origins, JSON requests are size-limited, and internal errors return generic responses.

## Deployment baseline

The Docker image runs as a non-root user and exposes `/health`. Railway mounts a persistent `/data` volume and uses `railway.toml`. Vercel deployment will use distinct preview and production environment settings with the backend URL kept server-side.

The GitHub Actions workflow calls the protected refresh endpoint every 24 hours at 12:00 UTC and supports manual dispatch.
