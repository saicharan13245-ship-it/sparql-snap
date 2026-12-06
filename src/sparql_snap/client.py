import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import requests

from sparql_snap.query import paginate_query

# 509 = bandwidth limit exceeded on some public endpoints
RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504, 509})
MAX_RETRY_DELAY_SECONDS = 60.0
SPARQL_JSON_MIME = "application/sparql-results+json"


class SparqlClientError(RuntimeError):
    pass


@dataclass(frozen=True)
class PageResult:
    variables: list[str]
    bindings: list[dict[str, Any]]
    warnings: list[str] = field(default_factory=list)


def parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    value = header_value.strip()
    try:
        delay = float(value)
    except ValueError:
        try:
            dt = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        delay = (dt - datetime.now(UTC)).total_seconds()
    return min(max(delay, 0.0), MAX_RETRY_DELAY_SECONDS)


def _check_response_warnings(headers: Any, row_count: int) -> list[str]:
    # some endpoints still return 200 OK even when rows get cut off or time out
    warnings: list[str] = []

    max_rows_raw = headers.get("X-SPARQL-MaxRows")
    if max_rows_raw is not None:
        try:
            max_rows = int(max_rows_raw)
            if row_count >= max_rows:
                warnings.append(
                    f"Endpoint returned {row_count} rows, hitting X-SPARQL-MaxRows={max_rows}. "
                    "Results may be truncated; try lowering --page-size."
                )
        except ValueError:
            pass

    sql_state = headers.get("X-SQL-State", "")
    sql_message = headers.get("X-SQL-Message", "")
    if sql_state.upper() == "S1TAT" or "anytime" in sql_message.lower():
        detail = f" ({sql_message})" if sql_message else ""
        warnings.append(f"Endpoint returned partial results due to a query timeout{detail}.")

    return warnings


class SparqlClient:
    def __init__(
        self,
        endpoint: str,
        *,
        timeout: float = 60.0,
        max_retries: int = 3,
        delay: float = 0.5,
        user_agent: str = "sparql-snap/0.1.0",
        session: requests.Session | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.endpoint = endpoint
        self.timeout = timeout
        self.max_retries = max_retries
        self.delay = delay
        self.user_agent = user_agent
        self.session = session or requests.Session()
        self.sleep_fn = sleep_fn

    def _compute_backoff(self, attempt: int, retry_after: str | None = None) -> float:
        parsed = parse_retry_after(retry_after)
        if parsed is not None:
            return parsed
        return min(float(2**attempt), MAX_RETRY_DELAY_SECONDS)

    def execute_page(self, query: str) -> PageResult:
        headers = {
            "Accept": SPARQL_JSON_MIME,
            "User-Agent": self.user_agent,
        }

        for attempt in range(self.max_retries + 1):
            try:
                response = self.session.post(
                    self.endpoint,
                    data={"query": query},
                    headers=headers,
                    timeout=self.timeout,
                )
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
                if attempt >= self.max_retries:
                    raise SparqlClientError(
                        f"Network error after {attempt + 1} attempt(s): {exc}"
                    ) from exc
                self.sleep_fn(self._compute_backoff(attempt))
                continue

            if response.status_code in RETRYABLE_STATUS_CODES:
                if attempt >= self.max_retries:
                    raise SparqlClientError(
                        f"HTTP {response.status_code} after {attempt + 1} attempt(s) "
                        f"from {self.endpoint}"
                    )
                wait = self._compute_backoff(attempt, response.headers.get("Retry-After"))
                self.sleep_fn(wait)
                continue

            if response.status_code >= 400:
                snippet = response.text.strip()[:200]
                raise SparqlClientError(
                    f"HTTP {response.status_code} from {self.endpoint}: {snippet}"
                )

            try:
                payload = response.json()
            except ValueError as exc:
                raise SparqlClientError(
                    f"Endpoint returned non-JSON response (Content-Type: "
                    f"{response.headers.get('Content-Type', 'unknown')})"
                ) from exc

            variables = payload.get("head", {}).get("vars")
            bindings = payload.get("results", {}).get("bindings")
            if not isinstance(variables, list) or not isinstance(bindings, list):
                raise SparqlClientError(
                    "Unexpected SPARQL JSON payload: missing 'head.vars' or 'results.bindings'."
                )

            warnings = _check_response_warnings(response.headers, len(bindings))
            return PageResult(variables=variables, bindings=bindings, warnings=warnings)

        raise SparqlClientError("Exhausted retry attempts unexpectedly.")

    def iter_pages(
        self,
        query: str,
        *,
        page_size: int = 5000,
        paginate: bool = True,
    ) -> Iterator[PageResult]:
        if not paginate:
            yield self.execute_page(query)
            return

        offset = 0
        page_index = 0
        while True:
            if page_index > 0 and self.delay > 0:
                self.sleep_fn(self.delay)

            paginated = paginate_query(query, limit=page_size, offset=offset)
            page = self.execute_page(paginated)
            yield page

            if len(page.bindings) < page_size:
                break

            offset += len(page.bindings)
            page_index += 1
