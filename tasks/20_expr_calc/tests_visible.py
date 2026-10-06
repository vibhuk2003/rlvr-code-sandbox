from solution import calculate


def test_precedence_and_parens():
    assert calculate("3 + 2 * 2") == 7
    assert calculate("(1+(4+5+2)-3)+(6+8)") == 23
