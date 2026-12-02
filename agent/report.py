"""Markdown onboarding report + cleaned parquet output."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from agent.review import FinalMapping
from agent.schema import CanonicalSchema, default_schema
from agent.validate import Report


def _md_escape(v: Any) -> str:
    return str(v).replace("|", "\\|").replace("\n", " ")


def _table(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return ""
    cols = list(dict.fromkeys(k for r in rows for k in r))
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        out.append("| " + " | ".join(_md_escape(r.get(c, "")) for c in cols) + " |")
    return "\n".join(out)


_DECISION_LABEL = {
    "auto": "auto-accepted",
    "approved": "approved by reviewer",
    "overridden": "changed by reviewer",
    "rejected": "rejected by reviewer",
    "pending": "**needs decision**",
}


def build_questions(
    final: FinalMapping,
    profile: dict[str, Any],
    report: Report,
    schema: CanonicalSchema,
) -> list[str]:
    cols = {c["name"]: c for c in profile["columns"]}
    applied = final.applied()
    mapped_fields = set(applied.values())
    qs: list[str] = []

    for c in final.pending():
        d = final.columns[c]
        samples = ", ".join(f"`{s}`" for s in cols.get(c, {}).get("samples", [])[:5])
        guess = (
            f"our best guess is `{d.suggested}`" if d.suggested else "we found no matching field"
        )
        qs.append(
            f"**Column `{c}`** - what does it contain? Samples: {samples}. "
            f"{guess.capitalize()} (confidence {d.confidence:.2f})."
        )

    for name in schema.required_fields:
        if name not in mapped_fields:
            f = schema.fields[name]
            qs.append(
                f"**Missing required field `{name}`** ({f.description}) - can you add it to the "
                "export, or tell us which column holds it?"
            )

    for raw_col, field in applied.items():
        cands = cols.get(raw_col, {}).get("date_format_candidates") or []
        if field == "date" and len(cands) > 1:
            qs.append(
                f"**Date format of `{raw_col}`** - values fit several formats "
                f"({', '.join(f'`{c}`' for c in cands)}). We assumed `{cands[0]}`; "
                "is the day or the month first?"
            )

    for f in report.findings:
        qs.append(f"**{f.rule}** ({f.affected_rows} affected) - {f.question}")
    return qs


def render_markdown(
    final: FinalMapping,
    profile: dict[str, Any],
    report: Report,
    parquet_path: Path | None,
    backend: str,
    schema: CanonicalSchema | None = None,
) -> str:
    schema = schema or default_schema()
    cols = {c["name"]: c for c in profile["columns"]}
    decisions = final.columns
    auto = [d for d in decisions.values() if d.status == "auto"]
    n_auto_mapped = sum(d.target is not None for d in auto)
    n_human = sum(d.human for d in decisions.values())
    n_pending = len(final.pending())
    mapped = set(final.applied().values())
    missing_req = [f for f in schema.required_fields if f not in mapped]
    n_err = sum(f.severity == "error" for f in report.findings)
    n_warn = len(report.findings) - n_err

    lines = [
        f"# Onboarding report: `{profile['source']}`",
        "",
        f"Generated {datetime.now():%Y-%m-%d %H:%M} · mapper `{backend}` · "
        f"confidence threshold {final.threshold} · layout `{final.signature}`"
        + (" (mapping reused from mapping.yaml)" if final.reused else ""),
        "",
        "## Summary",
        "",
        f"- **{profile['n_rows']:,}** rows, **{profile['n_columns']}** raw columns",
        f"- **{len(mapped)}** of {len(schema.fields)} canonical fields mapped "
        f"({n_auto_mapped} columns mapped automatically, {len(auto) - n_auto_mapped} "
        f"left unmapped automatically, {n_human} decided by a reviewer, "
        f"**{n_pending} still pending**)",
        "- Missing required fields: "
        + (", ".join(f"`{f}`" for f in missing_req) if missing_req else "none"),
        f"- Data quality: **{n_err} error(s)**, {n_warn} warning(s)",
        "",
        "## Column mapping",
        "",
    ]
    rows = []
    for c, d in decisions.items():
        target = d.target if d.status != "pending" else f"{d.suggested or '-'} ?"
        rows.append(
            {
                "Raw column": f"`{c}`",
                "Canonical field": f"`{target}`" if target else "-",
                "Score": f"{d.confidence:.2f}",
                "Decision": "auto: no field"
                if d.status == "auto" and d.target is None
                else _DECISION_LABEL[d.status],
                "Reviewed by human": "yes" if d.human else "no",
                "Type": cols.get(c, {}).get("inferred_type", "?"),
                "Reason": d.reason,
            }
        )
    lines += [_table(rows), ""]

    unmapped_opt = [f for f in schema.field_names if f not in mapped and f not in missing_req]
    if unmapped_opt:
        lines += [
            "Optional canonical fields not present: " + ", ".join(f"`{f}`" for f in unmapped_opt),
            "",
        ]

    lines += ["## Data quality findings", ""]
    if not report.findings:
        lines += ["No rule fired.", ""]
    for f in report.findings:
        lines += [
            f"### {f.severity.upper()} · `{f.rule}` · {f.affected_rows} affected",
            "",
            f.message,
            "",
        ]
        if f.examples:
            lines += [_table(f.examples), ""]
    if report.skipped:
        lines += [
            "Rules not run: " + "; ".join(f"`{r}` ({why})" for r, why in report.skipped.items()),
            "",
        ]

    qs = build_questions(final, profile, report, schema)
    lines += ["## Questions for the retailer", ""]
    lines += [f"{i}. {q}" for i, q in enumerate(qs, 1)] or ["None."]
    lines += [""]

    lines += ["## Output", ""]
    if parquet_path:
        lines += [
            f"Cleaned data: `{parquet_path.name}` ({report.n_rows:,} rows, "
            f"columns: {', '.join(f'`{f}`' for f in schema.field_names if f in mapped)}). "
            "Values that failed to parse are null; no rows were dropped.",
            "",
        ]
    return "\n".join(lines)


def write_outputs(
    canonical: pd.DataFrame,
    final: FinalMapping,
    profile: dict[str, Any],
    report: Report,
    out_dir: Path | str,
    backend: str,
) -> dict[str, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(profile["source"]).stem
    parquet_path = out_dir / f"{stem}.parquet"
    canonical.to_parquet(parquet_path, index=False)
    md_path = out_dir / f"{stem}_onboarding_report.md"
    md_path.write_text(
        render_markdown(final, profile, report, parquet_path, backend), encoding="utf-8"
    )
    return {"parquet": parquet_path, "report": md_path}
