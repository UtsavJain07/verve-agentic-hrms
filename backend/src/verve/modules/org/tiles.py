"""Avatar tile colours: each person's tile takes their department's hue.

Departments have a hue from 0 to 7, the eight glazed colours of the web app's palette. A person's
tile is one of three shades of that hue (light, base, deep), picked from their employee code, so
neighbours in a department mosaic differ slightly while the department still reads as one colour.
"""

import hashlib
from typing import Final

# (light, base, deep) for each department hue: clay, saffron, jade, iris, rose, moss, sand, slate.
PALETTE: Final[tuple[tuple[str, str, str], ...]] = (
    ("#e79782", "#e07a5f", "#af5f4a"),
    ("#f5c46b", "#f2b441", "#bd8c33"),
    ("#5dcda8", "#2fbf8f", "#259570"),
    ("#b198ef", "#9b7bea", "#7960b7"),
    ("#ed91b0", "#e8729a", "#b55978"),
    ("#b7c87f", "#a3b95b", "#7f9047"),
    ("#e1c4a4", "#d9b48a", "#a98c6c"),
    ("#a5b1c1", "#8c9bb0", "#6d7989"),
)
HUE_COUNT: Final = len(PALETTE)


def tile_color(hue: int, code: str) -> str:
    """Return the tile colour of the person with employee `code` in a department of `hue`.

    Args:
        hue: The department's hue, 0 to 7.
        code: The employee code, such as `EMP-1042`.

    Returns:
        A colour such as `#e07a5f`; the same inputs always give the same colour.

    Raises:
        ValueError: If `hue` is outside 0 to 7.
    """
    if not 0 <= hue < HUE_COUNT:
        raise ValueError(f"hue must be between 0 and {HUE_COUNT - 1}")
    shades = PALETTE[hue]
    # A digest, not hash(): Python salts str hashes per process, and colours must be stable.
    shade = hashlib.sha256(code.encode()).digest()[0] % len(shades)
    return shades[shade]
