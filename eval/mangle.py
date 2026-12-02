"""Seeded, reproducible mangling of a clean dataset into a "retailer export".

Given a clean dataframe and its ground-truth mapping {clean column: canonical field
or None}, `mangle()` returns a messy copy plus the ground truth for the messy headers:

- headers renamed to realistic variants: Turkish names, abbreviations, camelCase,
  SCREAMING_SNAKE, dotted abbreviations (about half of the variants are *not* in the
  schema's synonym list, so the eval is not a lookup-table test)
- date column re-formatted (DD.MM.YYYY, MM/DD/YYYY, YYYYMMDD, ...)
- decimal separator switched to Turkish style (1.234,56) for some datasets
- booleans re-coded (E/H, 1/0, Y/N)
- 2-3 irrelevant columns added (cashier, till, notes, export timestamp, ...)
- column order shuffled
"""

from __future__ import annotations

import random
from typing import Any

import numpy as np
import pandas as pd

HEADER_VARIANTS: dict[str, list[str]] = {
    "sku": [
        "StockCode",
        "ITEM_NO",
        "Urun_Kodu",
        "URUNKOD",
        "Malz.Kodu",
        "sku_id",
        "ArtNr",
        "Product Code",
    ],
    "product_name": [
        "Description",
        "URUN_ADI",
        "Ürün Tanımı",
        "Item Desc",
        "prod_name",
        "MALZEME_ACIKLAMA",
    ],
    "category": ["Kategori", "CAT", "Reyon", "Ana_Grup", "Mal Grubu", "category_lvl1", "Dept"],
    "store_id": ["Store", "MGZ_KOD", "Mağaza No", "SubeKod", "loc_id", "StoreNbr", "Magaza"],
    "store_name": ["MAGAZA_ADI", "Store Name", "Şube Adı", "loc_name"],
    "date": ["TARIH", "Tarih", "InvoiceDate", "Islem Tarihi", "Trx_Dt", "SATIS_TRH", "sales_dt"],
    "qty": ["ADET", "qty_sold", "Miktar", "Satış Adedi", "QTY", "Units", "SLS_QTY", "Adet_Top"],
    "gross_amount": [
        "SATIS_TUTARI",
        "BrutTutar",
        "Gross Sales",
        "Brüt Ciro",
        "TUTAR_BRUT",
        "GrossAmt",
    ],
    "net_amount": ["NetTutar", "NET_TUTAR", "Net Sales", "Net Ciro", "TUTAR_NET_TL", "NetAmt"],
    "unit_cost": ["Maliyet", "BIRIM_MALIYET", "UnitCost", "COGS_unit", "Alis_Fiyat"],
    "promo_flag": ["Kampanya", "PROMO", "Kmp_Flag", "is_promo", "IndirimliMi"],
    "return_flag": ["Iade", "IADE_FLAG", "is_return", "Iade_Mi", "RET"],
}

DATE_FORMATS = ["%d.%m.%Y", "%m/%d/%Y", "%Y%m%d", "%d/%m/%Y", "%Y-%m-%d"]
BOOL_CODES = [("E", "H"), ("1", "0"), ("Y", "N"), ("TRUE", "FALSE")]


def _style(name: str, rng: random.Random) -> str:
    """Re-style a header that has no canonical target (it should stay unmapped)."""
    parts = [p for p in name.replace("-", " ").replace("_", " ").split() if p]
    style = rng.choice(["upper", "camel", "title", "keep"])
    if style == "upper":
        return "_".join(p.upper() for p in parts)
    if style == "camel":
        return "".join(p[:1].upper() + p[1:] for p in parts)
    if style == "title":
        return " ".join(p.capitalize() for p in parts)
    return name


def _distractors(n_rows: int, rng: random.Random, nprng: np.random.Generator) -> dict[str, Any]:
    pool = {
        "Kasiyer": lambda: [f"K{v:02d}" for v in nprng.integers(1, 40, n_rows)],
        "KASA_NO": lambda: nprng.integers(1, 12, n_rows).astype(str),
        "Notlar": lambda: nprng.choice(
            ["", "", "", "kontrol", "fiyat farki", "musteri sikayeti"], n_rows
        ),
        "export_ts": lambda: ["2024-06-30 23:59:01"] * n_rows,
        "Bölge": lambda: nprng.choice(["Marmara", "Ege", "Ic Anadolu", "Akdeniz"], n_rows),
        "Fatura_No": lambda: nprng.integers(10_000_000, 99_999_999, n_rows).astype(str),
        "PersonelID": lambda: nprng.integers(1000, 9999, n_rows).astype(str),
    }
    names = rng.sample(sorted(pool), rng.choice([2, 3]))
    return {n: pool[n]() for n in names}


def _fmt_number(values: pd.Series, comma: bool) -> pd.Series:
    def one(v: Any) -> Any:
        if pd.isna(v):
            return None
        if float(v).is_integer() and not isinstance(v, float):
            s = str(int(v))
        else:
            s = f"{float(v):.2f}"
        if comma:
            whole, _, frac = s.partition(".")
            sign = "-" if whole.startswith("-") else ""
            whole = whole.lstrip("-")
            groups = []
            while len(whole) > 3:
                groups.insert(0, whole[-3:])
                whole = whole[:-3]
            groups.insert(0, whole)
            s = sign + ".".join(groups) + ("," + frac if frac else "")
        return s

    return values.map(one)


def mangle(
    df: pd.DataFrame, truth: dict[str, str | None], seed: int
) -> tuple[pd.DataFrame, dict[str, str | None], dict[str, Any]]:
    """Return (messy dataframe of strings, {messy header: canonical|None}, info)."""
    rng = random.Random(seed)
    nprng = np.random.default_rng(seed)
    comma_decimal = rng.random() < 0.5
    date_fmt = rng.choice(DATE_FORMATS)
    bool_code = rng.choice(BOOL_CODES)

    out: dict[str, pd.Series] = {}
    new_truth: dict[str, str | None] = {}
    used: set[str] = set()
    for col, target in truth.items():
        s = df[col]
        if target is not None:
            name = rng.choice(HEADER_VARIANTS[target])
        else:
            name = _style(col, rng)
        while name in used:
            name += "_2"
        used.add(name)

        if pd.api.types.is_datetime64_any_dtype(s):
            s = s.dt.strftime(date_fmt if target == "date" else "%Y-%m-%d %H:%M")
        elif pd.api.types.is_bool_dtype(s):
            s = s.map({True: bool_code[0], False: bool_code[1]})
        elif pd.api.types.is_numeric_dtype(s):
            s = _fmt_number(s, comma_decimal)
        else:
            s = s.astype("string")
        out[name] = s.reset_index(drop=True)
        new_truth[name] = target

    for name, values in _distractors(len(df), rng, nprng).items():
        if name in used:
            continue
        out[name] = pd.Series(values)
        new_truth[name] = None

    order = list(out)
    rng.shuffle(order)
    messy = pd.DataFrame({k: out[k] for k in order})
    info = {
        "seed": seed,
        "date_format": date_fmt,
        "comma_decimal": comma_decimal,
        "bool_code": bool_code,
    }
    return messy, {k: new_truth[k] for k in order}, info
