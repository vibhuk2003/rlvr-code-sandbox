from hypothesis import given, settings
from hypothesis import strategies as st
from solution import group_anagrams


def test_empty_strings():
    assert group_anagrams(["", ""]) == [["", ""]]
    assert group_anagrams([]) == []



@settings(max_examples=20, deadline=None)
@given(st.lists(st.text(alphabet="abc", min_size=0, max_size=4), max_size=12))
def test_prop_group_anagrams_preserves_multiset(words: list[str]) -> None:
    groups = group_anagrams(words)
    flat = [w for g in groups for w in g]
    assert sorted(flat) == sorted(words)
