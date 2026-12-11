import pytest
from calc import add, sub


def test_add():
    assert add(1, 2) == 3


def test_sub():
    assert sub(2, 1) == 2, "on purpose"


@pytest.mark.skip(reason="on purpose")
def test_later():
    assert add(0, 0) == 0
