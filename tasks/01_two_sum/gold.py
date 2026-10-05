def two_sum(nums: list[int], target: int) -> list[int]:
    seen: dict[int, int] = {}
    for i, val in enumerate(nums):
        comp = target - val
        if comp in seen:
            return [seen[comp], i]
        seen[val] = i
    return []
