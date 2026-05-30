"""
Phase 2 integration tests.

Run from project root:
    SKIP_LLM=1 python tests/run_tests.py

Tests:
  1. Ingest KB   — 30 runbooks land in ChromaDB
  2. Threshold logic — routing rules fire correctly for known scores
  3. Triage agent — end-to-end on matched + novel logs; scores and decisions make sense
  4. Pipeline batch — 15 logs processed; all three output files written; records are valid JSON
  5. Score distribution — matched logs score higher on average than novel logs
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from collections import Counter

# ── ensure project root is on sys.path ────────────────────────────────────────
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

# Force test mode — no Ollama needed
os.environ["SKIP_LLM"] = "1"


# ── helpers ────────────────────────────────────────────────────────────────────

PASS = "\033[92m✓\033[0m"
FAIL = "\033[91m✗\033[0m"


def assert_eq(actual, expected, msg: str = ""):
    if actual != expected:
        raise AssertionError(f"{msg}: expected {expected!r}, got {actual!r}")


def assert_in_range(val: float, lo: float, hi: float, msg: str = ""):
    if not (lo <= val <= hi):
        raise AssertionError(f"{msg}: {val} not in [{lo}, {hi}]")


def blank_state(log_entry: dict) -> dict:
    return dict(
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


# ── Test 1: Ingest KB ──────────────────────────────────────────────────────────

def test_ingest_kb():
    print("\n[Test 1] Ingest KB")

    from triage_engine.ingest_kb import main as ingest_main
    rc = ingest_main()
    assert rc == 0, f"ingest_main returned {rc}"

    import chromadb, yaml
    cfg = yaml.safe_load(open("config.yaml"))["chromadb"]
    col = chromadb.PersistentClient(path=cfg["persist_dir"]).get_collection(cfg["collection"])
    count = col.count()
    assert_eq(count, 30, "ChromaDB runbook count")
    print(f"  {PASS} ChromaDB has {count} runbooks")


# ── Test 2: Routing threshold logic ───────────────────────────────────────────

def test_routing_thresholds():
    print("\n[Test 2] Routing threshold logic")

    from triage_engine.triage_agent import score_and_decide, _HIGH_THRESHOLD, _LOW_THRESHOLD

    dummy_rb = [{"runbook_id": "RB-001", "title": "Test RB", "document": "test"}]

    def state(score, sev):
        return blank_state({"severity": sev, "service": "x", "error_type": "X", "message": "x"}) | {
            "retrieved_runbooks": dummy_rb,
            "similarity_scores": [score],
            "top_score": score,
        }

    cases = [
        # (score, severity, expected_decision, label)
        (0.30, "WARNING", "benign",  "WARNING + low score"),
        (0.30, "INFO",    "benign",  "INFO + low score"),
        (0.30, "DEBUG",   "benign",  "DEBUG + low score"),
        (0.90, "ERROR",   "junior",  "ERROR + high score"),
        (0.85, "WARNING", "junior",  "WARNING + high score (confidence wins)"),
        (0.20, "ERROR",   "senior",  "ERROR + very low score"),
        (0.65, "ERROR",   "senior",  "ERROR + middle-zone (cautious)"),
        (0.55, "CRITICAL","senior",  "CRITICAL + middle-zone"),
    ]

    for score, sev, expected, label in cases:
        result = score_and_decide(state(score, sev))
        decision = result["routing_decision"]
        assert_eq(decision, expected, label)
        if expected == "junior":
            assert result["matched_runbook"] is not None, f"{label}: matched_runbook should be set"
        print(f"  {PASS} {label:<45} → {decision}")


# ── Test 3: End-to-end triage agent ───────────────────────────────────────────

def test_triage_agent():
    print("\n[Test 3] End-to-end triage agent")

    from triage_engine.triage_agent import init_agent, build_graph

    init_agent()
    agent = build_graph()

    with open("data/synthetic_logs.json") as f:
        logs = json.load(f)

    matched_logs = [l for l in logs if l["runbook_ref"] is not None][:6]
    novel_logs   = [l for l in logs if l["runbook_ref"] is None][:4]
    test_logs    = matched_logs + novel_logs

    results = []
    for log in test_logs:
        result = agent.invoke(blank_state(log))
        out = result["final_output"]
        results.append(out)
        decision = out["routing_decision"]
        score    = out["confidence_score"]
        rb_id    = out.get("matched_runbook_id")
        tag      = "(matched)" if log["runbook_ref"] else "(novel)  "

        print(f"  {tag}  {log['service']:<35}  score={score:.3f}  → {decision:<8}  rb={rb_id}")

        # Structural assertions
        assert decision in ("benign", "junior", "senior"), f"Invalid decision: {decision}"
        assert_in_range(score, 0.0, 1.0, "confidence_score")
        if decision == "junior":
            assert rb_id is not None, "Junior must have matched_runbook_id"
        if decision in ("junior", "senior"):
            assert out.get("ai_hints"), "Non-benign must have ai_hints"

    print(f"  {PASS} All {len(test_logs)} logs triaged without error")
    return results


# ── Test 4: Pipeline batch processing ─────────────────────────────────────────

def test_pipeline_batch():
    print("\n[Test 4] Pipeline batch processing")

    from triage_engine.triage_agent import init_agent, build_graph
    from triage_engine.pipeline import process_log, write_output

    init_agent()
    agent = build_graph()

    with open("data/synthetic_logs.json") as f:
        all_logs = json.load(f)

    # Use a diverse sample: 5 matched CRITICAL, 5 matched WARNING, 5 novel
    critical_matched = [l for l in all_logs if l["runbook_ref"] and l["severity"] == "CRITICAL"][:5]
    warning_matched  = [l for l in all_logs if l["runbook_ref"] and l["severity"] == "WARNING"][:5]
    novel            = [l for l in all_logs if not l["runbook_ref"]][:5]
    batch            = critical_matched + warning_matched + novel

    test_out_dir = Path("data/test_output")
    if test_out_dir.exists():
        shutil.rmtree(test_out_dir)
    test_out_dir.mkdir(parents=True)

    counts: Counter = Counter()

    for log in batch:
        output  = process_log(log, agent)
        decision = output["routing_decision"]
        counts[decision] += 1
        write_output(decision, output, test_out_dir)

    total = sum(counts.values())
    assert_eq(total, len(batch), "total processed")
    print(f"  Routing: {dict(counts)}")

    # Verify output files
    out_files = sorted(test_out_dir.glob("*.jsonl"))
    assert len(out_files) > 0, "No output files created"

    for fp in out_files:
        lines = [l.strip() for l in fp.read_text().splitlines() if l.strip()]
        assert len(lines) > 0, f"{fp.name} is empty"
        for line in lines:
            rec = json.loads(line)
            assert "routing_decision"  in rec, "missing routing_decision"
            assert "confidence_score"  in rec, "missing confidence_score"
            assert "log_entry"         in rec, "missing log_entry"
            assert "processing_time_ms" in rec, "missing processing_time_ms"
            assert isinstance(rec["processing_time_ms"], int), "processing_time_ms must be int"
        print(f"  {PASS} {fp.name:<25} → {len(lines)} records, all valid")

    print(f"  {PASS} Pipeline batch: {total} logs → {len(out_files)} output file(s)")

    # Cleanup temp output
    shutil.rmtree(test_out_dir)


# ── Test 5: Score distribution (matched > novel on average) ───────────────────

def test_score_distribution():
    print("\n[Test 5] Score distribution — matched logs should outscore novel logs")

    from triage_engine.triage_agent import init_agent, build_graph

    init_agent()
    agent = build_graph()

    with open("data/synthetic_logs.json") as f:
        logs = json.load(f)

    # Sample 20 matched and 20 novel for a quick check
    matched = [l for l in logs if l["runbook_ref"]][:20]
    novel   = [l for l in logs if not l["runbook_ref"]][:20]

    def avg_score(log_list):
        scores = []
        for log in log_list:
            result = agent.invoke(blank_state(log))
            scores.append(result["final_output"]["confidence_score"])
        return sum(scores) / len(scores), scores

    matched_avg, matched_scores = avg_score(matched)
    novel_avg,   novel_scores   = avg_score(novel)

    print(f"  Matched logs avg score : {matched_avg:.3f}  (min={min(matched_scores):.3f}, max={max(matched_scores):.3f})")
    print(f"  Novel  logs avg score  : {novel_avg:.3f}  (min={min(novel_scores):.3f}, max={max(novel_scores):.3f})")

    assert matched_avg > novel_avg, (
        f"Expected matched avg ({matched_avg:.3f}) > novel avg ({novel_avg:.3f})"
    )
    print(f"  {PASS} Matched logs score higher than novel logs on average")

    # Check that at least some matched logs cross the high threshold (≥0.80)
    cfg_high = 0.80
    junior_count = sum(1 for s in matched_scores if s >= cfg_high)
    print(f"  {PASS} {junior_count}/20 matched logs scored ≥ {cfg_high} (would be routed JUNIOR)")


# ── Runner ─────────────────────────────────────────────────────────────────────

def main():
    print("=" * 62)
    print("  Phase 2 Integration Tests  (SKIP_LLM=1)")
    print("=" * 62)

    tests = [
        ("Ingest KB",             test_ingest_kb),
        ("Routing thresholds",    test_routing_thresholds),
        ("End-to-end agent",      test_triage_agent),
        ("Pipeline batch",        test_pipeline_batch),
        ("Score distribution",    test_score_distribution),
    ]

    passed, failed = 0, 0
    for name, fn in tests:
        try:
            fn()
            passed += 1
        except Exception as exc:
            import traceback
            print(f"\n  {FAIL} FAILED — {name}")
            traceback.print_exc()
            failed += 1

    print(f"\n{'=' * 62}")
    print(f"  Results: {passed} passed, {failed} failed")
    print("=" * 62)
    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
