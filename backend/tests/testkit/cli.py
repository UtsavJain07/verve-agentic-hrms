"""Reading what a command printed, in tests.

Typer prints its messages through Rich, which colours them whenever the environment asks for
colour: when GITHUB_ACTIONS, FORCE_COLOR or PY_COLORS is set, as on GitHub's runners. A colour
code can fall in the middle of a word, so "--size" may never appear in one piece. Tests therefore
compare what a command printed through `plain`, which removes every colour and style first.
"""

import click


def plain(text: str) -> str:
    """`text` as a terminal without colours would show it."""
    return click.unstyle(text)
