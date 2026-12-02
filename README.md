# retail-onboarding-agent

A human-in-the-loop agent that takes a retailer's messy sales export, maps its columns
onto a canonical retail schema, checks data quality, and writes a cleaned parquet file
plus an onboarding report with the questions to send back to the retailer.

## The problem

When a retail-analytics vendor signs a new customer, the first weeks look the same
every time. The retailer sends CSV/Excel exports from its own ERP or POS, with
headers like `SATIS_TUTARI`, `Mgz Kodu` or `NetTutar`, dates as `01.03.2024`, and
decimals as `1.250,00`. An analyst then does four things by hand:

1. works out what each column is,
2. maps it to the company's canonical schema,
3. finds the data-quality problems,
4. writes the list of questions for the retailer.

This project automates that loop. The agent decides only when it is confident. Every
uncertain mapping goes to a person, and the answer is remembered.

```
raw file ──► profile ──► propose mapping ──► human review ──► transform ──► validate ──► report
             types,      heuristic or LLM    accept/reject/   typed         8 quality    markdown +
             formats,    score + reason      choose/skip      canonical     rules        parquet
             samples     per column          → mapping.yaml   columns
```

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,mcp]"

onboard run examples/uci_retail_export.csv            # interactive review in the terminal
onboard run examples/uci_retail_export.csv --yes      # silent: accept only confident mappings
onboard profile examples/uci_retail_export.csv        # just the column profile (JSON)
```

Useful flags:

| Flag | What it does |
|---|---|
| `--backend heuristic \| claude-code \| anthropic` | Who proposes the mapping. Default `heuristic`. |
| `--threshold 0.8` | Confidence below this goes to a human. |
| `--stores stores.csv` | Store master, used by the `unknown_store_id` rule. |
| `--date-min`, `--date-max` | Expected date range. |
| `--mapping mapping.yaml` | Where reviewed decisions are stored. |

The exit code is `1` when any error-severity finding exists, so the command can gate a
pipeline.

## Human in the loop

Mappings scoring at or above the threshold are accepted automatically. Everything
else is shown to a person:

```
$ onboard run examples/uci_retail_export.csv
3 column(s) below confidence 0.8 need a decision.

[1/3] Column 'CustomerID'  (integer, 32% null, 333 unique, min 12347.0 / max 18239.0)
  samples : 12583.00 | 14688.00 | 17809.00 | 15311.00 | 16098.00
  proposed: store_id   score 0.55
  reason  : header 'CustomerID' ~ 'store_id' (0.47), type integer fits string
  [a]ccept  [r]eject/unmapped  [c]hoose field  [s]kip > r

[2/3] Column 'Price'  (number, 0% null, 86 unique, min 0.0 / max 281.0)
  samples : 1.95 | 1.65 | 1.45 | 1.69 | 14.95
  proposed: unit_cost   score 0.61
  reason  : header 'Price' ~ 'cost_price' (0.47), type number fits number
  [a]ccept  [r]eject/unmapped  [c]hoose field  [s]kip > r
...
```

The reviewer has four answers:

- **accept**: use the proposed field.
- **reject**: leave the column unmapped.
- **choose**: pick another field (fields already used are refused).
- **skip**: decide later.

Decisions are written to `mapping.yaml`, keyed by the file's *header signature*.
Next month's file with the same layout is not asked about again. Only skipped
columns come back.

The `--yes` silent mode accepts only confident mappings. The rest stay `pending`:
they are **not applied** to the data, and they appear as questions in the report.

The same review also works **inside a Claude chat** through the MCP server:

1. Claude calls `propose_mapping`.
2. Claude shows you each column in `needs_review` and asks you to decide.
3. Claude records your answers with `save_decisions`.

The server's instructions tell Claude never to decide those columns itself. No web UI
is needed: the chat is the review screen.

## Mapping backends

| Backend | Needs | Notes |
|---|---|---|
| `heuristic` | nothing | Header synonyms (EN + TR), abbreviation matching (`mgz` → `magaza`, `qty` → `quantity`), Turkish diacritics and camelCase normalisation, weighted by type fit and cardinality. Deterministic. Used in CI and as the eval baseline. |
| `claude-code` | a logged-in `claude` CLI | Runs `claude -p` with tools disabled, so it uses your Claude subscription. No API key. |
| `anthropic` | Anthropic API credentials | Messages API (`claude-opus-5-5`, effort `low`), with the server-side refusal fallback enabled. |

All LLM output is validated with **pydantic**. A valid answer must meet four
conditions:

- Every raw column appears exactly once.
- Every target is a canonical field or `null`.
- No canonical field is used twice.
- Every confidence is in [0, 1].

An invalid answer is retried once, with the validator's error sent back to the model.
A second failure raises `MappingError`. The model cannot introduce a field that is not
in the schema. The prompt lives in one place: [`agent/prompts.py`](agent/prompts.py).

## Canonical schema

[`schema/canonical.yaml`](schema/canonical.yaml) has 12 fields. Each field has a type,
whether it is required, a format/unit expectation, a description, and English and
Turkish synonyms.

| Field | Type | Required | Note |
|---|---|---|---|
| `sku` | string | yes | Leading zeros are kept. |
| `product_name` | string | | |
| `category` | string | | |
| `store_id` | string | yes | |
| `store_name` | string | | |
| `date` | date | yes | |
| `qty` | number | yes | |
| `gross_amount` | number | | Before discounts. |
| `net_amount` | number | | After discounts; must not exceed gross. |
| `unit_cost` | number | | Purchase cost, **not** selling price. |
| `promo_flag` | boolean | | |
| `return_flag` | boolean | | |

The primary key is `sku + store_id + date`.

## Data-quality rules

| Rule | Severity | Catches |
|---|---|---|
| `duplicate_key` | error if exact duplicates exist, else warning | Rows sharing sku+store_id+date |
| `negative_values` | warning | Negative qty or amounts (and how many are flagged as returns) |
| `date_gaps` | warning | Calendar days with no rows at all (daily data only) |
| `net_exceeds_gross` | error | net_amount > gross_amount |
| `unknown_store_id` | warning | Store ids missing from the store master |
| `date_out_of_range` | error | Future or placeholder dates |
| `category_cardinality` | warning | One category for everything, or a product-level column posing as a category |
| `unparseable_values` | error | Values that could not be converted to the canonical type |

Each finding has a rule name, severity, affected count, up to 5 example rows (with
file line numbers) and a question for the retailer. A rule whose inputs are missing
is listed as *not run*; it never passes silently. Cleaning never drops rows: values
that cannot be parsed become null and are counted.

## Evaluation

[`eval/mangle.py`](eval/mangle.py) turns a clean dataset into a realistic retailer
export, reproducibly from a seed. It does six things:

- renames headers to Turkish names, abbreviations, camelCase and SCREAMING_SNAKE
  (`SATIS_TUTARI`, `NetTutar`, `qty_sold`, `Mağaza No`, `Malz.Kodu`, ...);
- re-formats the date column (`DD.MM.YYYY`, `MM/DD/YYYY`, `YYYYMMDD`, ...);
- switches some datasets to Turkish decimals (`1.234,56`);
- re-codes booleans (`E/H`, `1/0`, `Y/N`);
- adds 2-3 irrelevant columns (cashier, till number, notes, export timestamp, ...);
- shuffles the column order.

[`eval/run_eval.py`](eval/run_eval.py) mangles each dataset with seeds 0-4, runs the
whole pipeline in `--yes` mode with a fresh `mapping.yaml`, and compares every column
against the ground truth. Columns that should stay unmapped count too: for example
UCI's `Price` is a selling price, and the correct answer for it is "no field".

Results at threshold 0.8 on 20,000-row samples. The same 15 mangled files go to both
backends.

**`heuristic`** (no LLM):

| Dataset | Runs | Columns | Auto-accepted | Auto correct | Silent errors | To human | Top suggestion correct |
|---|---|---|---|---|---|---|---|
| UCI Online Retail II | 5 | 53 | 33 | 33 (100.0%) | 0 | 20 (37.7%) | 43 (81.1%) |
| Kaggle Store Item Demand | 5 | 33 | 24 | 24 (100.0%) | 0 | 9 (27.3%) | 33 (100.0%) |
| Churn simulator | 5 | 84 | 56 | 56 (100.0%) | 0 | 28 (33.3%) | 79 (94.0%) |
| **All** | 15 | 170 | 113 | 113 (100.0%) | 0 | 57 (33.5%) | 155 (91.2%) |

**`claude-code`** (the local `claude` CLI with its default model, one call per file):

| Dataset | Runs | Columns | Auto-accepted | Auto correct | Silent errors | To human | Top suggestion correct |
|---|---|---|---|---|---|---|---|
| UCI Online Retail II | 5 | 53 | 43 | 43 (100.0%) | 0 | 10 (18.9%) | 53 (100.0%) |
| Kaggle Store Item Demand | 5 | 33 | 33 | 33 (100.0%) | 0 | 0 (0.0%) | 33 (100.0%) |
| Churn simulator | 5 | 84 | 68 | 68 (100.0%) | 0 | 16 (19.0%) | 84 (100.0%) |
| **All** | 15 | 170 | 144 | 144 (100.0%) | 0 | 26 (15.3%) | 170 (100.0%) |

How to read the tables:

- **Auto correct**: the agent decided alone, and was right. Neither backend made a
  *silent error* (auto-accepted but wrong), which is the costly case because nobody
  looks at them.
- **To human**: the price of that precision.
  - The heuristic sent a third of the columns to a reviewer. Of those, 15 had a wrong
    top suggestion (`CustomerID` → `store_id`, `Price` → `unit_cost`, order, till and
    employee ids → `sku`). The threshold caught all of them.
  - The LLM halved the human share to 15.3%, and its top suggestion was right for all
    170 columns. What it still sent to a person were genuinely ambiguous columns:
    `Country`, `Channel` and `CampaignDiscountRate` (all correctly "no field", but
    plausible store or promo proxies), and store codes such as `SubeKod` / `Magaza`.
    Each call took 6-15 s.

Caveats, stated plainly:

- **The header variants in `mangle.py` were written by the author.** 64% of the
  renamed headers for mapped columns appear in the schema's synonym list after
  normalisation. The numbers therefore measure matching on realistic but *familiar*
  headers. They are not a blind test.
- **The LLM model is not pinned.** The `claude-code` run used whatever model the
  CLI defaulted to on 2026-12-03, so a rerun can differ.
- **Small sample.** 15 files and 170 columns. A 0% silent-error rate means "none
  seen in 170", not "never".

Raw results per column are in `eval/results/heuristic_t0.8.json` and
`eval/results/claude-code_t0.8.json`.

```bash
# put the raw files in eval/data/ (not committed):
#   online_retail_II.xlsx   https://archive.ics.uci.edu/dataset/502/online+retail+ii
#   train.csv               https://www.kaggle.com/competitions/demand-forecasting-kernels-only/data
#   transactions.parquet    from the retail-churn-model simulator (or set CHURN_TRANSACTIONS)
python eval/run_eval.py --backend heuristic --seeds 5
python eval/run_eval.py --backend claude-code --seeds 5
```

## Example report

[`examples/`](examples/) contains a full run of `onboard run --yes` on a 1,000-row
mangled UCI sample:

- the input: [`uci_retail_export.csv`](examples/uci_retail_export.csv)
- the saved decisions: [`mapping.yaml`](examples/mapping.yaml)
- the cleaned data: [`uci_retail_export.parquet`](examples/uci_retail_export.parquet)
- the report: [`uci_retail_export_onboarding_report.md`](examples/uci_retail_export_onboarding_report.md)

The report flags three things:

- `CustomerID`, `Price` and an invoice-number column are left for a human.
- `store_id` is missing; it is a required field.
- 21 negative quantities appear, and none of them carries a return flag.

All of these become questions for the retailer. Regenerate it with
`python eval/make_example.py`.

## Connecting to Claude (MCP)

[`mcp_server.py`](mcp_server.py) exposes five tools:

- `profile_file`
- `propose_mapping`
- `save_decisions`
- `validate_dataset`
- `generate_report`

**Claude Code**

```bash
claude mcp add retail-onboarding -- /abs/path/retail-onboarding-agent/.venv/bin/python /abs/path/retail-onboarding-agent/mcp_server.py
```

**Claude Desktop**: add this to `claude_desktop_config.json` (Settings → Developer →
Edit Config), then restart the app:

```json
{
  "mcpServers": {
    "retail-onboarding": {
      "command": "/abs/path/retail-onboarding-agent/.venv/bin/python",
      "args": ["/abs/path/retail-onboarding-agent/mcp_server.py"]
    }
  }
}
```

Then ask: *"Onboard ~/Downloads/acme_sales.csv"*. Claude profiles the file, asks you
about the uncertain columns, and writes the report.

[`SKILL.md`](SKILL.md) describes the same workflow as a reusable skill: when to use
it, the steps, and the commands.

## Project layout

```
schema/canonical.yaml   the 12-field target schema
agent/
  profile.py            column profiling (types, nulls, uniques, min/max, samples, formats)
  parsing.py            decimal-separator / date-format detection and parsing
  map_columns.py        heuristic + LLM mappers, pydantic validation, retry
  prompts.py            all prompt text
  review.py             human-in-the-loop review, mapping.yaml persistence
  transform.py          apply mapping, parse into canonical types
  validate.py           8 data-quality rules
  report.py             markdown report + parquet
  pipeline.py, cli.py   orchestration and the `onboard` command
mcp_server.py           MCP server
eval/                   mangle.py, datasets.py, run_eval.py, results/
tests/                  pytest; the LLM is replaced by a fake client, no API key needed
```

CI (GitHub Actions) runs `ruff check`, `ruff format --check` and `pytest` on Python
3.11-3.13.

## Data sources

- **UCI Online Retail II**: Chen, D. (2019). UCI Machine Learning Repository.
  https://doi.org/10.24432/C5CG6D (CC BY 4.0). The 2010-2011 sheet is used.
- **Kaggle Store Item Demand Forecasting Challenge**: competition data. Download it
  yourself under Kaggle's terms; it is not redistributed here.
- **Churn simulator**: synthetic multi-brand fashion transactions from the author's
  retail-churn-model project. Brand names are fictional.
