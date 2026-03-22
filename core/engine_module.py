import os
import subprocess
import chess
import sys


def _safe_print(s: str) -> None:
    """Print safely on consoles that can't encode some unicode chars.

    Falls back to replacing undecodable characters instead of raising.
    """
    try:
        print(s)
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "utf-8"
        print(s.encode(enc, errors="replace").decode(enc))


class EngineModule:
    def __init__(self, stockfish_path: str):
        """
        Wrapper around the Stockfish engine for evaluating moves.

        Args:
            stockfish_path: Path to the Stockfish binary.
        """
        self.path = os.path.abspath(stockfish_path)
        if not os.path.exists(self.path):
            raise FileNotFoundError(f"Stockfish not found at: {self.path}")

        # Tunable timings for responsiveness.
        # - quick_movetime_ms: used for hint/baseline position analysis requests
        # - move_analysis_movetime_ms: used for per-move quality grading pipeline
        try:
            self.quick_movetime_ms = int(os.getenv("ENGINE_QUICK_MOVETIME_MS", "220"))
        except Exception:
            self.quick_movetime_ms = 220
        try:
            self.move_analysis_movetime_ms = int(os.getenv("ENGINE_MOVE_ANALYSIS_MS", "350"))
        except Exception:
            self.move_analysis_movetime_ms = 350

        # Clamp to sensible bounds
        self.quick_movetime_ms = max(80, min(1500, self.quick_movetime_ms))
        self.move_analysis_movetime_ms = max(120, min(3000, self.move_analysis_movetime_ms))

    # ---------------------------------------------------------
    # Internal engine call: interactive UCI session
    # ---------------------------------------------------------
    def _run_engine(self, fen: str, movetime: int = 500) -> dict:
        """
        Talk to Stockfish via UCI in an interactive way, mirroring
        what you'd do manually in the console.

        Returns:
            {
                "best_move": str,   # UCI, e.g. "e8d8"
                "cp": int,          # centipawn score from side-to-move's POV
                "mate": int | None  # mate in N (positive for winning, negative for losing)
            }
        """

        # Start the engine process
        try:
            proc = subprocess.Popen(
                [self.path],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,  # line-buffered
            )
        except Exception as e:
            _safe_print(f"[FATAL] Failed to start Stockfish: {e}")
            return {"best_move": "Unknown", "cp": 0, "mate": None}

        def send(cmd: str):
            """Send a single UCI command with newline and flush (safe)."""
            if proc.stdin is None or proc.stdin.closed:
                return
            try:
                proc.stdin.write(cmd + "\n")
                proc.stdin.flush()
            except OSError as e:
                # Process may have already exited; don't crash the caller
                _safe_print(f"[WARN] Failed to send '{cmd}': {e}")


        def read_until(token: str, max_lines: int = 1000):
            """
            Read lines until one contains `token` or EOF.
            Returns list of all lines read.
            """
            lines = []
            try:
                while True:
                    line = proc.stdout.readline()
                    if not line:  # EOF
                        break
                    line = line.strip()
                    if line:
                        lines.append(line)
                    if token in line:
                        break
                    if len(lines) >= max_lines:
                        _safe_print(f"[WARN] read_until('{token}') hit max_lines")
                        break
            except Exception as e:
                _safe_print(f"[ERROR] read_until('{token}') failed: {e}")
            return lines

        all_output_lines = []

        try:
            # 1) UCI handshake
            send("uci")
            lines = read_until("uciok")
            all_output_lines.extend(lines)

            # 2) Wait for engine to be ready
            send("isready")
            lines = read_until("readyok")
            all_output_lines.extend(lines)

            # 3) Set up position
            send(f"position fen {fen}")

            # 4) Search
            send(f"go movetime {movetime}")

            # 5) Read until we see a 'bestmove' line
            bestmove_lines = []
            try:
                while True:
                    line = proc.stdout.readline()
                    if not line:
                        break  # EOF
                    line = line.strip()
                    if not line:
                        continue

                    all_output_lines.append(line)
                    bestmove_lines.append(line)

                    if line.startswith("bestmove"):
                        break
            except Exception as e:
                _safe_print(f"[ERROR] Failed while waiting for bestmove: {e}")

            # 6) Politely quit
            send("quit")

        finally:
            try:
                proc.communicate(timeout=1)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        # Debug dump
        if all_output_lines:
            _safe_print(f"[DEBUG] Received {len(all_output_lines)} non-empty lines")
            _safe_print(f"[DEBUG] First line: {all_output_lines[0][:80]}")
            _safe_print(f"[DEBUG] Last line:  {all_output_lines[-1][:80]}")
        else:
            _safe_print("[ERROR] No output captured from Stockfish")
            return {"best_move": "Unknown", "cp": 0, "mate": None}

        # Join into a single string and parse with our existing UCI parser
        output_text = "\n".join(all_output_lines)
        return self._parse_output(output_text)

    # ---------------------------------------------------------
    # Output parsing
    # ---------------------------------------------------------
    def _parse_output(self, output: str) -> dict:
        """Parse Stockfish UCI output."""
        if not output or not output.strip():
            _safe_print("[ERROR] Empty output to parse")
            return {"best_move": "Unknown", "cp": 0, "mate": None}

        lines = [line.strip() for line in output.split('\n') if line.strip()]

        _safe_print(f"[DEBUG] Received {len(lines)} non-empty lines (in _parse_output)")

        if len(lines) > 0:
            _safe_print(f"[DEBUG] First line: {lines[0][:80]}")
            _safe_print(f"[DEBUG] Last line: {lines[-1][:80]}")
        
        best_move = "Unknown"
        cp = 0
        mate = None
        
        info_count = sum(1 for line in lines if line.startswith("info"))
        bestmove_count = sum(1 for line in lines if line.startswith("bestmove"))

        _safe_print(f"[DEBUG] Found {info_count} info lines, {bestmove_count} bestmove lines")
        
        for line in lines:
            # Extract bestmove
            if line.startswith("bestmove"):
                parts = line.split()
                if len(parts) >= 2:
                    best_move = parts[1]
                    _safe_print(f"[DEBUG] ✓ Extracted bestmove: {best_move}")
            
            # Extract evaluation
            elif line.startswith("info") and "score" in line:
                parts = line.split()
                try:
                    # Mate score
                    if "mate" in parts:
                        mate_idx = parts.index("mate")
                        if mate_idx + 1 < len(parts):
                            mate = int(parts[mate_idx + 1])
                            cp = 0
                    
                    # Centipawn score
                    if "cp" in parts and mate is None:
                        cp_idx = parts.index("cp")
                        if cp_idx + 1 < len(parts):
                            cp = int(parts[cp_idx + 1])
                except (ValueError, IndexError):
                    continue
        
        if best_move == "Unknown":
            _safe_print("[ERROR] Could not extract bestmove!")
            _safe_print("[DEBUG] Showing all lines containing 'best' or 'move':")
            for i, line in enumerate(lines):
                if 'best' in line.lower() or ('move' in line.lower() and not line.startswith('option')):
                    _safe_print(f"  Line {i}: {line}")
        else:
            _safe_print(f"[DEBUG] ✓ Parse successful: move={best_move}, cp={cp}, mate={mate}")
        
        return {"best_move": best_move, "cp": cp, "mate": mate}

    # ---------------------------------------------------------
    # Public interface: analyze a user move
    # ---------------------------------------------------------
    def analyze(self, fen: str, user_move: str) -> dict:
        """Analyze user's move quality."""
        # If no user_move provided, return a baseline engine analysis (used for hints)
        if not user_move:
            return self._run_engine(fen, movetime=self.quick_movetime_ms)
        
        _safe_print(f"\n{'='*60}")
        _safe_print(f"[ANALYSIS] Position: {fen}")
        _safe_print(f"[ANALYSIS] User move: {user_move}")
        _safe_print(f"{'='*60}")
        
        # Step 1: Get best move from current position
        _safe_print("\n[STEP 1/3] Getting baseline evaluation...")
        baseline = self._run_engine(fen, movetime=self.move_analysis_movetime_ms)
        
        if baseline['best_move'] == "Unknown":
            _safe_print("[FATAL] Baseline failed - cannot analyze move")
            return {
                "quality": "Unknown",
                "eval_diff": 0,
                "best_move": "?",
                "user_move": user_move,
                "baseline_score": 0,
                "engine_score": 0
            }
        
        _safe_print(f"[STEP 1/3] ✓ Best move: {baseline['best_move']}, Eval: {baseline['cp']}")
        
        # Step 2: Validate and apply user's move
        _safe_print(f"\n[STEP 2/3] Applying user move: {user_move}")
        board = chess.Board(fen)
        
        try:
            move = chess.Move.from_uci(user_move)
            
            if move not in board.legal_moves:
                _safe_print("[ERROR] Illegal move!")
                return {
                    "quality": "Illegal",
                    "eval_diff": 0,
                    "best_move": baseline['best_move'],
                    "user_move": user_move,
                    "baseline_score": 0,
                    "engine_score": 0
                }
            
            board.push(move)
            _safe_print(f"[STEP 2/3] ✓ Move applied")
            
            # Step 3: Evaluate resulting position after USER's move
            _safe_print(f"\n[STEP 3/3] Evaluating position after user's move...")
            user_eval = self._run_engine(board.fen(), movetime=self.move_analysis_movetime_ms)
            _safe_print(f"[STEP 3/3] ✓ Post-move eval: {user_eval['cp']}")
            
            # Step 3b: If user's move differs from best move, also evaluate best move
            best_move_obj = chess.Move.from_uci(baseline['best_move'])
            board_copy = chess.Board(fen)  # Reset to original position
            
            _safe_print(f"\n[STEP 3b] Evaluating position after BEST move ({baseline['best_move']})...")
            board_copy.push(best_move_obj)
            best_eval = self._run_engine(board_copy.fen(), movetime=self.move_analysis_movetime_ms)
            _safe_print(f"[STEP 3b] ✓ Best move position eval: {best_eval['cp']}")
            
            # Now compare: user move position vs best move position
            # After each move, board.turn flips to the opponent's perspective
            # We need to convert both positions to the MOVER's perspective (the one who just moved)
            
            def to_score(eval_dict):
                """Convert engine eval to mover's perspective.
                eval_dict['cp'] is from side-to-move POV; after a move, side-to-move is the opponent.
                """
                if eval_dict['mate'] is not None:
                    mate_score = 10000 if eval_dict['mate'] > 0 else -10000
                    return -mate_score
                # After a move is played, engine cp is from the opponent's perspective.
                # Convert to the mover's perspective by negating.
                return -eval_dict['cp']
            
            # Both evals are from opponent's perspective (side-to-move after the move)
            # Convert to mover's perspective
            user_score = to_score(user_eval)
            best_score = to_score(best_eval)
            
            # diff > 0 means user move is worse (more loss) than best
            # diff < 0 means user move is better than best
            diff = best_score - user_score
            
            _safe_print(f"\n[RESULT] Best move position: {best_score} | User move position: {user_score} | Loss: {diff}")
            
            # Grade the move based on eval loss vs best move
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
            
            _safe_print(f"\n[RESULT] Best move position: {best_score} | User move position: {user_score} | Loss: {diff}")
            _safe_print(f"[RESULT] Quality: {quality}")
            _safe_print(f"{'='*60}\n")

            return {
                "user_move": user_move,
                "best_move": baseline['best_move'],
                "eval_diff": round(diff),
                "quality": quality,
                "engine_score": round(user_score),
                "baseline_score": round(best_score)
            }
            
        except Exception as e:
            _safe_print(f"[FATAL ERROR]: {e}")
            import traceback
            traceback.print_exc()
            return {
                "quality": "Error",
                "eval_diff": 0,
                "best_move": baseline.get('best_move', '?'),
                "user_move": user_move,
                "baseline_score": 0,
                "engine_score": 0
            }
