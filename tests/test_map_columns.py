import json

import pytest

from agent.map_columns import HeuristicMapper, LLMMapper, MappingError, name_score
from tests.conftest import TRUTH, FakeClient, llm_reply


def test_heuristic_maps_fixture_correctly(profile):
    proposal = HeuristicMapper().propose(profile)
    assert {m.raw_column: m.target for m in proposal.mappings} == TRUTH
    assert proposal.backend == "heuristic"


def test_name_score_handles_abbreviations_and_turkish():
    assert name_score("Mgz Kodu", ["magaza_kodu"])[0] > 0.8
    assert name_score("qty_sold", ["qty_sold"])[0] == 1.0
    assert name_score("Satış Tutarı", ["satis_tutari"])[0] == 1.0
    assert name_score("Kasiyer", ["kasa", "store"])[0] < 0.5


def test_llm_valid_answer_first_try(profile):
    client = FakeClient([llm_reply()])
    proposal = LLMMapper(client).propose(profile)
    assert {m.raw_column: m.target for m in proposal.mappings} == TRUTH
    assert len(client.calls) == 1
    # the prompt carries the profile and the schema
    sent = client.calls[0][0]["content"]
    assert "SATIS_TUTARI" in sent and "gross_amount" in sent


def test_llm_invented_field_is_retried_then_accepted(profile):
    bad = llm_reply(override={"Kasiyer": {"target": "cashier_id"}})
    client = FakeClient([bad, llm_reply()])
    proposal = LLMMapper(client).propose(profile)
    assert proposal.by_column()["Kasiyer"].target is None
    assert len(client.calls) == 2
    retry = client.calls[1][-1]["content"]
    assert "cashier_id" in retry  # the validator's complaint is fed back


def test_llm_fails_after_one_retry(profile):
    bad = llm_reply(override={"Kasiyer": {"target": "cashier_id"}})
    with pytest.raises(MappingError, match="cashier_id"):
        LLMMapper(FakeClient([bad, bad])).propose(profile)


@pytest.mark.parametrize(
    "reply",
    [
        "not json at all",
        llm_reply(override={"ADET": {"confidence": 1.7}}),
        llm_reply(override={"ADET": {"target": "sku"}}),  # sku used twice
        json.dumps(
            {
                "mappings": [
                    {"raw_column": "TARIH", "target": "date", "confidence": 1, "reason": "x"}
                ]
            }
        ),  # columns missing
    ],
)
def test_llm_rejects_malformed_answers(profile, reply):
    with pytest.raises(MappingError):
        LLMMapper(FakeClient([reply, reply])).propose(profile)
