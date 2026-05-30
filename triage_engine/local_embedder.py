"""
Local TF-IDF + Latent Semantic Analysis (LSA) embedder.

Drop-in replacement for SentenceTransformer when HuggingFace is unreachable.
Produces 128-dimensional normalised dense vectors from term frequency features.

Usage:
    Set env var  EMBEDDER=local  to activate this instead of sentence-transformers.

Workflow:
    1. fit(corpus)          — call once on the runbook texts during ingest
    2. save(path)           — persist the fitted vectorizer
    3. load(path)           — reload in the pipeline
    4. encode(texts)        — produce (N, 128) float32 numpy array
"""

from __future__ import annotations

import pickle
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.decomposition import TruncatedSVD
from sklearn.preprocessing import normalize

N_COMPONENTS = 128


class LocalEmbedder:
    """TF-IDF → TruncatedSVD (LSA) → L2-normalised vectors."""

    def __init__(self) -> None:
        self._tfidf = TfidfVectorizer(
            analyzer="word",
            ngram_range=(1, 2),
            min_df=1,
            sublinear_tf=True,
        )
        self._svd: TruncatedSVD | None = None
        self._fitted = False

    # ── fit / persist ──────────────────────────────────────────────────────────

    def fit(self, corpus: list[str]) -> "LocalEmbedder":
        """Fit the TF-IDF + SVD pipeline on a corpus of strings."""
        tfidf_matrix = self._tfidf.fit_transform(corpus)
        n_components = min(N_COMPONENTS, tfidf_matrix.shape[1] - 1, tfidf_matrix.shape[0] - 1)
        self._svd = TruncatedSVD(n_components=n_components, random_state=42)
        self._svd.fit(tfidf_matrix)
        self._fitted = True
        return self

    def save(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            pickle.dump((self._tfidf, self._svd), f)

    @classmethod
    def load(cls, path: str | Path) -> "LocalEmbedder":
        obj = cls()
        with open(path, "rb") as f:
            obj._tfidf, obj._svd = pickle.load(f)
        obj._fitted = True
        return obj

    # ── encode ─────────────────────────────────────────────────────────────────

    def encode(
        self,
        sentences: list[str],
        normalize_embeddings: bool = True,
        show_progress_bar: bool = False,
    ) -> np.ndarray:
        """Return (N, n_components) float32 array of L2-normalised vectors."""
        if not self._fitted:
            raise RuntimeError("LocalEmbedder must be fitted before encoding. Call fit() first.")
        tfidf_matrix = self._tfidf.transform(sentences)
        dense = self._svd.transform(tfidf_matrix).astype(np.float32)
        if normalize_embeddings:
            dense = normalize(dense, norm="l2")
        return dense
