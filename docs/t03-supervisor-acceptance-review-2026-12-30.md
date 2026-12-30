# T03 Supervisor acceptance review handover

**Date:** 2026-12-30 17:30 ET  
**Timezone:** America/New_York  
**Phase 1 acceptance:** Open. Management has not accepted Phase 1.  
**Production baseline before this review:** `1cde2c53`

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
| Incomplete WF day-snapshot bags | 115 at first query; 113 later the same afternoon | Pending, not completed, now listed separately. The live day can change as bags complete. |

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
| Yessenia | 6 bags, 141.9 lb | 6 bags, 141.9 lb | 0 | 3h 0m | 47.3 lb/hr | Scan reference after the WF-only correction: 4 valid bags, 2 excluded. 5H2VY6UGP1 is 30 lb with a 2-minute start-to-completion interval and is flagged implausible. 80E8SBW0KY is 26 lb with a 2-minute interval and is also flagged. Both bags stay in completed production. |

The old first-to-last completion rate is no longer shown as reference productivity.

Yessenia scan flags stay on the bag. A short or missing duration does not remove a completed bag from production totals.

Francis has one outside-session bag, 1Z8ZA1URDJ, completed at 14:17 ET. His second folding session and clock-out both ended at 14:16:19 ET. A later completion can be attributed only by an audited session correction. Payroll hours are not extended automatically.

Florentina’s approved hours equal her three recorded folding sessions: 3.7658 + 1.6869 + 3.2547 = 8.7074 hours. Her break 10:35:40–11:05:46 and lint-cleaning task 08:38:21–08:54:24 sit between folding sessions, so they are not deducted from folding hours. Attendance is 9.48 hours. The 37.7 lb/hr rate is 328.3 approved pounds divided by 8.7074 approved folding hours.

Maria Perez has two folding sessions, 05:13:07–08:10:11 and 08:40:35–14:33:46, and a break between them. Those sessions have no approval rows, so approved hours stay 0 and approved speed stays blank while 326.5 lb remain pending.

Alma Lara Lopez has attendance 04:57:48–13:31:35 and two folding sessions. Approved hours stay 0 while those sessions are pending. The earlier zero-hour display was the pending approval state, not missing attendance.

Aselisa’s 62.8 lb/hr uses approved 280.1 lb and 4.458 approved hours. Completed production is 410.5 lb, including 130.4 lb still pending.

Amna’s three displayed tasks were one group task plus two child checkoffs: activity 475 washer-and-floor cleaning 10:17:44–10:27:08, and group items 477 and 478 with identical start and end timestamps. The timeline now keeps the group task and leaves the child checkoffs out.

Jasanpreet Singh has completed production, an Operator session, and a Drop-off session, and no Folder session. The drawer already has Assign role and Add session on the payroll records.

## Deployed corrections

First increment `a8e7a008`:

- Compact employee table with column headings, numeric alignment, and Open shift on the row
- Human-readable durations on Supervisor hours
- Clickable missing-session, outside-session, unmapped-name, and incomplete-production counts
- Incomplete WF bags listed and kept out of completed totals
- Reconciliation text no longer treats completed-bag classification as Scan Chronology coverage
- Folding activity summary with first/last start and completion, Average Bag Speed (Reference), and aggregate scan-based speed
- Scan flags shown as small labels with explanations
- Rinse reporting collapsed by default, with clickable outstanding counts

Second increment:

- Scan-reference bags limited to completed Wash & Fold credit bags
- Per-bag reference lb/hr and min/lb on the employee timeline
- Group-task child checkoffs no longer repeat beside the shared task
- Supervisor mapping controls reuse the existing mapping API and existing employee records
- Exception bags can open the employee shift
- Overview incomplete count without loading the full incomplete bag list
- Drawer shows recorded folding hours, deductions, and eligible folding hours

Approved productivity formulas and thresholds were not changed.

## Remaining limitations

- Overview and Performance still rebuild the Folder day. Load time was not remeasured against the under-two-second target.
- Quality, Training, and Tasks already use compact tables; they were not restyled beyond that.
- Outside-session inclusion still uses the existing session editor. Extending a shift asks before changing payable hours.
- Mapping writes were not executed in this review. Malcolm Barbee and Shaquille Thompson remain unmapped until an authorized person chooses an existing employee.
- Authenticated production UI review is still required. Phase 1 stays open.
- Washpro Supervisor and external Rinse publishing stay disabled.
- Scraper development stays frozen.
