"""Data-quality rules on the canonical (mapped and parsed) dataset.

Each rule returns zero or one `Finding`. Rules whose inputs are missing (e.g. no
net_amount column) are listed as skipped rather than silently passing.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel

N_EXAMPLES = 5
Severity = Literal["error", "warning"]


class Finding(BaseModel):
    rule: str
    severity: Severity
    message: str
    affected_rows: int
    examples: list[dict[str, Any]]
    question: str  # what to ask the retailer about it


@dataclass
class Context:
    known_stores: set[str] | None = None
    date_min: date | None = None
    date_max: date | None = None
    parse_failures: dict[str, int] = field(default_factory=dict)
    raw: pd.DataFrame | None = None  # original text, for showing examples of parse failures
    applied: dict[str, str] = field(default_factory=dict)


class Report(BaseModel):
    findings: list[Finding]
    skipped: dict[str, str]  # rule -> why it could not run
    n_rows: int


def _examples(df: pd.DataFrame, mask: pd.Series) -> list[dict[str, Any]]:
    sample = df[mask].head(N_EXAMPLES)
    rows = []
    for idx, row in sample.iterrows():
        rec = {"row": int(idx) + 2}  # +2: 1-based and header line, matches the file
        for k, v in row.items():
            if pd.isna(v):
                rec[k] = None
            elif isinstance(v, pd.Timestamp):
                rec[k] = v.date().isoformat()
            else:
                rec[k] = v.item() if hasattr(v, "item") else v
        rows.append(rec)
    return rows


class Skip(Exception):
    pass


def _need(df: pd.DataFrame, *cols: str) -> None:
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise Skip(f"needs {', '.join(missing)}")


def _bounds(ctx: Context) -> tuple[pd.Timestamp, pd.Timestamp]:
    return pd.Timestamp(ctx.date_min or date(2000, 1, 1)), pd.Timestamp(
        ctx.date_max or date.today()
    )


# --------------------------------------------------------------------------- rules


def duplicate_key(df: pd.DataFrame, ctx: Context) -> Finding | None:
    _need(df, "sku", "store_id", "date")
    key = ["sku", "store_id", "date"]
    mask = df.duplicated(key, keep=False) & df[key].notna().all(axis=1)
    if not mask.any():
        return None
    exact = int(df.duplicated(keep=False).sum())
    return Finding(
        rule="duplicate_key",
        severity="error" if exact else "warning",
        message=f"{int(mask.sum())} rows share sku+store_id+date with another row; "
        f"{exact} of them are exact duplicates.",
        affected_rows=int(mask.sum()),
        examples=_examples(df, mask),
        question="Is the file at transaction-line level (several lines per product/store/day "
        "are expected and should be summed), or are repeated lines double-counted exports?",
    )


def negative_values(df: pd.DataFrame, ctx: Context) -> Finding | None:
    cols = [c for c in ("qty", "gross_amount", "net_amount", "unit_cost") if c in df.columns]
    if not cols:
        raise Skip("needs qty or an amount column")
    mask = (df[cols] < 0).any(axis=1)
    if not mask.any():
        return None
    explained = 0
    if "return_flag" in df.columns:
        explained = int((mask & df["return_flag"].fillna(False).astype(bool)).sum())
    return Finding(
        rule="negative_values",
        severity="warning",
        message=f"{int(mask.sum())} rows have negative {'/'.join(cols)}; "
        f"{explained} of them are flagged as returns.",
        affected_rows=int(mask.sum()),
        examples=_examples(df, mask),
        question="Do negative quantities/amounts mean returns or cancellations? Should they be "
        "kept as returns, netted against sales, or removed?",
    )


def date_gaps(df: pd.DataFrame, ctx: Context) -> Finding | None:
    _need(df, "date")
    lo, hi = _bounds(ctx)
    d = df["date"].dropna()
    days = d[(d >= lo) & (d <= hi)].dt.normalize().unique()  # out-of-range dates are their own rule
    if len(days) < 2:
        raise Skip("fewer than two distinct dates")
    full = pd.date_range(min(days), max(days), freq="D")
    missing = full.difference(pd.DatetimeIndex(days))
    if len(missing) == 0:
        return None
    # Weekly-ish data (e.g. every Sunday) is a cadence, not gaps.
    if len(days) / len(full) < 0.3:
        raise Skip("dates are not daily; gap check needs daily data")
    shown = ", ".join(d.date().isoformat() for d in missing[:10])
    return Finding(
        rule="date_gaps",
        severity="warning",
        message=f"{len(missing)} calendar days between {full[0].date()} and {full[-1].date()} "
        f"have no rows at all: {shown}{' ...' if len(missing) > 10 else ''}",
        affected_rows=len(missing),
        examples=[{"missing_date": d.date().isoformat()} for d in missing[:N_EXAMPLES]],
        question="Were all stores closed on these days, or is the export missing them?",
    )


def net_exceeds_gross(df: pd.DataFrame, ctx: Context) -> Finding | None:
    _need(df, "gross_amount", "net_amount")
    mask = df["net_amount"].abs() > df["gross_amount"].abs() + 0.005
    if not mask.any():
        return None
    return Finding(
        rule="net_exceeds_gross",
        severity="error",
        message=f"{int(mask.sum())} row(s) have net_amount greater than gross_amount.",
        affected_rows=int(mask.sum()),
        examples=_examples(df, mask),
        question="Which column is before discounts and which is after? Could net include a "
        "surcharge or tax that gross excludes?",
    )


def unknown_store_id(df: pd.DataFrame, ctx: Context) -> Finding | None:
    _need(df, "store_id")
    if not ctx.known_stores:
        raise Skip("no store master given (--stores)")
    mask = df["store_id"].notna() & ~df["store_id"].isin(ctx.known_stores)
    if not mask.any():
        return None
    ids = sorted(df.loc[mask, "store_id"].unique())[:10]
    return Finding(
        rule="unknown_store_id",
        severity="warning",
        message=f"{int(mask.sum())} rows reference store ids missing from the store master: "
        f"{', '.join(map(str, ids))}",
        affected_rows=int(mask.sum()),
        examples=_examples(df, mask),
        question=f"Which locations are store ids {', '.join(map(str, ids))}? "
        "Are they new, closed, warehouses or test stores?",
    )


def date_out_of_range(df: pd.DataFrame, ctx: Context) -> Finding | None:
    _need(df, "date")
    lo, hi = _bounds(ctx)
    mask = df["date"].notna() & ((df["date"] < lo) | (df["date"] > hi))
    if not mask.any():
        return None
    return Finding(
        rule="date_out_of_range",
        severity="error",
        message=f"{int(mask.sum())} row(s) are dated outside {lo.date()} .. {hi.date()}.",
        affected_rows=int(mask.sum()),
        examples=_examples(df, mask),
        question="These dates look wrong (future or placeholder). Are they typos, "
        "or is the date column something other than the sales date?",
    )


def category_cardinality(df: pd.DataFrame, ctx: Context) -> Finding | None:
    _need(df, "category")
    cats = df["category"].dropna()
    if cats.empty:
        raise Skip("category column is empty")
    n_cat = cats.nunique()
    n_sku = df["sku"].nunique() if "sku" in df.columns else None
    problem = None
    if n_cat == 1 and len(df) > 100:
        problem = "only one category for the whole file"
    elif n_sku and n_cat > 0.5 * n_sku and n_cat > 50:
        problem = f"{n_cat} categories for {n_sku} SKUs - looks like a product-level column"
    elif n_cat > 2000:
        problem = f"{n_cat} distinct categories"
    if not problem:
        return None
    top = cats.value_counts().head(N_EXAMPLES)
    return Finding(
        rule="category_cardinality",
        severity="warning",
        message=f"Unusual category cardinality: {problem}.",
        affected_rows=int(len(cats)),
        examples=[{"category": k, "rows": int(v)} for k, v in top.items()],
        question="Is this column really the merchandise category? Is there a coarser "
        "category level available?",
    )


def unparseable_values(df: pd.DataFrame, ctx: Context) -> Finding | None:
    bad = {f: n for f, n in ctx.parse_failures.items() if n}
    if not bad:
        return None
    examples = []
    if ctx.raw is not None:
        inv = {v: k for k, v in ctx.applied.items()}
        for f in bad:
            raw_col = inv.get(f)
            if raw_col is None:
                continue
            mask = df[f].isna() & ctx.raw[raw_col].notna().reset_index(drop=True)
            for v in ctx.raw[raw_col].reset_index(drop=True)[mask].head(2):
                examples.append({"field": f, "raw_column": raw_col, "value": v})
    total = sum(bad.values())
    detail = ", ".join(f"{f}: {n}" for f, n in bad.items())
    return Finding(
        rule="unparseable_values",
        severity="error",
        message=f"{total} values could not be parsed into their canonical type ({detail}).",
        affected_rows=total,
        examples=examples[:N_EXAMPLES],
        question="What format are these values in? (mixed date formats, text in numeric "
        "columns, etc.)",
    )


RULES: list[Callable[[pd.DataFrame, Context], Finding | None]] = [
    duplicate_key,
    negative_values,
    date_gaps,
    net_exceeds_gross,
    unknown_store_id,
    date_out_of_range,
    category_cardinality,
    unparseable_values,
]


def run_rules(df: pd.DataFrame, ctx: Context | None = None) -> Report:
    ctx = ctx or Context()
    findings, skipped = [], {}
    for rule in RULES:
        try:
            f = rule(df, ctx)
        except Skip as e:
            skipped[rule.__name__] = str(e)
            continue
        if f:
            findings.append(f)
    findings.sort(key=lambda f: (f.severity != "error", -f.affected_rows))
    return Report(findings=findings, skipped=skipped, n_rows=len(df))
