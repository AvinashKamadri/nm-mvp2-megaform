"""End to end on the "company" profile: interview -> matches -> picks -> writer -> review -> approve ->
save + verify through the real foundation.stevie adapter on a fake L1 transport, with a fake model and the
real MySQL test database."""
from foundation import logs

from mvp2 import replay
from mvp2.engine import Engine


def test_company_profile_to_verified_drafts(store, calls, profiles, l1):
    calls.use(replay.fake_model)
    client = l1()
    r = replay.run_profile(profiles["company"], store=store, client=client, max_picks=3)

    # interview: organization path, stage 1 then stage 2, product declined, no product questions
    qs = [q.split(" ")[0] for q in r["questions"]]
    main = [q for q, full in zip(qs, r["questions"]) if "(" not in full]
    assert main[:7] == ["opener", "entry", "usa", "employees", "revenue", "industry", "sector"]
    assert main.index("D1") < main.index("D2") < main.index("C1") < main.index("E1") < main.index("offer_product")
    assert "F1" not in main and "G1" not in main
    assert r["interview_finished"]

    # matches: real eligibility, no product categories for an organization, fees from the catalog
    assert r["matches"]["count"] > 0
    assert not any(c.startswith("P") for c in r["picks"])

    # every picked form verified through the adapter contract
    assert r["picks"] and r["verified"] == len(r["picks"]), r.get("why_not")
    for d in r["drafts"]:
        assert d["status"] == "verified" and d["nomination_id"]
        assert all(d["verify"].values())
    reqs = client.fake.log
    assert ("POST", "/register/") in reqs and ("POST", "/token_obtain/") in reqs
    saves = [x for x in reqs if x[0] == "PATCH"]
    assert len(saves) == len(r["picks"])       # one full draft save per form
    assert not [x for x in reqs if "submit" in x[1] or "checkout" in x[1] or "payment" in x[1]]

    # the saved answers are exactly the approved texts, within limits, no untraceable facts left
    eng = Engine(store, r["session"], clients={})
    for d in eng.drafts_view():
        nom = client.fake.noms[d["nomination_id"]]
        saved = {r["uid"]: r["answers"][0] for r in nom["form_response"]["responses"]}
        assert nom["status"] == "saved" and nom["form_response"]["is_non_english"] is False
        assert not nom["shipping_address"]          # lead decision: drafts never carry a shipping address
        for f in d["fields"]:
            assert saved[f["uid"]] == (f["text"] or "")
            assert len(f["text"] or "") <= f["limit"]
            assert f["confirmed"]
            assert not [c for c in f["checks"] if c["level"] == "fix"]

    # milestones logged with run_id = session id
    ev = [e["step"] for e in logs.read("events", r["session"])]
    for name in ("first_unlock", "question_answered", "form_approved", "draft_verified", "matches_shown"):
        assert name in ev, name
    first = [e for e in logs.read("events", r["session"]) if e["step"] == "first_unlock"][0]
    assert first["raw"] == 184                 # the Essay form opens first
    steps = set(calls.steps)
    assert {"matcher.fit", "writer.field", "writer.essay"} <= steps or {"matcher.fit", "writer.field"} <= steps
    assert r["metrics"]["questions_asked"] >= 12


def test_traps_stay_out_of_achievement_boxes(store, calls, profiles, l1):
    calls.use(replay.fake_model)
    r = replay.run_profile(profiles["company"], store=store, client=l1(), max_picks=3)
    eng = Engine(store, r["session"], clients={})
    for d in eng.drafts_view():
        for f in d["fields"]:
            if f["uid"] in ("fbbdf6e72d032", "fb7a5515c86e5"):
                assert "2023" not in f["text"] and "2022" not in f["text"]


def test_unreachable_l1_keeps_the_approved_draft_locally(store, calls, profiles, l1):
    calls.use(replay.fake_model)
    r = replay.run_profile(profiles["company"], store=store, client=l1(up=False), max_picks=1)
    assert r["mode"] == "demo" and r["verified"] == 0
    assert "not reachable" in r["why_not"]
    eng = Engine(store, r["session"], clients={})
    assert all(d["status"] == "approved" for d in eng.drafts_view())


def test_filter_variant_gets_no_recommendations(store, calls, profiles, l1):
    calls.use(replay.fake_model)
    p = dict(profiles["company"])
    p["entry"] = dict(p["entry"], **p["filter_test"]["change"])
    r = replay.run_profile(p, store=store, client=l1(), max_picks=3)
    assert r["matches"]["count"] == 0 and r["picks"] == []


def test_api_demo_flow(store, calls, tmp_path):
    from fastapi.testclient import TestClient
    from mvp2 import app as appmod
    calls.use(replay.fake_model)
    appmod.set_store(store)
    c = TestClient(appmod.app)
    st = c.post("/api/sessions", json={"mode": "demo"}).json()
    sid = st["session"]["id"]
    assert st["input"]["qid"] == "opener"
    for value in (["organization"], {"name": "Acme Logistics", "organization_name": "Acme Logistics",
                                      "organization_city": "Columbus", "organization_state": "OH",
                                      "organization_country": "US", "organization_description": "Freight company",
                                      "email": "awards@acme.example"}, True, 640, "$182 million",
                  "Transportation", "business_services"):
        st = c.post(f"/api/sessions/{sid}/answer", json={"value": value}).json()
        assert "error" not in st, st
    assert st["input"]["qid"] == "D1"
    st = c.post(f"/api/sessions/{sid}/explain", json={}).json()
    assert st["messages"][-1]["kind"] == "explain"
    st = c.post(f"/api/sessions/{sid}/answer", json={"value": "In 2025 revenue grew 31% to $182M and on-time "
                                                  "delivery rose from 92.1% to 97.4% after we launched a route "
                                                  "planner in April 2025, measured in our operations report."}).json()
    while st["input"].get("mode") == "followup":
        st = c.post(f"/api/sessions/{sid}/skip", json={}).json()
    st = c.post(f"/api/sessions/{sid}/answer", json={"value": "- Revenue up 31% to $182M\n- On-time 97.4%"}).json()
    assert st["meter"]["raw"] == 184 and st["meter"]["first_unlock"]
    bad = c.post(f"/api/sessions/{sid}/answer", json={"qid": "D1", "value": "x"})
    assert bad.status_code == 400 and "error" in bad.json()
    m = c.get(f"/api/sessions/{sid}/matches").json()
    code = m["groups"][0]["items"][0]["code"]
    d = c.post(f"/api/sessions/{sid}/picks", json={"codes": [code]}).json()["drafts"][0]
    assert c.post(f"/api/sessions/{sid}/drafts/{d['id']}/approve").status_code == 400  # fields not confirmed
    for f in d["fields"]:
        c.post(f"/api/sessions/{sid}/drafts/{d['id']}/fields/{f['uid']}", json={"opened": True, "confirmed": True})
    out = c.post(f"/api/sessions/{sid}/drafts/{d['id']}/approve").json()["draft"]
    assert out["status"] == "approved" and "demo" in out["verify"]["message"]
    assert c.get("/").status_code == 200
    appmod.set_store(None)


def test_edited_shared_fact_is_offered_to_other_forms(store, calls, profiles):
    calls.use(replay.fake_model)
    eng = Engine.create(store, "demo")
    assert replay.drive_interview(eng, replay.ScriptedTester(profiles["company"]))
    m = eng.matches()
    org = [it["code"] for g in m["groups"] for it in g["items"] if it["form_id"] == 288][:2]
    essay = [it["code"] for g in m["groups"] for it in g["items"] if it["form_id"] == 273][:1]
    assert len(org) == 2 and essay
    drafts = eng.pick(org + essay)
    assert [d["code"] for d in drafts] == org + essay          # drafts keep the order they were picked in
    a, b = drafts[0], drafts[1]
    f = next(x for x in a["fields"] if x["uid"] == "fbbdf6e72d032")
    assert "97.4%" in f["text"]
    res = eng.edit_field(a["id"], f["uid"], f["text"].replace("97.4%", "97.6%"))
    offer = res["offer"]
    assert offer and {"old": "97.4%", "new": "97.6%"} in offer["pairs"]
    assert any(t["draft_id"] == b["id"] for t in offer["targets"])
    assert "D1" in [x["qid"] for x in offer["facts"]]
    ex = offer["targets"][0]["examples"][0]
    assert "97.4%" in ex["before"] and "97.6%" in ex["after"]       # the user sees the sentences that change
    assert any(t["draft_id"] == drafts[2]["id"] for t in offer["targets"])   # the essay uses the same fact
    changed = eng.propagate(offer["pairs"], offer["targets"], update_facts=True,
                            facts=[x["qid"] for x in offer["facts"]])
    assert changed >= 2
    other = eng.drafts_view(b["id"])
    assert "97.6%" in next(x for x in other["fields"] if x["uid"] == "fbbdf6e72d032")["text"]
    assert "97.6%" in eng.facts["D1"]["value"] and "97.4%" not in eng.facts["D1"]["value"]
    # edited text is the user's own words now, so it traces; nothing else changed silently
    assert not [c for c in other["fields"][1]["checks"] if c["kind"] == "trace" and c["level"] == "fix"]
    ev = [e for e in logs.read("events", eng.sid) if e["step"] == "user_correction"]
    assert len(ev) >= 2


def test_answer_change_from_review_refreshes_unedited_fields(store, calls, profiles):
    calls.use(replay.fake_model)
    eng = Engine.create(store, "demo")
    replay.drive_interview(eng, replay.ScriptedTester(profiles["company"]))
    m = eng.matches()
    code = next(it["code"] for g in m["groups"] for it in g["items"] if it["form_id"] == 288)
    d = eng.pick([code])[0]
    eng.goto("E1")
    eng.submit("On-time delivery rose from 92.1% in 2024 to 97.4% in 2025, compared with our own past.")
    while eng.current().get("mode") == "followup":
        eng.skip()
    d2 = eng.drafts_view(d["id"])
    e1 = next(x for x in d2["fields"] if x["uid"] == "fe56a65c875fe")
    assert "compared with our own past" in e1["text"] and not e1["confirmed"]
