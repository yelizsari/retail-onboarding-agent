"""Load and validate schema/canonical.yaml."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schema" / "canonical.yaml"
MAX_FIELDS = 12


class Synonyms(BaseModel):
    en: list[str] = Field(default_factory=list)
    tr: list[str] = Field(default_factory=list)

    def all(self) -> list[str]:
        return self.en + self.tr


class FieldSpec(BaseModel):
    type: Literal["string", "number", "date", "boolean"]
    required: bool
    format: str
    description: str
    unit: str | None = None
    synonyms: Synonyms


class DatasetSpec(BaseModel):
    grain: str
    primary_key: list[str]


class CanonicalSchema(BaseModel):
    version: int
    dataset: DatasetSpec
    fields: dict[str, FieldSpec]

    @model_validator(mode="after")
    def _check(self) -> CanonicalSchema:
        if len(self.fields) > MAX_FIELDS:
            raise ValueError(f"canonical schema has {len(self.fields)} fields; max is {MAX_FIELDS}")
        unknown = set(self.dataset.primary_key) - set(self.fields)
        if unknown:
            raise ValueError(f"primary_key references unknown fields: {sorted(unknown)}")
        return self

    @property
    def field_names(self) -> list[str]:
        return list(self.fields)

    @property
    def required_fields(self) -> list[str]:
        return [n for n, f in self.fields.items() if f.required]


def load_schema(path: Path | str = SCHEMA_PATH) -> CanonicalSchema:
    with open(path, encoding="utf-8") as fh:
        return CanonicalSchema.model_validate(yaml.safe_load(fh))


@lru_cache(maxsize=1)
def default_schema() -> CanonicalSchema:
    return load_schema()
