"""Session engine: one nominee's journey from the first question to verified drafts.

The web app and the replay tool both drive this class, so they share one code path:
interview (conductor + interviewer + helper) -> matches (meter + matcher) -> picks -> writer + checker ->
review (edit, chat edit, confirm, propagate) -> approve -> save + verify (saver, through foundation.stevie).

run_id for every log line = the session id.
"""
import re
import threading
import time

from foundation import catalog, logs

from . import ai, checker, conductor, helper, interviewer, matcher, meter, questions, saver, textutil, writer
from .fieldmap import FORM_TITLE, PILOT_FORMS

CLIENTS = {}          # session id -> foundation.stevie.L1Client (in memory only; credentials never stored)
_LOCKS = {}
_LOCKS_GUARD = threading.Lock()

TYPE_PRIORITY = ["individual", "team", "organization", "product"]
TYPE_LABEL = dict(questions.NOMINEE_TYPES)
YES = re.compile(r"^\s*(y|yes|yeah|yep|sure|true|correct|right|ok|okay|we do|it does|she is|he is|i do)\b", re.I)
NO = re.compile(r"^\s*(n|no|nope|false|not really|we don'?t|it doesn'?t|none)\b", re.I)


def session_lock(sid):
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(sid, threading.RLock())


class UserError(ValueError):
    """A problem the user can fix (shown as a friendly message)."""


class Engine:
    def __init__(self, store, sid, clients=None):
        self.store = store
        self.sid = sid
        self.clients = CLIENTS if clients is None else clients
        self._load()

    # ---- persistence -----------------------------------------------------------------------------
    def _load(self):
        s = self.store.get_session(self.sid)
        if not s:
            raise KeyError(self.sid)
        self.s = s
        self.mode = s["mode"]
        self.flow = s["flow"] or {}
        self.entry = s["entry"] or {}
        self.metrics = s["metrics"] or {}
        self.facts = self.store.facts(self.sid)

    def _save(self):
        self.store.update_session(self.sid, flow=self.flow, entry=self.entry, metrics=self.metrics)

    def _set_fact(self, qid, value, status="answered", source="user"):
        self.store.set_fact(self.sid, qid, value, status=status, source=source, approved=True)
        self.facts = self.store.facts(self.sid)

    def _bot(self, text, kind="say", **meta):
        return self.store.add_message(self.sid, "bot", kind, text, meta)

    def _user(self, text, kind="answer", **meta):
        return self.store.add_message(self.sid, "user", kind, text, meta)

    def _event(self, name, **fields):
        logs.log("events", self.sid, name, **fields)

    @classmethod
    def create(cls, store, mode="demo", prefill=None, clients=None, sid=None, l1_info=None):
        sid = store.create_session(mode, sid)
        eng = cls(store, sid, clients)
        now = time.time()
        eng.metrics = {"started_at": now, "questions_asked": 0, "followups_asked": 0, "micro_asked": 0,
                       "answers": 0, "skips": 0, "help": {"explain": 0, "example": 0, "help": 0}, "asked_log": [],
                       "first_unlock_at": None, "interview_done_at": None}
        eng.entry = dict(prefill or {})
        eng.flow = {"phase": "interview", "current": None, "followups": {}, "done_gaps": {}, "skip_offered": {},
                    "intro_shown": [], "first_unlock": False, "forms_unlocked": [], "review_edits": {}}
        if l1_info is not None:
            store.update_session(sid, l1=l1_info)
            eng.s["l1"] = l1_info
        eng._event("session_started", mode=mode)
        eng._bot("Hi! I'll help you prepare Stevie nominations for The 2027 American Business Awards. You answer "
                 "once; I fill every form your answers can complete, and you check each word before anything "
                 "is saved.", "welcome")
        eng._advance()
        eng._save()
        return eng

    # ---- names -----------------------------------------------------------------------------------
    def nominee(self):
        return self.entry.get("name") or self.entry.get("organization_name") or "the nominee"

    def org(self):
        return self.entry.get("organization_name") or "the organization"

    def answers(self):
        return {q: meter.value(self.facts, q) for q in questions.MEGA_IDS
                if q != "J1" and meter.answered(self.facts, q)}

    def _review_edits(self):
        ed = self.flow.get("review_edits")
        if not isinstance(ed, dict):      # sessions saved before edits were keyed per field
            ed = {f"legacy-{i}": t for i, t in enumerate(ed or [])}
            self.flow["review_edits"] = ed
        return ed

    def corpus(self, exclude=None):
        """Everything the user said: answers, entry details and the text they typed in review boxes.
        `exclude` leaves out one box's own edit ("draft_id:uid"); sentences carrying model-suggested items
        that are not in the answers are never part of it."""
        model = self.flow.get("model_tokens") or {}
        edits = []
        for key, text in self._review_edits().items():
            if key == exclude or not text:
                continue
            toks = model.get(key) or []
            if toks:
                text = " ".join(x for x in textutil.sentences(text) if not any(_token_re(t).search(x) for t in toks))
            edits.append(text)
        return checker.corpus_from(list(self.answers().values()), self.entry, edits)

    def _recheck(self, did, f, n_files):
        """Checks for one review box, against the corpus without the box's own text."""
        key = f"{did}:{f['uid']}"
        corpus = self.corpus(exclude=key)
        soft = []
        if f.get("origin") == "user":
            model = {t.lower() for t in (self.flow.get("model_tokens") or {}).get(key, [])}
            soft = [m for m in checker.untraceable(f.get("text") or "", corpus, f.get("allow", []))
                    if m.lower() not in model]
        f["checks"] = checker.check_field(f, f.get("text"), corpus, attachments=n_files, allow=f.get("allow", []),
                                          soft=soft)
        return f

    # ---- asking ----------------------------------------------------------------------------------
    def _advance(self):
        qid = conductor.next_question(self.facts)
        if qid is None:
            self._interview_done()
            return
        self._ask(qid)

    def _ask(self, qid, mode="main", revisit=False, reask=False):
        st = conductor.stage_of(qid)
        if not revisit and st in (1, 2, 3) and st not in self.flow["intro_shown"] and \
                conductor.is_stage_start(self.facts, qid):
            self.flow["intro_shown"].append(st)
            txt = meter.preview_text(self.facts, st)
            if txt:
                self._bot(txt, "intro", stage=st)
        text = questions.prompt_for(qid, self.nominee(), self.org())
        if qid in ("offer_product", "offer_other"):
            text += " " + self._offer_preview(qid)
        if revisit and meter.answered(self.facts, qid):
            text = "Sure, let's update this. " + text
        self.flow["current"] = {"qid": qid, "mode": mode, "asked_at": time.time(), "revisit": revisit}
        self._bot(text, "question", qid=qid, skip_suggested=conductor.skip_suggested(self.facts, qid))
        kind = "reask" if reask else "revisit" if revisit else "new"
        counter = {"reask": "reasks", "revisit": "revisits", "new": "questions_asked"}[kind]
        self.metrics[counter] = self.metrics.get(counter, 0) + 1
        self.metrics.setdefault("asked_log", []).append({"qid": qid, "mode": mode, "kind": kind, "ts": time.time()})
        name = {"reask": "question_reasked", "revisit": "question_revisited", "new": "question_asked"}[kind]
        self._event(name, qid=qid, mode=mode, n=self.metrics[counter])

    def _offer_preview(self, qid):
        types = meter.nominee_types(self.facts)
        if qid == "offer_product":
            hyp, forms, nq = types + ["product"], [275], 4
            topic = "about it"
        else:
            hyp, forms, nq = types + ["organization"], [273, 288], 4
            topic = "about its achievements and story"
        ev = meter.evaluate(self.facts, hyp)
        n = sum(1 for f in forms for c in meter.form_codes(f) if ev[c]["status"] in ("eligible", "needs_check"))
        if not n:
            return "(It wouldn't open new categories for this nominee, so skipping is fine.)"
        return f"{nq} questions {topic} open up {n:,} more categories you can enter."

    def _interview_done(self):
        self.flow["current"] = {"qid": None, "mode": "done"}
        if not self.metrics.get("interview_done_at"):
            self.metrics["interview_done_at"] = time.time()
            self._event("interview_done", questions_asked=self.metrics.get("questions_asked", 0))
        m = meter.meter(self.facts)
        if m["open"]:
            self._bot(f"That's everything I need. Your answers fill {m['open']:,} categories you can enter. "
                      "Let's look at your matches.", "done")
        elif meter.value(self.facts, "usa") is False:
            self._bot("The American Business Awards are open to organizations with operations in the USA, so I "
                      "can't find a category this nominee can enter. I won't suggest one that doesn't fit.", "done")
        else:
            self._bot("Your answers don't complete a form yet. Answer the achievement questions to open your "
                      "first categories.", "done")

    # ---- answering -------------------------------------------------------------------------------
    def current(self):
        return self.flow.get("current") or {}

    def submit(self, value, qid=None):
        cur = self.current()
        if qid and cur.get("qid") and qid != cur.get("qid"):
            raise UserError("That question has moved on. Please answer the current one.")
        mode = cur.get("mode")
        if mode in (None, "done"):
            raise UserError("The interview is complete. Use 'Change an answer' to update something.")
        if mode in ("main", "skip_offer"):
            self._answer_main(cur["qid"], value)
        elif mode == "followup":
            self._answer_followup(cur, value)
        elif mode == "help_micro":
            self._answer_micro(cur, value)
        elif mode == "help_draft":
            self._accept_draft(cur, value)
        self._save()

    def _answer_main(self, qid, value):
        q = questions.Q[qid]
        asked_at = self.current().get("asked_at") or time.time()
        if q.kind == "multi":
            vals = value if isinstance(value, list) else [v.strip() for v in str(value).split(",")]
            types = [t for t in TYPE_PRIORITY if t in vals]
            if not types:
                raise UserError("Pick at least one: an organization, a person, a team, or a product or service.")
            self._set_fact(qid, types)
            self.entry["primary_type"] = types[0]
            self._user(", ".join(TYPE_LABEL[t] for t in types))
        elif q.kind == "entry":
            if not isinstance(value, dict):
                raise UserError("Please fill in the entry details.")
            self._merge_entry(value)
            self._set_fact(qid, {"confirmed": True})
            self._user("Entry details confirmed.")
        elif q.kind == "yesno":
            b = value if isinstance(value, bool) else (True if YES.match(str(value)) else
                                                         False if NO.match(str(value)) else None)
            if b is None:
                if textutil.is_dont_know(str(value)):
                    return self._skip_now(qid, str(value))
                raise UserError("Please answer yes or no.")
            self._set_fact(qid, b)
            self._user("Yes" if b else "No")
        elif q.kind == "money":
            n = _parse_money(value)
            if n is None:
                if textutil.is_dont_know(str(value)):
                    return self._skip_now(qid, str(value))
                raise UserError("Please give an amount in US dollars, for example 2.5 million (a rough figure is fine).")
            self._set_fact(qid, n)
            self._user(f"${n:,}")
        elif q.kind == "number":
            n = _parse_int(value)
            if n is None:
                if textutil.is_dont_know(str(value)):
                    return self._skip_now(qid, str(value))
                raise UserError("Please give a number (a rough one is fine).")
            self._set_fact(qid, n)
            self._user(f"{n:,}")
        elif q.kind == "choice":
            self._answer_choice(qid, value)
        elif q.kind in ("long", "text"):
            text = str(value or "").strip()
            if textutil.is_dont_know(text):
                return self.skip(qid, said=text)
            self._set_fact(qid, text, source="user")
            self._user(text)
        elif q.kind == "files":
            has = bool(self.store.files(self.sid))
            self._set_fact(qid, {"files": len(self.store.files(self.sid))} if has else None,
                           status="answered" if has else "skipped")
            self._user("Done adding files and links." if has else "No files for now.")
        self._after_answer(qid, asked_at)

    def _answer_choice(self, qid, value):
        v = str(value or "").strip()
        if qid == "industry":
            match = _match_industry(v)
            if match:
                self._set_fact(qid, match)
                self.entry["industry_text"] = match
                self._user(match)
            else:
                self.entry["industry_text"] = v if v and v.lower() not in ("not listed", "other") else ""
                self._set_fact(qid, None, status="unknown")
                self._user(v or "Not listed")
                self._bot("No problem. Industry-specific categories will show as 'needs check' instead of being "
                          "guessed.", "note")
        elif qid == "tech_segment":
            opts = list(catalog.tech_segments()) + ["none"]
            pick = v if v in opts else next((o for o in opts if questions.TECH_SEGMENT_LABELS.get(o, o).lower()
                                             == v.lower()), None)
            if not pick:
                if textutil.is_dont_know(v):
                    return self._skip_now(qid, v)
                raise UserError("Please pick one of the options, or skip.")
            self._set_fact(qid, pick)
            self._user(questions.TECH_SEGMENT_LABELS.get(pick, pick))
        elif qid == "sector":
            sectors = _sectors()
            pick = v if v in sectors else next((s for s in sectors if questions.sector_label(s).lower() == v.lower()),
                                               None)
            if not pick:
                if textutil.is_dont_know(v):
                    return self._skip_now(qid, v)
                raise UserError("Please pick one of the options, or skip.")
            self._set_fact(qid, pick)
            self._user(questions.sector_label(pick))
        elif qid == "gender":
            lv = v.lower()
            if lv in ("female", "yes", "woman", "she", "f"):
                self._set_fact(qid, "female")
                self._user("Yes")
            elif lv in ("male", "no", "man", "he", "m"):
                self._set_fact(qid, "male")
                self._user("No")
            else:
                return self._skip_now(qid, v or "Prefer not to say")

    def _merge_entry(self, value):
        allowed = {k for k, *_ in questions.ENTRY_FIELDS} | {"team_name", "product_name", "person_name",
                                                             "is_english"}
        for k, v in value.items():
            if k in allowed:
                self.entry[k] = v.strip() if isinstance(v, str) else v
        if "is_english" not in self.entry:
            self.entry["is_english"] = True

    def _after_answer(self, qid, asked_at):
        self.metrics["answers"] = self.metrics.get("answers", 0) + 1
        val = meter.value(self.facts, qid)
        self._event("question_answered", qid=qid, chars=len(val) if isinstance(val, str) else None,
                    seconds=round(time.time() - asked_at, 1), n=self.metrics["answers"])
        self._check_unlocks()
        if self._maybe_followup(qid):
            return
        self._after_question_complete(qid)

    def _after_question_complete(self, qid):
        cur = self.current()
        if cur.get("revisit"):
            self._refresh_drafts_for(qid)
        nxt = conductor.next_question(self.facts)
        if nxt is None and cur.get("revisit"):
            self.flow["current"] = {"qid": None, "mode": "done"}
            self._bot("Updated. Your matches and drafts use the new answer.", "done")
            self.store.update_session(self.sid, matches=None)
            return
        self._advance()

    def _check_unlocks(self):
        m = meter.meter(self.facts)
        new_forms = [f for f in m["forms"] if f not in self.flow.get("forms_unlocked", [])]
        if not new_forms:
            return
        self.flow.setdefault("forms_unlocked", []).extend(new_forms)
        if not self.flow.get("first_unlock") and m["open"]:
            self.flow["first_unlock"] = True
            self.metrics["first_unlock_at"] = time.time()
            self._event("first_unlock", categories=m["eligible"], needs_check=m["needs_check"], raw=m["raw"],
                        questions_asked=self.metrics.get("questions_asked", 0),
                        seconds=round(time.time() - self.metrics.get("started_at", time.time()), 1))
            forms = " and ".join(FORM_TITLE[f] for f in new_forms)
            self._bot(f"Your first nominations are unlocked: {m['open']:,} categories on the {forms} fit "
                      f"{self.nominee().rstrip('.')}.", "unlock", count=m["open"], first=True)
        else:
            for f in new_forms:
                c = m["by_form"][f]
                n = c["eligible"] + c["needs_check"]
                if n:
                    self._bot(f"The {FORM_TITLE[f]} is filled too: {n:,} more categories. You're at "
                              f"{m['open']:,}.", "unlock", count=m["open"], first=False)

    # ---- follow-ups ------------------------------------------------------------------------------
    def _maybe_followup(self, qid):
        n = self.flow["followups"].get(qid, 0)
        if n >= conductor.MAX_FOLLOWUPS:
            return False
        text = meter.value(self.facts, qid)
        if not isinstance(text, str):
            return False
        gaps = conductor.depth_gaps(qid, text, self.flow["done_gaps"].get(qid, []))
        if not gaps:
            return False
        fu = interviewer.followup(self.sid, qid, text, gaps, self.nominee())
        if not fu:
            return False
        self.flow["followups"][qid] = n + 1
        self.flow["done_gaps"].setdefault(qid, []).append(fu["gap"])
        revisit = self.current().get("revisit", False)
        self.flow["current"] = {"qid": qid, "mode": "followup", "gap": fu["gap"], "asked_at": time.time(),
                                "revisit": revisit}
        self._bot(fu["question"], "followup", qid=qid, gap=fu["gap"])
        self.metrics["followups_asked"] = self.metrics.get("followups_asked", 0) + 1
        self.metrics.setdefault("asked_log", []).append({"qid": qid, "mode": "followup", "ts": time.time()})
        self._event("followup_asked", qid=qid, gap=fu["gap"], source=fu.get("source"), n=n + 1)
        return True

    def _answer_followup(self, cur, value):
        qid = cur["qid"]
        text = str(value or "").strip()
        if textutil.is_dont_know(text):
            self._user(text or "I don't know")
            self._event("followup_declined", qid=qid, gap=cur.get("gap"))
        else:
            old = meter.value(self.facts, qid) or ""
            self._set_fact(qid, (old.rstrip() + "\n" + text).strip(), source="user")
            self._user(text)
            self._event("question_answered", qid=qid, followup=True, gap=cur.get("gap"), chars=len(text),
                        seconds=round(time.time() - (cur.get("asked_at") or time.time()), 1))
        if self._maybe_followup(qid):
            return
        self._after_question_complete(qid)

    # ---- skip ------------------------------------------------------------------------------------
    def skip(self, qid=None, said=None):
        cur = self.current()
        qid = qid or cur.get("qid")
        if not qid:
            return
        mode = cur.get("mode")
        if mode == "followup":
            self._user(said or "Skip")
            self._event("followup_declined", qid=qid, gap=cur.get("gap"))
            if not self._maybe_followup(qid):
                self._after_question_complete(qid)
            self._save()
            return
        if mode in ("help_micro", "help_draft"):
            self._user("Stop helping")
            self._ask(qid, revisit=cur.get("revisit", False), reask=True)
            self._save()
            return
        if cur.get("revisit") and mode in ("main", "skip_offer") and meter.answered(self.facts, qid):
            self._keep_answer(qid, said)       # in revisit mode Skip means "cancel, keep my answer"
            self._save()
            return
        policy = conductor.skip_policy(self.facts, qid, help_offered=self.flow["skip_offered"].get(qid, False))
        if policy == "refuse":
            self._bot("I need this one to find the right forms. It only takes a moment.", "note")
        elif policy == "offer_help":
            self.flow["skip_offered"][qid] = True
            self.flow["current"] = dict(cur, mode="skip_offer")
            if said:
                self._user(said)
            self._bot("This one opens your first nominations, so let me help before you skip. I can ask a "
                      "few small questions and draft it with you, or show an example.", "skip_offer", qid=qid)
            self._event("skip_help_offered", qid=qid)
        else:
            self._skip_now(qid, said)
        self._save()

    def _keep_answer(self, qid, said=None):
        """Revisit cancelled: the saved answer and the drafts stay exactly as they were."""
        self._user(said or "Keep my answer")
        self._event("revisit_cancelled", qid=qid)
        if conductor.next_question(self.facts) is None:
            self.flow["current"] = {"qid": None, "mode": "done"}
            self._bot("No change: I kept your answer, and your matches and drafts are as they were.", "done")
        else:
            self._bot("No change: I kept your answer.", "note")
            self._advance()

    def _skip_now(self, qid, said=None):
        if self.current().get("revisit") and meter.answered(self.facts, qid):
            return self._keep_answer(qid, said)
        q = questions.Q[qid]
        status = "unknown" if q.stage == 0 else "skipped"
        self._set_fact(qid, None, status=status)
        self._user(said or "Skip")
        self.metrics["skips"] = self.metrics.get("skips", 0) + 1
        self._event("question_skipped", qid=qid)
        self._after_question_complete(qid)

    # ---- help ------------------------------------------------------------------------------------
    def explain(self, qid=None):
        qid = qid or self.current().get("qid")
        if not qid:
            return
        so_far = meter.value(self.facts, qid) if isinstance(meter.value(self.facts, qid), str) else ""
        txt = helper.explain(self.sid, qid, self.nominee(), so_far or "")
        self._bot(txt, "explain", qid=qid)
        self.metrics["help"]["explain"] += 1
        self._event("help_used", qid=qid, help="explain")
        self._save()

    def example(self, qid=None):
        qid = qid or self.current().get("qid")
        if not qid:
            return
        txt = helper.example(self.sid, qid, meter.nominee_types(self.facts))
        if txt:
            self._bot(txt, "example", qid=qid, label=helper.EXAMPLE_LABEL)
        self.metrics["help"]["example"] += 1
        self._event("help_used", qid=qid, help="example")
        self._save()

    def help_start(self, qid=None):
        cur = self.current()
        qid = qid or cur.get("qid")
        if not qid or questions.Q[qid].kind not in ("long", "text"):
            raise UserError("Help me answer works on the written questions.")
        so_far = meter.value(self.facts, qid) if cur.get("revisit") else ""
        qs = helper.micro_questions(self.sid, qid, self.nominee(), so_far or "")
        self.flow["current"] = {"qid": qid, "mode": "help_micro", "micro": qs, "replies": [], "idx": 0,
                                "asked_at": cur.get("asked_at") or time.time(), "revisit": cur.get("revisit", False)}
        self._bot("Let's take it step by step.", "help")
        self._bot(qs[0], "micro", qid=qid, idx=0)
        self.metrics["help"]["help"] += 1
        self.metrics["micro_asked"] = self.metrics.get("micro_asked", 0) + 1
        self._event("help_used", qid=qid, help="help")
        self._save()

    def _answer_micro(self, cur, value):
        text = str(value or "").strip()
        self._user(text or "I don't know")
        cur["replies"].append(text)
        cur["idx"] += 1
        if cur["idx"] < len(cur["micro"]):
            self._bot(cur["micro"][cur["idx"]], "micro", qid=cur["qid"], idx=cur["idx"])
            self.metrics["micro_asked"] = self.metrics.get("micro_asked", 0) + 1
            self.flow["current"] = cur
            return
        qid = cur["qid"]
        qas = list(zip(cur["micro"], cur["replies"]))
        so_far = meter.value(self.facts, qid) if cur.get("revisit") else ""
        text = helper.draft(self.sid, qid, self.nominee(), qas, so_far or "")
        replies_corpus = "\n".join(r for r in cur["replies"] if r) + "\n" + (so_far or "") + "\n" + self.corpus()
        if text and checker.untraceable(text, replies_corpus):
            # the draft added something the user never said: fall back to their own words
            useful = [r for r in cur["replies"] if r and not textutil.is_dont_know(r)]
            text = " ".join(r if r.endswith((".", "!", "?")) else r + "." for r in useful)
        if not text:
            self._bot("I don't have enough to draft this yet. You can answer it in your own words, or skip it.",
                      "note")
            self._ask(qid, revisit=cur.get("revisit", False), reask=True)
            return
        self.flow["current"] = dict(cur, mode="help_draft", draft=text)
        self._bot("Here's a draft built only from your replies. Edit anything, then keep it.", "draft", qid=qid,
                  draft=text)

    def _accept_draft(self, cur, value):
        qid = cur["qid"]
        text = str(value or "").strip()
        if not text or textutil.is_dont_know(text):
            self._ask(qid, revisit=cur.get("revisit", False), reask=True)
            return
        self._set_fact(qid, text, source="help")
        self._user(text, "answer", via="help")
        self.flow["current"] = dict(cur, mode="main")
        self._after_answer(qid, cur.get("asked_at") or time.time())

    # ---- revisit ---------------------------------------------------------------------------------
    def goto(self, qid):
        if qid not in questions.Q:
            raise UserError("Unknown question.")
        if qid in ("offer_product", "offer_other"):
            self.store.delete_fact(self.sid, qid)
            self.facts = self.store.facts(self.sid)
        self.flow["phase"] = "interview"
        self._ask(qid, revisit=True)
        self._save()

    def answer_more(self, qids):
        """From the matches nudges: go straight to exactly the missing questions."""
        for q in qids:
            if q in self.facts and self.facts[q]["status"] in ("skipped", "unknown"):
                self.store.delete_fact(self.sid, q)
        types = meter.nominee_types(self.facts)
        if any(q in ("F1", "G1", "G3", "G4") for q in qids) and "product" not in types:
            self._set_fact("offer_product", True)
        if any(q in ("D1", "D2", "C1", "E1") for q in qids) and not ({"organization", "individual", "team"} & set(types)):
            self._set_fact("offer_other", True)
        self.facts = self.store.facts(self.sid)
        self.flow["phase"] = "interview"
        self._advance()
        self._save()

    def _refresh_drafts_for(self, qid):
        """An answer changed: rewrite the unedited fields that use it (edited ones are marked stale)."""
        drafts = [d for d in self.store.drafts(self.sid) if d["status"] in ("draft",)]
        if not drafts:
            return
        answers, corpus, files = self.answers(), self.corpus(), self.store.files(self.sid)
        ev = meter.evaluate(self.facts)
        for d in drafts:
            changed = False
            cat = catalog.get(d["code"])
            for f in d["fields"]:
                if qid not in f.get("sources", []) and not (qid in ("C1", "E1", "D2") and f["uid"] == "fc9e8364a069b"):
                    continue
                if f.get("origin") == "user":
                    f["stale"] = True
                else:
                    text, gaps, origin = writer.write_field(self.sid, f, cat, (ev.get(d["code"]) or {}).get("type"),
                                                            answers, self.entry, corpus, files)
                    f.update(text=text, gaps=gaps, origin=origin, confirmed=False)
                    f["status"] = writer.field_status(f)
                    f["checks"] = checker.check_field(f, text, corpus, attachments=len(files))
                changed = True
            if changed:
                self.store.update_draft(d["id"], fields=d["fields"])

    # ---- matches and picks -----------------------------------------------------------------------
    def matches(self, refresh=False):
        key = meter.snapshot_key(self.facts) + "|" + str(self.entry.get("name"))
        cached = self.store.get_session(self.sid)["matches"]
        if cached and cached.get("key") == key and not refresh:
            data = cached["data"]
        else:
            data = matcher.match(self.sid, self.facts, self.entry)
            declined = [q for q in ("offer_product", "offer_other") if meter.value(self.facts, q) is False]
            data["nudges"] = meter.nudges(self.facts, declined=declined)
            data["meter"] = {k: v for k, v in meter.meter(self.facts).items() if k != "by_form"}
            self.store.update_session(self.sid, matches={"key": key, "data": data})
            self._event("matches_shown", count=data["count"], strong=data["strong"], hidden=data["hidden"],
                        fallback=data["fallback"], nudges=len(data["nudges"]))
        if self.flow.get("phase") == "interview" and self.current().get("mode") == "done":
            self.flow["phase"] = "matches"
            self._save()
        return data

    def _match_items(self):
        data = self.matches()
        return {it["code"]: it for g in data["groups"] for it in g["items"]}

    def pick(self, codes):
        items = self._match_items()
        codes = [c for c in dict.fromkeys(codes) if c in items]
        if not codes:
            raise UserError("Pick at least one category from your matches.")
        existing = {d["code"] for d in self.store.drafts(self.sid)}
        new = [(c, items[c]["angle"]) for c in codes if c not in existing]
        answers, corpus, files = self.answers(), self.corpus(), self.store.files(self.sid)
        filled = writer.fill_many(self.sid, new, answers, self.entry, corpus, files) if new else {}
        for code, angle in new:
            fields = filled[code]
            self._check_fields(fields, corpus, len(files))
            self.store.create_draft(self.sid, code, catalog.get(code).form_id, fields)
        total = sum(items[c]["fee"]["amount"] for c in codes)
        self._event("forms_picked", codes=codes, new=len(new), total_fee=total)
        self.flow["phase"] = "review"
        self._save()
        return self.drafts_view()

    def unpick(self, did):
        d = self.store.get_draft(did)
        if d and d["session_id"] == self.sid and d["status"] in ("draft",):
            self.store.delete_draft(did)

    def _check_fields(self, fields, corpus, n_files):
        """Checks for freshly written boxes (writer text: nothing in them counts as typed by the user)."""
        flagged = []
        for f in fields:
            f["checks"] = checker.check_field(f, f.get("text"), corpus, attachments=n_files)
            for c in f["checks"]:
                if c["kind"] == "trace" and c["level"] == "fix":
                    flagged.append((f, c["items"]))
        for f, items in flagged:  # model second opinion: derived numbers, abbreviations
            cleared = checker.ai_clear(self.sid, items, f["text"], corpus)
            if cleared:
                f.setdefault("allow", []).extend(cleared)
                f["checks"] = checker.check_field(f, f["text"], corpus, attachments=n_files, allow=f["allow"])

    # ---- review ----------------------------------------------------------------------------------
    def _draft(self, did):
        d = self.store.get_draft(did)
        if not d or d["session_id"] != self.sid:
            raise UserError("That draft isn't in this session.")
        return d

    def _field(self, d, uid):
        for f in d["fields"]:
            if f["uid"] == uid:
                return f
        raise UserError("Unknown field.")

    def _locked(self, d):
        if d["status"] in ("verified", "saved", "approved", "save_failed", "saved_unverified"):
            raise UserError("This form is already approved. Reopen it to make changes.")

    def open_field(self, did, uid):
        d = self._draft(did)
        f = self._field(d, uid)
        if not f.get("opened"):
            f["opened"] = True
            self.store.update_draft(did, fields=d["fields"])
        return f

    def edit_field(self, did, uid, text):
        d = self._draft(did)
        self._locked(d)
        f = self._field(d, uid)
        old = f.get("text") or ""
        text = (text or "").replace("\r\n", "\n")
        if text == old:
            return {"field": f, "offer": None}
        key = f"{did}:{uid}"
        model_tokens = self.flow.setdefault("model_tokens", {})
        mt = set(model_tokens.get(key, []))
        if f.get("origin") != "user":     # items the writer put here and the checker flagged stay flagged
            mt |= set(checker.untraceable(old, self.corpus(exclude=key), f.get("allow", [])))
        pending = (self.flow.get("proposals") or {}).pop(key, None)
        from_model = bool(pending) and text == pending.get("text")
        if from_model:
            mt |= set(pending.get("untraceable") or [])
        else:
            self._review_edits()[key] = text      # the user's own words count as their facts
        model_tokens[key] = sorted(t for t in mt if _token_re(t).search(text))
        f.update(text=text, origin="user", opened=True, confirmed=False, stale=False)
        f["status"] = writer.field_status(f)
        self._recheck(did, f, len(self.store.files(self.sid)))
        self.store.update_draft(did, fields=d["fields"])
        offer = self._propagation_offer(did, old, text)
        self._event("field_filled" if not old.strip() else "user_correction", draft=did, code=d["code"], uid=uid,
                    chars_before=len(old), chars_after=len(text), offer=bool(offer),
                    via="suggestion" if from_model else "typed")
        self._save()
        return {"field": f, "offer": offer}

    def _propagation_offer(self, did, old, new):
        """Changed numbers / names, with the exact sentences that would change, for the user to confirm."""
        pairs = _token_changes(old, new)
        if not pairs:
            return None

        def examples(text):
            out = []
            for sent in textutil.sentences(text or ""):
                after = _replace_tokens(sent, pairs)
                if after != sent:
                    out.append({"before": sent, "after": after})
            return out[:2]

        targets = []
        for d in self.store.drafts(self.sid):
            if d["id"] == did or d["status"] not in ("draft",):
                continue
            for f in d["fields"]:
                ex = examples(f.get("text"))
                if ex:
                    targets.append({"draft_id": d["id"], "uid": f["uid"], "code": d["code"], "title": f["title"],
                                    "examples": ex})
        facts = []
        for q, v in self.answers().items():
            ex = examples(v)
            if ex:
                facts.append({"qid": q, "title": meter.SHORT.get(q, q), "examples": ex})
        if not targets and not facts:
            return None
        return {"pairs": [{"old": o, "new": n} for o, n in pairs], "targets": targets, "facts": facts}

    def propagate(self, pairs, targets, update_facts=True, facts=None):
        """Apply an edited shared fact to the confirmed boxes of other picked forms (and saved answers).
        Whole numbers / names only: years and bare single digits are never touched."""
        pairs = [(p["old"], p["new"]) for p in pairs if _changeable(p["old"]) and _changeable(p["new"])]
        changed = 0
        n_files = len(self.store.files(self.sid))
        for t in targets:
            d = self._draft(t["draft_id"])
            if d["status"] not in ("draft",):
                continue
            f = self._field(d, t["uid"])
            txt = _replace_tokens(f.get("text") or "", pairs)
            if txt != f.get("text"):
                f.update(text=txt, confirmed=False, origin="user")
                changed += 1
                self.store.update_draft(d["id"], fields=d["fields"])
        if update_facts:
            wanted = None if facts is None else {x["qid"] if isinstance(x, dict) else x for x in facts}
            for q, v in self.answers().items():
                if wanted is not None and q not in wanted:
                    continue
                nv = _replace_tokens(v, pairs)
                if nv != v:
                    self._set_fact(q, nv, source="correction")
        for d in self.store.drafts(self.sid):
            if d["status"] == "draft":
                for f in d["fields"]:
                    self._recheck(d["id"], f, n_files)
                self.store.update_draft(d["id"], fields=d["fields"])
        self._event("user_correction", what="propagate", pairs=len(pairs), fields=changed, facts=update_facts)
        self._save()
        return changed

    def confirm_field(self, did, uid, confirmed=True):
        d = self._draft(did)
        self._locked(d)
        f = self._field(d, uid)
        f["opened"] = True
        f["confirmed"] = bool(confirmed)
        self.store.update_draft(did, fields=d["fields"])
        return f

    def chat_edit(self, did, uid, instruction):
        """Returns a proposal; nothing changes until the user accepts it (edit_field)."""
        d = self._draft(did)
        self._locked(d)
        f = self._field(d, uid)
        corpus = self.corpus()
        text, origin = writer.edit_with_instruction(self.sid, f, f.get("text") or "", instruction, corpus)
        if text is None:
            self._event("chat_edit", draft=did, uid=uid, origin=origin)
            raise UserError("I can't rewrite this right now. You can edit the text directly.")
        bad = checker.untraceable(text, corpus, f.get("allow", []))
        self.flow.setdefault("proposals", {})[f"{did}:{uid}"] = {"text": text, "untraceable": bad}
        self._event("chat_edit", draft=did, uid=uid, origin=origin, untraceable=len(bad))
        self._save()
        return {"proposal": text, "chars": len(text), "limit": f.get("limit"), "origin": origin,
                "untraceable": bad}

    def refresh_field(self, did, uid):
        d = self._draft(did)
        self._locked(d)
        f = self._field(d, uid)
        corpus, files = self.corpus(), self.store.files(self.sid)
        ev = meter.evaluate(self.facts)
        text, gaps, origin = writer.write_field(self.sid, f, catalog.get(d["code"]), (ev.get(d["code"]) or {}).get("type"),
                                                self.answers(), self.entry, corpus, files)
        f.update(text=text, gaps=gaps, origin=origin, confirmed=False, stale=False)
        f["status"] = writer.field_status(f)
        self._check_fields([f], corpus, len(files))
        self.store.update_draft(did, fields=d["fields"])
        return f

    def approval_blockers(self, d):
        out = []
        for f in d["fields"]:
            if not f.get("confirmed"):
                out.append(f"Check and confirm “{f['title']}”.")
            for c in checker.blockers(f.get("checks") or []):
                out.append(f"{f['title']}: {c['msg']}")
        if self.mode == "l1":
            miss = saver.missing_entry(self.entry, meter.value(self.facts, "employees"),
                                       meter.value(self.facts, "industry"))
            if miss:
                out.append("Complete the entry details before saving: " + ", ".join(miss[:6]) + ".")
        return out

    def approve(self, did):
        d = self._draft(did)
        if d["status"] in ("approved", "verified", "save_failed", "saved_unverified"):
            return self.drafts_view(did)
        bl = self.approval_blockers(d)
        if bl:
            raise UserError(" ".join(bl[:4]))
        self.store.update_draft(did, status="approved")
        self._event("form_approved", draft=did, code=d["code"], form_id=d["form_id"],
                    edited=sum(1 for f in d["fields"] if f.get("origin") == "user"))
        if self.mode == "l1":
            return self.save(did)
        self.store.update_draft(did, verify={"ok": False, "stage": "demo", "message": "Approved and kept here. "
                                             "Saving to Stevie is off in demo mode."})
        return self.drafts_view(did)

    def reopen(self, did):
        d = self._draft(did)
        if d["status"] == "verified":
            raise UserError("This draft is already saved on Stevie (L1).")
        self.store.update_draft(did, status="draft")
        return self.drafts_view(did)

    def save(self, did):
        d = self._draft(did)
        if d["status"] not in ("approved", "save_failed", "saved_unverified"):
            raise UserError("Approve the form first; nothing is saved before your approval.")
        bl = self.approval_blockers(d)
        if bl:
            raise UserError("This form needs another look before saving: " + " ".join(bl[:3]))
        client = self.clients.get(self.sid)
        if client is None:
            res = {"ok": False, "stage": "sign_in", "message": "Not signed in to Stevie's test system (L1) in this "
                   "browser session. Your approved draft is kept here; sign in again to save it."}
        else:
            answers = {f["uid"]: f.get("text") or "" for f in d["fields"]}
            angle = (meter.evaluate(self.facts).get(d["code"]) or {}).get("type")
            res = saver.save_and_verify(
                client, d, self.entry, answers, files=self.store.files(self.sid, with_content=True),
                employees=meter.value(self.facts, "employees"), industry=meter.value(self.facts, "industry"),
                nominee_name=writer.nominee_name(self.entry, angle),
                is_non_english=not self.entry.get("is_english", True),
                already_added=(d.get("verify") or {}).get("materials_added") or [],
                log=lambda name, **kw: self._event(name, draft=did, **kw))
        status = "verified" if res.get("ok") else ("saved_unverified" if res.get("stage") == "done" else "save_failed")
        self.store.update_draft(did, status=status, verify=res, nomination_id=res.get("nomination_id"),
                                category_id=res.get("category_id"))
        if res.get("nomination_id"):
            self._event("draft_saved", draft=did, code=d["code"], nomination_id=res.get("nomination_id"))
        if res.get("ok"):
            self._event("draft_verified", draft=did, code=d["code"], nomination_id=res["nomination_id"],
                        checks=res.get("checks"))
        if all(x["status"] in ("verified",) for x in self.store.drafts(self.sid)):
            self.flow["phase"] = "done"
            self._save()
        return self.drafts_view(did)

    # ---- files and links (J1) --------------------------------------------------------------------
    def add_link(self, url, name=None):
        url = (url or "").strip()
        if not re.match(r"^https?://[^\s]+\.[^\s]+$", url):
            raise UserError("Please paste a full link starting with http:// or https://")
        fid = self.store.add_file(self.sid, "url", (name or url)[:120], url=url)
        self._event("file_added", what="url")
        return fid

    def add_file(self, filename, content, name=None):
        if not content:
            raise UserError("That file is empty.")
        if len(content) > 10 * 1024 * 1024:
            raise UserError("Files must be 10 MB or smaller.")
        safe = re.sub(r"[^A-Za-z0-9._ -]", "_", filename or "attachment")[:120]
        fid = self.store.add_file(self.sid, "file", (name or safe)[:120], filename=safe, content=content)
        self._event("file_added", what="file", size=len(content))
        return fid

    def remove_file(self, fid):
        self.store.delete_file(self.sid, fid)

    # ---- views -----------------------------------------------------------------------------------
    def drafts_view(self, did=None):
        out = []
        for d in self.store.drafts(self.sid):
            if did and d["id"] != did:
                continue
            cat = catalog.get(d["code"])
            out.append({
                "id": d["id"], "code": d["code"], "name": cat.name, "group": cat.group, "form_id": d["form_id"],
                "form_title": FORM_TITLE.get(d["form_id"]), "status": d["status"], "fields": d["fields"],
                "nomination_id": d["nomination_id"], "verify": d["verify"], "fee": catalog.fee(d["code"]),
                "blockers": self.approval_blockers(d) if d["status"] == "draft" else [],
            })
        return out[0] if did and out else out

    def input_spec(self):
        cur = self.current()
        qid, mode = cur.get("qid"), cur.get("mode")
        if not qid or mode == "done":
            m = meter.meter(self.facts)
            return {"kind": "done", "mode": "done", "can_match": m["open"] > 0}
        q = questions.Q[qid]
        spec = {"qid": qid, "mode": mode, "kind": q.kind, "topic": q.topic, "placeholder": q.placeholder,
                "why": q.why, "optional": q.optional, "skip_label": "Skip", "chips": [],
                "skip_suggested": conductor.skip_suggested(self.facts, qid), "revisit": bool(cur.get("revisit"))}
        if q.stage in (1, 2, 3, 4) and q.kind in ("long", "text"):
            spec["chips"] = ["explain", "example", "help", "skip"]
        elif qid in conductor.NOT_SKIPPABLE:
            spec["chips"] = ["explain"]
        else:
            spec["chips"] = ["explain", "skip"]
        if q.kind == "multi":
            spec["options"] = [{"value": v, "label": l} for v, l in questions.NOMINEE_TYPES]
        elif q.kind == "yesno":
            spec["options"] = [{"value": True, "label": "Yes"}, {"value": False, "label": "No"}]
        elif qid == "industry":
            spec["options"] = [{"value": i, "label": i} for i in meter.industry_choices()] + \
                              [{"value": "Not listed", "label": "Not listed"}]
        elif qid == "sector":
            spec["options"] = [{"value": s, "label": questions.sector_label(s)} for s in _sectors()]
        elif qid == "tech_segment":
            spec["options"] = [{"value": t, "label": questions.TECH_SEGMENT_LABELS.get(t, t)}
                               for t in list(catalog.tech_segments()) + ["none"]]
        elif qid == "gender":
            spec["options"] = [{"value": "female", "label": "Yes"}, {"value": "male", "label": "No"}]
            spec["skip_label"] = "Prefer not to say"
        elif q.kind == "entry":
            types = meter.nominee_types(self.facts)
            primary = self.entry.get("primary_type") or (types[0] if types else "organization")
            extra = [("person_name", "Person's name"), ("team_name", "Team or department name"),
                     ("product_name", "Product or service name")]
            names = [k for k, _ in extra if k.split("_")[0].replace("person", "individual") in types and
                     k.split("_")[0].replace("person", "individual") != primary]
            spec["entry"] = {
                "fields": [{"key": k, "label": (f"Nominee name ({TYPE_LABEL.get(primary, '').lower()})"
                                                if k == "name" else l), "hint": h, "required": r}
                           for k, l, h, r in questions.ENTRY_FIELDS],
                "extra_names": [{"key": k, "label": l} for k, l in extra if k in names],
                "values": self.entry,
            }
        if mode == "followup":
            spec.update(kind="long", chips=["skip"], skip_label="I don't know", placeholder="")
        elif mode == "help_micro":
            spec.update(kind="text", chips=["skip"], skip_label="Stop helping", placeholder="",
                        micro_index=cur.get("idx", 0), micro_total=len(cur.get("micro", [])))
        elif mode == "help_draft":
            spec.update(kind="draft", chips=["skip"], skip_label="Start over", draft=cur.get("draft", ""))
        elif mode == "skip_offer":
            spec.update(chips=["help", "example", "skip"], skip_label="Skip anyway")
        if cur.get("revisit") and mode == "main":
            v = meter.value(self.facts, qid)
            if isinstance(v, str):
                spec["prefill"] = v
            if meter.answered(self.facts, qid) and "skip" in spec["chips"]:
                spec["skip_label"] = "Keep my answer"
        return spec

    def state(self, after_id=0):
        m = meter.meter(self.facts)
        mt = dict(self.metrics)
        mt.pop("asked_log", None)
        cur = self.current()
        cur_stage = conductor.stage_of(cur.get("qid")) if cur.get("qid") else 0
        return {
            "session": {"id": self.sid, "mode": self.mode, "l1": self.store.get_session(self.sid)["l1"],
                        "ai": ai.status(self.sid)},
            "phase": self.flow.get("phase"),
            "messages": self.store.messages(self.sid, after_id),
            "input": self.input_spec(),
            "meter": {"open": m["open"], "eligible": m["eligible"], "needs_check": m["needs_check"], "raw": m["raw"],
                      "forms": [{"id": f, "title": FORM_TITLE[f], **{k: m["by_form"][f][k] for k in
                                                                     ("raw", "eligible", "needs_check", "fillable")}}
                                for f in PILOT_FORMS],
                      "first_unlock": bool(self.flow.get("first_unlock")),
                      "preview": meter.preview_text(self.facts, cur_stage) if cur_stage in (1, 2, 3) else ""},
            "topics": conductor.topic_states(self.facts, cur.get("qid")),
            "answers": {q: {"status": self.facts[q]["status"], "value": self.facts[q]["value"]}
                        for q in questions.MEGA_IDS if q in self.facts},
            "entry": self.entry,
            "files": self.store.files(self.sid),
            "drafts": [{"id": d["id"], "code": d["code"], "status": d["status"],
                        "nomination_id": d["nomination_id"]} for d in self.store.drafts(self.sid)],
            "metrics": mt,
        }


# ---- helpers -------------------------------------------------------------------------------------
def _parse_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value or "").lower().replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(k|thousand)?", s)
    if not m:
        return None
    n = float(m.group(1)) * (1000 if m.group(2) else 1)
    return int(n)


def _sectors():
    """Sectors a nominee can have (technology segments are asked separately)."""
    return [s for s in catalog.sectors() if not s.startswith("tech_")]


def _parse_money(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value or "").lower().replace(",", "").replace("usd", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(thousand|million|billion|mm|bn|k|m|b)?(?![a-z])", s)
    if not m:
        return None
    mult = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mm": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9,
            "billion": 1e9}.get(m.group(2) or "", 1)
    return int(float(m.group(1)) * mult)


def _match_industry(text):
    if not text:
        return None
    canon = getattr(catalog, "canonical_industry", lambda x: None)(text)
    if canon:
        return canon
    choices = meter.industry_choices()
    t = text.strip().lower()
    for c in choices:
        if c.lower() == t:
            return c
    tt = set(re.findall(r"[a-z]{3,}", t)) - {"and", "the", "services", "products"}
    best, best_n = None, 0
    for c in choices:
        ct = set(re.findall(r"[a-z]{3,}", c.lower())) - {"and", "the", "services", "products"}
        n = len(tt & ct)
        if n > best_n:
            best, best_n = c, n
    return best if best_n >= 1 and len(tt) <= 3 else (best if best_n >= 2 else None)


def _changeable(tok):
    """Propagation never touches years or bare single digits (too easy to hit by accident)."""
    t = str(tok or "").replace("$", "").replace(",", "").strip()
    return bool(t) and not re.fullmatch(r"(19|20)\d\d", t) and not re.fullmatch(r"\d", t)


def _token_re(tok):
    """Whole-token pattern: '5' never matches inside '$1.5M', '25%' or '2025'; names match whole words."""
    tok = str(tok)
    if re.search(r"\d", tok):
        return re.compile(r"(?<![\w.$])" + re.escape(tok) + r"(?![\w%]|[.,]\d)")
    return re.compile(r"(?<!\w)" + re.escape(tok) + r"(?!\w)")


def _replace_tokens(text, pairs):
    for old, new in pairs:
        text = _token_re(old).sub(lambda m, n=new: n, text)
    return text


def _token_changes(old, new):
    """Changed numbers / names between two versions of a field: [(old_token, new_token)]."""
    pairs = []
    o_nums = [r for r, _ in textutil.numbers(old)]
    n_nums = [r for r, _ in textutil.numbers(new)]
    rem = [x for x in o_nums if x not in n_nums]
    add = [x for x in n_nums if x not in o_nums]
    if rem and len(rem) == len(add):
        pairs += [(o, n) for o, n in zip(rem, add) if _changeable(o) and _changeable(n)]
    o_n = textutil.proper_nouns(old)
    n_n = textutil.proper_nouns(new)
    rem = [x for x in dict.fromkeys(o_n) if x not in n_n]
    add = [x for x in dict.fromkeys(n_n) if x not in o_n]
    if len(rem) == 1 and len(add) == 1:
        pairs.append((rem[0], add[0]))
    return pairs
