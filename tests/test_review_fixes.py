from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from typing import Any

import pytest
import requests
from click.testing import CliRunner

from sparql_snap.cli import main
from sparql_snap.client import (
    PageResult,
    SparqlClient,
    SparqlClientError,
    parse_retry_after,
)
from sparql_snap.query import inspect_query
from sparql_snap.writer import ResultWriter


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        text: str = "",
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.text = text

    def json(self) -> dict[str, Any]:
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class FakeSession:
    def __init__(self, actions: list[FakeResponse | Exception]) -> None:
        self.actions = list(actions)
        self.queries: list[str] = []

    def post(
        self,
        url: str,
        data: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> FakeResponse:
        if data and "query" in data:
            self.queries.append(data["query"])
        action = self.actions.pop(0)
        if isinstance(action, Exception):
            raise action
        return action


# --- query.py edge cases ---


def test_inspect_query_ignores_variable_and_prefixed_names() -> None:
    q = """
    PREFIX ex: <http://example.org/ns#>
    SELECT ?limit (COUNT(?x) AS ?offset) ?order WHERE {
      ?x ex:limit ?limit ;
         ex:order ?order .
    }
    """
    info = inspect_query(q)
    assert info.query_form == "SELECT"
    assert info.has_limit_or_offset is False
    assert info.has_order_by is False
    assert info.has_trailing_values is False


def test_inspect_query_ignores_hash_inside_iri() -> None:
    q = """
    SELECT ?s WHERE { ?s <http://example.org/ns#limit> ?o }
    ORDER BY ?s
    LIMIT 10
    """
    info = inspect_query(q)
    assert info.has_limit_or_offset is True
    assert info.has_order_by is True


@pytest.mark.parametrize(
    "query",
    [
        "ASK { ?s ?p ?o }",
        "PREFIX ex: <http://example.org/> CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }",
        "DESCRIBE <http://example.org/item>",
    ],
)
def test_inspect_query_rejects_non_select(query: str) -> None:
    with pytest.raises(ValueError, match="Only SELECT queries are supported"):
        inspect_query(query)


def test_inspect_query_detects_trailing_values_only_at_top_level() -> None:
    inner_values = "SELECT ?s WHERE { VALUES ?s { <http://a> } }"
    assert inspect_query(inner_values).has_trailing_values is False

    trailing_values = "SELECT ?s WHERE { ?s ?p ?o } ORDER BY ?s VALUES ?s { <http://a> }"
    assert inspect_query(trailing_values).has_trailing_values is True


# --- client.py robustness & pagination ---


def test_parse_retry_after_rejects_nan_and_inf_and_parses_http_date() -> None:
    assert parse_retry_after("nan") is None
    assert parse_retry_after("inf") is None
    assert parse_retry_after("-inf") is None

    future = datetime.now(UTC) + timedelta(seconds=30)
    parsed = parse_retry_after(format_datetime(future, usegmt=True))
    assert parsed is not None
    assert 20.0 <= parsed <= 35.0


def test_execute_page_fails_immediately_on_ssl_and_invalid_url() -> None:
    sleeps: list[float] = []
    ssl_session = FakeSession([requests.exceptions.SSLError("bad cert")])
    client = SparqlClient(
        "https://example.org/sparql",
        max_retries=3,
        session=ssl_session,  # type: ignore[arg-type]
        sleep_fn=sleeps.append,
    )
    with pytest.raises(SparqlClientError, match="SSL error"):
        client.execute_page("SELECT ?s WHERE { ?s ?p ?o }")
    assert sleeps == []

    url_session = FakeSession([requests.exceptions.MissingSchema("no scheme")])
    client2 = SparqlClient(
        "example.org/sparql",
        max_retries=3,
        session=url_session,  # type: ignore[arg-type]
        sleep_fn=sleeps.append,
    )
    with pytest.raises(SparqlClientError, match="Request failed"):
        client2.execute_page("SELECT ?s WHERE { ?s ?p ?o }")
    assert sleeps == []


def test_execute_page_retries_429_with_http_date_retry_after() -> None:
    sleeps: list[float] = []
    future = datetime.now(UTC) + timedelta(seconds=5)
    session = FakeSession(
        [
            FakeResponse(
                status_code=429,
                headers={"Retry-After": format_datetime(future, usegmt=True)},
            ),
            FakeResponse(
                status_code=200,
                payload={"head": {"vars": ["s"]}, "results": {"bindings": []}},
            ),
        ]
    )
    client = SparqlClient(
        "https://example.org/sparql",
        max_retries=2,
        session=session,  # type: ignore[arg-type]
        sleep_fn=sleeps.append,
    )
    page = client.execute_page("SELECT ?s WHERE { ?s ?p ?o }")
    assert page.variables == ["s"]
    assert len(sleeps) == 1
    assert 0.0 <= sleeps[0] <= 10.0


def test_iter_pages_continues_when_server_caps_rows_below_page_size() -> None:
    def make_rows(start: int, count: int) -> list[dict[str, Any]]:
        return [{"s": {"type": "uri", "value": f"http://ex/{i}"}} for i in range(start, start + count)]

    session = FakeSession(
        [
            FakeResponse(
                200,
                payload={"head": {"vars": ["s"]}, "results": {"bindings": make_rows(0, 3)}},
                headers={"X-SPARQL-MaxRows": "3"},
            ),
            FakeResponse(
                200,
                payload={"head": {"vars": ["s"]}, "results": {"bindings": make_rows(3, 3)}},
                headers={"X-SPARQL-MaxRows": "3"},
            ),
            FakeResponse(
                200,
                payload={"head": {"vars": ["s"]}, "results": {"bindings": make_rows(6, 1)}},
                headers={"X-SPARQL-MaxRows": "3"},
            ),
        ]
    )
    client = SparqlClient(
        "https://example.org/sparql",
        delay=0.0,
        session=session,  # type: ignore[arg-type]
        sleep_fn=lambda _: None,
    )
    pages = list(client.iter_pages("SELECT ?s WHERE { ?s ?p ?o } ORDER BY ?s", page_size=10))
    assert [len(p.bindings) for p in pages] == [3, 3, 1]
    assert "OFFSET 0" in session.queries[0]
    assert "OFFSET 3" in session.queries[1]
    assert "OFFSET 6" in session.queries[2]


def test_iter_pages_fails_on_s1tat_unless_allow_partial() -> None:
    s1tat_response = FakeResponse(
        200,
        payload={"head": {"vars": ["s"]}, "results": {"bindings": [{"s": {"value": "x"}}]}},
        headers={"X-SQL-State": "S1TAT"},
    )
    client_fail = SparqlClient(
        "https://example.org/sparql",
        delay=0.0,
        session=FakeSession([s1tat_response]),  # type: ignore[arg-type]
        sleep_fn=lambda _: None,
    )
    with pytest.raises(SparqlClientError, match="--allow-partial"):
        list(client_fail.iter_pages("SELECT ?s WHERE { ?s ?p ?o }", page_size=10))

    client_ok = SparqlClient(
        "https://example.org/sparql",
        delay=0.0,
        session=FakeSession([s1tat_response]),  # type: ignore[arg-type]
        sleep_fn=lambda _: None,
    )
    pages = list(
        client_ok.iter_pages(
            "SELECT ?s WHERE { ?s ?p ?o }",
            page_size=10,
            allow_partial=True,
        )
    )
    assert len(pages) == 1
    assert pages[0].timed_out_partial is True


# --- writer.py edge cases ---


def test_writer_csv_empty_result_writes_header(tmp_path: Path) -> None:
    out = tmp_path / "empty.csv"
    with ResultWriter(out, fmt="csv") as writer:
        writer.write_page(["a", "b"], [])
    assert out.read_text(encoding="utf-8").splitlines() == ["a,b"]


def test_writer_tsv_escapes_tabs_newlines_and_quotes(tmp_path: Path) -> None:
    out = tmp_path / "special.tsv"
    with ResultWriter(out, fmt="tsv") as writer:
        writer.write_page(
            ["text"],
            [{"text": {"value": 'a\tb\nc "quoted"'}}],
        )
    content = out.read_text(encoding="utf-8")
    assert "text" in content
    assert '""quoted""' in content


# --- cli.py edge cases ---


def test_cli_rejects_ask_query(tmp_path: Path) -> None:
    qfile = tmp_path / "ask.sparql"
    qfile.write_text("ASK { ?s ?p ?o }", encoding="utf-8")
    out = tmp_path / "out.jsonl"

    result = CliRunner().invoke(main, [str(qfile), "-o", str(out)])
    assert result.exit_code != 0
    assert "Only SELECT queries are supported" in result.output


def test_cli_disables_pagination_on_trailing_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qfile = tmp_path / "values.sparql"
    qfile.write_text(
        "SELECT ?s WHERE { ?s ?p ?o } VALUES ?s { <http://a> }",
        encoding="utf-8",
    )
    out = tmp_path / "out.jsonl"
    seen: dict[str, Any] = {}

    def fake_iter_pages(
        self: SparqlClient,
        query: str,
        *,
        page_size: int = 5000,
        paginate: bool = True,
        allow_partial: bool = False,
    ) -> list[PageResult]:
        seen["paginate"] = paginate
        seen["allow_partial"] = allow_partial
        return [PageResult(variables=["s"], bindings=[])]

    monkeypatch.setattr(SparqlClient, "iter_pages", fake_iter_pages)

    result = CliRunner().invoke(main, [str(qfile), "-o", str(out), "--allow-partial"])
    assert result.exit_code == 0
    assert seen["paginate"] is False
    assert seen["allow_partial"] is True
    assert "top-level VALUES" in result.output
