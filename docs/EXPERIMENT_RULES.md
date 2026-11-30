# Nomination Assistant: two-MVP experiment rules (identical in both repos)

Two independent MVPs are built and compared on the same shared test environment (L1):

| | MVP 1: knowledge-first (Anirudh) | MVP 2: mega-form-first (Deepu) |
|---|---|---|
| Repo | `projects/flashbacklabs/nm-mvp1-knowledge` | `projects/flashbacklabs/nm-mvp2-megaform` |
| Design | `docs/SYSTEM_DESIGN.md` (in the MVP 1 repo) | `docs/PRODUCT_PLAN.md` (in the MVP 2 repo) |
| Hypothesis | An adaptive interviewer prepares stronger nominations with less repetitive questioning | One structured interview makes it far easier to complete several nominations |

## Identical finish line (a nomination counts as done only when all five pass)
1. Populate the actual Stevie nomination form for the chosen category (one of the 3 pilot forms).
2. Show every generated answer to the user.
3. The user can edit any answer and must explicitly approve the form.
4. Save the complete draft to L1 through the shared persistence adapter (`foundation.stevie`).
5. Read it back from Stevie and verify it (`verify_draft`): exists in the right category, status `saved`,
   every answer equals the approved text, the 8 entry details present (name, organization name, city, country,
   size, description, industry, email), attachments present. Stevie drafts carry no shipping address (the
   entrant save cannot store one), so shipping is neither sent nor checked; the language flag is sent as English.

No submission, no payment, nothing on live Stevie. L1 only (`http://localhost:18000` through the SSM tunnel).

## Pilot
American Business Awards 2027, three forms, 525 categories (frozen snapshot in `foundation/snapshot/`):

| Pilot form | Live form id | Categories | Fields (written path) |
|---|---|---|---|
| Organization | 288 "1 - Organization Form" | 205 | history and past performance (1,250); achievements since Jan 1, 2025 (1,500); why unique or significant (1,500); optional attachments note (1,500) |
| Essay | 273 "3 - Essay Form" | 184 | essay (4,900); up to 10 chief accomplishments as bullets (1,150); optional attachments note (1,500) |
| Product/Service | 275 "5 - Product Or Service" | 136 | release date (short text); features, functions, benefits (2,000); market performance + reception + testimonials (2,500); optional attachments note (1,500) |

Every pilot form starts with a required radio "video or written". Video is out of scope: the adapter always
answers it with the written option (288: "Written answers to the questions"; 273: "An essay of up to 4,900
characters"; 275: "An essay of up to 2,000 characters"). The user is never asked.

ABA facts (frozen 2026-11-26): eligibility period Jan 1, 2025 to Mar 11, 2027. Deadlines: Nov 18, 2026 (first
early bird, passed), Jan 11, 2027 (second early bird per FAQ; the fee PDF's second price step is "before
December 18": unresolved, confirm with Stevie), Feb 10, 2027 (primary), Mar 11, 2027 (final, +$55 late fee).
Nominees: any organization or person in the United States; the program is open to organizations with operations
in the USA. Submitters can be anyone, anywhere. Fees come only from `foundation.catalog.fee()` (transcribed from
ABA27EntryFees.pdf). Never show placeholder prices.

## Shared (one build, identical copy in both repos under `foundation/`) vs independent
Shared: form reader and frozen form schemas, category catalog and descriptions, eligibility tags and the hard
filters, Stevie L1 API adapter and sign-in, draft and attachment persistence with read-back verification, model
gateway, logging. The foundation supplies Stevie data and plumbing only: no question mapping, no prompts, no
ranking, no wording, no scoring.

Independent (each MVP builds its own, and never reads the other repo): interview method, fact extraction and
organization, answer writing, answer evaluation (internal only), category fit and recommendation logic, prompts,
user experience. MVP 2's mega-form mapping (`megaform_map.json`, `megaform_needs.json`) is MVP 2's own.

Both MVPs must pass every recommendation through `foundation.eligibility` (identical hard filters).

## Equal conditions
- Model: `gemini-3.8-flash` (lead decision 2026-11-27, replacing `gemini-4-argon` for cost) through `foundation.gateway`
  only, same configuration for both MVPs (thinking level `medium`,
  same output-token cap). Every call is logged with tokens, latency and cost. No other model, no direct API calls.
- Same snapshot, same three form versions, same test profiles (`foundation/testdata/profiles.json`).
- Record actual working time in `WORKLOG.md` (start/end time and what was done), so effort can be compared.

## Product rules for both
- Never show a numeric score or a chance of winning to the nominee. Internal checks are fine.
- Never invent facts. A missing fact is asked for, or left as a visible gap; never guessed.
- Guide every user toward at least one viable nomination wherever their information and eligibility support
  one. Never pressure anyone into an unsuitable category.
- Stevie's live forms, prices, deadlines and statuses are the truth.

## Engineering rules for both
- Python 3.12, FastAPI. **MySQL for all stored data** (org-wide decision, 26 Nov 2026): each MVP has its own
  databases (`DATABASE_URL` and `TEST_DATABASE_URL` in the git-ignored `.env`), accessed with SQLAlchemy 2 + PyMySQL;
  local MySQL 8.4 LTS on 127.0.0.1:3307 for development and tests, managed MySQL in production. No SQLite files.
  Frontend = plain HTML/CSS/JS served by FastAPI (no npm, no Node build, no Docker).
- Use the repo's `.venv` (`.venv/Scripts/python` on this Windows machine).
- No git commits or pushes (the owner approves commits). No secrets in code, logs or docs.
- Never open the Gemini key file directly; only `foundation.gateway` reads it at call time.
- Never contact stevieawards.com, the-stevie-awards.com or any live Stevie system.
