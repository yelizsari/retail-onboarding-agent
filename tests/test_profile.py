from pathlib import Path

import pandas as pd

from agent.parsing import detect_number_format, normalize_name, parse_bool, parse_number
from agent.profile import profile_dataframe, profile_file

FIXTURE = Path(__file__).parent / "fixtures" / "messy_sales.csv"


def _col(profile, name):
    return next(c for c in profile["columns"] if c["name"] == name)


def test_profile_file_types_and_formats():
    p = profile_file(FIXTURE)
    assert p["n_rows"] == 9 and p["n_columns"] == 12
    assert _col(p, "TARIH")["inferred_type"] == "date"
    assert _col(p, "TARIH")["date_format"] == "%d.%m.%Y"
    tutar = _col(p, "SATIS_TUTARI")
    assert tutar["inferred_type"] == "number" and tutar["number_format"] == "comma"
    assert tutar["max"] == 1250.0 and tutar["min"] == -450.0
    assert _col(p, "Kampanya")["inferred_type"] == "boolean"
    assert _col(p, "ADET")["inferred_type"] == "integer"
    assert _col(p, "Urun Tanimi")["inferred_type"] == "string"
    assert len(_col(p, "URUN_KODU")["samples"]) == 5
    # leading zeros preserved in samples
    assert _col(p, "Mgz Kodu")["samples"][0] == "001"


def test_profile_nulls_and_unique():
    df = pd.DataFrame({"a": ["x", None, "x", ""], "b": [None, None, None, None]})
    p = profile_dataframe(df)
    a, b = p["columns"]
    assert a["null_rate"] == 0.5 and a["n_unique"] == 1
    assert b["inferred_type"] == "empty" and b["null_rate"] == 1.0


def test_ambiguous_day_month_is_reported():
    df = pd.DataFrame({"d": ["03/04/2024", "05/06/2024", "01/02/2024"]})
    c = profile_dataframe(df)["columns"][0]
    assert c["inferred_type"] == "date"
    assert set(c["date_format_candidates"]) >= {"%d/%m/%Y", "%m/%d/%Y"}


def test_compact_dates_are_dates_not_ints():
    df = pd.DataFrame({"d": ["20240101", "20240102", "20240315"]})
    c = profile_dataframe(df)["columns"][0]
    assert c["inferred_type"] == "date" and c["date_format"] == "%Y%m%d"


def test_number_format_detection():
    assert detect_number_format(pd.Series(["1.234,56", "12,5"])) == "comma"
    assert detect_number_format(pd.Series(["1,234.56", "12.5"])) == "dot"
    assert detect_number_format(pd.Series(["1,234", "12,345"])) == "dot"
    assert detect_number_format(pd.Series(["abc"])) is None
    assert parse_number(pd.Series(["1.234,56 TL"]), "comma").iloc[0] == 1234.56


def test_helpers():
    assert normalize_name("Satış Tutarı") == "satis_tutari"
    assert normalize_name("NetTutar") == "net_tutar"
    assert normalize_name("Customer ID") == "customer_id"
    assert parse_bool(pd.Series(["Evet", "h", None])).tolist() == [True, False, False]
