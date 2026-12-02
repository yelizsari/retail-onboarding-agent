"""Blind evaluation on public retail datasets with their ORIGINAL headers.

Unlike run_eval.py, nothing is mangled: the column names are the ones the data
publishers chose, not the author. Store attributes are joined onto the sales rows,
as a retailer export often does, which adds natively named distractor columns.

The ground truth below was written from each dataset's documentation and committed
before the first run. Where the documentation leaves two answers defensible, both are
listed and either counts as correct.

Raw files (not committed), from Kaggle:
  eval/data/blind/rossmann/{train,store}.csv   Rossmann Store Sales
  eval/data/blind/favorita/{train,stores}.csv  Store Sales - Time Series Forecasting

    python eval/blind_eval.py --backend heuristic
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.parsing import normalize_name  # noqa: E402
from agent.pipeline import run  # noqa: E402
from agent.review import DEFAULT_THRESHOLD  # noqa: E402
from agent.schema import default_schema  # noqa: E402

DATA = Path(__file__).parent / "data" / "blind"
RESULTS = Path(__file__).parent / "results"
N_ROWS = 20_000

Truth = dict[str, set[str | None]]

TRUTH: dict[str, Truth] = {
    # https://www.kaggle.com/competitions/rossmann-store-sales/data
    "rossmann": {
        "Store": {"store_id"},
        "DayOfWeek": {None},
        "Date": {"date"},
        # "the turnover for any given day" - money, gross or net is not stated
        "Sales": {"gross_amount", "net_amount"},
        "Customers": {None},  # number of customers, not units
        "Open": {None},
        "Promo": {"promo_flag"},
        "StateHoliday": {None},
        "SchoolHoliday": {None},
        "StoreType": {None},
        "Assortment": {None},
        "CompetitionDistance": {None},
        "CompetitionOpenSinceMonth": {None},
        "CompetitionOpenSinceYear": {None},
        "Promo2": {None},  # store takes part in a recurring promotion; not the line's promo
        "Promo2SinceWeek": {None},
        "Promo2SinceYear": {None},
        "PromoInterval": {None},
    },
    # https://www.kaggle.com/competitions/store-sales-time-series-forecasting/data
    "favorita": {
        "id": {None},
        "date": {"date"},
        "store_nbr": {"store_id"},
        "family": {"category"},
        "sales": {"qty"},  # "total sales for a product family" - units, fractional for kg
        # number of items on promotion in the family that day: a count, not a flag;
        # mapping it to promo_flag (count > 0) is defensible, leaving it unmapped too
        "onpromotion": {"promo_flag", None},
        "city": {None},
        "state": {None},
        "type": {None},
        "cluster": {None},
    },
}


def load(name: str) -> pd.DataFrame:
    """Sales rows joined with store attributes, all as original text."""
    if name == "rossmann":
        sales = pd.read_csv(DATA / "rossmann" / "train.csv", dtype=str, keep_default_na=False)
        stores = pd.read_csv(DATA / "rossmann" / "store.csv", dtype=str, keep_default_na=False)
        df = sales.merge(stores, on="Store", how="left")
    elif name == "favorita":
        sales = pd.read_csv(DATA / "favorita" / "train.csv", dtype=str, keep_default_na=False)
        stores = pd.read_csv(DATA / "favorita" / "stores.csv", dtype=str, keep_default_na=False)
        df = sales.merge(stores, on="store_nbr", how="left")
    else:
        raise ValueError(name)
    assert list(df.columns) == list(TRUTH[name]), list(df.columns)
    return df.sample(N_ROWS, random_state=0).sort_index().reset_index(drop=True)


def synonym_overlap(headers: list[str]) -> float:
    syn = {
        normalize_name(s)
        for n, f in default_schema().fields.items()
        for s in [n, *f.synonyms.all()]
    }
    return sum(normalize_name(h) in syn for h in headers) / max(len(headers), 1)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="heuristic")
    ap.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    args = ap.parse_args(argv)

    runs = []
    with tempfile.TemporaryDirectory() as tmp:
        for name, truth in TRUTH.items():
            path = Path(tmp) / f"{name}_sales.csv"
            load(name).to_csv(path, index=False)
            res = run(path, out_dir=Path(tmp) / "out", mapping_path=Path(tmp) / f"{name}.yaml",
                      backend=args.backend, threshold=args.threshold, auto_yes=True,
                      say=lambda s: None)  # fmt: skip
            cols = []
            for c, ok in truth.items():
                d = res.final.columns[c]
                cols.append({
                    "column": c, "truth": sorted(ok, key=str), "suggested": d.suggested,
                    "confidence": d.confidence, "status": d.status,
                    "auto_correct": d.status == "auto" and d.target in ok,
                    "suggestion_correct": d.suggested in ok,
                })  # fmt: skip
            runs.append({
                "dataset": name, "columns": cols,
                "model": res.proposal.model if res.proposal else None,
                "llm_calls": res.proposal.llm_calls if res.proposal else 0,
                "synonym_overlap": round(synonym_overlap(list(truth)), 3),
            })  # fmt: skip

    lines = [
        f"Blind eval, backend `{args.backend}`, threshold {args.threshold}"
        + (f", model `{runs[0]['model']}`" if runs[0]["model"] else ""),
        "",
        "| Dataset | Columns | Auto-accepted | Auto correct | Silent errors | To human "
        "| Top suggestion correct | Headers in synonym list |",
        "|---|---|---|---|---|---|---|---|",
    ]
    every = [c for run_ in runs for c in run_["columns"]]
    for r in [*runs, {"dataset": "ALL", "columns": every}]:
        cols = r["columns"]
        auto = [c for c in cols if c["status"] == "auto"]
        ok = sum(c["auto_correct"] for c in auto)
        human = sum(c["status"] == "pending" for c in cols)
        sug = sum(c["suggestion_correct"] for c in cols)
        ov = r.get("synonym_overlap")
        lines.append(
            f"| {r['dataset']} | {len(cols)} | {len(auto)} | {ok} | {len(auto) - ok} | "
            f"{human} ({human / len(cols):.0%}) | {sug} ({sug / len(cols):.0%}) | "
            + (f"{ov:.0%}" if ov is not None else "-")
            + " |"
        )
    lines += ["", "Errors (suggestion not in the accepted set):", ""]
    for r in runs:
        for c in r["columns"]:
            if not c["suggestion_correct"]:
                lines.append(
                    f"- {r['dataset']}.`{c['column']}` -> `{c['suggested']}` "
                    f"(truth {c['truth']}, score {c['confidence']:.2f}, {c['status']})"
                )
    md = "\n".join(lines) + "\n"
    RESULTS.mkdir(exist_ok=True)
    stem = f"blind_{args.backend}_t{args.threshold}"
    (RESULTS / f"{stem}.json").write_text(json.dumps(runs, indent=1, default=str))
    (RESULTS / f"{stem}.md").write_text(md)
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
