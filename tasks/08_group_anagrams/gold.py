from collections import defaultdict


def group_anagrams(strs: list[str]) -> list[list[str]]:
    buckets: dict[str, list[str]] = defaultdict(list)
    for word in strs:
        buckets["".join(sorted(word))].append(word)
    groups = [sorted(group) for group in buckets.values()]
    return sorted(groups, key=lambda g: (len(g), g[0]))
