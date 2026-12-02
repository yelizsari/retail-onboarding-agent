import yaml

from agent.map_columns import LLMMapper
from agent.review import review
from tests.conftest import FakeClient, llm_reply

LOW = {
    "Urun Tanimi": {"confidence": 0.55},
    "NetTutar": {"confidence": 0.6},
    "Kasiyer": {"confidence": 0.4, "target": "store_name"},  # wrong and unsure
    "Magaza Adi": {"target": None, "confidence": 0.5},
}


def _proposal(profile):
    return LLMMapper(FakeClient([llm_reply(override=LOW)])).propose(profile)


class Script:
    def __init__(self, answers):
        self.answers = list(answers)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.answers.pop(0)


def test_yes_mode_accepts_only_confident(profile, tmp_path):
    out = []
    final = review(_proposal(profile), profile, tmp_path / "m.yaml", auto_yes=True, say=out.append)
    assert sorted(final.pending()) == sorted(LOW)
    applied = final.applied()
    assert "Urun Tanimi" not in applied and applied["TARIH"] == "date"
    assert not any("[a]ccept" in line for line in out)


def test_interactive_accept_reject_choose_skip(profile, tmp_path):
    path = tmp_path / "m.yaml"
    # order of pending columns follows the file: Magaza Adi, Urun Tanimi, NetTutar, Kasiyer
    ask = Script(["c", "store_name", "a", "s", "r"])
    lines = []
    final = review(_proposal(profile), profile, path, ask=ask, say=lines.append)
    d = final.columns
    assert d["Magaza Adi"].status == "overridden" and d["Magaza Adi"].target == "store_name"
    assert d["Urun Tanimi"].status == "approved" and d["Urun Tanimi"].target == "product_name"
    assert d["NetTutar"].status == "pending"
    assert d["Kasiyer"].status == "rejected" and d["Kasiyer"].target is None
    assert any("Siyah Tisort" in line for line in lines)  # samples shown

    saved = yaml.safe_load(path.read_text())
    assert saved["layouts"][profile["signature"]]["columns"]["Kasiyer"]["status"] == "rejected"

    # second run: only the skipped column is asked again
    ask2 = Script(["a"])
    final2 = review(_proposal(profile), profile, path, ask=ask2, say=lambda s: None)
    assert len(ask2.prompts) == 1
    assert final2.columns["NetTutar"].status == "approved"

    # third run: nothing pending, nothing asked
    ask3 = Script([])
    final3 = review(_proposal(profile), profile, path, ask=ask3, say=lambda s: None)
    assert final3.reused and ask3.prompts == []


def test_cannot_choose_taken_field(profile, tmp_path):
    # 'sku' is already used by URUN_KODU, so the first choice is refused
    ask = Script(["c", "sku", "c", "store_name", "a", "a", "r"])
    lines = []
    final = review(_proposal(profile), profile, tmp_path / "m.yaml", ask=ask, say=lines.append)
    assert any("already used" in line for line in lines)
    assert final.columns["Magaza Adi"].target == "store_name"
