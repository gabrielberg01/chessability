from core.board_manager import BoardManager
import chess


def test_basic_moves():
    bm = BoardManager()
    assert bm.get_move_count() == 0
    assert bm.get_piece_at('e2') == 'P'

    # legal move
    assert bm.make_move('e2','e4')
    assert bm.get_move_count() == 1

    # illegal move
    assert not bm.make_move('e4','e4')  # moving to same square illegal

    # undo
    assert bm.undo_last_move()
    assert bm.get_move_count() == 0


def test_castling():
    # setup position for white castling kingside
    fen = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1'
    bm = BoardManager(fen)
    # play moves to allow castling: e2e4, e7e5, g1f3, b8c6, f1c4, g8f6, e1g1
    assert bm.make_move_uci('e2e4')
    assert bm.make_move_uci('e7e5')
    assert bm.make_move_uci('g1f3')
    assert bm.make_move_uci('b8c6')
    assert bm.make_move_uci('f1c4')
    assert bm.make_move_uci('g8f6')
    assert bm.make_move_uci('e1g1')
    assert bm.whose_turn() == 'black'


def test_promotion():
    # construct a promotion scenario (white pawn on seventh rank)
    fen = '8/P7/8/8/8/8/8/k6K w - - 0 1'
    bm = BoardManager(fen)
    # move pawn a7 -> a8 promoting to queen (uci a7a8q)
    assert bm.make_move_uci('a7a8q')
    assert 'q' in bm.get_piece_at('a8').lower()


if __name__ == '__main__':
    print('Running BoardManager tests...')
    test_basic_moves()
    print('basic moves OK')
    test_castling()
    print('castling OK')
    test_promotion()
    print('promotion OK')
    print('All tests passed')
