import pytest

from sparql_snap.query import inspect_query, load_query, paginate_query


def test_load_query_reads_and_strips_file(tmp_path):
    qfile = tmp_path / "sample.sparql"
    qfile.write_text("  SELECT ?s WHERE { ?s ?p ?o }  \n", encoding="utf-8")

    assert load_query(qfile) == "SELECT ?s WHERE { ?s ?p ?o }"


def test_load_query_rejects_empty_file(tmp_path):
    qfile = tmp_path / "empty.sparql"
    qfile.write_text("   \n\t  ", encoding="utf-8")

    with pytest.raises(ValueError, match="empty"):
        load_query(qfile)


def test_inspect_query_detects_top_level_modifiers():
    q = "SELECT ?s WHERE { ?s a <http://example.org/ns#Thing> } order by ?s limit 10"
    info = inspect_query(q)

    assert info.has_order_by is True
    assert info.has_limit_or_offset is True


def test_inspect_query_ignores_comments_strings_and_subqueries():
    q = """
    PREFIX ex: <http://example.org/ns#limit>
    # ORDER BY ?s LIMIT 50
    SELECT ?s WHERE {
        { SELECT ?s WHERE { ?s ex:label "LIMIT 10 ORDER BY ?s" } ORDER BY ?s LIMIT 5 }
    }
    """
    info = inspect_query(q)

    assert info.has_order_by is False
    assert info.has_limit_or_offset is False


def test_paginate_query_appends_limit_and_offset():
    q = "SELECT ?s WHERE { ?s ?p ?o } # trailing comment"
    paginated = paginate_query(q, limit=500, offset=1000)

    assert paginated.endswith("\nLIMIT 500\nOFFSET 1000\n")


def test_paginate_query_validates_bounds():
    with pytest.raises(ValueError, match="limit"):
        paginate_query("SELECT ?s WHERE { ?s ?p ?o }", limit=0, offset=0)

    with pytest.raises(ValueError, match="offset"):
        paginate_query("SELECT ?s WHERE { ?s ?p ?o }", limit=10, offset=-1)
