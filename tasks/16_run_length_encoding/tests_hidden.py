from hypothesis import given, settings
from hypothesis import strategies as st
from solution import decode, encode


def test_multidigit_and_empty():
    raw = "x" * 12 + "y"
    assert encode(raw) == "12x1y"
    assert decode(encode(raw)) == raw
    assert encode("") == ""
    assert decode("") == ""



@settings(max_examples=20, deadline=None)
@given(st.text(alphabet="abcde", min_size=0, max_size=30))
def test_prop_rle_roundtrip(s: str) -> None:
    assert decode(encode(s)) == s
