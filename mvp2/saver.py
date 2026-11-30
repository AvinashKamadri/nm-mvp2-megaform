"""Save + verify through `foundation.stevie` only, and only after the user approved the form.

create nomination (L1) -> one full draft save (answers + the 8 entry fields + language flag) ->
files and links -> read back with verify_draft. Never submits, never sets a status, never opens checkout.
"""
import time

from foundation import catalog, stevie

ENTRY_REQUIRED = ["name", "organization_name", "organization_city", "organization_state", "organization_country",
                  "organization_description", "email"]
# Lead decision (26 Nov): Stevie drafts become "saved" from the entry fields alone and Stevie collects the
# shipping address later, outside drafts, so the assistant never asks for one and never sends one.
LABELS = {"name": "nominee name", "organization_name": "organization name", "organization_city": "city",
          "organization_state": "state", "organization_country": "country",
          "organization_description": "organization description", "email": "contact email",
          "employees": "number of employees", "industry": "industry"}


def missing_entry(entry, employees=None, industry=None):
    """Plain names of the entry details still needed before Stevie can save a draft."""
    miss = [LABELS[k] for k in ENTRY_REQUIRED if k != "organization_state" and not str(entry.get(k) or "").strip()]
    if not employees:
        miss.append(LABELS["employees"])
    if not (industry or str(entry.get("industry_text") or "").strip()):
        miss.append(LABELS["industry"])
    if "@" not in str(entry.get("email") or "@"):
        miss.append("a valid contact email")
    return miss


def entry_details(entry, employees=None, industry=None, nominee_name=None):
    return stevie.EntryDetails(
        name=nominee_name or entry.get("name") or entry.get("organization_name"),
        organization_name=entry.get("organization_name"),
        organization_city=entry.get("organization_city"),
        organization_state=entry.get("organization_state") or "",
        organization_country=entry.get("organization_country"),
        employees=employees,
        organization_industry=industry or entry.get("industry_text") or "",
        organization_description=entry.get("organization_description"),
        email=entry.get("email"),
        org_website_url=entry.get("org_website_url") or None,
        shipping=None,
    )


def save_and_verify(client, draft, entry, answers, files=(), employees=None, industry=None, nominee_name=None,
                    is_non_english=False, already_added=(), log=None):
    """Returns a result dict: ok, stage, message, nomination_id, category_id, checks, diffs."""
    log = log or (lambda *a, **k: None)
    res = {"ok": False, "stage": "reach", "nomination_id": draft.get("nomination_id"),
           "category_id": draft.get("category_id"), "checks": {}, "diffs": []}
    try:
        if not client.reachable():
            time.sleep(2)                      # the L1 tunnel can blink; one quiet retry before giving up
            if not client.reachable():
                res["message"] = ("Stevie's test system (L1) isn't reachable right now. Your approved draft is "
                                  "kept here; you can save it later.")
                return res
        res["stage"] = "category"
        abbr = catalog.program().get("abbr", "ABA")
        if not res["category_id"]:
            cat = client.find_category(abbr, draft["code"])
            res["category_id"] = cat["id"]
        res["stage"] = "create"
        if not res["nomination_id"]:
            res["nomination_id"] = client.create_nomination(res["category_id"])
        ed = entry_details(entry, employees, industry, nominee_name)
        res["stage"] = "save"
        saved = client.save_full_draft(res["nomination_id"], ed, draft["form_id"], answers,
                                       is_non_english=is_non_english)
        res["warnings"] = list(((saved or {}).get("_nm") or {}).get("warnings") or [])
        res["stage"] = "attachments"
        # A retry on the same Stevie draft skips files and links that an earlier attempt already attached.
        urls, atts = [], []
        added = res["materials_added"] = [x for x in already_added] if draft.get("nomination_id") else []
        for f in files:
            if f["kind"] == "url":
                if f["id"] not in added:
                    client.add_url(res["nomination_id"], f["url"], f["name"])
                    added.append(f["id"])
                urls.append(f["url"])
            elif f["kind"] == "file" and f.get("content"):
                if f["id"] not in added:
                    client.add_attachment(res["nomination_id"], f["filename"], f["content"], f["name"])
                    added.append(f["id"])
                atts.append(f["name"])
        res["stage"] = "verify"
        vr = client.verify_draft(res["nomination_id"], res["category_id"], answers, ed, urls=urls, attachments=atts)
        res["checks"] = dict(vr.checks or {})
        res["diffs"] = list(vr.diffs or [])
        res["ok"] = bool(vr.ok)
        res["stage"] = "done"
        res["message"] = ("Saved on Stevie (L1) and verified by reading it back." if vr.ok else
                          "Saved, but the read-back check found differences.")
        return res
    except Exception as e:  # network, auth, backend validation
        log("save_failed", stage=res["stage"], error=e.__class__.__name__, detail=str(e)[:300])
        res["message"] = (f"Couldn't finish saving to Stevie (L1) at the '{res['stage']}' step: "
                          f"{str(e)[:160] or e.__class__.__name__}. Your approved draft is kept here.")
        return res
