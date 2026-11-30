# MVP 2 work log (mega-form-first, owner Deepu)

Times are local (IST, UTC+5:30). Effort is compared between the two MVPs, so every working block is logged.

## 2026-11-26

- 18:10 start. Read `docs/EXPERIMENT_RULES.md`, `docs/PRODUCT_PLAN.md`, `docs/FOUNDATION_API.md`, the existing
  foundation modules (config, logs, gateway), the snapshot (525 categories, 3 pilot forms) and the test profiles.
- 18:15 copied the pilot-only mega-form mapping into `mvp2/data/` (+ README).
- 18:15-18:30 backend core: question bank, field map, conductor (stage order + bending + skip rules),
  unlock meter (fillable forms -> categories -> eligibility), interviewer follow-ups, helper (explain /
  example / help me answer), matcher (batched fit labels), writer (limits, essay, window, no new facts),
  checker (limits, required, placeholders, window, traceability), saver (foundation.stevie only), engine,
  FastAPI JSON API, replay tool. Every AI step has a plain-code fallback (the Gemini key returns 401).
- 18:30-18:36 tests with thin foundation doubles (forms/catalog/eligibility/stevie not written yet): conductor,
  meter (184/389/525), writer limits, checker traceability, end-to-end company profile. 36 passing.
- 18:36-18:40 foundation modules landed: aligned to the real contract (Verdict.status, tech_segment and
  revenue_usd nominee fields -> new optional revenue / tech-segment questions, canonical industries, adapter
  entry validation, shipping rules, transport hook). Removed the doubles; tests now run on the real foundation.
- 18:40-18:45 coordinator: owner decisions. (1) one documented JSON API, env-only settings, `python -m mvp2`
  entry point; (2) MySQL for all stored data: store rewritten on SQLAlchemy 2 Core + PyMySQL (`mvp2/db.py`, one
  line to swap to foundation.db.engine()), Alembic migrations in `mvp2/migrations`, tests on TEST_DATABASE_URL
  with cleanup; e2e now drives the real foundation.stevie.L1Client over a fake L1 transport. 37 passing.
- 18:45-18:52 web client (plain HTML/CSS/JS on the JSON API): welcome / L1 or demo sign-in, chat with side panel
  (unlock meter, form ticks, stage preview, topic ticks), matches (groups, fit labels, fees, needs-check, nudges,
  running total, select all strong fits), review (field cards, counters, checks, confirm, chat edits, propagation
  offer, approve), done; light/dark, phone layout, keyboard + screen-reader labels, small motion.
- 18:52-18:58 checked the UI in headless Chrome over the DevTools protocol (no Node): full walkthroughs in light,
  dark and phone widths with screenshots; fixed grammar, layout and fallback-label issues found there.
- 18:58-19:00 coordinator: no shipping address in the interview or the draft save (lead decision); foundation READY
  (db.engine(), forms, catalog, eligibility, stevie): switched the engine to foundation.db.engine(), routed test
  log rows to the test database (logs.use_engine), DOUBLE timestamps (migration 0002; MySQL FLOAT lost ordering),
  strictly increasing row clock. Found that one earlier pytest run (18:53) wrote test log rows into the app
  database; deleting them was blocked (log data), so they are listed in the report for the owner instead.
- 19:00-19:07 L1 became reachable: replays for all three profiles reached verified drafts on L1 (58, 59, 60) and a
  UI run in L1 mode verified draft 67. Foundation 1.0.1: 38 MVP 2 tests passing; README written.
- 19:07 end (about 57 minutes of working time, 18:10-19:07).

## 2026-11-27 (fix round after the independent review)

- 10:42 start. Tests run on a separate database, nm_mvp2_fixtest (`tests/mvp2/run_fixtest.py` builds the URL in
  code, prints nothing); nothing written to nm_mvp2; L1 not contacted; fake model only.
- 10:42-10:50 fixes:
  1. Revisit Skip / typed "I don't know" / "skip" now keeps the answer and the drafts (`engine._keep_answer`;
     Skip reads "Keep my answer" in revisit mode).
  2. Propagation replaces whole tokens only, never years or bare single digits; the offer lists the exact
     before/after sentences and the user confirms which saved answers change.
  3. Traceability compares whole values and whole names (no substring matching).
  4. Accepted chat suggestions no longer whitelist themselves: boxes are checked without their own text,
     model-suggested items stay flagged (and out of the corpus), the suggestion shows its untraceable items;
     facts the user types are a warning, not a blocker.
  5. Pre-2025 facts: fallback essay and bullets are window-filtered; essay history is gathered into a paragraph
     labelled "Background:" (no pre-2025 awards, funding or milestones); a pre-2025 achievement sentence now
     blocks approval; trap tests cover the essay for company and individual_team, with and without the model.
  6. One output-token cap for every call (the gateway default); truncated replies (finish reason not STOP) are
     failures.
  7. Declared adaptations listed in README.md (gender and age for people, plus revenue, tech segment, multi-type
     opener, offers, evidence at the end, essay background label).
  8-13. Nudges show fees; save retries skip already-attached files and links; approved / failed-save drafts are
     locked and save re-checks approval; matcher marks missing or mis-cased codes as fallback (and logs it);
     re-asks, revisits and first fills are counted apart; release date must be on or before Mar 11, 2027.
- 10:50-10:53 19 new tests (57 in tests/mvp2), tests/foundation 133 passed on nm_mvp2_fixtest, foundation unchanged
  (check_foundation_sync --check). README updated.
- 10:53 end (about 11 minutes).
