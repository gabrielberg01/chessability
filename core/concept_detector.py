import chess
from typing import List

class ConceptDetector:
    """
    Identifies static patterns on the board (Pins, Forks, Hanging Pieces).
    """

    def detect(self, fen: str) -> List[str]:
        board = chess.Board(fen)
        tags = []

        # 1. Check for Check
        if board.is_check():
            tags.append("King in Check")

        # 2. Check for Material Imbalance
        # Count queens as a proxy for 'endgame' or 'middle game'
        white_queens = len(board.pieces(chess.QUEEN, chess.WHITE))
        black_queens = len(board.pieces(chess.QUEEN, chess.BLACK))
        if white_queens == 0 and black_queens == 0:
            tags.append("Endgame Phase")

        # 3. Detect Pins (Absolute pins against the King)
        # Iterate over all pieces of the current turn's color
        for square in chess.SQUARES:
            piece = board.piece_at(square)
            if piece and piece.color == board.turn:
                if board.is_pinned(board.turn, square):
                    tags.append(f"Pinned Piece on {chess.square_name(square)}")

        # 4. Center Control - Only tag if both sides have pawns in center (actual tension)
        center_squares = [chess.E4, chess.D4, chess.E5, chess.D5]
        white_center_pawns = sum(1 for sq in center_squares if board.piece_at(sq) and board.piece_at(sq).color == chess.WHITE and board.piece_at(sq).piece_type == chess.PAWN)
        black_center_pawns = sum(1 for sq in center_squares if board.piece_at(sq) and board.piece_at(sq).color == chess.BLACK and board.piece_at(sq).piece_type == chess.PAWN)
        
        # Only tag as "Center Tension" if BOTH sides have pawns in center (real tension)
        if white_center_pawns > 0 and black_center_pawns > 0:
            tags.append("Center Tension")
        
        # 5. Detect Forks (one piece attacking two or more opponent pieces)
        for square in chess.SQUARES:
            piece = board.piece_at(square)
            if piece and piece.color == board.turn:
                # Get all squares this piece attacks
                attacked_squares = board.attacks(square)
                attacked_pieces = [board.piece_at(sq) for sq in attacked_squares if board.piece_at(sq) and board.piece_at(sq).color != piece.color]
                
                # If attacking 2+ pieces, it's a fork (or a family fork)
                if len(attacked_pieces) >= 2:
                    piece_str = chess.piece_name(piece.piece_type).capitalize()
                    tags.append(f"Fork Opportunity ({piece_str} on {chess.square_name(square)})")
                    break  # Limit to one fork tag per move
        
        # 6. Detect Hanging Pieces (undefended pieces under attack)
        for square in chess.SQUARES:
            piece = board.piece_at(square)
            if piece and piece.color == board.turn:
                # Check if this piece is under attack and undefended
                attackers = board.attackers(not piece.color, square)
                defenders = board.attackers(piece.color, square)
                
                if len(attackers) > 0 and len(defenders) == 0:
                    piece_str = chess.piece_name(piece.piece_type).capitalize()
                    tags.append(f"Hanging Piece ({piece_str} on {chess.square_name(square)})")
                    break  # Limit to one hanging piece tag per move

        return tags