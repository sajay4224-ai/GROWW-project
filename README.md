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
ACTIVE_INDEX_PATH="$PWD/data/index" uvicorn --env-file .env app.main:app --reload --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000/docs`.

## Environment variables

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY` | Gemini credential; backend-only |
| `GEMINI_MODEL` | Gemini model name, default `gemini-3.5-flash-lite` |
| `GEMINI_BASE_URL` | Gemini API base URL |
| `CORPUS_REFRESH_SECRET` | Bearer secret for protected refresh |
| `ALLOWED_ORIGINS` | Comma-separated preview and production Vercel origins |
| `ACTIVE_INDEX_PATH` | Root directory for versioned indexes and the atomically replaced active pointer |
| `EMBEDDING_MODEL` | Embedding model identifier |
| `LOG_LEVEL` | Application log level |
| `MAX_REQUEST_BYTES` | Maximum JSON request body size |

Never commit secret values or `.env` files.

## API contract

- `POST /api/chat`
- `POST /internal/corpus/refresh`
- `GET /health`
- `GET /health/corpus`
- `GET /api/corpus-health` (alias for corpus health)

Chat requests contain only a thread ID and current question. The backend does not retain thread history or collect personal identifiers.

## Browser app

The Next.js app is in `web/`. It keeps conversation messages in browser memory
only; refreshing or closing the page clears them. The browser sends only the
current question and thread ID to the same-origin proxy.

Run the frontend locally:

```bash
cd web
npm install
API_PROXY_URL=http://localhost:8000 npm run dev
```

Set `API_PROXY_URL` as a server-only Vercel environment variable for preview
and production. Do not use a `NEXT_PUBLIC_` prefix. The Next.js proxy forwards
chat requests to FastAPI and reads corpus freshness through a separate
same-origin route; provider keys, refresh secrets, and backend URLs are never
sent to browser JavaScript.

## Source and scheme manifests

The five schemes and their Groww reference URLs are declared in `data/schemes.json`. The source allowlist is in `data/source_allowlist.json`. The current six-field scheme snapshot and field-level provenance are in `data/fixtures/hdfc_scheme_facts.json`; values are third-party source data, not official HDFC AMC facts. Expense ratios are dated, and unavailable lock-in duration is represented as “No lock-in duration reported” rather than inferred.

The policy routing manifest is `data/policy.json`.

## Testing

```bash
python -m pytest -q
```

## Phase 2 inspection and chunking

Run source discovery, extraction inspection, and Step 8 chunk generation:

```bash
python scripts/refresh_corpus.py
python scripts/refresh_corpus.py --json
```

Extracted blocks and inspection reports are saved to
`data/processed/extracted_documents.json`; approved, traceable chunks are saved to
`data/processed/chunks.json`. Override these destinations with `--processed-output PATH`
and `--chunks-output PATH`. Use `--offline` to re-inspect the saved extraction and
rebuild its chunks without making network requests. Documents that fail inspection are
excluded from chunking, and table rows are emitted only when their headers and cell
associations are available.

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

Chunk records keep source text separate from metadata and include a context-prefixed
embedding input, stable document/chunk IDs, source and section provenance, and per-document
accepted/duplicate/rejected/oversized counts. Generate normalized vectors for the approved
chunk artifact with the pinned ONNX model:

```bash
python scripts/fetch_embedding_model.py
python scripts/generate_embeddings.py
```

The generated `data/processed/embeddings.npz` stores vectors in chunk order with their
chunk IDs, index version, and pinned model revision. Generation checks each input against
the model tokenizer's exact 256-token limit and atomically preserves any prior artifact
if validation or inference fails. The Docker image downloads and checksum-verifies the
same model at build time; ONNX sessions and tokenizers load lazily, with one Uvicorn
worker and bounded ONNX threads for the Railway memory budget.

## Versioned index and refresh

`POST /internal/corpus/refresh` fetches the configured allowlisted sources, reuses
unchanged embeddings, and builds a candidate SQLite index with FTS5 lexical search and
normalized vector blobs. It validates source hosts, five-scheme coverage, SQLite
integrity, chunk metadata, and vector search before atomically replacing
`ACTIVE_INDEX_PATH/active.json`. Each index version is stored below
`ACTIVE_INDEX_PATH/versions/`; a failed build leaves the current pointer unchanged.

When a source fails or is quarantined, its last known-good chunks remain indexed with a
stale status. Refresh results report stale or failed source URLs, and
`GET /health/corpus` reports index counts, scheme coverage, refresh time, and stale or
failed source count without exposing chunk text. Retrieval callers can exclude stale
sources by default.

## Phase 4 query and answer pipeline

`POST /api/chat` classifies and normalizes only the current question. Sensitive,
out-of-scope, advisory, comparison, and performance routes exit before retrieval;
ambiguous or underspecified scheme-specific questions request clarification. Factual
queries use the current active index, hard-filter both semantic and FTS search by a
resolved scheme, merge and rank candidates, and send no more than five active,
allowlisted chunks to Gemini. Prior thread messages are never retrieval context.

Generated responses are checked for a single HTTPS citation from retrieved evidence,
the exact update footer, the sentence limit, disallowed language, numeric values absent
from evidence, and minimum lexical grounding. Invalid output, weak evidence, missing
index, or provider failure returns the verification fallback instead of a generated
guess. The current semantic confidence cutoff of 0.55 is an initial fixture-tested
threshold, not a production-calibrated value; expand retrieval evaluation against
representative refreshed documents before relying on it operationally.

## Privacy and security

The service does not collect or retain PAN/Aadhaar, account numbers, OTPs, email addresses, phone numbers, or server-side chat history. Questions and answers must not be fully logged when they may contain personal data.

The refresh endpoint requires a bearer secret and uses constant-time secret comparison. CORS is restricted to configured origins, JSON requests are size-limited, and internal errors return generic responses.

## Deployment baseline

The Docker image runs as a non-root user and exposes `/health`. Railway mounts a persistent `/data` volume and uses `railway.toml`. Vercel deployment will use distinct preview and production environment settings with the backend URL kept server-side.

The GitHub Actions workflow calls the protected refresh endpoint every 24 hours at 12:00 UTC and supports manual dispatch.
