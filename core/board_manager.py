import chess
from typing import List, Optional, Tuple


class BoardManager:
    """
    Encapsulates board state, move validation, and history.
    
    Provides a clean interface for:
    - FEN state management
    - Move validation and application
    - Legal moves lookup
    - History tracking and undo
    """

    def __init__(self, starting_fen: str = chess.STARTING_FEN):
        """
        Initialize with a starting position.
        
        Args:
            starting_fen: FEN string (default: standard chess starting position)
        """
        self.board = chess.Board(starting_fen)
        self.move_history: List[str] = []  # UCI notation moves

    def get_current_fen(self) -> str:
        """Return current board FEN."""
        return self.board.fen()

    def get_legal_moves(self) -> List[str]:
        """Return list of legal moves in UCI notation."""
        return [move.uci() for move in self.board.legal_moves]

    def get_legal_destinations(self, from_square_name: str) -> List[str]:
        """
        Get all legal destination squares for a piece on from_square.
        
        Args:
            from_square_name: Square name like "e2", "d4", etc.
            
        Returns:
            List of destination square names (e.g., ["e3", "e4"])
        """
        try:
            from_square = chess.parse_square(from_square_name)
        except ValueError:
            return []

        destinations = []
        for move in self.board.legal_moves:
            if move.from_square == from_square:
                destinations.append(chess.square_name(move.to_square))
        return destinations

    def _resolve_move(
        self,
        from_square: str,
        to_square: str,
        promotion: Optional[str] = None
    ) -> Optional[chess.Move]:
        """
        Resolve a legal move object from from/to squares.

        If promotion is omitted and the move is a promotion, auto-queen is used.
        """
        candidates: List[str] = []

        if promotion:
            promo = str(promotion).lower()
            if promo in ("q", "r", "b", "n"):
                candidates.append(f"{from_square}{to_square}{promo}")
        else:
            # Normal 4-char UCI first, then auto-promotion fallback (queen-first).
            candidates.append(f"{from_square}{to_square}")
            candidates.extend(
                f"{from_square}{to_square}{promo}" for promo in ("q", "r", "b", "n")
            )

        for move_uci in candidates:
            try:
                move = chess.Move.from_uci(move_uci)
            except ValueError:
                continue
            if move in self.board.legal_moves:
                return move
        return None

    def is_legal_move(self, from_square: str, to_square: str, promotion: Optional[str] = None) -> bool:
        """
        Check if a move is legal.
        
        Args:
            from_square: Source square name (e.g., "e2")
            to_square: Destination square name (e.g., "e4")
            
        Returns:
            True if move is legal, False otherwise
        """
        return self._resolve_move(from_square, to_square, promotion=promotion) is not None

    def make_move(self, from_square: str, to_square: str, promotion: Optional[str] = None) -> bool:
        """
        Apply a move to the board.
        
        Args:
            from_square: Source square name
            to_square: Destination square name
            
        Returns:
            True if move was successful, False if illegal
        """
        move = self._resolve_move(from_square, to_square, promotion=promotion)
        if move is None:
            return False

        try:
            self.board.push(move)
            self.move_history.append(move.uci())
            return True
        except Exception:
            return False

    def make_move_uci(self, move_uci: str) -> bool:
        """
        Apply a move in UCI notation.
        
        Args:
            move_uci: Move in UCI format (e.g., "e2e4")
            
        Returns:
            True if move was successful, False if illegal
        """
        try:
            move = chess.Move.from_uci(move_uci)
            if move not in self.board.legal_moves:
                return False
            self.board.push(move)
            self.move_history.append(move_uci)
            return True
        except:
            return False

    def undo_last_move(self) -> bool:
        """
        Undo the last move.
        
        Returns:
            True if undo was successful, False if no moves to undo
        """
        if not self.move_history:
            return False
        
        self.board.pop()
        self.move_history.pop()
        return True

    def reset(self, starting_fen: str = chess.STARTING_FEN) -> None:
        """Reset board to starting position (or custom FEN)."""
        self.board = chess.Board(starting_fen)
        self.move_history = []

    def get_move_history(self) -> List[str]:
        """Return list of all moves played (UCI notation)."""
        return self.move_history.copy()

    def get_move_count(self) -> int:
        """Return number of moves played."""
        return len(self.move_history)

    def is_game_over(self) -> bool:
        """Check if game is over (checkmate, stalemate, etc.)."""
        return self.board.is_game_over()

    def get_game_outcome(self) -> Optional[str]:
        """
        Get game outcome if game is over.
        
        Returns:
            "white_win", "black_win", "draw", or None if game ongoing
        """
        if not self.is_game_over():
            return None
        
        outcome = self.board.outcome()
        if outcome:
            if outcome.winner == chess.WHITE:
                return "white_win"
            elif outcome.winner == chess.BLACK:
                return "black_win"
            else:
                return "draw"
        return None

    def get_piece_at(self, square_name: str) -> Optional[str]:
        """
        Get piece at a square.
        
        Args:
            square_name: Square name (e.g., "e2")
            
        Returns:
            Piece symbol ("P", "N", "B", "R", "Q", "K", lowercase for black), or None
        """
        try:
            square = chess.parse_square(square_name)
            piece = self.board.piece_at(square)
            return piece.symbol() if piece else None
        except:
            return None

    def whose_turn(self) -> str:
        """Return 'white' or 'black'."""
        return "white" if self.board.turn else "black"
