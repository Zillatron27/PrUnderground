"""condense_number: the short quantities and prices shown in narrow layouts."""

import pytest

from app.template_utils import condense_number


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        (None, "—"),
        (0, "0"),
        (150, "150"),
        (999, "999"),
        (1_000, "1k"),
        (1_500, "1.5k"),
        (250_000, "250k"),
        (999_499, "999.5k"),
        (999_500, "999.5k"),
        (999_999, "1.0m"),
        (1_000_000, "1m"),
        (1_500_000, "1.5m"),
    ],
)
def test_condense_number(value: int | None, shown: str) -> None:
    assert condense_number(value) == shown
