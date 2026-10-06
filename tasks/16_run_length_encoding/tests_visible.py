from solution import decode, encode


def test_roundtrip():
    assert encode("aaabbc") == "3a2b1c"
    assert decode("3a2b1c") == "aaabbc"
