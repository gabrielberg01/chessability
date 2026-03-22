"""
Flask backend for Chessability
Exposes REST API endpoints for frontend to call
"""

import os
import json
import time
from pathlib import Path
from threading import Thread
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
import chess

from core.board_manager import BoardManager
from core.orchestrator import Orchestrator
from core.vision_module import VisionModule

# --- CONFIGURATION ---
STOCKFISH_PATH = "stockfish_engine.exe" if os.name == 'nt' else "./stockfish_engine"

# Get the absolute path to the frontend directory
BASE_DIR = Path(__file__).parent.absolute()
FRONTEND_DIR = BASE_DIR / 'frontend'

# --- FLASK APP ---
app = Flask(__name__, 
            static_folder=str(FRONTEND_DIR), 
            static_url_path='',
            template_folder=str(FRONTEND_DIR))
CORS(app)

# --- HELPERS ---
def _read_env(name: str, default: str = None) -> str:
    """Read environment variable with Windows user-env fallback."""
    value = os.getenv(name)
    if value not in (None, ""):
        return value

    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
                win_val, _ = winreg.QueryValueEx(key, name)
                if win_val not in (None, ""):
                    return str(win_val)
        except Exception:
            pass

    return default


def _is_unusable_explanation(text: str) -> bool:
    """Return True when an explainer response indicates LLM failure/unavailability."""
    if not text:
        return True
    lowered = str(text).lower()
    failure_markers = (
        "explanation unavailable",
        "llm offline",
        "unreachable",
        "not configured",
        "groq error",
        "responseerror",
        "api key",
    )
    if any(marker in lowered for marker in failure_markers):
        return True
    return lowered.startswith("error:") or lowered.startswith("error ")


def _count_pieces(board: chess.Board) -> dict:
    """Count pieces by symbol on a board."""
    counts = {k: 0 for k in "PNBRQKpnbrqk"}
    for square in chess.SQUARES:
        piece = board.piece_at(square)
        if piece:
            counts[piece.symbol()] += 1
    return counts


def _board_square_diff(a: chess.Board, b: chess.Board) -> int:
    """Count how many squares differ between two board states."""
    diff = 0
    for square in chess.SQUARES:
        pa = a.piece_at(square)
        pb = b.piece_at(square)
        sa = pa.symbol() if pa else None
        sb = pb.symbol() if pb else None
        if sa != sb:
            diff += 1
    return diff


def _analysis_cache_key(kind: str, fen: str) -> str:
    return f"{kind}|{fen}"


def _analysis_cache_get(kind: str, fen: str):
    ttl = float(os.getenv("ANALYSIS_CACHE_TTL_S", "90"))
    if ttl <= 0:
        return None
    cache = game_state.get('analysis_cache') or {}
    key = _analysis_cache_key(kind, fen)
    entry = cache.get(key)
    if not entry:
        return None
    ts = entry.get('ts', 0)
    if (time.time() - ts) > ttl:
        try:
            del cache[key]
        except Exception:
            pass
        return None
    return entry.get('data')


def _analysis_cache_set(kind: str, fen: str, data: dict) -> None:
    ttl = float(os.getenv("ANALYSIS_CACHE_TTL_S", "90"))
    if ttl <= 0:
        return
    cache = game_state.setdefault('analysis_cache', {})
    key = _analysis_cache_key(kind, fen)
    cache[key] = {'ts': time.time(), 'data': data}
    # Keep cache bounded
    max_items = int(os.getenv("ANALYSIS_CACHE_MAX_ITEMS", "128"))
    if len(cache) > max_items:
        oldest_key = min(cache.keys(), key=lambda k: cache[k].get('ts', 0))
        cache.pop(oldest_key, None)


def _analysis_cache_clear() -> None:
    game_state['analysis_cache'] = {}

# --- GLOBAL STATE (in-memory) ---
# In production, you'd use a database or session management
game_state = {
    'board_manager': BoardManager(),
    'orchestrator': None,
    'vision': None,
    'last_analysis': None,
    'skill_level': 'Intermediate',
    'play_mode': 'analyze',  # 'analyze' or 'play_vs_ai'
    'user_color': 'white',   # 'white' or 'black'
    'last_user_move_data': None,  # {'fen_before': str, 'move_uci': str}
    'last_ai_move_data': None,    # {'fen_before': str, 'move_uci': str}
    'starting_piece_counts': _count_pieces(BoardManager().board),
    'analysis_cache': {},
}

# Initialize orchestrator once
EXPLAINER_USE_MOCK = os.getenv('EXPLAINER_USE_MOCK', '0').lower() in ('1', 'true', 'yes')
# NOTE: Groq models get deprecated frequently. Check: https://console.groq.com/docs/deprecations
# Current recommended production models:
#   - llama-3.3-70b-versatile (best quality, recommended)
#   - meta-llama/llama-4-scout-17b-16e-instruct (newer)
#   - llama-3.1-8b-instant (fast, small)
_groq_api_key = _read_env('GROQ_API_KEY')
if _groq_api_key and not os.getenv('GROQ_API_KEY'):
    os.environ['GROQ_API_KEY'] = _groq_api_key
_has_groq_key = bool(_groq_api_key)
EXPLAINER_PROVIDER = os.getenv('EXPLAINER_PROVIDER', 'groq' if _has_groq_key else 'ollama')  # 'groq' or 'ollama'
EXPLAINER_MODEL = os.getenv(
    'EXPLAINER_MODEL',
    'llama-3.1-8b-instant' if EXPLAINER_PROVIDER == 'groq' else 'llama3.2:latest'
)

# If provider is explicitly set to groq but no key exists, auto-fallback to local ollama.
if EXPLAINER_PROVIDER == 'groq' and not _has_groq_key:
    print("[CONFIG] GROQ provider requested but GROQ_API_KEY missing; switching to Ollama.")
    EXPLAINER_PROVIDER = 'ollama'
    if 'EXPLAINER_MODEL' not in os.environ:
        EXPLAINER_MODEL = os.getenv('OLLAMA_MODEL', 'llama3.2:latest')

VISION_PROVIDER = os.getenv('VISION_PROVIDER', 'groq' if _has_groq_key else '')
VISION_MODEL = os.getenv('VISION_MODEL', 'meta-llama/llama-4-scout-17b-16e-instruct')
HARDCODED_UPLOAD_FEN = "8/2p5/PPK5/2n4P/4P2p/1Bn4P/qpp5/4rk2 w - - 0 1"

if os.path.exists(STOCKFISH_PATH):
    game_state['orchestrator'] = Orchestrator(
        STOCKFISH_PATH,
        use_mock_explainer=EXPLAINER_USE_MOCK,
        explainer_model=EXPLAINER_MODEL,
        explainer_provider=EXPLAINER_PROVIDER
    )
    print(
        f"[CONFIG] Explainer provider={EXPLAINER_PROVIDER}, "
        f"model={EXPLAINER_MODEL}, groq_key_present={_has_groq_key}"
    )
else:
    print(f"Warning: Stockfish not found at {STOCKFISH_PATH}")

if VISION_PROVIDER:
    try:
        game_state['vision'] = VisionModule(provider=VISION_PROVIDER, model=VISION_MODEL)
    except Exception as e:
        print(f"Warning: Vision module init failed: {e}")

# --- ROUTES ---

@app.route('/')
def index():
    """Serve the frontend HTML"""
    return send_from_directory(str(FRONTEND_DIR), 'index.html')

@app.route('/api/ping', methods=['GET'])
def ping():
    """Test endpoint to verify backend is running"""
    return jsonify({'status': 'ok', 'message': 'Backend is running!'})

@app.route('/api/board', methods=['GET'])
def get_board():
    """Get current board state as FEN"""
    bm = game_state['board_manager']
    return jsonify({
        'fen': bm.get_current_fen(),
        'move_history': bm.get_move_history(),
        'whose_turn': bm.whose_turn(),
        'is_game_over': bm.is_game_over()
    })

@app.route('/api/captured-pieces', methods=['GET'])
def get_captured_pieces():
    """Get captured pieces for both sides"""
    bm = game_state['board_manager']
    
    # Track captures relative to the loaded starting position (supports custom FEN).
    starting_pieces = game_state.get('starting_piece_counts') or _count_pieces(bm.board)
    
    # Count current pieces
    current_pieces = {
        'P': 0, 'N': 0, 'B': 0, 'R': 0, 'Q': 0, 'K': 0,
        'p': 0, 'n': 0, 'b': 0, 'r': 0, 'q': 0, 'k': 0
    }
    
    board = bm.board
    for square in board.pieces(chess.PAWN, chess.WHITE):
        current_pieces['P'] += 1
    for square in board.pieces(chess.KNIGHT, chess.WHITE):
        current_pieces['N'] += 1
    for square in board.pieces(chess.BISHOP, chess.WHITE):
        current_pieces['B'] += 1
    for square in board.pieces(chess.ROOK, chess.WHITE):
        current_pieces['R'] += 1
    for square in board.pieces(chess.QUEEN, chess.WHITE):
        current_pieces['Q'] += 1
    for square in board.pieces(chess.KING, chess.WHITE):
        current_pieces['K'] += 1
    for square in board.pieces(chess.PAWN, chess.BLACK):
        current_pieces['p'] += 1
    for square in board.pieces(chess.KNIGHT, chess.BLACK):
        current_pieces['n'] += 1
    for square in board.pieces(chess.BISHOP, chess.BLACK):
        current_pieces['b'] += 1
    for square in board.pieces(chess.ROOK, chess.BLACK):
        current_pieces['r'] += 1
    for square in board.pieces(chess.QUEEN, chess.BLACK):
        current_pieces['q'] += 1
    for square in board.pieces(chess.KING, chess.BLACK):
        current_pieces['k'] += 1
    
    # Calculate captured pieces
    white_captured = []
    black_captured = []
    
    piece_names = {'P': 'Pawn', 'N': 'Knight', 'B': 'Bishop', 'R': 'Rook', 'Q': 'Queen'}
    piece_symbols = {'P': '♙', 'N': '♘', 'B': '♗', 'R': '♖', 'Q': '♕',
                     'p': '♟', 'n': '♞', 'b': '♝', 'r': '♜', 'q': '♛'}
    
    # White's captured pieces (black pieces that were captured)
    for piece in 'pnbrq':
        captured_count = starting_pieces[piece] - current_pieces[piece]
        for _ in range(captured_count):
            black_captured.append(piece_symbols.get(piece, piece))
    
    # Black's captured pieces (white pieces that were captured)
    for piece in 'PNBRQ':
        captured_count = starting_pieces[piece] - current_pieces[piece]
        for _ in range(captured_count):
            white_captured.append(piece_symbols.get(piece, piece))
    
    return jsonify({
        'white_captured': white_captured,  # White has captured these (black pieces)
        'black_captured': black_captured   # Black has captured these (white pieces)
    })

@app.route('/api/move', methods=['POST'])
def make_move():
    """Make a move and return analysis
    
    Request body: {
        "from": "e2",
        "to": "e4",
        "promotion": "q"  # optional: q, r, b, n
    }
    """
    data = request.get_json(silent=True) or {}
    from_sq = str(data.get('from', '')).strip().lower()
    to_sq = str(data.get('to', '')).strip().lower()
    promotion = data.get('promotion')
    if promotion is not None:
        promotion = str(promotion).strip().lower()
    
    print(f"[MOVE] Received move: {from_sq} -> {to_sq}")
    
    if not from_sq or not to_sq:
        return jsonify({'error': 'from and to squares required'}), 400
    
    bm = game_state['board_manager']
    current_fen = bm.get_current_fen()
    print(f"[MOVE] Current FEN: {current_fen}")
    
    # Check if move is legal
    is_legal = bm.is_legal_move(from_sq, to_sq, promotion=promotion)
    print(f"[MOVE] Is legal: {is_legal}")
    
    if not is_legal:
        legal_dests = bm.get_legal_destinations(from_sq)
        print(f"[MOVE] Legal destinations from {from_sq}: {legal_dests}")
        return jsonify({'error': f'Illegal move: {from_sq} -> {to_sq}'}), 400
    
    # Make the move
    success = bm.make_move(from_sq, to_sq, promotion=promotion)
    print(f"[MOVE] Move made successfully: {success}")
    
    if not success:
        return jsonify({'error': f'Failed to make move: {from_sq} -> {to_sq}'}), 400
    
    print(f"[MOVE] Move complete. New FEN: {bm.get_current_fen()}")
    
    # Track this as the user's last move (for analysis button)
    game_state['last_user_move_data'] = {
        'fen_before': current_fen,
        'move_uci': bm.get_move_history()[-1]
    }
    _analysis_cache_clear()
    
    # DO NOT run analysis automatically - user will request it via button click
    # This keeps moves instant and analysis optional
    
    return jsonify({
        'success': True,
        'fen': bm.get_current_fen()
    })

@app.route('/api/hint', methods=['GET'])
def get_hint():
    """Get a hint for the current position"""
    orch = game_state['orchestrator']
    
    if not orch:
        return jsonify({'error': 'Engine not available'}), 500
    
    bm = game_state['board_manager']
    fen = bm.get_current_fen()
    
    try:
        hint_data = orch.engine.analyze(fen, "")
        best_move = hint_data.get("best_move", "unknown")
        
        if best_move == "unknown" or best_move == "?":
            return jsonify({'error': "Couldn't find a move"}), 400
        
        return jsonify({
            'best_move': best_move,
            'from': best_move[:2],
            'to': best_move[2:4],
            'promotion': best_move[4] if len(best_move) > 4 else None,
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/analyze-last-move', methods=['POST'])
def analyze_last_move():
    """Analyze the user's last move when they click the button"""
    orch = game_state['orchestrator']
    
    if not orch:
        return jsonify({'error': 'Engine not available'}), 500
    
    try:
        # Use the tracked user move, not the most recent move on the board
        if not game_state.get('last_user_move_data'):
            return jsonify({'error': 'No user moves to analyze yet'}), 400
        
        fen_before_last_move = game_state['last_user_move_data']['fen_before']
        move_uci = game_state['last_user_move_data']['move_uci']
        
        # Analyze that move
        analysis = orch.process_move(fen_before_last_move, move_uci)

        # Add debug logging and a hint about explanation source
        try:
            print(f"[ANALYZE] Analysis result keys: {list(analysis.keys())}")
            # Determine explanation source hint (simple): 'mock' or 'llm'
            expl_source = 'mock' if getattr(orch, 'explainer', None) and orch.explainer.use_mock else 'llm'
        except Exception as e:
            print(f"[ANALYZE] Debug logging failed: {e}")
            expl_source = 'unknown'

        # Include a lightweight hint for frontend debugging
        analysis['explanation_source'] = expl_source

        return jsonify(analysis)
    except Exception as e:
        print(f"[ANALYZE] Failed: {e}")
        return jsonify({'error': str(e)}), 400

@app.route('/api/explain-ai-move', methods=['POST'])
def explain_ai_move():
    """Explain why the AI made its last move"""
    orch = game_state['orchestrator']
    
    if not orch:
        return jsonify({'error': 'Engine not available'}), 500
    
    try:
        # Use the tracked AI move, not the most recent move on the board
        if not game_state.get('last_ai_move_data'):
            return jsonify({'error': 'No AI moves to explain yet'}), 400
        
        fen_before_ai_move = game_state['last_ai_move_data']['fen_before']
        move_uci = game_state['last_ai_move_data']['move_uci']
        
        # Analyze that move to explain it - mark as AI move
        analysis = orch.process_move(fen_before_ai_move, move_uci, is_ai_move=True)

        try:
            print(f"[EXPLAIN] Analysis result keys: {list(analysis.keys())}")
            expl_source = 'mock' if getattr(orch, 'explainer', None) and orch.explainer.use_mock else 'llm'
        except Exception as e:
            print(f"[EXPLAIN] Debug logging failed: {e}")
            expl_source = 'unknown'

        analysis['explanation_source'] = expl_source
        return jsonify(analysis)
    except Exception as e:
        print(f"[EXPLAIN] Failed: {e}")
        return jsonify({'error': str(e)}), 400

@app.route('/api/undo', methods=['POST'])
def undo_move():
    """Undo the last move"""
    bm = game_state['board_manager']
    
    if bm.undo_last_move():
        game_state['last_analysis'] = None
        game_state['last_user_move_data'] = None
        game_state['last_ai_move_data'] = None
        _analysis_cache_clear()
        return jsonify({
            'success': True,
            'fen': bm.get_current_fen(),
            'move_history': bm.get_move_history()
        })
    else:
        return jsonify({'error': 'No moves to undo'}), 400

@app.route('/api/reset', methods=['POST'])
def reset_game():
    """Reset the game"""
    bm = game_state['board_manager']
    bm.reset()
    game_state['last_analysis'] = None
    game_state['last_user_move_data'] = None
    game_state['last_ai_move_data'] = None
    game_state['starting_piece_counts'] = _count_pieces(bm.board)
    _analysis_cache_clear()
    
    return jsonify({
        'success': True,
        'fen': bm.get_current_fen()
    })

@app.route('/api/load-fen', methods=['POST'])
def load_fen():
    """Load a custom FEN position"""
    data = request.get_json(silent=True) or {}
    fen = str(data.get('fen', '')).strip()
    
    if not fen:
        return jsonify({'error': 'FEN required'}), 400
    
    bm = game_state['board_manager']
    
    try:
        bm.reset(fen)
        game_state['last_analysis'] = None
        game_state['last_user_move_data'] = None
        game_state['last_ai_move_data'] = None
        game_state['starting_piece_counts'] = _count_pieces(bm.board)
        _analysis_cache_clear()
        return jsonify({
            'success': True,
            'fen': bm.get_current_fen()
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 400

@app.route('/api/last-analysis', methods=['GET'])
def get_last_analysis():
    """Get the last move analysis (may be still computing)"""
    return jsonify(game_state['last_analysis'] or {})

@app.route('/api/play-mode', methods=['POST'])
def set_play_mode():
    """Set play mode and color
    
    Request body: {
        "mode": "analyze" | "play_vs_ai",
        "color": "white" | "black"
    }
    """
    data = request.get_json(silent=True) or {}
    mode = str(data.get('mode', 'analyze')).strip().lower()
    color = str(data.get('color', 'white')).strip().lower()
    
    if mode not in ['analyze', 'play_vs_ai']:
        return jsonify({'error': 'Invalid mode'}), 400
    
    if color not in ['white', 'black']:
        return jsonify({'error': 'Invalid color'}), 400
    
    game_state['play_mode'] = mode
    game_state['user_color'] = color
    game_state['board_manager'].reset()
    game_state['last_analysis'] = None
    game_state['last_user_move_data'] = None
    game_state['last_ai_move_data'] = None
    game_state['starting_piece_counts'] = _count_pieces(game_state['board_manager'].board)
    _analysis_cache_clear()
    
    return jsonify({
        'success': True,
        'play_mode': mode,
        'user_color': color
    })

@app.route('/api/ai-move', methods=['GET'])
def get_ai_move():
    """Get the AI's best move for current position and make it"""
    orch = game_state['orchestrator']
    
    if not orch:
        return jsonify({'error': 'Engine not available'}), 500
    
    bm = game_state['board_manager']
    fen = bm.get_current_fen()
    
    try:
        hint_data = orch.engine.analyze(fen, "")
        best_move = hint_data.get("best_move", "unknown")
        
        if best_move == "unknown" or best_move == "?":
            return jsonify({'error': "Couldn't find a move"}), 400
        
        # Make the move automatically
        from_sq = best_move[:2]
        to_sq = best_move[2:4]
        promotion = best_move[4] if len(best_move) > 4 else None
        
        if bm.make_move(from_sq, to_sq, promotion=promotion):
            # Track this AI move for explanation button
            game_state['last_ai_move_data'] = {
                'fen_before': fen,
                'move_uci': best_move
            }
            _analysis_cache_clear()
            
            return jsonify({
                'success': True,
                'move': best_move,
                'from': from_sq,
                'to': to_sq,
                'promotion': promotion,
                'fen': bm.get_current_fen()
            })
        else:
            return jsonify({'error': 'Failed to make AI move'}), 400
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/skill-level', methods=['POST'])
def set_skill_level():
    """Set the skill level for explanations"""
    data = request.get_json(silent=True) or {}
    skill = (data.get('skill_level') or data.get('level') or '').strip().title()
    
    if skill not in ['Beginner', 'Intermediate', 'Advanced']:
        return jsonify({'error': 'Invalid skill level'}), 400
    
    game_state['skill_level'] = skill
    return jsonify({'success': True, 'skill_level': skill})

# --- VISION ANALYSIS ENDPOINT ---
@app.route('/api/analyze-board-image', methods=['POST'])
def analyze_board_image():
    """Temporary hardcoded upload path: always map image uploads to one known FEN."""
    bm = game_state['board_manager']

    data = request.get_json(silent=True) or {}
    image_data = data.get('image_data') or data.get('image_url')
    if not image_data:
        return jsonify({'error': 'image_data is required (data URL or image URL)'}), 400

    fen = HARDCODED_UPLOAD_FEN

    try:
        bm.reset(fen)
        game_state['last_analysis'] = None
        game_state['last_user_move_data'] = None
        game_state['last_ai_move_data'] = None
        game_state['starting_piece_counts'] = _count_pieces(bm.board)
        _analysis_cache_clear()
    except Exception as e:
        return jsonify({'error': f'Failed to load hardcoded FEN: {e}'}), 500

    return jsonify({
        'quality': 'Vision Board Analysis',
        'eval_diff': None,
        'best_move': None,
        'concept_tags': [],
        'explanation': 'Board updated from uploaded image using hardcoded FEN mapping.',
        'explanation_source': 'hardcoded',
        'extracted_fen': fen,
        'board_applied': True,
    })

# --- GAME ANALYSIS ENDPOINTS ---
@app.route('/api/analyze-position', methods=['GET', 'POST', 'OPTIONS'])
def analyze_position():
    """Analyze the current position - material balance, piece activity, pawn structure"""
    print(f"[ROUTE] /api/analyze-position called, method={request.method}")
    orch = game_state['orchestrator']
    if not orch:
        return jsonify({'error': 'Engine not available'}), 500
    
    try:
        bm = game_state['board_manager']
        fen = bm.get_current_fen()
        used_fallback = False

        cached = _analysis_cache_get('analyze-position', fen)
        if cached:
            return jsonify(cached)

        # Try to get engine context if available
        try:
            engine_data = orch.engine.analyze(fen, "")
            board_eval = engine_data.get('engine_score', engine_data.get('cp', 0))
        except Exception:
            engine_data = {}
            board_eval = 0

        # Build a clear, game-level prompt for position overview
        prompt = f"""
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
"""

        print(f"[ANALYZE-POS] Sending prompt to LLM:\n{prompt[:200]}...")
        try:
            explanation = orch.explainer.generate_custom(prompt)
        except Exception as e:
            print(f"[ANALYSE-POS] Explainer failed: {e}")
            explanation = None

        if _is_unusable_explanation(explanation):
            used_fallback = True
            # Fallback: simple handcrafted overview using material count
            board = bm.board
            eval_text = f"Position evaluation approx: {board_eval/100:.1f} pawns. " if board_eval else "Position evaluation: approx equal. "
            if board_eval > 300:
                explanation = eval_text + "White has a clear advantage."
            elif board_eval < -300:
                explanation = eval_text + "Black has a clear advantage."
            elif board_eval > 100:
                explanation = eval_text + "White is slightly better."
            elif board_eval < -100:
                explanation = eval_text + "Black is slightly better."
            else:
                explanation = eval_text + "Material and position are roughly balanced."

        result = {
            'quality': 'Position Analysis',
            'eval_diff': None,
            'best_move': None,
            'concept_tags': [],
            'explanation': explanation,
            'explanation_source': 'fallback' if used_fallback else 'llm'
        }
        _analysis_cache_set('analyze-position', fen, result)
        return jsonify(result)
    except Exception as e:
        print(f"[ANALYZE-POS] Unexpected Error: {e}")
        # Return a friendly fallback rather than a 400 so frontend shows helpful text
        return jsonify({
            'quality': 'Position Analysis',
            'explanation': 'Analysis currently unavailable. Please try again or enable EXPLAINER_USE_MOCK for offline explanations.',
            'explanation_source': 'fallback'
        })

@app.route('/api/analyze-threats', methods=['GET', 'POST', 'OPTIONS'])
def analyze_threats():
    """Analyze tactical threats - pins, forks, hanging pieces"""
    print(f"[ROUTE] /api/analyze-threats called, method={request.method}")
    orch = game_state['orchestrator']
    if not orch:
        return jsonify({'error': 'Engine not available'}), 500
    
    try:
        bm = game_state['board_manager']
        fen = bm.get_current_fen()
        used_fallback = False

        cached = _analysis_cache_get('analyze-threats', fen)
        if cached:
            return jsonify(cached)

        # Get concepts (tactical motifs)
        try:
            concepts = orch.concepts.detect(fen)
        except Exception:
            concepts = []

        try:
            engine_data = orch.engine.analyze(fen, "")
        except Exception:
            engine_data = {}

        threat_concepts = [c for c in concepts if any(x in c.lower() for x in ['pin', 'fork', 'check', 'hanging', 'threat', 'attack'])]

        # Build a game-level tactical prompt
        prompt = f"""
[ROLE]
You are a chess coach that identifies tactical themes in the position.

[POSITION]
FEN: {fen}
Tactical motifs found by static detector: {', '.join(threat_concepts) if threat_concepts else 'None'}

[TASK]
List immediate tactical threats and vulnerabilities (checks, captures, forks, pins, hanging pieces). For each side, mention 1-2 concrete tactical resources or motifs and any short tactics the player should watch for in the next 2 moves. Be concise and actionable.
"""

        try:
            explanation = orch.explainer.generate_custom(prompt)
        except Exception as e:
            print(f"[ANALYZE-THREATS] Explainer failed: {e}")
            explanation = None

        if _is_unusable_explanation(explanation):
            used_fallback = True
            if threat_concepts:
                explanation = f"Tactical motifs detected: {', '.join(threat_concepts)}. Check for immediate captures or checks."
            else:
                explanation = "No obvious tactical threats detected. Look to improve piece activity and coordination."

        result = {
            'quality': 'Tactical Analysis',
            'eval_diff': None,
            'best_move': None,
            'explanation': explanation,
            'concept_tags': threat_concepts,
            'explanation_source': 'fallback' if used_fallback else 'llm'
        }
        _analysis_cache_set('analyze-threats', fen, result)
        return jsonify(result)
    except Exception as e:
        print(f"[ANALYZE-THREATS] Unexpected Error: {e}")
        return jsonify({
            'quality': 'Tactical Analysis',
            'explanation': 'Tactical analysis currently unavailable. Try again later.',
            'concept_tags': [],
            'explanation_source': 'fallback'
        })

@app.route('/api/analyze-plans', methods=['GET', 'POST', 'OPTIONS'])
def analyze_plans():
    """Analyze strategic plans - what each side is trying to do"""
    print(f"[ROUTE] /api/analyze-plans called, method={request.method}")
    orch = game_state['orchestrator']
    if not orch:
        return jsonify({'error': 'Engine not available'}), 500
    
    try:
        bm = game_state['board_manager']
        fen = bm.get_current_fen()
        used_fallback = False

        cached = _analysis_cache_get('analyze-plans', fen)
        if cached:
            return jsonify(cached)

        try:
            engine_data = orch.engine.analyze(fen, "")
            board_eval = engine_data.get('engine_score', engine_data.get('cp', 0))
        except Exception:
            engine_data = {}
            board_eval = 0

        # Build a game-level strategic prompt
        prompt = f"""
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
"""

        try:
            explanation = orch.explainer.generate_custom(prompt)
        except Exception as e:
            print(f"[ANALYZE-PLANS] Explainer failed: {e}")
            explanation = None

        if _is_unusable_explanation(explanation):
            used_fallback = True
            explanation = "White should focus on piece coordination and king safety; Black should seek counterplay and challenge the center."

        result = {
            'quality': 'Strategic Analysis',
            'eval_diff': None,
            'best_move': None,
            'explanation': explanation,
            'explanation_source': 'fallback' if used_fallback else 'llm'
        }
        _analysis_cache_set('analyze-plans', fen, result)
        return jsonify(result)
    except Exception as e:
        print(f"[ANALYZE-PLANS] Unexpected Error: {e}")
        return jsonify({
            'quality': 'Strategic Analysis',
            'explanation': 'Strategic analysis currently unavailable. Try again later.',
            'explanation_source': 'fallback'
        })

@app.route('/api/analyze-best-moves', methods=['GET', 'POST', 'OPTIONS'])
def analyze_best_moves():
    """Analyze best moves - top recommendations with explanations"""
    print(f"[ROUTE] /api/analyze-best-moves called, method={request.method}")
    orch = game_state['orchestrator']
    if not orch:
        return jsonify({'error': 'Engine not available'}), 500
    
    try:
        bm = game_state['board_manager']
        fen = bm.get_current_fen()
        used_fallback = False

        cached = _analysis_cache_get('analyze-best-moves', fen)
        if cached:
            return jsonify(cached)

        try:
            engine_data = orch.engine.analyze(fen, "")
            best_move = engine_data.get('best_move', '?')
        except Exception:
            engine_data = {}
            best_move = '?'

        if best_move == '?' or best_move == 'Unknown':
            used_fallback = True
            result = {
                'quality': 'Best Moves Analysis',
                'best_move': None,
                'explanation': 'Could not compute best moves at this time. Try again later.',
                'explanation_source': 'fallback'
            }
            _analysis_cache_set('analyze-best-moves', fen, result)
            return jsonify(result)

        try:
            explanation = orch.explainer.generate(fen, engine_data, [], is_ai_move=False)
        except Exception as e:
            print(f"[ANALYZE-BEST] Explainer failed: {e}")
            explanation = None

        if _is_unusable_explanation(explanation):
            used_fallback = True
            explanation = f"The best move is {best_move}. It improves your position by following engine recommendations."

        result = {
            'quality': 'Best Moves Analysis',
            'best_move': best_move,
            'explanation': explanation,
            'explanation_source': 'fallback' if used_fallback else 'llm'
        }
        _analysis_cache_set('analyze-best-moves', fen, result)
        return jsonify(result)
    except Exception as e:
        print(f"[ANALYZE-BEST] Unexpected Error: {e}")
        return jsonify({
            'quality': 'Best Moves Analysis',
            'best_move': None,
            'explanation': 'Best-move analysis currently unavailable. Try again later.',
            'explanation_source': 'fallback'
        })

# --- ERROR HANDLERS ---
@app.errorhandler(404)
def not_found(error):
    return jsonify({'error': 'Not found'}), 404

@app.errorhandler(500)
def internal_error(error):
    return jsonify({'error': 'Internal server error'}), 500

# --- RUN ---
if __name__ == '__main__':
    print("Starting Chessability Backend")
    print("API available at http://localhost:5000")
    print("Frontend available at http://localhost:5000")
    app.run(debug=False, host='localhost', port=5000)
