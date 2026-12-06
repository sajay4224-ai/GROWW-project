from pathlib import Path

import numpy as np
import pytest

from app.rag.embeddings import (
    EMBEDDING_DIMENSION,
    MODEL_ID,
    MODEL_REVISION,
    generate_embedding_artifact,
)


class FixedEmbeddingProvider:
    model_id = MODEL_ID
    model_revision = MODEL_REVISION

    def embed(self, texts):
        vectors = np.zeros((len(texts), EMBEDDING_DIMENSION), dtype=np.float32)
        vectors[:, 0] = 1.0
        return vectors


def _chunk_data():
    return {
        "index_version": "test-version",
        "chunks": [
            {
                "embedding_text": "Scheme: HDFC Mid-Cap Fund. Expense ratio details.",
                "metadata": {
                    "chunk_id": "chunk-1",
                    "document_id": "document-1",
                    "source_url": "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
                    "index_version": "test-version",
                },
            },
            {
                "embedding_text": "Investor education information.",
                "metadata": {
                    "chunk_id": "chunk-2",
                    "document_id": "document-2",
                    "source_url": "https://www.amfiindia.com/",
                    "index_version": "test-version",
                },
            },
        ],
    }


def test_embedding_artifact_preserves_chunk_order_and_metadata(tmp_path: Path):
    output = tmp_path / "embeddings.npz"

    report = generate_embedding_artifact(
        _chunk_data(),
        output,
        FixedEmbeddingProvider(),
    )

    with np.load(output, allow_pickle=False) as artifact:
        assert artifact["chunk_ids"].tolist() == ["chunk-1", "chunk-2"]
        assert artifact["index_version"].item() == "test-version"
        assert artifact["model_id"].item() == MODEL_ID
        assert artifact["model_revision"].item() == MODEL_REVISION
        assert artifact["embeddings"].shape == (2, EMBEDDING_DIMENSION)
        assert np.allclose(np.linalg.norm(artifact["embeddings"], axis=1), 1.0)
    assert report["chunk_count"] == 2
    assert report["embedding_dimension"] == EMBEDDING_DIMENSION


def test_invalid_embedding_output_does_not_replace_existing_artifact(tmp_path: Path):
    output = tmp_path / "embeddings.npz"
    output.write_bytes(b"previous artifact")

    class InvalidProvider(FixedEmbeddingProvider):
        def embed(self, texts):
            return np.zeros((len(texts), EMBEDDING_DIMENSION), dtype=np.float32)

    with pytest.raises(ValueError, match="non-normalized"):
        generate_embedding_artifact(_chunk_data(), output, InvalidProvider())

    assert output.read_bytes() == b"previous artifact"
    assert list(tmp_path.iterdir()) == [output]


def test_embedding_generation_rejects_chunks_without_matching_index_version(tmp_path: Path):
    data = _chunk_data()
    data["chunks"][0]["metadata"]["index_version"] = "stale-version"

    with pytest.raises(ValueError, match="different index version"):
        generate_embedding_artifact(
            data,
            tmp_path / "embeddings.npz",
            FixedEmbeddingProvider(),
        )
