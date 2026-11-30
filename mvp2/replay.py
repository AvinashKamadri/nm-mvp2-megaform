"""Replay a test profile end to end:  python -m mvp2.replay <profile_id> [options]

A scripted tester answers only from the profile's facts (foundation/testdata/profiles.json) and says
"I don't know" for anything missing. The run goes through the same Engine as the web app: interview ->
matches -> picks -> writer + checker -> review (open + confirm every field) -> approve -> save + verify on
L1 (when reachable). It prints the questions asked, time and model cost (from the logs).

Options:
  --max-picks N      categories to pick (default 3; best fit per fillable form first)
  --accept-offers    say yes when offered extra forms (default: no, the tester came for its nominee)
  --no-l1            do not contact L1; stop at approved drafts kept locally
  --fake-model       use a built-in deterministic fake model (offline runs; no cost)
  --test-db          store the run in the test database (TEST_DATABASE_URL) instead of DATABASE_URL
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

from foundation import config, logs

from . import textutil
from .engine import Engine
from .store import Store

REPO = Path(__file__).resolve().parent.parent
PROFILES = REPO / "foundation" / "testdata" / "profiles.json"
DONT_KNOW = "I don't know"

_CMP = re.compile(r"\b(from\b.*\bto\b|rose|fell|up\s+\d|down\s+\d|grew|vs\.?|compared)\b", re.I)
_RELEASE = re.compile(r"\b(releas\w*|version|launched)\b", re.I)
_MARKET = re.compile(r"\b(customers?|revenue|recurring|sales|paying|close time|units?)\b", re.I)
_RECEPTION = re.compile(r"\b(rated|reviews?|testimonial|satisfaction|net promoter|nps)\b", re.I)
_FEATURE = re.compile(r"\b(integrat\w*|soc 2|added|consolidation|features?|automat\w*|agent)\b", re.I)


def load_profile(pid):
    data = json.loads(PROFILES.read_text(encoding="utf-8"))
    for p in data["profiles"]:
        if p["id"] == pid:
            return p
    raise SystemExit(f"unknown profile {pid!r}; known: {', '.join(p['id'] for p in data['profiles'])}")


def _sentence(f):
    """One profile fact as a sentence, with its date."""
    txt = f["fact"].rstrip(".")
    d = f.get("date") or ""
    if d and d not in txt:
        txt += f" ({d})"
    return txt + "."


class ScriptedTester:
    """Answers only from the profile. Says "I don't know" for anything it doesn't have."""

    def __init__(self, profile, accept_offers=False):
        self.p = profile
        self.accept_offers = accept_offers
        self.facts = profile["facts"]
        self.log = []

    # -- helpers --
    def _facts(self, rx=None, exclude=None):
        out = [f for f in self.facts if rx is None or rx.search(f["fact"])]
        if exclude:
            out = [f for f in out if f not in exclude]
        return out

    def _unused(self, facts, said):
        low = (said or "").lower()
        return [f for f in facts if f["fact"][:30].lower() not in low]

    def entry(self, prefill):
        e = self.p["entry"]
        out = {k: e.get(k) for k in ("name", "organization_name", "organization_city", "organization_state",
                                     "organization_country", "organization_description", "email")}
        if self.p.get("team"):
            out["team_name"] = self.p["team"]["name"]
        out["is_english"] = True
        return out

    def answer(self, spec, eng):
        """Return ("answer", value) or ("skip", None)."""
        qid, mode = spec.get("qid"), spec.get("mode")
        e = self.p["entry"]
        if mode == "skip_offer":
            return "skip", None
        if mode == "followup":
            return self.followup(eng, qid)
        if mode in ("help_micro", "help_draft"):
            return "skip", None
        if qid == "opener":
            types = [self.p["nominee_type"]]
            if self.p.get("team") and "team" not in types:
                types.append("team")
            return "answer", types
        if qid == "entry":
            return "answer", self.entry(eng.entry)
        if qid == "usa":
            return "answer", bool(e.get("operates_in_usa"))
        if qid == "employees":
            return ("answer", e["employees"]) if e.get("employees") else ("answer", DONT_KNOW)
        if qid == "revenue":
            m = next((re.search(r"revenue\s+(\$[\d.,]+\s*[MBK]?)", f["fact"], re.I) for f in self.facts
                      if re.search(r"revenue\s+\$", f["fact"], re.I)), None)
            return ("answer", m.group(1)) if m else ("answer", DONT_KNOW)
        if qid == "industry":
            return "answer", e.get("industry") or "Not listed"
        if qid == "tech_segment":
            seg = {"Computer Software": "software", "Computer Hardware": "hardware",
                   "Computer Services": "services"}.get(e.get("industry"))
            return ("answer", seg) if seg else ("skip", None)
        if qid == "sector":
            return ("answer", e["sector"]) if e.get("sector") else ("skip", None)
        if qid == "gender":
            return ("answer", e["gender"]) if e.get("gender") else ("skip", None)
        if qid == "age":
            return ("answer", e["age"]) if e.get("age") else ("skip", None)
        if qid in ("offer_product", "offer_other"):
            return "answer", bool(self.accept_offers)
        if qid == "D1":
            return "answer", " ".join(_sentence(f) for f in self.facts)
        if qid == "D2":
            return "answer", "\n".join("- " + f["fact"] for f in self.facts[:10])
        if qid == "C1":
            traps = "; ".join(self.p.get("traps") or [])
            return "answer", self.p["background"] + (f" Earlier milestones: {traps}." if traps else "")
        if qid == "E1":
            cmp = self._facts(_CMP)
            return ("answer", " ".join(_sentence(f) for f in cmp)) if cmp else ("answer", DONT_KNOW)
        if qid == "F1":
            rel = self._facts(_RELEASE)
            return ("answer", " ".join(_sentence(f) for f in rel)) if rel else ("answer", DONT_KNOW)
        if qid == "G1":
            feats = self._facts(_FEATURE)
            return "answer", self.p["background"] + " " + " ".join(_sentence(f) for f in feats)
        if qid == "G3":
            m = self._facts(_MARKET)
            return ("answer", " ".join(_sentence(f) for f in m)) if m else ("answer", DONT_KNOW)
        if qid == "G4":
            r = self._facts(_RECEPTION)
            return ("answer", " ".join(_sentence(f) for f in r)) if r else ("answer", DONT_KNOW)
        if qid == "J2":
            ev = [f for f in self.facts if f.get("evidence")]
            return "answer", " ".join(f"{f['evidence']}: {f['fact'].rstrip('.')}." for f in ev)
        if qid == "J1":
            return "skip", None   # the profiles name evidence but carry no files or links
        return "answer", DONT_KNOW

    def followup(self, eng, qid):
        said = (eng.facts.get(qid) or {}).get("value") or ""
        gap = eng.current().get("gap")
        pool = {"comparison": self._facts(_CMP), "evidence": [f for f in self.facts if f.get("evidence")]}.get(gap)
        if pool is None:
            pool = self.facts
        if gap == "evidence":
            new = [f for f in pool if f["evidence"].lower() not in said.lower()]
            if new:
                return "answer", " ".join(f"{f['evidence']}: {f['fact'].rstrip('.')}." for f in new[:4])
            return "answer", DONT_KNOW
        if gap in ("number", "date", "window"):
            pool = [f for f in pool if re.search(r"\d", f["fact"] + f.get("date", ""))]
        new = self._unused(pool, said)
        if not new:
            return "answer", DONT_KNOW
        return "answer", " ".join(_sentence(f) for f in new[:3])


def drive_interview(eng, tester, max_steps=80):
    steps = 0
    while steps < max_steps:
        spec = eng.input_spec()
        if spec["kind"] == "done":
            return True
        action, value = tester.answer(spec, eng)
        tester.log.append((spec.get("qid"), spec.get("mode"), action))
        if action == "skip":
            eng.skip(spec.get("qid"))
        else:
            eng.submit(value, qid=spec.get("qid"))
        steps += 1
    return False


def choose_picks(matches, max_picks):
    order = {"strong": 0, "good": 1, "possible": 2}
    items = sorted((it for g in matches["groups"] for it in g["items"]),
                   key=lambda it: (order[it["fit"]], it["eligibility"] != "eligible", it["code"]))
    picks, seen_forms = [], set()
    for it in items:                      # best fit per form first
        if it["form_id"] not in seen_forms and it["fit"] in ("strong", "good"):
            picks.append(it["code"])
            seen_forms.add(it["form_id"])
    for it in items:
        if len(picks) >= max_picks:
            break
        if it["code"] not in picks and it["fit"] == "strong":
            picks.append(it["code"])
    if not picks and items:
        picks = [items[0]["code"]]
    return picks[:max_picks]


def review_and_approve(eng, report):
    """Open + confirm every field. Resolve 'not in your answers' items by deleting those sentences,
    as a careful user would; never add facts."""
    for d in eng.drafts_view():
        if d["status"] != "draft":
            continue
        for f in d["fields"]:
            eng.open_field(d["id"], f["uid"])
            fixes = [c for c in f.get("checks") or [] if c["level"] == "fix" and c["kind"] == "trace"]
            if fixes:
                bad = fixes[0]["items"]
                kept = [s for s in textutil.sentences(f["text"]) if not any(b in s for b in bad)]
                sep = "\n" if "\n" in f["text"] else " "
                eng.edit_field(d["id"], f["uid"], sep.join(kept))
                report["corrections"] += 1
            eng.confirm_field(d["id"], f["uid"], True)
        try:
            eng.approve(d["id"])
        except Exception as e:  # blockers left
            report["not_approved"].append({"code": d["code"], "why": str(e)})


def fake_model(step, messages, system, schema, tools):
    """Deterministic offline model for --fake-model runs: never invents, only reuses the prompt's answers."""
    prompt = messages[-1]["text"] if messages else ""
    base = step.split(".shorter")[0].split(".fix")[0]
    if base == "interviewer.followup":
        gaps = re.search(r"Gaps detected by code \(most important first\): ([a-z, ]+)", prompt)
        g = gaps.group(1).split(",")[0].strip() if gaps else "detail"
        from .interviewer import TEMPLATES
        return {"data": {"ask": True, "gap": g, "question": TEMPLATES.get(g, TEMPLATES["detail"])}}
    if base in ("helper.explain", "helper.example"):
        return {"text": "Judges look for specific results since January 1, 2025, with numbers and evidence."}
    if base == "helper.help":
        return {"data": {"questions": ["What happened?", "Any number that goes with it?"]}}
    if base == "helper.help_draft":
        replies = re.findall(r"^A: (.+)$", prompt, re.M)
        return {"data": {"text": " ".join(replies)}}
    if base == "matcher.fit":
        prof, _, cats = prompt.partition("Categories (")
        prof = prof.lower()
        codes = re.findall(r"^- ([A-Z]\d+[a-z]?) \|", cats, re.M)
        labels = []
        for line in re.findall(r"^- [A-Z]\d+[a-z]? \|.+$", cats, re.M):
            code = line[2:].split(" |")[0]
            name = line.split("|")[1].lower()
            words = [w for w in re.findall(r"[a-z]{5,}", name) if w not in ("solution", "achievement", "categories")]
            hit = sum(1 for w in words if w in prof)
            fit = "strong" if hit >= 2 else "good" if hit == 1 else "possible" if "of the year" in name else "poor"
            labels.append({"code": code, "fit": fit, "reason": "Your answers cover what this category honors."
                           if fit != "poor" else "Not supported by your answers."})
        return {"data": {"labels": labels or [{"code": c, "fit": "possible", "reason": ""} for c in codes]}}
    if base in ("writer.field", "writer.essay", "writer.edit"):
        lim = re.search(r"Character limit: ([\d,]+)", prompt)
        limit = int(lim.group(1).replace(",", "")) if lim else 1000
        block = prompt.split("Answers for this box:")[-1] if "Answers for this box:" in prompt else prompt
        if base == "writer.essay":
            block = prompt.split("significance and results):")[-1]
        if base == "writer.edit":
            block = prompt.split("Current text:")[-1].split("The user's saved answers")[0]
        block = block.split("Other answers")[0].split("Reply as JSON")[0]
        text = re.sub(r"^\[[A-Z]\d\][^\n]*\n", "", block.strip(), flags=re.M).strip()
        return {"data": {"text": textutil.trim_to_limit(text, int(limit * 0.95)), "gaps": []}}
    if base == "checker.trace":
        return {"data": {"items": []}}
    return {"text": "ok", "data": {}}


def run_profile(profile, *, store, client=None, max_picks=3, accept_offers=False, use_l1=True, out=print):
    """Drive one profile to verified drafts. Returns a report dict."""
    started = time.time()
    tester = ScriptedTester(profile, accept_offers=accept_offers)
    mode, clients, prefill, l1_info, why_no_l1 = "demo", {}, {}, {"signed_in": False}, None
    sid = f"replay-{profile['id']}-{time.strftime('%Y%m%d-%H%M%S')}-{int(started * 1000) % 1000:03d}"
    if use_l1:
        if client is None:
            from foundation import stevie
            client = stevie.L1Client(run_id=sid)
        if client.reachable():
            email, password = client.register_test_entrant()
            client.sign_in(email, password)
            from .app import _prefill_from_user
            prefill = _prefill_from_user(client.current_user())
            mode, clients[sid], l1_info = "l1", client, {"signed_in": True, "email": email}
        else:
            why_no_l1 = f"L1 ({config.L1_BASE_URL}) is not reachable"
    else:
        why_no_l1 = "--no-l1 given"
    eng = Engine.create(store, mode, prefill=prefill, clients=clients, sid=sid, l1_info=l1_info)
    report = {"profile": profile["id"], "session": sid, "mode": mode, "corrections": 0, "not_approved": [],
              "why_no_l1": why_no_l1}
    finished = drive_interview(eng, tester)
    report["interview_finished"] = finished
    m = eng.matches()
    report["matches"] = {"count": m["count"], "strong": m["strong"], "hidden": m["hidden"], "fallback": m["fallback"],
                         "nudges": [n["text"] for n in m.get("nudges", [])]}
    picks = choose_picks(m, max_picks)
    report["picks"] = picks
    if picks:
        eng.pick(picks)
        review_and_approve(eng, report)
    drafts = eng.drafts_view()
    report["drafts"] = [{"code": d["code"], "form": d["form_id"], "status": d["status"],
                         "nomination_id": d["nomination_id"],
                         "verify": (d.get("verify") or {}).get("checks") or (d.get("verify") or {}).get("message")}
                        for d in drafts]
    report["verified"] = sum(1 for d in drafts if d["status"] == "verified")
    report["seconds"] = round(time.time() - started, 1)
    report["metrics"] = {k: v for k, v in eng.metrics.items() if k != "asked_log"}
    report["questions"] = [f"{q}{'' if md == 'main' else ' (' + md + ')'}" for q, md, _ in tester.log]
    report["cost"] = logs.run_cost(sid)
    if not picks:
        report["why_not"] = "no category could be picked (no fillable form with an eligible, fitting category)"
    elif report["verified"] < len(picks):
        reasons = [f"{d['code']}: {(d.get('verify') or {}).get('message') or d['status']}" for d in drafts
                   if d["status"] != "verified"]
        report["why_not"] = (why_no_l1 + "; " if why_no_l1 else "") + "; ".join(reasons + [
            f"{x['code']}: {x['why']}" for x in report["not_approved"]])
    return report


def print_report(r, out=print):
    out(f"\n== Replay: {r['profile']}  (session {r['session']}, mode {r['mode']})")
    mt = r["metrics"]
    out(f"Questions asked: {mt.get('questions_asked', 0)} main + {mt.get('followups_asked', 0)} follow-ups"
        f" + {mt.get('micro_asked', 0)} help questions; answers {mt.get('answers', 0)}, skips {mt.get('skips', 0)}")
    out("Order: " + ", ".join(r["questions"]))
    mm = r["matches"]
    out(f"Matches: {mm['count']} categories ({mm['strong']} strong), {mm['hidden']} poor fits hidden"
        + (" [fit labels from code fallback: model unavailable]" if mm["fallback"] else ""))
    for n in mm["nudges"]:
        out(f"  nudge: {n}")
    out(f"Picked: {', '.join(r['picks']) or '-'}; tester corrections: {r['corrections']}")
    for d in r["drafts"]:
        out(f"  {d['code']} (form {d['form']}): {d['status']}"
            + (f", nomination {d['nomination_id']}" if d["nomination_id"] else "") + f" -> {d['verify']}")
    c = r["cost"]
    out(f"Time: {r['seconds']} s; model calls {c['calls']}, tokens in/out/thinking {c['tokens_in']}/{c['tokens_out']}/"
        f"{c['tokens_thinking']}, cost ${c['cost_usd']:.4f}")
    if r.get("why_not"):
        out(f"Not verified: {r['why_not']}")
    else:
        out(f"Result: {r['verified']} verified draft(s) on L1.")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m mvp2.replay", description=__doc__.split("\n")[0])
    ap.add_argument("profile_id")
    ap.add_argument("--max-picks", type=int, default=3)
    ap.add_argument("--accept-offers", action="store_true")
    ap.add_argument("--no-l1", action="store_true")
    ap.add_argument("--fake-model", action="store_true")
    ap.add_argument("--test-db", action="store_true")
    a = ap.parse_args(argv)
    profile = load_profile(a.profile_id)
    if a.fake_model:
        from foundation import gateway
        gateway.set_fake(fake_model)
    from . import db
    r = run_profile(profile, store=Store(db.engine(test=a.test_db)), max_picks=a.max_picks,
                    accept_offers=a.accept_offers, use_l1=not a.no_l1)
    print_report(r)
    return 0 if r["verified"] else 1


if __name__ == "__main__":
    sys.exit(main())
