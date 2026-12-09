#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.rag.embeddings import generate_embedding_artifact, get_embedding_provider


def build_artifact(
    chunks_path: Path,
    output_path: Path,
    provider: Any | None = None,
) -> dict[str, Any]:
    chunk_data = json.loads(chunks_path.read_text(encoding="utf-8"))
    return generate_embedding_artifact(
        chunk_data,
        output_path,
        provider or get_embedding_provider(),
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate normalized ONNX embeddings for an approved chunk artifact"
    )
    parser.add_argument(
        "--chunks",
        type=Path,
        default=ROOT / "data/processed/chunks.json",
        help="Input chunk JSON produced by scripts/refresh_corpus.py",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "data/processed/embeddings.npz",
        help="Output NumPy archive containing chunk IDs and normalized vectors",
    )
    args = parser.parse_args()
    report = build_artifact(args.chunks, args.output)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
