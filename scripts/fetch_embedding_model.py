#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen


MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
MODEL_SHA256 = "6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452"
TOKENIZER_GIT_BLOB_SHA1 = "cb202bfe2e3c98645018a6d12f182a434c9d3e02"
ASSETS = (
    ("onnx/model.onnx", "model.onnx", MODEL_SHA256, "sha256"),
    ("tokenizer.json", "tokenizer.json", TOKENIZER_GIT_BLOB_SHA1, "git-sha1"),
)


def _git_blob_sha1(path: Path) -> str:
    data = path.read_bytes()
    digest = hashlib.sha1()
    digest.update(f"blob {len(data)}\0".encode("ascii"))
    digest.update(data)
    return digest.hexdigest()


def _verify(path: Path, expected: str, algorithm: str) -> str:
    if algorithm == "sha256":
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        actual = digest.hexdigest()
    elif algorithm == "git-sha1":
        actual = _git_blob_sha1(path)
    else:
        raise ValueError(f"Unknown checksum algorithm: {algorithm}")
    if actual != expected:
        raise ValueError(f"Checksum mismatch for {path.name}")
    return actual


def _download_asset(remote_path: str, destination: Path, expected: str, algorithm: str) -> str:
    if destination.exists():
        return _verify(destination, expected, algorithm)

    url = (
        f"https://huggingface.co/{MODEL_ID}/resolve/"
        f"{MODEL_REVISION}/{remote_path}?download=true"
    )
    request = Request(url, headers={"User-Agent": "GROWW-corpus-embeddings/1.0"})
    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".part",
        dir=destination.parent,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(file_descriptor, "wb") as target, urlopen(
            request,
            timeout=120,
        ) as response:
            if response.status != 200:
                raise OSError(
                    f"Model download returned HTTP {response.status}: {remote_path}"
                )
            while block := response.read(1024 * 1024):
                target.write(block)
        _verify(temporary_path, expected, algorithm)
        os.replace(temporary_path, destination)
        destination.chmod(0o644)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise
    return _verify(destination, expected, algorithm)


def fetch_model(output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    files = {}
    for remote_path, filename, expected, algorithm in ASSETS:
        asset_path = output_dir / filename
        files[filename] = {
            "source_path": remote_path,
            "checksum_algorithm": algorithm,
            "checksum": _download_asset(
                remote_path,
                asset_path,
                expected,
                algorithm,
            ),
        }
        asset_path.chmod(0o644)
    manifest = {
        "model_id": MODEL_ID,
        "revision": MODEL_REVISION,
        "license": "apache-2.0",
        "max_sequence_length": 256,
        "embedding_dimension": 384,
        "files": files,
    }
    manifest_path = output_dir / "model_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Fetch the pinned ONNX model and tokenizer with checksum verification"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/models/all-MiniLM-L6-v2"),
    )
    args = parser.parse_args()
    manifest = fetch_model(args.output_dir)
    print(
        f"model={manifest['model_id']} revision={manifest['revision']} "
        f"files={len(manifest['files'])} output={args.output_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
