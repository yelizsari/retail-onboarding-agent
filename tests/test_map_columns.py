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


def test_hybrid_asks_llm_only_about_unsure_columns(profile):
    from agent.map_columns import HybridMapper

    # heuristic is unsure only about 'Urun Tanimi' (0.61) on the fixture
    reply = json.dumps(
        {"mappings": [{"raw_column": "Urun Tanimi", "target": "product_name",
                       "confidence": 0.95, "reason": "product description"}]}
    )  # fmt: skip
    client = FakeClient([reply])
    proposal = HybridMapper(LLMMapper(client), threshold=0.8).propose(profile)
    assert {m.raw_column: m.target for m in proposal.mappings} == TRUTH
    assert proposal.llm_calls == 1
    sent = client.calls[0][0]["content"]
    assert '"Urun Tanimi"' in sent and '"name": "ADET"' not in sent
    assert "NOT available" in sent and '"qty": "ADET"' in sent


def test_hybrid_rejects_llm_reusing_taken_field(profile):
    from agent.map_columns import HybridMapper

    bad = json.dumps({"mappings": [{"raw_column": "Urun Tanimi", "target": "sku",
                                    "confidence": 0.9, "reason": "x"}]})  # fmt: skip
    with pytest.raises(MappingError, match="not in canonical schema"):
        HybridMapper(LLMMapper(FakeClient([bad, bad]))).propose(profile)


def test_hybrid_skips_llm_when_heuristic_is_sure(profile):
    from agent.map_columns import HybridMapper

    client = FakeClient([])
    proposal = HybridMapper(LLMMapper(client), threshold=0.6).propose(profile)
    assert client.calls == [] and proposal.llm_calls == 0
