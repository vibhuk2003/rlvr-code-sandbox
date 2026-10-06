from hypothesis import given, settings
from hypothesis import strategies as st
from solution import find_kth_largest


def test_extremes():
    assert find_kth_largest([1], 1) == 1
    assert find_kth_largest([-1, -5, 0, 2], 4) == -5



@settings(max_examples=20, deadline=None)
@given(st.lists(st.integers(-50, 50), min_size=1, max_size=20))
def test_prop_kth_largest_matches_sorted(nums: list[int]) -> None:
    k = max(1, len(nums) // 2)
    assert find_kth_largest(nums, k) == sorted(nums, reverse=True)[k - 1]
