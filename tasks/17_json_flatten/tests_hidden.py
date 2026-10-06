from hypothesis import given, settings
from hypothesis import strategies as st
from solution import flatten_dict


def test_empty_nested():
    assert flatten_dict({}) == {}
    assert flatten_dict({"a": {}, "b": [1, 2]}) == {"a": {}, "b": [1, 2]}



@settings(max_examples=20, deadline=None)
@given(
    st.dictionaries(
        st.text(alphabet="abc", min_size=1, max_size=3), st.integers(-10, 10), max_size=5
    )
)
def test_prop_flatten_flat_dict_identity(d: dict[str, int]) -> None:
    assert flatten_dict(d) == d
