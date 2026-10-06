class SlidingWindowRateLimiter:
    def __init__(self, max_requests: int, window_sec: float) -> None:
        raise NotImplementedError

    def allow(self, timestamp_sec: float) -> bool:
        raise NotImplementedError
