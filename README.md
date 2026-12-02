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
| `--backend heuristic \| claude-code \| anthropic \| hybrid-claude-code \| hybrid-anthropic` | Who proposes the mapping. Default `heuristic`. |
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
| `claude-code` | a logged-in `claude` CLI | Runs `claude -p` with tools disabled and the model pinned to `claude-opus-5-5`, so it uses your Claude subscription. No API key. |
| `hybrid-claude-code`, `hybrid-anthropic` | as above | The heuristic decides the columns it is confident about; the LLM is asked only about the rest, with the fields already used marked unavailable. No LLM call when the heuristic is sure of everything. |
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

Two evaluations, both in `--yes` mode with a fresh `mapping.yaml` per file, so every
number is what the agent does with no human involved. Columns that should stay
unmapped count too: for example UCI's `Price` is a selling price, and the correct
answer for it is "no field".

### 1. Blind eval: original headers

[`eval/blind_eval.py`](eval/blind_eval.py) uses two public datasets **as published**,
with store attributes joined on as a retailer export often does. Nothing is renamed,
so the headers were chosen by the data publishers, not by the author. Only 22-30% of
them appear in the schema's synonym list.

- Rossmann Store Sales: 18 columns.
- Corporación Favorita Store Sales: 10 columns.

The ground truth was written from each dataset's documentation and committed
([`30aeb95`](https://github.com/yelizsari/retail-onboarding-agent/commit/30aeb95)) before the first run. Where the documentation
leaves two answers defensible (is Rossmann's `Sales` turnover gross or net?), both
are accepted.

| Backend | Columns | Auto-accepted | Auto correct | Silent errors | To human | Top suggestion correct |
|---|---|---|---|---|---|---|
| `heuristic` | 28 | 24 | 23 | **1** | 4 (14%) | 25 (89%) |
| `claude-code` | 28 | 24 | 24 | 0 | 4 (14%) | 28 (100%) |
| `hybrid-claude-code` | 28 | 28 | 27 | **1** | 0 (0%) | 27 (96%) |

The one silent error is the instructive result. The heuristic mapped Rossmann's
`Sales` (daily turnover in money) to `qty` with score 1.00. Why: `sales` is in the
`qty` synonym list, added because Kaggle's *Store Item Demand* data uses `sales` for
units. The hybrid trusts confident heuristic decisions, so it inherited the error.
Only the pure LLM read the values and got it right. A synonym list that helps on one
retailer is exactly what misleads on the next, which is why the default for a new
layout should be an LLM proposal plus human review, not the lookup.

### 2. Mangled eval: three sources, five seeds each

[`eval/mangle.py`](eval/mangle.py) turns a clean dataset into a realistic retailer
export, reproducibly from a seed. It does six things:

- renames headers to Turkish names, abbreviations, camelCase and SCREAMING_SNAKE
  (`SATIS_TUTARI`, `NetTutar`, `qty_sold`, `Mağaza No`, `Malz.Kodu`, ...);
- re-formats the date column (`DD.MM.YYYY`, `MM/DD/YYYY`, `YYYYMMDD`, ...);
- switches some datasets to Turkish decimals (`1.234,56`);
- re-codes booleans (`E/H`, `1/0`, `Y/N`);
- adds 2-3 irrelevant columns (cashier, till number, notes, export timestamp, ...);
- shuffles the column order.

[`eval/run_eval.py`](eval/run_eval.py) applies this to UCI Online Retail II, Kaggle
Store Item Demand and the churn simulator (20,000-row samples, seeds 0-4), giving 15
files and 170 columns. All backends see the same files.

| Backend | Auto-accepted | Auto correct | Silent errors | To human | Top suggestion correct | LLM calls |
|---|---|---|---|---|---|---|
| `heuristic` | 113 | 113 | 0 | 57 (33.5%) | 155 (91.2%) | 0 |
| `claude-code` | 143 | 143 | 0 | 27 (15.9%) | 169 (99.4%) | 15 |
| `hybrid-claude-code` | 167 | 167 | 0 | 3 (1.8%) | 170 (100%) | 15 |

Per-dataset tables are in `eval/results/*_t0.8.md`.

- The heuristic's 15 wrong suggestions (`CustomerID` → `store_id`, `Price` →
  `unit_cost`, order, till and employee ids → `sku`) all scored below 0.8 and went to
  a human.
- What the LLM still sent to a person were genuinely ambiguous columns: `Country`,
  `Channel`, `CampaignDiscountRate` (correctly "no field", but plausible store or
  promo proxies) and store codes such as `SubeKod`.
- This eval is easier than the blind one: 64% of the renamed headers for mapped
  columns are in the synonym list, because the author wrote both.

### Choosing the threshold

[`eval/threshold_sweep.py`](eval/threshold_sweep.py) re-applies "accept if
score ≥ threshold" to the mangled-eval results at thresholds 0.50-0.95. It makes no
new model calls.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/threshold_sweep_dark.png">
  <img alt="Silent errors and share of columns sent to a human, by confidence threshold, for the heuristic, claude-code and hybrid backends" src="docs/threshold_sweep_light.png">
</picture>

- The heuristic needs a threshold of at least 0.65 to stop silent errors.
- The LLM scores never produced one on these files at any threshold.
- Above 0.85 the LLM's human share rises faster than the heuristic's, because its
  scores cluster around 0.85-0.95, while the heuristic gives exact header matches 1.00.
- The hybrid curve is approximate: its LLM was only asked about columns below 0.8.

The table is in `eval/results/threshold_sweep.md`. The blind eval is the reminder
that a low silent-error count on familiar headers is not a guarantee.

### Caveats

- **Small samples.** 28 blind columns and 170 mangled columns. "0 silent errors"
  means none seen, not never.
- **The model is pinned** to `claude-opus-5-5` via the CLI. In the mangled runs the
  CLI's usage report also listed `claude-haiku-5-5` for a small call of its own; the
  mapping itself is requested from Opus.
- **LLM output is not deterministic.** A rerun can move a column across the
  threshold.

### Reproduce

```bash
pip install -e ".[dev,eval]"
# raw files go in eval/data/ (not committed):
#   online_retail_II.xlsx            https://archive.ics.uci.edu/dataset/502/online+retail+ii
#   train.csv                        https://www.kaggle.com/competitions/demand-forecasting-kernels-only/data
#   transactions.parquet             retail-churn-model simulator (or set CHURN_TRANSACTIONS)
#   blind/rossmann/{train,store}.csv https://www.kaggle.com/competitions/rossmann-store-sales/data
#   blind/favorita/{train,stores}.csv https://www.kaggle.com/competitions/store-sales-time-series-forecasting/data
python eval/run_eval.py   --backend heuristic --seeds 5      # also: claude-code, hybrid-claude-code
python eval/blind_eval.py --backend heuristic                # also: claude-code, hybrid-claude-code
python eval/threshold_sweep.py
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

Then ask: *"Use the retail-onboarding tools to onboard ~/Downloads/acme_sales.csv"*.
Claude profiles the file, asks you about the uncertain columns, and writes the report.

![Claude Desktop calling the MCP tools on examples/uci_retail_export.csv](docs/claude_desktop_demo.gif)

A real run in Claude Desktop on [`examples/uci_retail_export.csv`](examples/uci_retail_export.csv),
at 2.5x speed. Claude answered in Turkish, the user's language.

- The heuristic mapper was unsure about three columns: `CustomerID` (suggested `store_id`),
  `Price` (suggested `unit_cost`, but the file holds selling prices) and `Fatura_No`.
- Claude asked about each one; all three were left unmapped.
- The quality check found 0 errors and 2 warnings (negative quantities, two
  missing Saturdays). It also flagged that the required `store_id` field was missing.

At the end Claude noticed that the report summary said "8 columns auto-accepted",
although only 4 of them were mapped. The summary now separates the two. Two earlier
label issues, found in a previous run, were fixed before this recording.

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
eval/                   mangle.py, run_eval.py, blind_eval.py, threshold_sweep.py, results/
docs/                   threshold-sweep charts (light and dark)
tests/                  pytest; the LLM is replaced by a fake client, no API key needed
```

CI (GitHub Actions) runs `ruff check`, `ruff format --check` and `pytest` on Python
3.11-3.13.

## Data sources

- **UCI Online Retail II**: Chen, D. (2019). UCI Machine Learning Repository.
  https://doi.org/10.24432/C5CG6D (CC BY 4.0). The 2010-2011 sheet is used.
- **Kaggle** (Store Item Demand Forecasting, Rossmann Store Sales, Store Sales -
  Time Series Forecasting / Corporación Favorita): competition data. Download it
  yourself under Kaggle's terms; it is not redistributed here.
- **Churn simulator**: synthetic multi-brand fashion transactions from the author's
  retail-churn-model project. Brand names are fictional.
