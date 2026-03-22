# PROJECT_FULL_CONTEXT

## 1. Project Overview

### Project Name
Chessability

### System Description
Chessability is a local-first chess training application that combines a browser chess interface, Stockfish engine analysis, and LLM-generated coaching explanations. A user can play moves on an interactive board, request hints, ask for analysis of the last move, run board-level analysis modes (position/tactics/plans/best move), switch into vs-AI mode, and use speech input/output features. The backend exposes REST endpoints that coordinate game state, engine evaluations, concept tags, and explanation generation. The current implementation also includes a vision extraction module (`core/vision_module.py`), but the active production route for image upload currently applies a fixed mapped FEN in `server.py`.

### High-Level Architecture Summary
- UI layer: `frontend/index.html` (single-page HTML/CSS/vanilla JS) rendered by Flask.
- API layer: `server.py` (Flask + JSON routes).
- Chess state layer: `core/board_manager.py` (python-chess wrapper).
- Engine layer: `core/engine_module.py` (Stockfish via UCI subprocess).
- Rule tagging layer: `core/concept_detector.py` (static heuristics).
- LLM layer: `core/explanation_module.py` (Groq or Ollama, timeout + cache).
- Composition layer: `core/orchestrator.py` (engine + concepts + explainer orchestration).
- Legacy prototype retained: `app.py` (Streamlit app, no longer primary runtime).

### Current Completion Status

Fully working:
- Interactive board play with legal move validation.
- Undo/reset/new-game flows.
- FEN loading.
- Hint flow (two-stage reveal).
- Last-move analysis and AI-move explanation.
- Position/tactics/strategy/best-move analysis endpoints.
- Play-vs-AI mode with automatic AI turns.
- Board orientation switch (white-bottom/black-bottom).
- Voice input (speech-to-text move parsing) and voice output (text-to-speech explanation playback).
- Endpoint-level and explainer-level response caching.
- Groq provider integration with Windows user environment fallback for API key loading.

Partially working:
- Skill-level model is stored but not consumed in prompt logic.
- Vision module contains a full extraction pipeline but is not currently used by active upload route.
- `analyze-best-moves` API exists but no dedicated visible button in current sidebar analysis section.
- `last_analysis` state key exists but is not populated by active backend routes.

Planned/not implemented:
- Persistent storage (sessions, users, history) beyond in-memory process state.
- Multi-user isolation.
- Full automated API/UI test suite.
- Production deployment hardening (WSGI server, auth, observability, rate limiting).

---

## 2. System Architecture (REAL IMPLEMENTATION)

### 2.1 Frontend Structure (Actual)
Framework: No frontend framework. Single static HTML file with inline CSS and vanilla JavaScript.

Implemented in `frontend/index.html`:
- Board rendering from FEN (`renderBoard`) using DOM-generated 8x8 grid.
- Controls: hint, undo, reset, switch board orientation, mode toggle, skill-level selection, FEN modal, board-image picker.
- Analysis actions: last move, AI last move, position, tactics, strategy.
- API communication: `fetch()` calls to `/api/*`.
- Voice output: Web Speech API (`speechSynthesis`).
- Voice input: `SpeechRecognition` / `webkitSpeechRecognition`.
- UI state guards: `moveInProgress`, `aiMoveInProgress`, `boardLoadInProgress`, `pendingBoardReload`, `boardFlipped`.

Primary frontend communication style:
- Asynchronous `fetch` calls to Flask JSON endpoints.
- No WebSocket, no server-sent events.

### 2.2 Backend Structure (Actual)
Framework: Flask (`server.py`) with CORS enabled.

Primary responsibilities:
- Serve SPA static frontend.
- Maintain in-memory game/application state via global `game_state` dict.
- Validate/make/undo/reset/load moves through `BoardManager`.
- Call Stockfish via `Orchestrator.engine`.
- Call concept tagging via `Orchestrator.concepts`.
- Call LLM explanation via `Orchestrator.explainer`.
- Provide analysis endpoint caching (`analysis_cache` by route + FEN, TTL controlled by env).

### 2.3 Orchestrator Design
`core/orchestrator.py` is intentionally small and composes 3 subsystems:
- `EngineModule` for numerical move assessment.
- `ConceptDetector` for tactical/positional tags.
- `ExplanationModule` for natural-language coaching.

Main method:
- `process_move(fen, user_move, is_ai_move=False)`:
  1. engine analyze
  2. concept detect
  3. explanation generate
  4. return merged payload

### 2.4 Engine Integration Layer
`core/engine_module.py`:
- Uses subprocess UCI protocol per call.
- Commands sequence: `uci`, `isready`, `position fen ...`, `go movetime ...`, parse `bestmove`, `quit`.
- Returns `{best_move, cp, mate}`.
- Move-quality analysis performs multiple evaluations:
  - baseline best from original position,
  - evaluation after user move,
  - evaluation after engine best move,
  then compares scores and classifies quality.

### 2.5 LLM Integration Layer
`core/explanation_module.py`:
- Provider abstraction supports `groq` and `ollama`.
- Configurable through env vars (temperature, max tokens, timeout, cache TTL, fallback toggle).
- Groq request path: `chat.completions.create(...)` with user-only prompt messages.
- Timeout wrapper via `ThreadPoolExecutor` and `future.result(timeout=...)`.
- In-memory LRU-style cache (OrderedDict) for generated text.

### 2.6 Pattern Detection System
`core/concept_detector.py` is fully rule-based (no ML training component):
- `King in Check` if `board.is_check()`.
- `Endgame Phase` when both queens absent.
- Absolute pins for side-to-move pieces (`board.is_pinned`).
- `Center Tension` only if both sides have center pawns (`d4/e4/d5/e5`).
- Fork opportunity when a side-to-move piece attacks >=2 opponent pieces.
- Hanging piece when side-to-move piece is attacked and undefended.

### 2.7 User Model (Implemented Level)
Implemented user state is lightweight and non-persistent:
- `skill_level` (`Beginner`/`Intermediate`/`Advanced`) stored via `/api/skill-level`.
- `play_mode` (`analyze` or `play_vs_ai`).
- `user_color` (`white` or `black`).
- `last_user_move_data` and `last_ai_move_data` used for targeted analysis/explanation endpoints.

Important: `skill_level` is currently stored but not injected into prompt text in backend endpoints.

### 2.8 Data Storage
No database.

Data is process-memory only:
- Global `game_state` in `server.py`.
- Frontend runtime variables in browser JS.

Persistence behavior:
- Restarting server resets backend state.
- Frontend explicitly calls `/api/reset` on DOMContentLoaded, forcing standard start position on load.

### 2.9 API Structure (Routes and Purpose)

| Route | Method(s) | Purpose | Request Body | Key Response Fields |
|---|---|---|---|---|
| `/` | GET | Serve `frontend/index.html` | none | HTML page |
| `/api/ping` | GET | Backend health check | none | `status`, `message` |
| `/api/board` | GET | Get board state | none | `fen`, `move_history`, `whose_turn`, `is_game_over` |
| `/api/captured-pieces` | GET | Captured-piece display lists | none | `white_captured`, `black_captured` |
| `/api/move` | POST | Validate and apply user move | `{from,to,promotion?}` | `success`, `fen` |
| `/api/hint` | GET | Engine best-move hint | none | `best_move`, `from`, `to`, `promotion` |
| `/api/analyze-last-move` | POST | Analyze tracked last user move | empty/none | move analysis payload + `explanation_source` |
| `/api/explain-ai-move` | POST | Explain tracked last AI move | empty/none | analysis payload + `explanation_source` |
| `/api/undo` | POST | Undo last move | none | `success`, `fen`, `move_history` |
| `/api/reset` | POST | Reset board to standard start | none | `success`, `fen` |
| `/api/load-fen` | POST | Load custom FEN | `{fen}` | `success`, `fen` |
| `/api/last-analysis` | GET | Return stored analysis state | none | `last_analysis` dict (currently usually empty) |
| `/api/play-mode` | POST | Set analyze/vs-AI and color | `{mode,color}` | `success`, `play_mode`, `user_color` |
| `/api/ai-move` | GET | Generate and apply AI move | none | `success`, `move`, `from`, `to`, `promotion`, `fen` |
| `/api/skill-level` | POST | Store skill level | `{skill_level}` or `{level}` | `success`, `skill_level` |
| `/api/analyze-board-image` | POST | Image upload route | `{image_data or image_url}` | currently hardcoded board-apply response |
| `/api/analyze-position` | GET/POST/OPTIONS | Position overview explanation | none | `quality`, `explanation`, `explanation_source` |
| `/api/analyze-threats` | GET/POST/OPTIONS | Tactical threats explanation | none | `quality`, `concept_tags`, `explanation` |
| `/api/analyze-plans` | GET/POST/OPTIONS | Strategic plans explanation | none | `quality`, `explanation` |
| `/api/analyze-best-moves` | GET/POST/OPTIONS | Best move + explanation | none | `quality`, `best_move`, `explanation` |

### 2.10 Component Communication
- Browser to backend: REST JSON (`fetch`) async calls.
- Backend internals: direct synchronous Python function calls.
- Engine: subprocess stdin/stdout (UCI protocol).
- LLM: HTTPS API via SDK (`groq`) or local model API via `ollama` Python module.
- No queue workers, no message broker, no async task runner.

---

## 3. File & Folder Structure

```text
project_root/
|-- .github/
|   `-- copilot-instructions.md
|-- core/
|   |-- __init__.py
|   |-- board_manager.py
|   |-- concept_detector.py
|   |-- engine_module.py
|   |-- explanation_module.py
|   |-- orchestrator.py
|   `-- vision_module.py
|-- frontend/
|   `-- index.html
|-- tests/
|   `-- test_board_manager_runner.py
|-- tools/
|   `-- simulate_ui.py
|-- venv/                       (local virtual environment, third-party packages)
|-- app.py                      (legacy Streamlit prototype app)
|-- main.py                     (debug scenario runner)
|-- ollama_test.py              (manual Ollama connectivity test script)
|-- PHASE_1_SUMMARY.md
|-- PHASE_2_SUMMARY.md
|-- requirements.txt
|-- server.py                   (active Flask backend)
|-- stockfish_engine.exe
`-- test_engine.py              (manual Stockfish smoke test)
```

### Important File Purpose Details
- `server.py`: Active runtime backend. Defines global state, route handlers, caching, provider config, and analysis flows.
- `frontend/index.html`: Active runtime frontend SPA.
- `core/board_manager.py`: Board legality/state/history API around python-chess.
- `core/engine_module.py`: Stockfish interface + move grading algorithm.
- `core/concept_detector.py`: Rule-based concept tagging.
- `core/explanation_module.py`: LLM provider abstraction and text generation.
- `core/orchestrator.py`: Integrates engine/concepts/explainer for move-level analysis.
- `core/vision_module.py`: Extensive vision pipeline implementation (currently not used by active image upload route).
- `app.py`: Earlier Streamlit implementation retained in repo; not the primary web app now.
- `tests/test_board_manager_runner.py`: Direct-run assertion tests for board manager behavior.

---

## 4. Core Algorithms (Very Important)

### 4.1 Move Quality Classification

#### Description
Implemented in `EngineModule.analyze(fen, user_move)`.
Classification is based on engine-evaluated score loss relative to best move from same position.

#### Logic Explanation
1. Evaluate original position to get engine best move (`baseline`).
2. Validate user move legality.
3. Evaluate resulting position after user move.
4. Evaluate resulting position after baseline best move.
5. Convert both evaluations to mover perspective (negate because after move, side-to-move is opponent).
6. Compute `diff = best_score - user_score`.
7. Map diff to quality label.

#### Thresholds Used
- `diff >= 300`: `Blunder`
- `150 <= diff < 300`: `Mistake`
- `50 <= diff < 150`: `Inaccuracy`
- `-10 <= diff < 50`: `Good`
- `diff < -10`: `Excellent`

Additional scoring behavior:
- Mate values are collapsed to +/-10000 before sign normalization.

#### Pseudocode
```text
function classify_move(fen, user_move):
    baseline = run_engine(fen, movetime=move_analysis_ms)
    if baseline.best_move == Unknown:
        return quality=Unknown

    if user_move illegal on fen:
        return quality=Illegal

    fen_after_user = apply(fen, user_move)
    user_eval = run_engine(fen_after_user, movetime=move_analysis_ms)

    fen_after_best = apply(fen, baseline.best_move)
    best_eval = run_engine(fen_after_best, movetime=move_analysis_ms)

    user_score = normalize_to_mover_perspective(user_eval)
    best_score = normalize_to_mover_perspective(best_eval)

    diff = best_score - user_score

    if diff >= 300: quality = Blunder
    elif diff >= 150: quality = Mistake
    elif diff >= 50: quality = Inaccuracy
    elif diff >= -10: quality = Good
    else: quality = Excellent

    return quality, diff, baseline.best_move, user_score, best_score
```

#### Design Reasoning
- Uses same-position comparison instead of absolute eval to reduce context variance.
- Centipawn thresholds are simple and understandable for user feedback tiers.
- Mover-perspective normalization avoids sign mistakes from side-to-move flip after each move.

#### Edge Cases
- Baseline parse failure -> `Unknown` quality.
- Illegal move -> `Illegal` quality.
- Engine exceptions -> `Error` quality.
- Rare case: user move better than baseline because of search variance -> `Excellent` with negative diff.

---

### 4.2 Engine Grounding Strategy

#### Description
The LLM is grounded with deterministic engine/context values before explanation generation.

#### What is Included in Prompt
Move explanation prompts (`ExplanationModule.generate`) include:
- Exact moved piece name derived from board state (`_identify_piece`).
- From/to squares.
- Engine-assigned move quality.
- Engine best move.
- Detected tactical tags.

Position-level endpoint prompts include:
- Full current FEN.
- Approx eval in pawns (derived from engine cp).
- Mode-specific instruction block (position/tactics/plans).

#### What is Excluded
- Full engine principal variation lines.
- Search tree depth details.
- Explicit move list candidates beyond best move in move-mode.
- Any external game database or opening book data.

#### Hallucination Prevention Mechanisms
Implemented mechanisms:
- Prompt constraints: explicit facts + explicit task limits.
- Piece identity derived from board, not inferred by LLM.
- Instruction forbidding unrelated promotion mentions.
- Endpoint-level unusable-output detector (`_is_unusable_explanation`) to reject error-like responses.
- Fallback deterministic text when LLM unavailable.

Not implemented:
- Automated fact-checking of generated text against engine line.
- Structured output schema validation for explanation content correctness.

#### Pseudocode
```text
move_data = engine.analyze(fen, move)
concepts = concept_detector.detect(fen)
prompt = template.fill(piece_name, move_data.quality, move_data.best_move, concepts)
text = explainer.generate(prompt)
if unusable(text): text = deterministic_fallback(move_data)
return text
```

---

### 4.3 Pattern Detection / Concept Tagging

#### Description
Rule-based static tagging from board position only (no learned model).

#### Detection Logic
- Check: `board.is_check()`.
- Endgame proxy: both queens absent.
- Pin: absolute king pin for side-to-move piece (`board.is_pinned(board.turn, square)`).
- Center tension: at least one white center pawn and one black center pawn on d4/e4/d5/e5.
- Fork opportunity: side-to-move piece attacks >=2 opponent pieces.
- Hanging piece: side-to-move piece is attacked by opponent and has zero defenders.

#### Pseudocode
```text
tags = []
if board.is_check(): tags += ["King in Check"]
if no_white_queen and no_black_queen: tags += ["Endgame Phase"]

for each piece of side_to_move:
    if pinned(piece): tags += ["Pinned Piece on <sq>"]

if white_center_pawns > 0 and black_center_pawns > 0:
    tags += ["Center Tension"]

for each piece of side_to_move:
    if attacked_opponent_piece_count(piece) >= 2:
        tags += ["Fork Opportunity (...)"]
        break

for each piece of side_to_move:
    if attackers(opponent, sq) > 0 and attackers(self, sq) == 0:
        tags += ["Hanging Piece (...)"]
        break

return tags
```

#### Thresholds
- Fork condition: attacked pieces >= 2.
- Hanging condition: attackers > 0 and defenders == 0.

#### Design Reasoning
- Deterministic and cheap to compute.
- Generates interpretable tags for LLM grounding.
- Avoids runtime cost/complexity of tactical search in this layer.

#### Limitations
- Side-to-move centric; can miss motifs for non-side-to-move in same call.
- No deeper tactical sequence verification.
- No weighting/confidence per concept.
- Endgame detection by queen absence is a coarse heuristic.

---

### 4.4 Prompt Construction Logic

#### Description
Prompting is template-driven with f-string variable injection in Python.

#### Variable Injection Strategy
- Move prompts: inject piece name, move squares, quality, best move, concept tags.
- Position/tactic/plan prompts: inject FEN, approximate eval, detected motifs.
- Frontend skill-level is not currently injected into prompt text.

#### Safety Constraints in Prompt Text
- "ONLY mention tactical tags if directly relevant."
- "Do NOT mention promotion unless pawn reaches end."
- "Return concise output (2-3 sentences)" for move explanation path.

#### Tone Adaptation
- Limited and static. Prompts describe role as "friendly chess teacher" or "chess coach".
- No actual dynamic tone switching by `skill_level` yet.

#### Prompt Templates (Current)

##### Move Explanation (user move)
```text
[ROLE]
You are a Chess Coach.

[FACTS]
- The student moved the {piece_name} from {user_move[:2]} to {user_move[2:]}.
- Move Quality: {quality}
- Engine Best Move: {best_move}
- Tactical Tags: {tags or '(none)'}

[TASK]
Explain the move concisely (2-3 sentences).
1. Mention the piece name ({piece_name}).
2. Explain the reasoning behind the move.
3. ONLY mention tactical tags if they are directly relevant to this move; do NOT force a connection if they aren't.
4. Do NOT mention promotion unless the piece is actually a Pawn reaching the end.
```

##### Move Explanation (AI move)
```text
[ROLE]
You are a Chess Coach explaining the AI opponent's move.

[FACTS]
- The AI moved the {piece_name} from {user_move[:2]} to {user_move[2:]}.
- Move Quality: {quality}
- Engine Best Move: {best_move}
- Tactical Tags: {tags or '(none)'}

[TASK]
Explain why this move was made concisely (2-3 sentences).
1. Mention the piece name ({piece_name}).
2. Explain the reasoning behind the move.
3. ONLY mention tactical tags if they are directly relevant to this move; do NOT force a connection if they aren't.
4. Do NOT mention promotion unless the piece is actually a Pawn reaching the end.
```

##### Position Overview Endpoint Prompt
```text
[ROLE]
You are a friendly chess teacher. Analyze the current game position and give a concise, high-level overview (3-4 sentences) focusing on:
- Material balance
- Pawn structure (weaknesses, isolated/connected pawns)
- King safety for both sides
- Which side has better piece activity and why

[POSITION]
FEN: {fen}
Current Eval (approx pawns): {board_eval/100:.1f}

[TASK]
Provide a clear, distinct position overview that a human player (Beginner/Intermediate/Advanced) can act on. Use bullet points or short sentences. Do not analyze a single last move; instead, describe the position in general and suggest one practical idea for each side.
```

##### Tactical Threats Endpoint Prompt
```text
[ROLE]
You are a chess coach that identifies tactical themes in the position.

[POSITION]
FEN: {fen}
Tactical motifs found by static detector: {threat_concepts or 'None'}

[TASK]
List immediate tactical threats and vulnerabilities (checks, captures, forks, pins, hanging pieces). For each side, mention 1-2 concrete tactical resources or motifs and any short tactics the player should watch for in the next 2 moves. Be concise and actionable.
```

##### Strategic Plans Endpoint Prompt
```text
[ROLE]
You are a chess coach explaining strategic plans.

[POSITION]
FEN: {fen}
Current Eval (approx pawns): {board_eval/100:.1f}

[TASK]
Describe the strategic goals for both sides in the current position (3-4 short points):
- What is White's plan (e.g., attack, improve pieces, central control, transition to endgame)?
- What is Black's plan?
- What long-term weaknesses or targets exist for each side?
Give one practical plan for White and one for Black the player can try.
```

---

### 4.5 Adaptivity / User Model

#### Implemented Tracking
- `skill_level` in backend global state.
- `play_mode` and `user_color`.
- `last_user_move_data` and `last_ai_move_data`.

#### Difficulty Adjustment
- Not implemented in engine settings or prompt specialization.
- `skill_level` currently only stored and returned.

#### Recurring Mistake Logging
- Not implemented.
- No historical analytics storage or user profile memory.

---

## 5. LLM Integration Details

### Provider/Model
- Providers supported: `groq`, `ollama`.
- Effective provider selected in `server.py` from env and key presence.
- Code default if Groq key present: `llama-3.1-8b-instant`.
- In this environment, user-level env overrides currently set:
  - `EXPLAINER_PROVIDER=groq`
  - `EXPLAINER_MODEL=llama-3.3-70b-versatile`

### API Call Structure (Groq)
From `core/explanation_module.py`:
```python
message = self.groq_client.chat.completions.create(
    messages=[{"role": "user", "content": prompt}],
    model=self.model,
    temperature=self.temperature,
    max_tokens=self.max_tokens,
)
```

### Parameters
Default module parameters (if env not overriding):
- `EXPLAINER_TEMPERATURE`: `0.35`
- `EXPLAINER_MAX_TOKENS`: `180`
- `EXPLAINER_REQUEST_TIMEOUT_S`: `8.0`
- `EXPLAINER_CACHE_TTL_S`: `120`
- `EXPLAINER_CACHE_MAX_ENTRIES`: `256`
- `EXPLAINER_ALLOW_OLLAMA_FALLBACK`: `0`

No explicit reasoning parameter is used.

### Error Handling
- Timeout wrapper around provider call (`future.result(timeout=...)`).
- Returns friendly error strings on timeout/provider failures.
- Endpoint-level `_is_unusable_explanation` detects failures and activates fallback text.

### Fallback Logic
- Primary path: configured provider.
- Optional cross-provider fallback to Ollama exists but is disabled by default (`EXPLAINER_ALLOW_OLLAMA_FALLBACK=0`).
- Endpoint fallback text ensures API still responds with `explanation_source='fallback'`.

### Latency Considerations
- LLM calls dominate cold-path latency for analysis endpoints.
- Two-layer caching significantly reduces repeat request time:
  - Endpoint payload cache in `server.py` by route+FEN.
  - Prompt-response cache in `ExplanationModule`.

### Prompt Iterations Tested (Observed in Repo Evolution)
- Shifted from single move feedback to specialized mode prompts (position/tactics/plans).
- Added stricter instruction constraints to reduce irrelevant promotion/tactical references.
- Added source reporting and fallback guards for reliability.

### Example Request + Response

#### Backend endpoint request
```http
POST /api/analyze-position
Content-Type: application/json

{}
```

#### Typical response (LLM path)
```json
{
  "quality": "Position Analysis",
  "eval_diff": null,
  "best_move": null,
  "concept_tags": [],
  "explanation": "...LLM-generated positional overview...",
  "explanation_source": "llm"
}
```

---

## 6. Engine Integration Details

### Engine Used
- Stockfish binary: `stockfish_engine.exe` (Windows path in repo root).
- Integrated via custom subprocess UCI wrapper (not via persistent `python-chess SimpleEngine` session in active backend).

### Search Controls
- `ENGINE_QUICK_MOVETIME_MS` default `220` ms (for hints/baseline no user move).
- `ENGINE_MOVE_ANALYSIS_MS` default `350` ms (for move grading pipeline).
- Clamped bounds:
  - quick: `80..1500`
  - move-analysis: `120..3000`

### Parsing Evaluation
- Parses UCI output lines.
- `bestmove` token parsed from `bestmove ...` line.
- `cp` parsed from `info ... score cp ...`.
- `mate` parsed from `info ... score mate ...`.

### Mate Handling
- In move-quality conversion, mate score mapped to +/-10000 before perspective normalization.

### Performance Trade-offs
- Pro: deterministic and isolated per call (simple fault isolation).
- Con: process startup/handshake overhead on every engine request.
- Con: move analysis requires up to 3 engine runs per request.

### Issues Encountered and Solved
- Bestmove parse reliability issues handled with additional debug logging and defensive parsing.
- Perspective-sign confusion fixed by explicit negation in `to_score` because side-to-move flips after applying a move.
- Startup/missing engine path handled with explicit file existence checks.

---

## 7. Performance & Latency

### Measured Latency (Current Local Run, `localhost:5000`)
Cold = first request after reset per endpoint; Warm = immediate repeat on same FEN.

- `analyze-position`: cold `703 ms`, warm `6 ms`
- `analyze-threats`: cold `663 ms`, warm `6 ms`
- `analyze-plans`: cold `1419 ms`, warm `6 ms`
- `analyze-best-moves`: cold `1111 ms`, warm `5 ms`
- `analyze-last-move`: `2711 ms`
- `explain-ai-move`: `2878 ms`

Derived averages:
- Analysis-mode cold average (4 endpoint set): `~974 ms`
- Analysis-mode warm average: `~6 ms`

### Bottlenecks Identified
- LLM request latency for cold requests.
- Stockfish subprocess startup and handshake per call.
- Move analysis endpoints requiring multiple engine evaluations.

### Optimizations Implemented
- Endpoint response cache in `server.py`:
  - key: `route|fen`
  - TTL default: `90s`
  - max entries default: `128`
- Explainer response cache in `ExplanationModule`:
  - key includes provider/model/prompt/cache_scope
  - TTL default: `120s`
  - max entries default: `256`
- Faster default model path in code (`llama-3.1-8b-instant`) with env override support.
- Timeout and fallback hardening for LLM calls.
- Explicit cache invalidation on board-changing actions.

### Parallelization
- No parallel computation in engine/analysis path.
- Thread pool is used only to enforce request timeout behavior for LLM calls.

---

## 8. Technical Challenges & Solutions (Critical)

### Challenge 1: LLM outputs frequently unavailable (fallback text)
- What happened: analysis responses often returned offline/unavailable fallback.
- Why: provider key visibility and runtime environment mismatch; short timeout also caused false timeouts.
- Solution:
  - Added `_read_env` in `server.py` with Windows user-env fallback (registry read).
  - Injected key into `os.environ` when found.
  - Increased default `EXPLAINER_REQUEST_TIMEOUT_S` to 8.0.
  - Added startup config logging for provider/model/key detection.
- Lesson: provider config must be observable and deterministic at process start.

### Challenge 2: Analysis button latency (10-15s user experience)
- What happened: user-facing analysis buttons felt slow.
- Why: sequential engine + LLM round-trips, repeated calls for same board states.
- Solution:
  - Added route-level analysis cache by FEN.
  - Added LLM prompt-response cache.
  - Tuned engine movetime defaults for quick flows.
  - Used faster model path where configured.
- Lesson: caching at multiple layers is necessary for responsive coaching UX.

### Challenge 3: Vision extraction produced wrong boards or malformed FEN
- What happened: extracted boards often drifted toward near-starting positions, malformed rows, or mismatch errors.
- Why: model vision uncertainty + orientation ambiguity + verification inconsistency.
- Solution attempts in `vision_module.py`:
  - multi-pass extraction (A/B + repair pass),
  - strict legality checks,
  - rank normalization for malformed FEN,
  - orientation chooser across transforms,
  - verifier scoring and reliability checks,
  - local occupancy sync heuristics against current board.
- Current production state: `/api/analyze-board-image` route is temporarily hardcoded to mapped FEN in `server.py` instead of invoking full `VisionModule.extract_fen`.
- Lesson: generalized chessboard CV extraction remains the highest-risk subsystem.

### Challenge 4: Board state persisted unexpectedly across page reloads
- What happened: app reopened on previous in-memory position instead of standard start.
- Why: backend state is persistent per process; no auto-reset on frontend load.
- Solution: frontend `initBoard()` now calls `/api/reset` on DOMContentLoaded.
- Lesson: deterministic startup behavior must be explicit when backend state is process-global.

### Challenge 5: Board orientation requirement for black-side play
- What happened: user needed mirrored board view.
- Why: default rendering always white-bottom.
- Solution: added `boardFlipped` state, display rank/file reversal, and `toggleBoardOrientation()`.
- Lesson: orientation should be UI-only transform and must not mutate game state.

### Challenge 6: "Read Explanation" button failure
- What happened: TTS button intermittently not working.
- Why: inline `onclick` injected raw LLM text; quotes/apostrophes broke generated HTML attribute JS.
- Solution:
  - Removed inline onclick text injection.
  - Added event listener binding after render.
  - Added browser support guard and playback error handling.
- Lesson: never inject unescaped dynamic text into inline JS handlers.

### Challenge 7: Race conditions around board reload and AI move triggering
- What happened: potential duplicate reload/move triggers.
- Why: concurrent async calls in frontend state updates.
- Solution: guard flags `boardLoadInProgress`, `pendingBoardReload`, `aiMoveInProgress`.
- Lesson: even simple SPA flows need request-state guards to avoid loops.

### Challenge 8: Encoding/mojibake artifacts in piece symbols
- What happened: corrupted symbols appeared in some outputs.
- Why: mixed encoding literals in source files.
- Solution status:
  - Frontend board piece map switched to Unicode escapes.
  - Backend `/api/captured-pieces` still contains mojibake literals and remains a known issue.
- Lesson: enforce consistent UTF-8 literals or escaped codepoints across backend/frontend boundaries.

### Challenge 9: Test execution gaps in environment
- What happened: `pytest` command unavailable.
- Why: `pytest` not installed in virtual environment.
- Solution: used direct script-run tests and compile checks.
- Lesson: include test dependencies in `requirements-dev.txt` or CI setup.

---

## 9. Evaluation Conducted So Far

### Automated/Scripted Checks Run
1. Syntax compile checks (pass):
- `server.py`
- `core/board_manager.py`
- `core/concept_detector.py`
- `core/engine_module.py`
- `core/explanation_module.py`
- `core/orchestrator.py`
- `core/vision_module.py`
- `app.py`
- `main.py`

2. Board manager functional test script (pass):
- `tests/test_board_manager_runner.py`
  - basic move validation
  - undo
  - castling sequence
  - promotion handling

3. API behavior checks via Flask test client (pass on checked cases):
- `/api/move` returns 400 on missing JSON fields.
- Promotion move path converts `a7->a8` to `a7a8q`.
- `/api/skill-level` accepts both `skill_level` and legacy `level` keys.
- `/api/load-fen` returns 400 when FEN missing.
- `/api/analyze-plans` returned 200 and response contained source metadata.

4. Runtime latency measurements:
- Cold and warm endpoint times recorded (Section 7).
- Confirmed warm-cache responses are single-digit milliseconds.

### Manual/User Feedback Loops Incorporated
- Repeated feedback-driven debugging for:
  - analysis latency,
  - provider fallback behavior,
  - vision mismatch handling,
  - orientation UX,
  - TTS button reliability.

### Accuracy/Alignment Checks Performed
- Move-quality labels validated by deterministic threshold mapping.
- Explanation source tracked (`llm` vs `fallback`) for observability.
- Vision pipeline includes legality checks and verifier consistency checks, but active route bypasses it.

### Known Failure Cases Observed During Evaluation
- `test_engine.py` timed out in this environment.
- `pytest` package missing; no pytest-based suite execution possible without additional dependency install.
- Vision generalized extraction still unreliable in prior iterations; active route currently uses hardcoded board mapping.

---

## 10. Known Limitations

1. Global in-memory state (`game_state`) is not user/session isolated.
2. Server restart loses all game state/history/settings.
3. `/api/analyze-board-image` currently uses hardcoded FEN mapping instead of dynamic extraction.
4. Skill level is not used to adapt prompts or engine behavior.
5. No authentication, authorization, or per-user data separation.
6. Captured-piece symbol map in backend includes mojibake literals.
7. `analyze-best-moves` function exists but lacks clear dedicated UI button in current analysis controls.
8. `last_analysis` route/state path is not actively populated by current backend analysis methods.
9. Engine is spawned per evaluation call (higher overhead than persistent engine process).
10. Flask development server is used; no production WSGI configuration.
11. No structured observability stack (metrics, tracing, centralized logs).
12. No formal benchmark harness or statistical eval dataset for explanation quality.
13. Voice input parser only supports simple coordinate utterances (e.g., "e2 to e4"), not natural move names ("knight f3").
14. No rate limiting/cost guardrails on LLM endpoint usage.

---

## 11. What Is Fully Working Right Now

### Working Features
- Core chess gameplay in browser with legal move enforcement.
- Undo/reset/FEN load workflows.
- Hint system with staged reveal.
- Last user move analysis endpoint.
- Last AI move explanation endpoint.
- Position overview / tactical threats / strategic plans endpoints.
- Best move analysis endpoint.
- Play-vs-AI mode with automatic AI move trigger.
- Board orientation toggle (switch board).
- Voice input (speech-to-text move parsing).
- Voice output (read explanation + pause + stop).
- Caching and fallback resilience for analysis routes.
- Groq provider path with key detection fallback from Windows user env.

### Partially Working Features
- User skill model storage without behavioral adaptation.
- Vision extraction module implemented but inactive in main upload route.
- Best-move analysis frontend discoverability (endpoint exists; UI wiring is limited).
- Captured-piece glyph display robustness across encodings.

### Not Yet Implemented Features
- Real persistent data layer.
- Multi-user session architecture.
- Complete automated test suite (API + UI integration).
- Production deployment architecture and security hardening.
- True generalized board-photo-to-FEN pipeline in active route.

---

## 12. Code Snippets of Critical Parts

### 12.1 Orchestrator Core Flow (`core/orchestrator.py`)
```python
def process_move(self, fen: str, user_move: str, is_ai_move: bool = False) -> dict:
    move_data = self.engine.analyze(fen, user_move)
    concepts = self.concepts.detect(fen)
    explanation = self.explainer.generate(fen, move_data, concepts, is_ai_move=is_ai_move)
    return {
        "quality": move_data.get('quality', 'Unknown'),
        "eval_diff": move_data.get('eval_diff', 0),
        "best_move": move_data.get('best_move', '?'),
        "concept_tags": concepts,
        "explanation": explanation,
        "baseline_score": move_data.get('baseline_score', 0),
        "user_score": move_data.get('engine_score', 0)
    }
```

### 12.2 Engine Evaluation Call (`core/engine_module.py`)
```python
send("uci")
read_until("uciok")
send("isready")
read_until("readyok")
send(f"position fen {fen}")
send(f"go movetime {movetime}")
# parse lines until "bestmove"
send("quit")
```

### 12.3 Move Classification Thresholds (`core/engine_module.py`)
```python
diff = best_score - user_score

quality = "Good"
if diff >= 300:
    quality = "Blunder"
elif diff >= 150:
    quality = "Mistake"
elif diff >= 50:
    quality = "Inaccuracy"
elif diff >= -10:
    quality = "Good"
else:
    quality = "Excellent"
```

### 12.4 Prompt Construction Example (`server.py` analyze-position)
```python
prompt = f"""
[ROLE]
You are a friendly chess teacher. Analyze the current game position and give a concise,
high-level overview (3-4 sentences) focusing on:
- Material balance
- Pawn structure (weaknesses, isolated/connected pawns)
- King safety for both sides
- Which side has better piece activity and why

[POSITION]
FEN: {fen}
Current Eval (approx pawns): {board_eval/100:.1f}

[TASK]
Provide a clear, distinct position overview that a human player (Beginner/Intermediate/Advanced)
can act on. Use bullet points or short sentences.
"""
```

### 12.5 LLM Call and Timeout Wrapper (`core/explanation_module.py`)
```python
def _call_with_timeout(self, fn, *args) -> str:
    future = self._executor.submit(fn, *args)
    try:
        return future.result(timeout=self.request_timeout_s)
    except TimeoutError:
        future.cancel()
        return "Explanation unavailable - LLM request timed out."

message = self.groq_client.chat.completions.create(
    messages=[{"role": "user", "content": prompt}],
    model=self.model,
    temperature=self.temperature,
    max_tokens=self.max_tokens,
)
```

---

## 13. Future Extensions (Realistic, Based on Current Codebase)

1. Replace hardcoded image route with active `VisionModule.extract_fen` integration behind feature flag and reliability threshold.
2. Add persistent engine process pool (or single persistent UCI process) to reduce per-call overhead.
3. Connect `skill_level` to prompt templates and optional engine movetime/depth profiles.
4. Add per-user session isolation (Flask session IDs + backend state dictionary keyed by session/user).
5. Add database persistence for games, analyses, and recurring mistake tracking.
6. Build formal evaluation harness:
   - fixed FEN dataset,
   - expected classification labels,
   - explanation quality rubric,
   - latency regression checks.
7. Add missing UI affordances:
   - explicit "Best Moves" button,
   - visual source badge,
   - optional cache-hit indicators.
8. Resolve captured-piece mojibake by using escaped Unicode codepoints consistently from backend to frontend.
9. Introduce production deployment profile:
   - gunicorn/uwsgi equivalent for Windows/Linux target,
   - structured logging,
   - health/readiness checks,
   - API key management with `.env`/secret manager.
10. Expand voice parser beyond coordinate pattern to SAN-style spoken moves ("knight to f3", "castle kingside").

---

Document scope note: This file reflects the current repository implementation state and current runtime observations at the time of generation, including active trade-offs and technical debt.
