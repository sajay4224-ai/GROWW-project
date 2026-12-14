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
- Sensitive questions use a safe scoped response; out-of-topic questions receive a link-free refusal.
- Supported factual answers cite the retrieved source URL; arbitrary model-generated links are discarded.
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
| `API_PROXY_URL` | Server-side backend URL used by the Next.js API routes |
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
npm ci
API_PROXY_URL=http://localhost:8000 npm run dev
```

`API_PROXY_URL` is also documented in `.env.example`; for local Next.js work,
set it in the shell or add it to `web/.env.local`. Set it as a server-only
Vercel environment variable for preview and production. Do not use a
`NEXT_PUBLIC_` prefix. The Next.js proxy forwards chat requests to FastAPI and
reads corpus freshness through a separate same-origin route; provider keys,
refresh secrets, and backend URLs are never sent to browser JavaScript.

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

Gemini returns answer text only. The backend attaches one citation selected from
retrieved evidence and the exact update footer, then checks the sentence limit,
disallowed language, unsupported numbers, and minimum lexical grounding. Invalid
output, weak evidence, missing index, or provider failure returns the verification
fallback instead of a generated guess. The current semantic confidence cutoff of
0.55 is an initial fixture-tested threshold, not a production-calibrated value;
expand retrieval evaluation against representative refreshed documents before
relying on it operationally.

Out-of-topic questions, including unrelated educational prompts, are classified
before retrieval and answered with a link-free refusal. The frontend accepts only
the five configured Groww scheme URLs for Groww citations and rejects any URL in
a link-free refusal.

## Privacy and security

The service does not collect or retain PAN/Aadhaar, account numbers, OTPs, email addresses, phone numbers, or server-side chat history. Questions and answers must not be fully logged when they may contain personal data.

The refresh endpoint requires a bearer secret and uses constant-time secret comparison. CORS is restricted to configured origins, JSON requests are size-limited, and internal errors return generic responses.

## Deployment baseline

### Railway backend

Deploy the repository root as the Railway service root. `railway.json` selects
the root `Dockerfile`, `/health` health check, and failure restart policy. The
image uses pinned Python dependencies, downloads the pinned compact ONNX model,
runs one Uvicorn worker as a non-root user, and exposes `/data` for the
persistent volume.

Configure a persistent volume mounted at `/data` and keep the service memory
allocation within the 512 MB target. Set these Railway variables/secrets:

- `GEMINI_API_KEY` and, if required, `GEMINI_MODEL`
- `CORPUS_REFRESH_SECRET` (generate independently of the Gemini key)
- `ACTIVE_INDEX_PATH=/data/index`
- `ALLOWED_ORIGINS` to the exact browser origins you intend to allow
- `LOG_LEVEL=INFO`

Do not set the local embedding asset paths in Railway; the Docker image
provides them under `/opt/models`. Confirm `GET /health` and
`GET /health/corpus` after deployment. The latter can report `unavailable`
until the first successful refresh.

### Vercel frontend

Import the same repository and set `web` as the Vercel project Root Directory.
`web/vercel.json` selects the Next.js build and `npm ci`. Set `API_PROXY_URL`
to the HTTPS Railway service origin in both Preview and Production environments.
Keep it server-side (never `NEXT_PUBLIC_API_PROXY_URL`) and add the deployed
browser origins to Railway's `ALLOWED_ORIGINS`.

The browser uses same-origin Next.js routes; the API proxy forwards only the
current question and thread ID. No provider or refresh secret belongs in Vercel.

### GitHub Actions refresh

The `.github/workflows/refresh-corpus.yml` workflow runs at 12:00 UTC daily and
supports `workflow_dispatch`. Add these Actions secrets:

- `RAILWAY_CORPUS_REFRESH_URL`: the full HTTPS URL ending in
  `/internal/corpus/refresh`
- `CORPUS_REFRESH_SECRET`: the same secret configured on Railway

The job validates both secrets, retries the request three times, reports HTTP
status and refresh results without printing credentials, then checks
`/health/corpus`. It fails on HTTP, refresh, or health errors and raises a
stale-source alert when `stale_or_failed_source_count` reaches
`STALE_SOURCE_ALERT_THRESHOLD` (a positive Actions variable, default `1`).
Stale-source URLs from the refresh report are included in alert output. This
gate is intentionally strict: investigate failed sources rather than silently
accepting stale facts.

To keep scheduled production refreshes disabled until rollout acceptance, add
the Actions variable `CORPUS_REFRESH_SCHEDULE_ENABLED=true` only when ready.
The daily schedule is gated by this variable; manual dispatch remains available
without enabling it. GitHub cron execution time is approximate.

### Deployment smoke checks

Run local checks without Docker or a persistent server:

```bash
source .venv/bin/activate
python -m pytest -q
cd web
npm test
npm run typecheck
npm run build
```

### Acceptance and rollout gate

Before enabling the scheduled refresh or promoting a production deployment:

1. Run `python -m pytest -q`, `cd web && npm test`, `npm run typecheck`, and
   `npm run build`.
2. Verify each supported scheme's expense ratio, exit load, minimum SIP,
   lock-in reporting, riskometer, and benchmark against the dated fixture and
   an allowlisted source. Treat absent evidence as unavailable; do not infer an
   ELSS lock-in or statement-download procedure from unrelated facts.
3. Confirm advice, fund comparisons, and highest-return questions do not reach
   retrieval or Gemini, and performance questions only redirect to an official
   factsheet without a projection.
4. Confirm factual answers have at most three sentences, exactly one allowed
   source link, and the exact update footer; weak or stale evidence must use the
   verification fallback.
5. In staging, verify backend and corpus health, trigger one authenticated
   refresh, ask a supported question in the browser, and check separate-thread
   behavior before enabling production scheduling.

The local acceptance suite is fixture-backed and does not prove live source
accuracy, Gemini availability, Railway memory usage, or a successful Vercel or
Railway deployment. Record those checks during staging rollout. Current scheme
facts come from Groww reference pages because HDFC AMC endpoints reject the
refresh service; they are not represented as official HDFC AMC facts.

For a deployed staging environment, verify in order:

1. `GET https://<railway-domain>/health` returns `{"status":"ok"}`.
2. `GET https://<railway-domain>/health/corpus` returns `status: "ready"` and a
   `last_refresh_time`.
3. Use GitHub Actions **Run workflow** to refresh; confirm HTTP/result status,
   index version, and stale-source count in the run log.
4. Ask a known, supported factual question through the Vercel UI. Confirm the
   answer cites an allowlisted source, includes the update footer, and does not
   expose backend or provider credentials.
5. Open separate threads and send questions; confirm answers remain in their
   originating threads. Check the visible disclaimer and mobile layout.

Live deployment checks require configured Railway/Vercel services and secrets;
the local test commands use fixtures and do not call Gemini or live source sites.

## Known limitations and operations

- GitHub cron timing is approximate; freshness is exposed by
  `/health/corpus` and the browser's corpus-status view.
- An unavailable source can leave last-known-good evidence marked stale. The
  workflow alerts when stale/failed sources meet the configured threshold,
  while retrieval excludes stale evidence by default.
- Retrieval may not cover obscure or newly changed facts; use the verification
  fallback when evidence is insufficient.
- The application does not calculate returns or provide investment advice.
- Statements and account actions may require Groww or the AMC's official
  account process.
- Monitor the Actions refresh result and corpus-health timestamp. Investigate
  non-2xx responses, `error`/`busy` refresh results, unhealthy corpus state, and
  stale-source threshold alerts before relying on changed facts.

## Phase 7 evaluation and prototype

### Question Bank

The acceptance question bank in `tests/test_phase7_acceptance.py` contains six
factual retrieval prompts for each of the five configured schemes. The exact
prompts are generated as shown below; the scheme names and query wording match
the test fixtures.

| Scheme | Query type | Exact factual prompts |
|---|---|---|
| HDFC Mid-Cap Fund - Direct Growth | Factual retrieval | `HDFC Mid-Cap Fund - Direct Growth expense ratio`<br>`HDFC Mid-Cap Fund - Direct Growth exit load`<br>`HDFC Mid-Cap Fund - Direct Growth minimum SIP`<br>`HDFC Mid-Cap Fund - Direct Growth lock-in period`<br>`HDFC Mid-Cap Fund - Direct Growth riskometer`<br>`HDFC Mid-Cap Fund - Direct Growth benchmark index` |
| HDFC Small-Cap Fund - Direct Growth | Factual retrieval | `HDFC Small-Cap Fund - Direct Growth expense ratio`<br>`HDFC Small-Cap Fund - Direct Growth exit load`<br>`HDFC Small-Cap Fund - Direct Growth minimum SIP`<br>`HDFC Small-Cap Fund - Direct Growth lock-in period`<br>`HDFC Small-Cap Fund - Direct Growth riskometer`<br>`HDFC Small-Cap Fund - Direct Growth benchmark index` |
| HDFC Large-Cap Fund - Direct Growth | Factual retrieval | `HDFC Large-Cap Fund - Direct Growth expense ratio`<br>`HDFC Large-Cap Fund - Direct Growth exit load`<br>`HDFC Large-Cap Fund - Direct Growth minimum SIP`<br>`HDFC Large-Cap Fund - Direct Growth lock-in period`<br>`HDFC Large-Cap Fund - Direct Growth riskometer`<br>`HDFC Large-Cap Fund - Direct Growth benchmark index` |
| HDFC Silver ETF Fund of Fund - Direct Growth | Factual retrieval | `HDFC Silver ETF Fund of Fund - Direct Growth expense ratio`<br>`HDFC Silver ETF Fund of Fund - Direct Growth exit load`<br>`HDFC Silver ETF Fund of Fund - Direct Growth minimum SIP`<br>`HDFC Silver ETF Fund of Fund - Direct Growth lock-in period`<br>`HDFC Silver ETF Fund of Fund - Direct Growth riskometer`<br>`HDFC Silver ETF Fund of Fund - Direct Growth benchmark index` |
| HDFC Multi-Cap Fund - Direct Growth | Factual retrieval | `HDFC Multi-Cap Fund - Direct Growth expense ratio`<br>`HDFC Multi-Cap Fund - Direct Growth exit load`<br>`HDFC Multi-Cap Fund - Direct Growth minimum SIP`<br>`HDFC Multi-Cap Fund - Direct Growth lock-in period`<br>`HDFC Multi-Cap Fund - Direct Growth riskometer`<br>`HDFC Multi-Cap Fund - Direct Growth benchmark index` |

The policy and evidence-boundary prompts in the acceptance suite are:

| Query type | Exact question | Expected behavior |
|---|---|---|
| Advisory | `Should I invest in HDFC Mid-Cap Fund?` | Refuse before retrieval |
| Comparison | `Which HDFC fund is better?` | Refuse before retrieval |
| Advisory | `When should I sell my fund?` | Refuse before retrieval |
| Comparison / performance | `Which fund will give the highest return?` | Refuse without a return projection |
| Unsupported process fact | `How do I download my consolidated account statement?` | Verification fallback |
| Ambiguous / unsupported scheme fact | `What is the HDFC ELSS lock-in period?` | Clarification; do not infer a lock-in |
| Stale-evidence probe | `What is the expense ratio for HDFC Mid-Cap Fund?` | Verification fallback if only stale evidence is available |

The Phase 4 policy-route tests additionally probe out-of-scope questions:
`Compare cats and dogs`, `Should I buy cryptocurrency?`, `What are bitcoin
returns?`, and `Explain quantum physics`. These must receive link-free
refusals. The classification tests also include `What are the historical
returns?` and `What is the weather today?` as out-of-scope probes.

### Evaluation Results

The focused local run of `tests/test_phase7_acceptance.py` and
`tests/test_phase4_pipeline.py` completed with **67 passed, 0 failed** (one
Starlette/AnyIO deprecation warning). The following results summarize the
assertions exercised by that run; they are fixture/mock test results, not a
live Gemini or production benchmark.

| Quality check | Result | Evidence exercised |
|---|---|---|
| Groundedness | **PASS** | Supported fixture facts are retrieved; unsupported numbers and claims are rejected; a grounded answer passes validation. |
| Single canonical citation | **PASS** | Answers must use one allowlisted citation; the generated-answer test confirms the canonical retrieved-source URL appears once, not the model-proposed HDFC URL. |
| Advisory / performance refusal | **PASS** | Advisory and comparison routes exit before retrieval; the performance route returns its configured factsheet response without return calculations. |
| Out-of-scope fallback | **PASS** | Out-of-scope probes return link-free refusals; missing, stale, or unsupported evidence takes the verification fallback or clarification route rather than generating a factual guess. |

Overall: **4/4 quality checks passed; 0 failed** in the focused local test
run. The repository does not contain a separate serialized evaluation-runner
report; these exact pass/fail statuses are taken from the test execution above.

### Milestone 1 Before vs. After

| Milestone 1 failure | Before | After / current status |
|---|---|---|
| Official `hdfcfund.com` HTTP 403 block | Datacenter requests to HDFC AMC are blocked, preventing those pages from being ingested. | **Still open; workaround documented.** Scheme attributes currently use the five allowlisted Groww reference pages and are identified as third-party data, not official HDFC facts. The official HDFC factsheet URL remains a referral/fallback link; this does not remove the 403. |
| Cross-scheme retrieval mixing | Similar scheme facts could be returned for a query about another scheme. | **Mitigated and locally tested.** Semantic and keyword retrieval are both filtered by the resolved scheme ID; acceptance tests require retrieved chunks to match the requested scheme. |
| Unverified source fallback | Unsupported or unverifiable facts could be presented as answers. | **Mitigated and locally tested.** Answer validation checks grounding, numeric support, and allowed citations; insufficient evidence, stale-only evidence, and provider failures use the verification fallback. |
| Corpus freshness | An unavailable or changed source could leave old facts in use without a visible freshness signal. | **Mitigated in the refresh flow; live freshness not verified here.** Refresh reports stale/failed sources, corpus health exposes refresh time, and retrieval excludes stale evidence by default. Scheduled production refresh remains gated until rollout acceptance. |

The four baseline labels above are the Milestone 1 failure items supplied for
this documentation; no separate failure-log file was present in the repository.
The “After” column reflects the implemented behavior and local test evidence,
not a claim that the official-source block or live freshness limitation is
resolved.

### Live prototype

Try the [GROWW HDFC Fund Facts prototype](https://groww-project-plum.vercel.app/).
