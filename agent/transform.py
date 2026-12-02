"""Apply a reviewed mapping: rename raw columns and parse them into canonical types."""

from __future__ import annotations

from typing import Any

import pandas as pd

from agent.parsing import parse_bool, parse_date, parse_number
from agent.schema import CanonicalSchema, default_schema


def to_canonical(
    raw: pd.DataFrame,
    applied: dict[str, str],
    profile: dict[str, Any],
    schema: CanonicalSchema | None = None,
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Return (canonical dataframe, {field: number of values that failed to parse}).

    Only mapped fields are present. Values that cannot be parsed become null and are
    counted, never silently dropped.
    """
    schema = schema or default_schema()
    cols = {c["name"]: c for c in profile["columns"]}
    out: dict[str, pd.Series] = {}
    failures: dict[str, int] = {}
    for raw_col, field in applied.items():
        spec = schema.fields[field]
        values = raw[raw_col]
        text = values.astype("string").str.strip()
        present = text.notna() & (text != "")
        prof = cols.get(raw_col, {})
        if spec.type == "number":
            parsed = parse_number(text, prof.get("number_format"))
        elif spec.type == "date":
            parsed = parse_date(text, prof.get("date_format"))
        elif spec.type == "boolean":
            parsed = parse_bool(text)
        else:
            parsed = text.mask(~present).astype("string")
        failures[field] = int((present & parsed.isna()).sum())
        out[field] = parsed
    df = pd.DataFrame(out, index=raw.index)
    ordered = [f for f in schema.field_names if f in df.columns]
    return df[ordered].reset_index(drop=True), failures
