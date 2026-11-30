"""Unlock meter: 184 / 389 / 525 categories before eligibility, eligibility-filtered counts, previews."""
from mvp2 import meter


def F(**kw):
    return {k: {"value": v, "status": "answered" if v is not None else "skipped"} for k, v in kw.items()}


BASE = dict(opener=["organization"], usa=True, employees=640, industry="Transportation", sector="business_services")


def test_raw_counts_follow_the_stages():
    assert meter.meter(F(**BASE))["raw"] == 0
    s1 = F(**BASE, D1="a", D2="b")
    assert meter.fillable_forms(s1) == [273]
    assert meter.meter(s1)["raw"] == 184
    s2 = F(**BASE, D1="a", D2="b", C1="c", E1="e")
    assert meter.meter(s2)["raw"] == 389
    s3 = F(**BASE, D1="a", D2="b", C1="c", E1="e", F1="f", G1="g", G3="g3", G4="g4")
    assert meter.meter(s3)["raw"] == 525


def test_optional_and_skipped_answers():
    assert meter.fillable_forms(F(**BASE, D1="a", D2=None)) == []      # skipped needed question blocks
    assert meter.fillable_forms(F(**BASE, D1="a", D2="b", J2=None)) == [273]  # optional never blocks


def test_eligibility_filters_counts():
    m = meter.meter(F(**BASE, D1="a", D2="b", C1="c", E1="e"))
    assert 0 < m["eligible"] < m["raw"]
    assert m["eligible"] + m["needs_check"] <= m["raw"]
    no_usa = meter.meter(F(**dict(BASE, usa=False), D1="a", D2="b"))
    assert no_usa["eligible"] == 0 and no_usa["needs_check"] == 0
    # a product nominee can't enter organization-only essay categories
    prod = meter.meter(F(**dict(BASE, opener=["product"]), D1="a", D2="b"))
    assert prod["eligible"] == 0


def test_stage_preview_text():
    facts = F(**BASE)
    t = meter.preview_text(facts, 1)
    g = meter.stage_gain(facts, 1)
    assert t.startswith("2 questions about achievements open up")
    assert f"{g['eligible'] + g['needs_check']:,}" in t
    facts2 = F(**BASE, D1="a", D2="b")
    assert "more" in meter.preview_text(facts2, 2)


def test_nudges_point_to_exact_missing_questions():
    facts = F(**BASE, D1="a", D2="b")
    ns = meter.nudges(facts)
    org = [n for n in ns if n["form_id"] == 288][0]
    assert org["questions"] == ["C1", "E1"] and org["gain"] > 0
    assert all(n["gain"] > 0 for n in ns)
    declined = meter.nudges(facts, declined=["offer_product"])
    assert not [n for n in declined if n["form_id"] == 275]
