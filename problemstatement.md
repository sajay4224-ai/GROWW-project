# Problem Statement: Mutual Fund FAQ Assistant (Facts-Only Q&A)

## Overview

The objective of this project is to build a facts-only FAQ assistant for mutual fund schemes, using Groww as the reference product context. The current pre-chunk extraction uses the five configured Groww scheme pages for scheme-specific attributes and AMFI/SEBI sources for investor and regulatory information. HDFC AMC sources remain preferred where accessible; they are not fetched from datacenter environments returning HTTP 403.

The system must strictly avoid providing investment advice, opinions, or recommendations. Every response must include a single, clear source link and adhere to defined constraints around clarity, accuracy, and compliance.

## Objective

Design and implement a lightweight Retrieval-Augmented Generation (RAG)-based assistant that:

- Answers factual queries about mutual fund schemes
- Uses a curated corpus with source URLs and field-level provenance
- Provides concise, source-backed responses

## Target Users

- Retail investors comparing mutual fund schemes
- Customer support and content teams handling repetitive mutual fund queries

## Scope of Work

### 1. Corpus Definition

- Select one Asset Management Company (AMC)
- Use the following URLs for data from Groww (examples include large-cap, flexi-cap, ELSS):
  - https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth
  - https://groww.in/mutual-funds/hdfc-small-cap-fund-direct-growth
  - https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth
  - https://groww.in/mutual-funds/hdfc-silver-etf-fof-direct-growth
  - https://groww.in/mutual-funds/hdfc-multi-cap-fund-direct-growth

### 2. FAQ Assistant Requirements

The assistant must:

- Answer facts-only queries, such as:
  - Expense ratio of a scheme
  - Exit load details
  - Minimum SIP amount
  - ELSS lock-in period
  - Riskometer classification
  - Benchmark index
  - Process to download statements or capital gains reports
- Ensure:
  - Each response is limited to a maximum of 3 sentences
  - Each response includes exactly one citation link
  - Each response includes the footer: `Last updated from sources: <date>`

### 3. Refusal Handling

The assistant must refuse non-factual or advisory queries, such as:

- “Should I invest in this fund?”
- “Which fund is better?”

Refusal responses should:

- Be polite and clearly worded
- Reinforce the facts-only limitation
- Provide a relevant educational link, such as an AMFI or SEBI resource

### 4. User Interface (Minimal)

The solution should include a simple interface with:

- A welcome message
- Three example questions
- A visible disclaimer: `Facts-only. No investment advice.`

## Constraints

### Data and Sources

- Allow Groww only for the five explicitly configured HDFC scheme pages and the six extracted scheme attributes
- Use AMFI and SEBI for supporting investor, CAS, and regulatory information
- Do not use third-party blogs or any other aggregator websites

### Privacy and Security

Do not collect, store, or process:

- PAN or Aadhaar numbers
- Account numbers
- OTPs
- Email addresses or phone numbers

### Content Restrictions

- No investment advice or recommendations
- No performance comparisons or return calculations
- For performance-related queries, provide a link to the official factsheet only

### Transparency

- Responses must be short, factual, and verifiable
- Every answer must include a source link and last updated date

## Expected Deliverables

1. README document
   - Setup instructions
   - Selected AMC and schemes
   - Architecture overview (RAG approach)
   - Known limitations
2. Disclaimer snippet
   - `Facts-only. No investment advice.`

## Success Criteria

- Accurate retrieval of factual mutual fund information
- Strict adherence to facts-only responses
- Consistent inclusion of valid source citations
- Proper refusal of advisory queries
- Clean, minimal, and user-friendly interface

## Summary

The goal is to build a trustworthy, transparent, and compliant mutual fund FAQ assistant that prioritizes accuracy over intelligence. The system should ensure that users receive only verified, source-backed financial information, without any advisory bias or speculative content.

## Details to Be Noted

1. LLM for this project: Gemini API
2. Gemini model: gemini-3.5-flash-lite
3. Gemini base URL: https://googleapis.com
4. Backend deployment via Railway and frontend deployment via Vercel
5. Use either an in-app FastAPI scheduler for 24 hours or a GitHub Actions 24-hour scheduler, whichever is best
6. The embedding model must work within 512 MB RAM in the Railway app free tier
