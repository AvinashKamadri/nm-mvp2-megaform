from datetime import date

import pytest

from foundation import catalog
from foundation.eligibility import Nominee, Verdict, check, filter_codes

TODAY = date(2026, 11, 26)


def nominee(profile, nominee_type=None, **change):
    e = dict(profile["entry"])
    e.update(change)
    return Nominee(nominee_type=nominee_type or profile["nominee_type"], operates_in_usa=e.get("operates_in_usa"),
                   industry=e.get("industry"), employees=e.get("employees"), sector=e.get("sector"),
                   gender=e.get("gender"), age=e.get("age"), revenue_usd=e.get("revenue_usd"), today=TODAY)


def nominee_type_for(profile, code):
    """The nominee a code is meant for: the profile's own, or its second nominee (individual_team's team)."""
    team = profile.get("team") or {}
    return team.get("nominee_type", "team") if code in team.get("for_codes", []) else profile["nominee_type"]


@pytest.mark.parametrize("pid", ["company", "individual_team", "product"])
def test_must_codes_are_eligible_or_need_a_check(profiles, pid):
    p = profiles[pid]
    for code in p["relevance"]["must"]:
        v = check(nominee(p, nominee_type_for(p, code)), code)
        assert v.status in ("eligible", "needs_check"), (code, v)


@pytest.mark.parametrize("pid", ["company", "individual_team", "product"])
def test_filter_test_variant_yields_zero_eligible(profiles, pid):
    p = profiles[pid]
    for nt in {p["nominee_type"], (p.get("team") or {}).get("nominee_type", p["nominee_type"])}:
        n = nominee(p, nt, **p["filter_test"]["change"])
        assert n.operates_in_usa is False
        results = filter_codes(n)
        assert len(results) == 525
        assert sum(1 for _, v in results if v.eligible) == p["filter_test"]["expected_aba_recommendations"] == 0
        assert all(v.status == "not_eligible" for _, v in results)


def test_base_profiles_have_eligible_categories(profiles):
    for pid, p in profiles.items():
        assert any(v.eligible for _, v in filter_codes(nominee(p))), pid


def test_company_profile_is_a_large_company(profiles):
    p = profiles["company"]
    assert check(nominee(p), "B34c").status == "needs_check"  # revenue not in the entry
    assert check(nominee(p, revenue_usd=182_000_000), "B34c").eligible  # $182M revenue in 2025 (facts)
    for code in ("B34a", "B34b"):
        v = check(nominee(p), code)
        assert code in p["relevance"]["must_not"] and v.status == "not_eligible"
        assert any("employees" in r for r in v.reasons)
    assert "B44b" not in p["relevance"]["acceptable"]


def test_individual_team_profile(profiles):
    p = profiles["individual_team"]
    assert p["entry"]["industry"] == "Health Providers"
    d20 = check(nominee(p), "D20")  # Entrepreneur categories offer no Health Providers industry
    assert d20.status == "needs_check" and "closest industry" in d20.needs_check[0]
    b28b = check(nominee(p, "organization"), "B28b")  # the company angle: Medium band, revenue missing
    assert b28b.status == "needs_check" and all("revenue" in x.lower() for x in b28b.needs_check)
    for code in ("J07", "J09"):
        assert code in p["relevance"]["must"] and nominee_type_for(p, code) == "team"
        assert check(nominee(p, "team"), code).eligible
        assert check(nominee(p), code).status == "not_eligible"  # not for Elena herself
    assert check(nominee(p), "D36").eligible and check(nominee(p), "D39").status == "not_eligible"


def test_product_profile(profiles):
    p = profiles["product"]
    for code in p["relevance"]["company_angle"]:  # Q20, Q15: only with the company as a nominee
        assert check(nominee(p), code).status == "not_eligible"
        assert check(nominee(p, "organization"), code).status in ("eligible", "needs_check")
    assert "B58c" in p["relevance"]["must_not"] and "B58c" not in p["relevance"]["acceptable"]
    assert check(nominee(p), "B58c").status == "not_eligible"
    startup = check(nominee(p, "organization"), "B58c")  # founding date cannot be checked automatically
    assert startup.status == "needs_check" and any("January 1, 2024" in x for x in startup.needs_check)


def test_industry_is_matched_within_its_family():
    def v(code, industry, nt="individual"):
        return check(Nominee(nt, operates_in_usa=True, industry=industry, employees=640, revenue_usd=60_000_000,
                             today=TODAY), code)
    # offered by the family but different -> not eligible
    assert v("A21", "Transportation").status == "not_eligible"
    assert v("B44c", "Logistics & Supply Chain", "organization").status == "not_eligible"
    # not offered by the family -> needs check (closest industry to be chosen)
    out = v("A35", "Logistics & Supply Chain")
    assert out.status == "needs_check" and "Achievement in Management categories (A01-A36)" in out.needs_check[0]
    assert v("D34", "Health Providers").status == "needs_check"
    assert v("B34c", "Space Mining", "organization").status == "needs_check"  # not a known industry at all
    # matching (any case, aliases)
    assert v("B34c", "logistics & supply chain", "organization").eligible
    assert v("A17", "Education & EdTech").eligible  # A17 prints "Education & Training"
    assert v("D29", "Non-Profit Organizations").eligible
    assert check(Nominee("individual", operates_in_usa=True, today=TODAY), "A21").status == "needs_check"


def test_d39_not_eligible_at_41(profiles):
    p = profiles["individual_team"]
    v = check(nominee(p), "D39")
    assert v.status == "not_eligible" and any("under 35" in r for r in v.reasons)
    assert check(nominee(p, age=34), "D39").eligible
    assert check(nominee(p, age=35), "D39").status == "not_eligible"
    assert check(nominee(p, age=None), "D39").status == "needs_check"


def test_verdict_states():
    assert Verdict(True).status == "eligible"
    assert Verdict(False, needs_check=["x"]).status == "needs_check"
    assert Verdict(False, reasons=["x"], needs_check=["y"]).status == "not_eligible"


def test_unknown_values_go_to_needs_check():
    v = check(Nominee("organization", today=TODAY), "B34b")
    assert v.status == "needs_check" and not v.eligible
    joined = " ".join(v.needs_check)
    for word in ("operations in the USA", "industry", "employees", "revenue"):
        assert word in joined
    assert check(Nominee(None, operates_in_usa=True, today=TODAY), "M59").status == "needs_check"


def test_program_closes_after_final_deadline():
    n = Nominee("organization", operates_in_usa=True, today=date(2027, 3, 11))
    assert check(n, "M59").eligible
    n.today = date(2027, 3, 12)
    v = check(n, "M59")
    assert v.status == "not_eligible" and "final deadline" in v.reasons[0]


def test_nominee_type_rules():
    org = Nominee("organization", operates_in_usa=True, today=TODAY)
    assert check(org, "P58").status == "not_eligible"
    product = Nominee("product", operates_in_usa=True, industry="Banking", employees=99999, today=TODAY)
    assert check(product, "P58").eligible  # industry/size never apply to product categories
    assert check(product, "M59").status == "not_eligible"
    assert check(Nominee("team", operates_in_usa=True, today=TODAY), "J07").eligible
    assert check(Nominee("individual", operates_in_usa=True, today=TODAY), "J07").status == "not_eligible"
    with pytest.raises(ValueError):
        check(Nominee("robot", operates_in_usa=True, today=TODAY), "M59")


def test_product_still_needs_usa_operations():
    assert check(Nominee("product", operates_in_usa=False, today=TODAY), "P58").status == "not_eligible"
    assert check(Nominee("product", operates_in_usa=None, today=TODAY), "P58").status == "needs_check"


def test_size_band_edges_inclusive():
    def v(emp, code="B34b", rev=20_000_000):
        return check(Nominee("organization", operates_in_usa=True, industry="Logistics & Supply Chain",
                             employees=emp, revenue_usd=rev, today=TODAY), code)
    assert v(51).eligible and v(250).eligible
    assert v(50).status == "not_eligible" and v(251).status == "not_eligible"
    assert v(1, "B34a", 1_000_000).eligible and v(100000, "B34c", 60_000_000).eligible
    assert v(101, "B47b").eligible and v(2500, "B47b").eligible
    assert v(100, "B47b").status == "not_eligible" and v(2501, "B47b").status == "not_eligible"


def test_revenue_band_is_a_check_not_a_filter():
    def v(rev):
        return check(Nominee("organization", operates_in_usa=True, industry="Logistics & Supply Chain",
                             employees=200, revenue_usd=rev, today=TODAY), "B34b")
    assert v(50_000_000).eligible
    out = v(60_000_000)
    assert out.status == "needs_check" and "revenue" in out.needs_check[0].lower()
    assert v(None).status == "needs_check"


def test_sector_and_tech_segment():
    ind = dict(operates_in_usa=True, today=TODAY)
    assert check(Nominee("individual", sector="business_products", **ind), "W03a").eligible
    assert check(Nominee("individual", sector="business_services", **ind), "W03a").status == "not_eligible"
    assert check(Nominee("individual", **ind), "W03e").status == "needs_check"
    assert check(Nominee("individual", tech_segment="software", **ind), "A42c").eligible
    assert check(Nominee("individual", tech_segment="hardware", **ind), "A42c").status == "not_eligible"
    assert check(Nominee("individual", sector="business_products", **ind), "A42c").status == "needs_check"


def test_attribute_requirements():
    org = dict(operates_in_usa=True, today=TODAY)
    assert check(Nominee("organization", minority_owned=True, **org), "B55").eligible
    assert check(Nominee("organization", minority_owned=False, **org), "B55").status == "not_eligible"
    assert check(Nominee("organization", **org), "B55").status == "needs_check"
    assert check(Nominee("organization", veteran_owned=True, **org), "B59").eligible
    assert check(Nominee("organization", student_run=False, **org), "B57").status == "not_eligible"
    assert check(Nominee("individual", gender="female", **org), "D36").eligible
    assert check(Nominee("individual", gender="male", **org), "D36").status == "not_eligible"
    assert check(Nominee("individual", **org), "D36").status == "needs_check"


def test_startup_is_always_a_check():
    n = Nominee("organization", operates_in_usa=True, sector="business_products", tech_segment="software",
                employees=5, today=TODAY)
    for code in ("B56a", "B58c", "Q09"):
        v = check(n, code)
        assert v.status == "needs_check" and any("tartup" in x for x in v.needs_check), code


def test_filter_codes_subset_and_order():
    n = Nominee("organization", operates_in_usa=True, today=TODAY)
    out = filter_codes(n, ["M59", "P58"])
    assert [c for c, _ in out] == ["M59", "P58"]
    assert out[0][1].eligible and out[1][1].status == "not_eligible"
    assert [c for c, _ in filter_codes(n)] == catalog.codes()
