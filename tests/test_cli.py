import json

from click.testing import CliRunner

from sparql_snap import cli
from sparql_snap.client import PageResult, SparqlClientError


def test_cli_help():
    runner = CliRunner()
    result = runner.invoke(cli.main, ["--help"])

    assert result.exit_code == 0
    assert "--endpoint" in result.output
    assert "--page-size" in result.output


def test_cli_streams_pages_and_warns_without_order_by(tmp_path, monkeypatch):
    qfile = tmp_path / "q.sparql"
    qfile.write_text("SELECT ?s WHERE { ?s ?p ?o }", encoding="utf-8")
    out = tmp_path / "out.jsonl"

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def iter_pages(self, query, *, page_size=5000, paginate=True):
            assert paginate is True
            yield PageResult(
                variables=["s"],
                bindings=[{"s": {"type": "uri", "value": "http://ex.org/1"}}],
                warnings=["Endpoint returned partial results due to a query timeout."],
            )

    monkeypatch.setattr(cli, "SparqlClient", FakeClient)

    runner = CliRunner()
    result = runner.invoke(cli.main, [str(qfile), "-o", str(out), "--page-size", "10"])

    assert result.exit_code == 0
    assert "no ORDER BY" in result.output
    assert "partial results" in result.output
    assert [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()] == [
        {"s": "http://ex.org/1"}
    ]


def test_cli_disables_pagination_when_query_has_limit(tmp_path, monkeypatch):
    qfile = tmp_path / "limited.sparql"
    qfile.write_text("SELECT ?s WHERE { ?s ?p ?o } LIMIT 5", encoding="utf-8")
    out = tmp_path / "out.csv"
    seen = {}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def iter_pages(self, query, *, page_size=5000, paginate=True):
            seen["paginate"] = paginate
            yield PageResult(variables=["s"], bindings=[])

    monkeypatch.setattr(cli, "SparqlClient", FakeClient)

    runner = CliRunner()
    result = runner.invoke(cli.main, [str(qfile), "-o", str(out), "-f", "csv"])

    assert result.exit_code == 0
    assert seen["paginate"] is False
    assert "already has LIMIT/OFFSET" in result.output


def test_cli_exits_cleanly_on_client_error(tmp_path, monkeypatch):
    qfile = tmp_path / "q.sparql"
    qfile.write_text("SELECT ?s WHERE { ?s ?p ?o } ORDER BY ?s", encoding="utf-8")
    out = tmp_path / "failed.jsonl"

    class FailingClient:
        def __init__(self, *args, **kwargs):
            pass

        def iter_pages(self, query, *, page_size=5000, paginate=True):
            raise SparqlClientError("HTTP 503 after 4 attempt(s)")

    monkeypatch.setattr(cli, "SparqlClient", FailingClient)

    runner = CliRunner()
    result = runner.invoke(cli.main, [str(qfile), "-o", str(out)])

    assert result.exit_code != 0
    assert "HTTP 503" in result.output
    assert not out.exists()
    assert not out.with_name("failed.jsonl.part").exists()
