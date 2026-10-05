from hypothesis import given, settings
from hypothesis import strategies as st
from solution import search_rotated


def test_single_and_empty():
    assert search_rotated([], 1) == -1
    assert search_rotated([1], 1) == 0
    assert search_rotated([3, 1], 1) == 1



@settings(max_examples=20, deadline=None)
@given(
    st.lists(st.integers(-50, 50), unique=True, min_size=1, max_size=15),
    st.integers(0, 14),
    st.integers(-50, 50),
)
def test_prop_search_rotated_matches_linear(vals: list[int], rot: int, target: int) -> None:
    s = sorted(vals)
    r = rot % len(s)
    rotated = s[r:] + s[:r]
    expected = rotated.index(target) if target in rotated else -1
    assert search_rotated(rotated, target) == expected
