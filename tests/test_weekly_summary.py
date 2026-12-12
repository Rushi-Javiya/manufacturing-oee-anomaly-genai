import json
from types import SimpleNamespace

import pytest

from mfgkpi import anomaly, summary, weekly


@pytest.fixture(scope="module")
def facts(tables):
    _, events = anomaly.run_detection(tables["sensors"])
    week = weekly.available_weeks(tables["production"])[2]
    return weekly.weekly_facts(
        tables["production"], tables["downtime"], tables["defects"], events, week
    )


class FakeClient:
    """Stands in for anthropic.Anthropic; replays canned replies and records prompts."""

    def __init__(self, *replies, error=None):
        self.replies, self.error, self.calls = list(replies), error, []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        text = self.replies[min(len(self.calls), len(self.replies)) - 1]
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)])


# ---- weekly facts ---------------------------------------------------------


def test_facts_are_json_serialisable_and_complete(facts):
    json.dumps(facts)
    for key in ("plant", "lines", "top_downtime_reasons", "top_defect_types", "anomaly_alerts"):
        assert key in facts
    assert facts["has_prior_week"] and "plant_change_vs_prior_week_pts" in facts


def test_facts_match_oee_module(tables, facts):
    from mfgkpi import oee

    prod = oee.add_week_start(tables["production"])
    wk = prod[prod["week_start"] == facts["week_start"]]
    expected = oee.compute_oee(wk).iloc[0]
    assert facts["plant"]["oee_pct"] == round(expected["oee"] * 100, 1)
    assert facts["plant"]["units_produced"] == int(expected["total_count"])


def test_first_week_has_no_prior_comparison(tables):
    _, events = anomaly.run_detection(tables["sensors"])
    first = weekly.available_weeks(tables["production"])[0]
    f = weekly.weekly_facts(tables["production"], tables["downtime"], tables["defects"], events, first)
    assert not f["has_prior_week"]
    assert "plant_change_vs_prior_week_pts" not in f


def test_unknown_week_raises(tables):
    _, events = anomaly.run_detection(tables["sensors"])
    with pytest.raises(ValueError):
        weekly.weekly_facts(
            tables["production"], tables["downtime"], tables["defects"], events, "2020-01-06"
        )


def test_ground_truth_faults_are_not_in_facts(facts):
    assert "fault" not in json.dumps(facts).lower()


# ---- grounding check ------------------------------------------------------


def test_numbers_in_handles_separators_and_decimals():
    assert numbers_equal(summary.numbers_in("OEE 68.3% and 41,251 units on Line-2"), [68.3, 41251, 2])


def numbers_equal(a, b):
    return sorted(a) == sorted(float(x) for x in b)


def test_grounding_accepts_quoted_numbers(facts):
    text = f"OEE was {facts['plant']['oee_pct']}% across {facts['plant']['units_produced']} units."
    assert summary.check_grounding(text, facts).ok


def test_grounding_rejects_invented_numbers(facts):
    report = summary.check_grounding("OEE was 99.9% and downtime fell 77 points.", facts)
    assert not report.ok
    assert 99.9 in report.ungrounded and 77.0 in report.ungrounded


def test_grounding_ignores_sign(facts):
    delta = abs(facts["plant_change_vs_prior_week_pts"]["oee"])
    assert summary.check_grounding(f"OEE moved {delta} points.", facts).ok


# ---- template -------------------------------------------------------------


def test_template_is_grounded_for_every_week(tables):
    _, events = anomaly.run_detection(tables["sensors"])
    for w in weekly.available_weeks(tables["production"]):
        f = weekly.weekly_facts(tables["production"], tables["downtime"], tables["defects"], events, w)
        text = summary.template_summary(f)
        assert summary.check_grounding(text, f).ok, (w, text)


# ---- generate_summary -----------------------------------------------------


def test_auto_without_key_uses_template(facts, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = summary.generate_summary(facts)
    assert r.provider == "template" and r.grounded and "ANTHROPIC_API_KEY" in r.note


def test_llm_reply_passing_check_is_returned(facts):
    good = f"Plant OEE was {facts['plant']['oee_pct']}% this week."
    client = FakeClient(good)
    r = summary.generate_summary(facts, client=client)
    assert (r.provider, r.text, r.attempts, r.grounded) == ("anthropic", good, 1, True)
    sent = client.calls[0]
    assert sent["system"] == summary.SYSTEM_PROMPT
    assert json.dumps(facts, indent=2) in sent["messages"][0]["content"]


def test_hallucinated_number_triggers_retry_with_feedback(facts):
    bad = "Plant OEE was 91.7% this week."
    good = f"Plant OEE was {facts['plant']['oee_pct']}% this week."
    client = FakeClient(bad, good)
    r = summary.generate_summary(facts, client=client)
    assert r.provider == "anthropic" and r.attempts == 2 and r.text == good
    assert "91.7" in client.calls[1]["messages"][0]["content"]


def test_persistent_hallucination_falls_back_to_template(facts):
    client = FakeClient("OEE hit 91.7%.", "OEE hit 91.7% again.")
    r = summary.generate_summary(facts, client=client)
    assert r.provider == "template" and r.grounded
    assert "number check" in r.note and len(client.calls) == 2


def test_api_error_falls_back_instead_of_raising(facts):
    r = summary.generate_summary(facts, client=FakeClient(error=RuntimeError("boom")))
    assert r.provider == "template" and "boom" in r.note


def test_template_provider_never_calls_llm(facts):
    client = FakeClient("should not be used")
    r = summary.generate_summary(facts, provider="template", client=client)
    assert r.provider == "template" and client.calls == []


def test_unknown_provider_rejected(facts):
    with pytest.raises(ValueError):
        summary.generate_summary(facts, provider="gpt")
