"""Stevie L1 persistence adapter: sign-in, drafts, supporting materials, read-back verification.
Shared, identical in both repos. L1 ONLY: any address containing a live Stevie host is refused.

Built on the proven entrant flow (stevie-live-catalog/verify_real_form.py) and the Stevie backend source:
  POST /register/ -> POST /token_obtain/ {email,password} -> access; header "Authorization: JWT <access>"
  GET /programs/list/ (active edition in editions[].active), GET /categories/?program=<id> (rows in "data")
  GET /nomination_forms/<id>, POST /nominations/create/ {"category": id}, GET|PATCH|DELETE /nominations/<id>
  POST /nomination_urls/ {nominee,url,name}, POST /nomination_attachments/ multipart (nominee, attachment,
  attachment_name).
A draft PATCH replaces the whole responses list, so save_full_draft always sends the written-path radio answer
plus every answer field, the entry details and the language flag (is_non_english=false) in one request.
The backend marks the draft "saved" when name, organization name/city/country/size/description/industry and
email are all in that request. Drafts carry no shipping address: the entrant PATCH cannot store one (the backend
would create a ShippingAddress without its required creator and never link it), so none is sent or verified.

Every call is logged to logs "stevie_calls" (method, path, status, latency). Request and response bodies,
passwords and tokens are never logged or printed.
"""
import mimetypes
import os
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

import requests

from . import config, forms, logs

DRAFT_STATUSES = ("incomplete", "saved", "rejected")
ENTRY_REQUIRED = ("name", "organization_name", "organization_city", "organization_country", "organization_size",
                  "organization_description", "organization_industry", "email")
ENTRY_MAX = {"name": 255, "organization_name": 255, "organization_city": 255, "organization_state": 255,
             "organization_country": 56, "organization_size": 51, "organization_industry": 255, "email": 255,
             "org_website_url": 255}
SHIPPING_FIELDS = ("first_name", "last_name", "email", "organization_name", "phone", "address1", "city", "state",
                   "zipcode", "country")
SHIPPING_IGNORED = ("EntryDetails.shipping is ignored: Stevie drafts carry no shipping address (the entrant save "
                    "cannot store one)")
# Stevie stores organization_size as free text (max 51). Buckets follow the entrant frontend examples in the
# backend ("1-10", "11-49", "5000+"); the middle buckets are an assumption to confirm with Stevie.
ORGANIZATION_SIZE_BUCKETS = ((1, 10, "1-10"), (11, 49, "11-49"), (50, 99, "50-99"), (100, 249, "100-249"),
                             (250, 499, "250-499"), (500, 999, "500-999"), (1000, 4999, "1000-4999"),
                             (5000, None, "5000+"))
BLOCKED_UPLOADS = (".exe", ".zip")
AUTH_PATHS = ("/register/", "/token_obtain/", "/token_refresh/")
REGISTER_HOSTS = ("localhost", "127.0.0.1", "::1")


class ForbiddenTarget(ValueError):
    """Raised for any address that looks like live Stevie."""


class L1Error(RuntimeError):
    def __init__(self, method, path, status, detail=""):
        self.method, self.path, self.status, self.detail = method, path, status, detail
        super().__init__(f"L1 {method} {path} -> HTTP {status}" + (f": {detail}" if detail else ""))


def assert_l1_url(url):
    low = str(url or "").lower()
    for part in config.FORBIDDEN_HOST_PARTS:
        if part in low:
            raise ForbiddenTarget(f"refusing a live Stevie address ({part}); this adapter talks to L1 only")
    if urlsplit(low).scheme not in ("http", "https"):
        raise ForbiddenTarget(f"not an http(s) address: {url!r}")


def organization_size_value(employees):
    """Employees (int) -> Stevie organization_size bucket; a string is taken as an exact Stevie value."""
    if employees is None or employees == "":
        return None
    if isinstance(employees, str):
        return employees.strip() or None
    n = int(employees)
    if n < 1:
        raise ValueError(f"employees must be at least 1, not {employees!r}")
    for lo, hi, label in ORGANIZATION_SIZE_BUCKETS:
        if n >= lo and (hi is None or n <= hi):
            return label
    return None


@dataclass
class ShippingAddress:
    first_name: str
    last_name: str
    email: str
    organization_name: str
    phone: str
    address1: str
    city: str
    state: str
    zipcode: str
    country: str


@dataclass
class EntryDetails:
    name: str                       # nomination title
    organization_name: str
    organization_city: str
    organization_state: str
    organization_country: str
    employees: int | str            # int -> mapped to Stevie's organization_size bucket; str -> sent as is
    organization_industry: str
    organization_description: str
    email: str
    org_website_url: str | None = None
    shipping: ShippingAddress | None = None   # optional and ignored: Stevie drafts carry no shipping address

    def payload(self):
        p = {"name": self.name, "organization_name": self.organization_name,
             "organization_city": self.organization_city, "organization_state": self.organization_state or "",
             "organization_country": self.organization_country,
             "organization_size": organization_size_value(self.employees),
             "organization_industry": self.organization_industry,
             "organization_description": self.organization_description, "email": self.email}
        if self.org_website_url:
            p["org_website_url"] = self.org_website_url
        return p


@dataclass
class VerifyResult:
    ok: bool
    checks: dict = field(default_factory=dict)   # exists_in_category, status_saved, answers_equal,
    diffs: list = field(default_factory=list)    # entry_details_present, attachments_present (all must be True)
    notes: list = field(default_factory=list)    # non-blocking differences (state, website, language flag)


def _validate_entry(entry):
    if not isinstance(entry, EntryDetails):
        raise TypeError("entry must be an EntryDetails")
    p = entry.payload()
    problems = [f"{k} is empty" for k in ENTRY_REQUIRED if not str(p.get(k) or "").strip()]
    problems += [f"{k} is longer than {n} characters" for k, n in ENTRY_MAX.items() if len(str(p.get(k) or "")) > n]
    if "@" not in str(p.get("email") or ""):
        problems.append("email is not an email address")
    if problems:
        raise ValueError("entry details: " + "; ".join(problems))
    return p


def _category_id(nom):
    c = nom.get("category")
    return c.get("id") if isinstance(c, dict) else c


def _form_of(nom):
    """(l1_form_id, l1_form_json_or_None) of a nomination read from L1."""
    fr = nom.get("form_response") or {}
    nf = fr.get("nomination_form")
    if isinstance(nf, dict):
        return nf.get("id"), nf
    if nf:
        return nf, None
    c = nom.get("category")
    return (c.get("nomination_form") if isinstance(c, dict) else None), None


def _first_diff(a, b):
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return i
    return min(len(a), len(b))


class L1Client:
    def __init__(self, base=None, run_id=None, transport=None, timeout=60):
        self.base = (base or config.L1_BASE_URL).rstrip("/")
        assert_l1_url(self.base)
        self.run_id = run_id
        self.timeout = timeout
        self._http = transport or requests.Session()
        self._access = None
        self._refresh = None
        self._creds = None          # (email, password) kept in memory only, to sign in again after expiry
        self._programs = None
        self._nom_forms = {}        # nomination id -> L1 form id (from create)

    # ---------- transport ----------
    def _log(self, step, method, path, status, t0, error=None):
        fields = {"method": method, "path": path, "status": status, "latency_ms": int((time.time() - t0) * 1000),
                  "ok": status is not None and 200 <= status < 300}
        if error:
            fields["error"] = error
        logs.log("stevie_calls", self.run_id, step, **fields)

    def _request(self, step, method, path, *, json_body=None, data=None, files=None, auth=True, timeout=None,
                 retry_auth=True):
        url = self.base + path
        assert_l1_url(url)
        headers = {"Accept": "application/json"}
        if auth:
            if not self._access:
                raise L1Error(method, path, 0, "not signed in (call sign_in or register_test_entrant first)")
            headers["Authorization"] = f"JWT {self._access}"
        t0 = time.time()
        try:
            resp = self._http.request(method, url, headers=headers, json=json_body, data=data, files=files,
                                      timeout=timeout or self.timeout)
        except requests.RequestException as e:
            self._log(step, method, path, None, t0, error=e.__class__.__name__)
            raise L1Error(method, path, 0, e.__class__.__name__) from None
        status = resp.status_code
        if status == 401 and auth and retry_auth:
            self._log(step, method, path, status, t0, error="token expired or invalid")
            if self._renew():
                return self._request(step, method, path, json_body=json_body, data=data, files=files, auth=auth,
                                     timeout=timeout, retry_auth=False)
            raise L1Error(method, path, status, "authentication failed")
        error = None
        if not 200 <= status < 300 and path not in AUTH_PATHS:
            error = self._detail(resp)[:200]
        self._log(step, method, path, status, t0, error=error)
        return resp

    @staticmethod
    def _detail(resp):
        try:
            j = resp.json()
        except ValueError:
            return (resp.text or "")[:300]
        if isinstance(j, dict):
            return str(j.get("detail") or j)[:300]
        return str(j)[:300]

    @staticmethod
    def _body(resp):
        if resp.status_code == 204 or not (resp.text or "").strip():
            return {}
        try:
            return resp.json()
        except ValueError:
            return {"_text": resp.text[:300]}

    def _json(self, step, method, path, ok=(200, 201), **kw):
        resp = self._request(step, method, path, **kw)
        if resp.status_code not in ok:
            detail = "" if path in AUTH_PATHS else self._detail(resp)
            raise L1Error(method, path, resp.status_code, detail)
        return self._body(resp)

    def _renew(self):
        if self._refresh:
            try:
                j = self._json("token_refresh", "POST", "/token_refresh/", json_body={"refresh": self._refresh},
                               auth=False)
                if j.get("access"):
                    self._access = j["access"]
                    self._refresh = j.get("refresh") or self._refresh
                    return True
            except L1Error:
                pass
        if self._creds:
            try:
                self.sign_in(*self._creds)
                return True
            except L1Error:
                return False
        return False

    # ---------- public API ----------
    def reachable(self) -> bool:
        """True when L1 answers GET /livez within 5 seconds."""
        try:
            return 200 <= self._request("reachable", "GET", "/livez", auth=False, timeout=5).status_code < 300
        except L1Error:
            return False

    def register_test_entrant(self, first="Test", last="Entrant", org="Test Org"):
        """Create a throwaway entrant on L1 and sign in. Returns (email, password); the password is generated in
        memory and never printed or logged (callers must not print it either)."""
        host = (urlsplit(self.base).hostname or "").lower()
        allowed = set(REGISTER_HOSTS) | {h.strip().lower() for h in os.environ.get("NM_L1_REGISTER_HOSTS", "").split(",")
                                         if h.strip()}
        if host not in allowed:
            raise ForbiddenTarget(f"register_test_entrant runs only against L1 on {sorted(allowed)}, not {host!r}")
        local = os.environ.get("NM_L1_TEST_EMAIL_LOCAL", "assistant.check")
        domain = os.environ.get("NM_L1_TEST_EMAIL_DOMAIN", "flashbacklabs.com")
        email = f"{local}+nm-{config.MVP}-{secrets.token_hex(4)}@{domain}".lower()
        password = "Nm-" + secrets.token_urlsafe(18)
        body = {"email": email, "password": password, "first_name": first, "last_name": last,
                "profile": {"user": {"email": email, "first_name": first, "last_name": last},
                            "country": "US", "organization_name": org}}
        self._json("register_test_entrant", "POST", "/register/", json_body=body, auth=False)
        self.sign_in(email, password)
        return email, password

    def sign_in(self, email, password):
        j = self._json("sign_in", "POST", "/token_obtain/", json_body={"email": email, "password": password},
                       auth=False)
        if j.get("mfa_required") or not j.get("access"):
            raise L1Error("POST", "/token_obtain/", 200, "no access token (MFA required?)")
        self._access, self._refresh = j["access"], j.get("refresh")
        self._creds = (email, password)
        return True

    def current_user(self) -> dict:
        return self._json("current_user", "GET", "/current_user/")

    def _program(self, abbr):
        if self._programs is None:
            j = self._json("programs", "GET", "/programs/list/", auth=bool(self._access))
            self._programs = j.get("data", j) if isinstance(j, dict) else j
        prog = next((p for p in self._programs if str(p.get("abbr", "")).upper() == abbr.upper()), None)
        if prog is None:
            raise L1Error("GET", "/programs/list/", 200, f"no program {abbr!r} on L1")
        ed = next((e for e in prog.get("editions") or [] if e.get("active")), None)
        return prog, ed

    def find_category(self, abbr, code) -> dict:
        """L1 category for a program abbreviation and category code: id, nomination_form, edition (+ name...)."""
        prog, ed = self._program(abbr)
        match = []
        for path in (f"/categories/?program={prog['id']}&search={quote(code)}", f"/categories/?program={prog['id']}"):
            j = self._json("find_category", "GET", path)
            rows = j.get("data", j) if isinstance(j, dict) else j
            match = ([c for c in rows if c.get("code") == code]
                     or [c for c in rows if str(c.get("code") or "").lower() == code.lower()])
            if match:
                break
        if not match:
            raise L1Error("GET", "/categories/", 200, f"no category {code!r} in {abbr} on L1")
        c = match[0]
        return {"id": c["id"], "code": c.get("code"), "name": c.get("name"), "nomination_form": c.get("nomination_form"),
                "nomination_form_name": c.get("nomination_form_name"), "category_group": c.get("category_group"),
                "edition": ed.get("id") if ed else None, "program": prog["id"]}

    def get_form(self, form_id) -> dict:
        return self._json("get_form", "GET", f"/nomination_forms/{int(form_id)}")

    def create_nomination(self, category_id) -> int:
        j = self._json("create_nomination", "POST", "/nominations/create/", json_body={"category": int(category_id)})
        nid = int(j["id"])
        fr = j.get("form_response") or {}
        if fr.get("nomination_form"):
            self._nom_forms[nid] = fr["nomination_form"]
        return nid

    def get_nomination(self, nomination_id) -> dict:
        return self._json("get_nomination", "GET", f"/nominations/{int(nomination_id)}")

    @staticmethod
    def _match_pilot(live_form):
        """The frozen pilot Form that an L1 form mirrors (same radio uid, else same name), or None."""
        uids = {f.get("uid") for f in (live_form or {}).get("dynamic_fields") or []}
        for pid in forms.PILOT_FORM_IDS:
            f = forms.load_form(pid)
            if f.written_choice[0] in uids:
                return f
        for pid in forms.PILOT_FORM_IDS:
            f = forms.load_form(pid)
            if f.name == forms.clean_text((live_form or {}).get("name")):
                return f
        return None

    def _pilot_form(self, form_id, l1_form_id, l1_form):
        """The frozen pilot Form behind form_id (a pilot id 288/273/275, or an L1 form id)."""
        if l1_form and l1_form_id is not None and int(form_id) == int(l1_form_id):
            found = self._match_pilot(l1_form)
        elif int(form_id) in forms.PILOT_FORM_IDS:
            return forms.load_form(int(form_id))
        else:
            found = self._match_pilot(self.get_form(form_id))
        if found is None:
            raise ValueError(f"form {form_id} is not one of the pilot forms {forms.PILOT_FORM_IDS}")
        return found

    def build_draft_payload(self, form, entry, answers, *, category_id, l1_form_id, l1_fields=None,
                            is_non_english=False):
        """The full PATCH body (pure; no network). Returns (payload, warnings)."""
        entry_payload = _validate_entry(entry)
        answers = dict(answers or {})
        radio_uid, written = form.written_choice
        if radio_uid in answers:
            if answers.pop(radio_uid) != written:
                raise ValueError("the video path is out of scope; the radio is always answered with the written option")
        fields = {f.uid: f for f in form.answer_fields()}
        unknown = sorted(set(answers) - set(fields))
        if unknown:
            raise ValueError(f"answers for fields not on form {form.id}'s written path: {unknown}")
        warnings = [SHIPPING_IGNORED] if entry.shipping is not None else []
        for uid, text in answers.items():
            f = fields[uid]
            text = "" if text is None else str(text)
            if f.type == "file" and text:
                raise ValueError(f"field {uid} is a file question; upload files with add_attachment instead")
            if f.max_chars and len(text) > f.max_chars:
                raise ValueError(f"answer {uid} has {len(text)} characters; Stevie's limit is {f.max_chars}")
            if f.limit and len(text) > f.limit:
                warnings.append(f"answer {uid} has {len(text)} characters; the form asks for up to {f.limit}")
            answers[uid] = text
        l1_fields = l1_fields or {}

        def seq(f):
            return (l1_fields.get(f.uid) or {}).get("sequence") or f.sequence

        responses = [{"sequence": seq(form.field(radio_uid)), "uid": radio_uid, "answers": [written]}]
        responses += [{"sequence": seq(f), "uid": f.uid, "answers": [answers.get(f.uid, "")]} for f in fields.values()]
        payload = dict(entry_payload)
        payload["category"] = int(category_id)
        payload["form_response"] = {"nomination_form": int(l1_form_id), "is_non_english": bool(is_non_english),
                                    "responses": responses}
        return payload, warnings

    def save_full_draft(self, nomination_id, entry, form_id, answers, is_non_english=False) -> dict:
        """One full PATCH of a draft: written-path radio answered automatically, every answer field included
        (unanswered ones as ""), the entry details and the language flag; never a shipping address. form_id may be
        the pilot id (288/273/275) or the L1 form id. Returns L1's nomination JSON plus "_nm" (warnings, ...)."""
        nid = int(nomination_id)
        nom = self.get_nomination(nid)
        status = nom.get("status")
        if status not in DRAFT_STATUSES:
            raise ValueError(f"nomination {nid} is {status!r}; only drafts can be saved")
        l1_form_id, l1_form = _form_of(nom)
        l1_form_id = l1_form_id or self._nom_forms.get(nid)
        if not l1_form_id:
            raise ValueError(f"nomination {nid} has no nomination form on L1")
        form = self._pilot_form(form_id, l1_form_id, l1_form)
        l1_fields = {f.get("uid"): f for f in (l1_form or {}).get("dynamic_fields") or []}
        if l1_fields and form.written_choice[0] not in l1_fields:
            raise ValueError(f"nomination {nid} uses L1 form {l1_form_id}, which is not pilot form {form.id}")
        payload, warnings = self.build_draft_payload(form, entry, answers, category_id=_category_id(nom),
                                                     l1_form_id=l1_form_id, l1_fields=l1_fields,
                                                     is_non_english=is_non_english)
        if l1_form:
            d = forms.drift(form.id, l1_form)
            if d:
                warnings.append(f"L1 form {l1_form_id} differs from snapshot {form.id}: " + "; ".join(d[:5]))
        res = self._json("save_full_draft", "PATCH", f"/nominations/{nid}", json_body=payload)
        if res.get("status") != "saved":
            warnings.append(f"status after save is {res.get('status')!r}, expected 'saved'")
        res = dict(res)
        res["_nm"] = {"warnings": warnings, "shipping_saved": False,  # drafts never carry a shipping address
                      "l1_form_id": l1_form_id, "category_id": _category_id(nom), "form_id": form.id}
        return res

    def add_url(self, nomination_id, url, name) -> dict:
        return self._json("add_url", "POST", "/nomination_urls/",
                          json_body={"nominee": int(nomination_id), "url": url, "name": name})

    def add_attachment(self, nomination_id, filename, content: bytes, name) -> dict:
        if not isinstance(content, (bytes, bytearray)):
            raise TypeError("content must be bytes")
        if os.path.splitext(filename.rstrip(". "))[1].lower() in BLOCKED_UPLOADS:
            raise ValueError(f"Stevie refuses {filename!r} uploads (.exe and .zip are blocked)")
        ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        return self._json("add_attachment", "POST", "/nomination_attachments/",
                          data={"nominee": str(int(nomination_id)), "attachment_name": name},
                          files={"attachment": (filename, bytes(content), ctype)})

    def delete_draft(self, nomination_id) -> bool:
        """Delete a draft (entrants may delete their own nominations). True when L1 deleted it."""
        resp = self._request("delete_draft", "DELETE", f"/nominations/{int(nomination_id)}")
        return resp.status_code in (200, 202, 204)

    def verify_draft(self, nomination_id, category_id, answers, entry, urls=(), attachments=()) -> VerifyResult:
        """Read the draft back from L1 and compare it with what the user approved. Checks (all must be True):
        exists_in_category, status_saved, answers_equal (and the radio is on the written option),
        entry_details_present (the 8 fields Stevie needs for "saved", each equal to the approved entry),
        attachments_present. Shipping is not part of a draft and is not checked; state, website and the language
        flag only produce notes. urls: url strings or {"url", "name"} dicts; attachments: names or {"name"} dicts."""
        checks = dict.fromkeys(("exists_in_category", "status_saved", "answers_equal", "entry_details_present",
                                "attachments_present"), False)
        diffs = []
        try:
            nom = self.get_nomination(nomination_id)
        except L1Error as e:
            if e.status in (403, 404):
                return VerifyResult(False, checks, [f"nomination {nomination_id} not found on L1 (HTTP {e.status})"])
            raise
        cat = _category_id(nom)
        checks["exists_in_category"] = cat is not None and int(cat) == int(category_id)
        if not checks["exists_in_category"]:
            diffs.append(f"category is {cat}, expected {category_id}")
        checks["status_saved"] = nom.get("status") == "saved"
        if not checks["status_saved"]:
            diffs.append(f"status is {nom.get('status')!r}, expected 'saved'")

        fr = nom.get("form_response") or {}
        stored = {r.get("uid"): r for r in fr.get("responses") or [] if isinstance(r, dict)}

        def stored_text(uid):
            got = (stored.get(uid) or {}).get("answers")
            if isinstance(got, list):
                return got[0] if got else None
            return got

        answer_diffs = []
        l1_form_id, l1_form = _form_of(nom)
        form = self._match_pilot(l1_form) if l1_form else None
        if form:
            radio_uid, written = form.written_choice
            if stored_text(radio_uid) != written:
                answer_diffs.append(f"radio {radio_uid} is {stored_text(radio_uid)!r}, expected {written!r}")
        for uid, text in (answers or {}).items():
            got, want = stored_text(uid), "" if text is None else str(text)
            if got != want:
                if got is None:
                    answer_diffs.append(f"answer {uid} is missing on L1")
                else:
                    answer_diffs.append(f"answer {uid} differs (L1 {len(str(got))} chars, approved {len(want)} chars, "
                                        f"first difference at {_first_diff(str(got), want)})")
        checks["answers_equal"] = not answer_diffs
        diffs += answer_diffs

        entry_diffs, notes = [], []
        want_entry = entry.payload()
        for k, v in want_entry.items():
            got = nom.get(k)
            if k in ENTRY_REQUIRED and not str(got or "").strip():
                entry_diffs.append(f"{k} is empty")
            elif (got or "") != (v or ""):
                text = f"{k} is {got!r}, expected {v!r}" if k != "organization_description" else f"{k} differs"
                (entry_diffs if k in ENTRY_REQUIRED else notes).append(text)
        if fr.get("is_non_english") not in (True, False):
            notes.append("language flag (is_non_english) is not set")
        checks["entry_details_present"] = not entry_diffs
        diffs += entry_diffs

        mats = nom.get("supporting_materials") or []
        have_urls = [(m.get("url"), m.get("name")) for m in mats if m.get("type") == "url"]
        have_att = [m.get("name") for m in mats if m.get("type") == "attachment"]
        mat_diffs = []
        for u in urls or ():
            want_url, want_name = (u.get("url"), u.get("name")) if isinstance(u, dict) else (u, None)
            if not any(h[0] == want_url and (want_name is None or h[1] == want_name) for h in have_urls):
                mat_diffs.append(f"url {want_url!r} is missing")
        for a in attachments or ():
            want_name = a.get("name") if isinstance(a, dict) else a
            if want_name not in have_att:
                mat_diffs.append(f"attachment {want_name!r} is missing")
        checks["attachments_present"] = not mat_diffs
        diffs += mat_diffs
        return VerifyResult(all(checks.values()), checks, diffs, notes)
