from hypothesis import given, settings
from hypothesis import strategies as st
from solution import length_of_longest_substring


def test_edge_cases():
    assert length_of_longest_substring("") == 0
    assert length_of_longest_substring("pwwkew") == 3
    assert length_of_longest_substring("dvdf") == 3



@settings(max_examples=20, deadline=None)
@given(st.text(alphabet="abcd", max_size=20))
def test_prop_longest_unique_bounds(s: str) -> None:
    res = length_of_longest_substring(s)
    assert 0 <= res <= min(len(s), len(set(s)))
