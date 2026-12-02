"""Propose a mapping from raw columns to canonical fields.

Three interchangeable backends, all returning a validated `MappingProposal`:

- `HeuristicMapper`  - header synonyms + abbreviation matching + value/type checks.
                       No network, deterministic; the default and the eval baseline.
- `LLMMapper(ClaudeCodeClient())` - uses the local `claude` CLI (your Claude
                       subscription, no API key).
- `LLMMapper(AnthropicClient())`  - uses the Anthropic API (needs credentials).

LLM output is validated with pydantic. An invalid answer is retried once with the
validation error, then `MappingError` is raised. Targets outside the canonical schema
are rejected, so the model cannot invent fields.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from difflib import SequenceMatcher
from typing import Any, Protocol

from pydantic import BaseModel, Field, ValidationError, ValidationInfo, model_validator

from agent import prompts
from agent.parsing import normalize_name
from agent.schema import CanonicalSchema, default_schema

DEFAULT_MODEL = "claude-opus-5-5"


class MappingError(RuntimeError):
    """The mapper could not produce a valid mapping."""


# --------------------------------------------------------------------------- models


class ColumnMapping(BaseModel):
    raw_column: str
    target: str | None
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str


class MappingProposal(BaseModel):
    mappings: list[ColumnMapping]
    backend: str = "unknown"
    model: str | None = None  # model that actually served the LLM call(s), if any
    llm_calls: int = 0

    @model_validator(mode="after")
    def _check(self, info: ValidationInfo) -> MappingProposal:
        ctx = info.context or {}
        fields: set[str] | None = ctx.get("fields")
        columns: list[str] | None = ctx.get("columns")
        if fields is not None:
            bad = [
                m.target for m in self.mappings if m.target is not None and m.target not in fields
            ]
            if bad:
                raise ValueError(
                    f"targets not in canonical schema or already taken: {bad}; allowed: {sorted(fields)}"
                )
        targets = [m.target for m in self.mappings if m.target is not None]
        dupes = sorted({t for t in targets if targets.count(t) > 1})
        if dupes:
            raise ValueError(f"canonical fields used by more than one column: {dupes}")
        if columns is not None:
            got = [m.raw_column for m in self.mappings]
            missing = [c for c in columns if c not in got]
            extra = [c for c in got if c not in columns]
            repeated = sorted({c for c in got if got.count(c) > 1})
            if missing or extra or repeated:
                raise ValueError(
                    f"raw_column set mismatch: missing={missing} unknown={extra} repeated={repeated}"
                )
        return self

    def by_column(self) -> dict[str, ColumnMapping]:
        return {m.raw_column: m for m in self.mappings}


def validate_proposal(
    data: Any,
    columns: list[str],
    schema: CanonicalSchema,
    backend: str,
    fields: set[str] | None = None,
) -> MappingProposal:
    """Validate against the schema (or a subset of its fields, for partial proposals)."""
    if isinstance(data, dict):
        data = {**data, "backend": backend}
    allowed = set(schema.field_names) if fields is None else fields
    return MappingProposal.model_validate(data, context={"fields": allowed, "columns": columns})


class Mapper(Protocol):
    name: str

    def propose(self, profile: dict[str, Any], schema: CanonicalSchema) -> MappingProposal: ...


# --------------------------------------------------------------------------- heuristic


def _subsequence(short: str, long: str) -> bool:
    it = iter(long)
    return all(ch in it for ch in short)


def _token_match(a: str, b: str) -> float:
    """How well raw token `a` matches synonym token `b` (handles abbreviations)."""
    if a == b:
        return 1.0
    if len(a) >= 2 and a[0] == b[0] and len(a) < len(b) and _subsequence(a, b):
        return 0.85  # mgz -> magaza, qty -> quantity, sls -> sales
    if len(a) >= 4 and len(b) >= 4 and (a.startswith(b) or b.startswith(a)):
        return 0.8  # tutari -> tutar, adedi -> adet handled by ratio below
    r = SequenceMatcher(None, a, b).ratio()
    return r if r >= 0.75 else 0.0


def name_score(raw: str, synonyms: list[str]) -> tuple[float, str | None]:
    n = normalize_name(raw)
    if not n:
        return 0.0, None
    raw_tokens = n.split("_")
    best, best_syn = 0.0, None
    for syn in synonyms:
        s = normalize_name(syn)
        if n == s or n.replace("_", "") == s.replace("_", ""):
            return 1.0, syn
        syn_tokens = s.split("_")
        # every synonym token must be covered by some raw token, and vice versa
        fwd = [max(_token_match(rt, st) for rt in raw_tokens) for st in syn_tokens]
        back = [max(_token_match(rt, st) for st in syn_tokens) for rt in raw_tokens]
        cover = min(sum(fwd) / len(fwd), sum(back) / len(back))
        partial = 0.6 * (sum(fwd) / len(fwd)) if all(f > 0 for f in fwd) else 0.0
        score = max(0.95 * cover, partial)
        if score > best:
            best, best_syn = score, syn
    return best, best_syn


_TYPE_FIT = {
    "date": {"date": 1.0},
    "number": {"number": 1.0, "integer": 1.0},
    "boolean": {"boolean": 1.0},
    "string": {"string": 1.0, "integer": 0.9, "empty": 0.3},
}


def type_fit(field_name: str, field_type: str, col: dict[str, Any], n_rows: int) -> float:
    fit = _TYPE_FIT[field_type].get(col["inferred_type"], 0.0)
    if (
        field_type == "boolean"
        and col["inferred_type"] in {"integer", "string"}
        and col["n_unique"] <= 2
    ):
        fit = 0.6
    if fit == 0.0:
        return 0.0
    nu, rows = col["n_unique"], max(n_rows, 1)
    if field_name == "category" and nu > max(500, 0.5 * rows):
        fit *= 0.4  # far too many distinct values for a category
    if field_name == "product_name" and col.get("mean_length", 0) < 6:
        fit *= 0.6  # names are usually longer than codes
    if (
        field_name in {"sku", "store_id"}
        and col["inferred_type"] == "string"
        and col.get("mean_length", 0) > 25
    ):
        fit *= 0.5  # long free text is not an id
    if field_name == "qty" and col["inferred_type"] == "number":
        fit *= 0.85
    return fit


class HeuristicMapper:
    """Deterministic baseline: synonym/abbreviation header match weighted by type fit."""

    name = "heuristic"
    min_score = 0.35

    def propose(
        self, profile: dict[str, Any], schema: CanonicalSchema | None = None
    ) -> MappingProposal:
        schema = schema or default_schema()
        n_rows = profile["n_rows"]
        cols = profile["columns"]
        date_cols = [c for c in cols if c["inferred_type"] == "date"]

        cands: list[tuple[float, str, str, str]] = []
        for col in cols:
            for fname, f in schema.fields.items():
                fit = type_fit(fname, f.type, col, n_rows)
                if fit == 0.0:
                    continue
                ns, syn = name_score(col["name"], [fname, *f.synonyms.all()])
                score = (0.75 * ns + 0.25) * fit if ns > 0 else 0.0
                why = f"header '{col['name']}' ~ '{syn}' ({ns:.2f}), type {col['inferred_type']} fits {f.type}"
                if ns == 0 and fname == "date" and len(date_cols) == 1:
                    score, why = 0.6, f"only date-typed column (format {col['date_format']})"
                if score > 0:
                    cands.append((round(min(score, 1.0), 3), col["name"], fname, why))

        cands.sort(key=lambda x: -x[0])
        used_cols: dict[str, ColumnMapping] = {}
        used_fields: set[str] = set()
        for score, cname, fname, why in cands:
            if score < self.min_score or cname in used_cols or fname in used_fields:
                continue
            used_cols[cname] = ColumnMapping(
                raw_column=cname, target=fname, confidence=score, reason=why
            )
            used_fields.add(fname)

        mappings = []
        for col in cols:
            m = used_cols.get(col["name"])
            if m is None:
                # how sure are we that it maps to nothing? best rejected candidate decides
                best = max((s for s, c, *_ in cands if c == col["name"]), default=0.0)
                m = ColumnMapping(
                    raw_column=col["name"],
                    target=None,
                    confidence=round(1.0 - best, 3),
                    reason="no canonical field matches header and type"
                    if best == 0
                    else f"best candidate scored {best:.2f} or its field was taken",
                )
            mappings.append(m)
        return validate_proposal(
            {"mappings": [m.model_dump() for m in mappings]},
            [c["name"] for c in cols],
            schema,
            self.name,
        )


# --------------------------------------------------------------------------- LLM


class LLMClient(Protocol):
    name: str

    def complete(self, system: str, messages: list[dict[str, str]]) -> str: ...


class AnthropicClient:
    """Anthropic Messages API. Credentials come from the environment / `ant auth login`."""

    name = "anthropic"

    def __init__(self, model: str = DEFAULT_MODEL, client: Any = None):
        import anthropic

        self.model = model
        self.served_model: str | None = None
        self.client = client or anthropic.Anthropic()

    def complete(self, system: str, messages: list[dict[str, str]]) -> str:
        resp = self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            system=system,
            messages=messages,
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if resp.stop_reason == "refusal":
            raise MappingError("model refused the mapping request")
        self.served_model = resp.model
        return "".join(b.text for b in resp.content if b.type == "text")


class ClaudeCodeClient:
    """Runs the local `claude` CLI in print mode: uses your Claude subscription, no API key."""

    name = "claude-code"

    def __init__(self, model: str = DEFAULT_MODEL, timeout: int = 300, binary: str = "claude"):
        self.model, self.timeout, self.binary = model, timeout, binary
        self.served_model: str | None = None

    def complete(self, system: str, messages: list[dict[str, str]]) -> str:
        if shutil.which(self.binary) is None:
            raise MappingError("`claude` CLI not found on PATH")
        # The CLI takes one prompt; earlier turns are replayed as a transcript.
        parts = []
        for m in messages:
            tag = "PREVIOUS ANSWER" if m["role"] == "assistant" else "REQUEST"
            parts.append(f"### {tag}\n{m['content']}")
        cmd = [
            self.binary, "-p", "\n\n".join(parts),
            "--output-format", "json",
            "--system-prompt", system,
            "--tools", "",
            "--setting-sources", "",
            "--no-session-persistence",
            "--model", self.model,
        ]  # fmt: skip
        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
        with tempfile.TemporaryDirectory() as cwd:  # no project CLAUDE.md leaks in
            out = subprocess.run(
                cmd, capture_output=True, text=True, timeout=self.timeout, cwd=cwd, env=env
            )
        try:
            payload = json.loads(out.stdout)
        except json.JSONDecodeError:
            raise MappingError(
                f"claude CLI failed (exit {out.returncode}): {(out.stderr or out.stdout).strip()[:500]}"
            ) from None
        if payload.get("is_error"):
            raise MappingError(f"claude CLI error: {payload.get('result')}")
        # the CLI may also report small housekeeping calls on another model; record the
        # requested model when it was used, otherwise everything the CLI reported
        used = list(payload.get("modelUsage") or {})
        self.served_model = self.model if self.model in used else (",".join(used) or self.model)
        return payload["result"]


_JSON_OBJ = re.compile(r"\{.*\}", re.DOTALL)


def _extract_json(text: str) -> Any:
    m = _JSON_OBJ.search(text)
    if not m:
        raise ValueError("no JSON object found in model output")
    return json.loads(m.group(0))


class LLMMapper:
    def __init__(self, client: LLMClient, max_attempts: int = 2):
        self.client = client
        self.max_attempts = max_attempts
        self.name = client.name

    def propose(
        self,
        profile: dict[str, Any],
        schema: CanonicalSchema | None = None,
        taken: dict[str, str] | None = None,
    ) -> MappingProposal:
        """Map every column in `profile`. `taken` ({field: raw column}) lists fields that
        are already decided elsewhere and must not be used again."""
        schema = schema or default_schema()
        taken = taken or {}
        columns = [c["name"] for c in profile["columns"]]
        fields = set(schema.field_names) - set(taken)
        messages = [
            {"role": "user", "content": prompts.mapping_user_message(profile, schema, taken)}
        ]
        last_error = ""
        for attempt in range(1, self.max_attempts + 1):
            text = self.client.complete(prompts.MAPPING_SYSTEM, messages)
            try:
                proposal = validate_proposal(
                    _extract_json(text), columns, schema, self.name, fields
                )
            except ValidationError as e:
                last_error = "; ".join(err["msg"] for err in e.errors())
            except ValueError as e:  # malformed / missing JSON
                last_error = str(e)
            else:
                proposal.llm_calls = attempt
                proposal.model = getattr(self.client, "served_model", None)
                return proposal
            messages += [
                {"role": "assistant", "content": text},
                {"role": "user", "content": prompts.retry_message(last_error)},
            ]
        raise MappingError(f"invalid mapping after {self.max_attempts} attempts: {last_error}")


class HybridMapper:
    """Heuristic first; the LLM sees only the columns the heuristic is unsure about.

    Confident heuristic mappings (>= threshold) are kept as they are and their fields
    are marked as taken, so the LLM cannot reuse them. If the heuristic is confident
    about every column, no LLM call is made at all.
    """

    def __init__(self, llm: LLMMapper, threshold: float = 0.8):
        self.llm, self.threshold = llm, threshold
        self.name = f"hybrid({llm.name})"

    def propose(
        self, profile: dict[str, Any], schema: CanonicalSchema | None = None
    ) -> MappingProposal:
        schema = schema or default_schema()
        base = HeuristicMapper().propose(profile, schema)
        sure = {m.raw_column: m for m in base.mappings if m.confidence >= self.threshold}
        unsure = [c for c in profile["columns"] if c["name"] not in sure]
        if not unsure:
            return base.model_copy(update={"backend": self.name})
        taken = {m.target: m.raw_column for m in sure.values() if m.target}
        sub = self.llm.propose({**profile, "columns": unsure}, schema, taken)
        from_llm = sub.by_column()
        merged = [sure.get(c["name"]) or from_llm[c["name"]] for c in profile["columns"]]
        return validate_proposal(
            {"mappings": [m.model_dump() for m in merged]},
            [c["name"] for c in profile["columns"]],
            schema,
            self.name,
        ).model_copy(update={"model": sub.model, "llm_calls": sub.llm_calls})


BACKENDS = ("heuristic", "claude-code", "anthropic", "hybrid-claude-code", "hybrid-anthropic")


def get_mapper(
    backend: str = "heuristic", model: str | None = None, threshold: float = 0.8
) -> Mapper:
    if backend == "heuristic":
        return HeuristicMapper()
    if backend.startswith("hybrid-"):
        return HybridMapper(get_mapper(backend.removeprefix("hybrid-"), model), threshold)
    if backend == "claude-code":
        return LLMMapper(ClaudeCodeClient(model=model or DEFAULT_MODEL))
    if backend == "anthropic":
        return LLMMapper(AnthropicClient(model=model or DEFAULT_MODEL))
    raise ValueError(f"unknown backend {backend!r}; use one of {', '.join(BACKENDS)}")


def propose_mapping(
    profile: dict[str, Any],
    backend: str = "heuristic",
    model: str | None = None,
    threshold: float = 0.8,
) -> MappingProposal:
    return get_mapper(backend, model, threshold).propose(profile, default_schema())
