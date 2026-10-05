from hypothesis import given, settings
from hypothesis import strategies as st
from solution import is_valid_brackets


def test_empty():
    assert is_valid_brackets("") is True


def test_unclosed():
    assert is_valid_brackets("(((") is False
    assert is_valid_brackets(")") is False



@settings(max_examples=20, deadline=None)
@given(st.text(alphabet="()[]{}", min_size=0, max_size=16))
def test_prop_brackets_odd_length_false(s: str) -> None:
    res = is_valid_brackets(s)
    assert isinstance(res, bool)
    if len(s) % 2 == 1:
        assert res is False
