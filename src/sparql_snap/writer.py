from __future__ import annotations

import csv
import json
import os
from pathlib import Path
from typing import Any

SUPPORTED_FORMATS = frozenset({"jsonl", "csv", "tsv"})


class ResultWriter:
    def __init__(self, output_path: Path, fmt: str = "jsonl") -> None:
        fmt = fmt.lower()
        if fmt not in SUPPORTED_FORMATS:
            raise ValueError(f"Unsupported format: {fmt}")
        self.output_path = output_path
        self.fmt = fmt
        # write to a .part file in the same folder so os.replace is atomic
        self._part_path = output_path.with_name(f"{output_path.name}.part")
        self._file: Any = None
        self._csv_writer: Any = None
        self._header_written = False
        self.rows_written = 0

    def __enter__(self) -> ResultWriter:
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        newline = "" if self.fmt in {"csv", "tsv"} else "\n"
        self._file = self._part_path.open("w", encoding="utf-8", newline=newline)
        if self.fmt == "csv":
            self._csv_writer = csv.writer(self._file)
        elif self.fmt == "tsv":
            self._csv_writer = csv.writer(self._file, delimiter="\t")
        return self

    def write_page(self, variables: list[str], bindings: list[dict[str, Any]]) -> int:
        if self._file is None:
            raise RuntimeError("Writer must be used inside a 'with' block")

        if self._csv_writer is not None and not self._header_written:
            self._csv_writer.writerow(variables)
            self._header_written = True

        count = 0
        for row in bindings:
            if self.fmt == "jsonl":
                record = {var: row[var].get("value") if var in row else None for var in variables}
                self._file.write(json.dumps(record, ensure_ascii=False) + "\n")
            else:
                values = [row[var].get("value", "") if var in row else "" for var in variables]
                self._csv_writer.writerow(values)
            count += 1

        self.rows_written += count
        return count

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

        if exc_type is None:
            os.replace(self._part_path, self.output_path)
        else:
            # drop partial file if an error happened mid-run
            self._part_path.unlink(missing_ok=True)
