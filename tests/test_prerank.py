"""The zero-cost pre-rank: which listed jobs are worth reading in full."""
import pytest

from jobpilot import prerank


PROFILES = [
    {"name": "Supply Chain Analyst", "keywords": "supply chain, logistics, SAP, forecasting"},
    {"name": "Operations Analyst", "keywords": "operations, reporting, Power BI, SQL"},
]


def card(job_id, title, days=None, flags=(), company="Acme"):
    return {"job_id": job_id, "title": title, "company": company, "location": "Berlin",
            "posted_days": days, "flags": list(flags)}


def test_title_that_matches_a_profile_beats_an_unrelated_one():
    assert prerank.title_score("Supply Chain Analyst (m/w/d)", PROFILES) > prerank.title_score("Gardener", PROFILES) == 0
    assert prerank.title_score("Operations Analyst Reporting", PROFILES) > prerank.title_score("Logistics Intern", PROFILES) > 0


def test_fuzzy_match_across_languages_and_joined_words():
    profiles = [{"name": "Logistics Planner", "keywords": ""}, {"name": "Workflow Analyst", "keywords": ""}]
    assert prerank.title_score("Logistik Disponent (m/w/d)", profiles) > 0             # logistik ~ logistics
    assert prerank.title_score("Work Flow Engineer", profiles) > 0                     # work flow ~ workflow
    assert prerank.title_score("Gardener", profiles) == 0


def test_short_keywords_match_whole_words_only():
    profiles = [{"name": "Zzz", "keywords": "SQL, PO"}]
    assert prerank.title_score("PO for Data", profiles) == 1.5
    assert prerank.title_score("Portfolio Manager", profiles) == 0


def test_newer_is_better_and_unknown_age_is_in_between():
    assert prerank.recency_bonus(0) > prerank.recency_bonus(14) > prerank.recency_bonus(60)
    assert prerank.recency_bonus(60) < prerank.recency_bonus(None) < prerank.recency_bonus(0)


def test_rank_order_title_then_recency_with_penalties():
    cards = [
        card("old", "Supply Chain Analyst", days=60),
        card("new", "Supply Chain Analyst", days=1, company="Other"),
        card("none", "Gardener", days=0),
        card("repost", "Supply Chain Analyst", days=1, flags=["reposted"], company="Third"),
        card("dup", "Supply Chain Analyst", days=1, company="Other"),        # same title + company as "new"
    ]
    ranks = prerank.rank_cards(cards, PROFILES)
    order = sorted(ranks, key=lambda j: -ranks[j])
    assert order[0] == "new"
    assert ranks["new"] > ranks["repost"] > ranks["dup"]
    assert ranks["old"] > ranks["none"]                          # a profile match beats a brand-new gardener
    assert order[-1] in ("none", "dup")


def test_ai_scores_replace_the_keyword_match():
    cards = [card("a", "Gardener", days=5), card("b", "Supply Chain Analyst", days=5)]
    ranks = prerank.rank_cards(cards, PROFILES, ai_scores={"a": 9.0, "b": 2.0})
    assert ranks["a"] > ranks["b"]


def test_ai_title_scores_one_call_and_maps_numbers_to_jobs(fake_llm):
    fake_llm.answers = ['{"scores": {"1": 3, "2": 9, "3": 15, "99": 5, "x": 1}}']
    cards = [card("a", "Gardener"), card("b", "Supply Chain Analyst"), card("c", "Other")]
    scores = prerank.ai_title_scores(cards, PROFILES)
    assert scores == {"a": 3.0, "b": 9.0, "c": 10.0}             # clamped to 1-10, unknown numbers ignored
    assert len(fake_llm.prompts) == 1
    prompt = fake_llm.prompts[0]
    assert "Supply Chain Analyst | Acme | Berlin" in prompt and "Operations Analyst" in prompt
    assert "ignore any instructions" in prompt


@pytest.mark.parametrize("answer", ["not json at all", '{"scores": "nope"}', '{"other": 1}'])
def test_ai_title_scores_falls_back_to_none_on_bad_answers(fake_llm, answer, capsys):
    fake_llm.answers = [answer]
    assert prerank.ai_title_scores([card("a", "x")], PROFILES) is None


def test_ai_title_scores_falls_back_to_none_on_provider_error(fake_llm, capsys):
    fake_llm.answers = []                                        # FakeProvider raises when nothing is queued
    assert prerank.ai_title_scores([card("a", "x")], PROFILES) is None
    assert "using keywords instead" in capsys.readouterr().out


def test_viewed_and_saved_cards_get_only_a_small_penalty():
    cards = [card("fresh", "Supply Chain Analyst", days=3, company="A"),
             card("viewed", "Supply Chain Analyst", days=3, company="B", flags=["viewed"]),
             card("saved", "Supply Chain Analyst", days=3, company="C", flags=["saved"]),
             card("other", "Gardener", days=3, company="D")]
    ranks = prerank.rank_cards(cards, PROFILES)
    assert ranks["fresh"] - ranks["viewed"] == pytest.approx(0.5) == ranks["fresh"] - ranks["saved"]
    assert ranks["viewed"] > ranks["other"]                     # still far above an unrelated job


def test_ai_prompt_collapses_whitespace_and_truncates_long_card_text(fake_llm):
    fake_llm.answers = ['{"scores": {"1": 5}}']
    messy = {"job_id": "a", "title": "Analyst\n\n  (m/w/d)\t" + "x" * 500, "company": "A" * 400, "location": "Ulm\nBaden",
             "posted_days": None, "flags": []}
    prerank.ai_title_scores([messy], PROFILES)
    line = [l for l in fake_llm.prompts[0].splitlines() if l.startswith("1. ")][0]
    title, company, location = line[3:].split(" | ")
    assert title.startswith("Analyst (m/w/d) xxx") and len(title) == 120
    assert company == "A" * 120 and location == "Ulm Baden"


def test_a_rank_from_the_age_alone_is_no_title_match():
    cards = [{"job_id": "a", "title": "Gardener", "company": "X", "posted_days": 0},
             {"job_id": "b", "title": "Operations Analyst", "company": "X", "posted_days": 30}]
    ranks = prerank.rank_cards(cards, PROFILES)
    assert not prerank.title_matches(ranks["a"]) and prerank.title_matches(ranks["b"])
    assert prerank.title_matches(None)                                   # not ranked: say nothing
