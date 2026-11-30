"""MVP 2's own field map: which mega question fills which field of each pilot form.

Source data: `mvp2/data/megaform_map.json` and `megaform_needs.json` (pilot forms only).
Labels, limits and the required flag come from the live form schema through `foundation.forms`.
"""
import json
from functools import lru_cache
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"

PILOT_FORMS = {273: "essay", 288: "organization", 275: "product_service"}
FORM_ID_BY_NAME = {v: k for k, v in PILOT_FORMS.items()}
FORM_TITLE = {273: "Essay form", 288: "Organization form", 275: "Product or service form"}

# Plain titles for the review cards (the live label is shown underneath).
FIELD_TITLE = {
    "fddcc3f4d151a": "History and past performance",
    "fbbdf6e72d032": "Achievements since January 1, 2025",
    "fe56a65c875fe": "Why the achievements are unique or significant",
    "f1af6c6588855": "How your attachments back up the claims (optional)",
    "fc9e8364a069b": "The essay",
    "fb7a5515c86e5": "Chief accomplishments (up to 10 bullets)",
    "f3806097d2ee0": "How your attachments back up the claims (optional)",
    "f9e019e3b8a80": "Release or update date",
    "fd91c87ed7c30": "Features, functions and benefits",
    "fbe23beb537f4": "Market performance, reception and testimonials",
    "f515bc4eb4fa6": "How your attachments back up the claims (optional)",
}

# The essay box is composed mainly from D1 and enriched with these answers when the user gave them.
ESSAY_UID = "fc9e8364a069b"
ESSAY_ENRICH = ["C1", "E1", "D2"]
BULLETS_UID = "fb7a5515c86e5"
# Fields that hold achievements: only facts dated in the eligibility window belong here.
ACHIEVEMENT_FIELDS = {"fbbdf6e72d032", "fc9e8364a069b", "fb7a5515c86e5", "fe56a65c875fe",
                      "fd91c87ed7c30", "fbe23beb537f4"}
HISTORY_FIELDS = {"fddcc3f4d151a"}
DATE_FIELDS = {"f9e019e3b8a80"}

NON_ANSWER_IDS = {"B1", "B2", "B3", "instruction"}


@lru_cache(maxsize=1)
def _map_rows():
    return json.loads((DATA_DIR / "megaform_map.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _needs():
    return json.loads((DATA_DIR / "megaform_needs.json").read_text(encoding="utf-8"))


def needs(form_id):
    """Mega questions a form needs before it can be filled."""
    return list(_needs()["need"].get(str(form_id), []))


def optional(form_id):
    return list(_needs()["opt"].get(str(form_id), []))


def sources(form_id):
    """uid -> mega ids, for the form's answer fields (radio, video and info rows dropped)."""
    out = {}
    for r in _map_rows():
        if r["form_id"] != form_id:
            continue
        mega = [m for m in r["mega"] if m not in NON_ANSWER_IDS]
        if mega:
            out[r["uid"]] = mega
    return out


def forms_using(mega_id):
    """Pilot forms that need this mega question."""
    return [fid for fid in PILOT_FORMS if mega_id in needs(fid)]


def answer_fields(form_id):
    """The form's written-path answer fields, merged with MVP 2's mapping.

    Each item: uid, title, label, type, limit, required, optional, sources (mega ids; [] = not in our map).
    """
    from foundation import forms
    form = forms.load_form(form_id)
    srcs = sources(form_id)
    out = []
    for f in form.answer_fields():
        if f.type not in ("textarea", "text"):
            continue
        limit = f.limit or f.max_chars
        if f.max_chars:
            limit = min(limit, f.max_chars) if limit else f.max_chars
        out.append({
            "uid": f.uid,
            "title": FIELD_TITLE.get(f.uid) or f.label[:80],
            "label": f.label,
            "type": f.type,
            "limit": int(limit or 0),
            "required": bool(f.required),
            "optional": bool(getattr(f, "optional", False)) or not f.required,
            "sources": srcs.get(f.uid, []),
        })
    return out


def form_version(form_id):
    from foundation import forms
    return forms.load_form(form_id).version
