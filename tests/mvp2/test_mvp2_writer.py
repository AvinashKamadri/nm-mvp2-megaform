"""Writer: code-enforced limits (retry shorter, then trim), essay composition, window, gaps, no new facts."""
from mvp2 import checker, fieldmap, writer

ANSWERS = {
    "C1": "Founded in 2009 by two former drivers as a regional carrier. Won a state logistics award in 2023.",
    "D1": "Revenue reached $182M in 2025, up 31% from $139M in 2024. On-time delivery rose from 92.1% to 97.4% "
          "in 2025. Opened a Memphis cross-dock hub in September 2025 with 85 new jobs.",
    "D2": "- Revenue $182M in 2025, up 31%\n- On-time delivery 97.4%\n- Memphis hub, 85 new jobs",
    "E1": "On-time delivery rose from 92.1% (2024) to 97.4% (2025); NPS rose from 41 to 58.",
}
ENTRY = {"name": "Harborline Freight Systems, Inc.", "organization_name": "Harborline Freight Systems, Inc.",
         "organization_description": "Third-party logistics company.", "primary_type": "organization"}


def corpus():
    return checker.corpus_from(ANSWERS.values(), ENTRY)


def field(form_id, uid):
    return next(f for f in fieldmap.answer_fields(form_id) if f["uid"] == uid)


def test_field_map_matches_the_verified_pilot_map():
    org = {f["uid"]: (f["sources"], f["limit"]) for f in fieldmap.answer_fields(288)}
    assert org == {"fddcc3f4d151a": (["C1"], 1250), "fbbdf6e72d032": (["D1"], 1500),
                   "fe56a65c875fe": (["E1"], 1500), "f1af6c6588855": (["J2"], 1500)}
    essay = {f["uid"]: f["sources"] for f in fieldmap.answer_fields(273)}
    assert essay == {"fc9e8364a069b": ["D1"], "fb7a5515c86e5": ["D2"], "f3806097d2ee0": ["J2"]}
    assert field(273, "fc9e8364a069b")["limit"] == 4900
    prod = {f["uid"]: f["sources"] for f in fieldmap.answer_fields(275)}
    assert prod == {"f9e019e3b8a80": ["F1"], "fd91c87ed7c30": ["G1"], "fbe23beb537f4": ["G3", "G4"],
                    "f515bc4eb4fa6": ["J2"]}


def test_over_limit_text_is_retried_shorter(calls):
    from foundation import catalog
    f = field(288, "fbbdf6e72d032")  # 1,500
    long_text = ("Revenue reached $182M in 2025, up 31% from $139M in 2024. " * 40).strip()
    ok_text = "Revenue reached $182M in 2025, up 31% from $139M in 2024."

    def fake(step, messages, system, schema, tools):
        if step == "writer.field":
            return {"data": {"text": long_text, "gaps": []}}
        if step == "writer.field.shorter":
            return {"data": {"text": ok_text, "gaps": []}}
        return {"data": {"text": "", "gaps": []}}
    calls.use(fake)
    text, gaps, origin = writer.write_field("t", f, catalog.get("M65"), "organization", ANSWERS, ENTRY, corpus())
    assert calls.steps[:2] == ["writer.field", "writer.field.shorter"]
    assert text == ok_text and origin == "writer"


def test_limit_is_enforced_in_code_when_the_model_keeps_overrunning(calls):
    from foundation import catalog
    f = field(288, "fbbdf6e72d032")
    long_text = ("On-time delivery rose from 92.1% to 97.4% in 2025. " * 60).strip()
    calls.use(lambda step, *a: {"data": {"text": long_text, "gaps": []}})
    text, _, _ = writer.write_field("t", f, catalog.get("M65"), "organization", ANSWERS, ENTRY, corpus())
    assert calls.steps.count("writer.field.shorter") == 2
    assert 0 < len(text) <= 1500
    assert text.endswith(".")        # trimmed at a sentence end, nothing added


def test_untraceable_items_get_one_fix_retry(calls):
    from foundation import catalog
    f = field(288, "fe56a65c875fe")

    def fake(step, messages, system, schema, tools):
        if step == "writer.field":
            return {"data": {"text": "On-time delivery rose to 97.4%, beating Atlas Freight by 12%.", "gaps": []}}
        if step == "writer.field.fix":
            return {"data": {"text": "On-time delivery rose from 92.1% to 97.4%.", "gaps": []}}
        return {"data": {"text": "", "gaps": []}}
    calls.use(fake)
    text, _, _ = writer.write_field("t", f, catalog.get("M69"), "organization", ANSWERS, ENTRY, corpus())
    assert "writer.field.fix" in calls.steps
    assert "Atlas" not in text and checker.untraceable(text, corpus()) == []


def test_essay_is_composed_from_d1_with_enrichment(calls):
    from foundation import catalog
    f = field(273, "fc9e8364a069b")
    calls.use(lambda step, *a: {"data": {"text": "Harborline Freight Systems, Inc. grew revenue to $182M in 2025.",
                                         "gaps": []}})
    text, _, origin = writer.write_field("t", f, catalog.get("U01"), "organization", ANSWERS, ENTRY, corpus())
    assert calls.steps[0] == "writer.essay"
    prompt = calls.prompts[0]
    assert "[D1]" in prompt and "[C1]" in prompt and "[E1]" in prompt
    assert origin == "writer" and len(text) <= 4900


def test_missing_answers_leave_the_box_empty_and_flagged():
    from foundation import catalog
    f = field(275, "fd91c87ed7c30")  # G1, not answered
    text, gaps, origin = writer.write_field("t", f, catalog.get("P58"), "product", ANSWERS, ENTRY, corpus())
    assert text == "" and origin == "empty" and gaps
    assert writer.field_status({"text": "", "required": True}) == "needs_input"
    assert writer.field_status({"text": "", "required": False}) == "optional_empty"


def test_fallback_without_model_uses_own_words_and_respects_window(calls):
    from foundation import catalog

    def broken(*a):
        raise RuntimeError("model down")
    calls.use(broken)
    answers = dict(ANSWERS, D1=ANSWERS["D1"] + " We won a state logistics award in 2023.")
    f = field(288, "fbbdf6e72d032")
    text, _, origin = writer.write_field("t-fallback", f, catalog.get("M65"), "organization", answers, ENTRY, corpus())
    assert origin == "fallback"
    assert "2023" not in text and "$182M" in text
    b = field(273, "fb7a5515c86e5")
    btxt, _, _ = writer.write_field("t-fallback", b, catalog.get("U01"), "organization", answers, ENTRY, corpus())
    assert btxt.splitlines()[0].startswith("• ") and len(btxt.splitlines()) <= 10


def test_bullets_capped_at_ten_and_limit():
    t = "\n".join(f"- accomplishment number {i} with some words" for i in range(15))
    out = writer._bullets(t, 1150)
    assert len(out.splitlines()) == 10 and len(out) <= 1150
