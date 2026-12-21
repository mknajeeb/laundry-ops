# W7 known business-logic issues (evidence only, NOT fixed by the performance release)

Status: documented, not corrected. Nothing in the performance-only release changes either behaviour. Both reproduce identically on the deployed production code (`48d236b3`) and on the optimized candidate (the equivalence harness compares them and finds no difference).

All figures were read from production on 2026-12-20 with read-only statements, VeeWash (organization 3). The files under `docs/w7_evidence/` hold bag ids and order-instance ids only. They hold no employee or customer names.

The earlier "29 bags / 1,521.4 lb" comparison is withdrawn as unverified. The 65-bag reconciliation was built against the withdrawn replacement engine. Of that set, only facts about production data are kept below. None of the engine's totals is used.

## Issue 1. A4: completed order instances with no day-snapshot row

Evidence: `docs/w7_evidence/a4_omissions_verified.csv` (27 rows).

| Fact (re-verified read-only now) | Result |
|---|---|
| WF order instance has `completed_at` on the ET day | 27 of 27 |
| `rinse_shift_monitor_day_bags` rows for that bag on that day | **0** of 27 |
| Same bag has scan events on that ET day | 27 of 27 |
| Any day-snapshot row for the bag on the day before or after | 0 of 27 |
| Day header status for the 16 affected days | all `OPEN`, `reopen_count` 0 (never closed) |
| Completion source | 19 post garments-reviewed weight entry, 4 clean rack scanned, 4 strong completion evidence |
| Lifecycle PRE scan weight | 309.3 lb in total (two bags have no PRE scan on record) |
| Later order instance for the bag | 22 of 27 (17 also have a later pickup, 5 do not) |
| No later order instance and no later pickup | 5 of 27 |

Affected days: 2026-11-02 to 2026-11-25, 16 distinct days, 1 to 4 bags per day, out of 228 to 290 persisted rows per day.

Effect: the Supervisor Performance day (which loads `rinse_shift_monitor_day_bags` rows of that ET day) never sees these completions, so their bags and pounds are not credited to anyone.

Suspected causes, in order of how well the evidence supports them:

1. The day's workload admission did not admit the bag, so `persist_day_snapshot` never wrote a row. The bag had scan activity that day and the day was open, so a closed-day rebuild lock does not explain it.
2. A Stage-B bag-scoped projection hold (`projection_deferred_bag_ids`) that was never released. Not checked, because it needs write-path logs.
3. Bag reuse. It explains at most 22 of 27, since 5 have no later order instance. Commit `9e843033` says a physical bag id is not terminal after a completed cycle, so reuse alone should not remove a same-day completion.

Not proven. The owner of the day-snapshot projection should decide whether this is a projection defect and fix it in the projection, with its own reconciliation. Supervisor Performance is correct to report what the snapshot holds.

## Issue 2. November 18: production credits no PRE weight to most completed bags

Evidence: `docs/w7_evidence/missing_production_pre_nov12_nov18.csv`.

| Day | Attributed completed bags | `missing_production_credit_weight` |
|---|---:|---:|
| 2026-11-12 | 173 | 3 |
| **2026-11-18** | **133** | **85** |
| every other day 2026-11-13 to 2026-11-22 | 149 to 177 | 0 |

A figure of 89 appeared in an earlier note. It was counted at a different stage and was not re-derived. The 85 above is the number the deployed production code produces now.

Mechanism (verified for all 85): the current-cycle anchor, "latest valid Sent-to-Vendor on or before the end of the selected ET day", lands on 2026-11-18 between 14:50 and 15:59 for every one of the 85 bags. The bags were completed earlier that day, and their PRE weight scan (for example about 11:18) therefore sits before the anchor. The resolver ignores weight events at or before the anchor, so it returns no PRE and production reports the bag as missing credit weight. The distribution of anchor minutes is: 14:5x 10 bags, 15:0x 7, 15:1x 8, 15:2x 19, 15:3x 21, 15:4x 11, 15:5x 9.

So a wave of same-day Sent-to-Vendor scans in the afternoon of Nov 18 moved the anchor past the morning's completed cycle. That is the existing rule working as written. Whether a same-day later Sent-to-Vendor should be allowed to move the PRE anchor for a bag that was credited as completed earlier the same day is a business decision. This performance release does not make it.

Decisions needed from W1 or the lifecycle owner (separate from W7):

1. Is the 27-bag A4 omission a projection defect, and who fixes it?
2. Is the 85-bag Nov 18 PRE gap to be corrected, and by changing which rule?
