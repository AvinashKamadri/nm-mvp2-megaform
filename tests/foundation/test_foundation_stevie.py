import copy
import json
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from foundation import config, forms, stevie
from foundation.stevie import EntryDetails, ForbiddenTarget, L1Client, L1Error, ShippingAddress

BASE = "http://localhost:18000"
M59_ID, A21_ID = 9059, 9121
ENTRY_FIELDS = ("name", "organization_name", "organization_city", "organization_state", "organization_country",
                "organization_size", "organization_description", "organization_industry", "email", "org_website_url")
SAVED_REQUIRED = ("name", "organization_name", "organization_city", "organization_country", "organization_size",
                  "organization_description", "organization_industry", "email")
ANSWERS_288 = {"fddcc3f4d151a": "Founded in 2009 as a regional carrier; a 3PL in six states since 2019.",
               "fbbdf6e72d032": "Revenue $182M in 2025, up 31%. On-time delivery 92.1% -> 97.4%.",
               "fe56a65c875fe": "Empty miles down 18% after launching TideRoute."}


class FakeResponse:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body
        self.text = "" if body is None else json.dumps(body)

    def json(self):
        if self._body is None:
            raise ValueError("no body")
        return self._body


class FakeL1:
    """In-memory stand-in for the Stevie L1 API, with the backend's draft rules:
    status 'saved' only when all eight entry fields are in the PATCH; a PATCH replaces the responses list;
    nomination_form must be the L1 form id; a PATCH carrying shipping_address fails with 409 (the backend cannot
    create a shipping address for a draft). mangle_answers=True stores a different text (to test verify)."""

    def __init__(self, mangle_answers=False):
        self.mangle_answers = mangle_answers
        self.calls = []
        self.users, self.access, self.refresh = {}, {}, {}
        self.noms = {}
        self.next_id = 500
        self.expire_next = False
        self.deny_delete = False
        org, essay = forms.raw_form(288), forms.raw_form(273)
        org["id"], essay["id"] = 26, 17
        self.forms = {26: org, 17: essay}
        self.categories = [
            {"id": M59_ID, "code": "M59", "name": "Achievement in Customer Satisfaction", "nomination_form": 26,
             "nomination_form_name": org["name"], "category_group": 188},
            {"id": A21_ID, "code": "A21", "name": "Achievement in Management - Health Products & Services",
             "nomination_form": 17, "nomination_form_name": essay["name"], "category_group": 186},
        ]

    # -- helpers --
    def _new_id(self):
        self.next_id += 1
        return self.next_id

    def _detail(self, n):
        cat = next(c for c in self.categories if c["id"] == n["category"])
        out = {k: n.get(k) for k in ENTRY_FIELDS}
        out.update({"id": n["id"], "status": n["status"],
                    "category": {"id": cat["id"], "code": cat["code"], "nomination_form": cat["nomination_form"]},
                    "form_response": {"id": n["fr_id"], "nomination_form": copy.deepcopy(self.forms[n["form"]]),
                                      "responses": copy.deepcopy(n["responses"]),
                                      "is_non_english": n["is_non_english"]},
                    "shipping_address": copy.deepcopy(n["shipping"]),
                    "supporting_materials": copy.deepcopy(n["materials"])})
        return out

    # -- transport --
    def request(self, method, url, headers=None, timeout=None, **kw):
        parts = urlsplit(url)
        path, q = parts.path, parse_qs(parts.query)
        body = kw.get("json")
        self.calls.append({"method": method, "path": path, "query": q, "json": copy.deepcopy(body),
                           "data": kw.get("data"), "files": kw.get("files"), "headers": dict(headers or {})})
        if path == "/livez":
            return FakeResponse(200, {"status": "ok"})
        if path == "/register/":
            if body["email"] in self.users:
                return FakeResponse(409, {"detail": "already exists"})
            self.users[body["email"]] = body["password"]
            return FakeResponse(200, {"detail": "User registered successfully."})
        if path == "/token_obtain/":
            if self.users.get(body.get("email")) != body.get("password"):
                return FakeResponse(401, {"detail": "Incorrect password for this account."})
            n = self._new_id()
            self.access[f"acc-{n}"] = body["email"]
            self.refresh[f"ref-{n}"] = body["email"]
            return FakeResponse(200, {"access": f"acc-{n}", "refresh": f"ref-{n}"})
        if path == "/token_refresh/":
            email = self.refresh.get(body.get("refresh"))
            if not email:
                return FakeResponse(401, {"detail": "bad refresh"})
            n = self._new_id()
            self.access[f"acc-{n}"] = email
            return FakeResponse(200, {"access": f"acc-{n}"})
        token = (headers or {}).get("Authorization", "").replace("JWT ", "")
        if path == "/programs/list/":
            return FakeResponse(200, [{"id": 4, "abbr": "ABA", "editions": [{"id": 3, "active": False},
                                                                           {"id": 4, "active": True}]}])
        if token not in self.access:
            return FakeResponse(401, {"detail": "Given token not valid"})
        if self.expire_next:
            self.expire_next = False
            del self.access[token]
            return FakeResponse(401, {"detail": "Token is expired"})
        if path == "/current_user/":
            return FakeResponse(200, {"user": {"email": self.access[token]}})
        if path == "/categories/":
            rows = [c for c in self.categories if q.get("program") == ["4"]]
            if "search" in q:
                rows = [c for c in rows if q["search"][0].lower() in (c["code"] + c["name"]).lower()]
            return FakeResponse(200, {"data": rows})
        if path.startswith("/nomination_forms/"):
            f = self.forms.get(int(path.rsplit("/", 1)[1]))
            return FakeResponse(200, f) if f else FakeResponse(404, {"detail": "Not found."})
        if path == "/nominations/create/":
            cat = next(c for c in self.categories if c["id"] == body["category"])
            nid = self._new_id()
            self.noms[nid] = {"id": nid, "category": cat["id"], "form": cat["nomination_form"],
                              "fr_id": self._new_id(), "status": "incomplete", "responses": [],
                              "is_non_english": None, "shipping": None, "materials": [], "email": self.access[token]}
            return FakeResponse(201, {"id": nid, "status": "incomplete", "category": cat["id"],
                                      "form_response": {"nomination_form": cat["nomination_form"], "responses": []}})
        if path.startswith("/nominations/"):
            nid = int(path.rsplit("/", 1)[1])
            n = self.noms.get(nid)
            if n is None:
                return FakeResponse(404, {"detail": "Nominee not found."})
            if method == "GET":
                return FakeResponse(200, self._detail(n))
            if method == "DELETE":
                if self.deny_delete:
                    return FakeResponse(403, {"detail": "no"})
                del self.noms[nid]
                return FakeResponse(204)
            if method == "PATCH":
                if n["status"] not in ("incomplete", "saved", "rejected"):
                    return FakeResponse(403, {"detail": "You can only edit nominations while they are draft."})
                fr = body.get("form_response") or {}
                if fr.get("nomination_form") is not None and fr["nomination_form"] not in self.forms:
                    return FakeResponse(409, {"detail": "Unable to update this nomination right now."})
                if "shipping_address" in body:
                    return FakeResponse(409, {"detail": "Unable to update this nomination right now."})
                for k in ENTRY_FIELDS:
                    if k in body:
                        n[k] = body[k]
                if "responses" in fr:
                    uids = {f["uid"] for f in self.forms[n["form"]]["dynamic_fields"]}
                    n["responses"] = [r for r in fr["responses"] if r.get("uid") in uids]
                    if self.mangle_answers and len(n["responses"]) > 1:
                        n["responses"][1] = dict(n["responses"][1], answers=["changed by the server"])
                if "is_non_english" in fr:
                    n["is_non_english"] = fr["is_non_english"]
                n["status"] = "saved" if all(body.get(k) for k in SAVED_REQUIRED) else "incomplete"
                return FakeResponse(200, self._detail(n))
        if path == "/nomination_urls/":
            n = self.noms[int(body["nominee"])]
            item = {"id": self._new_id(), "type": "url", "name": body["name"], "url": body["url"],
                    "position": len(n["materials"]) + 1}
            n["materials"].append(item)
            return FakeResponse(201, {"id": item["id"], "nominee": n["id"], "url": item["url"], "name": item["name"]})
        if path == "/nomination_attachments/":
            data, files = kw["data"], kw["files"]
            n = self.noms[int(data["nominee"])]
            filename, content, ctype = files["attachment"]
            item = {"id": self._new_id(), "type": "attachment", "name": data["attachment_name"],
                    "url": f"https://l1-media.example/{filename}", "position": len(n["materials"]) + 1}
            n["materials"].append(item)
            return FakeResponse(201, {"id": item["id"], "nominee": n["id"], "attachment": item["url"],
                                      "attachment_name": item["name"]})
        return FakeResponse(404, {"detail": f"no route {method} {path}"})

    def last(self, method, path_prefix):
        return [c for c in self.calls if c["method"] == method and c["path"].startswith(path_prefix)][-1]


def shipping():
    return ShippingAddress(first_name="Dana", last_name="Lee", email="awards@harborline.example",
                           organization_name="Harborline Freight Systems, Inc.", phone="+1 614 555 0100",
                           address1="100 Dock Street", city="Columbus", state="OH", zipcode="43215", country="US")


def entry(employees=640, **change):
    e = EntryDetails(name="Harborline Freight Systems, Inc.", organization_name="Harborline Freight Systems, Inc.",
                     organization_city="Columbus", organization_state="OH", organization_country="US",
                     employees=employees, organization_industry="Logistics & Supply Chain",
                     organization_description="Third-party logistics and freight company serving six US states.",
                     email="awards@harborline.example")
    for k, v in change.items():
        setattr(e, k, v)
    return e


@pytest.fixture
def fake():
    return FakeL1()


@pytest.fixture
def client(fake):
    c = L1Client(BASE, run_id="test-run", transport=fake)
    c.register_test_entrant(org="Harborline")
    return c


@pytest.mark.parametrize("base", ["https://api.stevieawards.com", "https://aba.stevieawards.com/x",
                                  "https://www.the-stevie-awards.com", "http://stevie-awards.com:8000",
                                  "HTTPS://API.STEVIEAWARDS.COM", "ftp://localhost:18000"])
def test_refuses_live_stevie_and_odd_addresses(base):
    with pytest.raises(ForbiddenTarget):
        L1Client(base, transport=FakeL1())


def test_register_runs_only_on_local_l1(fake):
    with pytest.raises(ForbiddenTarget):
        L1Client("http://l1.internal:8000", transport=fake).register_test_entrant()
    assert not fake.calls


def test_register_and_sign_in(fake):
    c = L1Client(BASE, transport=fake)
    email, password = c.register_test_entrant(first="Ada", last="Test", org="Acme")
    assert email.startswith("assistant.check+nm-") and email.endswith("@flashbacklabs.com")
    assert len(password) >= 20
    reg = fake.last("POST", "/register/")["json"]
    assert reg["profile"] == {"user": {"email": email, "first_name": "Ada", "last_name": "Test"},
                              "country": "US", "organization_name": "Acme"}
    assert c.current_user()["user"]["email"] == email
    assert fake.last("GET", "/current_user/")["headers"]["Authorization"].startswith("JWT acc-")
    c2 = L1Client(BASE, transport=fake)
    with pytest.raises(L1Error) as e:
        c2.sign_in(email, "wrong")
    assert e.value.status == 401 and "wrong" not in str(e.value)


def test_requires_sign_in(fake):
    with pytest.raises(L1Error) as e:
        L1Client(BASE, transport=fake).get_nomination(1)
    assert "not signed in" in str(e.value)


def test_find_category(client):
    cat = client.find_category("ABA", "M59")
    assert cat["id"] == M59_ID and cat["nomination_form"] == 26 and cat["edition"] == 4 and cat["program"] == 4
    assert client.find_category("aba", "a21")["id"] == A21_ID
    with pytest.raises(L1Error):
        client.find_category("ABA", "Z99")


def test_full_draft_flow(client, fake):
    cat = client.find_category("ABA", "M59")
    nid = client.create_nomination(cat["id"])
    res = client.save_full_draft(nid, entry(), 288, ANSWERS_288)
    assert res["status"] == "saved"
    assert res["_nm"]["warnings"] == [] and res["_nm"]["shipping_saved"] is False
    assert res["_nm"]["l1_form_id"] == 26 and res["_nm"]["form_id"] == 288

    body = fake.last("PATCH", f"/nominations/{nid}")["json"]
    fr = body["form_response"]
    assert fr["nomination_form"] == 26 and fr["is_non_english"] is False
    assert fr["responses"][0] == {"sequence": 1, "uid": "f4970ed2d1327",
                                  "answers": ["Written answers to the questions"]}
    sent = {r["uid"]: r["answers"] for r in fr["responses"][1:]}
    assert sent == {**{k: [v] for k, v in ANSWERS_288.items()}, "f1af6c6588855": [""]}
    assert [r["sequence"] for r in fr["responses"]] == [1, 5, 6, 7, 8]
    assert body["category"] == M59_ID and body["organization_size"] == "500-999"
    assert "shipping_address" not in body
    for k in SAVED_REQUIRED:
        assert body[k]

    client.add_url(nid, "https://harborline.example/memphis-hub", "Press release: Memphis hub")
    client.add_attachment(nid, "revenue-2025.pdf", b"%PDF-1.4 test", "Audited revenue summary")
    att = fake.last("POST", "/nomination_attachments/")
    assert att["data"] == {"nominee": str(nid), "attachment_name": "Audited revenue summary"}
    assert att["files"]["attachment"] == ("revenue-2025.pdf", b"%PDF-1.4 test", "application/pdf")

    v = client.verify_draft(nid, cat["id"], ANSWERS_288, entry(),
                            urls=[{"url": "https://harborline.example/memphis-hub",
                                   "name": "Press release: Memphis hub"}],
                            attachments=["Audited revenue summary"])
    assert v.ok, v.diffs
    assert v.checks == {"exists_in_category": True, "status_saved": True, "answers_equal": True,
                        "entry_details_present": True, "attachments_present": True}
    assert v.diffs == [] and v.notes == []

    assert client.delete_draft(nid) is True
    gone = client.verify_draft(nid, cat["id"], ANSWERS_288, entry())
    assert not gone.ok and not gone.checks["exists_in_category"] and "not found" in gone.diffs[0]


def test_save_accepts_the_l1_form_id_and_essay_form(client, fake):
    nid = client.create_nomination(M59_ID)
    assert client.save_full_draft(nid, entry(), 26, ANSWERS_288)["status"] == "saved"
    nid2 = client.create_nomination(A21_ID)
    essay = {"fc9e8364a069b": "Essay text.", "fb7a5515c86e5": "- one\n- two", "f3806097d2ee0": "See attachments."}
    res = client.save_full_draft(nid2, entry(), 273, essay)
    fr = fake.last("PATCH", f"/nominations/{nid2}")["json"]["form_response"]
    assert fr["nomination_form"] == 17
    assert fr["responses"][0]["answers"] == ["An essay of up to 4,900 characters"]
    assert res["status"] == "saved" and client.verify_draft(nid2, A21_ID, essay, entry()).ok


def test_wrong_form_for_the_category_is_refused(client):
    nid = client.create_nomination(M59_ID)
    with pytest.raises(ValueError):
        client.save_full_draft(nid, entry(), 273, {"fc9e8364a069b": "x"})


def test_answer_validation(client):
    nid = client.create_nomination(M59_ID)
    with pytest.raises(ValueError):
        client.save_full_draft(nid, entry(), 288, {"f16e7a43ed30f": "video link"})  # video-only field
    with pytest.raises(ValueError):
        client.save_full_draft(nid, entry(), 288, {"fddcc3f4d151a": "x" * 3001})  # over Stevie's max_chars
    with pytest.raises(ValueError):
        client.save_full_draft(nid, entry(), 288, {"f4970ed2d1327": "A video of up to five (5) minutes"})
    res = client.save_full_draft(nid, entry(), 288, {"f4970ed2d1327": "Written answers to the questions",
                                                     "fddcc3f4d151a": "x" * 1300})
    assert any("up to 1250" in w for w in res["_nm"]["warnings"])


def test_entry_validation(client):
    nid = client.create_nomination(M59_ID)
    for bad in (entry(organization_city=""), entry(employees=None), entry(email="not-an-email"),
                entry(name="x" * 256)):
        with pytest.raises(ValueError):
            client.save_full_draft(nid, bad, 288, ANSWERS_288)
    assert client.save_full_draft(nid, entry(organization_state=""), 288, ANSWERS_288)["status"] == "saved"


def test_shipping_is_never_sent(client, fake):
    nid = client.create_nomination(M59_ID)
    res = client.save_full_draft(nid, entry(shipping=shipping()), 288, ANSWERS_288)  # the fake 409s if it is sent
    assert res["status"] == "saved" and res["_nm"]["shipping_saved"] is False
    assert res["_nm"]["warnings"] == [stevie.SHIPPING_IGNORED]
    patches = [x for x in fake.calls if x["method"] == "PATCH"]
    assert len(patches) == 1 and "shipping_address" not in patches[0]["json"]
    v = client.verify_draft(nid, M59_ID, ANSWERS_288, entry(shipping=shipping()))
    assert v.ok and set(v.checks) == {"exists_in_category", "status_saved", "answers_equal",
                                      "entry_details_present", "attachments_present"}


def test_verify_detects_differences(client, fake):
    nid = client.create_nomination(M59_ID)
    client.save_full_draft(nid, entry(), 288, ANSWERS_288)
    fake.noms[nid]["responses"][1]["answers"] = ["Edited elsewhere"]
    fake.noms[nid]["organization_city"] = "Dayton"
    v = client.verify_draft(nid, M59_ID, ANSWERS_288, entry(), urls=["https://missing.example"],
                            attachments=["Missing file"])
    assert not v.ok
    assert v.checks["exists_in_category"] and v.checks["status_saved"]
    assert not v.checks["answers_equal"] and not v.checks["entry_details_present"]
    assert not v.checks["attachments_present"]
    assert any("fddcc3f4d151a" in d for d in v.diffs) and any("organization_city" in d for d in v.diffs)
    assert not client.verify_draft(nid, A21_ID, ANSWERS_288, entry()).checks["exists_in_category"]
    fake.noms[nid]["responses"][0]["answers"] = ["A video of up to five (5) minutes"]
    assert any(d.startswith("radio") for d in client.verify_draft(nid, M59_ID, ANSWERS_288, entry()).diffs)


def test_verify_notes_do_not_fail_the_check(client, fake):
    nid = client.create_nomination(M59_ID)
    client.save_full_draft(nid, entry(), 288, ANSWERS_288)
    fake.noms[nid]["organization_state"] = "KY"
    fake.noms[nid]["is_non_english"] = None
    v = client.verify_draft(nid, M59_ID, ANSWERS_288, entry())
    assert v.ok and v.checks["entry_details_present"]
    assert any("organization_state" in n for n in v.notes) and any("language flag" in n for n in v.notes)
    fake.noms[nid]["organization_size"] = ""
    v = client.verify_draft(nid, M59_ID, ANSWERS_288, entry())
    assert not v.ok and "organization_size is empty" in v.diffs


def test_only_drafts_are_saved(client, fake):
    nid = client.create_nomination(M59_ID)
    fake.noms[nid]["status"] = "pending"
    with pytest.raises(ValueError):
        client.save_full_draft(nid, entry(), 288, ANSWERS_288)


def test_build_draft_payload_is_pure(fake):
    c = L1Client(BASE, transport=fake)
    payload, warnings = c.build_draft_payload(forms.load_form(275), entry(employees=120),
                                              {"f9e019e3b8a80": "February 18, 2025"},
                                              category_id=77, l1_form_id=19)
    assert not fake.calls and warnings == [] and "shipping_address" not in payload
    assert payload["form_response"]["is_non_english"] is False
    assert payload["form_response"]["nomination_form"] == 19
    assert [r["uid"] for r in payload["form_response"]["responses"]] == \
        ["f398caa8cde73", "f9e019e3b8a80", "fd91c87ed7c30", "fbe23beb537f4", "f515bc4eb4fa6"]
    assert payload["organization_size"] == "100-249" and payload["category"] == 77


def test_token_refresh_on_expiry(client, fake):
    nid = client.create_nomination(M59_ID)
    fake.expire_next = True
    assert client.get_nomination(nid)["id"] == nid
    assert any(x["path"] == "/token_refresh/" for x in fake.calls)


def test_calls_are_logged_without_secrets(fake, log_lines):
    c = L1Client(BASE, run_id="log-run", transport=fake)
    email, password = c.register_test_entrant()
    nid = c.create_nomination(M59_ID)
    c.save_full_draft(nid, entry(), 288, ANSWERS_288)
    rows = log_lines("stevie_calls")
    assert rows and all(r["run_id"] == "log-run" for r in rows)
    for r in rows:
        assert {"method", "path", "status", "latency_ms"} <= set(r)
    assert any(r["method"] == "PATCH" and r["status"] == 200 for r in rows)
    raw = (config.LOG_DIR / "stevie_calls.jsonl").read_text(encoding="utf-8")
    assert password not in raw and "acc-" not in raw and "ref-" not in raw and "JWT" not in raw
    assert ANSWERS_288["fddcc3f4d151a"] not in raw


@pytest.mark.parametrize("employees,value", [(1, "1-10"), (10, "1-10"), (11, "11-49"), (49, "11-49"),
                                             (50, "50-99"), (120, "100-249"), (230, "100-249"), (250, "250-499"),
                                             (640, "500-999"), (1000, "1000-4999"), (5000, "5000+"),
                                             ("51-200", "51-200"), (None, None)])
def test_organization_size_value(employees, value):
    assert stevie.organization_size_value(employees) == value


def test_organization_size_rejects_zero():
    with pytest.raises(ValueError):
        stevie.organization_size_value(0)


def test_reachable(fake):
    assert L1Client(BASE, transport=fake).reachable() is True

    class Down:
        def request(self, *a, **k):
            raise requests.ConnectionError("refused")
    assert L1Client(BASE, transport=Down()).reachable() is False


def test_delete_denied_returns_false(client, fake):
    nid = client.create_nomination(M59_ID)
    fake.deny_delete = True
    assert client.delete_draft(nid) is False


def test_l1_smoke_tool_against_the_fake(fake):
    from foundation.tools import l1_smoke
    lines = []
    assert l1_smoke.run(L1Client(BASE, transport=fake), "M59", out=lines.append) is True
    assert all(not x.startswith("FAIL") for x in lines) and lines[-1].startswith("PASS delete_draft")
    assert not fake.noms  # the draft was deleted
    assert any("L1 form 26 = pilot form 288" in x for x in lines)
    lines = []
    assert l1_smoke.run(L1Client(BASE, transport=FakeL1(mangle_answers=True)), "M59", out=lines.append) is False
    assert any(x.startswith("FAIL verify_draft") for x in lines) and lines[-1].startswith("PASS delete_draft")


def test_blocked_upload_types(client):
    nid = client.create_nomination(M59_ID)
    with pytest.raises(ValueError):
        client.add_attachment(nid, "tool.exe", b"MZ", "Tool")
    with pytest.raises(TypeError):
        client.add_attachment(nid, "a.pdf", "not bytes", "A")
