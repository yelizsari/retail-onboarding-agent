"""MCP server exposing the onboarding agent to Claude Desktop / Claude Code.

Tools: profile_file, propose_mapping, save_decisions, validate_dataset, generate_report.

The intended chat flow is human-in-the-loop: Claude calls propose_mapping, shows the
user every column in `needs_review` (samples, suggestion, reason, score), records the
user's answers with save_decisions, then calls validate_dataset / generate_report.

Run:  python mcp_server.py      (stdio transport)
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from agent.map_columns import MappingError
from agent.map_columns import propose_mapping as _propose
from agent.pipeline import load_store_ids
from agent.pipeline import validate_dataset as _validate
from agent.profile import profile_dataframe, read_table
from agent.report import write_outputs
from agent.review import DEFAULT_THRESHOLD, apply_decisions, load_mapping, review
from agent.schema import default_schema

server = MCPServer(
    name="retail-onboarding",
    instructions=(
        "Onboards retailer sales files onto a 12-field canonical schema. Always show the "
        "user each column in propose_mapping's needs_review list and ask them to accept, "
        "reject or pick another field before calling save_decisions. Never decide those "
        "columns yourself."
    ),
)


def _expected(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Turn anticipated failures into ToolError, so the model reads the message.

    The mcp SDK treats any other exception as a crash and hides its text from the
    client, which left Claude guessing why a call failed.
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except (ValueError, FileNotFoundError, MappingError) as exc:
            raise ToolError(str(exc)) from exc

    return wrapper


def _canonical_fields() -> dict[str, str]:
    return {n: f.description for n, f in default_schema().fields.items()}


def _load(path: str) -> tuple[Any, dict[str, Any]]:
    p = Path(path).expanduser().resolve()
    raw = read_table(p)
    return raw, profile_dataframe(raw, source=p.name)


def _mapping(path: str, mapping_path: str | None) -> Path:
    """Default: mapping.yaml next to the data file (the server's cwd is arbitrary)."""
    if mapping_path:
        return Path(mapping_path).expanduser().resolve()
    return Path(path).expanduser().resolve().parent / "mapping.yaml"


@server.tool()
@_expected
def profile_file(path: str) -> dict[str, Any]:
    """Profile a CSV/Excel file: inferred type, null rate, unique count, min/max,
    sample values and date/number format per column."""
    return _load(path)[1]


@server.tool()
@_expected
def propose_mapping(
    path: str,
    backend: str = "heuristic",
    threshold: float = DEFAULT_THRESHOLD,
    mapping_path: str | None = None,
) -> dict[str, Any]:
    """Propose raw column -> canonical field mappings and save them to mapping.yaml.
    Mappings at or above `threshold` are accepted; the rest are returned in
    `needs_review` and must be decided by the user (see save_decisions).
    backend: heuristic (no API key) | claude-code | anthropic | hybrid-claude-code |
    hybrid-anthropic."""
    _, profile = _load(path)
    proposal = None
    if load_mapping(profile["signature"], _mapping(path, mapping_path)) is None:
        proposal = _propose(profile, backend=backend, threshold=threshold)
    final = review(
        proposal, profile, _mapping(path, mapping_path), threshold, auto_yes=True,
        say=lambda s: None,
    )  # fmt: skip
    cols = {c["name"]: c for c in profile["columns"]}
    return {
        "signature": final.signature,
        "reused_saved_mapping": final.reused,
        "accepted": final.applied(),
        "canonical_fields": _canonical_fields(),
        "needs_review": [
            {
                "raw_column": c,
                "suggested": final.columns[c].suggested,
                "confidence": final.columns[c].confidence,
                "reason": final.columns[c].reason,
                "samples": cols[c]["samples"],
                "inferred_type": cols[c]["inferred_type"],
            }
            for c in final.pending()
        ],
    }


@server.tool()
@_expected
def save_decisions(
    path: str, decisions: dict[str, str | None], mapping_path: str | None = None
) -> dict[str, Any]:
    """Record the user's decisions: {raw_column: canonical_field or null (unmapped)}.
    canonical_field must be one of the 12 names in propose_mapping's
    `canonical_fields`; there is no other target. Only call this with answers the
    user actually gave."""
    _, profile = _load(path)
    final = apply_decisions(profile["signature"], decisions, _mapping(path, mapping_path))
    return {"accepted": final.applied(), "still_pending": final.pending()}


@server.tool()
@_expected
def validate_dataset(
    path: str, mapping_path: str | None = None, stores_path: str | None = None
) -> dict[str, Any]:
    """Run the data-quality rules on the mapped data and return the findings."""
    raw, profile = _load(path)
    final = load_mapping(profile["signature"], _mapping(path, mapping_path))
    if final is None:
        raise ValueError("no mapping saved for this file; call propose_mapping first")
    _, report = _validate(raw, final, profile, load_store_ids(stores_path))
    return report.model_dump()


@server.tool()
@_expected
def generate_report(
    path: str,
    mapping_path: str | None = None,
    out_dir: str | None = None,
    stores_path: str | None = None,
) -> dict[str, Any]:
    """Write the cleaned parquet and the Markdown onboarding report; returns their
    paths and the report text."""
    raw, profile = _load(path)
    final = load_mapping(profile["signature"], _mapping(path, mapping_path))
    if final is None:
        raise ValueError("no mapping saved for this file; call propose_mapping first")
    canonical, report = _validate(raw, final, profile, load_store_ids(stores_path))
    out = (
        Path(out_dir).expanduser() if out_dir else Path(path).expanduser().resolve().parent / "out"
    )
    # The mapping was proposed and reviewed in this chat via the tools above, so the
    # report should not call it "reused".
    final.reused = False
    outputs = write_outputs(canonical, final, profile, report, out, backend="mapping.yaml")
    return {
        "parquet": str(outputs["parquet"].resolve()),
        "report": str(outputs["report"].resolve()),
        "markdown": outputs["report"].read_text(encoding="utf-8"),
    }


if __name__ == "__main__":
    server.run()
