import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ChatExperience } from "./chat-experience";

type ChatRequest = {
  thread_id: string;
  question: string;
};

type Deferred<T> = {
  promise: Promise<T>;
  resolve: (value: T) => void;
};

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

function jsonResponse(body: unknown): Response {
  return {
    ok: true,
    json: async () => body,
  } as Response;
}

function chatResponse(threadId: string, answer: string) {
  const sourceUrl =
    "https://groww.in/mutual-funds/hdfc-small-cap-fund-direct-growth";
  const lastUpdated = "2026-12-01";
  return {
    thread_id: threadId,
    answer: `${answer} [Scheme facts](${sourceUrl})\n\nLast updated from sources: ${lastUpdated}`,
    mode: "answer",
    source_url: sourceUrl,
    last_updated: lastUpdated,
  };
}

function linklessRefusalResponse(threadId: string) {
  const lastUpdated = "2026-12-09";
  return {
    thread_id: threadId,
    answer: `I can only help with supported HDFC mutual-fund facts.\n\nLast updated from sources: ${lastUpdated}`,
    mode: "refusal",
    source_url: null,
    last_updated: lastUpdated,
  };
}

describe("ChatExperience", () => {
  const pendingRequests: Array<{
    body: ChatRequest;
    response: Deferred<Response>;
  }> = [];

  beforeEach(() => {
    pendingRequests.length = 0;
    Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
      configurable: true,
      value: vi.fn(),
    });

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const path = typeof input === "string" ? input : input.toString();
        if (path === "/api/health/corpus") {
          return Promise.resolve(
            jsonResponse({
              status: "ready",
              last_refresh_time: null,
              stale_or_failed_source_count: 0,
            }),
          );
        }
        if (path !== "/api/chat") {
          throw new Error(`Unexpected request: ${path}`);
        }

        const body = JSON.parse(String(init?.body)) as ChatRequest;
        const response = deferred<Response>();
        pendingRequests.push({ body, response });
        return response.promise;
      }),
    );
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("introduces the fact-checking assistant and its source-backed answer flow", () => {
    render(<ChatExperience />);

    expect(
      screen.getByRole("heading", {
        name: /Know the facts\.Ask with confidence\./,
      }),
    ).toBeTruthy();
    expect(
      screen.getByRole("img", {
        name: /^How a fund question becomes a cited answer/,
      }),
    ).toBeTruthy();
  });

  it("renders out-of-topic refusals without a source link and keeps the update date", async () => {
    render(<ChatExperience />);

    const questionInput = screen.getByRole("textbox", {
      name: "Ask a mutual fund question",
    });
    fireEvent.change(questionInput, {
      target: { value: "Explain quantum physics" },
    });
    fireEvent.submit(questionInput.closest("form")!);

    await waitFor(() => expect(pendingRequests).toHaveLength(1));
    const request = pendingRequests[0];
    await act(async () => {
      request.response.resolve(
        jsonResponse(linklessRefusalResponse(request.body.thread_id)),
      );
      await request.response.promise;
    });

    expect(
      await screen.findByText(
        "I can only help with supported HDFC mutual-fund facts.",
      ),
    ).toBeTruthy();
    expect(
      screen.queryByRole("link", { name: /View official source/ }),
    ).toBeNull();
    expect(screen.getByText(/Last updated from sources:/)).toBeTruthy();
  });

  it("keeps out-of-order replies and loading state in their originating threads", async () => {
    render(<ChatExperience />);

    const questionA = "Question for conversation A";
    const questionB = "Question for conversation B";
    const questionInput = screen.getByRole("textbox", {
      name: "Ask a mutual fund question",
    });
    const submitQuestion = (question: string) => {
      fireEvent.change(questionInput, { target: { value: question } });
      fireEvent.submit(questionInput.closest("form")!);
    };

    submitQuestion(questionA);
    await waitFor(() => expect(pendingRequests).toHaveLength(1));
    const requestA = pendingRequests[0];

    fireEvent.click(screen.getByRole("button", { name: "New conversation" }));
    submitQuestion(questionB);
    await waitFor(() => expect(pendingRequests).toHaveLength(2));
    const requestB = pendingRequests[1];

    expect(requestA.body.thread_id).not.toBe(requestB.body.thread_id);
    expect(requestA.body.question).toBe(questionA);
    expect(requestB.body.question).toBe(questionB);

    await act(async () => {
      requestB.response.resolve(
        jsonResponse(chatResponse(requestB.body.thread_id, "Answer from B.")),
      );
      await requestB.response.promise;
    });
    expect(await screen.findByText("Answer from B.")).toBeTruthy();
    expect(screen.queryByText("Answer from A.")).toBeNull();
    expect(screen.queryByText("Checking curated sources…")).toBeNull();
    const activeMessages = screen.getByRole("region", {
      name: "Conversation messages",
    });
    expect(activeMessages.textContent).toContain(questionB);
    expect(activeMessages.textContent).not.toContain(questionA);

    await act(async () => {
      requestA.response.resolve(
        jsonResponse(chatResponse(requestA.body.thread_id, "Answer from A.")),
      );
      await requestA.response.promise;
    });
    expect(screen.queryByText("Answer from B.")).toBeTruthy();
    expect(screen.queryByText("Answer from A.")).toBeNull();
    expect(screen.queryByText("Checking curated sources…")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: questionA }));
    expect(await screen.findByText("Answer from A.")).toBeTruthy();
    expect(screen.queryByText("Answer from B.")).toBeNull();
    expect(screen.queryByText("Checking curated sources…")).toBeNull();
    const conversationAMessages = screen.getByRole("region", {
      name: "Conversation messages",
    });
    expect(conversationAMessages.textContent).toContain(questionA);
    expect(conversationAMessages.textContent).not.toContain(questionB);
  });
});
