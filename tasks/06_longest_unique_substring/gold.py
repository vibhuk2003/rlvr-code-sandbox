def length_of_longest_substring(s: str) -> int:
    last_idx: dict[str, int] = {}
    left = 0
    best = 0
    for right, ch in enumerate(s):
        if ch in last_idx and last_idx[ch] >= left:
            left = last_idx[ch] + 1
        last_idx[ch] = right
        best = max(best, right - left + 1)
    return best
