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
- Groww URLs are discovery references only.
- GitHub Actions is the selected scheduler.
- The backend is protected with HTTPS and secret environment variables.
- No user personal or financial identifiers are collected.

Before coding, verify that Gemini 3.5 Flash is available through the supplied Gemini API base URL and SDK. Preserve a provider-neutral interface so model configuration can be corrected without changing the RAG pipeline.

## 3. Repository Setup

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
GEMINI_MODEL=gemini-3.5-flash
GEMINI_BASE_URL=https://googleapis.com
CORPUS_REFRESH_SECRET
ALLOWED_ORIGINS
ACTIVE_INDEX_PATH=/data/index
EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
LOG_LEVEL=INFO
```

Use distinct preview and production Vercel environment settings.

## 4. Backend Foundation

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

## 5. Corpus and Source Ingestion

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

Never crawl unrestricted pages or use Groww as factual evidence.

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

### Step 8: Chunk the documents

Use approximately 400–700 characters per chunk with 50-character overlap.

Do not split URLs or table records where avoidable. Attach:

- Scheme ID
- Scheme canonical name
- Document title
- Document type
- Source URL
- Publication or effective date
- Extraction date
- Section heading
- Chunk sequence

Discard duplicate chunks using a content checksum.

### Step 9: Generate embeddings

Select a compact embedding implementation that is available during deployment.

Recommended approach:

- Export `sentence-transformers/all-MiniLM-L6-v2` to ONNX.
- Load through ONNX Runtime.
- Keep inference lazy and bounded.
- Normalize embeddings.
- Do not load a PyTorch training stack in production.

For local development, allow a provider dependency to be optional. The deployed image must meet the 512 MB Railway memory limit. Benchmark model startup and a few sequential questions before production deployment.

## 6. Index Storage and Atomic Refresh

### Step 10: Build the disk index

Store:

- Chunk text
- Chunk metadata
- Embeddings
- Scheme aliases
- Index version
- Document checksums
- Refresh timestamp

Use one of these lightweight approaches:

- SQLite plus NumPy-style in-memory embeddings for the small corpus.
- SQLite FTS5 plus disk-backed vector search.
- SQLite metadata with serialized binary vectors.

Do not introduce a memory-heavy standalone vector database unless benchmarked as necessary.

### Step 11: Rebuild atomically

During refresh:

1. Acquire an async refresh lock.
2. Build the new index in a temporary directory.
3. Validate document counts and source domains.
4. Validate every chunk's required metadata.
5. Run search smoke tests.
6. Atomically promote the temporary index to the active path.
7. Update the active index version.
8. Return the refresh report.

If validation fails:

- Keep the previous index active.
- Log the failing document or validation.
- Return a non-success refresh status.
- Do not silently replace good evidence with partial content.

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

## 7. Retrieval Implementation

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

Performance questions must provide an official HDFC factsheet link only.

### Step 15: Retrieve evidence

For factual queries:

1. Generate the query embedding.
2. Search semantically for the top 8 chunks.
3. Search lexically for exact terms such as “expense ratio”, “exit load”, “lock-in”, “riskometer”, and “benchmark”.
4. Filter by scheme ID when identified.
5. Deduplicate chunks.
6. Rank by semantic relevance, scheme match, document type, and document freshness.
7. Select at most five chunks.
8. Reject chunks whose source domain is not allowlisted.

Use a minimum confidence threshold. Do not send weak, mismatched evidence to Gemini.

### Step 16: Handle no evidence

When retrieval is weak or empty:

- Do not generate an answer.
- Use a transparent fallback.
- Include one relevant official educational or scheme source link.
- Include the update footer.

When a scheme-specific fact is unavailable, do not infer a value from a similar scheme.

## 8. Gemini Integration

### Step 17: Build the Gemini client

Create `app/rag/gemini.py` or an equivalent module that:

- Reads `GEMINI_API_KEY`.
- Uses `GEMINI_MODEL=gemini-3.5-flash`.
- Uses `GEMINI_BASE_URL=https://googleapis.com`.
- Sends no request text beyond the question and approved retrieved context.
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
- Exactly one citation link.
- The exact footer `Last updated from sources: <date>`.

The user prompt should include only the normalized question and labeled evidence chunks with source metadata.

### Step 19: Implement refusal generation

Refusals must:

- Be polite.
- State the facts-only limitation.
- Link to a relevant AMFI or SEBI educational page.
- Include exactly one citation.
- Include the update footer.

Do not call Gemini for known advisory or comparison patterns when deterministic policy text is sufficient.

### Step 20: Implement performance handling

For performance queries:

- Do not retrieve return values.
- Do not calculate CAGR or relative performance.
- Return the official factsheet link for the named scheme.
- Include the update footer.

## 9. Response Validation

### Step 21: Validate all responses

Before returning a generated answer:

- Count sentences and enforce a maximum of three.
- Require exactly one HTTP(S) markdown citation.
- Verify the citation host against the source allowlist.
- Require the exact update footer.
- Reject unsupported comparative language.
- Reject recommendation language.
- Reject guaranteed, projected, or predicted return claims.
- Reject unknown values presented as numeric facts.
- Require every generated fact to correspond to retrieved evidence.

Use structured metadata separately from the rendered answer.

### Step 22: Implement fallback responses

For:

- Insufficient retrieval
- Gemini timeout
- Gemini API failure
- Output validation failure

Return the allowed fallback text and a relevant official source. Do not hide failures behind plausible generated content.

## 10. Privacy and Security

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

## 11. Multi-Thread Frontend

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

## 12. GitHub Actions Scheduler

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

## 13. Railway Deployment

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

Before frontend deployment:

1. Deploy the backend.
2. Check `/health`.
3. Call `/health/corpus`.
4. Trigger one manual refresh.
5. Run a known expense-ratio query.
6. Verify source domain and footer.
7. Check memory peak and startup time.

## 14. Vercel Deployment

### Step 35: Deploy the frontend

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

## 15. Testing Plan

### Step 37: Add unit tests

Test:

- Scheme alias normalization
- Source allowlist validation
- Redirect validation
- Chunk metadata
- Sentence count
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

### Step 39: Add integration tests

Test:

- Refresh authentication
- Refresh lock behavior
- Atomic index promotion
- Gemini request creation
- Gemini timeout fallback
- Chat response validation
- Stale-index behavior
- Thread isolation

Mock Gemini and network calls by default. Use live Gemini validation only in dedicated deployment smoke tests.

### Step 40: Create test fixtures

Use public official factsheet excerpts and sanitized HTML fixtures. Do not add real account information or personal identifiers to tests.

## 16. Documentation and Operational README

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

## 17. Acceptance and Rollout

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

### Step 46: Production rollout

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
