"""Interview conductor, in plain code: which question comes next, what can be skipped, how the order
bends to the nominee, and when a stage preview is shown.

Pilot stage order (PRODUCT_PLAN override 3): stage 1 D1 + D2 (Essay form), stage 2 C1 + E1 (Organization
form), stage 3 F1 + G1 + G3 + G4 (Product/Service form), then the optional evidence questions J2 + J1.
A product nominee goes to stage 3 first and is offered the other forms afterwards; an organization,
person or team is offered the product questions after stage 2.
"""
from functools import lru_cache

from foundation import catalog

from . import meter, questions, textutil

RESOLVED = ("answered", "skipped", "unknown")
NOT_SKIPPABLE = {"opener", "entry"}


@lru_cache(maxsize=1)
def _people_requirements():
    """Which person attributes the pilot categories actually need (so we only ask when relevant)."""
    need = set()
    for c in catalog.categories():
        if "individual" not in (c.tags.get("nominee_types") or []):
            continue
        req = c.tags.get("requires") or {}
        if "gender" in req:
            need.add("gender")
        if "age_under" in req or "age" in req:
            need.add("age")
    return need


def setup_plan(facts):
    """Entry details and only the eligibility facts the shared filters need for this nominee."""
    types = set(meter.nominee_types(facts))
    people_or_org = bool(types & {"organization", "individual", "team"}) or not types
    plan = ["opener", "entry", "usa", "employees"]       # employees + industry also go on every saved entry
    if "organization" in types:
        plan.append("revenue")                            # Company of the Year bands use revenue too
    plan.append("industry")
    if people_or_org:
        plan.append("sector")                             # product categories carry no sector
        if meter.value(facts, "industry") in questions.TECH_INDUSTRIES:
            plan.append("tech_segment")
    if "individual" in types:
        need = _people_requirements()
        plan += [q for q in ("gender", "age") if q in need]
    return plan


def base_types(facts):
    return set(meter.value(facts, "opener") or [])


def plan(facts):
    """The full ordered question list for this nominee, given the answers so far."""
    p = setup_plan(facts)
    base = base_types(facts)
    s = questions.STAGE_QUESTIONS
    if not base:
        return p + s[1] + s[2] + ["offer_product"] + s[4]
    if base == {"product"}:
        p += s[3] + ["offer_other"]
        if meter.value(facts, "offer_other") is True:
            p += s[1] + s[2]
    elif "product" in base:
        p += s[3] + s[1] + s[2]
    else:
        p += s[1] + s[2] + ["offer_product"]
        if meter.value(facts, "offer_product") is True:
            p += s[3]
    return p + s[4]


def core_stage(facts):
    """The stage that opens this nominee's first forms: its questions are never skipped without help."""
    return 3 if "product" in base_types(facts) else 1


def core_questions(facts):
    return questions.STAGE_QUESTIONS[core_stage(facts)]


def resolved(facts, qid):
    f = facts.get(qid)
    return bool(f) and f.get("status") in RESOLVED


def next_question(facts):
    for qid in plan(facts):
        if not resolved(facts, qid):
            return qid
    return None


def stage_of(qid):
    return questions.Q[qid].stage if qid in questions.Q else 0


def is_stage_start(facts, qid):
    """True when qid is the first question of its stage in this nominee's plan."""
    st = stage_of(qid)
    if st not in (1, 2, 3):
        return False
    p = plan(facts)
    firsts = [q for q in p if stage_of(q) == st]
    return bool(firsts) and firsts[0] == qid


def skip_policy(facts, qid, help_offered=False):
    """What happens when the user taps Skip: 'skip' | 'offer_help' | 'refuse'."""
    if qid in NOT_SKIPPABLE:
        return "refuse"
    if qid in core_questions(facts) and not help_offered:
        return "offer_help"
    return "skip"


def skip_suggested(facts, qid):
    """Questions that don't fit the nominee are offered with Skip suggested."""
    st = stage_of(qid)
    if st in (1, 2, 3) and is_stage_start(facts, qid):
        g = meter.stage_gain(facts, st)
        return g["raw"] > 0 and g["eligible"] + g["needs_check"] == 0
    return False


def depth_gaps(qid, text, declined=()):
    q = questions.Q.get(qid)
    if not q or not q.depth:
        return []
    return [g for g in textutil.gaps(text, q.depth, q.detail_min, questions.WINDOW_START_YEAR)
            if g not in declined]


MAX_FOLLOWUPS = 2


def topic_states(facts, current=None):
    p = plan(facts)
    out = []
    for key, label in questions.TOPICS:
        qs = [q for q in p if questions.Q[q].topic == key]
        if not qs:
            declined = (key == "product" and meter.value(facts, "offer_product") is False) or \
                       (key == "story" and meter.value(facts, "offer_other") is False)
            out.append({"key": key, "label": label, "state": "skipped" if declined else "hidden"})
            continue
        if current in qs:
            st = "current"
        elif all(resolved(facts, q) for q in qs):
            answered_any = any(meter.answered(facts, q) and meter.value(facts, q) is not False for q in qs)
            st = "done" if answered_any else "skipped"
        else:
            st = "todo"
        out.append({"key": key, "label": label, "state": st})
    return [t for t in out if t["state"] != "hidden"]
