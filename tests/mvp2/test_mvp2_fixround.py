"""Fix round (27 Nov): one test per major review item, plus the quick minor ones."""
import pytest
from foundation import gateway

from mvp2 import ai, checker, fieldmap, meter, replay, saver, writer
from mvp2.engine import Engine, UserError, _replace_tokens, _token_changes

ESSAY = "fc9e8364a069b"
ORG_ACH = "fbbdf6e72d032"
WHY = "fe56a65c875fe"


def _session(store, profile, picks=("org",)):
    eng = Engine.create(store, "demo")
    assert replay.drive_interview(eng, replay.ScriptedTester(profile))
    m = eng.matches()
    items = [it for g in m["groups"] for it in g["items"]]
    codes = []
    for want in picks:
        fid = {"org": 288, "essay": 273}[want]
        codes.append(next(it["code"] for it in items if it["form_id"] == fid and it["code"] not in codes))
    drafts = eng.pick(codes)
    return eng, drafts


# ---- 1. revisit Skip / "I don't know" keeps the answer and the drafts -----------------------------
@pytest.mark.parametrize("how", ["chip", "typed", "skip_word"])
def test_revisit_skip_keeps_answer_and_drafts(store, calls, profiles, how):
    calls.use(replay.fake_model)
    eng, drafts = _session(store, profiles["company"])
    before_fact = eng.facts["E1"]["value"]
    before_text = next(f["text"] for f in drafts[0]["fields"] if f["uid"] == WHY)
    assert before_text
    eng.goto("E1")
    assert eng.input_spec()["skip_label"] == "Keep my answer"
    if how == "chip":
        eng.skip()
    else:
        eng.submit("I don't know" if how == "typed" else "skip")
    eng = Engine(store, eng.sid, clients={})
    assert eng.facts["E1"]["status"] == "answered" and eng.facts["E1"]["value"] == before_fact
    d = eng.drafts_view(drafts[0]["id"])
    assert next(f["text"] for f in d["fields"] if f["uid"] == WHY) == before_text
    assert 288 in meter.fillable_forms(eng.facts)
    assert eng.current().get("mode") == "done"


def test_revisit_skip_keeps_setup_answers_too(store, calls, profiles):
    calls.use(replay.fake_model)
    eng, _ = _session(store, profiles["company"])
    eng.goto("employees")
    eng.submit("I don't know")
    assert meter.value(eng.facts, "employees") == 640


# ---- 2. propagation replaces whole tokens only, never years or bare digits ------------------------
def test_propagation_is_whole_token_and_skips_years_and_single_digits():
    text = "In January 2025 revenue reached $1.5M, up 25%, across 5 regions."
    assert _replace_tokens(text, [("5", "6")]) == text.replace(" 5 ", " 6 ")      # only the bare 5
    assert _token_changes(text, text.replace(" 5 ", " 6 ")) == []                # bare digit: no offer
    assert _token_changes(text, text.replace("2025", "2026")) == []              # year: no offer
    pairs = _token_changes(text, text.replace("$1.5M", "$1.6M"))
    assert pairs == [("$1.5M", "$1.6M")]
    out = _replace_tokens(text, pairs)
    assert out == "In January 2025 revenue reached $1.6M, up 25%, across 5 regions."
    assert _replace_tokens("up 25% and 125% and 2.5x", [("25%", "26%")]) == "up 26% and 125% and 2.5x"


def test_propagate_ignores_unsafe_pairs_sent_by_a_client(store, calls, profiles):
    calls.use(replay.fake_model)
    eng, drafts = _session(store, profiles["company"], picks=("org", "essay"))
    before = eng.facts["D1"]["value"]
    targets = [{"draft_id": d["id"], "uid": f["uid"]} for d in drafts for f in d["fields"]]
    eng.propagate([{"old": "5", "new": "6"}, {"old": "2025", "new": "2026"}], targets, facts=["D1"])
    assert eng.facts["D1"]["value"] == before


# ---- 3. traceability compares whole values and whole names -----------------------------------------
def test_traceability_compares_whole_values_and_names():
    corpus = "Revenue $182M in 2025. Opened a hub in Atlanta."
    bad = checker.untraceable("Opened 20 new terminals, bought 202 trucks, hired 18 drivers.", corpus)
    assert {"20", "202", "18"} <= set(bad)
    assert "Atlas" in checker.untraceable("Partnered with Atlas.", corpus)
    assert checker.untraceable("Revenue reached $182 million in 2025 in Atlanta.", corpus) == []
    assert checker.untraceable("Atlanta's hub", corpus) == []


# ---- 4. an accepted chat suggestion does not whitelist itself --------------------------------------
def test_chat_suggestion_with_invented_items_stays_flagged(store, calls, profiles):
    def fake(step, messages, system, schema, tools):
        if step.startswith("writer.edit"):
            return {"data": {"text": "On-time delivery beat Atlas Freight by 250 basis points.", "gaps": []}}
        return replay.fake_model(step, messages, system, schema, tools)
    calls.use(fake)
    eng, drafts = _session(store, profiles["company"], picks=("org", "essay"))
    did = drafts[0]["id"]
    prop = eng.chat_edit(did, WHY, "make it punchier")
    assert {"Atlas", "250"} <= set(prop["untraceable"])          # shown with the suggestion
    res = eng.edit_field(did, WHY, prop["proposal"])           # the user accepts it
    trace = [c for c in res["field"]["checks"] if c["kind"] == "trace" and c["level"] == "fix"]
    assert trace and "Atlas" in trace[0]["items"]
    assert "Atlas" not in eng.corpus() and "250" not in eng.corpus()
    d = eng.drafts_view(did)
    assert any("not in your answers" in b for b in d["blockers"])
    # a fact the user types themselves is theirs: a warning, not a blocker
    res2 = eng.edit_field(did, WHY, "On-time delivery rose to 97.4%, and 14 new routes opened.")
    levels = {c["level"] for c in res2["field"]["checks"] if c["kind"] == "trace"}
    assert "fix" not in levels and "warn" in levels


# ---- 5. pre-2025 trap facts never reach achievement boxes, essay included --------------------------
@pytest.mark.parametrize("model", ["fake", "down"])
@pytest.mark.parametrize("pid", ["company", "individual_team"])
def test_traps_stay_out_of_essay_and_achievements(store, calls, profiles, pid, model):
    if model == "fake":
        calls.use(replay.fake_model)
    else:
        def down(*a):
            raise RuntimeError("model unavailable")
        calls.use(down)
    p = profiles[pid]
    eng, drafts = _session(store, p, picks=("essay",) if pid == "individual_team" else ("org", "essay"))
    trap_years = {"2021", "2022", "2023"} if pid == "individual_team" else {"2022", "2023"}
    for d in eng.drafts_view():
        for f in d["fields"]:
            if f["uid"] in fieldmap.ACHIEVEMENT_FIELDS:
                for para in f["text"].split("\n\n"):
                    if para.startswith("Background:"):
                        assert "seed" not in para.lower() and "award" not in para.lower()
                        continue
                    assert not any(y in para for y in trap_years), (f["uid"], para)
                assert not [c for c in f["checks"] if c["kind"] == "window" and c["level"] == "fix"]


def test_old_achievement_sentence_blocks_but_labelled_background_passes():
    f = next(x for x in fieldmap.answer_fields(273) if x["uid"] == ESSAY)
    corpus = "Founded in 2009 by two drivers. Won a state award in 2023. Revenue $182M in 2025."
    bad = checker.check_field(f, "Revenue reached $182M in 2025. In 2023 it won a state award.", corpus)
    assert any(c["kind"] == "window" and c["level"] == "fix" for c in bad)
    ok = checker.check_field(f, "Background: Founded in 2009 by two drivers.\n\nRevenue reached $182M in 2025.", corpus)
    assert not any(c["kind"] == "window" for c in ok)
    award_bg = checker.check_field(f, "Background: In 2023 it won a state award.\n\nRevenue $182M in 2025.", corpus)
    assert any(c["kind"] == "window" and c["level"] == "fix" for c in award_bg)


# ---- 6. one output-token cap for every call; truncated replies are failures ------------------------
def test_every_model_call_uses_the_shared_cap(store, calls, profiles, monkeypatch):
    seen = []
    orig = gateway.Gateway.generate

    def spy(self, **kw):
        seen.append((kw.get("step"), kw.get("max_output_tokens")))
        return orig(self, **kw)
    monkeypatch.setattr(gateway.Gateway, "generate", spy)
    calls.use(replay.fake_model)
    eng, drafts = _session(store, profiles["company"], picks=("org", "essay"))
    eng.explain("E1")
    eng.example("E1")
    eng.chat_edit(drafts[0]["id"], WHY, "shorter")
    assert seen and all(cap is None for _, cap in seen), [x for x in seen if x[1] is not None]


def test_truncated_reply_is_a_failure(monkeypatch):
    def truncated(self, **kw):
        return gateway.Result(text="This is half a sent", data=None, finish_reason="MAX_TOKENS")
    monkeypatch.setattr(gateway.Gateway, "generate", truncated)
    assert ai.text("t-trunc", "helper.explain", "x") is None
    assert ai.call("t-trunc2", "helper.explain", "x") is None


# ---- minor items -----------------------------------------------------------------------------------
def test_nudges_show_fees():
    facts = {k: {"value": v, "status": "answered"} for k, v in dict(
        opener=["organization"], usa=True, employees=640, revenue=182000000, industry="Transportation",
        sector="business_services", D1="a", D2="b").items()}
    n = [x for x in meter.nudges(facts) if x["form_id"] == 288][0]
    assert n["fees"]["min"] >= 0 and "$" in n["text"] and "fee" in n["text"]


def test_release_date_after_window_end_is_flagged():
    f = next(x for x in fieldmap.answer_fields(275) if x["uid"] == "f9e019e3b8a80")
    res = checker.check_field(f, "Released June 3, 2027", "Released June 3, 2027")
    assert any(c["kind"] == "window" and c["level"] == "fix" and "March 11, 2027" in c["msg"] for c in res)


def test_save_retry_does_not_reattach_files(store, calls, profiles, l1):
    calls.use(replay.fake_model)
    client = l1()
    eng = Engine.create(store, "l1", prefill={}, clients={}, l1_info={"signed_in": True})
    eng.clients[eng.sid] = client
    client.register_test_entrant()
    replay.drive_interview(eng, replay.ScriptedTester(profiles["company"]))
    eng.add_link("https://example.com/report", "Report")
    m = eng.matches()
    code = next(it["code"] for g in m["groups"] for it in g["items"] if it["form_id"] == 288)
    d = eng.pick([code])[0]
    for f in d["fields"]:
        eng.confirm_field(d["id"], f["uid"])
    out = eng.approve(d["id"])
    assert out["status"] == "verified"
    eng.store.update_draft(d["id"], status="saved_unverified")       # pretend the read-back failed
    with pytest.raises(UserError):
        eng.edit_field(d["id"], WHY, "changed")                       # locked once approved
    eng.save(d["id"])
    nom = client.fake.noms[out["nomination_id"]]
    assert len([x for x in nom["supporting_materials"] if x["type"] == "url"]) == 1


def test_metrics_count_reasks_and_fills_apart(store, calls, profiles):
    calls.use(replay.fake_model)
    eng, drafts = _session(store, profiles["company"])
    asked = eng.metrics["questions_asked"]
    eng.goto("E1")
    eng.skip()
    assert eng.metrics["questions_asked"] == asked and eng.metrics.get("revisits") == 1
