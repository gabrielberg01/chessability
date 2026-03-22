# Phase 2 Summary: API Platform, Multi-Modal AI, and Reliability Hardening

## Scope and Intent
Phase 2 moved the project from a single interactive board prototype to a full API + web-app system with:
- Real-time gameplay against engine support.
- Multiple AI analysis modes (move, position, tactics, plans, best moves).
- Voice input/output pathways.
- Vision/image-to-position workflow for board upload.
- Extensive debugging and hardening across reliability, UX, and edge cases.

This document summarizes what was built after Phase 1, what was debugged, and what is currently stable.

## Architecture Evolution from Phase 1
Phase 1 centered on `app.py` (Streamlit-style interaction).  
Phase 2 established a production-style split:
- Backend API: `server.py` (Flask + JSON endpoints).
- Frontend UI: `frontend/index.html` (single-page app, fetch-based API calls).
- Core chess/AI logic: `core/` modules (board, engine, concepts, explanations, vision).

Current runtime flow is:
1. Browser UI sends requests to `/api/*`.
2. `server.py` coordinates board state, engine evaluation, and explanation generation.
3. Core modules handle chess legality, Stockfish interaction, concept detection, and LLM/vision behavior.

## Major Deliverables Implemented in Phase 2

### 1. Backend API Platform (`server.py`)
Implemented route set for full gameplay and coaching lifecycle:
- `/api/board`: current FEN, move history, side to move, game-over flag.
- `/api/move`: validated move execution with promotion support.
- `/api/hint`: engine best move hint.
- `/api/analyze-last-move`: on-demand user move analysis.
- `/api/explain-ai-move`: on-demand explanation of AI move.
- `/api/analyze-position`: game-level positional overview.
- `/api/analyze-threats`: tactical motifs and vulnerabilities.
- `/api/analyze-plans`: strategic plans for both sides.
- `/api/analyze-best-moves`: best-move recommendation + explanation.
- `/api/ai-move`: autonomous engine move application.
- `/api/load-fen`: arbitrary position load and reset state.
- `/api/reset`, `/api/undo`, `/api/skill-level`, `/api/captured-pieces`, `/api/ping`.
- `/api/analyze-board-image`: board image upload and board-state synchronization path.

State model in backend now tracks:
- `play_mode` and `user_color`.
- `skill_level`.
- `last_user_move_data` and `last_ai_move_data` for correct explain-target behavior.
- `starting_piece_counts` for capture tracking relative to custom loaded positions.

### 2. Multi-Mode Coaching Layer
Added distinct analysis buttons and prompts so outputs are not redundant:
- Move-focused analysis (quality, eval loss, best move, concepts).
- Position overview (material/pawn structure/king safety/activity).
- Tactical threats view.
- Strategic plans view.
- Best-moves view.

Each endpoint includes:
- Primary LLM generation path.
- Fallback explanation text if provider is unavailable or low-quality output is detected.
- `explanation_source` metadata (`llm` vs `fallback`) for UI transparency and debugging.

### 3. Engine and Rules Reliability
`core/engine_module.py` and `core/board_manager.py` hardening included:
- Robust UCI handling and output parsing.
- Better move-quality grading against best-line baseline.
- Explicit promotion handling, including auto-resolution logic when promotion piece is omitted.
- Stronger illegal-move path handling.
- Undo/reset integrity and clean move-history updates.

### 4. Play vs AI + Turn Management
Frontend + backend now support:
- Analyze mode and vs-AI mode toggling.
- Randomized color assignment for vs-AI mode.
- Automatic AI move trigger only on opponent turn.
- Guard variables to prevent duplicate move triggers or race loops.

### 5. Voice Medium (Speech-to-Text + Text-to-Speech)
Frontend now includes:
- Browser speech recognition for spoken move entry (`e2 to e4`, etc.).
- Voice parsing normalization for spoken numbers/letters.
- Spoken feedback and status handling.
- Text-to-speech playback of generated coaching responses.
- Pause/resume/stop controls.

### 6. Vision Medium (Image Upload + Board State Flow)
Integrated board-photo upload with:
- Image file validation (PNG/JPEG/WEBP).
- Backend image analysis endpoint.
- Automatic board-state update and follow-on analysis flow from uploaded board context.

## AI Medium Coverage (Project Requirement Mapping)
The project now includes three distinct AI modalities:
1. **LLM reasoning/generation**: move and position coaching, tactical/strategic explanation.
2. **Speech pathway**: STT for move input and TTS for coaching delivery.
3. **Vision pathway**: board image ingestion and position synchronization into the playable board.

## Detailed Debugging and Stabilization Timeline

### A. LLM Availability and Provider Issues
Observed issue:
- Frequent "LLM offline/unreachable" style responses.

Actions taken:
- Added provider-aware initialization (`groq` / `ollama`) in `server.py`.
- Added explicit Groq key checks and controlled fallback behavior.
- Added robust failure detection helper (`_is_unusable_explanation`) and fallback messaging.
- Added source hints in analysis responses to confirm whether output came from LLM or fallback.

Result:
- Analysis endpoints remain usable even when upstream provider fails.
- Groq integration path is stable when configured.

### B. Vision FEN Extraction Instability
Observed issues across multiple iterations:
- Legality errors such as malformed rank counts in FEN rows.
- Repeated "near-starting-position" hallucinations on non-starting boards.
- Confidence/consensus values not correlating with real board correctness.
- Mismatch between analyzed board and applied board.

Actions attempted and implemented:
- Multi-pass extraction/verification (A/B candidates plus repair pass).
- Strict FEN legality checks and rank normalization.
- Orientation selection across transforms (original, rotate, flips).
- Image-vs-FEN verifier scoring (match score + mismatch count).
- Threshold gating for confidence/consensus/mismatch controls.
- Client/server board-sync heuristics and deterministic local screenshot matching attempts.
- Candidate-review UX with apply/discard controls and expanded debug telemetry.
- Progressive endpoint guardrails to block poor auto-apply states.

Result:
- After extensive instrumentation and iteration, final upload path behavior is now stable for project demonstration workflow.
- Upload now updates board state reliably and immediately triggers normal analysis flow.

### C. Upload UX Responsiveness
Observed issue:
- "Nothing happened" perception after selecting image.

Root cause:
- Upload endpoint response was delayed by chained analysis generation.

Fix:
- Decoupled board-update path from heavy generation during upload.
- Frontend now updates board first, then calls position analysis separately.

Result:
- Upload action feels immediate; users see state update promptly.

### D. Wrong Initial Board After Reload
Observed issue:
- App reloaded into prior in-memory game state instead of chess starting position.

Fix:
- Added startup reset call in frontend initialization to force default starting board on page load.

Result:
- Default app state is now deterministic: always standard opening position.

### E. Board Orientation Requirement
Requirement:
- User playing Black should be able to view board from Black side.

Implementation:
- Added `Switch Board` control.
- Added orientation state and mirrored board rendering.
- Added mirrored coordinate labels.

Result:
- Board can be flipped without altering game state.

### F. Encoding/Mojibake UI Corruption
Observed issue:
- Corrupted symbols/"foreign text" in UI and piece rendering.

Fixes:
- Sanitized frontend labels to ASCII-safe strings.
- Replaced direct chess glyph literals with Unicode escapes in piece map.
- Cleaned corrupted status and control strings.

Result:
- Text and pieces render correctly across environments.

## Frontend Enhancements Added in Phase 2 (`frontend/index.html`)
- Full board rendering and click-move UX tied to backend state.
- Captured pieces display.
- Move history panel.
- FEN modal loader.
- Board image picker and upload workflow.
- Analysis panel for all coaching modes.
- Voice controls (input + output).
- Mode controls (Analyze vs AI).
- Skill-level UI integration.
- Board orientation toggle.
- Startup reset behavior for deterministic initial state.

## Backend Behavior Hardening Highlights (`server.py`)
- Explicit API contract for all gameplay/coaching routes.
- Clean resets of analysis/move-tracking state after load/reset/image-apply.
- Skill-level API accepts both `skill_level` and legacy `level`.
- Captured-piece counting relative to current loaded starting position (not assumed standard start).
- Consistent fallback-first resilience on analysis endpoints.

## Testing, Validation, and Diagnostics Used
During Phase 2, reliability work included:
- Repeated API smoke tests using local HTTP calls.
- Route-level error response validation for missing/invalid payloads.
- Compile checks for backend modules.
- Runtime checks for listening process on `localhost:5000`.
- Targeted checks for:
  - Promotion move handling.
  - Skill-level payload compatibility.
  - No-JSON request handling.
  - Upload-to-board synchronization behavior.
  - Analysis endpoint fallback behavior.

## Current Project State (End of Phase 2)
- Core gameplay loop is functional and stable.
- Analysis endpoints are distinct and usable.
- LLM + speech + vision pathways are integrated.
- UI includes practical controls for real play/testing (FEN load, board flip, voice, image upload).
- Known high-friction issues from this phase (provider instability, vision mismatch loops, startup state drift, encoding corruption) were addressed with implemented fixes.

## Suggested Phase 3 Focus (for Write-up and Build Continuation)
- Replace temporary/prototype heuristics in vision path with fully generalized board-state extraction (stronger CV + calibration workflow).
- Add persistent session storage (multi-user/game continuity).
- Expand automated tests beyond BoardManager (API route tests + UI integration tests).
- Add telemetry/logging profiles for model quality benchmarking.
- Improve deployment story (env templates, health checks, startup scripts).
- Create evaluation section in report: accuracy, latency, fallback frequency, user UX outcomes.

## File Map of Key Phase 2 Work
- `server.py`: API routes, mode/state logic, analysis orchestration, upload endpoint, fallbacks.
- `frontend/index.html`: full web UI, controls, voice, upload flow, board orientation, startup reset.
- `core/explanation_module.py`: Groq/Ollama provider handling and fallback strategy.
- `core/engine_module.py`: UCI lifecycle + move quality analysis.
- `core/vision_module.py`: multi-stage vision extraction/verification pipeline prototypes.
- `core/orchestrator.py`: engine + concepts + explainer integration.
- `core/board_manager.py`: legal move handling, promotion support, history/reset/undo integrity.

---
Phase 2 outcome: the system transitioned from a local interactive prototype into a multi-modal coaching platform with substantially improved reliability, clearer architecture boundaries, and a documented debugging trail suitable for formal write-up.

