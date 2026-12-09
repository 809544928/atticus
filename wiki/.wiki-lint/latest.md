# Wiki Lint Report — full (post-fix)

- Target: `wiki/`
- Mode: `full`
- Pages reviewed: 2 (targeted re-lint of pages changed since previous run); CLI lint covers all 50 pages + 14 indexes.

## CLI lint

- Errors: 0
- Warnings: 0

## Agent lint summary

- Input candidates: 0
- Kept warnings: 0
- Filtered: 0

Both prior `inconsistent` findings are now resolved:

| Page | Previous problem | Fix |
| --- | --- | --- |
| `services/inspection/auto-adoption.md` | Claimed auto-adoption scan only includes `run_mode=scheduled` and excludes burst — code actually filters `["scheduled", "burst"]`. | 适用条件 updated to `run_mode ∈ {scheduled, burst}`; added `report_store.py#find_auto_adoption_candidates` to sources; cross-link to [[specs/burst-inspection]]. |
| `specs/inspection-trial-vs-prod-auto-adoption.md` | Asserted "run_mode 二分" as invariant — burst is a third value treated as same-class as scheduled for baseline / auto-adoption. Also asserted sample-insufficiency threshold "< 3" — code actually requires `< maxSampleCount` (default 10). | Reframed as "run_mode 三态、试跑边界二分" (manual vs not-manual); explicitly states burst joins scheduled in baseline + auto-adoption; sample-insufficiency now correctly states `< maxSampleCount, default 10`; added `specs/burst-inspection/sketch.md` to sources. |

## Cross-page consistency check

`specs/burst-inspection.md` and the updated `specs/inspection-trial-vs-prod-auto-adoption.md` now agree: both state that `run_mode="burst"` is same-class as `scheduled` for stats / baseline / auto-adoption (`["scheduled", "burst"]` filter applied uniformly). No contradiction; no duplicate (each page covers a distinct surface — burst lifecycle vs trial-vs-prod taxonomy).

## Notes

- Indexes affected by the page edits (`services/inspection`, `services`, `specs`, `.`) were re-generated; their summaries reflect the corrected boundary.
- See `latest.json` for the machine-readable form.
