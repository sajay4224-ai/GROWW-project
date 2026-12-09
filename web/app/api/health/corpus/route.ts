import { NextResponse } from "next/server";
import { getBackendEndpoint } from "@/lib/server-api";
import type { CorpusHealth } from "@/lib/types";

export const runtime = "nodejs";

export async function GET() {
  let endpoint: URL;
  try {
    endpoint = getBackendEndpoint("/health/corpus");
  } catch (error) {
    console.error(
      "Corpus health proxy configuration error:",
      error instanceof Error ? error.message : "unknown error",
    );
    return NextResponse.json(
      { detail: "Corpus status is temporarily unavailable." },
      { status: 503 },
    );
  }

  let upstream: Response;
  try {
    upstream = await fetch(endpoint, {
      cache: "no-store",
      signal: AbortSignal.timeout(10_000),
    });
  } catch (error) {
    console.error(
      "Corpus health proxy request failed:",
      error instanceof Error ? error.name : "unknown error",
    );
    return NextResponse.json(
      { detail: "Corpus status is temporarily unavailable." },
      { status: 502 },
    );
  }

  if (!upstream.ok) {
    console.error("Corpus health backend returned an unsuccessful status:", upstream.status);
    return NextResponse.json(
      { detail: "Corpus status is temporarily unavailable." },
      { status: 502 },
    );
  }

  let result: unknown;
  try {
    result = await upstream.json();
  } catch {
    return NextResponse.json(
      { detail: "Corpus status is temporarily unavailable." },
      { status: 502 },
    );
  }

  if (
    typeof result !== "object" ||
    result === null ||
    !("status" in result) ||
    !("last_refresh_time" in result) ||
    !("stale_or_failed_source_count" in result) ||
    (result.status !== "ready" && result.status !== "unavailable") ||
    (result.last_refresh_time !== null &&
      typeof result.last_refresh_time !== "string") ||
    typeof result.stale_or_failed_source_count !== "number" ||
    !Number.isInteger(result.stale_or_failed_source_count) ||
    result.stale_or_failed_source_count < 0
  ) {
    return NextResponse.json(
      { detail: "Corpus status is temporarily unavailable." },
      { status: 502 },
    );
  }

  const health: CorpusHealth = {
    status: result.status,
    last_refresh_time: result.last_refresh_time,
    stale_or_failed_source_count: result.stale_or_failed_source_count,
  };
  return NextResponse.json(health, {
    headers: { "Cache-Control": "no-store" },
  });
}
