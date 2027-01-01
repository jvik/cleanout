import pytest

from cleanout import text


@pytest.mark.parametrize(
    ("value", "written"),
    [
        (0, "0.00"),
        (0.5999, "0.59"),
        (0.999, "0.99"),
        (1, "1.00"),
        (1.15, "1.15"),  # 1.15 * 100 is 114.99999999999999
        (9.999, "9.99"),
        (10.06, "10.0"),
        (99.99, "99.9"),
        (100.9, "100"),
    ],
)
def test_ratios_are_cut_off_as_on_the_page(value: float, written: str) -> None:
    assert text.ratio(value) == written
