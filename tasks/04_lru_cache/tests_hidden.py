from hypothesis import given, settings
from hypothesis import strategies as st
from solution import LRUCache


def test_update_existing():
    cache = LRUCache(2)
    cache.put(1, 10)
    cache.put(2, 20)
    cache.put(1, 100)
    cache.put(3, 30)
    assert cache.get(1) == 100
    assert cache.get(2) == -1
    assert cache.get(3) == 30



@settings(max_examples=20, deadline=None)
@given(st.lists(st.tuples(st.integers(1, 5), st.integers(0, 100)), min_size=1, max_size=15))
def test_prop_lru_most_recent_retained(ops: list[tuple[int, int]]) -> None:
    cache = LRUCache(2)
    for k, v in ops:
        cache.put(k, v)
    last_k, last_v = ops[-1]
    assert cache.get(last_k) == last_v
