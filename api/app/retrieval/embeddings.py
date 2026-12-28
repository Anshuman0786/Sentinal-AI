"""Text embeddings behind a small interface.

Default: a Sentence-Transformers model (all-MiniLM-L6-v2) executed with ONNX
Runtime via fastembed - CPU only, no PyTorch. If the model cannot be loaded
(offline machine, missing cache) the deterministic hashing embedder is used and
labelled as such; vectors from different models are never compared.
"""

import hashlib
import logging
import re
import threading
from pathlib import Path

import numpy as np

from app.config import settings

logger = logging.getLogger(__name__)
_TOKEN = re.compile(r"[a-z0-9_]+")
_lock = threading.Lock()
_embedder: "Embedder | None" = None


class Embedder:
    name: str
    dim: int = settings.embedding_dim

    def embed(self, texts: list[str]) -> np.ndarray:
        raise NotImplementedError


class HashEmbedder(Embedder):
    """Signed feature hashing of unigrams and bigrams. Lexical, not semantic."""

    name = "hash-v1"

    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text_value in enumerate(texts):
            tokens = _TOKEN.findall(text_value.lower())
            for gram in tokens + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:], strict=False)]:
                digest = hashlib.blake2b(gram.encode(), digest_size=8).digest()
                index = int.from_bytes(digest[:4], "little") % self.dim
                out[row, index] += 1.0 if digest[4] & 1 else -1.0
            norm = np.linalg.norm(out[row])
            if norm:
                out[row] /= norm
        return out


class FastEmbedEmbedder(Embedder):
    def __init__(self, model_name: str) -> None:
        from fastembed import TextEmbedding

        self.name = model_name
        # Cached under MODEL_DIR so containers download the ONNX model once per volume.
        self._model = TextEmbedding(model_name=model_name, cache_dir=str(Path(settings.model_dir) / "fastembed"))

    def embed(self, texts: list[str]) -> np.ndarray:
        vectors = np.asarray(list(self._model.embed([t[:2000] for t in texts], batch_size=32)), dtype=np.float32)
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors / np.where(norms == 0, 1, norms)


_background = False
_loading = False


def enable_background_loading() -> None:
    """Long-running services call this so a slow first model download never blocks request or pipeline work.

    Until the model is ready, `get_embedder()` returns the hashing embedder; documents
    indexed in that window are re-embedded later by `reembed_stale`.
    """
    global _background
    _background = True
    get_embedder()


def _load() -> Embedder:
    if settings.embedding_provider != "fastembed":
        return HashEmbedder()
    try:
        embedder = FastEmbedEmbedder(settings.embedding_model)
        if embedder.embed(["probe"]).shape[1] != settings.embedding_dim:
            raise ValueError("embedding dimension does not match EMBEDDING_DIM")
        return embedder
    except Exception as exc:  # noqa: BLE001 - any load failure falls back
        logger.warning("embedding model unavailable; using hashing embedder", extra={"error": str(exc)[:300]})
        return HashEmbedder()


def _load_in_background() -> None:
    global _embedder, _loading
    embedder = _load()
    with _lock:
        _embedder, _loading = embedder, False
    logger.info("embedding model ready", extra={"model": embedder.name})


def get_embedder() -> Embedder:
    global _embedder, _loading
    with _lock:
        if _embedder is not None:
            return _embedder
        if not _background:
            _embedder = _load()
            return _embedder
        if not _loading:
            _loading = True
            threading.Thread(target=_load_in_background, name="embedding-loader", daemon=True).start()
        return HashEmbedder()


def is_ready() -> bool:
    return _embedder is not None
