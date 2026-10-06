from hypothesis import given, settings
from hypothesis import strategies as st
from solution import sort_semver


def test_major_and_empty():
    assert sort_semver([]) == []
    assert sort_semver(["2.0.0", "10.0.0", "1.99.99"]) == ["1.99.99", "2.0.0", "10.0.0"]



@settings(max_examples=20, deadline=None)
@given(
    st.lists(
        st.tuples(st.integers(0, 20), st.integers(0, 20), st.integers(0, 20)).map(
            lambda t: f"{t[0]}.{t[1]}.{t[2]}"
        ),
        max_size=10,
    )
)
def test_prop_semver_sort_monotonic(versions: list[str]) -> None:
    res = sort_semver(versions)
    parsed = [tuple(int(x) for x in v.split(".")) for v in res]
    assert parsed == sorted(parsed)
