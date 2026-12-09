import { NextResponse } from "next/server";
import { getBackendEndpoint, isAllowedSourceUrl } from "@/lib/server-api";
import type { ChatMode } from "@/lib/types";

export const runtime = "nodejs";

const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const CHAT_MODES = new Set<ChatMode>([
  "answer",
  "refusal",
  "clarification",
  "fallback",
  "performance",
]);
const CITATION_PATTERN = /\[[^\]]+\]\((https:\/\/[^)\s]+)\)/g;
const URL_PATTERN = /https?:\/\/[^\s)]+/gi;

function errorResponse(message: string, status: number) {
  return NextResponse.json({ detail: message }, { status });
}

export async function POST(request: Request) {
  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    return errorResponse("Invalid chat request.", 400);
  }

  if (
    typeof payload !== "object" ||
    payload === null ||
    !("thread_id" in payload) ||
    !("question" in payload) ||
    typeof payload.thread_id !== "string" ||
    !UUID_PATTERN.test(payload.thread_id) ||
    typeof payload.question !== "string" ||
    payload.question.trim().length === 0 ||
    payload.question.length > 2000
  ) {
    return errorResponse("Invalid chat request.", 400);
  }

  let endpoint: URL;
  try {
    endpoint = getBackendEndpoint("/api/chat");
  } catch (error) {
    console.error(
      "Chat proxy configuration error:",
      error instanceof Error ? error.message : "unknown error",
    );
    return errorResponse("Chat service is not configured.", 503);
  }

  let upstream: Response;
  try {
    upstream = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        thread_id: payload.thread_id,
        question: payload.question,
      }),
      cache: "no-store",
      signal: AbortSignal.timeout(45_000),
    });
  } catch (error) {
    const timedOut =
      error instanceof Error &&
      (error.name === "TimeoutError" || error.name === "AbortError");
    console.error(
      "Chat proxy request failed:",
      error instanceof Error ? error.name : "unknown error",
    );
    return errorResponse(
      timedOut ? "The chat request timed out. Please try again." : "Chat service is temporarily unavailable.",
      timedOut ? 504 : 502,
    );
  }

  if (!upstream.ok) {
    console.error("Chat backend returned an unsuccessful status:", upstream.status);
    return errorResponse("Chat service is temporarily unavailable.", 502);
  }

  let result: unknown;
  try {
    result = await upstream.json();
  } catch {
    return errorResponse("Chat service returned an invalid response.", 502);
  }

  if (
    typeof result !== "object" ||
    result === null ||
    !("thread_id" in result) ||
    !("answer" in result) ||
    !("mode" in result) ||
    !("source_url" in result) ||
    !("last_updated" in result) ||
    result.thread_id !== payload.thread_id ||
    typeof result.answer !== "string" ||
    result.answer.trim().length === 0 ||
    typeof result.mode !== "string" ||
    !CHAT_MODES.has(result.mode as ChatMode) ||
    typeof result.last_updated !== "string" ||
    !/^\d{4}-\d{2}-\d{2}$/.test(result.last_updated)
  ) {
    return errorResponse("Chat service returned an invalid response.", 502);
  }

  const sourceUrl = result.source_url;
  const hasAllowedSource =
    typeof sourceUrl === "string" && isAllowedSourceUrl(sourceUrl);
  const isLinklessRefusal = result.mode === "refusal" && sourceUrl === null;
  if (!hasAllowedSource && !isLinklessRefusal) {
    return errorResponse("Chat service returned an invalid response.", 502);
  }

  const citations = [...result.answer.matchAll(CITATION_PATTERN)];
  const answerUrls = [...result.answer.matchAll(URL_PATTERN)];
  const hasValidCitation =
    hasAllowedSource &&
    citations.length === 1 &&
    citations[0][1] === sourceUrl &&
    answerUrls.length === 1 &&
    answerUrls[0][0] === sourceUrl;
  const hasNoLinkRefusal =
    isLinklessRefusal && citations.length === 0 && answerUrls.length === 0;
  if (
    (!hasValidCitation && !hasNoLinkRefusal) ||
    !result.answer.includes(`Last updated from sources: ${result.last_updated}`)
  ) {
    return errorResponse("Chat service returned an invalid response.", 502);
  }

  return NextResponse.json(result, {
    headers: { "Cache-Control": "no-store" },
  });
}
