"""Loaders for the three evaluation sources, each with its ground-truth mapping.

Raw files are not committed. Put them in eval/data/ (see README):
  - online_retail_II.xlsx      UCI Online Retail II (CC BY 4.0)
  - train.csv                  Kaggle "Store Item Demand Forecasting Challenge"
  - transactions.parquet       output of the simulator in the retail-churn-model repo
"""

from __future__ import annotations

import os
from pathlib import Path

import pandas as pd

DATA = Path(__file__).parent / "data"
N_ROWS = 20_000

# clean column -> canonical field (None = should stay unmapped)
TRUTH: dict[str, dict[str, str | None]] = {
    "uci_online_retail_ii": {
        "Invoice": None,
        "StockCode": "sku",
        "Description": "product_name",
        "Quantity": "qty",
        "InvoiceDate": "date",
        "Price": None,  # selling unit price - no canonical field (unit_cost is cost)
        "Customer ID": None,
        "Country": None,
    },
    "kaggle_store_item_demand": {
        "date": "date",
        "store": "store_id",
        "item": "sku",
        "sales": "qty",
    },
    "churn_simulator": {
        "order_id": None,
        "customer_id": None,
        "brand": None,
        "order_date": "date",
        "channel": None,
        "store_id": "store_id",
        "category": "category",
        "n_items": "qty",
        "gross_amount": "gross_amount",
        "campaign_discount_rate": None,
        "card_discount_rate": None,
        "net_amount": "net_amount",
        "is_returned": "return_flag",
        "returned_amount": None,
    },
}


def _sample(df: pd.DataFrame, seed: int = 0) -> pd.DataFrame:
    if len(df) > N_ROWS:
        df = df.sample(N_ROWS, random_state=seed)
    return df.sort_index().reset_index(drop=True)


def load_uci() -> pd.DataFrame:
    path = DATA / "online_retail_II.xlsx"
    cache = DATA / "online_retail_II_2010_2011.parquet"
    if not cache.exists():  # the xlsx is slow to read; cache the sheet once
        pd.read_excel(
            path,
            sheet_name="Year 2010-2011",
            dtype={"Invoice": str, "StockCode": str, "Description": str, "Country": str},
        ).to_parquet(cache)
    df = pd.read_parquet(cache)
    df["StockCode"] = df["StockCode"].astype(str)
    df["Invoice"] = df["Invoice"].astype(str)
    return _sample(df)


def load_kaggle() -> pd.DataFrame:
    df = pd.read_csv(DATA / "train.csv", parse_dates=["date"])
    return _sample(df)


def load_churn() -> pd.DataFrame:
    path = Path(os.environ.get("CHURN_TRANSACTIONS", DATA / "transactions.parquet"))
    df = pd.read_parquet(path, columns=list(TRUTH["churn_simulator"]))
    return _sample(df)


LOADERS = {
    "uci_online_retail_ii": load_uci,
    "kaggle_store_item_demand": load_kaggle,
    "churn_simulator": load_churn,
}
