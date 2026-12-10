"""The `verve-eval` command line."""

from pathlib import Path
from typing import Annotated, Final

import typer

from verve.core.clock import load_anchor_date

# The package is installed from its source tree, so the anchor file sits next to src/.
DEFAULT_ANCHOR: Final = Path(__file__).resolve().parents[2] / "anchor.yaml"

app = typer.Typer(
    name="verve-eval",
    help="Evaluation harness for Verve.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,
)


@app.callback()
def main() -> None:
    """Evaluation harness for Verve."""


@app.command()
def info(
    anchor: Annotated[
        Path,
        typer.Option(
            help="The anchor file of the frozen clock.", exists=True, dir_okay=False, readable=True
        ),
    ] = DEFAULT_ANCHOR,
) -> None:
    """Show the frozen clock's anchor date and the registered eval suites."""
    try:
        anchor_date = load_anchor_date(anchor)
    except ValueError as exc:
        typer.echo(f"Invalid anchor file: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    typer.echo(f"Anchor date: {anchor_date.isoformat()}")
    typer.echo("No eval suites are registered yet.")
