"""Live L1 smoke test of the shared adapter. Run it only while the L1 tunnel is up; it refuses live Stevie.

  .venv/Scripts/python -m foundation.tools.l1_smoke [--code M59] [--keep]

Registers a throwaway entrant, creates a draft in ABA <code> (M59 uses the Organization form), saves a full draft
with short dummy answers (no shipping address: drafts carry none), adds one URL, reads it back with verify_draft,
then deletes the draft (unless --keep).
One line per step; the password and tokens are never printed. Exit 0 only when verify_draft is ok.
"""
import argparse
import sys

from foundation import config, stevie

SMOKE_URL = ("https://example.com/nm-foundation-smoke", "NM foundation smoke link")


def smoke_entry(email):
    return stevie.EntryDetails(name="NM foundation smoke test", organization_name="NM Smoke Test Org",
                               organization_city="Austin", organization_state="TX", organization_country="US",
                               employees=120, organization_industry="Computer Software",
                               organization_description="Automated smoke test of the shared foundation adapter.",
                               email=email)


def run(client, code="M59", keep=False, out=print) -> bool:
    if not client.reachable():
        out(f"SKIP L1 at {client.base} did not answer within 5 s (tunnel down?)")
        return False
    email, _password = client.register_test_entrant(first="NM", last="Smoke", org="NM Smoke Test Org")
    out("PASS register_test_entrant + sign_in")
    cat = client.find_category("ABA", code)
    out(f"PASS find_category ABA {code}: L1 category {cat['id']}, L1 form {cat['nomination_form']}")
    form = client._match_pilot(client.get_form(cat["nomination_form"]))
    if form is None:
        out(f"FAIL L1 form {cat['nomination_form']} is not one of the pilot forms")
        return False
    nid = client.create_nomination(cat["id"])
    out(f"PASS create_nomination {nid}")
    ok = False
    try:
        entry = smoke_entry(email)
        answers = {f.uid: f"Smoke answer to question {f.sequence}." for f in form.answer_fields()}
        res = client.save_full_draft(nid, entry, form.id, answers)
        nm = res.get("_nm", {})
        out(f"{'PASS' if res.get('status') == 'saved' else 'FAIL'} save_full_draft: status={res.get('status')!r}, "
            f"L1 form {nm.get('l1_form_id')} = pilot form {nm.get('form_id')}"
            + (f", warnings={nm.get('warnings')}" if nm.get("warnings") else ""))
        client.add_url(nid, *SMOKE_URL)
        out("PASS add_url")
        v = client.verify_draft(nid, cat["id"], answers, entry, urls=[{"url": SMOKE_URL[0], "name": SMOKE_URL[1]}])
        out(f"{'PASS' if v.ok else 'FAIL'} verify_draft {v.checks}" + (f" diffs={v.diffs}" if v.diffs else "")
            + (f" notes={v.notes}" if v.notes else ""))
        ok = v.ok
    finally:
        if not keep:
            out(f"{'PASS' if client.delete_draft(nid) else 'INFO could not'} delete_draft {nid}")
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Live L1 smoke test of foundation.stevie")
    ap.add_argument("--code", default="M59")
    ap.add_argument("--keep", action="store_true", help="keep the draft for inspection")
    args = ap.parse_args(argv)
    client = stevie.L1Client(config.L1_BASE_URL, run_id="foundation-l1-smoke")
    return 0 if run(client, args.code, args.keep) else 1


if __name__ == "__main__":
    sys.exit(main())
