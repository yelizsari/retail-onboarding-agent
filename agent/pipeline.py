"""End-to-end onboarding: profile -> propose -> review -> transform -> validate -> report.

Shared by the CLI, the MCP server and the evaluation harness.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from agent.map_columns import MappingProposal, propose_mapping
from agent.profile import profile_dataframe, read_table
from agent.report import write_outputs
from agent.review import DEFAULT_THRESHOLD, FinalMapping, load_mapping, review
from agent.transform import to_canonical
from agent.validate import Context, Report, run_rules


@dataclass
class OnboardingResult:
    profile: dict[str, Any]
    proposal: MappingProposal | None  # None when a saved mapping was reused
    final: FinalMapping
    canonical: pd.DataFrame
    quality: Report
    outputs: dict[str, Path]


def load_store_ids(path: Path | str | None) -> set[str] | None:
    """Store master: CSV/Excel whose first column (or a `store_id` column) lists valid ids."""
    if not path:
        return None
    df = read_table(path)
    col = "store_id" if "store_id" in df.columns else df.columns[0]
    return set(df[col].dropna().astype(str).str.strip())


def validate_dataset(
    raw: pd.DataFrame,
    final: FinalMapping,
    profile: dict[str, Any],
    known_stores: set[str] | None = None,
    date_min: date | None = None,
    date_max: date | None = None,
) -> tuple[pd.DataFrame, Report]:
    applied = final.applied()
    canonical, failures = to_canonical(raw, applied, profile)
    ctx = Context(
        known_stores=known_stores,
        date_min=date_min,
        date_max=date_max,
        parse_failures=failures,
        raw=raw.reset_index(drop=True),
        applied=applied,
    )
    return canonical, run_rules(canonical, ctx)


def run(
    path: Path | str,
    out_dir: Path | str = "out",
    mapping_path: Path | str = "mapping.yaml",
    backend: str = "heuristic",
    model: str | None = None,
    threshold: float = DEFAULT_THRESHOLD,
    auto_yes: bool = False,
    stores_path: Path | str | None = None,
    date_min: date | None = None,
    date_max: date | None = None,
    ask: Callable[[str], str] = input,
    say: Callable[[str], None] = print,
) -> OnboardingResult:
    path = Path(path)
    raw = read_table(path)
    profile = profile_dataframe(raw, source=path.name)
    say(f"Profiled {path.name}: {profile['n_rows']:,} rows x {profile['n_columns']} columns.")

    proposal = None
    if load_mapping(profile["signature"], Path(mapping_path)) is None:
        say(f"Proposing mapping with the '{backend}' mapper...")
        proposal = propose_mapping(profile, backend=backend, model=model, threshold=threshold)
    final = review(
        proposal,
        profile,
        mapping_path=mapping_path,
        threshold=threshold,
        auto_yes=auto_yes,
        ask=ask,
        say=say,
    )

    canonical, quality = validate_dataset(
        raw, final, profile, load_store_ids(stores_path), date_min, date_max
    )
    label = f"{backend} ({proposal.model})" if proposal and proposal.model else backend
    outputs = write_outputs(canonical, final, profile, quality, out_dir, label)
    say(
        f"{len(final.applied())} columns mapped, {len(final.pending())} pending, "
        f"{len(quality.findings)} quality findings."
    )
    say(f"Report : {outputs['report']}\nParquet: {outputs['parquet']}")
    return OnboardingResult(profile, proposal, final, canonical, quality, outputs)
