import json

import pytest

from sparql_snap.writer import ResultWriter


def test_writer_outputs_jsonl_with_missing_vars_and_utf8(tmp_path):
    out = tmp_path / "results.jsonl"
    page1 = [
        {"s": {"type": "uri", "value": "http://ex.org/1"}, "label": {"value": "München"}},
        {"s": {"type": "uri", "value": "http://ex.org/2"}},
    ]

    with ResultWriter(out, fmt="jsonl") as writer:
        writer.write_page(["s", "label"], page1)

    lines = out.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in lines] == [
        {"s": "http://ex.org/1", "label": "München"},
        {"s": "http://ex.org/2", "label": None},
    ]
    assert not out.with_name("results.jsonl.part").exists()


def test_writer_outputs_csv_with_single_header_across_pages(tmp_path):
    out = tmp_path / "results.csv"

    with ResultWriter(out, fmt="csv") as writer:
        writer.write_page(["s", "label"], [{"s": {"value": "http://ex.org/1"}}])
        writer.write_page(
            ["s", "label"],
            [{"s": {"value": "http://ex.org/2"}, "label": {"value": "Hello, world"}}],
        )
        assert writer.rows_written == 2

    lines = out.read_text(encoding="utf-8").splitlines()
    assert lines == [
        "s,label",
        "http://ex.org/1,",
        'http://ex.org/2,"Hello, world"',
    ]


def test_writer_outputs_tsv(tmp_path):
    out = tmp_path / "results.tsv"

    with ResultWriter(out, fmt="tsv") as writer:
        writer.write_page(
            ["s", "label"],
            [{"s": {"value": "http://ex.org/1"}, "label": {"value": "Test"}}],
        )

    assert out.read_text(encoding="utf-8").splitlines() == [
        "s\tlabel",
        "http://ex.org/1\tTest",
    ]


def test_writer_cleans_up_part_file_on_error(tmp_path):
    out = tmp_path / "broken.jsonl"

    with pytest.raises(RuntimeError, match="boom"):
        with ResultWriter(out, fmt="jsonl") as writer:
            writer.write_page(["s"], [{"s": {"value": "http://ex.org/1"}}])
            raise RuntimeError("boom")

    assert not out.exists()
    assert not out.with_name("broken.jsonl.part").exists()


def test_writer_rejects_unknown_format(tmp_path):
    with pytest.raises(ValueError, match="Unsupported format"):
        ResultWriter(tmp_path / "out.xml", fmt="xml")
