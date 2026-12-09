import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { POST } from "./route";

const THREAD_ID = "123e4567-e89b-42d3-a456-426614174000";
const LAST_UPDATED = "2026-12-09";

function jsonResponse(body: unknown): Response {
  return {
    ok: true,
    json: async () => body,
  } as Response;
}

function chatRequest(): Request {
  return new Request("http://localhost/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      thread_id: THREAD_ID,
      question: "Explain quantum physics",
    }),
  });
}

describe("chat API proxy citations", () => {
  let upstreamBody: unknown;

  beforeEach(() => {
    vi.stubEnv("API_PROXY_URL", "http://127.0.0.1:8000");
    upstreamBody = {
      thread_id: THREAD_ID,
      answer: `I can only help with supported HDFC mutual-fund facts.\n\nLast updated from sources: ${LAST_UPDATED}`,
      mode: "refusal",
      source_url: null,
      last_updated: LAST_UPDATED,
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse(upstreamBody)),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("accepts a link-free out-of-topic refusal", async () => {
    const response = await POST(chatRequest());

    expect(response.status).toBe(200);
    expect(await response.json()).toMatchObject({
      mode: "refusal",
      source_url: null,
      thread_id: THREAD_ID,
    });
  });

  it("forwards only the current question and thread ID to FastAPI", async () => {
    await POST(chatRequest());

    const fetchMock = vi.mocked(fetch);
    const [, init] = fetchMock.mock.calls[0];
    expect(JSON.parse(String(init?.body))).toEqual({
      thread_id: THREAD_ID,
      question: "Explain quantum physics",
    });
  });

  it("rejects URLs in a link-free refusal", async () => {
    upstreamBody = {
      ...(upstreamBody as Record<string, unknown>),
      answer: `I can only help with supported facts. [More](https://example.com/)\n\nLast updated from sources: ${LAST_UPDATED}`,
    };

    const response = await POST(chatRequest());

    expect(response.status).toBe(502);
  });

  it("continues accepting a single configured Groww citation", async () => {
    const sourceUrl =
      "https://groww.in/mutual-funds/hdfc-small-cap-fund-direct-growth";
    upstreamBody = {
      thread_id: THREAD_ID,
      answer: `Expense ratio is 0.79% [Retrieved source](${sourceUrl}).\n\nLast updated from sources: ${LAST_UPDATED}`,
      mode: "answer",
      source_url: sourceUrl,
      last_updated: LAST_UPDATED,
    };

    const response = await POST(chatRequest());

    expect(response.status).toBe(200);
    expect((await response.json()).source_url).toBe(sourceUrl);
  });

  it("rejects unconfigured Groww URLs", async () => {
    const sourceUrl = "https://groww.in/mutual-funds/unlisted-scheme";
    upstreamBody = {
      thread_id: THREAD_ID,
      answer: `Scheme details [Retrieved source](${sourceUrl})\n\nLast updated from sources: ${LAST_UPDATED}`,
      mode: "answer",
      source_url: sourceUrl,
      last_updated: LAST_UPDATED,
    };

    const response = await POST(chatRequest());

    expect(response.status).toBe(502);
  });
});
