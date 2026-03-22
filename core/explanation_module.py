try:
    import ollama
except Exception:
    ollama = None

try:
    from groq import Groq
except Exception:
    Groq = None

import chess
from typing import Dict, List
import os
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, TimeoutError


class ExplanationModule:
    def __init__(self, use_mock: bool = False, model: str = "llama3.2", provider: str = "ollama"):
        """
        Initialize the explanation module.

        Args:
            use_mock: If True, return mock explanations
            model: Model name (e.g. "llama3.2" for Ollama, "llama-3.1-8b-instant" for Groq)
            provider: "ollama" or "groq"
        """
        self.use_mock = use_mock
        self.model = model
        self.provider = provider
        self.ollama_model = os.getenv("OLLAMA_MODEL", "llama3.2:latest")

        # Performance tuning knobs (env-overridable)
        try:
            self.temperature = float(os.getenv("EXPLAINER_TEMPERATURE", "0.35"))
        except Exception:
            self.temperature = 0.35
        try:
            self.max_tokens = int(os.getenv("EXPLAINER_MAX_TOKENS", "180"))
        except Exception:
            self.max_tokens = 180
        try:
            self.request_timeout_s = float(os.getenv("EXPLAINER_REQUEST_TIMEOUT_S", "8.0"))
        except Exception:
            self.request_timeout_s = 8.0
        self.allow_ollama_fallback = os.getenv("EXPLAINER_ALLOW_OLLAMA_FALLBACK", "0").lower() in ("1", "true", "yes")
        try:
            self.max_workers = int(os.getenv("EXPLAINER_MAX_WORKERS", "4"))
        except Exception:
            self.max_workers = 4
        self.max_workers = max(1, min(16, self.max_workers))
        self._executor = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="explainer")
        try:
            self.cache_ttl_s = float(os.getenv("EXPLAINER_CACHE_TTL_S", "120"))
        except Exception:
            self.cache_ttl_s = 120.0
        try:
            self.cache_max_entries = int(os.getenv("EXPLAINER_CACHE_MAX_ENTRIES", "256"))
        except Exception:
            self.cache_max_entries = 256
        self._cache_enabled = self.cache_ttl_s > 0 and self.cache_max_entries > 0
        self._response_cache = OrderedDict()

        # Initialize Groq if that's the provider
        self.groq_client = None
        if provider == "groq":
            groq_api_key = os.getenv("GROQ_API_KEY")
            print(f"[GROQ INIT] Provider: groq, API Key present: {bool(groq_api_key)}")
            if groq_api_key and Groq:
                try:
                    try:
                        self.groq_client = Groq(api_key=groq_api_key, timeout=self.request_timeout_s)
                    except TypeError:
                        # Older/newer SDK variants may not accept timeout at constructor level.
                        self.groq_client = Groq(api_key=groq_api_key)
                    print("[GROQ INIT] [OK] Groq client initialized successfully")
                except Exception as e:
                    print(f"[GROQ INIT] [FAIL] Failed to init Groq: {e}")
            elif not Groq:
                print("[WARN] Groq library not installed. Install with: pip install groq")
            elif not groq_api_key:
                print("[WARN] GROQ_API_KEY environment variable not set")

    def _cache_get(self, key: str):
        if not self._cache_enabled:
            return None
        entry = self._response_cache.get(key)
        if not entry:
            return None
        ts, value = entry
        if time.time() - ts > self.cache_ttl_s:
            try:
                del self._response_cache[key]
            except KeyError:
                pass
            return None
        self._response_cache.move_to_end(key)
        return value

    def _cache_set(self, key: str, value: str) -> None:
        if not self._cache_enabled:
            return
        self._response_cache[key] = (time.time(), value)
        self._response_cache.move_to_end(key)
        while len(self._response_cache) > self.cache_max_entries:
            self._response_cache.popitem(last=False)

    def _cacheable_response(self, text: str) -> bool:
        if not text:
            return False
        lowered = str(text).lower()
        return not (
            lowered.startswith("error")
            or "unavailable" in lowered
            or "offline" in lowered
            or "unreachable" in lowered
        )

    def _call_with_timeout(self, fn, *args) -> str:
        future = self._executor.submit(fn, *args)
        try:
            return future.result(timeout=self.request_timeout_s)
        except TimeoutError:
            future.cancel()
            return "Explanation unavailable - LLM request timed out."
        except Exception as e:
            return f"Error: {type(e).__name__}: {e}"

    def _call_groq_model(self, prompt: str) -> str:
        """Call Groq API for faster inference."""
        if not self.groq_client:
            print("[GROQ] Error: Client not initialized")
            return "Error: Groq not configured. Set GROQ_API_KEY environment variable."

        try:
            print(f"[GROQ] Sending request to model: {self.model}")
            message = self.groq_client.chat.completions.create(
                messages=[{"role": "user", "content": prompt}],
                model=self.model,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
            )
            response_text = (message.choices[0].message.content or "").strip()
            print(f"[GROQ] [OK] Response received ({len(response_text)} chars)")
            return response_text
        except Exception as e:
            import traceback
            error_msg = f"{type(e).__name__}: {str(e)}"
            print(f"[GROQ ERROR] {error_msg}")
            print(f"[GROQ TRACEBACK]\n{traceback.format_exc()}")
            return f"Groq error: {error_msg}"

    def _call_ollama_model(self, prompt: str) -> str:
        """
        Safely call ollama.generate() and extract response text.
        Returns friendly error message on failure.
        """
        if not ollama:
            return "Error: Ollama module not available."

        try:
            model_to_use = self.model if self.provider == "ollama" else self.ollama_model
            resp = ollama.generate(model=model_to_use, prompt=prompt)

            # Extract response safely from various possible shapes
            if hasattr(resp, "response"):
                text = str(resp.response).strip()
                if text:
                    return text

            for attr in ("text", "output", "result", "content"):
                if hasattr(resp, attr):
                    text = str(getattr(resp, attr)).strip()
                    if text:
                        return text

            return str(resp)

        except Exception as e:
            print(f"[OLLAMA ERROR] {repr(e)}")
            return "Explanation unavailable - LLM offline or unreachable. Set EXPLAINER_USE_MOCK=1 to enable local mock explanations."

    def _run_prompt(self, prompt: str, cache_scope: str) -> str:
        cache_key = f"{cache_scope}|{self.provider}|{self.model}|{prompt}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached

        if self.provider == "groq":
            result = self._call_with_timeout(self._call_groq_model, prompt)
            if (
                "timed out" not in result.lower()
                and ("error" in result.lower() or "unavailable" in result.lower())
                and self.allow_ollama_fallback
            ):
                print("[FALLBACK] Groq failed, trying Ollama...")
                result = self._call_with_timeout(self._call_ollama_model, prompt)
        else:
            result = self._call_with_timeout(self._call_ollama_model, prompt)

        if self._cacheable_response(result):
            self._cache_set(cache_key, result)
        return result

    def _identify_piece(self, fen: str, move_uci: str) -> str:
        """Returns 'White Queen', 'Black King', etc."""
        try:
            board = chess.Board(fen)
            move = chess.Move.from_uci(move_uci)
            piece = board.piece_at(move.from_square)
            if piece:
                color = "White" if piece.color == chess.WHITE else "Black"
                name = chess.piece_name(piece.piece_type).capitalize()
                return f"{color} {name}"
        except Exception:
            pass
        return "Unknown Piece"

    def generate(self, fen: str, move_data: Dict, concepts: List[str], is_ai_move: bool = False) -> str:
        user_move = move_data.get("user_move", "?")
        best_move = move_data.get("best_move", "?")
        quality = move_data.get("quality", "?")

        # Identify piece so model doesn't guess
        piece_name = self._identify_piece(fen, user_move)

        if self.use_mock:
            role = "the AI" if is_ai_move else "You"
            return f"[MOCK] {role} moved {piece_name} ({user_move}). Quality: {quality}."

        if is_ai_move:
            prompt = f"""
        [ROLE]
        You are a Chess Coach explaining the AI opponent's move.

        [FACTS]
        - The AI moved the {piece_name} from {user_move[:2]} to {user_move[2:]}.
        - Move Quality: {quality}
        - Engine Best Move: {best_move}
        - Tactical Tags: {', '.join(concepts) if concepts else '(none)'}

        [TASK]
        Explain why this move was made concisely (2-3 sentences).
        1. Mention the piece name ({piece_name}).
        2. Explain the reasoning behind the move.
        3. ONLY mention tactical tags if they are directly relevant to this move; do NOT force a connection if they aren't.
        4. Do NOT mention promotion unless the piece is actually a Pawn reaching the end.
        """
        else:
            prompt = f"""
        [ROLE]
        You are a Chess Coach.

        [FACTS]
        - The student moved the {piece_name} from {user_move[:2]} to {user_move[2:]}.
        - Move Quality: {quality}
        - Engine Best Move: {best_move}
        - Tactical Tags: {', '.join(concepts) if concepts else '(none)'}

        [TASK]
        Explain the move concisely (2-3 sentences).
        1. Mention the piece name ({piece_name}).
        2. Explain the reasoning behind the move.
        3. ONLY mention tactical tags if they are directly relevant to this move; do NOT force a connection if they aren't.
        4. Do NOT mention promotion unless the piece is actually a Pawn reaching the end.
        """

        return self._run_prompt(prompt, cache_scope=f"move|ai={is_ai_move}")

    def generate_custom(self, prompt: str) -> str:
        """Generate an explanation from a raw prompt using the configured provider."""
        if self.use_mock:
            return "[MOCK] Game-level analysis not available in mock mode."
        return self._run_prompt(prompt, cache_scope="custom")
