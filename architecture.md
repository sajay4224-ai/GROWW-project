# Mutual Fund FAQ RAG Architecture

## 1. Goal

Build a facts-only mutual fund FAQ assistant for five HDFC Direct-Growth schemes. The system must answer only from curated official documents, return at most three sentences, include exactly one citation, include an update date, and refuse advisory or comparison questions.

The product has three main components:

1. A FastAPI backend deployed to Railway.
2. A multi-thread web UI deployed to Vercel.
3. A GitHub Actions workflow that refreshes the scheme index once every 24 hours.

## 2. Implementation Principles

- Sources are restricted to HDFC AMC, AMFI, and SEBI.
- Groww URLs are used only as scheme discovery hints or reference links. They are not treated as source-of-truth evidence.
- Every answer must be traceable to one source document and one source URL.
- The generator must not infer facts that are absent from retrieved chunks.
- Performance numbers are not calculated or compared; performance questions redirect to the official HDFC factsheet.
- Do not collect or persist PAN/Aadhaar, account numbers, OTPs, email addresses, or phone numbers.
- Keep chat content temporary and avoid logging personal or sensitive text.

## 3. Reference Architecture

```text
HDFC / AMFI / SEBI official pages
          |
          v
GitHub Actions daily refresh
          |
          v
POST /internal/corpus/refresh
          |
          v
FastAPI ingestion worker
          |
          +--> content and metadata validation
          +--> HTML/PDF extraction
          +--> cleaning and chunking
          +--> embedding generation
          +--> versioned disk index
          |
          v
Railway persistent disk or external object storage

User browser
  |
  v
Vercel Next.js UI
  |
  | POST /api/chat
  v
FastAPI on Railway
  |
  +--> query classification
  +--> vector/keyword retrieval
  +--> source allowlist check
  +--> grounded Gemini request
  +--> citation and format validation
  |
  v
Gemini 3.5 Flash
```

The Vercel application should communicate with FastAPI through a server-side API route or approved CORS configuration. The browser must never receive the Gemini API key or other backend secrets.

## 4. Selected Schemes

The initial corpus index should include these HDFC schemes:

- HDFC Mid-Cap Fund - Direct Growth
- HDFC Small-Cap Fund - Direct Growth
- HDFC Large-Cap Fund - Direct Growth
- HDFC Silver ETF Fund of Fund - Direct Growth
- HDFC Multi-Cap Fund - Direct Growth

Scheme aliases should be normalized in `schemes.json`, for example “HDFC mid cap direct growth”, “mid cap fund”, and the Groww slug.

The Groww discovery links in the problem statement can help verify scheme names, but facts must come from official documents:

- [HDFC Mid-Cap Fund](https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth)
- [HDFC Small-Cap Fund](https://groww.in/mutual-funds/hdfc-small-cap-fund-direct-growth)
- [HDFC Large-Cap Fund](https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth)
- [HDFC Silver ETF Fund of Fund](https://groww.in/mutual-funds/hdfc-silver-etf-fof-direct-growth)
- [HDFC Multi-Cap Fund](https://groww.in/mutual-funds/hdfc-multi-cap-fund-direct-growth)

## 5. Repository Structure

```text
.
├── app/
│   ├── main.py
│   ├── api/
│   │   ├── chat.py
│   │   └── corpus.py
│   ├── rag/
│   │   ├── ingest.py
│   │   ├── embeddings.py
│   │   ├── retrieve.py
│   │   ├── prompt.py
│   │   └── validate.py
│   ├── models/
│   │   ├── chat.py
│   │   └── index.py
│   └── config.py
├── data/
│   ├── schemes.json
│   └── source_allowlist.json
├── scripts/
│   └── refresh_corpus.py
├── tests/
│   ├── test_retrieval.py
│   ├── test_refusals.py
│   └── test_response_format.py
├── web/
│   ├── app/
│   ├── components/
│   └── lib/
├── .github/workflows/refresh-corpus.yml
├── requirements.txt
├── railway.toml
└── README.md
```

This is a recommended layout; the implementation may use a monorepo or separate backend/frontend repositories.

## 6. FastAPI Backend

### 6.1 API Endpoints

#### `POST /api/chat`

Request:

```json
{
  "thread_id": "uuid",
  "question": "What is the expense ratio of HDFC Mid-Cap Fund?"
}
```

Response:

```json
{
  "thread_id": "uuid",
  "answer": "The direct-growth expense ratio is ... [Source](https://official-source.example)\n\nLast updated from sources: 2026-12-01",
  "mode": "answer",
  "source_url": "https://official-source.example"
}
```

#### `POST /internal/corpus/refresh`

Protected with a random bearer secret. It discovers new documents, rebuilds the index atomically, and returns a report:

```json
{
  "status": "ok",
  "documents_checked": 12,
  "documents_changed": 2,
  "chunks_indexed": 340,
  "index_version": "2026-12-01T03:00:00Z"
}
```

#### `GET /health`

Returns process health without exposing source or secret details.

#### `GET /health/corpus`

Returns the active index version, document count, and document staleness.

### 6.2 Backend Configuration

Use environment variables:

```text
GEMINI_API_KEY=
GEMINI_MODEL=gemini-3.5-flash
GEMINI_BASE_URL=https://generativelanguage.googleapis.com
CORPUS_REFRESH_SECRET=
ALLOWED_ORIGINS=https://project.vercel.app
ACTIVE_INDEX_PATH=/data/index
EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
LOG_LEVEL=INFO
```

Gemini 3.5 Flash is the configurable model name requested by the project. Before implementation, confirm model availability and API compatibility with the provider. If unavailable, preserve the Gemini API interface and configuration rather than silently changing providers.

## 7. Corpus and Index Refresh

### 7.1 Allowed Sources

Only add URLs whose domain belongs to the allowlist:

- `*.hdfcfund.com`
- `*.amfiindia.com`
- `*.sebi.gov.in`

All PDFs and pages must be HTTP 200 responses, have an official source hostname, and have a final URL in the allowlist after redirects. Reject Groww, blogs, aggregators, and redirected third-party domains.

### 7.2 Daily Refresh

Create `.github/workflows/refresh-corpus.yml` with:

- A UTC cron schedule every 24 hours.
- A manual `workflow_dispatch` trigger.
- A Railway backend URL stored as a GitHub Actions secret.
- A refresh bearer secret stored as a separate GitHub Actions secret.
- A timeout and retry policy.
- A step that verifies HTTP success.

The recommended schedule is `12:00 UTC` once per day. GitHub-hosted cron schedules can be delayed, so the workflow must be treated as best-effort rather than an exact-time guarantee.

Use this workflow as the implementation baseline:

```yaml
name: Refresh Mutual Fund Corpus

on:
  schedule:
    - cron: "0 12 * * *"
  workflow_dispatch:

permissions:
  contents: read

jobs:
  refresh:
    runs-on: ubuntu-latest
    timeout-minutes: 15

    steps:
      - name: Call Railway refresh endpoint
        env:
          REFRESH_URL: ${{ secrets.RAILWAY_CORPUS_REFRESH_URL }}
          REFRESH_SECRET: ${{ secrets.CORPUS_REFRESH_SECRET }}
        run: |
          if [ -z "$REFRESH_URL" ] || [ -z "$REFRESH_SECRET" ]; then
            echo "Missing refresh configuration secrets" >&2
            exit 1
          fi

          response_file="$(mktemp)"
          status="$(curl --fail-with-body --silent --show-error \
            --retry 3 --retry-delay 10 --retry-all-errors \
            --max-time 300 \
            -H "Authorization: Bearer ${REFRESH_SECRET}" \
            -H "Content-Type: application/json" \
            -X POST "${REFRESH_URL}" \
            -o "${response_file}" \
            -w "%{http_code}")"

          echo "HTTP status: ${status}"
          cat "${response_file}"
```

Do not place the refresh URL or secret directly in repository files.

### 7.3 Ingestion Steps

1. Read approved scheme and source metadata.
2. Fetch scheme factsheets, SID/KIM documents, exit-load pages, and relevant HDFC statements.
3. Fetch AMFI and SEBI educational or regulatory documents where required.
4. Resolve redirects and verify the final official hostname.
5. Extract text, preserving tables for expense ratios and load rules.
6. Reject documents that are empty, corrupt, or contain a login/paywall requirement.
7. Split text into approximately 400–700-character chunks with 50-character overlap.
8. Attach scheme, document title, publication date, source URL, document type, and extraction date to every chunk.
9. Generate embeddings.
10. Write the new index to a temporary directory.
11. Run integrity and source-allowlist checks.
12. Atomically promote the temporary index as the active version.
13. Record the refresh result and leave the previous index active if validation fails.

### 7.4 Updates and Factsheet Downloads

Refresh all five scheme indexes daily, but avoid unnecessary document rewrites when the source content and checksum are unchanged.

If a source is unavailable, report it in the refresh response and continue serving the last valid index. Mark stale facts prominently and refuse to answer when a known field is no longer safe to verify.

## 8. Embedding and Memory Strategy

Use a compact embedding model such as `sentence-transformers/all-MiniLM-L6-v2` with ONNX Runtime. The model and runtime should remain comfortably within a 512 MB Railway service when no large training framework or unused ML package is installed.

Implementation constraints:

- Do not install PyTorch-based model loading in the production image.
- Export or download the model into ONNX format during build.
- Keep model weight loading lazy so the health endpoint does not require initialization.
- Store the initial corpus locally or on Railway persistent disk.
- Use SQLite for chunk metadata and FTS5 for lexical fallback.
- Store embeddings as small binary blobs or use disk-backed vector search.
- For the five-scheme corpus, exact cosine search over a few thousand chunks is acceptable and avoids a memory-heavy separate vector database.
- Benchmark the deployed container under load and set Gunicorn/uvicorn worker count accordingly.

A lightweight embedding API option is also acceptable if it is reliable and avoids memory pressure. The embedding provider must use no third-party source data and must not make document content public outside the approved API flow.

## 9. Retrieval Pipeline

For every question:

1. Classify the request as factual, educational, advisory, comparison, performance, sensitive, or out-of-scope.
2. Normalize scheme names and resolve aliases.
3. If a scheme is named, filter retrieval to that scheme.
4. Generate a query embedding.
5. Run semantic retrieval for the top 8 chunks.
6. Run keyword retrieval for exact terms such as “expense ratio”, “exit load”, and “lock-in”.
7. Deduplicate chunks and rank by scheme match, document type, publication date, and semantic relevance.
8. Select at most 5 supporting chunks.
9. Require all selected evidence to pass the source allowlist.
10. Send only these chunks and a constrained system prompt to Gemini.
11. Validate the output before returning it.

For ambiguous scheme references, ask a single clarification question. Do not guess the intended scheme.

## 10. Gemini Integration

Use the Gemini SDK or REST API configured through `GEMINI_API_KEY`, `GEMINI_MODEL`, and `GEMINI_BASE_URL`.

The system prompt must require:

- Facts only.
- No investment advice or recommendations.
- No performance calculations or comparisons.
- Use only supplied retrieved chunks.
- State when the evidence is insufficient.
- A maximum of three sentences.
- Exactly one markdown source link.
- The exact footer:

```text
Last updated from sources: <date>
```

Set low generation temperature, for example `0.1`, and a small output token limit. Retries can use exponential backoff, but repeated Gemini failures must return a factual fallback rather than ungrounded generated text.

### Grounding Fallback

If retrieval confidence is low or no approved source is found:

```text
I could not verify that detail in the official HDFC, AMFI, or SEBI sources available to this system.
```

The response should still include one relevant educational or official source link and the required update footer.

## 11. Refusal Rules

Advisory or comparison queries must be refused without an attempted answer.

Examples:

- “Should I invest in this fund?”
- “Which fund is better?”
- “Is this fund safe?”
- “When should I sell?”
- “How much will it return?”

A refusal should:

1. Be polite.
2. State that the assistant only provides factual, source-backed information.
3. Offer an official educational resource, such as AMFI or SEBI.
4. Include exactly one educational citation link.
5. Include the last-updated footer.

Advisory requests must not receive investment rankings, fund recommendations, or relative judgments.

Performance requests must return the official HDFC factsheet or scheme factsheet link rather than a comparison or calculated return.

## 12. Response Validation

Before returning text:

- Reject a response with more than three sentences, excluding the footer.
- Require exactly one HTTP source citation.
- Reject citations whose domain is not allowlisted.
- Reject unsupported comparative or recommendation language.
- Reject advisories, guarantees, and return projections.
- Require the exact update footer.
- Normalize `Unknown` or unavailable values to “not available”, never to zero or a guessed estimate.
- Preserve the source link and update date in the structured response object as well as the text.

Recommended prohibited phrase patterns include “you should”, “I recommend”, “best fund”, “guaranteed”, “I predict”, “buy”, “sell”, and “outperform”.

## 13. Multi-Thread UI

The Vercel UI should provide multiple independent conversations in the same browser.

Recommended UI features:

- Sidebar with thread list.
- New-thread action.
- Rename and delete thread actions.
- One active selected thread.
- Example questions:
  - “What is the expense ratio of HDFC Mid-Cap Fund?”
  - “What is the exit load of HDFC Small-Cap Fund?”
  - “What is the ELSS lock-in period?”
- Persistent visible disclaimer: `Facts-only. No investment advice.`
- Welcome message when the thread list is empty.
- Loading, empty, source unavailable, and refresh stale states.
- Source-link preview and last-updated date below each answer.

For thread privacy, store only a thread ID and non-sensitive thread metadata locally. Do not store PAN/Aadhaar or account details. If backend chat history is enabled, add explicit retention and deletion controls. A simpler initial implementation can keep each conversation in browser memory and send only the current question and thread ID to the backend.

### UI State Model

```ts
type Thread = {
  id: string;
  title: string;
  messages: Message[];
  updatedAt: string;
};

type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  sourceUrl?: string;
  lastUpdated?: string;
};
```

The UI must not expose the backend service URL, API key, or refresh secret.

## 14. Deployment

### 14.1 FastAPI on Railway

Create `Dockerfile` or `railway.toml` with:

- Python slim base image.
- Gunicorn and Uvicorn workers only as needed.
- One uvicorn worker initially.
- ONNX Runtime and a compact embedding model.
- Persistent volume mounted at `/data`.
- Health check at `/health`.
- Secrets provided through Railway environment variables.
- A memory limit and startup command matching the free-tier 512 MB constraint.

Use an asynchronous refresh lock so concurrent refresh requests cannot start multiple rebuild jobs. The refresh endpoint should return quickly or run one bounded background task with a lock.

### 14.2 Next.js on Vercel

Configure:

```text
NEXT_PUBLIC_API_URL not to be used for secrets
API_PROXY_URL=https://backend.example.up.railway.app
ALLOWED_ORIGIN=https://frontend.vercel.app
```

Use a server-side proxy route so the frontend never sends the backend secret. Configure Vercel environment variables separately for preview and production.

### 14.3 Scheduled Refresh

GitHub Actions calls the protected Railway refresh endpoint. No source crawler credentials are needed for public documents.

Fallback options:

- An in-app FastAPI scheduler is appropriate for a continuously running container.
- GitHub Actions is preferred when refresh execution is better separated from user traffic and the repository already provides CI/CD automation.

GitHub Actions is the selected approach for this architecture.

## 15. Observability

Log structured events for:

- Request mode.
- Retriever result count.
- Selected source domains.
- Index version.
- Gemini latency.
- Validation failure type.
- Refresh success and failure.
- Corpus age.

Never log request text containing sensitive values or API keys.

Expose only aggregate operational metrics unless a privacy review approves otherwise.

## 16. Testing Strategy

### Unit Tests

- Scheme alias normalization.
- Source-host allowlist checks.
- Redirect validation.
- Chunk metadata completeness.
- Exactly-one-citation validation.
- Three-sentence limit.
- Required update footer.
- Refusal classification.
- No return calculations or comparisons.

### Retrieval Tests

Create fixed questions and expected source documents:

- Expense ratio.
- Exit load.
- Minimum SIP.
- ELSS lock-in.
- Riskometer.
- Benchmark index.
- Statement download process.

Require that the expected official source domain appears in the retrieval set.

### Integration Tests

- Refresh endpoint authentication.
- Atomic index promotion.
- Gemini API request and response parsing.
- Stale index behavior.
- Source unavailable behavior.
- Thread isolation in the UI.

### Test Fixtures

Use copied/public official factsheet text and HTML fixtures. Tests must not depend on live websites or real personal account data.

## 17. Security

- Store Gemini, Railway, and refresh credentials only as secrets.
- Rotate the refresh secret independently from the Gemini key.
- Use constant-time bearer-secret comparison.
- Rate-limit chat endpoints by IP or another privacy-safe mechanism.
- Restrict CORS to the Vercel domains.
- Validate URL schemes and hosts before network fetches.
- Add SSRF protection by rejecting private IPs and non-HTTP protocols.
- Set request size limits.
- Escape and sanitize rendered markdown.
- Pin Docker and Python dependencies.
- Run containers as a non-root user.
- Return generic failures for internal exceptions.

## 18. Deployment Checklist

1. Create the official-source allowlist.
2. Add HDFC, AMFI, and SEBI source URLs for all five schemes.
3. Implement ingestion and atomic index promotion.
4. Implement compact ONNX embeddings.
5. Build retrieval and scheme filtering.
6. Implement Gemini response generation.
7. Add output validation and refusal logic.
8. Build FastAPI endpoints and health checks.
9. Build the multi-thread Vercel UI.
10. Configure Railway secrets and persistent volume.
11. Configure Vercel environment variables and API proxy.
12. Create the GitHub Actions workflow.
13. Add GitHub Actions secrets.
14. Run a manual refresh.
15. Verify corpus health and answer accuracy.
16. Run focused tests.
17. Deploy to production.
18. Review logs for sensitive or unsupported content.
19. Monitor index age and refresh failures.

## 19. Success Criteria

The implementation is complete when:

- Each answer retrieves evidence from an official source.
- The response has no more than three sentences before the footer.
- The response contains exactly one valid citation.
- The response includes `Last updated from sources: <date>`.
- Advisory and comparison questions receive a refusal.
- Performance requests link to an official factsheet without calculated or comparative results.
- The system refuses unverifiable questions instead of hallucinating.
- All five HDFC schemes are represented in the daily index.
- The refresh workflow runs successfully every 24 hours.
- The backend runs within the Railway 512 MB memory constraint.
- The Vercel UI supports separate threads, with the disclaimer visible.
- The README explains setup, architecture, limitations, and source maintenance.
