# Chessability

Chessability is a Dynamic AI Chess Coach project that combines a chess engine, LLM-generated coaching, voice features, and board-state interaction in a browser based interface. The main runtime is a Flask backend with a single page frontend, plus an evaluation harness used to generate evidence for the final report.

## Main Features

- Interactive chess board with move input, undo, reset, FEN loading, and board flipping
- Play-vs-AI mode using Stockfish for move selection
- Coaching for the user's last move and the AI's last move
- Position level analysis for overview, tactics, and strategy
- Voice output for reading explanations aloud
- Board image upload flow for applying a recognized position
- Fixed 25 position evaluation harness with latency and explanation reporting

## Project Structure

- `server.py`
  Main Flask backend and API entrypoint
- `frontend/index.html`
  Main browser UI
- `core/`
  Engine, orchestration, explanation, board, concept-detection, and vision modules
- `tests/`
  Small local verification test for the board manager
- `run_evaluation.py`
  Fixed evaluation harness
- `eval_positions.json`
  Evaluation dataset
- `make_eval_tables.py`
  Helper script to print markdown tables from CSV output
- `PROJECT_FULL_CONTEXT.md`
  Full technical context for the final report
- `PHASE_1_SUMMARY.md`, `PHASE_2_SUMMARY.md`
  Development summaries used during the project
- `app.py`
  Legacy Streamlit prototype retained for reference; not the primary app

## Requirements

- Python 3.11+
- Installed Python packages from `requirements.txt`
- Stockfish engine binary

This repo currently includes `stockfish_engine.exe` for Windows. If you run on macOS or Linux, place a compatible binary in the project root named `stockfish_engine`.

## Setup

Install dependencies:

```bash
pip install -r requirements.txt
```

Set a Groq API key if you want live LLM explanations:

```bash
set GROQ_API_KEY=your_key_here
```

On PowerShell:

```powershell
$env:GROQ_API_KEY="your_key_here"
```

If no LLM is available, some analysis routes may fall back to simpler responses.

## Run The App

Start the backend:

```bash
python server.py
```

Then open:

```text
http://localhost:5000
```

## Run The Evaluation Harness

Standard run:

```bash
python run_evaluation.py
```

Deterministic fallback run without LLM:

```bash
python run_evaluation.py --no-llm --cache-off
```

Print markdown summary tables from the generated CSV:

```bash
python make_eval_tables.py
```

## Evaluation Outputs Included

The repository includes generated evaluation artefacts used in the report:

- `evaluation_summary.md`
- `evaluation_results.csv`
- `evaluation_results.json`
- `evaluation_results_with_explanations.csv`

## Notes For Markers

- The primary application is `server.py` plus `frontend/index.html`
- `app.py` is an earlier prototype and is not the main submission runtime
- The evaluation harness and report context files are included so the system can be reviewed without reconstructing prior project history
