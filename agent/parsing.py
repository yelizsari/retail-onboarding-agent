"""Format detection and parsing for raw retailer values.

Everything is read as text first so that the raw format (decimal separator, date
layout, leading zeros) can be detected before any conversion happens.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime

import pandas as pd

TRUTHY = {"1", "true", "t", "y", "yes", "e", "evet", "x"}
FALSY = {"0", "false", "f", "n", "no", "h", "hayir", "hayır", ""}

DATE_FORMATS = [
    "%Y-%m-%d",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%d.%m.%Y",
    "%d.%m.%Y %H:%M",
    "%d.%m.%Y %H:%M:%S",
    "%d/%m/%Y",
    "%d/%m/%Y %H:%M",
    "%m/%d/%Y",
    "%m/%d/%Y %H:%M",
    "%Y/%m/%d",
    "%d-%m-%Y",
    "%Y%m%d",
]

_NUM_CHARS = re.compile(r"^[+-]?[\d.,\s]+$")
_CURRENCY = re.compile(r"[₺$€£]|\b(?:TL|TRY|USD|EUR|GBP)\b", re.IGNORECASE)
_THOUSANDS_COMMA = re.compile(r"^[+-]?\d{1,3}(,\d{3})+$")
_THOUSANDS_DOT = re.compile(r"^[+-]?\d{1,3}(\.\d{3})+$")


def normalize_name(name: str) -> str:
    """Lower-case, strip Turkish diacritics and punctuation: 'Satış Tutarı' -> 'satis_tutari'."""
    s = str(name).replace("ı", "i").replace("İ", "i")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    # split camelCase before lower-casing: NetTutar -> net_tutar
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", s).lower()
    s = re.sub(r"[^a-z0-9]+", "_", s)
    return s.strip("_")


def _non_null(values: pd.Series) -> pd.Series:
    s = values.dropna().astype(str).str.strip()
    return s[s != ""]


# --------------------------------------------------------------------------- numbers


def detect_number_format(values: pd.Series) -> str | None:
    """Return 'dot' (1,234.56), 'comma' (1.234,56) or None if values are not numeric."""
    s = _non_null(values).str.replace(_CURRENCY, "", regex=True).str.strip()
    if s.empty or not s.str.match(_NUM_CHARS).all():
        return None
    has_dot = s.str.contains(".", regex=False)
    has_comma = s.str.contains(",", regex=False)
    both = s[has_dot & has_comma]
    if not both.empty:
        # whichever separator comes last is the decimal separator
        comma_last = (both.str.rfind(",") > both.str.rfind(".")).mean()
        return "comma" if comma_last >= 0.5 else "dot"
    if has_comma.any():
        return "dot" if s[has_comma].str.match(_THOUSANDS_COMMA).all() else "comma"
    if has_dot.any() and s[has_dot].str.match(_THOUSANDS_DOT).all():
        # every dotted value looks like 1.234 / 12.345.678 -> Turkish thousands
        return "comma"
    return "dot"


def parse_number(values: pd.Series, fmt: str | None = None) -> pd.Series:
    """Parse text to float. Unparseable -> NaN."""
    fmt = fmt or detect_number_format(values) or "dot"
    s = values.astype("string").str.replace(_CURRENCY, "", regex=True).str.replace(" ", "")
    if fmt == "comma":
        s = s.str.replace(".", "", regex=False).str.replace(",", ".", regex=False)
    else:
        s = s.str.replace(",", "", regex=False)
    return pd.to_numeric(s, errors="coerce").astype("float64")


# --------------------------------------------------------------------------- dates


def detect_date_format(values: pd.Series, sample: int = 500) -> tuple[str | None, list[str]]:
    """Return (best format, all formats that parse >=95% of a sample).

    More than one candidate means the column is ambiguous (e.g. 03/04/2024 could be
    day-first or month-first); the caller should surface that as a question.
    """
    s = _non_null(values)
    if s.empty:
        return None, []
    s = s.head(sample) if len(s) <= sample else s.sample(sample, random_state=0)
    candidates = []
    for fmt in DATE_FORMATS:
        parsed = pd.to_datetime(s, format=fmt, errors="coerce")
        ok = parsed.notna().mean()
        if ok >= 0.95:
            years = parsed.dropna().dt.year
            if years.between(1990, 2100).mean() >= 0.95:
                candidates.append((ok, fmt))
    if not candidates:
        return None, []
    candidates.sort(key=lambda x: -x[0])
    best_rate = candidates[0][0]
    tied = [f for r, f in candidates if r == best_rate]
    return tied[0], tied


def parse_date(values: pd.Series, fmt: str | None) -> pd.Series:
    if fmt is None:
        return pd.to_datetime(values, errors="coerce").dt.normalize()
    return pd.to_datetime(values.astype("string"), format=fmt, errors="coerce").dt.normalize()


# --------------------------------------------------------------------------- booleans


def is_boolean(values: pd.Series) -> bool:
    s = _non_null(values).str.lower()
    return not s.empty and s.nunique() <= 2 and s.isin(TRUTHY | FALSY).all()


def parse_bool(values: pd.Series) -> pd.Series:
    s = values.astype("string").str.strip().str.lower().fillna("")
    out = pd.Series(pd.NA, index=values.index, dtype="boolean")
    out[s.isin(TRUTHY)] = True
    out[s.isin(FALSY)] = False
    return out


def today() -> datetime:
    return datetime.now()
