"""SPARQL query loading, inspection, and pagination helpers."""

import re
from dataclasses import dataclass
from pathlib import Path

# Matches triple-quoted strings, single/double-quoted strings, IRIs (<...>), or # comments.
_NON_CODE_RE = re.compile(
    r'"""(?:\\.|[^\\])*?"""'
    r"|'''(?:\\.|[^\\])*?'''"
    r'|"(?:\\.|[^"\\\n])*"'
    r"|'(?:\\.|[^'\\\n])*'"
    r"|<[^<>\"{}\s]*>"
    r"|#[^\n]*",
    re.DOTALL,
)

_ORDER_BY_RE = re.compile(r"\bORDER\s+BY\b", re.IGNORECASE)
_LIMIT_OFFSET_RE = re.compile(r"\b(?:LIMIT|OFFSET)\b", re.IGNORECASE)


@dataclass(frozen=True)
class QueryInfo:
    """Metadata extracted from a SPARQL query for safe pagination."""

    text: str
    has_order_by: bool
    has_limit_or_offset: bool


def _extract_top_level_clauses(query: str) -> str:
    """Return query text outside comments, strings, IRIs, and curly-brace blocks."""
    masked = _NON_CODE_RE.sub(" ", query)
    top_level: list[str] = []
    depth = 0
    for ch in masked:
        if ch == "{":
            depth += 1
            top_level.append(" ")
        elif ch == "}":
            depth = max(0, depth - 1)
            top_level.append(" ")
        elif depth == 0:
            top_level.append(ch)
    return "".join(top_level)


def load_query(path: Path) -> str:
    """Read a SPARQL query from disk and ensure it is non-empty."""
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"Query file is empty: {path}")
    return text


def inspect_query(query: str) -> QueryInfo:
    """Inspect top-level SPARQL modifiers to guide pagination behavior."""
    top_level = _extract_top_level_clauses(query)
    return QueryInfo(
        text=query,
        has_order_by=bool(_ORDER_BY_RE.search(top_level)),
        has_limit_or_offset=bool(_LIMIT_OFFSET_RE.search(top_level)),
    )


def paginate_query(query: str, limit: int, offset: int) -> str:
    """Append LIMIT and OFFSET clauses to a SPARQL query."""
    if limit < 1:
        raise ValueError(f"limit must be >= 1, got {limit}")
    if offset < 0:
        raise ValueError(f"offset must be >= 0, got {offset}")
    return f"{query.rstrip()}\nLIMIT {limit}\nOFFSET {offset}\n"
