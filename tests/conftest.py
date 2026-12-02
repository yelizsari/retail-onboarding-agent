import json
from pathlib import Path

import pytest

from agent.profile import profile_file

FIXTURE = Path(__file__).parent / "fixtures" / "messy_sales.csv"

TRUTH = {
    "TARIH": "date",
    "Mgz Kodu": "store_id",
    "Magaza Adi": "store_name",
    "URUN_KODU": "sku",
    "Urun Tanimi": "product_name",
    "Reyon": "category",
    "ADET": "qty",
    "SATIS_TUTARI": "gross_amount",
    "NetTutar": "net_amount",
    "Kampanya": "promo_flag",
    "Iade": "return_flag",
    "Kasiyer": None,
}


class FakeClient:
    """Stands in for the LLM: returns scripted replies and records what it was sent."""

    name = "fake"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def complete(self, system, messages):
        self.calls.append([dict(m) for m in messages])
        return self.replies.pop(0)


def llm_reply(truth=TRUTH, confidence=0.9, override=None):
    mappings = [
        {"raw_column": c, "target": t, "confidence": confidence, "reason": "test"}
        for c, t in truth.items()
    ]
    for m in mappings:
        m.update((override or {}).get(m["raw_column"], {}))
    return "Here you go:\n" + json.dumps({"mappings": mappings})


@pytest.fixture
def fixture_path():
    return FIXTURE


@pytest.fixture
def profile():
    return profile_file(FIXTURE)
