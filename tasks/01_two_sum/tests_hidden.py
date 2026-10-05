from hypothesis import given, settings
from hypothesis import strategies as st
from solution import two_sum


def test_duplicates():
    assert two_sum([3, 3], 6) == [0, 1]


def test_no_solution():
    assert two_sum([1, 2, 3], 10) == []


def test_large_input():
    nums = list(range(1000))
    assert two_sum(nums, 1997) == [998, 999]



@settings(max_examples=20, deadline=None)
@given(st.lists(st.integers(-50, 50), min_size=2, max_size=20), st.integers(-100, 100))
def test_prop_two_sum_invariant(nums: list[int], target: int) -> None:
    res = two_sum(nums, target)
    if res:
        i, j = res
        assert 0 <= i < j < len(nums)
        assert nums[i] + nums[j] == target
    else:
        for i in range(len(nums)):
            for j in range(i + 1, len(nums)):
                assert nums[i] + nums[j] != target
