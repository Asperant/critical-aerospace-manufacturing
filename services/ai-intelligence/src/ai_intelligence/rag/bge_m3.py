"""Pinned, bounded CPU dense encoder for the approved BGE-M3 profile."""

from __future__ import annotations

import hashlib
import math
import os
from collections.abc import Sequence
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Any

MODEL_ID = "BAAI/bge-m3"
MODEL_REVISION = "694b61558aea4ae2512ed8d0e189d5cf8adc2259"
MODEL_DIMENSIONS = 1024
MAX_SEQUENCE_LENGTH = 512
TORCH_VERSION = "2.7.1"
BATCH_SIZE = 2
TORCH_THREADS = 2
MODEL_ARTIFACT_SHA256_HEX_PARTS = {
    "model.safetensors": (
        "993b224888172478",
        "8dcab8c644a91dfd",
        "63584b6e5604ff20",
        "37cb5541e1e38e7e",
    ),
    "tokenizer.json": (
        "21106b6d7dab2952",
        "c1d496fb21d5dc9d",
        "b75c28ed361a05f5",
        "020bbba27810dd08",
    ),
    "sentencepiece.bpe.model": (
        "cfc8146abe2a0488",
        "e9e2a0c56de7952f",
        "7c11ab059eca145a",
        "0a727afce0db2865",
    ),
}
MODEL_ARTIFACT_SHA256 = {
    name: "".join(parts) for name, parts in MODEL_ARTIFACT_SHA256_HEX_PARTS.items()
}
MODEL_FILES = (
    "config.json",
    "config_sentence_transformers.json",
    "modules.json",
    "sentence_bert_config.json",
    "1_Pooling/config.json",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "sentencepiece.bpe.model",
    "model.safetensors",
)
EMBEDDING_VERSION = (
    f"{MODEL_REVISION}:sentence-transformers-5.2.0:torch-{TORCH_VERSION}:"
    "transformers-5.27.0:token"
    "izers-0.23.3:huggingface-hub-2.7.0:"
    f"float32:l2:max-seq-{MAX_SEQUENCE_LENGTH}:batch-{BATCH_SIZE}:threads-{TORCH_THREADS}"
)


class BgeM3ConfigurationError(ValueError):
    """The pinned local model artifacts or bounded runtime config is invalid."""


def verify_artifacts(directory: Path) -> None:
    for name, expected in MODEL_ARTIFACT_SHA256.items():
        path = directory / name
        if not path.is_file():
            raise BgeM3ConfigurationError(f"required model artifact is missing: {name}")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != expected:
            raise BgeM3ConfigurationError(f"model artifact checksum mismatch: {name}")


class BgeM3DenseEncoder:
    """BGE-M3 dense-only inference with shared normalized passage/query encoding.

    Importing this module does not load model dependencies. Instantiate only in
    the CPU retrieval worker that has the optional `rag-bge-m3` dependencies.
    """

    model_id = MODEL_ID
    model_version = EMBEDDING_VERSION
    model_revision = MODEL_REVISION
    dimensions = MODEL_DIMENSIONS

    def __init__(
        self,
        *,
        batch_size: int = BATCH_SIZE,
        torch_threads: int = TORCH_THREADS,
        cache_dir: str | None = None,
    ) -> None:
        if batch_size != BATCH_SIZE or torch_threads != TORCH_THREADS:
            raise BgeM3ConfigurationError(
                f"this profile requires batch_size={BATCH_SIZE} and torch_threads={TORCH_THREADS}"
            )
        os.environ["TOKENIZERS_PARALLELISM"] = "false"
        os.environ["OMP_NUM_THREADS"] = str(TORCH_THREADS)
        os.environ["MKL_NUM_THREADS"] = str(TORCH_THREADS)
        try:
            import huggingface_hub  # pyright: ignore[reportMissingImports]
            import sentence_transformers  # pyright: ignore[reportMissingImports]
            import torch  # type: ignore[import-not-found]
        except ImportError as exc:
            raise BgeM3ConfigurationError(
                "install ai-intelligence[rag-bge-m3] to load BGE-M3"
            ) from exc
        snapshot_download = huggingface_hub.snapshot_download
        required_runtime = {
            "torch": TORCH_VERSION,
            "sentence-transformers": "5.2.0",
            "transformers": "5.27.0",
            "tokenizers": "0.23.3",
            "huggingface-hub": "2.7.0",
        }
        for distribution, required in required_runtime.items():
            try:
                installed = package_version(distribution)
            except PackageNotFoundError as exc:
                raise BgeM3ConfigurationError(
                    f"required runtime package is missing: {distribution}"
                ) from exc
            if distribution == "torch":
                installed = installed.split("+", maxsplit=1)[0]
            if installed != required:
                raise BgeM3ConfigurationError(
                    f"{distribution} {required} is required for this embedding profile"
                )
        torch.set_num_threads(torch_threads)
        torch.set_num_interop_threads(torch_threads)
        directory = Path(
            snapshot_download(
                repo_id=MODEL_ID,
                revision=MODEL_REVISION,
                cache_dir=cache_dir,
                allow_patterns=list(MODEL_FILES),
            )
        )
        verify_artifacts(directory)
        self._batch_size = batch_size
        self._model: Any = sentence_transformers.SentenceTransformer(
            str(directory),
            device="cpu",
            trust_remote_code=False,
            model_kwargs={"torch_dtype": torch.float32},
        )
        self._model.max_seq_length = MAX_SEQUENCE_LENGTH

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        if not texts or any(
            not isinstance(text, str) or not text.strip() for text in texts
        ):
            raise BgeM3ConfigurationError(
                "texts must be a non-empty sequence of nonblank strings"
            )
        vectors = self._model.encode(
            list(texts),
            batch_size=self._batch_size,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        if len(vectors) != len(texts):
            raise BgeM3ConfigurationError(
                "model returned an unexpected embedding count"
            )
        for vector in vectors:
            if len(vector) != MODEL_DIMENSIONS or any(
                not math.isfinite(float(value)) for value in vector
            ):
                raise BgeM3ConfigurationError("model returned an invalid dense vector")
            norm = math.sqrt(math.fsum(float(value) ** 2 for value in vector))
            if not math.isclose(norm, 1.0, rel_tol=1e-4, abs_tol=1e-4):
                raise BgeM3ConfigurationError(
                    "model returned a non-normalized dense vector"
                )
        # Keep the provider contract as ordinary Python sequences. NumPy arrays
        # have ambiguous truth values and cannot be consumed by the current
        # Qdrant retrieval adapter's empty-vector fallback.
        return tuple(tuple(float(value) for value in vector) for vector in vectors)
