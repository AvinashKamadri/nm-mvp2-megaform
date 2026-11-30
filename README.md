# Nomination Assistant, MVP 2 (mega-form-first)

Owner: Deepu. One side of the two-MVP experiment (`docs/EXPERIMENT_RULES.md`); design in `docs/PRODUCT_PLAN.md`
(its "MVP overrides" win). Answer once, nominate many times: one structured chat interview fills every pilot form
it can (ABA 2027: Organization 288, Essay 273, Product/Service 275; 525 categories), the user picks categories,
checks and approves every word, and approved drafts are saved and read back on Stevie's test system (L1).
Never submits, never pays, never shows scores or win chances.

## Run

```
# PowerShell or Git Bash on this PC, from the repo root
.venv/Scripts/python -m uvicorn mvp2.app:app --port 8102      # or: .venv/Scripts/python -m mvp2  (127.0.0.1:8102)
```
Open http://127.0.0.1:8102. Two ways in: **Start as a test entrant on L1** (`register_test_entrant()` +
`sign_in()`, only when L1 at `http://localhost:18000` is reachable) or **Try the demo (no L1)** (everything works;
approved drafts stay in MVP 2's database). The schema migrates itself on first use; to do it explicitly:
`.venv/Scripts/python -m mvp2 migrate`.

Note (26 Nov): during this build another process (identifying itself as mvp1) was listening on 127.0.0.1:8102, so
local checks ran with `MVP2_PORT=8112 .venv/Scripts/python -m mvp2`.

## Tests

```
.venv/Scripts/python -m pytest tests/mvp2 -q                 # uses TEST_DATABASE_URL (nm_mvp2_test)
.venv/Scripts/python tests/mvp2/run_fixtest.py [pytest args]  # same suite on nm_mvp2_fixtest (URL built in code)
```
57 tests, fake model via `gateway.set_fake`, the real foundation (forms, catalog, eligibility, stevie), the real
MySQL test database (`TEST_DATABASE_URL`: migrated from scratch, wiped after every test, dropped at the end; the
foundation's log rows are routed there with `logs.use_engine`), and the real `foundation.stevie.L1Client` over a
fake L1 transport (`tests/mvp2/l1fake.py`). Covers: conductor order / skip / bending / follow-up cap, meter counts
(184 / 389 / 525 before eligibility), writer limit enforcement (retry shorter, then trim), essay composition,
checker traceability, window, the company profile end to end to verified drafts, traps kept out of achievement
boxes, the no-USA filter variant (0 recommendations), L1 unreachable, propagation of an edited fact, the JSON API,
and the 27 Nov review fixes (`test_mvp2_fixround.py`: revisit Skip keeps answers, whole-token propagation,
whole-value traceability, chat suggestions never whitelist themselves, trap facts kept out of the essay, one
output-token cap, truncated replies rejected, nudge fees, release-date upper bound, save retries).

## Replay a test profile

```
.venv/Scripts/python -m mvp2.replay company            # also: individual_team, product
  --max-picks N      categories to pick (default 3; best fit per fillable form first)
  --accept-offers    say yes when offered extra forms (default no)
  --no-l1            stop at approved drafts kept locally
  --fake-model       deterministic offline model (no cost)
  --test-db          store the run in TEST_DATABASE_URL instead of DATABASE_URL
```
A scripted tester answers only from `foundation/testdata/profiles.json` ("I don't know" for missing items; trap
facts go into the history answer). The run uses the same engine as the web app and prints the questions asked,
matches, picks, per-draft verify checks, time, and model calls / tokens / cost from the logs, or why it did not
reach verified drafts.

## Settings (environment variables; the repo's git-ignored `.env` is loaded)

| Variable | Use |
|---|---|
| `DATABASE_URL` / `TEST_DATABASE_URL` | MySQL `nm_mvp2` / `nm_mvp2_test` (engine from `foundation.db.engine()`) |
| `MVP2_HOST`, `MVP2_PORT` | `python -m mvp2` bind address (default 127.0.0.1:8102) |
| `MVP2_AUTO_MIGRATE` | `0` turns off migrate-on-first-use |
| `NM_MVP`, `GEMINI_API_KEY_FILE`, `GEMINI_MODEL`, `GEMINI_THINKING_LEVEL`, `L1_BASE_URL`, `NM_LOG_DIR` | foundation settings |

## How it works

| Module | Job |
|---|---|
| `questions.py` | question bank: opener, entry details, eligibility facts (USA operations, employees, revenue, industry, sector, technology segment only for tech industries, gender/age only for people), the pilot mega questions C1 D1 D2 E1 F1 G1 G3 G4 J2 J1 with plain prompts, Explain text (Stevie's winning-entry advice), fallback examples and micro questions |
| `fieldmap.py` + `data/` | MVP 2's own mapping (`megaform_map.json`, `megaform_needs.json`, pilot forms only; see `data/README.md`) |
| `conductor.py` | code-only order: stage 1 D1+D2 (Essay), stage 2 C1+E1 (Organization), stage 3 F1+G1+G3+G4 (Product), then J2+J1; a product goes to stage 3 first and is offered the other forms; an organization is offered the product stage; first-stage questions are skipped only after an offer of help; others skip in one tap |
| `interviewer.py` | depth follow-ups: code finds the gap (number, date in window, comparison, evidence, detail), Gemini phrases one question or declines; max 2 per question |
| `helper.py` | Explain, Give me an example (always a made-up nominee, labelled, never stored as a fact), Help me answer (2-3 micro questions, then a draft from the replies only; the user edits / keeps it) |
| `meter.py` | fillable forms -> categories -> `foundation.eligibility` (best verdict over the nominee's types) -> counts, stage previews, honest unlock nudges |
| `matcher.py` | Gemini fit labels Strong / Good / Possible + one-line reason, batched structured output; poor fits hidden; grouped; fees from `catalog.fee()`; needs-check items shown as such |
| `writer.py` | fills each field from saved answers for the picked category; essay composed from D1 + C1/E1/D2; code-enforced limits (retry shorter, then trim at a sentence end); one retry to drop untraceable items; gaps left empty |
| `checker.py` | limits, required, placeholders, window, attachments note, traceability (numbers and proper nouns must appear in the user's own words); AI second opinion accepted only with a quote found in the answers |
| `engine.py` | the session state machine shared by the web app and the replay; review (open / confirm every field, edit, chat edit, propagate a changed fact, refresh after an answer changes), approve, save |
| `saver.py` | save + verify only through `foundation.stevie`, only after approval: create nomination, one full draft save (answers + 8 entry fields + language flag; no shipping address, per the lead decision), files / links, `verify_draft` |
| `store.py`, `db.py`, `migrations/` | MySQL via SQLAlchemy Core; Alembic migrations (version table `mvp2_alembic_version`) |
| `app.py`, `static/` | the JSON API and a plain HTML/CSS/JS client (chat + side panel, matches, review, done; light/dark; phone layout; keyboard and screen-reader labels; one gold accent; small motion) |
| `replay.py` | scripted end-to-end replays |

Every AI step goes through `foundation.gateway` with a step name: `interviewer.followup`, `helper.explain`,
`helper.example`, `helper.help`, `helper.help_draft`, `matcher.fit`, `writer.field`, `writer.essay`, `writer.edit`
(+ `.shorter` / `.fix` retries), `checker.trace`. Every step has a plain-code fallback, so the product keeps
working while the Gemini key returns 401 (the UI says so on the matches screen); after three failures in a row a
session skips the model for 60 s. Events (`logs.log("events", session_id, ...)`): `session_started`,
`question_asked`, `question_answered`, `followup_asked`, `question_skipped`, `skip_help_offered`, `help_used`,
`first_unlock`, `interview_done`, `matches_shown`, `forms_picked`, `user_correction`, `chat_edit`, `form_approved`,
`draft_saved`, `draft_verified`, `save_failed`, `ai_unavailable`. Per-session question counts and timestamps are in
the session's `metrics` (`GET /api/sessions/{id}/metrics`, which also returns the model cost from the logs).

## JSON API (version 1)

All UI-to-backend traffic uses these endpoints; the HTML page is one client of them. JSON in, JSON out; errors are
`{"error": "..."}` with 400 (fixable by the user), 404 (unknown session), 502/503 (L1 problems).

| Method and path | Body | Returns |
|---|---|---|
| `GET /api/health` | | `{ok, api, mvp}` |
| `GET /api/config` | | program facts (eligibility period, deadlines), `l1_reachable`, model |
| `POST /api/sessions` | `{mode: "demo" or "l1"}` | session state |
| `GET /api/sessions/{id}?after=N` | | state; `messages` after message id N |
| `POST /api/sessions/{id}/answer` | `{qid?, value, after?}` | state (value: text, number, bool, list of nominee types, or the entry-details object) |
| `POST /api/sessions/{id}/skip` / `explain` / `example` / `help` | `{qid?, after?}` | state |
| `POST /api/sessions/{id}/goto` | `{qid}` | state (re-answer one question) |
| `POST /api/sessions/{id}/answer-more` | `{questions: [qid]}` | state (from an unlock nudge) |
| `GET /api/sessions/{id}/matches?refresh=1` | | `{count, strong, hidden, fallback, groups:[{group, items:[{code, name, fit, fit_label, reason, fee, eligibility, needs_check, angle, nominee_name, angle_differs}]}], nudges:[{form_id, questions, gain, text}], meter}` |
| `POST /api/sessions/{id}/picks` | `{codes: [...]}` | `{drafts}` (written and checked) |
| `GET /api/sessions/{id}/drafts` | | `{drafts}` |
| `DELETE /api/sessions/{id}/drafts/{did}` | | `{drafts}` |
| `POST /api/sessions/{id}/drafts/{did}/fields/{uid}` | `{opened?, text?, confirmed?}` | `{draft, offer}` (offer = propagate a changed fact) |
| `POST /api/sessions/{id}/drafts/{did}/fields/{uid}/chat` | `{instruction}` | `{proposal, chars, limit}` (not applied until sent back as `text`) |
| `POST /api/sessions/{id}/drafts/{did}/fields/{uid}/refresh` | | `{draft}` |
| `POST /api/sessions/{id}/propagate` | `{pairs, targets, update_facts}` | `{changed, drafts}` |
| `POST /api/sessions/{id}/drafts/{did}/approve` | | `{draft}` (L1 mode: saves and verifies) |
| `POST /api/sessions/{id}/drafts/{did}/save` / `reopen` | | `{draft}` |
| `POST /api/sessions/{id}/links` | `{url, name?}` | `{files}` |
| `POST /api/sessions/{id}/files` | multipart `file`, `name?` | `{files}` |
| `DELETE /api/sessions/{id}/files/{fid}` | | `{files}` |
| `GET /api/sessions/{id}/metrics` | | `{metrics, cost}` |

Session state: `{session:{id, mode, l1, ai}, phase, messages:[{id, role, kind, text, meta}], input:{qid, mode,
kind, options, chips, skip_label, skip_suggested, why, entry, draft, prefill}, meter:{open, eligible, needs_check,
raw, forms, first_unlock, preview}, topics, answers, entry, files, drafts, metrics}`.

## Status (27 Nov)

- 26 Nov: with L1 reachable, all three replays reached verified drafts on L1 and a browser run in L1 mode showed
  "Saved on Stevie (L1) and verified". Those L1 drafts (58, 59, 60, 67) were deleted on 27 Nov with the project
  lead's OK; the L1 tunnel is now closed.
- 27 Nov fix round after an independent review (no blockers): see WORKLOG.md for the list.
- The Gemini key still returns 401, so every run so far used the plain-code fallbacks (fit labels from word
  matching, the user's own words in the boxes). Prompts, schemas and step names are in place; the model path
  switches on by itself when the key works, and replays should be re-run then for the real comparison.

## Declared adaptations (for the project lead and Deepu to rule on)

Where MVP 2 asks or does something the plan's override 2 does not list:

| Adaptation | Where | Why |
|---|---|---|
| Gender question for people ("Is the nominee a woman?"), skippable | `questions.py` `gender`; asked only when the nominee types include a person (`conductor.setup_plan`) | The shared hard filter needs it: Woman of the Year, Best Female Entrepreneur and Women in AI Leadership are open only to women. Unknown is never guessed: skipping leaves those categories as "needs check". |
| Age question for people, skippable | `questions.py` `age`; same condition | The shared hard filter needs it for Best Young Entrepreneur (under 35). Skipping leaves it as "needs check". |
| Annual revenue, skippable | `questions.py` `revenue`; organizations only | foundation.eligibility uses revenue bands for Company of the Year size categories; without it those show as "needs check". |
| Technology segment, skippable | `questions.py` `tech_segment`; only for tech industries | foundation.eligibility needs it for Tech Startup / Tech Innovator of the Year (hardware, services, software, other). |
| The opener allows more than one nominee type (for example a person and her team) | `questions.py` `opener` | A team or product angle has its own categories; each category is checked with the matching nominee type. |
| Offers to add a product (organizations) or the organization (products) | `offer_product`, `offer_other` | The plan's "bends to the nominee" rule; the user decides, one tap. |
| J2 and J1 (evidence) asked once at the end, for all forms | `conductor.plan` | One evidence note serves every picked form. |
| Essay history goes in a paragraph labelled "Background:" | `checker.label_history`, writer prompts | Pre-2025 facts may appear only as clearly labelled background, never as achievements (review item 5). |

## Not done yet / known limits
- The writer's fallback uses the user's own words verbatim (first person, as typed); with the model it rewrites
  in the third person to each box.
- Attachments: files and links are stored and attached to every saved draft, but there is no per-form selection.
