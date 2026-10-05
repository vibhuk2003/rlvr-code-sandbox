from solution import group_anagrams


def test_basic():
    res = group_anagrams(["eat", "tea", "tan", "ate", "nat", "bat"])
    assert res == [["bat"], ["nat", "tan"], ["ate", "eat", "tea"]]
