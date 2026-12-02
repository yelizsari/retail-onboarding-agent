import pandas as pd

from agent.pipeline import run
from agent.validate import Context, run_rules


def test_end_to_end_yes_mode(fixture_path, tmp_path):
    stores = tmp_path / "stores.csv"
    stores.write_text("store_id\n001\n002\n003\n")
    res = run(
        fixture_path,
        out_dir=tmp_path / "out",
        mapping_path=tmp_path / "mapping.yaml",
        auto_yes=True,
        stores_path=stores,
        say=lambda s: None,
    )
    rules = {f.rule: f for f in res.quality.findings}
    assert set(rules) == {
        "duplicate_key", "negative_values", "date_gaps", "net_exceeds_gross",
        "unknown_store_id", "date_out_of_range",
    }  # fmt: skip
    assert rules["duplicate_key"].severity == "error"  # the cuzdan return line is doubled
    assert rules["net_exceeds_gross"].affected_rows == 1
    assert rules["unknown_store_id"].affected_rows == 1
    assert rules["date_out_of_range"].examples[0]["date"] == "2031-03-05"
    assert rules["negative_values"].message.endswith("2 of them are flagged as returns.")

    df = pd.read_parquet(res.outputs["parquet"])
    assert len(df) == 9
    assert df["sku"].iloc[0] == "000123"  # leading zeros kept
    assert df["gross_amount"].max() == 1250.0
    assert str(df["date"].dtype).startswith("datetime64")

    md = res.outputs["report"].read_text()
    for section in (
        "## Column mapping",
        "## Data quality findings",
        "## Questions for the retailer",
    ):
        assert section in md
    assert "`Kasiyer`" in md


def test_second_run_reuses_mapping(fixture_path, tmp_path):
    kw = dict(out_dir=tmp_path / "o", mapping_path=tmp_path / "m.yaml", say=lambda s: None)
    first = run(fixture_path, auto_yes=True, **kw)
    second = run(fixture_path, auto_yes=True, **kw)
    assert first.proposal is not None and second.proposal is None
    assert second.final.applied() == first.final.applied()


def test_pending_and_missing_required_become_questions(tmp_path):
    f = tmp_path / "weird.csv"
    f.write_text("gun,xx_7,miktar\n2024-01-01,A,3\n2024-01-02,B,4\n")
    res = run(f, out_dir=tmp_path, mapping_path=tmp_path / "m.yaml", auto_yes=True,
              say=lambda s: None)  # fmt: skip
    md = res.outputs["report"].read_text()
    assert "Missing required field `sku`" in md
    assert "Missing required field `store_id`" in md


def test_rules_skip_when_columns_missing():
    rep = run_rules(pd.DataFrame({"qty": [1.0, 2.0]}), Context())
    assert "net_exceeds_gross" in rep.skipped and "duplicate_key" in rep.skipped
    assert rep.findings == []


def test_category_cardinality_flags_product_level_column():
    n = 200
    df = pd.DataFrame({"sku": [f"S{i}" for i in range(n)], "category": [f"C{i}" for i in range(n)]})
    rep = run_rules(df)
    assert [f.rule for f in rep.findings] == ["category_cardinality"]
