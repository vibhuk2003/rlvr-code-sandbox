from collections import deque


class SlidingWindowRateLimiter:
    def __init__(self, max_requests: int, window_sec: float) -> None:
        self.max_requests = max_requests
        self.window_sec = window_sec
        self._events: deque[float] = deque()

    def allow(self, timestamp_sec: float) -> bool:
        cutoff = timestamp_sec - self.window_sec
        while self._events and self._events[0] <= cutoff:
            self._events.popleft()
        if len(self._events) >= self.max_requests:
            return False
        self._events.append(timestamp_sec)
        return True
