from app.utils import coverage_example, get_name


def test_get_name():
    assert get_name() == "World"


def test_coverage_example():
    assert coverage_example() == 42
