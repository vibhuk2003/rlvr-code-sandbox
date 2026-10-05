from hypothesis import given, settings
from hypothesis import strategies as st
from solution import merge_intervals


def test_empty():
    assert merge_intervals([]) == []


def test_unsorted_nested():
    assert merge_intervals([[5, 10], [1, 12], [2, 3]]) == [[1, 12]]



@settings(max_examples=20, deadline=None)
@given(
    st.lists(
        st.tuples(st.integers(-20, 20), st.integers(0, 20)).map(lambda t: [t[0], t[0] + t[1]]),
        max_size=12,
    )
)
def test_prop_merged_disjoint_and_sorted(intervals: list[list[int]]) -> None:
    merged = merge_intervals(intervals)
    for k in range(len(merged) - 1):
        assert merged[k][1] < merged[k + 1][0]
