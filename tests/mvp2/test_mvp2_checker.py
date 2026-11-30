"""Checker: traceability of numbers and names, limits, required, placeholders, window."""
from mvp2 import checker, fieldmap

FACTS = ["Revenue $182M in 2025, up 31% from $139M in 2024.",
         "Opened a Memphis cross-dock hub in September 2025, 85 new jobs.",
         "Founded in 2009 by two former drivers; expanded to six states by 2019.",
         "Net Promoter Score rose from 41 to 58."]
ENTRY = {"name": "Harborline Freight Systems, Inc.", "organization_city": "Columbus"}
CORPUS = checker.corpus_from(FACTS, ENTRY)


def F(uid, form=288):
    return next(f for f in fieldmap.answer_fields(form) if f["uid"] == uid)


def test_traceable_numbers_and_names_pass():
    text = ("Harborline grew revenue to $182 million in 2025, up 31%, and opened a hub in Memphis with 85 jobs. "
            "It now serves 6 states from Columbus.")
    assert checker.untraceable(text, CORPUS) == []


def test_invented_numbers_and_names_are_flagged():
    text = "Revenue reached $200M, beating Atlas Freight. Harborline hired 85 people in Memphis."
    missing = checker.untraceable(text, CORPUS)
    assert "$200M" in missing and "Atlas" in missing
    assert "Freight" not in missing  # in the nominee name, so traceable
    assert "Memphis" not in missing and "85" not in missing


def test_trace_check_is_a_fix_message_not_a_score():
    res = checker.check_field(F("fbbdf6e72d032"), "Revenue reached $200M in 2025.", CORPUS)
    trace = [c for c in res if c["kind"] == "trace"][0]
    assert trace["level"] == "fix" and "$200M" in trace["msg"] and "not in your answers" in trace["msg"]
    assert not any(ch.isdigit() and "score" in c["msg"].lower() for c in res for ch in c["msg"])


def test_limits_required_placeholders():
    f = F("fbbdf6e72d032")
    over = checker.check_field(f, "Revenue $182M in 2025. " * 80, CORPUS)
    assert [c for c in over if c["kind"] == "limit"][0]["level"] == "fix"
    ok = checker.check_field(f, "Revenue $182M in 2025.", CORPUS)
    assert [c for c in ok if c["kind"] == "limit"][0]["level"] == "pass"
    empty = checker.check_field(f, "", CORPUS)
    assert empty[0]["kind"] == "required" and empty[0]["level"] == "fix"
    opt = checker.check_field(F("f1af6c6588855"), "", CORPUS)
    assert opt == []
    ph = checker.check_field(f, "Revenue reached [insert number] in 2025.", CORPUS)
    assert any(c["kind"] == "placeholder" and c["level"] == "fix" for c in ph)
    assert checker.blockers(ph)


def test_window_flags_old_achievements_but_not_baselines():
    f = F("fbbdf6e72d032")
    old = checker.check_field(f, "Harborline won a state logistics award in 2023.", CORPUS + " award 2023")
    assert any(c["kind"] == "window" and c["level"] == "fix" for c in old)      # blocks approval
    base = checker.check_field(f, "Revenue $182M in 2025, up 31% from $139M in 2024.", CORPUS)
    assert not any(c["kind"] == "window" for c in base)
    hist = checker.check_field(F("fddcc3f4d151a"), "Founded in 2009 by two former drivers.", CORPUS)
    assert not any(c["kind"] == "window" for c in hist)


def test_release_date_must_be_in_window():
    f = F("f9e019e3b8a80", 275)
    bad = checker.check_field(f, "Released June 3, 2024", "Released June 3, 2024")
    assert any(c["kind"] == "window" and c["level"] == "fix" for c in bad)
    good = checker.check_field(f, "February 18, 2025 (brand-new product)", "February 18, 2025 brand-new product")
    assert any(c["kind"] == "window" and c["level"] == "pass" for c in good)


def test_ai_second_opinion_only_accepts_real_quotes(calls):
    def fake(step, messages, system, schema, tools):
        return {"data": {"items": [
            {"item": "NPS", "supported": True, "source_quote": "Net Promoter Score rose from 41 to 58"},
            {"item": "$200M", "supported": True, "source_quote": "revenue was $200M"}]}}
    calls.use(fake)
    cleared = checker.ai_clear("t", ["NPS", "$200M"], "NPS rose; revenue $200M", CORPUS)
    assert cleared == ["NPS"]
