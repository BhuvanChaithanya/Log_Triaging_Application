"""
Main triage pipeline.

Tails data/live_logs.jsonl as stream_logs.py writes to it,
runs each log through the LangGraph triage agent, prints rich
console output, and appends results to per-decision JSONL files.

Usage:
    # Terminal A
    python triage_engine/pipeline.py

    # Terminal B (after pipeline is running)
    python synthetic_data/stream_logs.py
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import yaml
from rich.console import Console
from rich.panel import Panel

from triage_engine.triage_agent import init_agent, build_graph, _blank_state

console = Console()


# ── Config ─────────────────────────────────────────────────────────────────────

def load_config(path: str = "config.yaml") -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


# ── Output helpers ─────────────────────────────────────────────────────────────

def write_output(decision: str, record: dict, output_dir: Path) -> None:
    filename_map = {
        "benign": "benign.jsonl",
        "junior": "junior_queue.jsonl",
        "senior": "senior_queue.jsonl",
    }
    out_file = output_dir / filename_map.get(decision, "unknown.jsonl")
    with open(out_file, "a") as f:
        f.write(json.dumps(record) + "\n")


def display_result(output: dict) -> None:
    decision = output["routing_decision"]
    log = output["log_entry"]
    score = output["confidence_score"]
    service = log.get("service", "unknown")
    ms = output.get("processing_time_ms", "?")

    if decision == "benign":
        console.print(
            f"[dim][BENIGN] {service:<35} score={score:.3f}  "
            f"{log.get('message', '')[:70]}[/dim]"
        )

    elif decision == "junior":
        rb_id = output.get("matched_runbook_id", "N/A")
        body = (
            f"[bold]Service:[/bold]  {service}\n"
            f"[bold]Runbook:[/bold]  {rb_id}   [bold]Confidence:[/bold] {score:.3f}   "
            f"[bold]⏱[/bold] {ms}ms\n"
            f"[bold]Error:[/bold]    {log.get('message', '')[:100]}\n\n"
            f"[bold]Hints:[/bold]\n{output.get('ai_hints', '')[:400]}"
        )
        console.print(Panel(body, title="[green]■ JUNIOR ROUTABLE[/green]", border_style="green"))

    elif decision == "senior":
        body = (
            f"[bold]Service:[/bold]  {service}\n"
            f"[bold]Score:[/bold]    {score:.3f} (no strong KB match)   [bold]⏱[/bold] {ms}ms\n"
            f"[bold]Error:[/bold]    {log.get('message', '')[:100]}\n\n"
            f"[bold]Hints:[/bold]\n{output.get('ai_hints', '')[:400]}"
        )
        console.print(Panel(body, title="[red]▲ SENIOR ROUTABLE[/red]", border_style="red"))


# ── Core processing ────────────────────────────────────────────────────────────

def process_log(log_entry: dict, agent) -> dict:
    """Run one log through the agent and return the final output dict."""
    t0 = time.time()
    result = agent.invoke(_blank_state(log_entry))
    ms = int((time.time() - t0) * 1000)
    output = result["final_output"]
    output["processing_time_ms"] = ms
    return output


def tail_and_process(
    live_file: Path,
    agent,
    output_dir: Path,
    poll_interval: float = 0.5,
) -> None:
    """
    Tail live_file from its current end, processing each new line.
    Runs until interrupted (Ctrl-C).
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {"benign": 0, "junior": 0, "senior": 0}

    console.print(f"\n[bold]Tailing:[/bold] {live_file}  (poll every {poll_interval}s)")
    console.print("Waiting for logs … press Ctrl-C to stop.\n")

    with open(live_file, "r") as f:
        f.seek(0, 2)  # jump to end — only process new lines
        try:
            while True:
                line = f.readline()
                if not line:
                    time.sleep(poll_interval)
                    continue
                line = line.strip()
                if not line:
                    continue

                try:
                    log_entry = json.loads(line)
                except json.JSONDecodeError:
                    continue

                output = process_log(log_entry, agent)
                decision = output["routing_decision"]
                counts[decision] = counts.get(decision, 0) + 1

                display_result(output)
                write_output(decision, output, output_dir)

        except KeyboardInterrupt:
            pass

    total = sum(counts.values())
    console.print(f"\n[bold]Pipeline stopped.[/bold]  Processed {total} logs.")
    console.print(f"  Benign: {counts['benign']}  Junior: {counts['junior']}  Senior: {counts['senior']}")


# ── Entrypoint ─────────────────────────────────────────────────────────────────

def main() -> None:
    from dotenv import load_dotenv
    load_dotenv()

    cfg = load_config()
    live_file = Path(cfg["stream"]["output_file"])
    output_dir = Path("data/output")

    console.print("[bold blue]═══ SRE Log Triage Engine ═══[/bold blue]")
    console.print(f"  Model:       {os.getenv('OLLAMA_MODEL', 'llama3')}")
    console.print(f"  Ollama URL:  {os.getenv('OLLAMA_BASE_URL', 'http://localhost:11434')}")
    console.print(f"  Skip LLM:    {os.getenv('SKIP_LLM', '0') == '1'}")
    console.print()
    console.print("Initialising agent (loading model + connecting to ChromaDB)…")

    init_agent()
    agent = build_graph()

    console.print("✓ Agent ready.\n")

    if not live_file.exists():
        live_file.parent.mkdir(parents=True, exist_ok=True)
        live_file.touch()

    tail_and_process(live_file, agent, output_dir)


if __name__ == "__main__":
    main()
