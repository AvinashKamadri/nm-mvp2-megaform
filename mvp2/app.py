"""MVP 2 web app: one JSON API (documented in README.md, "JSON API") + a plain HTML/CSS/JS client.

The HTML page in mvp2/static/ is just one client of the API; a production chat UI (for example an Astro
component on the Stevie site) can call the same endpoints. Settings come from environment variables.

Run: .venv/Scripts/python -m uvicorn mvp2.app:app --port 8102   (or: python -m mvp2)
"""
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from foundation import catalog, config, logs

from .engine import CLIENTS, Engine, UserError, session_lock
from .store import Store

STATIC = Path(__file__).resolve().parent / "static"
API_VERSION = "1"

app = FastAPI(title="Stevie Nomination Assistant - MVP 2 (mega-form-first)", version="0.1.0")
_store = None


def store():
    """The MySQL-backed store (DATABASE_URL); the schema is migrated on first use."""
    global _store
    if _store is None:
        _store = Store()
    return _store


def set_store(s):
    """Tests use a temporary database."""
    global _store
    _store = s


@app.exception_handler(UserError)
async def _user_error(request: Request, exc: UserError):
    return JSONResponse({"error": str(exc)}, status_code=400)


@app.exception_handler(KeyError)
async def _not_found(request: Request, exc: KeyError):
    return JSONResponse({"error": "Session not found. Start a new one."}, status_code=404)


def _engine(sid):
    return Engine(store(), sid)


def _l1_client(run_id):
    from foundation import stevie
    return stevie.L1Client(run_id=run_id)


# ---- program info --------------------------------------------------------------------------------
@app.get("/api/health")
def health():
    return {"ok": True, "api": API_VERSION, "mvp": config.MVP}


@app.get("/api/config")
def get_config():
    reachable = False
    try:
        reachable = bool(_l1_client("config-check").reachable())
    except Exception:
        reachable = False
    prog = catalog.program()
    return {"api": API_VERSION, "program": {"name": prog.get("name"), "abbr": prog.get("abbr"),
                                            "eligibility_period": prog.get("eligibility_period"),
                                            "deadlines": prog.get("deadlines")},
            "l1_reachable": reachable, "l1_base": config.L1_BASE_URL, "model": config.GEMINI_MODEL}


# ---- sessions ------------------------------------------------------------------------------------
def _prefill_from_user(u):
    """Entry details prefilled from the signed-in Stevie account (L1 current_user)."""
    u = dict(u or {})
    prof = u.get("profile") if isinstance(u.get("profile"), dict) else {}
    inner = prof.get("user") if isinstance(prof.get("user"), dict) else {}
    for src in (prof, inner):
        for k, v in src.items():
            if v not in (None, "") and not isinstance(v, (dict, list)):
                u.setdefault(k, v)
    org = u.get("organization_name") or u.get("organization") or u.get("company") or ""
    out = {"email": u.get("email") or "", "organization_name": org, "organization_city": u.get("city") or "",
           "organization_state": u.get("state") or "", "organization_country": u.get("country") or "",
           "org_website_url": u.get("website") or u.get("org_website_url") or ""}
    return {k: v for k, v in out.items() if v}


@app.post("/api/sessions")
def create_session(body: dict):
    mode = (body or {}).get("mode", "demo")
    if mode not in ("demo", "l1"):
        raise UserError("mode must be 'demo' or 'l1'")
    sid = "s-" + uuid.uuid4().hex[:12]
    prefill, l1_info = {}, {"signed_in": False}
    if mode == "l1":
        client = _l1_client(sid)
        if not client.reachable():
            return JSONResponse({"error": "Stevie's test system (L1) isn't reachable from here right now. "
                                          "Use demo mode, or try again when L1 is up."}, status_code=503)
        try:
            email, password = client.register_test_entrant()
            client.sign_in(email, password)
            prefill = _prefill_from_user(client.current_user())
        except Exception as e:
            logs.log("events", sid, "l1_sign_in_failed", error=e.__class__.__name__)
            return JSONResponse({"error": f"Couldn't sign in to L1 ({e.__class__.__name__}). Try demo mode."},
                                status_code=502)
        CLIENTS[sid] = client
        l1_info = {"signed_in": True, "email": email}
    with session_lock(sid):
        eng = Engine.create(store(), mode, prefill=prefill, sid=sid, l1_info=l1_info)
        return eng.state()


@app.get("/api/sessions/{sid}")
def get_state(sid: str, after: int = 0):
    with session_lock(sid):
        return _engine(sid).state(after_id=after)


def _act(sid, fn, after=0):
    with session_lock(sid):
        eng = _engine(sid)
        fn(eng)
        return eng.state(after_id=after)


@app.post("/api/sessions/{sid}/answer")
def answer(sid: str, body: dict):
    return _act(sid, lambda e: e.submit(body.get("value"), qid=body.get("qid")), body.get("after", 0))


@app.post("/api/sessions/{sid}/skip")
def skip(sid: str, body: dict):
    return _act(sid, lambda e: e.skip(body.get("qid")), body.get("after", 0))


@app.post("/api/sessions/{sid}/explain")
def explain(sid: str, body: dict):
    return _act(sid, lambda e: e.explain(body.get("qid")), body.get("after", 0))


@app.post("/api/sessions/{sid}/example")
def example(sid: str, body: dict):
    return _act(sid, lambda e: e.example(body.get("qid")), body.get("after", 0))


@app.post("/api/sessions/{sid}/help")
def help_me(sid: str, body: dict):
    return _act(sid, lambda e: e.help_start(body.get("qid")), body.get("after", 0))


@app.post("/api/sessions/{sid}/goto")
def goto(sid: str, body: dict):
    return _act(sid, lambda e: e.goto(body["qid"]), body.get("after", 0))


@app.post("/api/sessions/{sid}/answer-more")
def answer_more(sid: str, body: dict):
    return _act(sid, lambda e: e.answer_more(body.get("questions") or []), body.get("after", 0))


# ---- matches, picks, review ----------------------------------------------------------------------
@app.get("/api/sessions/{sid}/matches")
def matches(sid: str, refresh: int = 0):
    with session_lock(sid):
        return _engine(sid).matches(refresh=bool(refresh))


@app.post("/api/sessions/{sid}/picks")
def picks(sid: str, body: dict):
    with session_lock(sid):
        return {"drafts": _engine(sid).pick(body.get("codes") or [])}


@app.get("/api/sessions/{sid}/drafts")
def drafts(sid: str):
    with session_lock(sid):
        return {"drafts": _engine(sid).drafts_view()}


@app.delete("/api/sessions/{sid}/drafts/{did}")
def unpick(sid: str, did: str):
    with session_lock(sid):
        eng = _engine(sid)
        eng.unpick(did)
        return {"drafts": eng.drafts_view()}


@app.post("/api/sessions/{sid}/drafts/{did}/fields/{uid}")
def field(sid: str, did: str, uid: str, body: dict):
    with session_lock(sid):
        eng = _engine(sid)
        offer = None
        if body.get("opened"):
            eng.open_field(did, uid)
        if "text" in body:
            offer = eng.edit_field(did, uid, body["text"])["offer"]
        if "confirmed" in body:
            eng.confirm_field(did, uid, bool(body["confirmed"]))
        return {"draft": eng.drafts_view(did), "offer": offer}


@app.post("/api/sessions/{sid}/drafts/{did}/fields/{uid}/chat")
def field_chat(sid: str, did: str, uid: str, body: dict):
    with session_lock(sid):
        return _engine(sid).chat_edit(did, uid, body.get("instruction") or "")


@app.post("/api/sessions/{sid}/drafts/{did}/fields/{uid}/refresh")
def field_refresh(sid: str, did: str, uid: str):
    with session_lock(sid):
        eng = _engine(sid)
        eng.refresh_field(did, uid)
        return {"draft": eng.drafts_view(did)}


@app.post("/api/sessions/{sid}/propagate")
def propagate(sid: str, body: dict):
    with session_lock(sid):
        eng = _engine(sid)
        n = eng.propagate(body.get("pairs") or [], body.get("targets") or [], bool(body.get("update_facts", True)),
                          facts=body.get("facts"))
        return {"changed": n, "drafts": eng.drafts_view()}


@app.post("/api/sessions/{sid}/drafts/{did}/approve")
def approve(sid: str, did: str):
    with session_lock(sid):
        return {"draft": _engine(sid).approve(did)}


@app.post("/api/sessions/{sid}/drafts/{did}/reopen")
def reopen(sid: str, did: str):
    with session_lock(sid):
        return {"draft": _engine(sid).reopen(did)}


@app.post("/api/sessions/{sid}/drafts/{did}/save")
def save(sid: str, did: str):
    with session_lock(sid):
        return {"draft": _engine(sid).save(did)}


# ---- files and links (J1) ------------------------------------------------------------------------
@app.post("/api/sessions/{sid}/links")
def add_link(sid: str, body: dict):
    with session_lock(sid):
        eng = _engine(sid)
        eng.add_link(body.get("url"), body.get("name"))
        return {"files": store().files(sid)}


@app.post("/api/sessions/{sid}/files")
async def add_file(sid: str, file: UploadFile = File(...), name: str = Form(None)):
    content = await file.read()
    with session_lock(sid):
        eng = _engine(sid)
        eng.add_file(file.filename, content, name)
        return {"files": store().files(sid)}


@app.delete("/api/sessions/{sid}/files/{fid}")
def remove_file(sid: str, fid: str):
    with session_lock(sid):
        _engine(sid).remove_file(fid)
        return {"files": store().files(sid)}


@app.get("/api/sessions/{sid}/metrics")
def metrics(sid: str):
    with session_lock(sid):
        eng = _engine(sid)
        return {"metrics": eng.metrics, "cost": logs.run_cost(sid)}


# ---- static client -------------------------------------------------------------------------------
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


@app.get("/")
def index():
    return FileResponse(str(STATIC / "index.html"))
