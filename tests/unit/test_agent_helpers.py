"""Pure helpers behind the agent tools (no warehouse needed). Metro names are the real Census CBSA titles."""

import pytest

from pricetx.agent.tools import ALL_TEXAS, Toolbox, ToolError, _norm_code

METROS = {
    ALL_TEXAS,
    "Dallas-Fort Worth-Arlington, TX",
    "Houston-Pasadena-The Woodlands, TX",
    "Austin-Round Rock-San Marcos, TX",
}


@pytest.mark.parametrize(
    ("raw", "expected"), [("74177", "74177"), (" 074177 ", "74177"), (74177, "74177"), ("0216", "216")]
)
def test_codes_are_normalized_like_the_warehouse(raw, expected):
    assert _norm_code(raw) == expected


@pytest.mark.parametrize(
    ("wanted", "expected"),
    [
        ("dallas", "Dallas-Fort Worth-Arlington, TX"),
        ("Houston-Pasadena-The Woodlands, TX", "Houston-Pasadena-The Woodlands, TX"),
        ("statewide", ALL_TEXAS),
        ("All Texas", ALL_TEXAS),
    ],
)
def test_metro_names_resolve_from_short_names(wanted, expected):
    assert Toolbox._metro(wanted, METROS) == expected


def test_ambiguous_metro_lists_the_choices():
    with pytest.raises(ToolError, match="ambiguous"):
        Toolbox._metro("TX", METROS)


def test_unknown_metro_lists_what_is_available():
    with pytest.raises(ToolError, match="Austin-Round Rock"):
        Toolbox._metro("El Paso", METROS)
