import pytest
import requests

from sparql_snap.client import SparqlClient, SparqlClientError, parse_retry_after


class FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class FakeSession:
    def __init__(self, outcomes):
        # outcomes can be FakeResponse objects or exceptions to raise
        self.outcomes = list(outcomes)
        self.calls = []

    def post(self, url, data=None, headers=None, timeout=None):
        self.calls.append({"url": url, "query": data["query"], "headers": headers})
        item = self.outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _ok_payload(rows, vars_list=None):
    return {
        "head": {"vars": vars_list or ["s"]},
        "results": {"bindings": [{"s": {"type": "uri", "value": r}} for r in rows]},
    }


def test_parse_retry_after_handles_numbers_and_invalid_values():
    assert parse_retry_after("5") == 5.0
    assert parse_retry_after("999") == 60.0
    assert parse_retry_after("not-a-date") is None
    assert parse_retry_after(None) is None


def test_execute_page_retries_on_503_and_respects_retry_after():
    sleeps = []
    session = FakeSession(
        [
            FakeResponse(status_code=503),
            FakeResponse(status_code=429, headers={"Retry-After": "3"}),
            FakeResponse(status_code=200, payload=_ok_payload(["http://ex.org/1"])),
        ]
    )
    client = SparqlClient(
        "https://example.org/sparql",
        max_retries=3,
        session=session,
        sleep_fn=sleeps.append,
    )

    page = client.execute_page("SELECT ?s WHERE { ?s ?p ?o }")

    assert len(page.bindings) == 1
    assert sleeps == [1.0, 3.0]


def test_execute_page_fails_immediately_on_400():
    sleeps = []
    session = FakeSession([FakeResponse(status_code=400, text="Bad SPARQL syntax")])
    client = SparqlClient(
        "https://example.org/sparql",
        max_retries=3,
        session=session,
        sleep_fn=sleeps.append,
    )

    with pytest.raises(SparqlClientError, match="HTTP 400"):
        client.execute_page("BAD QUERY")

    assert sleeps == []


def test_execute_page_raises_after_exhausting_timeout_retries():
    sleeps = []
    session = FakeSession(
        [
            requests.exceptions.Timeout("timed out"),
            requests.exceptions.Timeout("timed out"),
        ]
    )
    client = SparqlClient(
        "https://example.org/sparql",
        max_retries=1,
        session=session,
        sleep_fn=sleeps.append,
    )

    with pytest.raises(SparqlClientError, match="Network error"):
        client.execute_page("SELECT ?s WHERE { ?s ?p ?o }")

    assert sleeps == [1.0]


def test_execute_page_surfaces_truncation_and_timeout_warnings():
    session = FakeSession(
        [
            FakeResponse(
                status_code=200,
                payload=_ok_payload(["http://ex.org/1", "http://ex.org/2"]),
                headers={
                    "X-SPARQL-MaxRows": "2",
                    "X-SQL-State": "S1TAT",
                    "X-SQL-Message": "Anytime query timeout",
                },
            )
        ]
    )
    client = SparqlClient("https://example.org/sparql", session=session, sleep_fn=lambda _: None)

    page = client.execute_page("SELECT ?s WHERE { ?s ?p ?o }")

    assert len(page.warnings) == 2
    assert "X-SPARQL-MaxRows=2" in page.warnings[0]
    assert "partial results" in page.warnings[1]


def test_iter_pages_paginates_with_delay_until_short_page():
    sleeps = []
    session = FakeSession(
        [
            FakeResponse(200, _ok_payload(["http://ex.org/1", "http://ex.org/2"])),
            FakeResponse(200, _ok_payload(["http://ex.org/3"])),
        ]
    )
    client = SparqlClient(
        "https://example.org/sparql",
        delay=0.5,
        session=session,
        sleep_fn=sleeps.append,
    )

    pages = list(client.iter_pages("SELECT ?s WHERE { ?s ?p ?o } ORDER BY ?s", page_size=2))

    assert len(pages) == 2
    assert sleeps == [0.5]
    assert "LIMIT 2\nOFFSET 0" in session.calls[0]["query"]
    assert "LIMIT 2\nOFFSET 2" in session.calls[1]["query"]
