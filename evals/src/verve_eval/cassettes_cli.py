"""`verve-eval cassettes`: housekeeping of the recorded model calls."""

from pathlib import Path
from typing import Annotated, Final

import typer

from verve.ai.llm.cassettes import CassetteConflict, CassetteFormatError, tidy

# The package is installed from its source tree, so the recordings sit next to src/.
DEFAULT_ROOT: Final = Path(__file__).resolve().parents[2] / "cassettes"

app = typer.Typer(
    name="cassettes",
    help="Housekeeping of the recorded model calls.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,
)


@app.command("tidy")
def tidy_command(
    suite: Annotated[str, typer.Option(help="The suite to tidy, such as rag-dev or corpus.")],
    root: Annotated[
        Path, typer.Option(help="The folder of the suites.", file_okay=False)
    ] = DEFAULT_ROOT,
) -> None:
    """Merge a suite's spooled recordings into its sorted files, then delete the spools."""
    try:
        result = tidy(root, suite)
    except (CassetteConflict, CassetteFormatError, ValueError) as exc:
        typer.echo(f"Cannot tidy {suite}: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    typer.echo(
        f"Tidied {result.suite}: {result.vectors} vectors, {result.scores} scores, "
        f"{result.spools} spool files merged."
    )
