from hypothesis import given, settings
from hypothesis import strategies as st
from solution import Trie


def test_empty_and_disjoint():
    t = Trie()
    assert t.search("") is False
    assert t.starts_with("") is True
    t.insert("banana")
    assert t.starts_with("ban") is True
    assert t.starts_with("bat") is False



@settings(max_examples=20, deadline=None)
@given(st.lists(st.text(alphabet="abc", min_size=1, max_size=6), min_size=1, max_size=10))
def test_prop_trie_inserted_words_found(words: list[str]) -> None:
    t = Trie()
    for w in words:
        t.insert(w)
    for w in words:
        assert t.search(w) is True
        assert t.starts_with(w[:1]) is True
