from hypothesis import given, settings
from hypothesis import strategies as st
from solution import top_k_frequent


def test_tie_break():
    assert top_k_frequent([4, 4, 2, 2, 9], 2) == [2, 4]


def test_zero_k():
    assert top_k_frequent([1, 2, 3], 0) == []



@settings(max_examples=20, deadline=None)
@given(st.lists(st.integers(-10, 10), min_size=1, max_size=25))
def test_prop_top_k_length_and_uniqueness(nums: list[int]) -> None:
    k = min(3, len(set(nums)))
    res = top_k_frequent(nums, k)
    assert len(res) == k
    assert len(set(res)) == k
    assert all(x in nums for x in res)
