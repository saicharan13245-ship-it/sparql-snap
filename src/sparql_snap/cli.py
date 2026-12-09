from __future__ import annotations

from pathlib import Path

import click

from sparql_snap import __version__
from sparql_snap.client import DEFAULT_USER_AGENT, SparqlClient, SparqlClientError
from sparql_snap.query import inspect_query, load_query
from sparql_snap.writer import ResultWriter


@click.command()
@click.version_option(version=__version__)
@click.argument("query_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "-e",
    "--endpoint",
    default="https://dbpedia.org/sparql",
    show_default=True,
    help="SPARQL 1.1 endpoint URL.",
)
@click.option(
    "-o",
    "--output",
    required=True,
    type=click.Path(dir_okay=False, path_type=Path),
    help="Output file path.",
)
@click.option(
    "-f",
    "--format",
    "fmt",
    type=click.Choice(["jsonl", "csv", "tsv"], case_sensitive=False),
    default="jsonl",
    show_default=True,
    help="Output format.",
)
@click.option(
    "--page-size",
    default=5000,
    show_default=True,
    type=click.IntRange(min=1),
    help="Rows per page when auto-paginating.",
)
@click.option(
    "--delay",
    default=0.5,
    show_default=True,
    type=click.FloatRange(min=0.0),
    help="Seconds to wait between paginated requests.",
)
@click.option(
    "--timeout",
    default=60.0,
    show_default=True,
    type=click.FloatRange(min=1.0),
    help="HTTP request timeout in seconds.",
)
@click.option(
    "--max-retries",
    default=3,
    show_default=True,
    type=click.IntRange(min=0),
    help="Retries on transient HTTP/network errors.",
)
@click.option(
    "--user-agent",
    default=DEFAULT_USER_AGENT,
    show_default=True,
    help="HTTP User-Agent header.",
)
@click.option(
    "--allow-partial",
    is_flag=True,
    default=False,
    help="Accept partial results when the endpoint returns a timeout (S1TAT) warning.",
)
def main(
    query_file: Path,
    endpoint: str,
    output: Path,
    fmt: str,
    page_size: int,
    delay: float,
    timeout: float,
    max_retries: int,
    user_agent: str,
    allow_partial: bool,
) -> None:
    """Stream paginated SPARQL SELECT results to JSONL, CSV, or TSV."""
    try:
        query = load_query(query_file)
        info = inspect_query(query)
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc

    paginate = True
    if info.has_limit_or_offset:
        paginate = False
        click.echo(
            "Info: Query already has LIMIT/OFFSET; disabling automatic pagination.",
            err=True,
        )
    elif info.has_trailing_values:
        paginate = False
        click.echo(
            "Warning: Query has a top-level VALUES clause; disabling automatic pagination.",
            err=True,
        )
    elif not info.has_order_by:
        click.echo(
            "Warning: Query has no ORDER BY; paginated results may contain duplicates or gaps.",
            err=True,
        )

    client = SparqlClient(
        endpoint,
        timeout=timeout,
        max_retries=max_retries,
        delay=delay,
        user_agent=user_agent,
    )

    total_rows = 0
    try:
        with ResultWriter(output, fmt=fmt.lower()) as writer:
            for idx, page in enumerate(
                client.iter_pages(
                    query,
                    page_size=page_size,
                    paginate=paginate,
                    **({"allow_partial": True} if allow_partial else {}),
                ),
                start=1,
            ):
                for warning in page.warnings:
                    click.echo(f"Warning: {warning}", err=True)
                writer.write_page(page.variables, page.bindings)
                total_rows += len(page.bindings)
                click.echo(
                    f"Page {idx}: +{len(page.bindings)} rows (total: {total_rows})",
                    err=True,
                )
    except (SparqlClientError, OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc

    click.echo(f"Done. Wrote {total_rows} rows to {output}", err=True)
