from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import requests

from sparql_snap import __version__

RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504, 509}
DEFAULT_USER_AGENT = f"sparql-snap/{__version__}"


class SparqlClientError(RuntimeError):
    """Raised when a SPARQL request fails permanently."""


@dataclass
class PageResult:
    variables: list[str]
    bindings: list[dict[str, Any]]
    warnings: list[str] = field(default_factory=list)
    max_rows_capped: bool = False
    timed_out_partial: bool = False


def parse_retry_after(header_value: str | None, max_wait: float = 60.0) -> float | None:
    if not header_value:
        return None
    raw = header_value.strip()
    try:
        seconds = float(raw)
        if not math.isfinite(seconds):
            return None
        return min(max_wait, max(0.0, seconds))
    except ValueError:
        pass

    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        delta = (dt - datetime.now(UTC)).total_seconds()
        return min(max_wait, max(0.0, delta))
    except (TypeError, ValueError):
        return None


class SparqlClient:
    def __init__(
        self,
        endpoint: str,
        *,
        timeout: float = 60.0,
        max_retries: int = 3,
        backoff_base: float = 1.0,
        delay: float = 0.5,
        user_agent: str = DEFAULT_USER_AGENT,
        session: requests.Session | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.endpoint = endpoint
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.delay = delay
        self.user_agent = user_agent
        self.session = session or requests.Session()
        self.sleep_fn = sleep_fn

    def execute_page(self, query: str) -> PageResult:
        headers = {
            "Accept": "application/sparql-results+json",
            "User-Agent": self.user_agent,
        }
        attempts = self.max_retries + 1

        for attempt in range(1, attempts + 1):
            try:
                response = self.session.post(
                    self.endpoint,
                    data={"query": query},
                    headers=headers,
                    timeout=self.timeout,
                )
            except requests.exceptions.SSLError as exc:
                raise SparqlClientError(f"SSL error: {exc}") from exc
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
                if attempt >= attempts:
                    raise SparqlClientError(
                        f"Network error after {attempt} attempt(s): {exc}"
                    ) from exc
                self.sleep_fn(self.backoff_base * (2 ** (attempt - 1)))
                continue
            except requests.exceptions.RequestException as exc:
                raise SparqlClientError(f"Request failed: {exc}") from exc

            if response.status_code in RETRYABLE_STATUS_CODES:
                if attempt >= attempts:
                    raise SparqlClientError(
                        f"HTTP {response.status_code} after {attempt} attempt(s)"
                    )
                retry_after = parse_retry_after(response.headers.get("Retry-After"))
                wait = (
                    retry_after
                    if retry_after is not None
                    else self.backoff_base * (2 ** (attempt - 1))
                )
                self.sleep_fn(wait)
                continue

            if response.status_code >= 400:
                snippet = response.text[:200].strip()
                raise SparqlClientError(
                    f"HTTP {response.status_code}: {snippet or 'request failed'}"
                )

            try:
                payload = response.json()
            except ValueError as exc:
                raise SparqlClientError(
                    "Endpoint returned non-JSON response."
                ) from exc

            head = payload.get("head")
            results = payload.get("results")
            if not isinstance(head, dict) or not isinstance(results, dict):
                raise SparqlClientError(
                    "Unexpected SPARQL JSON response: missing head or results."
                )

            variables = head.get("vars")
            bindings = results.get("bindings")
            if not isinstance(variables, list) or not isinstance(bindings, list):
                raise SparqlClientError(
                    "Unexpected SPARQL JSON response: missing head.vars or results.bindings."
                )

            warnings: list[str] = []
            max_rows_capped = False
            timed_out_partial = False

            max_rows_header = response.headers.get("X-SPARQL-MaxRows")
            if max_rows_header:
                try:
                    max_rows = int(max_rows_header)
                    if len(bindings) >= max_rows:
                        max_rows_capped = True
                        warnings.append(
                            f"Endpoint capped page at X-SPARQL-MaxRows={max_rows}."
                        )
                except ValueError:
                    pass

            sql_state = response.headers.get("X-SQL-State", "")
            sql_message = response.headers.get("X-SQL-Message", "")
            if "S1TAT" in sql_state or "S1TAT" in sql_message:
                timed_out_partial = True
                warnings.append(
                    "Endpoint returned partial results due to a query timeout (S1TAT)."
                )

            return PageResult(
                variables=variables,
                bindings=bindings,
                warnings=warnings,
                max_rows_capped=max_rows_capped,
                timed_out_partial=timed_out_partial,
            )

        raise SparqlClientError("Exhausted retries without a response.")

    def iter_pages(
        self,
        query: str,
        *,
        page_size: int = 5000,
        paginate: bool = True,
        allow_partial: bool = False,
    ) -> Iterator[PageResult]:
        from sparql_snap.query import paginate_query

        if not paginate:
            page = self.execute_page(query)
            if page.timed_out_partial and not allow_partial:
                raise SparqlClientError(
                    "Endpoint returned partial results due to a query timeout "
                    "(pass --allow-partial to accept truncated output)."
                )
            yield page
            return

        offset = 0
        page_num = 0
        while True:
            if page_num > 0 and self.delay > 0:
                self.sleep_fn(self.delay)

            paginated = paginate_query(query, limit=page_size, offset=offset)
            page = self.execute_page(paginated)
            if page.timed_out_partial and not allow_partial:
                raise SparqlClientError(
                    "Endpoint returned partial results due to a query timeout "
                    "(pass --allow-partial to accept truncated output)."
                )

            yield page
            page_num += 1

            count = len(page.bindings)
            if count == 0:
                break
            if count < page_size and not page.max_rows_capped:
                break
            offset += count
