from hypothesis import given, settings
from hypothesis import strategies as st
from solution import can_finish


def test_disconnected_and_self_loop():
    assert can_finish(4, [[1, 0], [3, 2]]) is True
    assert can_finish(1, [[0, 0]]) is False



@settings(max_examples=20, deadline=None)
@given(st.integers(1, 6))
def test_prop_empty_prereqs_always_possible(n: int) -> None:
    assert can_finish(n, []) is True
