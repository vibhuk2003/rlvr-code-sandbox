from solution import SlidingWindowRateLimiter


def test_window():
    rl = SlidingWindowRateLimiter(2, 10.0)
    assert rl.allow(0.0) is True
    assert rl.allow(5.0) is True
    assert rl.allow(9.9) is False
    assert rl.allow(10.0) is True
