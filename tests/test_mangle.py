import pandas as pd

from eval.mangle import mangle

CLEAN = pd.DataFrame(
    {
        "StockCode": ["A1", "B2", "C3"],
        "Quantity": [1, 2, -3],
        "Price": [1.5, 1234.5, 2.0],
        "InvoiceDate": pd.to_datetime(["2024-01-01", "2024-01-02", "2024-01-03"]),
        "is_returned": [False, False, True],
    }
)
TRUTH = {"StockCode": "sku", "Quantity": "qty", "Price": None, "InvoiceDate": "date",
         "is_returned": "return_flag"}  # fmt: skip


def test_mangle_is_reproducible():
    a, ta, _ = mangle(CLEAN, TRUTH, seed=7)
    b, tb, _ = mangle(CLEAN, TRUTH, seed=7)
    pd.testing.assert_frame_equal(a, b)
    assert ta == tb


def test_mangle_keeps_truth_and_adds_distractors():
    for seed in range(10):
        messy, truth, info = mangle(CLEAN, TRUTH, seed)
        assert list(messy.columns) == list(truth)
        assert sorted(t for t in truth.values() if t) == sorted(t for t in TRUTH.values() if t)
        assert 2 <= sum(t is None for t in truth.values()) - 1 <= 3  # Price + 2-3 extras
        assert messy.map(lambda v: v is None or isinstance(v, str)).all().all()
        date_col = next(c for c, t in truth.items() if t == "date")
        assert pd.to_datetime(messy[date_col], format=info["date_format"]).notna().all()
