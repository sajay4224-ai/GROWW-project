from __future__ import annotations

import json
import time
from typing import Any
from urllib.parse import quote

import httpx


SYSTEM_INSTRUCTION = """You answer mutual-fund questions with facts only.
Use exclusively the supplied evidence; do not infer, extrapolate, recommend,
compare schemes, or calculate or state performance or returns. If the evidence
does not support the answer, say that the detail cannot be verified. Use no
more than three answer sentences. Include exactly one Markdown citation link
to one supplied source URL and finish with the exact supplied update footer.
Use only the current question; no prior conversation exists for this request."""


class GeminiError(RuntimeError):
    pass


class GeminiClient:
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str,
        timeout_seconds: float = 15.0,
        max_attempts: int = 2,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if timeout_seconds <= 0 or max_attempts <= 0:
            raise ValueError("Gemini timeout and max attempts must be positive")
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_attempts = max_attempts
        self.transport = transport

    def generate(
        self,
        question: str,
        evidence: list[dict[str, Any]],
        *,
        footer_date: str,
    ) -> str:
        if not self.api_key:
            raise GeminiError("Gemini API key is not configured")
        if not evidence:
            raise GeminiError("Gemini generation requires retrieved evidence")

        payload = {
            "systemInstruction": {
                "parts": [{"text": SYSTEM_INSTRUCTION}],
            },
            "contents": [{
                "role": "user",
                "parts": [{
                    "text": json.dumps(
                        {
                            "normalized_question": question,
                            "update_footer": f"Last updated from sources: {footer_date}",
                            "evidence": [
                                {
                                    "chunk_id": item["chunk_id"],
                                    "scheme_id": item["metadata"].get("scheme_id"),
                                    "document_title": item["metadata"].get("document_title"),
                                    "document_type": item["metadata"].get("document_type"),
                                    "source_url": item["metadata"]["source_url"],
                                    "publication_date": item["metadata"].get("publication_date"),
                                    "effective_date": item["metadata"].get("effective_date"),
                                    "section": item["metadata"].get("section_heading_path"),
                                    "text": item["text"],
                                }
                                for item in evidence
                            ],
                        },
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                }],
            }],
            "generationConfig": {
                "temperature": 0.1,
                "maxOutputTokens": 320,
            },
        }
        endpoint = (
            f"{self.base_url}/v1beta/models/{quote(self.model, safe='')}:"
            "generateContent"
        )

        for attempt in range(self.max_attempts):
            try:
                with httpx.Client(
                    timeout=self.timeout_seconds,
                    transport=self.transport,
                ) as client:
                    response = client.post(
                        endpoint,
                        headers={"x-goog-api-key": self.api_key},
                        json=payload,
                    )
                if response.status_code == 429 or response.status_code >= 500:
                    if attempt + 1 < self.max_attempts:
                        time.sleep(min(0.2 * (attempt + 1), 0.5))
                        continue
                response.raise_for_status()
                response_data = response.json()
                parts = response_data["candidates"][0]["content"]["parts"]
                text = "\n".join(
                    part["text"] for part in parts
                    if isinstance(part.get("text"), str)
                ).strip()
                if not text:
                    raise GeminiError("Gemini returned no text candidate")
                return text
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if attempt + 1 < self.max_attempts:
                    time.sleep(min(0.2 * (attempt + 1), 0.5))
                    continue
                raise GeminiError("Gemini request timed out or failed") from exc
            except httpx.HTTPStatusError as exc:
                raise GeminiError(
                    f"Gemini returned HTTP {exc.response.status_code}"
                ) from exc
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                raise GeminiError("Gemini returned an invalid response") from exc

        raise GeminiError("Gemini retries exhausted")
