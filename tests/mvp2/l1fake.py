"""A fake L1 transport for tests: an in-memory imitation of the Stevie backend endpoints that
`foundation.stevie.L1Client` calls, plugged in through `L1Client(transport=...)`. The real adapter code
(payload building, validation, read-back verification) runs unchanged on top of it."""
import json
import re
from urllib.parse import parse_qs, urlsplit

from foundation import catalog, forms

L1_FORM_OFFSET = 1000          # L1 renumbers forms; the field uids stay the same
PROGRAM = {"id": 31, "abbr": "ABA", "name": "The 2027 American Business Awards",
           "editions": [{"id": 216, "active": True}]}
ENTRY_KEYS = ("name", "organization_name", "organization_city", "organization_state", "organization_country",
              "organization_size", "organization_industry", "organization_description", "email", "org_website_url")
SAVED_NEEDS = ("name", "organization_name", "organization_city", "organization_country", "organization_size",
               "organization_description", "organization_industry", "email")


class Resp:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body
        self.text = "" if body is None else json.dumps(body)

    def json(self):
        if self._body is None:
            raise ValueError("no body")
        return self._body


class FakeL1Transport:
    def __init__(self, up=True):
        self.up = up
        self.users = {}
        self.noms = {}
        self.next_id = 5000
        self.log = []            # (method, path) of every request

    # requests.Session-compatible entry point used by L1Client
    def request(self, method, url, headers=None, json=None, data=None, files=None, timeout=None):
        parts = urlsplit(url)
        path, q = parts.path, parse_qs(parts.query)
        self.log.append((method, path))
        if not self.up:
            import requests
            raise requests.ConnectionError("L1 down")
        if path == "/livez":
            return Resp(200, {"ok": True})
        if path == "/register/" and method == "POST":
            self.users[json["email"]] = {"password": json["password"], "first_name": json["first_name"],
                                         "last_name": json["last_name"], "profile": json.get("profile") or {}}
            return Resp(201, {"id": len(self.users)})
        if path == "/token_obtain/" and method == "POST":
            u = self.users.get(json.get("email"))
            if not u or u["password"] != json.get("password"):
                return Resp(401, {"detail": "bad credentials"})
            self.current = json["email"]
            return Resp(200, {"access": "access-token", "refresh": "refresh-token"})
        if path == "/token_refresh/":
            return Resp(200, {"access": "access-token"})
        if not (headers or {}).get("Authorization", "").startswith("JWT "):
            return Resp(401, {"detail": "not signed in"})
        if path == "/current_user/":
            u = self.users[self.current]
            return Resp(200, {"email": self.current, "first_name": u["first_name"], "last_name": u["last_name"],
                              "profile": {"country": u["profile"].get("country"),
                                          "organization_name": u["profile"].get("organization_name")}})
        if path == "/programs/list/":
            return Resp(200, {"data": [PROGRAM]})
        if path == "/categories/":
            rows = [self._cat_row(c) for c in catalog.categories()]
            s = (q.get("search") or [""])[0]
            if s:
                rows = [r for r in rows if r["code"].lower() == s.lower()]
            return Resp(200, {"data": rows})
        m = re.match(r"^/nomination_forms/(\d+)$", path)
        if m:
            return Resp(200, self._form_json(int(m.group(1))))
        if path == "/nominations/create/" and method == "POST":
            cat = next(c for c in catalog.categories() if c.live_category_id == int(json["category"]))
            self.next_id += 1
            l1fid = cat.form_id + L1_FORM_OFFSET
            self.noms[self.next_id] = {"id": self.next_id, "status": "incomplete",
                                       "category": {"id": cat.live_category_id, "nomination_form": l1fid},
                                       "form_response": {"nomination_form": l1fid, "responses": [],
                                                         "is_non_english": None},
                                       "shipping_address": None, "supporting_materials": []}
            return Resp(201, {"id": self.next_id, "status": "incomplete",
                              "form_response": {"nomination_form": l1fid}})
        m = re.match(r"^/nominations/(\d+)$", path)
        if m:
            nid = int(m.group(1))
            nom = self.noms.get(nid)
            if nom is None:
                return Resp(404, {"detail": "not found"})
            if method == "GET":
                return Resp(200, self._nom_view(nom))
            if method == "DELETE":
                del self.noms[nid]
                return Resp(204)
            if method == "PATCH":
                for k in ENTRY_KEYS:
                    if k in json:
                        nom[k] = json[k]
                fr = json.get("form_response") or {}
                nom["form_response"].update({"responses": fr.get("responses", []),
                                             "is_non_english": fr.get("is_non_english")})
                if "shipping_address" in json:
                    nom["shipping_address"] = dict(json["shipping_address"])
                if all(str(nom.get(k) or "").strip() for k in SAVED_NEEDS):
                    nom["status"] = "saved"
                return Resp(200, self._nom_view(nom))
        if path == "/nomination_urls/" and method == "POST":
            self.noms[int(json["nominee"])]["supporting_materials"].append(
                {"type": "url", "url": json["url"], "name": json["name"]})
            return Resp(201, {"id": 1})
        if path == "/nomination_attachments/" and method == "POST":
            fname, content, ctype = files["attachment"]
            self.noms[int(data["nominee"])]["supporting_materials"].append(
                {"type": "attachment", "name": data["attachment_name"], "size": len(content)})
            return Resp(201, {"id": 2})
        return Resp(404, {"detail": f"no fake route for {method} {path}"})

    def _cat_row(self, c):
        return {"id": c.live_category_id, "code": c.code, "name": c.name,
                "nomination_form": c.form_id + L1_FORM_OFFSET, "nomination_form_name": c.form,
                "category_group": c.group}

    def _form_json(self, l1fid):
        j = forms.raw_form(l1fid - L1_FORM_OFFSET)
        j["id"] = l1fid
        return j

    def _nom_view(self, nom):
        v = json.loads(json.dumps(nom))
        v["form_response"]["nomination_form"] = self._form_json(nom["category"]["nomination_form"])
        return v
