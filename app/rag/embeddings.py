from __future__ import annotations

import threading
from functools import lru_cache
import os
from pathlib import Path
import tempfile
from typing import Any, Sequence


MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
MODEL_MAX_TOKENS = 256
EMBEDDING_DIMENSION = 384


class EmbeddingInputTooLong(ValueError):
    def __init__(self, token_count: int, max_tokens: int = MODEL_MAX_TOKENS):
        self.token_count = token_count
        self.max_tokens = max_tokens
        super().__init__(
            f"Embedding input contains {token_count} tokens; model limit is {max_tokens}"
        )


class OnnxEmbeddingProvider:
    def __init__(
        self,
        model_path: str | Path,
        tokenizer_path: str | Path,
        *,
        max_tokens: int = MODEL_MAX_TOKENS,
        batch_size: int = 8,
        intra_op_threads: int = 1,
        inter_op_threads: int = 1,
        model_id: str = MODEL_ID,
        model_revision: str = MODEL_REVISION,
    ) -> None:
        if max_tokens <= 0 or batch_size <= 0:
            raise ValueError("max_tokens and batch_size must be positive")
        if intra_op_threads <= 0 or inter_op_threads <= 0:
            raise ValueError("ONNX thread counts must be positive")
        if model_id != MODEL_ID or model_revision != MODEL_REVISION:
            raise ValueError(
                "Only the pinned sentence-transformers/all-MiniLM-L6-v2 model "
                "revision is supported"
            )
        self.model_path = Path(model_path)
        self.tokenizer_path = Path(tokenizer_path)
        self.max_tokens = max_tokens
        self.batch_size = batch_size
        self.intra_op_threads = intra_op_threads
        self.inter_op_threads = inter_op_threads
        self.model_id = model_id
        self.model_revision = model_revision
        self._tokenizer: Any | None = None
        self._session: Any | None = None
        self._pad_token_id: int | None = None
        self._tokenizer_lock = threading.Lock()
        self._session_lock = threading.Lock()

    def _get_tokenizer(self) -> Any:
        if self._tokenizer is not None:
            return self._tokenizer
        with self._tokenizer_lock:
            if self._tokenizer is None:
                if not self.tokenizer_path.is_file():
                    raise FileNotFoundError(
                        f"Embedding tokenizer not found: {self.tokenizer_path}"
                    )
                from tokenizers import Tokenizer

                tokenizer = Tokenizer.from_file(str(self.tokenizer_path))
                tokenizer.no_truncation()
                tokenizer.no_padding()
                pad_token_id = tokenizer.token_to_id("[PAD]")
                if pad_token_id is None:
                    raise ValueError("Model tokenizer is missing its [PAD] token")
                self._tokenizer = tokenizer
                self._pad_token_id = pad_token_id
        return self._tokenizer

    def count_tokens(self, text: str) -> int:
        if not isinstance(text, str):
            raise TypeError("Embedding input must be text")
        return len(self._get_tokenizer().encode(text, add_special_tokens=True).ids)

    def _get_session(self) -> Any:
        if self._session is not None:
            return self._session
        with self._session_lock:
            if self._session is None:
                if not self.model_path.is_file():
                    raise FileNotFoundError(
                        f"ONNX embedding model not found: {self.model_path}"
                    )
                import onnxruntime as ort

                options = ort.SessionOptions()
                options.intra_op_num_threads = self.intra_op_threads
                options.inter_op_num_threads = self.inter_op_threads
                options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
                options.graph_optimization_level = (
                    ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                )
                self._session = ort.InferenceSession(
                    str(self.model_path),
                    sess_options=options,
                    providers=["CPUExecutionProvider"],
                )
        return self._session

    def _encode_batch(self, texts: Sequence[str]) -> tuple[Any, Any, Any]:
        import numpy as np

        tokenizer = self._get_tokenizer()
        encodings = []
        for index, text in enumerate(texts):
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"Embedding input at batch position {index} is empty")
            encoding = tokenizer.encode(text, add_special_tokens=True)
            token_count = len(encoding.ids)
            if token_count > self.max_tokens:
                raise EmbeddingInputTooLong(token_count, self.max_tokens)
            encodings.append(encoding)

        sequence_length = max(len(encoding.ids) for encoding in encodings)
        input_ids = np.full(
            (len(encodings), sequence_length),
            self._pad_token_id,
            dtype=np.int64,
        )
        attention_mask = np.zeros((len(encodings), sequence_length), dtype=np.int64)
        token_type_ids = np.zeros((len(encodings), sequence_length), dtype=np.int64)
        for row, encoding in enumerate(encodings):
            token_count = len(encoding.ids)
            input_ids[row, :token_count] = encoding.ids
            attention_mask[row, :token_count] = encoding.attention_mask
            token_type_ids[row, :token_count] = encoding.type_ids
        return input_ids, attention_mask, token_type_ids

    @staticmethod
    def _mean_pool_and_normalize(hidden_states: Any, attention_mask: Any) -> Any:
        import numpy as np

        hidden = np.asarray(hidden_states, dtype=np.float32)
        mask = np.asarray(attention_mask, dtype=np.float32)
        if hidden.ndim != 3 or mask.shape != hidden.shape[:2]:
            raise ValueError("Unexpected ONNX token embedding or attention-mask shape")
        weights = mask[:, :, np.newaxis]
        pooled = (hidden * weights).sum(axis=1) / np.maximum(
            weights.sum(axis=1),
            1.0,
        )
        norms = np.linalg.norm(pooled, ord=2, axis=1, keepdims=True)
        if not np.isfinite(pooled).all() or (norms == 0).any():
            raise ValueError("ONNX model produced a non-finite or zero embedding")
        normalized = pooled / norms
        return normalized.astype(np.float32, copy=False)

    def embed(self, texts: Sequence[str]) -> Any:
        import numpy as np

        if not texts:
            return np.empty((0, EMBEDDING_DIMENSION), dtype=np.float32)
        for index, text in enumerate(texts):
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"Embedding input at position {index} is empty")
            token_count = self.count_tokens(text)
            if token_count > self.max_tokens:
                raise EmbeddingInputTooLong(token_count, self.max_tokens)

        session = self._get_session()
        input_names = {item.name for item in session.get_inputs()}
        required = {"input_ids", "attention_mask"}
        missing = required - input_names
        if missing:
            raise ValueError(
                f"ONNX model is missing required inputs: {', '.join(sorted(missing))}"
            )
        output_batches = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start:start + self.batch_size]
            input_ids, attention_mask, token_type_ids = self._encode_batch(batch)
            feed = {
                "input_ids": input_ids,
                "attention_mask": attention_mask,
            }
            if "token_type_ids" in input_names:
                feed["token_type_ids"] = token_type_ids
            outputs = session.run(None, feed)
            token_embeddings = next(
                (
                    output for output in outputs
                    if getattr(output, "ndim", 0) == 3
                ),
                None,
            )
            if token_embeddings is None:
                raise ValueError("ONNX model did not return token-level embeddings")
            batch_embeddings = self._mean_pool_and_normalize(
                token_embeddings,
                attention_mask,
            )
            if batch_embeddings.shape[1] != EMBEDDING_DIMENSION:
                raise ValueError(
                    "ONNX model returned an unexpected embedding dimension: "
                    f"{batch_embeddings.shape[1]}"
                )
            output_batches.append(batch_embeddings)
        return np.concatenate(output_batches, axis=0)


def generate_embedding_artifact(
    chunk_data: dict[str, Any],
    output_path: str | Path,
    provider: OnnxEmbeddingProvider | Any,
) -> dict[str, Any]:
    import numpy as np

    index_version = chunk_data.get("index_version")
    chunks = chunk_data.get("chunks")
    if not isinstance(index_version, str) or not index_version:
        raise ValueError("Chunk artifact is missing its index version")
    if not isinstance(chunks, list) or not chunks:
        raise ValueError("Chunk artifact must contain at least one chunk")

    chunk_ids: list[str] = []
    embedding_texts: list[str] = []
    for position, chunk in enumerate(chunks):
        if not isinstance(chunk, dict) or not isinstance(chunk.get("metadata"), dict):
            raise ValueError(f"Chunk at position {position} has invalid metadata")
        metadata = chunk["metadata"]
        chunk_id = metadata.get("chunk_id")
        if not isinstance(chunk_id, str) or not chunk_id:
            raise ValueError(f"Chunk at position {position} has no chunk ID")
        if metadata.get("index_version") != index_version:
            raise ValueError(f"Chunk {chunk_id} belongs to a different index version")
        for field in ("document_id", "source_url"):
            if not isinstance(metadata.get(field), str) or not metadata[field]:
                raise ValueError(f"Chunk {chunk_id} is missing {field}")
        if not metadata["source_url"].startswith("https://"):
            raise ValueError(f"Chunk {chunk_id} has a non-HTTPS source URL")
        embedding_text = chunk.get("embedding_text")
        if not isinstance(embedding_text, str) or not embedding_text.strip():
            raise ValueError(f"Chunk {chunk_id} has no embedding text")
        if chunk_id in chunk_ids:
            raise ValueError(f"Duplicate chunk ID: {chunk_id}")
        chunk_ids.append(chunk_id)
        embedding_texts.append(embedding_text)

    embeddings = np.asarray(provider.embed(embedding_texts), dtype=np.float32)
    if embeddings.shape != (len(chunks), EMBEDDING_DIMENSION):
        raise ValueError(
            "Embedding provider returned an unexpected shape: "
            f"{embeddings.shape}"
        )
    if not np.isfinite(embeddings).all():
        raise ValueError("Embedding provider returned non-finite values")
    norms = np.linalg.norm(embeddings, axis=1)
    if not np.allclose(norms, 1.0, rtol=1e-4, atol=1e-4):
        raise ValueError("Embedding provider returned non-normalized vectors")

    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{destination.name}.",
            suffix=".part",
            dir=destination.parent,
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            np.savez_compressed(
                temporary,
                chunk_ids=np.asarray(chunk_ids, dtype=np.str_),
                embeddings=embeddings,
                index_version=np.asarray(index_version, dtype=np.str_),
                model_id=np.asarray(provider.model_id, dtype=np.str_),
                model_revision=np.asarray(provider.model_revision, dtype=np.str_),
            )
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, destination)
    except Exception:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise

    return {
        "index_version": index_version,
        "chunk_count": len(chunks),
        "embedding_dimension": EMBEDDING_DIMENSION,
        "model_id": provider.model_id,
        "model_revision": provider.model_revision,
        "output_path": str(destination),
    }


@lru_cache(maxsize=1)
def get_embedding_provider() -> OnnxEmbeddingProvider:
    from app.config import get_settings

    settings = get_settings()
    return OnnxEmbeddingProvider(
        settings.embedding_model_path,
        settings.embedding_tokenizer_path,
        max_tokens=settings.embedding_max_tokens,
        batch_size=settings.embedding_batch_size,
        intra_op_threads=1,
        inter_op_threads=1,
        model_id=settings.embedding_model,
        model_revision=settings.embedding_model_revision,
    )
