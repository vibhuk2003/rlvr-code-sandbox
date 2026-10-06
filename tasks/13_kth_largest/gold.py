import heapq


def find_kth_largest(nums: list[int], k: int) -> int:
    heap = nums[:k]
    heapq.heapify(heap)
    for val in nums[k:]:
        if val > heap[0]:
            heapq.heapreplace(heap, val)
    return heap[0]
