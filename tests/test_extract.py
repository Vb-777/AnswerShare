from answershare.extract import NaiveExtractor, RuleExtractor
from answershare.world import BRANDS

R = RuleExtractor(BRANDS)
N = NaiveExtractor(BRANDS)


def names(e):
    return [m.brand for m in e.mentions]


def test_ordinary_words_are_not_brands():
    t = "Most teams find their stride quickly. A Kanban board is often enough. **Stride** is great for agencies."
    assert names(R(t)) == ["Stride"]
    assert "Kanba" in names(N(t))            # the naive baseline is fooled by 'Kanban'


def test_url_text_is_not_a_mention_and_ownership_is_by_domain():
    t = "**TaskNest** is solid. Reviews: https://plannery-review.example/compare and https://blog.plannery.io/x."
    e = R(t)
    assert names(e) == ["TaskNest"]
    owners = {c.domain: c.owner for c in e.citations}
    assert owners == {"plannery-review.example": None, "blog.plannery.io": "Plannery"}
    assert {c.owner for c in N(t).citations} == {"Plannery"}    # baseline credits the review site to the brand


def test_aliases_possessives_case_and_negative_mentions():
    t = "1. task nest is fine. 2. **Plannery.io** is fast; Plannery's timeline is good. Unlike Orbitly, both have apps."
    e = R(t)
    assert names(e) == ["TaskNest", "Plannery", "Orbitly"]
    neg = {m.brand: m.negative for m in e.mentions}
    assert neg["Orbitly"] is True and neg["Plannery"] is False


def test_pronoun_claims_attach_to_the_brand_being_described():
    t = "1. **Plannery** is fast. It starts at $9/user/month.\n\n2. **TaskNest** is good. It has a free-forever tier."
    cl = {(c.brand, c.attribute): c for c in R(t).claims}
    assert cl[("Plannery", "starting_price_usd")].status == "contradicted"
    assert cl[("Plannery", "starting_price_usd")].expected == "6.0"
    assert cl[("TaskNest", "free_plan")].status == "supported"
    assert N(t).claims == []                                    # baseline drops pronoun claims


def test_unverifiable_when_fact_sheet_has_no_value():
    [c] = R("**Workloop** is headquartered in Dublin.").claims
    assert c.status == "unverifiable"


def test_footnote_sources_are_collected_once():
    t = "1. **Kanba** [1]\n2. **Orbitly** [2]\n\nSources:\n[1] https://kanba.app/pricing\n[2] https://orbitly.co/\n"
    e = R(t)
    assert [(c.domain, c.owner) for c in e.citations] == [("kanba.app", "Kanba"), ("orbitly.co", "Orbitly")]


def test_regression_brand_after_a_sentence_ending_in_a_determiner_word():
    """Found by the eval: '... was founded in 2017.\\n\\n2. **Stride** is ...' lost the Stride mention, because the
    ambiguity rule looked at the last word within 20 characters ('in') across the sentence boundary.
    Fix: only the word immediately before the match counts."""
    t = "1. **Plannery** is fast. Plannery was founded in 2017.\n\n2. **Stride** is a clean, fast option."
    assert names(R(t)) == ["Plannery", "Stride"]
