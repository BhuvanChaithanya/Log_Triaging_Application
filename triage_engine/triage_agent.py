"""
LangGraph triage agent.

State flows:
    flatten_log → retrieve_context → score_and_decide
        → (benign)  format_output → END
        → (junior)  generate_hints → format_output → END
        → (senior)  generate_hints → format_output → END

Environment variables:
    EMBEDDER      sentence-transformers (default) | local (TF-IDF+LSA, no internet)
    OLLAMA_MODEL      default: llama3
    OLLAMA_BASE_URL   default: http://localhost:11434
    OLLAMA_API_KEY    default: (empty)
    SKIP_LLM          set to "1" to bypass the LLM and return canned hints (for testing)
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

import yaml
import chromadb
from langgraph.graph import StateGraph, END
from typing_extensions import TypedDict


# ── State ──────────────────────────────────────────────────────────────────────

class TriageState(TypedDict):
    log_entry: dict
    log_text: str
    retrieved_runbooks: list
    similarity_scores: list
    top_score: float
    routing_decision: str          # "benign" | "junior" | "senior"
    matched_runbook: Optional[dict]
    ai_hints: str
    final_output: dict


# ── Module-level singletons (set by init_agent) ────────────────────────────────

_model = None
_collection = None
_llm = None
_top_k: int = 3
_HIGH_THRESHOLD: float = 0.80
_LOW_THRESHOLD: float = 0.50


def load_config(path: str = "config.yaml") -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


def _load_embedding_model(persist_dir: str):
    """Load embedder: sentence-transformers or local TF-IDF fallback."""
    embedder_type = os.getenv("EMBEDDER", "sentence-transformers").lower()

    if embedder_type == "local":
        from triage_engine.local_embedder import LocalEmbedder
        model_path = Path(persist_dir) / "local_embedder.pkl"
        if not model_path.exists():
            raise FileNotFoundError(
                f"Local embedder not found at {model_path}. "
                "Run ingest_kb.py with EMBEDDER=local first."
            )
        return LocalEmbedder.load(model_path)

    # Default: sentence-transformers
    try:
        from sentence_transformers import SentenceTransformer
        return SentenceTransformer("all-MiniLM-L6-v2")
    except Exception as e:
        print(f"Warning: sentence-transformers failed ({e}). Falling back to local embedder.")
        from triage_engine.local_embedder import LocalEmbedder
        model_path = Path(persist_dir) / "local_embedder.pkl"
        return LocalEmbedder.load(model_path)


def init_agent(config_path: str = "config.yaml") -> None:
    """Load embedding model, connect to ChromaDB, optionally init the LLM."""
    global _model, _collection, _llm, _top_k, _HIGH_THRESHOLD, _LOW_THRESHOLD

    cfg = load_config(config_path)
    _HIGH_THRESHOLD = float(cfg["thresholds"]["high_confidence"])
    _LOW_THRESHOLD = float(cfg["thresholds"]["low_confidence"])

    chroma_cfg = cfg["chromadb"]
    _top_k = int(chroma_cfg["top_k"])

    if _model is None:
        _model = _load_embedding_model(chroma_cfg["persist_dir"])

    if _collection is None:
        client = chromadb.PersistentClient(path=chroma_cfg["persist_dir"])
        _collection = client.get_collection(chroma_cfg["collection"])

    skip_llm = os.getenv("SKIP_LLM", "0") == "1"
    if not skip_llm and _llm is None:
        from langchain_ollama import ChatOllama
        _llm = ChatOllama(
            model=os.getenv("OLLAMA_MODEL", "llama3"),
            base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
            client_kwargs={
                "headers": {
                    "Authorization": f"Bearer {os.getenv('OLLAMA_API_KEY', '')}"
                }
            },
        )


# ── Nodes ──────────────────────────────────────────────────────────────────────

def flatten_log(state: TriageState) -> TriageState:
    """Concatenate log fields into a single string for embedding."""
    log = state["log_entry"]
    log_text = " ".join(filter(None, [
        log.get("service", ""),
        log.get("error_type", ""),
        log.get("message", ""),
        log.get("stack_trace", ""),
    ]))
    return {**state, "log_text": log_text}


def retrieve_context(state: TriageState) -> TriageState:
    """Embed log_text and query ChromaDB for top-k runbooks."""
    embedding = _model.encode(
        [state["log_text"]], normalize_embeddings=True
    )[0].tolist()

    results = _collection.query(
        query_embeddings=[embedding],
        n_results=_top_k,
        include=["documents", "metadatas", "distances"],
    )

    # ChromaDB cosine space: distance = 1 - cosine_sim → sim = 1 - distance
    distances = results["distances"][0]
    similarities = [round(max(0.0, min(1.0, 1.0 - d)), 4) for d in distances]

    runbooks = []
    for meta, doc in zip(results["metadatas"][0], results["documents"][0]):
        runbooks.append({**meta, "document": doc})

    return {
        **state,
        "retrieved_runbooks": runbooks,
        "similarity_scores": similarities,
        "top_score": similarities[0] if similarities else 0.0,
    }


def score_and_decide(state: TriageState) -> TriageState:
    """
    Routing logic:
      - severity in {DEBUG, INFO, WARNING} AND top_score < HIGH → benign
      - top_score >= HIGH                                        → junior
      - top_score < LOW  (or middle zone LOW ≤ score < HIGH)   → senior (cautious)
    """
    score = state["top_score"]
    severity = state["log_entry"].get("severity", "ERROR").upper()
    benign_severities = {"DEBUG", "INFO", "WARNING"}

    if severity in benign_severities and score < _HIGH_THRESHOLD:
        decision = "benign"
        matched = None
    elif score >= _HIGH_THRESHOLD:
        decision = "junior"
        matched = state["retrieved_runbooks"][0] if state["retrieved_runbooks"] else None
    else:
        # score < LOW_THRESHOLD or middle zone → prefer caution
        decision = "senior"
        matched = None

    return {**state, "routing_decision": decision, "matched_runbook": matched}


def generate_hints(state: TriageState) -> TriageState:
    """Call the LLM to produce a junior fix summary or senior root-cause hints."""
    skip_llm = os.getenv("SKIP_LLM", "0") == "1"

    if skip_llm:
        if state["routing_decision"] == "junior":
            rb = state["matched_runbook"] or {}
            hints = (
                f"[TEST MODE — LLM skipped]\n"
                f"Apply runbook '{rb.get('title', 'N/A')}'.\n"
                f"Escalate if: {rb.get('escalate_if', 'N/A')}"
            )
        else:
            log = state["log_entry"]
            hints = (
                f"[TEST MODE — LLM skipped]\n"
                f"Novel error in {log.get('service')} ({log.get('error_type')}).\n"
                f"Suggested diagnostics:\n"
                f"  1) Check recent deploys to affected service\n"
                f"  2) Inspect upstream dependencies for degradation\n"
                f"  3) Review resource utilisation (CPU / memory / disk / network)"
            )
        return {**state, "ai_hints": hints}

    log = state["log_entry"]

    if state["routing_decision"] == "junior":
        rb = state["matched_runbook"] or {}
        prompt = (
            "You are an SRE assistant helping a junior engineer resolve an incident.\n\n"
            f"Service: {log.get('service')}\n"
            f"Error type: {log.get('error_type')}\n"
            f"Message: {log.get('message')}\n\n"
            f"Matched runbook: {rb.get('title', 'N/A')}\n"
            f"Runbook detail: {rb.get('document', '')}\n\n"
            "Summarise the runbook as a numbered step-by-step fix the junior engineer "
            "can follow immediately. Be concise (max 150 words)."
        )
    else:
        prompt = (
            "You are an SRE assistant helping a senior engineer investigate a novel incident.\n\n"
            f"Service: {log.get('service')}\n"
            f"Error type: {log.get('error_type')}\n"
            f"Message: {log.get('message')}\n"
            f"Stack trace (truncated):\n{log.get('stack_trace', '')[:600]}\n\n"
            f"No strong knowledge-base match found (top similarity score: {state['top_score']:.2f}).\n\n"
            "Suggest exactly 3 possible root causes and a specific diagnostic step for each. "
            "Be concise (max 150 words)."
        )

    response = _llm.invoke(prompt)
    hints = response.content if hasattr(response, "content") else str(response)
    return {**state, "ai_hints": hints}


def format_output(state: TriageState) -> TriageState:
    """Assemble the final output dict (processing_time_ms filled by pipeline.py)."""
    log = state["log_entry"]
    rb = state["matched_runbook"]

    output = {
        "timestamp": log.get("timestamp"),
        "log_entry": log,
        "routing_decision": state["routing_decision"],
        "confidence_score": state["top_score"],
        "matched_runbook_id": rb.get("runbook_id") if rb else None,
        "ai_hints": state.get("ai_hints", ""),
        "processing_time_ms": None,  # filled by pipeline.py
    }
    return {**state, "final_output": output}


# ── Router ─────────────────────────────────────────────────────────────────────

def _route_after_decision(state: TriageState) -> str:
    if state["routing_decision"] == "benign":
        return "format_output"
    return "generate_hints"


# ── Graph builder ──────────────────────────────────────────────────────────────

def build_graph():
    """Compile and return the LangGraph agent."""
    graph = StateGraph(TriageState)

    graph.add_node("flatten_log", flatten_log)
    graph.add_node("retrieve_context", retrieve_context)
    graph.add_node("score_and_decide", score_and_decide)
    graph.add_node("generate_hints", generate_hints)
    graph.add_node("format_output", format_output)

    graph.set_entry_point("flatten_log")
    graph.add_edge("flatten_log", "retrieve_context")
    graph.add_edge("retrieve_context", "score_and_decide")
    graph.add_conditional_edges(
        "score_and_decide",
        _route_after_decision,
        {
            "format_output": "format_output",
            "generate_hints": "generate_hints",
        },
    )
    graph.add_edge("generate_hints", "format_output")
    graph.add_edge("format_output", END)

    return graph.compile()


def _blank_state(log_entry: dict) -> TriageState:
    """Convenience: blank initial state from a log dict."""
    return TriageState(
        log_entry=log_entry,
        log_text="",
        retrieved_runbooks=[],
        similarity_scores=[],
        top_score=0.0,
        routing_decision="",
        matched_runbook=None,
        ai_hints="",
        final_output={},
    )
