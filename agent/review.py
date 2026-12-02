"""Human-in-the-loop review of proposed mappings.

Mappings at or above the confidence threshold are accepted automatically. The rest
are shown to a person, who accepts, rejects (leaves unmapped), picks another field,
or skips (decide later). Every decision is written to `mapping.yaml`, keyed by the
file's header signature, so the same layout is never asked about twice.

With `auto_yes=True` (CLI `--yes`) nothing is asked: above-threshold mappings are
accepted and the rest stay `pending` - they are not applied and end up as questions
in the onboarding report.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel

from agent.map_columns import MappingProposal
from agent.schema import CanonicalSchema, default_schema

DEFAULT_THRESHOLD = 0.8
Status = Literal["auto", "approved", "overridden", "rejected", "pending"]
ACCEPTED: set[str] = {"auto", "approved", "overridden"}


class Decision(BaseModel):
    target: str | None
    confidence: float
    reason: str
    status: Status
    suggested: str | None = None  # what the mapper proposed, kept for the report

    @property
    def human(self) -> bool:
        return self.status in {"approved", "overridden", "rejected"}


class FinalMapping(BaseModel):
    signature: str
    source: str
    threshold: float
    columns: dict[str, Decision]
    reused: bool = False  # loaded from mapping.yaml without asking

    def applied(self) -> dict[str, str]:
        """raw column -> canonical field, only for decisions that are in force."""
        return {
            c: d.target
            for c, d in self.columns.items()
            if d.status in ACCEPTED and d.target is not None
        }

    def pending(self) -> list[str]:
        return [c for c, d in self.columns.items() if d.status == "pending"]


# --------------------------------------------------------------------------- store


def load_store(path: Path) -> dict[str, Any]:
    if path.exists():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        data.setdefault("layouts", {})
        return data
    return {"version": 1, "layouts": {}}


def save_mapping(final: FinalMapping, path: Path) -> None:
    store = load_store(path)
    store["layouts"][final.signature] = {
        "source": final.source,
        "threshold": final.threshold,
        "updated": datetime.now(UTC).isoformat(timespec="seconds"),
        "columns": {c: d.model_dump(exclude_none=False) for c, d in final.columns.items()},
    }
    header = "# Reviewed column mappings, keyed by header signature. Safe to edit by hand.\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        header + yaml.safe_dump(store, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )


def load_mapping(signature: str, path: Path) -> FinalMapping | None:
    entry = load_store(path)["layouts"].get(signature)
    if not entry:
        return None
    return FinalMapping(
        signature=signature,
        source=entry.get("source", "?"),
        threshold=entry.get("threshold", DEFAULT_THRESHOLD),
        columns={c: Decision(**d) for c, d in entry["columns"].items()},
        reused=True,
    )


# --------------------------------------------------------------------------- review


def initial_decisions(proposal: MappingProposal, threshold: float) -> dict[str, Decision]:
    return {
        m.raw_column: Decision(
            target=m.target,
            confidence=m.confidence,
            reason=m.reason,
            status="auto" if m.confidence >= threshold else "pending",
            suggested=m.target,
        )
        for m in proposal.mappings
    }


def _describe(col: dict[str, Any]) -> str:
    return (
        f"{col['inferred_type']}, {col['null_rate']:.0%} null, {col['n_unique']} unique"
        + (f", {col['date_format']}" if col.get("date_format") else "")
        + (f", min {col['min']} / max {col['max']}" if col.get("min") is not None else "")
    )


def ask_one(
    column: str,
    decision: Decision,
    col_profile: dict[str, Any],
    taken: set[str],
    schema: CanonicalSchema,
    ask: Callable[[str], str],
    say: Callable[[str], None],
    position: str = "",
) -> Decision:
    samples = " | ".join(map(str, col_profile.get("samples", []))) or "(empty)"
    say("")
    say(f"{position} Column '{column}'  ({_describe(col_profile)})")
    say(f"  samples : {samples}")
    say(f"  proposed: {decision.suggested or '(no field)'}   score {decision.confidence:.2f}")
    say(f"  reason  : {decision.reason}")
    while True:
        ans = ask("  [a]ccept  [r]eject/unmapped  [c]hoose field  [s]kip > ").strip().lower()
        if ans in {"a", "accept", "y", "yes", "e", "evet"}:
            if decision.suggested in taken:
                say(f"  '{decision.suggested}' is already used by another column; choose instead.")
                continue
            return decision.model_copy(update={"status": "approved", "target": decision.suggested})
        if ans in {"r", "reject", "n", "no", "h", "hayir"}:
            return decision.model_copy(update={"status": "rejected", "target": None})
        if ans in {"s", "skip", ""}:
            return decision
        if ans in {"c", "choose"}:
            names = schema.field_names
            for i, n in enumerate(names, 1):
                mark = " (taken)" if n in taken else ""
                say(f"    {i:2}. {n}{mark}  - {schema.fields[n].description}")
            pick = ask("  field number or name (blank = cancel) > ").strip()
            if not pick:
                continue
            name = names[int(pick) - 1] if pick.isdigit() and 0 < int(pick) <= len(names) else pick
            if name not in names:
                say(f"  '{pick}' is not a canonical field.")
                continue
            if name in taken:
                say(f"  '{name}' is already used by another column.")
                continue
            return decision.model_copy(update={"status": "overridden", "target": name})
        say("  please answer a, r, c or s")


def review(
    proposal: MappingProposal | None,
    profile: dict[str, Any],
    mapping_path: Path | str = "mapping.yaml",
    threshold: float = DEFAULT_THRESHOLD,
    auto_yes: bool = False,
    ask: Callable[[str], str] = input,
    say: Callable[[str], None] = print,
    schema: CanonicalSchema | None = None,
) -> FinalMapping:
    schema = schema or default_schema()
    mapping_path = Path(mapping_path)
    signature = profile["signature"]

    final = load_mapping(signature, mapping_path)
    if final is None:
        if proposal is None:
            raise ValueError(f"no saved mapping for layout {signature} and no proposal given")
        final = FinalMapping(
            signature=signature,
            source=profile["source"],
            threshold=threshold,
            columns=initial_decisions(proposal, threshold),
        )
    elif not final.pending() or auto_yes:
        say(f"Using saved mapping for layout {signature} from {mapping_path}.")
        return final

    todo = final.pending()
    if todo and not auto_yes:
        say(f"{len(todo)} column(s) below confidence {final.threshold} need a decision.")
        cols = {c["name"]: c for c in profile["columns"]}
        for i, column in enumerate(todo, 1):
            taken = {
                d.target
                for c, d in final.columns.items()
                if c != column and d.status in ACCEPTED and d.target
            }
            final.columns[column] = ask_one(
                column, final.columns[column], cols.get(column, {}), taken, schema,
                ask, say, position=f"[{i}/{len(todo)}]",
            )  # fmt: skip
    final.reused = False
    save_mapping(final, mapping_path)
    return final


def apply_decisions(
    signature: str,
    decisions: dict[str, str | None],
    mapping_path: Path | str = "mapping.yaml",
    schema: CanonicalSchema | None = None,
) -> FinalMapping:
    """Record human decisions made outside the terminal (e.g. in a Claude chat via MCP).

    `decisions` maps raw column -> canonical field, or None to leave it unmapped.
    """
    schema = schema or default_schema()
    mapping_path = Path(mapping_path)
    final = load_mapping(signature, mapping_path)
    if final is None:
        raise ValueError(f"no saved mapping for layout {signature}; propose a mapping first")
    for column, target in decisions.items():
        if column not in final.columns:
            raise ValueError(f"unknown column {column!r}")
        if target is not None and target not in schema.fields:
            raise ValueError(f"{target!r} is not a canonical field; allowed: {schema.field_names}")
        taken = {
            d.target
            for c, d in final.columns.items()
            if c != column and d.status in ACCEPTED and d.target
        }
        if target in taken:
            raise ValueError(f"{target!r} is already mapped from another column")
        d = final.columns[column]
        status: Status
        if target is None:
            status = "rejected"
        elif target == d.suggested:
            status = "approved"
        else:
            status = "overridden"
        final.columns[column] = d.model_copy(update={"target": target, "status": status})
    final.reused = False
    save_mapping(final, mapping_path)
    return final
