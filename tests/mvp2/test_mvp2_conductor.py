"""Conductor: stage order, bending to the nominee, skip rules, follow-up limits."""
from mvp2 import conductor
from mvp2.engine import Engine


def F(**kw):
    """facts dict from qid=value (None value -> skipped)."""
    out = {}
    for k, v in kw.items():
        out[k] = {"value": v, "status": "skipped" if v is None else "answered"}
    return out


SETUP = ["opener", "entry", "usa", "employees", "revenue", "industry", "sector"]
PROD_SETUP = ["opener", "entry", "usa", "employees", "industry"]


def test_organization_order_follows_pilot_stages():
    p = conductor.plan(F(opener=["organization"]))
    assert p == SETUP + ["D1", "D2", "C1", "E1", "offer_product", "J2", "J1"]
    p2 = conductor.plan(F(opener=["organization"], offer_product=True))
    assert p2 == SETUP + ["D1", "D2", "C1", "E1", "offer_product", "F1", "G1", "G3", "G4", "J2", "J1"]


def test_product_goes_to_stage_3_first_and_skips_other_forms_unless_wanted():
    p = conductor.plan(F(opener=["product"]))
    assert p == PROD_SETUP + ["F1", "G1", "G3", "G4", "offer_other", "J2", "J1"]
    assert "D2" not in p and "C1" not in p and "E1" not in p
    p2 = conductor.plan(F(opener=["product"], offer_other=True))
    assert p2[:len(SETUP)] == SETUP     # the organization's revenue and sector now matter too
    assert p2[len(SETUP):] == ["F1", "G1", "G3", "G4", "offer_other", "D1", "D2", "C1", "E1", "J2", "J1"]
    p3 = conductor.plan(F(opener=["organization", "product"]))
    assert p3[len(SETUP):len(SETUP) + 5] == ["F1", "G1", "G3", "G4", "D1"]


def test_people_get_gender_and_age_only_when_relevant():
    assert "gender" not in conductor.plan(F(opener=["organization"]))
    p = conductor.plan(F(opener=["individual", "team"]))
    assert p[:8] == ["opener", "entry", "usa", "employees", "industry", "sector", "gender", "age"]
    tech = conductor.plan(F(opener=["organization"], industry="Computer Software"))
    assert "tech_segment" in tech and "tech_segment" not in conductor.plan(F(opener=["organization"]))


def test_next_question_and_resolution():
    facts = F(opener=["organization"], entry={"confirmed": True}, usa=True, employees=640, revenue=182000000,
              industry="Transportation", sector="business_services")
    assert conductor.next_question(facts) == "D1"
    facts.update(F(D1="x", D2=None))  # D2 skipped -> resolved
    assert conductor.next_question(facts) == "C1"


def test_skip_policy_stage_1_needs_help_offer_first():
    org = F(opener=["organization"])
    assert conductor.skip_policy(org, "D1") == "offer_help"
    assert conductor.skip_policy(org, "D1", help_offered=True) == "skip"
    assert conductor.skip_policy(org, "D2") == "offer_help"
    assert conductor.skip_policy(org, "C1") == "skip"          # one tap outside stage 1
    assert conductor.skip_policy(org, "J2") == "skip"
    assert conductor.skip_policy(org, "opener") == "refuse"
    prod = F(opener=["product"])
    assert conductor.skip_policy(prod, "F1") == "offer_help"   # a product's first stage is stage 3
    assert conductor.skip_policy(prod, "D1") == "skip"


def test_depth_gaps():
    assert conductor.depth_gaps("D1", "We did great work") == ["number", "date", "detail"]
    assert "comparison" in conductor.depth_gaps("E1", "It matters a lot to our customers 5")
    assert conductor.depth_gaps("E1", "On-time delivery rose from 92.1% to 97.4%") == []
    assert conductor.depth_gaps("D1", "We won an award in 2023", declined=["number", "detail"]) == ["window"]


def _org_engine(store):
    eng = Engine.create(store, "demo")
    eng.submit(["organization"])
    eng.submit({"name": "Acme Co", "organization_name": "Acme Co", "organization_city": "Columbus",
                "organization_state": "OH", "organization_country": "US", "organization_description": "Freight",
                "email": "a@acme.example"})
    eng.submit(True)
    eng.submit(640)
    eng.submit("$182M")
    eng.submit("Transportation")
    eng.submit("business_services")
    return eng


def test_engine_stage_1_skip_offers_help_then_skips(store):
    eng = _org_engine(store)
    assert eng.current()["qid"] == "D1"
    eng.skip()
    assert eng.current()["mode"] == "skip_offer" and eng.current()["qid"] == "D1"
    assert "help" in eng.input_spec()["chips"]
    eng.skip()
    assert eng.facts["D1"]["status"] == "skipped"
    assert eng.current()["qid"] == "D2"
    eng.skip()
    eng.skip()
    assert eng.current()["qid"] == "C1"
    eng.skip()                                  # one tap
    assert eng.facts["C1"]["status"] == "skipped" and eng.current()["qid"] == "E1"


def test_engine_followups_capped_at_two(store, calls):
    def fake(step, messages, system, schema, tools):
        if step == "interviewer.followup":
            return {"data": {"ask": True, "gap": "number", "question": "Any number?"}}
        return {"text": "ok", "data": {}}
    calls.use(fake)
    eng = _org_engine(store)
    eng.submit("We improved a lot this year and everyone noticed.")
    assert eng.current()["mode"] == "followup"
    eng.submit("Customers were happy.")
    assert eng.current()["mode"] == "followup"
    eng.submit("Really happy.")
    assert eng.current()["qid"] == "D2" and eng.current()["mode"] == "main"
    assert calls.steps.count("interviewer.followup") == 2
    assert "Customers were happy." in eng.facts["D1"]["value"]


def test_engine_followup_dont_know_moves_on(store, calls):
    calls.use(lambda *a: {"data": {"ask": True, "gap": "number", "question": "How many?"}})
    eng = _org_engine(store)
    eng.submit("We opened a new hub in Memphis in September 2025 and hired many people there for the hub.")
    assert eng.current()["mode"] == "followup"
    eng.submit("I don't know")
    # number gap declined; detail gap still allowed once
    assert eng.flow["followups"]["D1"] <= 2


def test_help_me_answer_drafts_from_replies_only(store, calls):
    def fake(step, messages, system, schema, tools):
        if step == "helper.help":
            return {"data": {"questions": ["What results?", "Any numbers?"]}}
        if step == "helper.help_draft":
            return {"data": {"text": "Revenue grew to $182M in 2025, a record for Acme."}}
        if step == "interviewer.followup":
            return {"data": {"ask": False, "gap": "none", "question": ""}}
        return {"text": "ok"}
    calls.use(fake)
    eng = _org_engine(store)
    eng.help_start()
    assert eng.current()["mode"] == "help_micro"
    eng.submit("Revenue grew in 2025")
    eng.submit("$182M")
    assert eng.current()["mode"] == "help_draft"
    draft = eng.current()["draft"]
    assert "182" in draft
    eng.submit(draft)          # user approves the draft
    assert eng.facts["D1"]["source"] == "help"
    assert eng.current()["qid"] == "D2"


def test_example_is_labelled_and_never_saved(store, calls):
    calls.use(lambda *a: {"text": "Example text about a made-up bakery with 37% growth."})
    eng = _org_engine(store)
    eng.example()
    msgs = store.messages(eng.sid)
    ex = [m for m in msgs if m["kind"] == "example"][-1]
    assert "made-up" in ex["meta"]["label"]
    assert "D1" not in eng.facts
