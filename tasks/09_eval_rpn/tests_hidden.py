from hypothesis import given, settings
from hypothesis import strategies as st
from solution import eval_rpn


def test_negative_truncation():
    assert eval_rpn(["10", "6", "9", "3", "+", "-11", "*", "/", "*", "17", "+", "5", "+"]) == 22
    assert eval_rpn(["-7", "3", "/"]) == -2



@settings(max_examples=20, deadline=None)
@given(st.integers(-50, 50), st.integers(-50, 50))
def test_prop_eval_rpn_add_sub(a: int, b: int) -> None:
    assert eval_rpn([str(a), str(b), "+"]) == a + b
    assert eval_rpn([str(a), str(b), "-"]) == a - b
