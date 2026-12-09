from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_TOKEN_RE = re.compile(
    r"""
    <[^<>"{}|^`\\\x00-\x20]*>      # IRI
    | \"\"\"(?:\\.|[^\\])*?\"\"\"  # triple double-quoted string
    | '''(?:\\.|[^\\])*?'''        # triple single-quoted string
    | "(?:\\.|[^"\\\r\n])*"        # double-quoted string
    | '(?:\\.|[^'\\\r\n])*'        # single-quoted string
    | \#[^\r\n]*                   # comment
    """,
    re.VERBOSE | re.DOTALL,
)

_PROLOGUE_RE = re.compile(
    r"""
    ^\s*(?:
        BASE\b\s*
        | PREFIX\s+[A-Za-z0-9_.-]*:\s*
    )*
    """,
    re.IGNORECASE | re.VERBOSE,
)

_QUERY_FORM_RE = re.compile(r"^\s*(SELECT|CONSTRUCT|DESCRIBE|ASK)\b", re.IGNORECASE)
_LIMIT_OFFSET_RE = re.compile(r"(?<![?$\w:])\b(?:LIMIT|OFFSET)\b", re.IGNORECASE)
_ORDER_BY_RE = re.compile(r"(?<![?$\w:])\bORDER\s+BY\b", re.IGNORECASE)
_VALUES_RE = re.compile(r"(?<![?$\w:])\bVALUES\b", re.IGNORECASE)


@dataclass(frozen=True)
class QueryInfo:
    query_form: str
    has_limit_or_offset: bool
    has_order_by: bool
    has_trailing_values: bool


def load_query(path: Path) -> str:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"Query file is empty: {path}")
    return text


def _mask_lexical(query: str) -> str:
    return _TOKEN_RE.sub(" ", query)


def _extract_top_level_clauses(masked_query: str) -> str:
    out: list[str] = []
    depth = 0
    for ch in masked_query:
        if ch == "{":
            depth += 1
            out.append(" ")
        elif ch == "}":
            depth = max(0, depth - 1)
            out.append(" ")
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def inspect_query(query: str) -> QueryInfo:
    masked = _mask_lexical(query)
    top_level = _extract_top_level_clauses(masked)

    after_prologue = _PROLOGUE_RE.sub("", top_level, count=1)
    form_match = _QUERY_FORM_RE.match(after_prologue)
    query_form = form_match.group(1).upper() if form_match else "UNKNOWN"
    if query_form != "SELECT":
        raise ValueError(
            f"Only SELECT queries are supported (found {query_form})."
        )

    return QueryInfo(
        query_form=query_form,
        has_limit_or_offset=bool(_LIMIT_OFFSET_RE.search(top_level)),
        has_order_by=bool(_ORDER_BY_RE.search(top_level)),
        has_trailing_values=bool(_VALUES_RE.search(top_level)),
    )


def paginate_query(query: str, limit: int, offset: int) -> str:
    if limit <= 0:
        raise ValueError("limit must be positive")
    if offset < 0:
        raise ValueError("offset must be non-negative")
    return f"{query.rstrip()}\nLIMIT {limit}\nOFFSET {offset}\n"
