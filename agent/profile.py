"""Column profiling for CSV/Excel files.

`profile_file(path)` returns a plain dict (JSON-serialisable) so it can be handed to
an LLM, printed, or returned from an MCP tool unchanged.
"""

from __future__ import annotations

import csv
import hashlib
from pathlib import Path
from typing import Any

import pandas as pd

from agent.parsing import (
    detect_date_format,
    detect_number_format,
    is_boolean,
    parse_date,
    parse_number,
)

N_SAMPLES = 5
ENCODINGS = ("utf-8-sig", "cp1254", "latin-1")


def read_table(path: str | Path, nrows: int | None = None) -> pd.DataFrame:
    """Read CSV/TSV/Excel with every cell as text, sniffing delimiter and encoding."""
    path = Path(path)
    if path.suffix.lower() in {".xlsx", ".xlsm", ".xls"}:
        return pd.read_excel(path, dtype=str, nrows=nrows)
    last_err: Exception | None = None
    for enc in ENCODINGS:
        try:
            with open(path, encoding=enc, newline="") as fh:
                head = fh.read(64_000)
            try:
                sep = csv.Sniffer().sniff(head, delimiters=",;\t|").delimiter
            except csv.Error:
                sep = ","
            return pd.read_csv(
                path, sep=sep, dtype=str, encoding=enc, nrows=nrows, keep_default_na=False
            ).replace({"": None})
        except UnicodeDecodeError as e:
            last_err = e
    raise ValueError(f"could not decode {path}: {last_err}")


def header_signature(columns: list[str]) -> str:
    """Stable id for a file layout: same headers in the same order -> same signature."""
    return hashlib.sha1("\x1f".join(map(str, columns)).encode()).hexdigest()[:12]


def _jsonable(v: Any) -> Any:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, pd.Timestamp):
        return v.date().isoformat()
    if hasattr(v, "item"):
        return v.item()
    return v


def profile_column(name: str, raw: pd.Series) -> dict[str, Any]:
    text = raw.astype("string").str.strip()
    text = text.mask(text == "")
    non_null = text.dropna()
    n = len(text)
    col: dict[str, Any] = {
        "name": str(name),
        "inferred_type": "empty",
        "null_rate": round(float(text.isna().mean()) if n else 1.0, 4),
        "n_unique": int(non_null.nunique()),
        "min": None,
        "max": None,
        "samples": non_null.drop_duplicates().head(N_SAMPLES).tolist(),
        "date_format": None,
        "date_format_candidates": [],
        "number_format": None,
        "mean_length": round(float(non_null.str.len().mean()), 1) if len(non_null) else 0.0,
    }
    if non_null.empty:
        return col

    if is_boolean(non_null):
        col["inferred_type"] = "boolean"
        return col

    num_fmt = detect_number_format(non_null)
    if num_fmt and parse_number(non_null, num_fmt).notna().mean() < 0.95:
        num_fmt = None  # e.g. 01.03.2024 is made of digits and dots but is not a number
    # 8-digit integers may be YYYYMMDD dates; check dates first for those.
    looks_compact_date = non_null.str.fullmatch(r"\d{8}").all()
    if num_fmt and not looks_compact_date:
        nums = parse_number(non_null, num_fmt)
        is_int = bool((nums.dropna() % 1 == 0).all())
        col.update(
            inferred_type="integer" if is_int else "number",
            number_format=num_fmt,
            min=_jsonable(nums.min()),
            max=_jsonable(nums.max()),
        )
        return col

    date_fmt, candidates = detect_date_format(non_null)
    if date_fmt:
        dates = parse_date(non_null, date_fmt)
        col.update(
            inferred_type="date",
            date_format=date_fmt,
            date_format_candidates=candidates,
            min=_jsonable(dates.min()),
            max=_jsonable(dates.max()),
        )
        return col

    if num_fmt:  # 8-digit integers that are not valid dates
        nums = parse_number(non_null, num_fmt)
        col.update(
            inferred_type="integer",
            number_format=num_fmt,
            min=_jsonable(nums.min()),
            max=_jsonable(nums.max()),
        )
        return col

    col.update(inferred_type="string", min=non_null.min(), max=non_null.max())
    return col


def profile_dataframe(df: pd.DataFrame, source: str = "<dataframe>") -> dict[str, Any]:
    return {
        "source": source,
        "n_rows": int(len(df)),
        "n_columns": int(df.shape[1]),
        "signature": header_signature(list(df.columns)),
        "columns": [profile_column(c, df[c]) for c in df.columns],
    }


def profile_file(path: str | Path) -> dict[str, Any]:
    df = read_table(path)
    return profile_dataframe(df, source=Path(path).name)
