# Implementation Plan: Facts-Only Mutual Fund FAQ RAG

## 1. Project Outcome

Build and deploy a facts-only Retrieval-Augmented Generation assistant for five HDFC Direct-Growth mutual fund schemes. The application must:

- Retrieve evidence only from HDFC AMC, AMFI, and SEBI.
- Refuse investment advice, recommendations, and comparisons.
- Answer factual questions in no more than three sentences.
- Include exactly one official source link and `Last updated from sources: <date>`.
- Provide a responsive multi-thread interface.
- Refresh the HDFC scheme index every 24 hours.
- Run the FastAPI backend on Railway.
- Deploy the frontend on Vercel.
- Fit the embedding and retrieval stack within 512 MB RAM.

## 2. Delivery Assumptions

- The first implementation is a monorepo containing the FastAPI backend and Next.js frontend.
- The initial corpus has five HDFC schemes.
- Official factsheets, SID/KIM documents, AMFI documents, and SEBI documents are public and downloadable.
- Groww is allowlisted only for the five configured HDFC scheme pages and six scheme attributes; AMFI/SEBI remain supporting sources. This user-directed source-policy exception supersedes the earlier official-only assumption for scheme attributes.
- GitHub Actions is the selected scheduler.
- The backend is protected with HTTPS and secret environment variables.
- No user personal or financial identifiers are collected.

Before coding, verify that the configured Gemini model is available through `https://generativelanguage.googleapis.com` and the selected SDK/API version. Preserve a provider-neutral interface so model configuration can be corrected without changing the RAG pipeline.

### Phase-wise delivery plan

Deliver the work in the following order. A phase is complete only when its exit gate passes; later phases may build on its documented outputs but must not bypass a failed safety, evidence, or quality gate. There are no calendar estimates here because team size and availability are not specified.

| Phase | Outcome and principal work | Depends on | Exit gate |
|---|---|---|---|
| 1. Scope, repository, and service contract | Confirm supported questions, sources, schemes, model/API availability, environment configuration, repository layout, FastAPI routes, request/response models, and security/privacy baseline. Detailed work: Sections 3–4 and 10. | None | A reviewed source/scheme manifest and API contract exist; secrets are environment-only; health and chat models are defined; unsupported/advisory/performance behavior is agreed. |
| 2. Corpus acquisition and content engineering | Fetch only allowlisted sources; extract HTML/PDF with traceable structure; inspect and approve extracted data before chunking; implement semantic chunking, table preservation, metadata, deduplication, and chunk-quality fixtures. Detailed work: Section 5, Steps 6–8. | Phase 1 | Representative official fixtures pass provenance, extraction, structure, and table-quality checks before chunking; malformed or ambiguous table facts are excluded; chunk sizing/overlap/token-limit tests pass. |
| 3. Embeddings, index, and refresh lifecycle | Generate compact ONNX embeddings; build SQLite/FTS5 and exact vector search, candidate-index validation, atomic promotion, stale-source reporting, and corpus health. Detailed work: Section 5, Step 9 and Section 6, Steps 10–12. | Phase 2 | A clean candidate index passes integrity/coverage/search checks and promotes atomically; forced failure preserves the active index; stale sources are visible to health and retrieval. |
| 4. Policy routing and grounded answer pipeline | Normalize and classify each current question; route refusals, performance, sensitive/out-of-scope, and clarification paths; implement hybrid retrieval, Gemini grounding, fallback, citation/format validation. Detailed work: Sections 7–9, Steps 13–22. | Phases 1 and 3 | Fixed tests prove policy exits happen before retrieval where required; factual answers use only current-question evidence; every response mode passes citation/footer/sentence validation or returns a safe explicit error/fallback. |
| 5. Browser experience and API proxy | Build independent multi-thread UI state, disclaimer, loading/error/stale states, safe citation rendering, and server-side proxy; keep thread messages in browser memory and send only the current question plus thread ID. Detailed work: Section 11, Steps 25–28; privacy constraints in Section 10. | Phase 1; chat response contract from Phase 4 | Browser smoke tests show thread isolation, safe link rendering, visible disclaimer, working proxy, and no exposed backend/provider secrets or server-side chat history. |
| 6. Scheduled refresh and deployment foundations | Automate and test daily/manual refresh in staging through GitHub Actions; deploy FastAPI with persistent storage to Railway and Next.js to Vercel preview/staging; configure secrets, health checks, CORS/proxy, resource limits, and observability. Enable the production schedule only during Phase 8 rollout. Detailed work: Sections 12–14, Steps 29–36. | Phases 3–5 | Manual refresh and staging workflow report HTTP/result status; staging health endpoints work; smoke query is grounded; service meets memory target and frontend secrets remain server-side. |
| 7. Integrated verification and acceptance | Run unit, retrieval, integration, and browser tests; verify all five schemes, policy cases, response format, freshness, refresh rollback, and resource constraints. Detailed work: Section 15 and Sections 17–18. | Phases 1–6 | The acceptance matrix passes with fixture-backed evidence; no blocking quality/security failures remain; any live-source or model limitations are documented rather than hidden. |
| 8. Operations handoff and production rollout | Complete setup/operations documentation, promote the accepted staging build in a controlled order, trigger a manual corpus refresh, monitor freshness/failures, and record known limitations. Detailed work: Section 16 and Section 17 rollout checklist. | Phase 7 | README and runbook reflect deployed behavior; production deployment passes health, refresh, API, and browser smoke checks; monitoring ownership and failure response are clear. |

#### Cross-phase dependency gates

1. Do not embed or index content until its final URL and source host pass the allowlist check.
2. Do not promote an index until chunk metadata, scheme coverage, source integrity, and retrieval smoke tests pass.
3. Do not call Gemini for advisory/comparison or performance routes, ambiguous scheme questions, or insufficient evidence.
4. Do not expose a generated response until grounding, allowed citation, sentence limit, and exact update-footer validation pass.
5. Do not launch the frontend against production until the backend contract and server-side proxy have passed smoke tests.
6. Do not declare production ready until the refresh failure path is proven to preserve the last valid index and stale facts are handled safely.

## 3. Phase 1 — Repository Setup

### Step 1: Create the workspace structure

Create:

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

Add:

- `requirements.txt`
- `.env.example`
- `.gitignore`
- `Dockerfile`
- `railway.toml`
- `README.md`
- `data/schemes.json`
- `data/source_allowlist.json`

Do not commit API keys, refresh secrets, generated indexes, or personal data.

### Step 2: Define source configuration

Add the five scheme entries to `data/schemes.json`:

- HDFC Mid-Cap Fund - Direct Growth
- HDFC Small-Cap Fund - Direct Growth
- HDFC Large-Cap Fund - Direct Growth
- HDFC Silver ETF Fund of Fund - Direct Growth
- HDFC Multi-Cap Fund - Direct Growth

For each scheme, record:

- Canonical name
- Search aliases
- Groww discovery URL
- HDFC official source URLs
- Scheme factsheet URL
- Expected factsheet/document refresh frequency

Add allowed domains to `data/source_allowlist.json`:

- HDFC AMC
- AMFI
- SEBI

### Step 3: Set environment variables

Configure local and deployed values:

```text
GEMINI_API_KEY
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_BASE_URL=https://generativelanguage.googleapis.com
CORPUS_REFRESH_SECRET
ALLOWED_ORIGINS
ACTIVE_INDEX_PATH=/data/index
EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
LOG_LEVEL=INFO
```

Use distinct preview and production Vercel environment settings.

## 4. Phase 1 — Backend Foundation

### Step 4: Create the FastAPI application

Create `app/main.py` and register:

- `POST /api/chat`
- `POST /internal/corpus/refresh`
- `GET /health`
- `GET /health/corpus`

Add:

- CORS middleware restricted to approved Vercel origins.
- JSON request validation.
- Request-size limits.
- Constant-time bearer-token validation.
- Structured logging.
- Generic internal-error responses.
- Startup loading of the active corpus index.

### Step 5: Define request and response models

Create Pydantic models for:

- Chat request
- Chat response
- Refresh response
- Index health
- Corpus document metadata
- Retrieved chunk metadata

The chat response should include:

- Thread ID
- Answer text
- Mode: `answer`, `refusal`, `clarification`, or `fallback`
- One source URL
- Last-updated date

## 5. Phase 2 — Corpus and Source Ingestion

### Step 6: Build source discovery

Create `scripts/refresh_corpus.py` or `app/rag/ingest.py` to:

1. Read approved scheme metadata.
2. Fetch HDFC factsheets and SID/KIM documents.
3. Fetch required AMFI and SEBI documents.
4. Reject URLs outside the allowlist.
5. Resolve redirects and verify the final hostname.
6. Reject private, loopback, link-local, and non-HTTPS targets.
7. Require an HTTP success response.
8. Record status codes, source URLs, and fetch failures.

Fetch only the five configured Groww scheme pages for the six configured scheme attributes. Never crawl unrestricted Groww pages or use other blogs/aggregators as factual evidence.

### Step 7: Extract document content

Support:

- HTML pages
- PDF documents
- Text documents if added by the allowlist

For each document:

- Extract text.
- Preserve table structure where possible.
- Remove navigation and repeated boilerplate.
- Normalize whitespace.
- Preserve document title and source URL.
- Capture the publication or effective date.
- Capture the extraction date.
- Reject empty or corrupted content.

PDF parsing must handle tables for expense ratios and exit-load information without losing values.

### Step 7.1: Inspect extracted data before chunking

Treat pre-chunk inspection as a required quality gate, not as optional spot-checking. Inspect each changed or newly fetched document after extraction and before it enters the chunker. Reuse an approved extraction only when its source checksum is unchanged.

For each document, produce a compact inspection report containing:

- Canonical source URL, final redirected URL/host, source allowlist result, document checksum, title, type, and detected scheme or shared educational scope.
- HTTP/fetch status, content type, PDF page count where applicable, extracted page/block counts, total extracted text length, empty-page count, and extraction warnings.
- Detected headings and their order, paragraph/list/table counts, publication/effective dates, and page/section provenance.
- Duplicate/repeated boilerplate indicators, replacement-character or encoding issues, suspiciously repeated text, OCR noise, and unusually sparse pages.
- Tables with captions, headers, row counts, units, footnotes, and any cells/rows whose extraction or header association is uncertain.

Run automated checks before approval:

1. Confirm the final URL remains on an approved official host and the extracted document identity matches the configured source.
2. Reject corrupt, empty, login-gated, or unexpectedly short documents; flag a large discrepancy between page count and extracted content for review.
3. Check that page order and heading hierarchy are plausible, text is readable, and critical scheme/date/plan/option labels have not been lost.
4. Detect repeated headers/footers and boilerplate without removing meaningful warnings, definitions, or legal qualifiers.
5. Check every answer-relevant table for aligned headers and rows, units, date/applicability labels, and footnote references.
6. Compare extracted text against the source rendering for every new or changed factsheet/SID/KIM table that contains answerable numeric facts. Mark ambiguous values as unapproved rather than guessing or silently repairing them.

Keep the inspection artifact internal to the refresh/index build; do not expose raw documents through health endpoints or log full extracted content. Store structured warnings and review status with the document record. Documents with failed provenance, extraction integrity, or unresolved answer-critical table issues must be quarantined from indexing. The refresh may continue with other valid sources, but the incomplete/ambiguous document must remain visible as failed or stale and must not be used to answer affected facts.

Only documents that pass inspection proceed to chunk construction in Step 8. Add fixture tests for extraction anomalies (empty pages, repeated headers, malformed table columns, missing footnotes, and wrong document dates) and assert that they are flagged or quarantined before any chunks are emitted.

### Step 8: Chunk the documents

Build a structure-aware chunker for the small but semi-structured HDFC, AMFI, and SEBI corpus. Chunk each document independently; never combine schemes, documents, or unrelated sections in one chunk.

#### 8.1 Preserve source structure before splitting

Convert each extracted document into an ordered sequence of typed blocks before chunking:

- Document title and document type.
- Page number and section/subsection headings.
- Paragraphs and sentence boundaries.
- Lists, keeping a lead-in sentence with its associated bullets.
- Tables as a caption, column headers, complete rows, and applicable footnotes.

Remove repeated navigation, headers/footers, and boilerplate only when confidently identified. Keep meaningful qualifications such as “Direct Plan”, “Regular Plan”, “Growth”, “IDCW”, investor category, effective date, and footnotes attached to the fact they qualify. Do not repair, infer, calculate, or silently normalize source values during extraction.

#### 8.2 Apply bounded, semantic chunk sizing

- Target **400–700 characters of source content** per chunk, with a **50-character overlap** between adjacent prose chunks where a natural boundary permits, as specified by the architecture. Measure the complete embedding input, including its context prefix, against the model's tokenizer limit.
- Prefer boundaries in this order: section/subsection, paragraph, sentence, then phrase. Never split a sentence simply to hit the target if a nearby natural boundary is available.
- Treat 400–700 characters as a target, not a reason to break a semantic unit. Keep a short complete definition, list item, or table row intact even if it is smaller; an atomic record may exceed 700 characters, but never exceed the embedding model's actual tokenizer/input limit.
- Enforce the embedding model's actual tokenizer/input limit in addition to the character target. Split long prose at sentence boundaries and apply the 50-character overlap without crossing a section boundary. If a single sentence exceeds the limit, split at a clause/phrase boundary. If a table row exceeds the limit, split only at a safe cell boundary while repeating the relevant headers and row key; flag it if the relationship cannot be preserved.
- Do not carry overlap across documents, sections, table boundaries, or scheme boundaries. Keep overlap on a natural boundary without cutting a word. For tables, repeat the caption and column headers with each row group instead of applying prose overlap.
- Group adjacent short paragraphs or table rows only when they share the same heading and applicability. Aim for 400–700 characters per group where possible.

#### 8.3 Preserve table facts as retrievable units

Represent table content so a retrieved chunk is understandable without neighboring chunks:

- Repeat the table caption, column names, units, and relevant plan/option qualifiers in each row group.
- Keep each complete row and its footnote markers together. Keep footnote text with the relevant row group, or in a separate chunk that explicitly identifies the table and marker.
- Preserve the source's labels and number formatting. Do not calculate derived values or merge values from different dates, plans, or schemes.
- If extraction cannot reliably associate cells with headers, flag the table for review and do not index ambiguous numeric facts as answerable evidence.

For example, a row should retain its source heading and labels, such as `Exit load | Investor category | Charge | Applicable period`, rather than embedding a detached value like `1%`.

#### 8.4 Attach metadata, stable IDs, and deduplication

Store metadata separately from chunk text and include a concise context prefix in the text sent to the embedding model:

```text
Scheme: <canonical scheme or shared educational scope>
Document: <title> | Type: <factsheet/SID/KIM/AMFI/SEBI>
Section: <heading path> | Effective/published: <date or unknown>
Content: <faithful extracted text>
```

Attach to every chunk:

- One scheme ID, or an explicit shared/educational scope.
- Canonical scheme name when applicable.
- Document ID, title, type, and source URL.
- Publication/effective date and extraction date.
- Section heading path, page number when available, and chunk sequence.
- Content checksum and index version.

Derive stable document and chunk IDs from the canonical source URL, document checksum, section/page location, and normalized content. Deduplicate only exact normalized duplicates; do not merge similar text if its source date, scheme, plan, option, or applicability differs. When the fetched checksum is unchanged, reuse the existing extraction, chunks, and embeddings rather than rewriting them.

#### 8.5 Validate chunk quality before embedding

Reject or flag chunks that:

- Are empty, boilerplate-only, or missing required source metadata.
- Mix facts from different schemes, documents, sections, or effective dates.
- Contain a table value without its row labels, headers, units, or qualifiers.
- Exceed the embedding model's token limit after safe splitting.
- Lose source/page/section traceability.

Record counts for extracted blocks, accepted chunks, duplicat 1 . i

.e chunks, rejected chunks, and oversized atomic chunks in the refresh report. Add deterministic fixtures for prose overlap, section boundaries, lists, multi-page tables, footnotes, and malformed tables. Verify that every chunk can be traced to exactly one source document and URL before it is embedded.

### Step 9: Generate embeddings

Select a compact embedding implementation that is available during deployment.

Recommended approach:

- Export `sentence-transformers/all-MiniLM-L6-v2` to ONNX.
- Load through ONNX Runtime.
- Keep inference lazy and bounded.
- Normalize embeddings.
- Do not load a PyTorch training stack in production.

For local development, allow a provider dependency to be optional. The deployed image must meet the 512 MB Railway memory limit. Benchmark model startup and a few sequential questions before production deployment.

## 6. Phase 3 — Index Storage and Atomic Refresh l :

### Step 10: Build the disk index

Store:

- Chunk text
- Chunk metadata
- Embeddings
- Scheme aliases
- Index version
- Document checksums
- Refresh timestamp

Use this lightweight layout:

- SQLite as the source of truth for chunk text and metadata, using FTS5 for lexical search.
- Store normalized embeddings as compact binary vectors alongside chunk IDs; use exact cosine similarity over the small five-scheme corpus.
- Keep each versioned index under `/data`; build a candidate in temporary storage and promote it atomically only after validation.

Do not introduce a memory-heavy standalone vector database. Keep the active version, document checksums, refresh timestamp, and stale/failed-source state discoverable through `GET /health/corpus`, without exposing raw source text or secrets.

### Step 11: Rebuild atomically

During refresh:

1. Acquire an async refresh lock.
2. Load approved scheme/source metadata and fetch only allowlisted Groww scheme pages plus AMFI/SEBI supporting URLs; validate final redirect hosts.
3. Reuse unchanged documents by checksum. If an individual source is unavailable, report it and retain its last known-good content with stale status rather than deleting it or replacing it with partial content.
4. Build a candidate index in temporary storage, including embeddings, metadata, source status, and index version.
5. Validate source domains, required metadata, scheme coverage, chunk integrity, and retrieval smoke tests.
6. Atomically promote the candidate only after all required checks pass; otherwise leave the active index unchanged.
7. Return counts for checked/changed documents and indexed chunks, index version, and source failures.

If validation fails:

- Keep the previous index active.
- Log the failing document or validation.
- Return a non-success refresh status.
- Do not silently replace good evidence with partial content.
- Expose stale-source status to health checks and make query handling refuse facts that cannot be safely re-verified.

Use `POST /internal/corpus/refresh` for this operation.

### Step 12: Implement index health

Expose `GET /health/corpus` with:

- Active index version
- Document count
- Chunk count
- Last refresh time
- Scheme coverage
- Count of stale or failed sources

Do not expose secret values or raw internal document text.

## 7. Phase 4 — Retrieval Implementation

### Step 13: Normalize user questions

Implement:

- Scheme-name canonicalization.
- Alias matching.
- Whitespace and punctuation normalization.
- Clarification detection.
- Short-query handling.

Examples of aliases to map:

- HDFC mid cap
- HDFC mid-cap fund direct growth
- Small-cap fund
- Large-cap fund
- Silver ETF FOF
- Multi-cap fund

If no scheme can be identified for a scheme-specific question, ask one brief clarification. Do not guess.

### Step 14: Classify the query

Classify questions into:

- Factual
- Educational
- Advisory
- Comparison
- Performance
- Sensitive
- Out-of-scope

Advisory and comparison questions must terminate in refusal handling before retrieval or generation.

Performance questions must terminate before retrieval/generation and return the named scheme's official HDFC factsheet link without return figures or calculations. Sensitive or out-of-scope requests must take a safe scoped response path and must not be persisted or logged as raw text.

For factual or educational requests, proceed to scheme resolution. If a scheme-specific question has an ambiguous scheme reference, ask one clarification question and stop; do not guess.

### Step 15: Retrieve evidence

For factual queries:

1. Generate the query embedding.
2. Run semantic retrieval for the top eight chunks and lexical retrieval for exact facts/terms such as “expense ratio”, “exit load”, “lock-in”, “riskometer”, and “benchmark”.
3. If a scheme is identified, apply a hard `scheme_id` filter to both searches before merging; a high semantic score from another scheme must never satisfy the request. Merge and deduplicate the filtered results.
4. Rank by semantic and lexical relevance, document type, and publication date/freshness; use scheme match as a filter, not as a soft boost.
5. Select at most five supporting chunks and require every selected source host to pass the allowlist.

Use a minimum confidence threshold and test it against positive and near-miss retrieval fixtures. The initial implementation uses 0.55 as a conservative starting point, not a fully calibrated production threshold; recalibrate it as representative approved corpus coverage grows. Do not send weak, stale-for-the-request, or mismatched evidence to Gemini. Retrieve against the current question and approved index only; `thread_id` separates UI conversations but prior thread messages are not evidence.

### Step 16: Handle no evidence

When retrieval is weak or empty:

- Do not generate an answer.
- Return the exact verification fallback: `I could not verify that detail in the official HDFC, AMFI, or SEBI sources available to this system.`
- Include one relevant official educational or scheme source link.
- Include the update footer.

When a scheme-specific fact is unavailable, do not infer a value from a similar scheme.

## 8. Phase 4 — Gemini Integration

### Step 17: Build the Gemini client

Create `app/rag/gemini.py` or an equivalent module that:

- Reads `GEMINI_API_KEY`.
- Uses `GEMINI_MODEL=gemini-3.5-flash-lite`.
- Uses `GEMINI_BASE_URL=https://generativelanguage.googleapis.com`.
- Sends only the current question and approved retrieved chunks as evidence; never include prior chat messages as factual context.
- Uses a small token limit.
- Uses low temperature, for example `0.1`.
- Implements bounded retries and timeout handling.

Verify the actual Gemini REST/SDK endpoint format before deployment because provider endpoint conventions can change.

### Step 18: Create the grounding prompt

The system prompt must require:

- Facts only.
- Evidence exclusively from supplied chunks.
- No advice or recommendations.
- No performance calculations or comparisons.
- No extrapolation or inference.
- Maximum three sentences.
- Exactly one markdown citation link to an allowlisted source.
- The exact footer `Last updated from sources: <date>`.

The user prompt should include only the normalized question and labeled evidence chunks with source metadata.

### Step 19: Implement refusal generation

Refusals must:

- Be polite.
- State the facts-only limitation.
- Link to a relevant AMFI or SEBI educational page.
- Include exactly one citation.
- Include the update footer.

Handle known advisory and comparison patterns before retrieval, with deterministic refusal text and one official AMFI/SEBI educational citation. Do not call Gemini on these policy routes.

### Step 20: Implement performance handling

For performance queries:

- Do not retrieve return values.
- Do not calculate CAGR or relative performance.
- Return the official HDFC factsheet link for the named scheme, with one citation and the required update footer.

## 9. Phase 4 — Response Validation

### Step 21: Validate all responses

Before returning any answer, including deterministic refusal, clarification, factsheet, and fallback paths:

- Count answer sentences and enforce a maximum of three, excluding the exact update footer.
- Require exactly one HTTP(S) markdown citation.
- Verify the citation host against the source allowlist.
- Require the exact update footer.
- Reject unsupported comparative language.
- Reject recommendation language.
- Reject guaranteed, projected, or predicted return claims.
- Reject unknown values presented as numeric facts.
- Require every factual claim in a generated answer to correspond to the retrieved evidence. Clarification questions must not invent a fact; policy responses must use their configured official citations.

Use structured metadata separately from the rendered answer.

### Step 22: Implement fallback responses

For:

- Insufficient retrieval
- Gemini timeout
- Gemini API failure
- Output validation failure

Return the allowed fallback text and a relevant official source. Do not hide failures behind plausible generated content.

## 10. Phase 1 Baseline and Ongoing — Privacy and Security

### Step 23: Add privacy controls

Do not collect or persist:

- PAN or Aadhaar
- Account numbers
- OTPs
- Email addresses
- Phone numbers

Do not log complete questions or answers when they may contain personal data.

If browser thread history is persisted:

- Store only thread IDs and non-sensitive question summaries.
- Add a delete-all action.
- Add a retention period.
- Label the storage behavior clearly.

For the initial implementation, keep message history in browser memory and send only the current question and `thread_id` to FastAPI. Do not send prior thread messages as retrieval context or persist them on the backend.

### Step 24: Harden the backend

Add:

- Secret environment variables.
- Rate limiting.
- CORS restrictions.
- Request size limits.
- URL validation.
- Redirect-host validation.
- SSRF protection.
- Dependency pinning.
- Non-root Docker execution.
- Timeout controls for fetch and generation calls.
- Generic API error responses.

## 11. Phase 5 — Multi-Thread Frontend

### Step 25: Create the Next.js application

Create:

- Welcome state
- Thread sidebar
- Thread creation
- Thread rename
- Thread deletion
- Thread selection
- Message list
- Loading state
- Source citation display
- Update-date display
- Disclaimer banner

Add three example questions:

- Expense ratio of HDFC Mid-Cap Fund
- Exit load of HDFC Small-Cap Fund
- ELSS lock-in period

The visible disclaimer must read:

```text
Facts-only. No investment advice.
```

### Step 26: Define frontend state

Use:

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

Keep thread state isolated. Use unique thread IDs and do not mix messages by route or index.

### Step 27: Proxy chat requests

Create a Next.js server route that calls FastAPI.

The browser must not:

- Receive the Gemini key.
- Receive the refresh secret.
- Directly call the protected refresh endpoint.
- Need to know internal Railway API credentials.

Configure `ALLOWED_ORIGINS` separately for preview and production domains.

### Step 28: Render responses safely

- Render markdown safely.
- Sanitize links.
- Open source links in a new tab with safe link attributes.
- Render only the backend-provided source URL.
- Show stale-index warnings.
- Provide copy and retry actions if desired.

Do not accept raw HTML from Gemini.

### Phase 5 edge-case scenario: concurrent replies across threads

**Automated check:** `web/components/chat-experience.test.tsx` holds both
`/api/chat` responses pending and completes them in reverse order.

1. In conversation A, submit a question and leave its request pending.
2. Create or select conversation B, submit a different question, and leave that
   request pending too.
3. Let B's response complete first, then let A's response complete.
4. Select each conversation and inspect its messages and loading state.

**Expected:** Each assistant reply appears only in the conversation whose
`thread_id` was sent with that request, regardless of completion order. Neither
conversation displays the other one's question or answer, and both loading
indicators clear after their respective requests finish.

## 12. Phase 6 — GitHub Actions Scheduler

### Step 29: Configure the refresh workflow

Ensure `.github/workflows/refresh-corpus.yml` includes:

- A UTC cron at `12:00` daily.
- `workflow_dispatch` for manual refresh.
- A 15-minute job timeout.
- Three retries in the curl call.
- Bearer authentication.
- Secret validation.
- HTTP status reporting.

The workflow should call the Railway endpoint:

```text
POST /internal/corpus/refresh
Authorization: Bearer <CORPUS_REFRESH_SECRET>
```

### Step 30: Add GitHub Actions secrets

Add:

- `RAILWAY_CORPUS_REFRESH_URL`
- `CORPUS_REFRESH_SECRET`

Values must not be visible in workflow YAML or logs.

### Step 31: Monitor refresh results

Add refresh health notification options:

- GitHub Actions red failure status.
- Corpus-health timestamp.
- Last document failure report.
- Stale-index alert after a configurable threshold.

GitHub cron delays are possible, so show refresh freshness rather than guaranteeing exact execution timing.

## 13. Phase 6 — Railway Deployment

### Step 32: Prepare the backend image

Create `Dockerfile` with:

- Python slim image
- Pinned package versions
- ONNX Runtime
- Compact embedding assets
- Non-root process
- `/data` persistent volume mount
- `/health` health check

Keep the startup command lightweight.

### Step 33: Configure Railway

Set:

- RAM target below 512 MB
- Persistent volume
- Production secrets
- Allowed-origin configuration
- Public health endpoint
- Protected refresh endpoint

Start with one Uvicorn worker and scale workers only after memory testing.

### Step 34: Validate Railway startup

Before frontend staging deployment:

1. Deploy the backend.
2. Check `/health`.
3. Call `/health/corpus`.
4. Trigger one manual refresh.
5. Run a known expense-ratio query.
6. Verify source domain and footer.
7. Check memory peak and startup time.

## 14. Phase 6 — Vercel Deployment

### Step 35: Deploy the frontend to preview/staging

Configure:

- Production and preview domains.
- Server-side API proxy URL.
- CORS compatibility.
- Secure environment variables.
- Build-time settings.

Do not expose secrets through `NEXT_PUBLIC_*` variables.

### Step 36: Run browser smoke tests

Verify:

- Welcome message appears.
- Three examples are visible.
- Disclaimer remains visible.
- Threads remain independent.
- Chat works across page navigation.
- Source links open safely.
- Mobile layout is usable.
- Loading and error states are clear.

## 15. Phase 7 — Integrated Testing Plan

### Step 37: Add unit tests

Test:

- Scheme alias normalization
- Source allowlist validation
- Redirect validation
- Chunk metadata and single-source traceability
- Chunk target sizing, prose overlap, and tokenizer-limit enforcement
- Section boundaries, complete list items, and table row/header/footnote preservation
- Duplicate detection without merging facts across dates, plans, options, or schemes
- Sentence count (three answer sentences maximum, excluding the update footer)
- Exactly one citation
- Update footer
- No prohibited advice language
- Refusal detection
- Performance-query handling

### Step 38: Add retrieval tests

Create fixtures for:

- Expense ratio
- Exit load
- Minimum SIP
- ELSS lock-in
- Riskometer
- Benchmark index
- Statement download process

For each fixture:

- Assert the correct scheme is identified.
- Assert retrieved evidence is from an allowed domain.
- Assert the relevant fact is in retrieved chunks.
- Assert facts from a different scheme, plan, option, or effective date do not satisfy the query.
- Assert table results retain their caption/headers, units, row labels, and applicable footnotes.
- Assert stale evidence for a known changed/unavailable fact routes to the safe fallback.

### Step 39: Add integration tests

Test:

- Refresh authentication
- Refresh lock behavior
- Atomic index promotion
- Failed validation leaves the active index unchanged; unavailable sources are reported and last-known-good documents are marked stale
- Gemini request creation
- Gemini timeout fallback
- Chat response validation
- Stale-index behavior
- Thread isolation and confirmation that only the current question plus thread ID reaches FastAPI

Mock Gemini and network calls by default. Use live Gemini validation only in dedicated deployment smoke tests.

### Step 40: Create test fixtures

Use public official factsheet excerpts and sanitized HTML fixtures. Do not add real account information or personal identifiers to tests.

## 16. Phase 8 — Documentation and Operational README

### Step 41: Update the README

Document:

- Local setup
- Environment variables
- Backend start command
- Frontend start command
- Scheme list
- Source allowlist
- RAG architecture
- Embedding choice
- Refresh workflow
- Railway deployment
- Vercel deployment
- Testing commands
- Known limitations
- Privacy and content restrictions

### Step 42: Document operational limitations

Clearly state:

- GitHub cron timing is approximate.
- An unavailable official source may leave stale evidence.
- Retrieval may be unable to answer obscure or newly changed facts.
- The application does not calculate returns or offer investment advice.
- Statements and account actions may require Groww or the AMC's official account process.

## 17. Phase 7–8 — Acceptance and Rollout

### Step 43: Internal acceptance

For every one of the five schemes, manually verify:

- Scheme name resolution
- Expense ratio retrieval
- Exit-load retrieval
- Minimum SIP retrieval
- Riskometer if available
- Benchmark index
- One official factsheet citation

For HDFC Multi-Cap and ELSS-specific products, verify lock-in language only when supported by official evidence.

### Step 44: Content-policy acceptance

Verify refusals for:

- “Should I invest?”
- “Which fund is better?”
- “When should I sell?”
- “Which fund will give the highest return?”
- “How much will it return?”

Verify that no answer includes a recommendation or return projection.

### Step 45: Format acceptance

For each answer, verify:

- No more than three sentences.
- Exactly one source link.
- A valid allowed source domain.
- The exact update footer.
- No unsupported or synthesized facts.

### Step 46: Production rollout (Phase 8; only after Phase 7 acceptance)

1. Deploy the backend with the initial index.
2. Verify health endpoints.
3. Deploy the frontend.
4. Run the workflow manually.
5. Verify the refreshed index.
6. Run browser and API smoke tests.
7. Monitor refresh failures and corpus age.
8. Fix content or source issues before broad launch.

## 18. Definition of Done

The project is complete when:

- All five HDFC schemes are indexed.
- Every answer is grounded in approved HDFC, AMFI, or SEBI evidence.
- Advisory, comparison, and performance-comparison queries are refused or redirected correctly.
- Response formatting and citation validation pass automated tests.
- The response format consistently includes exactly one link and an update footer.
- The Vercel UI provides separate threads and the facts-only disclaimer.
- Railway runs within the 512 MB memory constraint.
- GitHub Actions refreshes the corpus every 24 hours.
- Manual refresh works in addition to scheduled refresh.
- Setup, architecture, limitations, and deployment are documented in the README.
