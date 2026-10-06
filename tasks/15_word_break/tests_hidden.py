from hypothesis import given, settings
from hypothesis import strategies as st
from solution import word_break


def test_reuse_words():
    assert word_break("applepenapple", ["apple", "pen"]) is True
    assert word_break("a", []) is False



@settings(max_examples=20, deadline=None)
@given(st.lists(st.text(alphabet="ab", min_size=1, max_size=3), min_size=1, max_size=4))
def test_prop_word_break_concat(words: list[str]) -> None:
    assert word_break("".join(words), words) is True
