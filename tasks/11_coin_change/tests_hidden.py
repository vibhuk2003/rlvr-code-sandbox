from hypothesis import given, settings
from hypothesis import strategies as st
from solution import coin_change


def test_zero_and_large():
    assert coin_change([1], 0) == 0
    assert coin_change([1, 3, 4], 6) == 2



@settings(max_examples=20, deadline=None)
@given(st.integers(0, 30))
def test_prop_coin_change_unit_coin_upper_bound(amount: int) -> None:
    res = coin_change([1, 5, 10], amount)
    assert 0 <= res <= amount
