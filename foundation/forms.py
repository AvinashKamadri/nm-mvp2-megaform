"""Form reader for the three frozen pilot forms (snapshot/forms/<id>.json). Shared, identical in both repos.

Data only: what each Stevie form asks, which fields the written path shows, and their character limits.

  form = load_form(288)
  form.written_choice          -> ("f4970ed2d1327", "Written answers to the questions")
  form.answer_fields()         -> the questions to answer on the written path (no radio, no video fields, no info)
  form.field(uid).limit        -> the label's "(up to N characters)", else the backend max_chars
"""
import json
import re
from dataclasses import dataclass, field as dc_field
from functools import lru_cache

from . import config

PILOT_FORM_IDS = (288, 273, 275)
ANSWER_TYPES_WITH_LIMIT = ("text", "textarea")
_LIMIT_PAREN = re.compile(r"\(\s*up to ([\d,]+) characters\s*\)", re.I)
_LIMIT_ANY = re.compile(r"\bup to ([\d,]+) characters\b", re.I)
_OPTIONAL = re.compile(r"^\s*(?:\d+\.\s*)?optional\b", re.I)


def clean_text(s):
    """Label text as shown to people: mojibake (U+FFFD) -> apostrophe, whitespace collapsed."""
    if s is None:
        return ""
    return re.sub(r"\s+", " ", str(s).replace("�", "'")).strip()


def label_limit(label):
    """Characters allowed by the label ('(up to 1,250 characters)'), or None when the label states none."""
    m = _LIMIT_PAREN.findall(label or "") or _LIMIT_ANY.findall(label or "")
    return int(m[-1].replace(",", "")) if m else None


@dataclass(frozen=True)
class Field:
    uid: str
    sequence: int
    type: str                 # textarea | text | file | radio | info
    label: str                # clean text
    limit: int | None         # characters: label's "(up to N characters)", else max_chars (None for radio/info/file)
    max_chars: int | None     # backend limit (about 2x the label limit)
    required: bool            # effective on the written path
    optional: bool            # label starts "Optional"
    group_uid: str | None
    options: tuple = ()
    instruction: str = ""
    path: str = "always"      # choice (the video/written radio) | written | video | always | hidden


@dataclass(frozen=True)
class Form:
    id: int
    name: str
    version: str              # snapshot updated_at
    fields: list = dc_field(hash=False)
    written_choice: tuple = ()   # (radio_uid, option_value)
    video_choice: tuple = ()     # (radio_uid, option_value), never used by the adapter
    field_groups: list = dc_field(default_factory=list, hash=False)

    def field(self, uid):
        for f in self.fields:
            if f.uid == uid:
                return f
        raise KeyError(f"form {self.id} has no field {uid!r}")

    def answer_fields(self):
        """Fields shown on the written path, excluding the radio, video-only fields and info text."""
        return [f for f in self.fields if f.path in ("written", "always") and f.type != "info"
                and f.uid != self.written_choice[0]]


@lru_cache(maxsize=None)
def _raw_text(form_id):
    p = config.SNAPSHOT_DIR / "forms" / f"{int(form_id)}.json"
    if not p.exists():
        raise KeyError(f"no frozen form {form_id} (pilot forms: {', '.join(map(str, PILOT_FORM_IDS))})")
    return p.read_text(encoding="utf-8")


def raw_form(form_id):
    """The frozen form JSON exactly as snapshotted (a fresh copy)."""
    return json.loads(_raw_text(form_id))


def _rule_ok(rule, answers):
    """Same show/hide semantics as the Stevie backend and verify_real_form.py."""
    if not rule:
        return True
    got = set(answers.get(rule.get("field"), []))
    vals = set(rule.get("value") or [])
    op = rule.get("op", "equals")
    if op in ("equals", "in"):
        return bool(got & vals)
    if op in ("not_equals", "not_in"):
        return not (got & vals)
    if op == "answered":
        return bool(got)
    return True


def _choices(raw):
    groups = [g for g in raw.get("field_groups") or [] if g.get("visible_when")]
    ctrl = {g["visible_when"]["field"] for g in groups}
    ctrl |= {f["visible_when"]["field"] for f in raw["dynamic_fields"] if f.get("visible_when")}
    if len(ctrl) != 1:
        raise ValueError(f"form {raw.get('id')}: expected one controlling video/written radio, found {sorted(ctrl)}")
    radio_uid = ctrl.pop()
    radio = next(f for f in raw["dynamic_fields"] if f.get("uid") == radio_uid)
    rules = [g["visible_when"] for g in groups if g["visible_when"]["field"] == radio_uid]
    video = next((v for r in rules for v in r.get("value") or [] if "video" in v.lower()), None)
    written = next((v for r in rules for v in r.get("value") or [] if v != video), None)
    options = radio.get("options") or []
    if written not in options or (video is not None and video not in options):
        raise ValueError(f"form {raw.get('id')}: written option {written!r} is not one of the radio options")
    return radio_uid, written, video


def _build(raw):
    radio_uid, written, video = _choices(raw)
    groups = {g["uid"]: g for g in raw.get("field_groups") or []}

    def visible(f, choice):
        answers = {radio_uid: [choice]} if choice else {}
        g = groups.get(f.get("group_uid")) or {}
        return _rule_ok(f.get("visible_when"), answers) and _rule_ok(g.get("visible_when"), answers)

    fields = []
    for f in sorted(raw["dynamic_fields"], key=lambda x: x.get("sequence", 0)):
        uid = f.get("uid")
        on_w, on_v = visible(f, written), visible(f, video)
        path = ("choice" if uid == radio_uid else "always" if on_w and on_v else "written" if on_w
                else "video" if on_v else "hidden")
        label = clean_text(f.get("label"))
        ftype = f.get("type", "")
        max_chars = f.get("max_chars")
        limit = None
        if ftype in ANSWER_TYPES_WITH_LIMIT:
            limit = label_limit(label) or max_chars
            if limit and max_chars:
                limit = min(limit, max_chars)
        optional = bool(_OPTIONAL.match(label))
        required = (path == "choice") or (path in ("written", "always") and ftype != "info"
                                          and bool(f.get("required")) and not optional)
        fields.append(Field(uid=uid, sequence=int(f.get("sequence") or 0), type=ftype, label=label, limit=limit,
                            max_chars=max_chars, required=required, optional=optional,
                            group_uid=f.get("group_uid"), options=tuple(clean_text(o) for o in f.get("options") or []),
                            instruction=clean_text(f.get("instruction")), path=path))
    return Form(id=int(raw["id"]), name=clean_text(raw.get("name")), version=str(raw.get("updated_at") or ""),
                fields=fields, written_choice=(radio_uid, written), video_choice=(radio_uid, video),
                field_groups=list(raw.get("field_groups") or []))


def load_form(form_id: int) -> Form:
    """One of the frozen pilot forms (288 Organization, 273 Essay, 275 Product/Service)."""
    return _build(raw_form(form_id))


def form_from_json(form_json) -> Form:
    """Build a Form from any Stevie form JSON (for example a live L1 form) with the same rules."""
    return _build(form_json)


_COMPARED = ("type", "sequence", "required", "max_chars", "min_chars", "group_uid")
_OPTION_TYPES = ("radio", "select", "checkbox", "file")


def drift(form_id, live_form_json) -> list:
    """Differences between the frozen snapshot and a live (L1) form; [] when they ask the same questions.
    Ids, edition and timestamps are ignored (L1 renumbers them)."""
    snap = raw_form(form_id)
    live = live_form_json or {}
    out = []
    if clean_text(snap.get("name")) != clean_text(live.get("name")):
        out.append(f"name: snapshot {clean_text(snap.get('name'))!r} vs live {clean_text(live.get('name'))!r}")
    sf = {f.get("uid"): f for f in snap.get("dynamic_fields") or []}
    lf = {f.get("uid"): f for f in live.get("dynamic_fields") or []}
    for uid in sorted(sf.keys() - lf.keys(), key=str):
        out.append(f"field {uid}: missing on the live form")
    for uid in sorted(lf.keys() - sf.keys(), key=str):
        out.append(f"field {uid}: only on the live form ({clean_text(lf[uid].get('label'))[:60]!r})")
    for uid in sorted(sf.keys() & lf.keys(), key=str):
        a, b = sf[uid], lf[uid]
        for k in _COMPARED:
            if (a.get(k) or None) != (b.get(k) or None):
                out.append(f"field {uid}: {k} {a.get(k)!r} vs live {b.get(k)!r}")
        if clean_text(a.get("label")) != clean_text(b.get("label")):
            out.append(f"field {uid}: label differs")
        if a.get("type") in _OPTION_TYPES and [clean_text(o) for o in a.get("options") or []] != \
                [clean_text(o) for o in b.get("options") or []]:
            out.append(f"field {uid}: options differ")
        if (a.get("visible_when") or None) != (b.get("visible_when") or None):
            out.append(f"field {uid}: visible_when differs")
    sg = {g.get("uid"): g for g in snap.get("field_groups") or []}
    lg = {g.get("uid"): g for g in live.get("field_groups") or []}
    for uid in sorted(sg.keys() ^ lg.keys(), key=str):
        out.append(f"group {uid}: {'missing on the live form' if uid in sg else 'only on the live form'}")
    for uid in sorted(sg.keys() & lg.keys(), key=str):
        if (sg[uid].get("visible_when") or None) != (lg[uid].get("visible_when") or None):
            out.append(f"group {uid}: visible_when differs")
    return out
