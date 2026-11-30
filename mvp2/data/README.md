# MVP 2 mapping data (pilot only)

MVP 2's own mega-form mapping, used by `mvp2/fieldmap.py`. Not part of the shared foundation.

| File | What it holds |
|---|---|
| `megaform_map.json` | Every field of the three pilot forms (288, 273, 275) with the mega question id(s) it maps to. `B1`-`B3` are the video/written radio and video-only fields (answered by the adapter or ignored); `instruction` rows are info text. |
| `megaform_needs.json` | `need`: mega questions a form needs before it can be filled; `opt`: optional ones. |

Source: `C:\Users\avina\claude-wt\stevie-live-catalog\megaform_map.json` and `megaform_needs.json`
(the Stevie Mega Nomination Form analysis of the 106 live forms), copied read-only on 2026-11-26.
Only the pilot forms were kept: 288 "1 - Organization Form", 273 "3 - Essay Form", 275 "5 - Product Or Service".

Pilot field map (written path), checked against `foundation/snapshot/forms/*.json`:

- 288 Organization: `fddcc3f4d151a` C1 history (1,250); `fbbdf6e72d032` D1 achievements since Jan 1, 2025 (1,500);
  `fe56a65c875fe` E1 why unique or significant (1,500); `f1af6c6588855` J2 optional attachments note (1,500).
- 273 Essay: `fc9e8364a069b` essay (4,900) composed mainly from D1, enriched with C1/E1 facts when given;
  `fb7a5515c86e5` D2 up to 10 bullet accomplishments (1,150); `f3806097d2ee0` J2 optional (1,500).
- 275 Product/Service: `f9e019e3b8a80` F1 release/update date (short text); `fd91c87ed7c30` G1 features (2,000);
  `fbe23beb537f4` G3 + G4 market performance and reception, one field (2,500); `f515bc4eb4fa6` J2 optional (1,500).

J1 (supporting files and links) has no text field: it goes through `foundation.stevie` attachments and URLs.
The video/written radios are answered by the foundation adapter; the user is never asked about video.
