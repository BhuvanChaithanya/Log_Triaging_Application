"""
Reads data/runbooks.json, embeds each runbook, and stores results in ChromaDB.

Embedder selection (via EMBEDDER env var):
  sentence-transformers (default) — all-MiniLM-L6-v2, downloaded from HuggingFace
  local                           — TF-IDF + LSA, no internet required

Run once before starting pipeline.py:
    python triage_engine/ingest_kb.py
    EMBEDDER=local python triage_engine/ingest_kb.py
"""

import json
import os
import sys
from pathlib import Path

import yaml
import chromadb


def load_config(path: str = "config.yaml") -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


def make_doc_text(rb: dict) -> str:
    """Concatenate key runbook fields into a single string for embedding."""
    symptoms = "; ".join(rb.get("symptoms", []))
    resolution = " ".join(rb.get("resolution_steps", []))
    return (
        f"{rb['title']}. "
        f"{rb['description']} "
        f"Symptoms: {symptoms}. "
        f"Resolution: {resolution}."
    )


def load_embedder(persist_dir: str):
    """Load the embedding model based on EMBEDDER env var."""
    embedder_type = os.getenv("EMBEDDER", "sentence-transformers").lower()

    if embedder_type == "local":
        from triage_engine.local_embedder import LocalEmbedder
        print("Using local TF-IDF+LSA embedder (EMBEDDER=local)")
        return embedder_type, LocalEmbedder()

    # Default: sentence-transformers
    try:
        from sentence_transformers import SentenceTransformer
        print("Loading embedding model (all-MiniLM-L6-v2)...")
        return "sentence-transformers", SentenceTransformer("all-MiniLM-L6-v2")
    except Exception as e:
        print(f"Warning: sentence-transformers failed ({e}). Falling back to local embedder.")
        from triage_engine.local_embedder import LocalEmbedder
        return "local", LocalEmbedder()


def main(config_path: str = "config.yaml") -> int:
    cfg = load_config(config_path)
    chroma_cfg = cfg["chromadb"]
    persist_dir = chroma_cfg["persist_dir"]
    collection_name = chroma_cfg["collection"]

    # ── Load runbooks ──────────────────────────────────────────────────────────
    runbooks_path = Path("data/runbooks.json")
    if not runbooks_path.exists():
        print(f"ERROR: {runbooks_path} not found. Run generate_data.py first.", file=sys.stderr)
        return 1

    with open(runbooks_path) as f:
        runbooks = json.load(f)
    print(f"Loaded {len(runbooks)} runbooks from {runbooks_path}")

    # ── Embed ──────────────────────────────────────────────────────────────────
    embedder_type, model = load_embedder(persist_dir)

    texts = [make_doc_text(rb) for rb in runbooks]

    if embedder_type == "local":
        # Fit on runbook corpus, then encode
        model.fit(texts)
        embeddings = model.encode(texts, normalize_embeddings=True)
        # Persist the fitted vectorizer alongside ChromaDB
        model_save_path = Path(persist_dir) / "local_embedder.pkl"
        model.save(model_save_path)
        print(f"✓ LocalEmbedder fitted and saved to {model_save_path}")
    else:
        print(f"Embedding {len(texts)} documents...")
        embeddings = model.encode(texts, show_progress_bar=True, normalize_embeddings=True)

    # ── ChromaDB ───────────────────────────────────────────────────────────────
    Path(persist_dir).mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=persist_dir)

    # Fresh collection on every ingest
    try:
        client.delete_collection(collection_name)
        print(f"Dropped existing collection '{collection_name}'")
    except Exception:
        pass

    # Use cosine space: distance = 1 - cosine_similarity
    collection = client.create_collection(
        name=collection_name,
        metadata={"hnsw:space": "cosine"},
    )

    collection.add(
        ids=[rb["id"] for rb in runbooks],
        embeddings=embeddings.tolist(),
        documents=texts,
        metadatas=[
            {
                "service": rb["service"],
                "error_type": rb["error_type"],
                "severity": rb["severity"],
                "runbook_id": rb["id"],
                "title": rb["title"],
                "escalate_if": rb.get("escalate_if", ""),
            }
            for rb in runbooks
        ],
    )

    count = collection.count()
    print(f"✓ ChromaDB collection '{collection_name}' → {count} documents in {persist_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
