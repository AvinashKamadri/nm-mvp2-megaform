# Nomination Assistant: Product Plan (MVP 2, mega-form-first) — owner: Deepu

Source: the team's product plan doc, 26 Nov 2026. Read `docs/EXPERIMENT_RULES.md` first.

## MVP overrides (these win over anything below)
1. **Model:** Gemini `gemini-4-argon` through `foundation.gateway` for every AI step (not Claude/Bedrock).
2. **Pilot interview questions (exact list):** the entry details (A1-A11, plus the opener "who or what are you
   nominating?" and the eligibility facts the shared filters need: USA operations, employees, industry,
   sector) and **9 mega questions**: 8 required by the pilot forms — C1, D1, D2, E1, F1, G1, G3, G4 — plus J2
   (optional evidence note on all three forms) and J1 (supporting files and links, optional). The doc text
   below that says "10 mega questions" or uses D3 / 704 categories for stage 1 describes the full 106-form
   product, not the pilot.
3. **Pilot stage order:** Stage 1 D1 + D2 (+ optional J2) completes the Essay form (184 categories). Stage 2
   C1 + E1 completes the Organization form (205; 389 in total). Stage 3 F1 + G1 + G3 + G4 completes the
   Product/Service form (136; 525 in total). Counts are before eligibility filtering.
4. **Promise:** guide every user toward at least one viable nomination wherever their information and
   eligibility support one; never invent information or pressure anyone into an unsuitable category.
5. **Scope:** only the 3 ABA pilot forms / 525 categories; stops at verified drafts on L1. No submission, no
   payment, no German, no cross-program nudges, no winner intelligence.
6. **Shared foundation:** form reader, catalog, eligibility, Stevie adapter, persistence, gateway and logging
   come from `foundation/`. Do not edit `foundation/`. Everything else is MVP 2's own.
7. **Fees:** only from `foundation.catalog.fee()`. Never placeholder prices.
8. **Storage:** MySQL (org-wide decision): MVP 2's own databases `nm_mvp2` / `nm_mvp2_test` via `DATABASE_URL` /
   `TEST_DATABASE_URL` (SQLAlchemy 2 + PyMySQL). No SQLite files.

## Concept
A chat assistant interviews the user once using one combined set of questions (the mega form), shows every
category the answers can already fill, fills the chosen forms automatically, and lets the user check and edit
each answer before saving. Answer once, nominate many times.

Goals: (1) super easy — one friendly conversation, one question at a time, help whenever unsure, no
form-reading, no blank boxes; (2) as many good nominations as possible — after the interview the user sees
every category their answers fill, and a nudge when one more answer would unlock more; (3) at least one viable
nomination wherever possible (see override 4); (4) the user stays in charge — every filled answer shown
clearly, easy to edit, saved only after approval; (5) built on Stevie's real forms.

Built from the Stevie Mega Nomination Form: 35 questions (11 entry details + 24 form questions) in 10 topics
covering every data field of the 106 live forms (video option left out). MVP 2's mapping data is in
`mvp2/data/` (copied from the analysis: `megaform_map.json` maps every live form field to mega ids;
`megaform_needs.json` lists the mega questions each form needs vs optional).

### Mega question ids used by the pilot
| id | Question | Pilot form field(s) |
|---|---|---|
| C1 | Describe the nominee: its history and past performance | Organization: history and past performance (1,250) |
| D1 | What has the nominee achieved since January 1, 2025? | Organization: achievements (1,500); Essay: the essay (4,900) |
| D2 | List up to 10 chief achievements, one line each | Essay: bullet list (1,150) |
| E1 | Why are these achievements unique or significant? Compare with others in the industry and/or the nominee's past performance | Organization: significance (1,500); also feeds the Essay |
| F1 | Key date: release date (brand-new product) or update date (new version) | Product: release date |
| G1 | Features, functions and benefits, and what is new | Product: features (2,000) |
| G3 | Market performance: sales in money or units vs expectations or past performance | Product: market performance field (2,500, shared with G4) |
| G4 | Reception: critics, customer satisfaction, links to reviews, testimonials | Product: same field as G3 |
| J2 | How the attachments back up the claims (name each attachment) | all three: optional note (1,500) |
| J1 | Supporting files and links (any number) | all three via `foundation.stevie` attachments/urls |

## User journey
Sign in (existing Stevie account; entry details prefilled) -> chat interview (one question at a time; Explain,
Example, Help me answer, Skip) -> your matches (fillable forms, eligible categories, fit labels) -> pick one or
many (fees and total shown; select all strong fits) -> auto-fill forms (real live forms, fitted to each box
limit) -> review and edit (check every field; edit here or in the chat) -> save drafts (one full save per form)
-> confirmed by read-back. Two loops back to the chat: from matches ("answer more, unlock more") and from review
("change an answer").

## The chat interview
Opening: "Who or what would you like to nominate?" (organization, person, team/department, product or
service). Then confirm entry details: names, location, size, industry, contact email, shipping address, and
whether answers are in English. Most come prefilled; the user confirms.

Question order follows the pilot stages (override 3) and bends to the nominee (a product goes to stage 3 early).

Help when unsure — at any question:
- **Explain**: what the question is after and what judges look for, in plain words.
- **Give me an example**: a short model answer for a similar nominee, clearly labelled as an example.
- **Help me answer**: 2-3 small follow-ups (numbers, dates, a comparison), then a drafted answer from the
  user's replies; the user edits or approves it before it is kept.

Skip: any question outside stage 1 can be skipped with one tap; questions that don't fit the nominee are
offered with skip suggested; skipped questions can be answered later from review.

Depth, not just coverage: ask a follow-up when something Stevie's winning-entry guide asks for is missing: a
number, a date inside the eligibility period, a comparison, or evidence. Keep answers long enough for the
longest box they will fill (up to 4,900 characters for the essay).

Progress you can feel: a meter "Your answers already fill N categories" rises as the user answers; before each
stage the chatbot says what it unlocks ("4 questions about your product open up 136 more categories").

## Matching
1. Fillable forms: a form is fillable when every question it needs has an answer (optional ones don't block).
2. Categories on those forms.
3. Categories the nominee can actually enter: `foundation.eligibility.check()` (program open, USA operations,
   nominee type, industry and size subcategory, sector, gender/age/ownership requirements; "needs check" items
   are shown as such, never silently passed).
Fit, not just fill: an AI step reads the answers against each category's name and description and labels it
Strong fit, Good fit or Possible fit with a one-line reason; poor fits are hidden; strong fits first.
Result screen: grouped by category group, count on top ("You can nominate in 37 categories"), each with fit
label, fee (from the catalog) and reason. Nudges: honest, never pushy; unlock nudges take the user back to
exactly the missing questions; always show the fee.

## Picking, auto-fill and review
Picking: tick one or many; running total of fees; "Select all strong fits". Nothing is created in Stevie yet.
Auto-fill per picked category: separate boxes get the matching answer rewritten to the box limit without
changing facts; the essay box gets one essay written from all mapped answers (background, achievements,
significance, results), modest and specific, within the limit; respect the eligibility window; attach files and
links; **no new facts** (gaps are left empty and flagged).
Review: each filled form as a clean card: question, filled answer, character counter (e.g. 1,212 of 1,500),
status (Filled from your answers / Needs your input / Optional, empty); edit directly or ask the chat ("make
this shorter"); the user must open or confirm every field before approving (no "approve all" on first pass);
an edit to a shared fact offers to update other picked forms that use it.
Checks before approval (plain pass/fix messages, not scores): limits, dates inside the window, no empty
required field, attachments present where needed, every number/name traceable to a saved answer.

## Saving (MVP)
Through `foundation.stevie` only: create the nomination, one full save of the approved form (answers + entry
details + shipping address + language flag), attach files and links, read back and verify. Never set a status,
never open checkout.

## UI
One chat with a quiet side panel; it should feel like talking to a helpful person.
Screens: Welcome/sign-in; Chat (one question at a time, chips Explain · Example · Help me answer · Skip);
Side panel (desktop) / top bar (phone): unlock meter, topic ticks, saved status; Your matches; Review (chat on
one side, form card on the other); Done (verified drafts list).
Design rules: one thing at a time (bot messages <= 3 lines; longer help in a fold); clean and calm (white
space, one accent colour, one type scale, light and dark themes); always show progress; small satisfying
motion (meter rises, field fills, first-nomination moment), never loud; nothing lost (approved answers save
automatically; resume later); phone first; accessible (contrast, keyboard, screen-reader labels, plain words).

## AI steps (all Gemini `gemini-4-argon` via the gateway)
| Step | Job |
|---|---|
| Interviewer | asks the questions in order, follow-ups for depth, decides when an answer is enough |
| Helper | Explain, Example, Help me answer |
| Matcher | Strong/Good/Possible fit + one-line reason per fillable eligible category |
| Writer | fills each picked form: fits answers to limits, writes the essay, respects the window |
| Checker | limits, dates, required fields, attachments, traceability (mostly code) |
Plain code (no AI): the conductor, fillable counting (meter), eligibility, fees, every Stevie call.

Data model: facts (one per mega id, per nominee, with approved flag); field map (MVP 2's own, versioned per form;
unknown live fields are asked as written and flagged); form drafts (one per picked category: answers, status,
Stevie nomination id); session state.

## Rules
1. The user approves every word before it is saved. 2. No invented facts; examples labelled and never copied
in. 3. Stevie decides (forms, prices, deadlines, status). 4. No scoring, no win prediction. 5. Honest nudges with
fees shown. 6. Respect eligibility periods and program rules. 7. Privacy: answers used only for the user's
nominations. 8. Stevie style: short, modest, specific, a few accomplishments told well, evidence for claims.
