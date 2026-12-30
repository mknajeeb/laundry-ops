# T03 Supervisor acceptance review handover

**Date:** 2026-12-30 17:30 ET  
**Timezone:** America/New_York  
**Phase 1 acceptance:** Open. Management has not accepted Phase 1.  
**Production baseline before this increment:** `1cde2c53`

This handover records the December 30 management review findings and the first coordinated correction increment. It does not declare acceptance.

## December 30 production reconciliation

Same tenant VeeWash org 3, business date 2026-12-30, America/New_York.

| Surface | Count | Meaning |
|---|---|---|
| Scan Chronology, WF and HD selected | 195 folder records | Scan-cycle folder rows that touch the ET day |
| Scan Chronology complete | 180 | Folder start and later Clean scan |
| Scan Chronology incomplete | 15 | Start with no Clean end |
| Supervisor completed | 183 | WF productivity-credit bags on the day snapshot |
| Supervisor approved / pending / outside / unaccounted | 122 / 57 / 4 / 0 | Classification of those 183 completed bags |
| Incomplete WF day-snapshot bags | 115 | Pending, not completed, now listed separately |

All 183 Supervisor completed bags appear in Scan Chronology. Supervisor has no completed bag that Chronology lacks.

### Records in Chronology but not in Supervisor completed

| Bag | Chronology | Day snapshot | Why Supervisor omitted it |
|---|---|---|---|
| 0HWVMQ9PZY | complete, HD | HD review_required | Supervisor is WF-only |
| 3EPJU0ANJQ | complete, HD | HD review_required | Supervisor is WF-only |
| 332IOQAA3V | complete | HD review_required | HD, not WF credit |
| 7ZE59BS256 | complete | HD review_required | HD, not WF credit |
| 1U1CC1G2LF | complete, WF | No 2026-12-30 day-bag row | Chronology saw a later cycle; last credit day is 2026-11-25 |
| 3QIU4IXU16 | complete, WF | No 2026-12-30 day-bag row | Last credit day is 2026-09-26 |
| 8S9QP5W4TE | complete, WF | No 2026-12-30 day-bag row | Last credit day is 2026-11-18 |
| D8BR5YQI76 | incomplete, HD | No day-bag row | Incomplete HD |
| AK5MLCCFS4 | incomplete, HD | No day-bag row | Incomplete HD |
| DEK1Z2UZ5C | incomplete, HD | No day-bag row | Incomplete HD |
| 9L1CLD47NY | incomplete, WF | WF pending | Incomplete, correctly not completed |
| 40DO7D7XBT | incomplete, WF | WF pending | Incomplete, correctly not completed |

### Supervisor completed bags that Chronology marks incomplete

These 10 WF bags have productivity credit and a completion time, but Chronology did not find a Clean end after the folder start:

- Samia Fawad: 1AL37UZ4DD, 5ROQ9PQBL6, 6KPLTRMXPM, ALX5KEYGM6, C9PSI1DS8I, CUHXH4YMWB, DFVEBUIT93, DMIPIWGHZ8, F26C9MNTLO
- Ingris Ramirez: F36YQX7IBF

Completion validity and scan-duration reliability are separate. These bags stay in Supervisor completed production.

### Recorded sessions

Scan Chronology recorded sessions come from manager-entered `scan_chronology_local_sessions`. On 2026-12-30 that table has 4 sorting sessions and 13.97 hours, and **0 folder sessions**. Supervisor role sessions come from payroll `shift_job_segments`. The same day has 36 RINSE_WF Folder segments. Zero Chronology folder sessions is expected until local folder sessions are entered. The two stores are not the same records.

## Exception counts on 2026-12-30

| Count | Value | Level |
|---|---|---|
| Supervisor completed classification | 183 | Bag |
| Outside-session bags | 4 | Bag |
| Missing folding session | 1 | Employee: Jasanpreet Singh |
| Pending sessions | 13 | Session |
| Rinse reporting outstanding | 18 | 13 pending sessions + 4 outside-session bags + 1 missing session |
| Unmapped scan names | 2 | Scan name: Malcolm Barbee, Shaquille Thompson |
| Unmapped completed bags | 0 | Bag |
| Incomplete WF snapshot bags | 115 | Bag, not completed |

The previous Exceptions KPI added missing-session employees twice through `review_required`, then added 1 if any outside-session or excluded bag existed. That blended total is no longer used.

Unmapped scan names are scan-level. Completed bags can still be attributed from the folding employee name, so the bag-level unmapped count can be zero while two scan names remain unmatched. Neither name is in `rinse_folding_user_map`. No matching `users.display_name` was found. Mapping was not written.

Malcolm Barbee: 564 scans, 200 bags. Purposes are mostly sent-to-vendor, received-from-vendor, and quality-control-completed.  
Shaquille Thompson: 14 scans, 7 bags. Purposes are quality-control-completed and received-from-vendor.

## Productivity notes, formulas unchanged

Approved productivity remains approved eligible pounds divided by approved eligible folding hours. Team productivity remains total approved pounds divided by total approved hours.

| Employee | Completed | Approved | Pending | Eligible hours | Approved rate | Note |
|---|---|---|---|---|---|---|
| Florentina Llanto | 16 bags, 328.3 lb | 16 bags, 328.3 lb | 0 | 8h 42m | 37.7 lb/hr | All completed work is approved. Rate uses approved hours, not attendance 9.48 h. |
| Maria Perez | 12 bags, 326.5 lb | 0 | 12 bags, 326.5 lb | 0 approved | blank | Two folding sessions are pending, so approved speed stays blank. Pending pounds and hours are listed separately. |
| Alma Lara Lopez | 12 bags, 246.9 lb | 0 | 12 bags | 0 approved | blank | Attendance now shows 8.56 h. Approved hours stay 0 while sessions are pending. |
| Aselisa | 20 bags, 410.5 lb | 14 bags, 280.1 lb | 6 bags, 130.4 lb | 4h 27m | 62.8 lb/hr | 62.8 uses approved 280.1 lb, not completed 410.5 lb. |
| Yessenia | 6 bags, 141.9 lb | 6 bags, 141.9 lb | 0 | 3h 0m | 47.3 lb/hr | Scan reference: 4 valid bags, 3 excluded, aggregate 75.79 lb/hr, Average Bag Speed 76.78 lb/hr. |

The old first-to-last completion rate is no longer shown as reference productivity.

Yessenia scan flags stay on the bag. A short or missing duration does not remove a completed bag from production totals.

Francis Arita has one outside-session bag. His second folding session ended at 14:16:19 ET, matching clock-out. A later completion can be attributed only by an audited session correction. Payroll hours are not extended automatically.

Jasanpreet Singh has completed production, an Operator session, and a Drop-off session, and no Folder session. The drawer already has Assign role and Add session on the payroll records.

## This increment

- Compact employee table with column headings, numeric alignment, and Open shift on the row
- Human-readable durations on Supervisor hours
- Clickable missing-session, outside-session, unmapped-name, and incomplete-production counts
- Incomplete WF bags listed and kept out of completed totals
- Unmapped scan names listed, with a link to `/performance/user-mapping`
- Reconciliation text no longer says fully accounted for Scan Chronology coverage
- Folding activity summary with first/last start and completion, Average Bag Speed (Reference), and aggregate scan-based speed
- Scan flags shown as small labels with explanations
- Rinse reporting collapsed by default, with clickable outstanding counts

Approved productivity formulas and thresholds were not changed.

## Remaining limitations

- Overview and Performance load time was not remeasured in this increment. The under-two-second target is still open.
- Quality, Training, and Tasks still use the previous layout.
- Mapping confirmation still happens on the existing mapping page. Supervisor does not yet write mappings.
- Outside-boundary include, session split from an exception, and group-task deduplication still need the remaining drawer work.
- Break and cleaning deduction for Florentina and Maria Perez still needs a signed-in timeline review.
- Authenticated production UI review is still required. Phase 1 stays open.
- Washpro Supervisor and external Rinse publishing stay disabled.
- Scraper development stays frozen.
