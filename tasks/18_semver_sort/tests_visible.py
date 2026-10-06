from solution import sort_semver


def test_numeric_order():
    assert sort_semver(["1.10.0", "1.2.0", "1.2.10", "1.2.2"]) == [
        "1.2.0",
        "1.2.2",
        "1.2.10",
        "1.10.0",
    ]
