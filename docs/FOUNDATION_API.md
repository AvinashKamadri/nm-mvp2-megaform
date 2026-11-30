# Shared foundation API (v1.0) — identical in both repos

Import as `from foundation import config, logs, gateway, forms, catalog, eligibility, stevie`.
The foundation provides Stevie data and plumbing only. MVP code must not edit `foundation/`.
`foundation/READY` exists once every module below is implemented and tested.

## config (exists)
`MVP`, `GEMINI_MODEL` ("gemini-4-argon"), `GEMINI_THINKING_LEVEL`, `L1_BASE_URL` ("http://localhost:18000"),
`LOG_DIR`, `SNAPSHOT_DIR`, `RUN_SPEND_CAP_USD`. Values come from the repo's `.env`.

## logs (exists)
- `log(kind, run_id=None, step=None, **fields)` — kinds: "llm_calls" (gateway), "stevie_calls" (adapter),
  "events" (MVP's own milestones, e.g. `log("events", run_id, "first_unlock", categories=184)`).
- `read(kind, run_id=None)`, `run_cost(run_id)`, `export_run(run_id, dest_path)`.

## gateway (exists; additions marked NEW)
- `Gateway(run_id).generate(step=..., messages=[...], system=None, schema=None, tools=None,
  max_output_tokens=None, temperature=None) -> Result`
  - messages: `{"role":"user","text"}`, `{"role":"model","text"}`,
    `{"role":"model_raw","content": previous_result.model_content}` (always pass back model turns that
    contained function calls this way: it keeps Gemini's thought signatures),
    `{"role":"function_response","name": tool_name, "response": {...}}`.
  - schema: a JSON-schema-like dict (type/properties/required/items/enum); reply parsed into `Result.data`.
  - tools: `[{"name","description","parameters": schema}]`; calls come back in `Result.function_calls`
    as `[{"name","args"}]`.
  - `Result`: text, data, function_calls, model_content, finish_reason, tokens_in, tokens_out,
    tokens_thinking, cost_usd, latency_ms. Every call is logged; a per-run spend cap raises `SpendCapReached`.
- NEW `Gateway(run_id).embed(texts: list[str], step=...) -> list[list[float]]` (gemini-embedding-001).
- NEW fake mode for tests: `gateway.set_fake(fn)` where `fn(step, messages, system, schema, tools) -> dict`
  with keys `text`, `data`, `function_calls` (any may be omitted); `gateway.set_fake(None)` turns it off.
  Env `NM_FAKE_MODEL=1` without a function returns a fixed placeholder reply. Fake calls are logged with
  `fake=True` and zero cost.
- `ping()` live check. NOTE: the current key returns 401 until the owner fixes it; build and test with fakes.

## forms (NEW)
- `load_form(form_id: int) -> Form` from `snapshot/forms/<id>.json` (pilot ids 288, 273, 275).
- `Form`: `id`, `name`, `version` (snapshot `updated_at`), `fields: list[Field]`,
  `written_choice: (radio_uid, option_value)`, `answer_fields() -> list[Field]` (fields shown on the written
  path, excluding the radio, video-only fields and info text), `field(uid) -> Field`.
- `Field`: `uid`, `sequence`, `type` (textarea|text|file|radio|info), `label` (clean text), `limit`
  (characters, from the label's "(up to N characters)", else `max_chars`), `max_chars` (backend limit),
  `required` (effective on the written path), `optional` (label starts "Optional"), `group_uid`.
- `drift(form_id, live_form_json) -> list[str]` — differences between the snapshot and a live L1 form.

## catalog (NEW)
- `categories(form: str|None=None) -> list[Category]` (form = "organization" | "essay" | "product_service").
- `get(code) -> Category`; `Category`: code, name, group, form_id, form, description, description_fallback,
  group_intro, fee_tier, tags (nominee_types, industry, size_band, sector, requires).
- `fee(code, on=None) -> {"amount": int, "currency": "USD", "period": str, "late_fee_included": bool}`.
- `program() -> dict` (eligibility period, deadlines, rules, sources); `industries() -> list[str]`;
  `sectors() -> list[str]`; `snapshot_meta() -> dict` (date, assumptions to confirm).

## eligibility (NEW) — the identical hard filters
- `Nominee` (dataclass): nominee_type ("organization"|"individual"|"team"|"product"), operates_in_usa
  (bool|None), industry (str|None, one of `catalog.industries()`), employees (int|None), sector (str|None),
  gender (str|None), age (int|None), minority_owned / veteran_owned / student_run (bool|None), today (date|None).
- `check(nominee, code) -> Verdict(eligible: bool, reasons: list[str], needs_check: list[str])`.
  Rules: program open (today <= final deadline); USA operations (False -> not eligible, None -> needs check);
  nominee type in the category's tags; industry and size subcategory match; sector match; attribute
  requirements (gender, age, ownership); startup age -> needs check. Unknown values never pass silently:
  they go to `needs_check`.
- `filter_codes(nominee, codes=None) -> list[tuple[str, Verdict]]` (all pilot categories when codes is None).

## stevie (NEW) — L1 only; refuses any live Stevie address
- `L1Client(base=config.L1_BASE_URL, run_id=None)`
  - `reachable() -> bool`
  - `register_test_entrant(first="Test", last="Entrant", org="Test Org") -> (email, password)` (L1 only;
    password generated in memory, never printed)
  - `sign_in(email, password)`; `current_user() -> dict`
  - `find_category(abbr, code) -> dict` (L1 category: id, nomination_form, edition)
  - `get_form(form_id) -> dict` (live L1 form JSON)
  - `create_nomination(category_id) -> int`
  - `save_full_draft(nomination_id, entry: EntryDetails, form_id: int, answers: dict[uid, str],
    is_non_english=False) -> dict` — one full PATCH: written-path radio answered automatically, every
    answer field included, entry details + shipping address + language flag.
  - `add_url(nomination_id, url, name)`; `add_attachment(nomination_id, filename, content: bytes, name)`
  - `get_nomination(nomination_id) -> dict`
  - `verify_draft(nomination_id, category_id, answers, entry, urls=(), attachments=()) -> VerifyResult(ok,
    checks: dict[str,bool], diffs: list[str])` — checks: exists_in_category, status_saved, answers_equal,
    entry_details_present, attachments_present.
  - `delete_draft(nomination_id)` when the backend allows it (cleanup between runs).
- `EntryDetails` (dataclass): name, organization_name, organization_city, organization_state,
  organization_country, employees (mapped to Stevie's organization_size value), organization_industry,
  organization_description, email, org_website_url=None, shipping: ShippingAddress.
- `ShippingAddress` (dataclass): first_name, last_name, email, organization_name, phone, address1, city, state,
  zipcode, country.
Every call is logged to "stevie_calls" (method, path, status, latency; never bodies with passwords).

## testdata
`foundation/testdata/profiles.json`: the three fictional ground-truth profiles (company, individual_team,
product) with facts, traps, missing items, draft relevance lists and a hard-filter variant each.

## Changes (foundation 1.0.0, 2026-11-26; all backward compatible)
Snapshot and catalog
- Industries fixed: B01-B46 take the text before " - Small|Medium|Large", A01-A36/D01-D35 the text after the
  first " - " (minus " - Up to 100 Employees"/" - 100 or More Employees"). `industries()` = 46 canonical names.
  Aliases: A17 "Education & Training" = "Education & EdTech"; D29 "Non-Profit Organizations" = "Non-Profit or
  Government Organizations" (`catalog.canonical_industry(name)` maps any case or alias).
- Company of the Year bands (B01-B46) now follow the ABA website: Small <= 50 employees and revenue <= $10M,
  Medium-size <= 250 and <= $50M, Large > 250 and > $50M (was assumed 1-100 / 101-2,500 / 2,501+). Tags gain
  `revenue_band_usd` (B01-B46 only).
- `description_fallback` is set for the 222 categories whose description is empty or only a marker (sibling ->
  family heading such as "Company of the Year ..." -> first paragraph of the group intro); otherwise "".
  Descriptions are plain text. Category gains `site_group`, `live_category_id`; tags read as dict or attributes.
- Tag fixes: sector tags only outside the industry families (A14/D14 lost a wrong consumer_services tag); B51/B56
  gained sector tags; B48/B51/B54 accept organization, team or individual; U16 organization only; startup text
  from the website (B56/B58: began operations since January 1, 2024).
- `fee()` also returns "tier". Added `codes()`, `final_deadline()`, `industry_aliases()`, `tech_segments()`,
  `group_intro(site_group)`.
forms
- `Field` gains `options`, `instruction`, `path` (choice|written|video|always|hidden); `limit` is None for
  radio/info/file fields; "up to N characters" without parentheses counts (273 essay = 4,900). `Form` gains
  `video_choice`, `field_groups`. Added `PILOT_FORM_IDS`, `raw_form()`, `form_from_json()`, `label_limit()`.
eligibility
- `Nominee` gains optional `tech_segment` (hardware|services|software|other) and `revenue_usd`.
  `Verdict.status` = "eligible" | "needs_check" | "not_eligible"; `eligible` is True only when nothing failed
  and nothing needs a check. A Company of the Year revenue outside the band (or unknown) is a needs-check item,
  never a hard fail. Product nominees skip industry/size/sector/attribute rules (USA operations still apply).
stevie
- `L1Client(base=None, run_id=None, transport=None, timeout=60)`; errors `L1Error` (.status, .detail) and
  `ForbiddenTarget`. `register_test_entrant` also signs in and runs only against localhost (env
  NM_L1_REGISTER_HOSTS adds hosts). `find_category` also returns code, name, nomination_form_name,
  category_group, program; its `id` is the L1 category id (use it for `verify_draft`).
- `save_full_draft` accepts the pilot form id (288/273/275) or the L1 form id (L1 renumbers forms; the uids are
  the same), sends unanswered answer fields as "", refuses answers over Stevie's max_chars, warns over the label
  limit, and returns L1's nomination JSON plus `_nm` = {warnings, shipping_saved, l1_form_id, category_id,
  form_id}. If L1 refuses the shipping address (HTTP 409/500 on a draft that has none) it saves everything else
  with shipping_saved False, and `verify_draft` reports "shipping address is missing".
- `EntryDetails.employees`: int -> organization_size bucket (1-10, 11-49, 50-99, 100-249, 250-499, 500-999,
  1000-4999, 5000+; to confirm), str -> sent as is. `shipping` defaults to None but `save_full_draft` requires it.
  Added `build_draft_payload()` (no network) and `organization_size_value()`. `verify_draft` urls: strings or
  {url, name}; attachments: names or {name}. `delete_draft` returns True when L1 deleted the draft.
gateway
- `embed()`, `set_fake()`, NM_FAKE_MODEL=1 as specified, plus `fake_active()`. Fake mode also covers embed
  (deterministic unit vectors, length GEMINI_EMBED_DIM, default 3072) and repeats the JSON retry like a real
  call. config: GEMINI_EMBED_MODEL, GEMINI_EMBED_ENDPOINTS, GEMINI_EMBED_DIM, embedding price $0.15 per 1M input
  tokens (AI Studio does not report embedding tokens; they are estimated as characters/4 and flagged).
db and logs (org-wide decision: MySQL for all stored data)
- New `foundation.db`: `engine(test=False)` (DATABASE_URL, or TEST_DATABASE_URL; PyMySQL, utf8mb4,
  pool_pre_ping, pool_recycle 280 s, pool 3 + 2 overflow, session sql_mode with STRICT_ALL_TABLES, TLS with env
  DB_SSL_CA), `available(test=False)`, `configured()`, `make_engine(url)`, `ensure_log_tables(engine)` (CREATE
  TABLE IF NOT EXISTS nm_llm_calls, nm_stevie_calls, nm_events; InnoDB; utf8mb4; JSON `extra` column).
- `logs.log()` also inserts llm_calls / stevie_calls / events rows into MySQL when DATABASE_URL is set (env
  NM_LOG_DB=0 turns that off). The JSONL copy stays; when MySQL fails the JSONL line carries `db_error` and
  MySQL is retried after NM_LOG_DB_RETRY_S (60) seconds; the caller never sees the failure. `read()`,
  `run_cost()` and `export_run()` prefer MySQL (plus the local rows it missed). `logs.use_engine(engine)`
  redirects log rows (tests). MVP tests that log should set NM_LOG_DB=0 or use their test engine.
tools and tests
- `python -m foundation.tools.check_foundation_sync [--check | --compare <other repo root>]` writes/checks
  `FOUNDATION_MANIFEST.json` at each repo root. `python -m foundation.tools.l1_smoke` runs the live L1 smoke
  (register, create M59 draft, full save, one URL, verify_draft, delete) when the tunnel is up.
  Foundation tests: `tests/foundation/test_foundation_*.py`
  (MySQL tests use TEST_DATABASE_URL and skip when MySQL is unreachable).

## Changes (foundation 1.0.1, 2026-11-26; lead decisions; backward compatible; supersedes the shipping wording above)
- stevie, shipping: Stevie drafts carry no shipping address. The entrant PATCH (NomineeByAdminSerializer.update)
  would create a ShippingAddress without its required creator and never link it, and it marks a draft "saved"
  from the 8 entry fields alone. `save_full_draft` therefore never sends `shipping_address`;
  `EntryDetails.shipping` stays optional and is ignored (an `_nm` warning says so when it is given;
  `_nm.shipping_saved` is always False). `form_response.is_non_english` is still sent (False by default).
- stevie, verify: `verify_draft` checks exists_in_category, status_saved, answers_equal, entry_details_present
  and attachments_present. entry_details_present = the 8 fields (name, organization_name, organization_city,
  organization_country, organization_size, organization_description, organization_industry, email), each present
  and equal to the approved entry. New `VerifyResult.notes` lists non-blocking differences (state, website,
  language flag); `ok` ignores them. docs/EXPERIMENT_RULES.md finish-line step 5 says the same.
- eligibility, industry: each industry family has its own list (B01-B46 Company of the Year: 46 industries,
  A01-A36 Achievement in Management: 36, D01-D35 Best Entrepreneur: 35). An industry the family offers but that
  differs from the category's -> not_eligible; an industry the family does not offer (or an unknown one) ->
  needs_check ("the closest industry they offer must be chosen"). Company of the Year bands unchanged (employees
  decide; revenue unknown or outside the band -> needs_check).
- catalog: `industry_families()`, `industry_family(code)`, `family_industries(family)`; meta.json gains
  `industry_families` and `decisions` (the shipping assumption is now a decision). Categories, intros, fees and
  forms are byte-identical to 1.0.0.
- testdata/profiles.json (still drafts for expert approval): company must B34c (Large; B34a and B34b are
  must_not, B44b dropped); individual_team industry "Health Providers" (D20 stays must as a needs-check; J07/J09
  are for the Patient Support team, recorded as `team.nominee_type` "team" and `team.for_codes`); product Q20/Q15
  moved to a new `relevance.company_angle` list (only with the company as a nominee), B58c is must_not
  (operations began in 2022; the rule needs operations since January 1, 2024).

## Changes (foundation 1.0.2, 2026-11-26; backward compatible)
- gateway: consecutive `function_response` messages are merged into ONE user content (parts in call order), as
  Gemini requires for parallel function calls; an optional `id` on a function_response message is passed through
  as `functionResponse.id`. Reported by the MVP 1 build. Test: `test_parallel_function_responses_merge_into_one_user_turn`.

## Changes (foundation 1.0.3, 2026-11-27; backward compatible)

- `config.GEMINI_PRICES` gains `gemini-3.8-flash`: $0.75 in / $3.75 out per 1M tokens (thinking billed as output) until
  2026-12-31, then $1.50 / $7.50 from 2027-01-01 (Google AI Studio pricing page, read 2026-11-27). Without this row the
  gateway logged cost 0 and the per-run spend cap could never trigger for this model.
- Lead decision 2026-11-27: the experiment model is `gemini-3.8-flash` (set by `GEMINI_MODEL` in each repo's `.env`,
  identical in both). The code default stays `gemini-4-argon`.

## Changes (foundation 1.0.4, 2026-11-27; backward compatible)

- The gateway reads `usageMetadata.cachedContentTokenCount` (Gemini's implicit context caching, automatic on current
  models). Cached tokens stay inside `tokens_in` but bill at the cache rate from the new `config.GEMINI_CACHE_PRICES`
  (gemini-3.8-flash $0.075 per 1M until 2026-12-31; gemini-4-argon $0.10, $0.20 from 2026-12-01). New
  `Result.tokens_cached` and log field `tokens_cached` (stored in the log row's extra JSON). Until 1.0.3 cached tokens
  were priced as full input, so logged costs overstated the real bill for repeated prompt prefixes.
