from pathlib import Path

import click

from sparql_snap.client import SparqlClient, SparqlClientError
from sparql_snap.query import inspect_query, load_query
from sparql_snap.writer import ResultWriter

DEFAULT_ENDPOINT = "https://dbpedia.org/sparql"


@click.command()
@click.argument("query_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "-o",
    "--output",
    required=True,
    type=click.Path(dir_okay=False, path_type=Path),
    help="Output file path.",
)
@click.option(
    "-e",
    "--endpoint",
    default=DEFAULT_ENDPOINT,
    show_default=True,
    help="SPARQL 1.1 query endpoint URL.",
)
@click.option(
    "-f",
    "--format",
    "output_format",
    type=click.Choice(["jsonl", "csv", "tsv"], case_sensitive=False),
    default="jsonl",
    show_default=True,
    help="Output format.",
)
@click.option(
    "--page-size",
    type=click.IntRange(min=1),
    default=5000,
    show_default=True,
    help="Rows per LIMIT/OFFSET page.",
)
@click.option(
    "--delay",
    type=click.FloatRange(min=0.0),
    default=0.5,
    show_default=True,
    help="Delay in seconds between pages.",
)
@click.option(
    "--max-retries",
    type=click.IntRange(min=0),
    default=3,
    show_default=True,
    help="Max retries on transient errors (0 to disable).",
)
@click.option(
    "--timeout",
    type=click.FloatRange(min=1.0),
    default=60.0,
    show_default=True,
    help="HTTP timeout in seconds.",
)
@click.option(
    "--user-agent",
    default="sparql-snap/0.1.0",
    show_default=True,
    help="User-Agent header sent to the endpoint.",
)
def main(
    query_file: Path,
    output: Path,
    endpoint: str,
    output_format: str,
    page_size: int,
    delay: float,
    max_retries: int,
    timeout: float,
    user_agent: str,
) -> None:
    """Run a SPARQL query with automatic pagination and stream results to disk."""
    try:
        query_text = load_query(query_file)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc

    info = inspect_query(query_text)
    paginate = not info.has_limit_or_offset

    if info.has_limit_or_offset:
        click.echo("Query already has LIMIT/OFFSET; running as a single request.", err=True)
    elif not info.has_order_by:
        click.echo(
            "Warning: query has no ORDER BY; paginated results may duplicate or skip rows.",
            err=True,
        )

    client = SparqlClient(
        endpoint,
        timeout=timeout,
        max_retries=max_retries,
        delay=delay,
        user_agent=user_agent,
    )

    try:
        with ResultWriter(output, fmt=output_format) as writer:
            for page_num, page in enumerate(
                client.iter_pages(info.text, page_size=page_size, paginate=paginate),
                start=1,
            ):
                written = writer.write_page(page.variables, page.bindings)
                for warning in page.warnings:
                    click.echo(f"Warning: {warning}", err=True)
                click.echo(
                    f"Page {page_num}: +{written} rows (total: {writer.rows_written})",
                    err=True,
                )
    except SparqlClientError as exc:
        raise click.ClickException(str(exc)) from exc

    click.echo(f"Done. Wrote {writer.rows_written} rows to {output}")
