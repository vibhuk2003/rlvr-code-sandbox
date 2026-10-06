from hypothesis import given, settings
from hypothesis import strategies as st
from solution import SlidingWindowRateLimiter


def test_burst_eviction():
    rl = SlidingWindowRateLimiter(1, 1.0)
    assert rl.allow(1.0) is True
    assert rl.allow(1.5) is False
    assert rl.allow(2.0) is True



@settings(max_examples=20, deadline=None)
@given(st.integers(1, 5))
def test_prop_rate_limiter_allows_up_to_cap(cap: int) -> None:
    rl = SlidingWindowRateLimiter(cap, 10.0)
    results = [rl.allow(float(i) * 0.1) for i in range(cap + 1)]
    assert results == [True] * cap + [False]
