"""MVP 2's own store (MySQL via SQLAlchemy Core): sessions, facts, drafts, the chat transcript and J1 files.

Facts are one row per question id per session (with status, source and an approved flag).
Drafts are one row per picked category. Nothing secret is stored (no passwords, no keys).
"""
import threading
import time
import uuid

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert

from . import db
from .db import drafts as T_DRAFTS
from .db import facts as T_FACTS
from .db import files as T_FILES
from .db import messages as T_MSGS
from .db import sessions as T_SESS

SESSION_JSON = ("flow", "entry", "metrics", "matches", "l1")
_clock = {"last": 0.0}
_clock_lock = threading.Lock()


def _now():
    """Strictly increasing timestamps within this process (time.time() can tick in ~16 ms steps on Windows),
    so rows created one after another keep their order."""
    with _clock_lock:
        t = max(time.time(), _clock["last"] + 1e-6)
        _clock["last"] = t
        return t


class Store:
    def __init__(self, engine=None):
        self.engine = engine or db.engine()
        db.ensure_schema(self.engine)

    # ---- sessions --------------------------------------------------------------------------------
    def create_session(self, mode, sid=None):
        sid = sid or "s-" + uuid.uuid4().hex[:12]
        now = _now()
        with self.engine.begin() as c:
            c.execute(insert(T_SESS).values(id=sid, created_at=now, updated_at=now, mode=mode, flow={}, entry={},
                                            metrics={}, matches=None, l1={}))
        return sid

    def get_session(self, sid):
        with self.engine.connect() as c:
            r = c.execute(select(T_SESS).where(T_SESS.c.id == sid)).mappings().first()
        if not r:
            return None
        out = {"id": r["id"], "created_at": r["created_at"], "updated_at": r["updated_at"], "mode": r["mode"]}
        for k in SESSION_JSON:
            out[k] = r[k] if r[k] is not None else ({} if k != "matches" else None)
        return out

    def update_session(self, sid, **cols):
        for k in cols:
            if k not in ("mode",) + SESSION_JSON:
                raise KeyError(k)
        cols["updated_at"] = _now()
        with self.engine.begin() as c:
            c.execute(update(T_SESS).where(T_SESS.c.id == sid).values(**cols))

    # ---- facts -----------------------------------------------------------------------------------
    def set_fact(self, sid, qid, value, status="answered", source="user", approved=True):
        row = dict(session_id=sid, qid=qid, value=value, status=status, source=source, approved=bool(approved),
                   updated_at=_now())
        stmt = mysql_insert(T_FACTS).values(**row)
        stmt = stmt.on_duplicate_key_update(value=stmt.inserted.value, status=stmt.inserted.status,
                                            source=stmt.inserted.source, approved=stmt.inserted.approved,
                                            updated_at=stmt.inserted.updated_at)
        with self.engine.begin() as c:
            c.execute(stmt)

    def facts(self, sid):
        with self.engine.connect() as c:
            rows = c.execute(select(T_FACTS).where(T_FACTS.c.session_id == sid)).mappings().all()
        return {r["qid"]: {"value": r["value"], "status": r["status"], "source": r["source"],
                           "approved": bool(r["approved"]), "updated_at": r["updated_at"]} for r in rows}

    def delete_fact(self, sid, qid):
        with self.engine.begin() as c:
            c.execute(delete(T_FACTS).where(T_FACTS.c.session_id == sid, T_FACTS.c.qid == qid))

    # ---- drafts ----------------------------------------------------------------------------------
    def create_draft(self, sid, code, form_id, fields, status="draft"):
        did = "d-" + uuid.uuid4().hex[:10]
        now = _now()
        with self.engine.begin() as c:
            c.execute(insert(T_DRAFTS).values(id=did, session_id=sid, code=code, form_id=form_id, status=status,
                                              fields=fields, nomination_id=None, category_id=None, verify=None,
                                              created_at=now, updated_at=now))
        return did

    @staticmethod
    def _draft_row(r):
        return {"id": r["id"], "session_id": r["session_id"], "code": r["code"], "form_id": r["form_id"],
                "status": r["status"], "fields": r["fields"] or [], "nomination_id": r["nomination_id"],
                "category_id": r["category_id"], "verify": r["verify"], "created_at": r["created_at"],
                "updated_at": r["updated_at"]}

    def drafts(self, sid):
        with self.engine.connect() as c:
            rows = c.execute(select(T_DRAFTS).where(T_DRAFTS.c.session_id == sid)
                             .order_by(T_DRAFTS.c.created_at, T_DRAFTS.c.id)).mappings().all()
        return [self._draft_row(r) for r in rows]

    def get_draft(self, did):
        with self.engine.connect() as c:
            r = c.execute(select(T_DRAFTS).where(T_DRAFTS.c.id == did)).mappings().first()
        return self._draft_row(r) if r else None

    def update_draft(self, did, **cols):
        for k in cols:
            if k not in ("fields", "verify", "status", "nomination_id", "category_id"):
                raise KeyError(k)
        cols["updated_at"] = _now()
        with self.engine.begin() as c:
            c.execute(update(T_DRAFTS).where(T_DRAFTS.c.id == did).values(**cols))

    def delete_draft(self, did):
        with self.engine.begin() as c:
            c.execute(delete(T_DRAFTS).where(T_DRAFTS.c.id == did))

    # ---- transcript ------------------------------------------------------------------------------
    def add_message(self, sid, role, kind, text, meta=None):
        with self.engine.begin() as c:
            res = c.execute(insert(T_MSGS).values(session_id=sid, ts=_now(), role=role, kind=kind, text=text,
                                                  meta=meta or {}))
            return res.inserted_primary_key[0]

    def messages(self, sid, after_id=0):
        with self.engine.connect() as c:
            rows = c.execute(select(T_MSGS).where(T_MSGS.c.session_id == sid, T_MSGS.c.id > int(after_id or 0))
                             .order_by(T_MSGS.c.id)).mappings().all()
        return [{"id": r["id"], "ts": r["ts"], "role": r["role"], "kind": r["kind"], "text": r["text"],
                 "meta": r["meta"] or {}} for r in rows]

    # ---- supporting files and links (J1) ---------------------------------------------------------
    def add_file(self, sid, kind, name, filename=None, url=None, content=None):
        fid = "f-" + uuid.uuid4().hex[:10]
        with self.engine.begin() as c:
            c.execute(insert(T_FILES).values(id=fid, session_id=sid, kind=kind, name=name, filename=filename, url=url,
                                             content=content, created_at=_now()))
        return fid

    def files(self, sid, with_content=False):
        cols = [T_FILES.c.id, T_FILES.c.kind, T_FILES.c.name, T_FILES.c.filename, T_FILES.c.url, T_FILES.c.created_at,
                func.coalesce(func.length(T_FILES.c.content), 0).label("size")]
        if with_content:
            cols.append(T_FILES.c.content)
        with self.engine.connect() as c:
            rows = c.execute(select(*cols).where(T_FILES.c.session_id == sid)
                             .order_by(T_FILES.c.created_at, T_FILES.c.id)).mappings().all()
        out = []
        for r in rows:
            d = {"id": r["id"], "kind": r["kind"], "name": r["name"], "filename": r["filename"], "url": r["url"],
                 "size": int(r["size"] or 0)}
            if with_content:
                d["content"] = r["content"]
            out.append(d)
        return out

    def delete_file(self, sid, fid):
        with self.engine.begin() as c:
            c.execute(delete(T_FILES).where(T_FILES.c.session_id == sid, T_FILES.c.id == fid))

    # ---- maintenance -------------------------------------------------------------------------------
    def delete_session(self, sid):
        """Remove everything stored for one session."""
        with self.engine.begin() as c:
            for t in db.ALL_TABLES:
                col = t.c.id if t is T_SESS else t.c.session_id
                c.execute(delete(t).where(col == sid))
