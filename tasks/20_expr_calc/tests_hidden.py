from hypothesis import given, settings
from hypothesis import strategies as st
from solution import calculate


def test_division_and_nested():
    assert calculate(" 14 - 3 / 2 ") == 13
    assert calculate("2 * (5 + 5 * 2) / 3 + (6 / 2 + 8)") == 21



@settings(max_examples=20, deadline=None)
@given(st.integers(0, 50), st.integers(0, 50), st.integers(1, 20))
def test_prop_calc_matches_python_prec(a: int, b: int, c: int) -> None:
    assert calculate(f"{a} + {b} * {c}") == a + b * c
