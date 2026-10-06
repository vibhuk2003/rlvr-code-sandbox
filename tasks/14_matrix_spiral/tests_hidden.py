from hypothesis import given, settings
from hypothesis import strategies as st
from solution import spiral_order


def test_rectangular_and_empty():
    assert spiral_order([]) == []
    assert spiral_order([[1, 2, 3, 4]]) == [1, 2, 3, 4]
    assert spiral_order([[1], [2], [3]]) == [1, 2, 3]



@settings(max_examples=20, deadline=None)
@given(st.integers(1, 5), st.integers(1, 5))
def test_prop_spiral_preserves_elements(rows: int, cols: int) -> None:
    mat = [[r * cols + c for c in range(cols)] for r in range(rows)]
    res = spiral_order(mat)
    assert len(res) == rows * cols
    assert sorted(res) == list(range(rows * cols))
