from datetime import date, datetime

import pytest

from foundation import catalog, forms

TODAY = date(2026, 11, 26)


def test_counts_per_form():
    assert len(catalog.categories()) == 525
    assert len(catalog.categories("organization")) == 205
    assert len(catalog.categories("essay")) == 184
    assert len(catalog.categories("product_service")) == 136
    for form, fid in catalog.FORMS.items():
        assert {c.form_id for c in catalog.categories(form)} == {fid}
    with pytest.raises(ValueError):
        catalog.categories("video")


def test_get_and_attributes():
    c = catalog.get("B34b")
    assert c.name == "Logistics & Supply Chain - Medium"
    assert c.form == "organization" and c.form_id == 288 and c.fee_tier == "T490"
    assert c.tags.industry == c.tags["industry"] == "Logistics & Supply Chain"
    assert c.group_intro.startswith("Recognizing the achievements of entire organizations")
    assert catalog.get("b34B").code == "B34b"
    with pytest.raises(KeyError):
        catalog.get("Z99")
    with pytest.raises(AttributeError):
        _ = c.tags.nope


def test_fees_on_the_snapshot_date():
    p58 = catalog.fee("P58", TODAY)
    assert p58 == {"amount": 525, "currency": "USD", "period": "Submitted before December 18",
                   "late_fee_included": False, "tier": "T490"}
    assert catalog.fee("A21", TODAY)["amount"] == 360
    assert catalog.fee("N02", TODAY)["amount"] == 290
    assert catalog.fee("N01", TODAY)["amount"] == 0
    assert catalog.fee("W03e", TODAY)["amount"] == 0 and catalog.fee("W03a", TODAY)["amount"] == 290


def test_free_category_late_fee():
    assert catalog.fee("B48", TODAY)["amount"] == 0
    assert catalog.fee("B48", date(2027, 2, 10))["amount"] == 0
    late = catalog.fee("B48", date(2027, 2, 11))
    assert late["amount"] == 55 and late["late_fee_included"] is True
    assert late["period"].startswith("Submitted after February 10")


def test_fee_period_boundaries():
    assert catalog.fee("P58", date(2026, 11, 18))["amount"] == 490
    assert catalog.fee("P58", date(2026, 11, 19))["amount"] == 525
    assert catalog.fee("P58", date(2026, 12, 17))["amount"] == 525
    assert catalog.fee("P58", date(2026, 12, 18))["amount"] == 570
    assert catalog.fee("P58", date(2027, 2, 10))["amount"] == 570
    assert catalog.fee("P58", date(2027, 2, 11))["amount"] == 625
    assert catalog.fee("P58", "2026-11-26")["amount"] == 525
    assert catalog.fee("P58", datetime(2026, 11, 26, 23, 59))["amount"] == 525


def test_every_category_has_a_fee_tier():
    tiers = {c.fee_tier for c in catalog.categories()}
    assert tiers <= {"T490", "T325", "T255", "FREE"}


def test_industries_are_a_clean_list():
    inds = catalog.industries()
    assert 40 <= len(inds) <= 50
    assert "Logistics & Supply Chain" in inds
    assert not {"Small", "Medium", "Large", "Durables", "Non-Durables"} & set(inds)
    for c in catalog.categories():
        if c.tags.industry:
            assert c.tags.industry in inds, c.code
    assert catalog.canonical_industry("education & training") == "Education & EdTech"
    assert catalog.canonical_industry("LOGISTICS & SUPPLY CHAIN") == "Logistics & Supply Chain"
    assert catalog.canonical_industry("Space mining") is None


@pytest.mark.parametrize("code,industry,band", [
    ("B34b", "Logistics & Supply Chain", [51, 250]),
    ("B34a", "Logistics & Supply Chain", [1, 50]),
    ("B34c", "Logistics & Supply Chain", [251, None]),
    ("B14b", "Consumer Products - Durables", [51, 250]),
    ("A09a", "Computer Software", [1, 100]),
    ("A09b", "Computer Software", [100, None]),
    ("A12", "Consumer Products - Durables", None),
    ("D09a", "Computer Software", [1, 100]),
    ("D20", "Health Products & Services", None),
    ("A17", "Education & EdTech", None),
    ("D29", "Non-Profit or Government Organizations", None),
    ("B47b", None, [101, 2500]),
    ("B52c", None, [2501, None]),
])
def test_industry_and_size_tags(code, industry, band):
    t = catalog.get(code).tags
    assert t.industry == industry
    assert t.size_band == band


def test_spot_checked_tags():
    def tags(code):
        return catalog.get(code).tags
    assert tags("B34b").nominee_types == ["organization"]
    assert tags("B34b").revenue_band_usd == [None, 50_000_000]
    assert tags("A09a").nominee_types == ["individual", "team"]
    assert tags("D20").nominee_types == ["individual"]
    assert tags("D36").requires == {"gender": "female"}
    assert tags("D39").requires == {"age_under": 35}
    assert tags("J07").nominee_types == ["team"]
    assert tags("P58").nominee_types == ["product"] and tags("P58").industry is None
    assert tags("W03a").sector == "business_products" and tags("W03a").nominee_types == ["individual"]
    assert tags("W03e").sector == "association_government_nonprofit"
    assert tags("N01").nominee_types == ["individual"] and catalog.get("N01").fee_tier == "FREE"
    assert tags("N02").nominee_types == ["individual"] and catalog.get("N02").fee_tier == "T255"
    assert tags("A14").sector is None and tags("A14").industry == "Consumer Services"
    assert tags("B51a").sector == "business_products"
    assert tags("A42c").sector == "tech_software"
    assert "startup" in tags("B58c").requires and "January 1, 2024" in tags("B58c").requires["startup"]
    for c in catalog.categories("product_service"):
        assert c.tags.nominee_types == ["product"]


def test_descriptions_and_fallbacks():
    for c in catalog.categories():
        assert c.description or c.description_fallback, c.code
        assert "�" not in c.description + c.description_fallback + c.name
        assert not c.description.startswith((":", "."))
    b = catalog.get("B34b")
    assert b.description == "" and "Medium-size (≤ 250 employees" in b.description_fallback
    assert catalog.get("D20").description_fallback.startswith("Best Entrepreneur")
    assert catalog.get("M59").description and catalog.get("M59").description_fallback == ""
    assert len(catalog.get("P100").description) < 400  # stops before the next section's intro


def test_program_and_meta():
    p = catalog.program()
    assert p["eligibility_period"] == {"start": "2025-01-01", "end": "2027-03-11"}
    assert catalog.final_deadline() == date(2027, 3, 11)
    meta = catalog.snapshot_meta()
    assert meta["snapshot_date"] == "2026-11-26" and meta["category_count"] == 525
    assert meta["assumptions_to_confirm"]
    assert "business_services" in catalog.sectors() and "tech_software" in catalog.sectors()
    p["deadlines"].clear()
    assert catalog.program()["deadlines"], "program() must return a copy"


def test_industry_families():
    fams = catalog.industry_families()
    assert {k: (v["label"], v["codes"], len(v["industries"])) for k, v in fams.items()} == {
        "B": ("Company of the Year", "B01-B46", 46),
        "A": ("Achievement in Management", "A01-A36", 36),
        "D": ("Best Entrepreneur", "D01-D35", 35)}
    assert set(catalog.family_industries("B")) == set(catalog.industries())
    for fam in ("A", "D"):
        assert "Logistics & Supply Chain" not in catalog.family_industries(fam)
        assert "Health Providers" not in catalog.family_industries(fam)
    assert "Education & EdTech" in catalog.family_industries("A")
    assert catalog.industry_family("B34b") == "B" and catalog.industry_family("A09a") == "A"
    assert catalog.industry_family("D20") == "D"
    assert catalog.industry_family("M59") is None and catalog.industry_family("D40a") is None
    assert catalog.family_industries("Z") == []
    meta = catalog.snapshot_meta()
    assert len(meta["decisions"]) == 3 and not any("hipping" in a for a in meta["assumptions_to_confirm"])


def test_categories_point_at_frozen_forms():
    for fid in forms.PILOT_FORM_IDS:
        forms.load_form(fid)
    assert {c.form_id for c in catalog.categories()} == set(forms.PILOT_FORM_IDS)
