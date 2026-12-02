import asyncio
import json

import pytest

pytest.importorskip("mcp")
import mcp_server  # noqa: E402


def _call(name, args):
    res = asyncio.run(mcp_server.server.call_tool(name, args))
    assert not res.is_error, res.content
    return json.loads(res.content[0].text)


def test_chat_review_flow(fixture_path, tmp_path):
    m = str(tmp_path / "mapping.yaml")
    proposed = _call("propose_mapping", {"path": str(fixture_path), "mapping_path": m})
    review = {r["raw_column"]: r for r in proposed["needs_review"]}
    assert "Urun Tanimi" in review and review["Urun Tanimi"]["samples"]
    assert len(proposed["canonical_fields"]) == 12  # the model sees the only valid targets

    saved = _call("save_decisions", {
        "path": str(fixture_path), "mapping_path": m,
        "decisions": {"Urun Tanimi": "product_name"},
    })  # fmt: skip
    assert saved["still_pending"] == []
    assert saved["accepted"]["Urun Tanimi"] == "product_name"

    found = _call("validate_dataset", {"path": str(fixture_path), "mapping_path": m})
    assert {f["rule"] for f in found["findings"]} >= {"duplicate_key", "net_exceeds_gross"}

    rep = _call("generate_report", {
        "path": str(fixture_path), "mapping_path": m, "out_dir": str(tmp_path / "out"),
    })  # fmt: skip
    md = rep["markdown"]
    row = next(line for line in md.splitlines() if line.startswith("| `Urun Tanimi`"))
    assert "approved by reviewer | yes |" in row
    # auto-accepted "no field" columns are not counted as mapped
    assert "left unmapped automatically" in md
    assert "reused" not in md  # decided in this chat, not loaded from an earlier run


def test_save_decisions_rejects_invented_field(fixture_path, tmp_path):
    m = str(tmp_path / "mapping.yaml")
    _call("propose_mapping", {"path": str(fixture_path), "mapping_path": m})
    # The message must reach the model: an unexpected exception would arrive as a bare
    # "Error executing tool save_decisions" and leave it guessing.
    from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError

    with pytest.raises(ToolError, match="'cashier' is not a canonical field; allowed: .*sku") as e:
        asyncio.run(mcp_server.server.call_tool("save_decisions", {
            "path": str(fixture_path), "mapping_path": m, "decisions": {"Kasiyer": "cashier"},
        }))  # fmt: skip
    assert not isinstance(e.value, UnexpectedToolError)


def test_outputs_default_next_to_data_file(fixture_path, tmp_path):
    import shutil

    data = tmp_path / "acme.csv"
    shutil.copy(fixture_path, data)
    _call("propose_mapping", {"path": str(data)})
    assert (tmp_path / "mapping.yaml").exists()
    rep = _call("generate_report", {"path": str(data)})
    assert rep["report"].startswith(str(tmp_path / "out"))
