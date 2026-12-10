"""Avatar tile colours: a shade of the department's hue, stable for each employee code."""

import re

import pytest

from verve.modules.org.tiles import HUE_COUNT, PALETTE, tile_color

HEX_COLOUR = re.compile(r"#[0-9a-f]{6}")
CODES = [f"EMP-{number}" for number in range(1001, 1201)]


def test_the_palette_has_three_shades_of_eight_hues() -> None:
    assert HUE_COUNT == 8
    assert all(len(shades) == 3 for shades in PALETTE)
    colours = [colour for shades in PALETTE for colour in shades]
    assert all(HEX_COLOUR.fullmatch(colour) for colour in colours)
    assert len(set(colours)) == len(colours)


@pytest.mark.parametrize("hue", range(HUE_COUNT))
def test_every_tile_is_a_shade_of_the_department_hue(hue: int) -> None:
    colours = {tile_color(hue, code) for code in CODES}

    # Two hundred codes are enough to see every shade of the hue.
    assert colours == set(PALETTE[hue])


@pytest.mark.parametrize(
    ("hue", "code", "colour"),
    [
        (0, "EMP-1001", "#af5f4a"),
        (3, "EMP-1028", "#9b7bea"),
        (7, "EMP-1042", "#6d7989"),
        (5, "EMP-1999", "#a3b95b"),
    ],
)
def test_colours_never_change_between_releases(hue: int, code: str, colour: str) -> None:
    # Stored tiles are only recoloured when a department changes, so the mapping must not drift.
    assert tile_color(hue, code) == colour


def test_the_same_code_always_gets_the_same_colour() -> None:
    assert [tile_color(4, code) for code in CODES] == [tile_color(4, code) for code in CODES]


@pytest.mark.parametrize("hue", [-1, HUE_COUNT, 100])
def test_hues_outside_the_palette_are_refused(hue: int) -> None:
    with pytest.raises(ValueError, match="hue must be between 0 and 7"):
        tile_color(hue, "EMP-1001")
