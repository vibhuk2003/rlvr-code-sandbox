from solution import is_valid_brackets


def test_valid():
    assert is_valid_brackets("()[]{}") is True
    assert is_valid_brackets("({[]})") is True


def test_invalid():
    assert is_valid_brackets("(]") is False
    assert is_valid_brackets("([)]") is False
