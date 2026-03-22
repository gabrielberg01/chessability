import streamlit as st
import chess
import chess.svg
import re
from streamlit.components.v1 import html as components_html
import os
from core.orchestrator import Orchestrator
from core.board_manager import BoardManager

# --- CONFIGURATION ---
st.set_page_config(page_title="Chessability", layout="wide")
STOCKFISH_PATH = "stockfish_engine.exe" if os.name == 'nt' else "./stockfish_engine"

# --- HELPER FUNCTIONS (MUST BE AT TOP) ---
def get_piece_emoji(piece_symbol: str) -> str:
    """Convert chess piece symbol to emoji."""
    emoji_map = {
        'P': '♙', 'N': '♘', 'B': '♗', 'R': '♖', 'Q': '♕', 'K': '♔',
        'p': '♟', 'n': '♞', 'b': '♝', 'r': '♜', 'q': '♛', 'k': '♚'
    }
    return emoji_map.get(piece_symbol, '⬜')

def handle_square_click(square_name: str, bm: BoardManager):
    """Handle click on a board square."""
    from_sq = st.session_state.selected_from_square
    
    if from_sq is None:
        # First click: select a piece
        piece = bm.get_piece_at(square_name)
        if piece and ((piece.isupper() and bm.whose_turn() == 'white') or 
                       (piece.islower() and bm.whose_turn() == 'black')):
            st.session_state.selected_from_square = square_name
            st.session_state.hint_best_move = None
            st.session_state.hint_stage = 0
            st.rerun()
    else:
        # Second click: try to move
        if square_name == from_sq:
            st.session_state.selected_from_square = None
            st.rerun()
        elif bm.make_move(from_sq, square_name):
            st.session_state.selected_from_square = None
            st.session_state.hint_best_move = None
            st.session_state.hint_stage = 0
            st.session_state.last_analysis = None
            st.success(f"Moved {from_sq} → {square_name}")
            st.rerun()
        else:
            st.error(f"Illegal move: {from_sq} → {square_name}")
            st.session_state.selected_from_square = None
            st.rerun()

# --- INITIALIZE CACHED RESOURCES ---
@st.cache_resource
def get_orchestrator():
    """Initialize Orchestrator once per session."""
    if not os.path.exists(STOCKFISH_PATH):
        st.error(f"Stockfish not found at {STOCKFISH_PATH}")
        return None
    return Orchestrator(STOCKFISH_PATH)

orch = get_orchestrator()

# --- INITIALIZE SESSION STATE ---
def init_session_state():
    """Initialize game state tracking."""
    if "board_manager" not in st.session_state:
        st.session_state.board_manager = BoardManager()
    
    if "last_analysis" not in st.session_state:
        st.session_state.last_analysis = None
    
    if "selected_from_square" not in st.session_state:
        st.session_state.selected_from_square = None
    
    if "hint_best_move" not in st.session_state:
        st.session_state.hint_best_move = None
    
    if "hint_stage" not in st.session_state:
        st.session_state.hint_stage = 0  # 0 = no hint, 1 = from square, 2 = to square

init_session_state()

# --- SIDEBAR CONTROLS ---
st.sidebar.title("⚙️ Game Controls")
skill_level = st.sidebar.select_slider(
    "📚 Student Level",
    options=["Beginner", "Intermediate", "Advanced"],
    value="Intermediate"
)

st.sidebar.markdown("---")

# Custom FEN Input
with st.sidebar.expander("🎯 Load Custom Position"):
    custom_fen = st.text_input(
        "Paste FEN:",
        value=chess.STARTING_FEN,
        help="Leave blank to use standard starting position"
    )
    if st.button("Load FEN"):
        try:
            chess.Board(custom_fen)  # Validate
            st.session_state.board_manager.reset(custom_fen)
            st.session_state.selected_from_square = None
            st.session_state.hint_best_move = None
            st.session_state.hint_stage = 0
            st.session_state.last_analysis = None
            st.success("Position loaded!")
        except:
            st.error("Invalid FEN")

# Game controls
col_undo, col_reset = st.sidebar.columns(2)
with col_undo:
    if st.button("Undo", use_container_width=True):
        if st.session_state.board_manager.undo_last_move():
            st.session_state.selected_from_square = None
            st.session_state.hint_best_move = None
            st.session_state.hint_stage = 0
            st.session_state.last_analysis = None
            st.success("Move undone")
        else:
            st.info("No moves to undo")

with col_reset:
    if st.button("New Game", use_container_width=True):
        st.session_state.board_manager.reset()
        st.session_state.selected_from_square = None
        st.session_state.hint_best_move = None
        st.session_state.hint_stage = 0
        st.session_state.last_analysis = None
        st.success("New game started!")

# Move history
st.sidebar.markdown("---")
st.sidebar.subheader("Move History")
move_history = st.session_state.board_manager.get_move_history()
if move_history:
    # Display in pairs (white, black)
    display_moves = []
    for i in range(0, len(move_history), 2):
        pair = f"{(i//2)+1}. {move_history[i]}"
        if i + 1 < len(move_history):
            pair += f" {move_history[i+1]}"
        display_moves.append(pair)
    st.sidebar.caption("\n".join(display_moves))
else:
    st.sidebar.caption("No moves yet")

# --- MAIN BOARD AREA ---
st.title("Chessability")
st.markdown("**Click to select a piece, then click to move. Use Hint to get coaching!**")

# Get current board state
board_manager = st.session_state.board_manager
current_fen = board_manager.get_current_fen()

# Create board with highlighting
board = chess.Board(current_fen)

# Build SVG with highlights for selected square and legal moves
squares_to_highlight = {}

if st.session_state.selected_from_square:
    from_square = chess.parse_square(st.session_state.selected_from_square)
    # light gray for selected piece
    squares_to_highlight[from_square] = "#D3D3D3"
    
    # Highlight legal destinations
    legal_dests = board_manager.get_legal_destinations(st.session_state.selected_from_square)
    for dest_name in legal_dests:
        dest_square = chess.parse_square(dest_name)
        # light green for legal destinations
        squares_to_highlight[dest_square] = "#90EE90"

# Highlight hint squares if active
if st.session_state.hint_best_move:
    from_sq = st.session_state.hint_best_move[:2]
    to_sq = st.session_state.hint_best_move[2:]
    
    if st.session_state.hint_stage >= 1:
        # Stage 1: Highlight the piece to move (yellow)
        from_square = chess.parse_square(from_sq)
        squares_to_highlight[from_square] = "#FFFF66"
    
    if st.session_state.hint_stage >= 2:
        # Stage 2: Highlight the destination (orange)
        to_square = chess.parse_square(to_sq)
        squares_to_highlight[to_square] = "#FFA500"

# Render interactive board using chessboard.js embedded in HTML
# Convert python-chess board to FEN for chessboard.js
current_fen = board_manager.get_current_fen()

# Create CSS highlighting map for squares
highlight_styles = ""
for sq_idx, color in squares_to_highlight.items():
    sq_name = chess.square_name(sq_idx)
    highlight_styles += f".square-{sq_name} {{ background-color: {color} !important; }}\n"

# Create the interactive chessboard HTML component
chessboard_html = f"""
<!DOCTYPE html>
<html>
<head>
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/chessboard.js/1.0.0/chessboard.min.css">
    <style>
        body {{
            font-family: Arial, sans-serif;
            margin: 0;
            padding: 10px;
            background: white;
        }}
        #board {{
            width: 500px;
            height: 500px;
        }}
        .square-a1 {{ background-color: #f0d9b5; }}
        .square-a2 {{ background-color: #baca44; }}
        .square-a3 {{ background-color: #f0d9b5; }}
        {highlight_styles}
    </style>
</head>
<body>
    <div id="board"></div>
    <script src="https://cdnjs.cloudflare.com/ajax/libs/chessboard.js/1.0.0/chessboard.min.js"></script>
    <script>
        var board = Chessboard('board', {{
            position: '{current_fen}',
            draggable: true,
            dropOffBoard: 'trash',
            sparePieces: false,
            onDrop: function(source, target, piece, newPos, oldPos, orientation) {{
                // Just return snapback - we'll use buttons below for move submission
                return 'snapback';
            }}
        }});
    </script>
</body>
</html>
"""

# Render the chessboard display
components_html(chessboard_html, height=550, scrolling=False)

# Add button grid for move submission - positioned right below board
st.markdown("**Click squares to move**", help="Click a square to select a piece, then click a destination square to move")

for rank_idx in range(8):
    cols = st.columns(8)
    for file_idx in range(8):
        square_idx = (7 - rank_idx) * 8 + file_idx
        square_name = chess.square_name(square_idx)
        
        with cols[file_idx]:
            if st.button("", key=f"sq_{square_name}", use_container_width=True):
                handle_square_click(square_name, board_manager)
st.subheader("Coaching Panel")

col_analyze, col_hint = st.columns(2)

with col_analyze:
    if st.button("Analyze Last Move", use_container_width=True):
        if move_history and orch:
            # Reconstruct FEN before last move
            temp_board = chess.Board()
            for i, move_uci in enumerate(move_history[:-1]):
                move = chess.Move.from_uci(move_uci)
                temp_board.push(move)
            
            last_move_uci = move_history[-1]
            fen_before = temp_board.fen()
            
            with st.spinner("Analyzing..."):
                try:
                    result = orch.process_move(fen_before, last_move_uci)
                    st.session_state.last_analysis = result
                    st.rerun()
                except Exception as e:
                    st.error(f"Analysis failed: {e}")
        else:
            st.info("Make a move first")

with col_hint:
    if st.button("Get Hint", use_container_width=True):
        if orch:
            if st.session_state.hint_best_move is None:
                # First hint click: get the best move from engine
                try:
                    hint_data = orch.engine.analyze(current_fen, "")
                    best_move = hint_data.get("best_move", "unknown")
                    
                    if best_move != "unknown" and best_move != "?":
                        st.session_state.hint_best_move = best_move
                        st.session_state.hint_stage = 1
                        st.rerun()
                    else:
                        st.error("Engine couldn't find a move")
                except Exception as e:
                    st.error(f"Hint failed: {e}")
            elif st.session_state.hint_stage == 1:
                # Second hint click: advance to show destination
                st.session_state.hint_stage = 2
                st.rerun()
            else:
                # Reset hint
                st.session_state.hint_best_move = None
                st.session_state.hint_stage = 0
                st.rerun()
        else:
            st.error("Engine not available")

# Display hint feedback
if st.session_state.hint_stage == 1 and st.session_state.hint_best_move:
    hint_move = st.session_state.hint_best_move
    st.info(f"Stage 1: Move the piece at **{hint_move[:2].upper()}**. Click 'Get Hint' again to see where!")

if st.session_state.hint_stage >= 2 and st.session_state.hint_best_move:
    hint_move = st.session_state.hint_best_move
    st.success(f"Stage 2: Best move is **{hint_move[:2].upper()} → {hint_move[2:].upper()}**")

# --- DISPLAY ANALYSIS ---
if st.session_state.last_analysis:
    analysis = st.session_state.last_analysis
    
    st.markdown("---")
    st.subheader("Move Analysis")
    
    m1, m2, m3 = st.columns(3)
    with m1:
        st.metric("Quality", analysis.get('quality', 'N/A'))
    with m2:
        eval_diff = analysis.get('eval_diff', 0)
        st.metric("Score Loss (cp)", f"{eval_diff}")
    with m3:
        st.metric("Best Alternative", analysis.get('best_move', '?'))
    
    # Concept tags
    tags = analysis.get('concept_tags', [])
    if tags:
        st.markdown("**Tags:**")
        for tag in tags:
            st.caption(f"• {tag}")
    
    # Coach explanation
    st.markdown("---")
    st.subheader("Coach Feedback")
    st.info(analysis.get('explanation', 'No explanation available'))