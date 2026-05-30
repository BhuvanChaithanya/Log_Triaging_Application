# Log Triaging Application

Welcome to the **Log Triaging Application**! This project is a beginner-friendly simulation of an automated, AI-powered system designed to monitor live application logs, diagnose issues, and pull actionable resolution steps (from "Runbooks").

It uses **LangChain / LangGraph** to orchestrate the AI Agent, your local **Ollama** instance to evaluate logs using an LLM (Large Language Model), and **ChromaDB** to store and search for solutions semantically.

---

## 🏗️ How It Works (The Architecture)

1. **Synthetic Data Generation**: Creates a fake incident history (logs) and a set of Runbooks (JSON files containing resolution steps for known issues).
2. **Knowledge Base Ingestion**: Reads the Runbooks and stores them in a local Vector Database (ChromaDB) so the AI can search for them based on meaning.
3. **Log Streamer**: Simulates a live server by slowly writing the synthetic logs to a stream file.
4. **Triage Engine**: Constantly watches the live stream, parses new error logs, asks the AI (Ollama) to match it with the best Runbook from ChromaDB, and outputs a diagnostic result.

---

## 🛠 Prerequisites

Before starting, map out what you need:
- **Python 3.9+**: For the code engine.
- **Ollama**: To run the AI model locally without needing external APIs.
  - Install Ollama from [ollama.com](https://ollama.com)
  - Start it up, then pull and run the Llama3 model by opening a terminal and typing: 
    ```bash
    ollama run llama3
    ```

---

## 🚀 Running from Scratch (Step-by-Step)

Follow these steps exactly to run the entire demo on your local machine.

### Step 1: Install Python Dependencies
Open your terminal at the root of the project (where this README is) and install the required packages:
```bash
pip install -r requirements.txt
```

### Step 2: Generate Fake Logs & Runbooks
We need logs and runbook solutions to triage. Run the data generator script:
```bash
python synthetic_data/generate_data.py
```
*This will create `data/runbooks.json` and `data/synthetic_logs.json`.*

### Step 3: Ingest Runbooks into ChromaDB (Knowledge Base)
Take the generated runbooks and embed them into our searchable VectorDB.
```bash
python triage_engine/ingest_kb.py
```
*(Note: If you want to run this without downloading the HuggingFace `sentence-transformers` model, you can run: `EMBEDDER=local python triage_engine/ingest_kb.py`)*

### Step 4: Start the Triage Pipeline (Terminal A)
Start the brain of the application. The pipeline will watch the `data/live_logs.jsonl` file for any new arriving logs and process them.
```bash
python triage_engine/pipeline.py
```
*Leave this terminal open and running. It will wait for logs to arrive.*

*💡 Hint: If you don't have Ollama installed and just want to test if it runs, you can bypass the LLM processing by typing: `SKIP_LLM=1 python triage_engine/pipeline.py`*

### Step 5: Start the Log Streamer (Terminal B)
Open a **new, second terminal window** in the same project directory. We will now stream the fake logs to trigger the pipeline!
```bash
python synthetic_data/stream_logs.py
```

### 🎉 Watch it in Action!
Go back to **Terminal A**. You should start seeing a rich console dashboard outputting automated decisions, classifying errors, and mapping them to specific runbooks with exact resolution commands! All results will be saved into the `data/output/` directory.

---

## 📁 Directory Structure Breakdown

```text
Log_Triaging_Application/
├── config.yaml                   # Core configurations (pipeline settings)
├── requirements.txt              # Required python packages
├── README.md                     # This file!
├── chromadb/                     # Local vector database storage (generated)
├── data/
│   ├── runbooks.json             # Our dictionary of known solutions (generated)
│   ├── synthetic_logs.json       # Our simulated historical logs (generated)
│   └── output/                   # Where the triage engine saves its decisions
├── synthetic_data/
│   ├── generate_data.py          # Script to generate fake data
│   └── stream_logs.py            # Simulates live traffic by streaming logs
├── tests/
│   └── run_tests.py              # Suite of automated tests
└── triage_engine/
    ├── ingest_kb.py              # Script to upload runbooks into ChromaDB
    ├── local_embedder.py         # Handles translating text into vectors
    ├── pipeline.py               # The main engine that interprets logs
    └── triage_agent.py           # The LangGraph orchestration logic calling Ollama
```

Enjoy exploring your Log Triaging platform! Make edits to the `generate_data.py` to add new types of errors and watch how the AI adapts!