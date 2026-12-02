---
name: retail-onboarding
description: Onboard a new retailer's sales/stock export onto the canonical retail schema - profile the file, map its columns with a human approving uncertain ones, run data-quality checks, and produce a cleaned parquet plus a Markdown report with questions for the retailer. Use when someone hands over a raw CSV/Excel sales file from a retailer's own system and asks to "onboard", "map", "check" or "clean" it.
---

# Retail data onboarding

## When to use

- A retailer has sent sales, returns or stock files exported from their own ERP/POS,
  with their own column names, date formats and decimal separators.
- Someone needs to know what the file contains, how it maps to the canonical schema
  (`schema/canonical.yaml`, 12 fields), what is wrong with it, and what to ask the
  retailer before the data can be used.

Do not use it for files that are already in the canonical schema, or for modelling or
forecasting work on clean data.

## Steps

1. **Profile** the file and look at the result before anything else.
   `onboard profile FILE`  (MCP: `profile_file`)
2. **Propose a mapping.** The default mapper needs no API key; an LLM mapper can be
   used when available.
   `onboard run FILE --yes` writes `mapping.yaml` with confident mappings accepted and
   the rest left `pending`. (MCP: `propose_mapping`)
3. **Human review - required.** Every mapping below the threshold (default 0.8) must
   be decided by a person, not by the assistant.
   - Terminal: `onboard run FILE` asks for each one: accept / reject / choose / skip.
   - Chat (MCP): show the user each `needs_review` column with its samples, suggestion,
     reason and score; record only the answers they give with `save_decisions`.
   Decisions are stored in `mapping.yaml` per header layout, so the same layout is not
   asked again next month.
4. **Validate.** `validate_dataset` / part of `onboard run`. Pass the retailer's store
   master with `--stores` so unknown store ids are caught.
5. **Report.** `onboard run` (MCP: `generate_report`) writes
   `out/<file>.parquet` and `out/<file>_onboarding_report.md`.
6. **Send the questions.** The report's "Questions for the retailer" section is the
   email to the retailer: pending columns, missing required fields, ambiguous date
   formats and every data-quality finding.

## Commands

```bash
pip install -e ".[mcp]"
onboard profile data/acme_sales.csv
onboard run data/acme_sales.csv                       # interactive review
onboard run data/acme_sales.csv --yes                 # silent: confident only
onboard run data/acme_sales.csv --backend claude-code # LLM via local Claude Code
onboard run data/acme_sales.csv --stores data/acme_stores.csv --date-min 2023-01-01
python mcp_server.py                                  # MCP server (stdio)
```

Exit code is 1 when an error-severity finding exists, so the command can gate a
pipeline.

## Rules

- Never map to a field that is not in `schema/canonical.yaml`; unmapped is a valid answer.
- Never resolve a pending column without the user's answer.
- Never drop rows while cleaning; unparseable values become null and are reported.
