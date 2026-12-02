"""All LLM prompt text lives here, so it can be read and reviewed in one place."""

from __future__ import annotations

import json
from typing import Any

from agent.schema import CanonicalSchema

MAPPING_SYSTEM = """\
You map the columns of a retailer's raw sales file onto a fixed canonical retail schema.

Rules:
1. The ONLY valid targets are the canonical field names listed in the schema, or null.
   Never invent, rename or pluralise a field. If nothing fits, use null.
2. Each canonical field can be the target of at most one raw column. Each raw column
   appears exactly once in your answer.
3. Judge by header AND values. Headers may be Turkish, abbreviated, camelCase or
   meaningless; sample values, inferred type, cardinality and min/max usually decide.
4. unit_cost is the purchase cost per unit. A selling unit price is NOT unit_cost;
   map it to null.
5. confidence is your probability (0.0-1.0) that the mapping is correct. Use values
   below 0.8 whenever a careful analyst would want to double-check with the retailer
   (e.g. gross vs net is unclear, a column could be either qty or an amount, an id
   could be a store or a customer).
6. reason is one short sentence citing the evidence (header, values, type).

Answer with a single JSON object and nothing else:
{"mappings": [{"raw_column": "...", "target": "<canonical field or null>",
               "confidence": 0.0, "reason": "..."}]}
"""


def _schema_for_prompt(schema: CanonicalSchema) -> list[dict[str, Any]]:
    return [
        {
            "field": name,
            "type": f.type,
            "required": f.required,
            "description": f.description,
            "format": f.format,
            **({"unit": f.unit} if f.unit else {}),
            "example_headers": f.synonyms.all()[:12],
        }
        for name, f in schema.fields.items()
    ]


def _profile_for_prompt(profile: dict[str, Any]) -> list[dict[str, Any]]:
    keep = (
        "name",
        "inferred_type",
        "null_rate",
        "n_unique",
        "min",
        "max",
        "samples",
        "date_format",
        "number_format",
        "mean_length",
    )
    return [{k: c.get(k) for k in keep} for c in profile["columns"]]


def mapping_user_message(
    profile: dict[str, Any], schema: CanonicalSchema, taken: dict[str, str] | None = None
) -> str:
    msg = (
        "Canonical schema:\n"
        + json.dumps(_schema_for_prompt(schema), ensure_ascii=False, indent=1)
        + f"\n\nRaw file profile ({profile['n_rows']} rows):\n"
        + json.dumps(_profile_for_prompt(profile), ensure_ascii=False, indent=1, default=str)
    )
    if taken:
        msg += (
            "\n\nThese canonical fields are already mapped from other columns of the same "
            "file and are NOT available: "
            + json.dumps(taken, ensure_ascii=False)
            + ". Only the columns listed above need a decision."
        )
    return msg + "\n\nReturn the JSON mapping for every raw column listed above."


def retry_message(error: str) -> str:
    return (
        f"Your previous answer was rejected by the validator: {error}\n"
        "Return the corrected JSON object only, following every rule."
    )
