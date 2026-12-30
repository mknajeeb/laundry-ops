# T03 Supervisor acceptance review handover

**Date:** 2026-12-30 18:20 ET  
**Timezone:** America/New_York  
**Phase 1 acceptance:** Open. Management has not accepted Phase 1.  
**Engineering baseline requested:** `1cde2c53`  
**Production before this deploy:** `e97c461d`

This handover records the December 30 management review findings and the first coordinated correction increment. It does not declare acceptance.

## December 30 production reconciliation

Same tenant VeeWash org 3, business date 2026-12-30, America/New_York. Rechecked at 18:15 ET.

The earlier management figures and the current figures are different populations.

| Surface | Earlier review | Current 18:15 ET | Meaning |
|---|---|---|---|
| Scan Chronology, WF and HD selected | 195 folder records | 196 folder records | Scan-cycle folder rows that touch the ET day |
| Scan Chronology complete | 180 | 182 | Folder start and later Clean scan |
| Scan Chronology incomplete | 15 | 14 | Start with no Clean end |
| Supervisor WF day snapshot | not the same 195 | 298 bags | All WF bags on the day snapshot |
| Supervisor completed | 183 | 185 | WF productivity-credit bags |
| Incomplete WF day-snapshot bags | 115 / 113 | 113 | Pending, not completed |

Scan Chronology counts folder cycles. The 298 figure counts every WF bag on the day snapshot, including bags that never received a folder start. Those two totals are not expected to match.

All 185 current Supervisor completed bags appear in Scan Chronology. Supervisor has no completed bag that Chronology lacks.

### Why 196 Chronology records are not the 298 WF bags

| Population | Count | Relationship |
|---|---|---|
| Chronology records also in the 185 completed WF bags | 185 | Same completed WF bags |
| Chronology records not in the 298 WF snapshot | 10 | 4 HD bags on today’s snapshot, 3 incomplete HD bags with no day-bag row, 3 historical WF recurrences |
| Incomplete WF snapshot bags with no Chronology folder cycle | 112 | Pending WF bags with no folder start on this day |
| Incomplete WF snapshot bags with an open Chronology cycle | 1 | `EC4FKC0Y52`, folder start 17:14, no Clean end |

The 10 Chronology-only bags are `0HWVMQ9PZY`, `3EPJU0ANJQ`, `332IOQAA3V`, `7ZE59BS256` (HD on today’s snapshot), `D8BR5YQI76`, `AK5MLCCFS4`, `DEK1Z2UZ5C` (incomplete HD, no day-bag row), and `1U1CC1G2LF`, `3QIU4IXU16`, `8S9QP5W4TE` (WF cycles today whose last productivity credit is an earlier date).

The live day moved after the first review. `9L1CLD47NY` and `40DO7D7XBT` were incomplete then and are completed now. Chronology rose from 195 to 196 when `EC4FKC0Y52` received a folder start.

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
| Florentina Llanto | 16 bags, 328.3 lb | 16 bags, 328.3 lb | 0 | 8h 42m | 37.7 lb/hr | Attendance 04:52:24–14:21:03 is 9.48 h. Folder sessions 04:52:24–08:38:21, 08:54:27–10:35:40, 11:05:46–14:21:03. Lint cleaning 08:38:21–08:54:24 and break 10:35:40–11:05:46 sit between folding sessions. Chronology has the same 16 bags, first start 04:59, last completion 14:09. Scan reference: 16 valid bags, Average Bag Speed 46.1, aggregate 42.73. Approved 37.7 uses 328.3 / 8.7074. |
| Maria Perez | 12 bags, 326.5 lb | 0 | 12 bags, 326.5 lb | 8.8375 pending folding hours | approved blank; pending calculated 36.9 lb/hr | Attendance 03:59:07–14:33:46 is 10.58 h. Operator 03:59:07–05:13:07 is not folding. Folder 05:13:07–08:10:11 and 08:40:35–14:33:46. Break 08:10:11–08:40:35 sits between folding sessions. No cleaning task. Chronology has the same 12 bags. Scan reference: 11 valid, 1 excluded, Average Bag Speed 36.84, aggregate 31.28. Pending calculated speed is 326.5 / 8.8375 = 36.9 lb/hr. Approved speed stays blank until those sessions are approved. |
| Alma Lara Lopez | 12 bags, 246.9 lb | 0 | 12 bags | 0 approved | blank | Rechecked 18:00 ET. Attendance 04:57:48–13:31:35. Approved hours stay 0 while sessions are pending. |
| Aselisa | 21 bags, 425.5 lb | 262.6 lb approved | remainder pending or in the open session | 4h 27m approved | 58.9 lb/hr | Earlier 62.8 lb/hr / 410.5 lb is stale. Current approved sessions are WF-5286 42.3/0.8822 and WF-5293 220.3/3.5758. Folder session 5310 from 14:29:25 is still open. Attendance is still open. |
| Yessenia | 6 bags, 141.9 lb | 6 bags, 141.9 lb | 0 | 3h 0m | 47.3 lb/hr | Approved sessions 34.8/0.6350 and 107.1/2.3653. Scan flags stay on the bag and do not remove completed production. |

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

Second increment `e97c461d`:

- Scan-reference bags limited to completed Wash & Fold credit bags
- Per-bag reference lb/hr and min/lb on the employee timeline
- Group-task child checkoffs no longer repeat beside the shared task
- Supervisor mapping controls reuse the existing mapping API and existing employee records
- Exception bags can open the employee shift
- Overview incomplete count without loading the full incomplete bag list
- Drawer shows recorded folding hours, deductions, and eligible folding hours

Approved productivity formulas and thresholds were not changed.

## Closed review items before this deploy

### Unmapped names

Neither Malcolm Barbee nor Shaquille Thompson is in `users` or `rinse_folding_user_map`. No mapping was written.

Malcolm Barbee is a recurring Rinse scan identity from at least 2026-09-01 through 2026-12-30 16:47. On December 30: 565 scans, 200 bags. Scan types were sent-to-vendor 199, received-from-vendor Last Scan 182, quality-control-completed 179, processed-by-vendor 3, delivery-prep-completed 1, move-bag Last Scan 1. Historical activity is mostly move-bag, delivery prep, vendor send/receive, and quality control. This is not a VeeWash payroll employee record. It may be a vendor, Rinse operator, or other external identity.

Shaquille Thompson is also absent from `users` and the folding map. December activity is vendor send/receive, quality control, delivery prep, and some bag moves. On December 30: 20 scans, 10 bags, quality-control-completed and received-from-vendor Last Scan between 15:43 and 16:56. Same conclusion: unmatched scan identity, not forced onto an employee.

Bag-level unmapped completed count can stay 0 because completed bags are attributed by the folding employee name.

### Task deduplication

Amna’s three December 30 records are one group task and two child checkoffs: activity 475 washer-and-floor cleaning 10:17:44–10:27:08, and group items 477 and 478 with identical start and end timestamps. Timeline loading skips `group_item` rows. The timed group task sits between Folder sessions 5291 ending 10:17:44 and 5292 starting 10:27:12, so it does not overlap folding and is not deducted from folding hours. Child checkoffs have no duration and are not deducted.

Florentina’s lint cleaning 08:38:21–08:54:24 likewise sits between Folder sessions.

### Reference productivity

Average Bag Speed is the arithmetic average of valid bag rates. Aggregate scan-based speed is valid pounds divided by valid elapsed hours. First and last verified starts and completions are shown separately. Valid, implausible, missing, overlapping, reversed, and duplicate timings use distinct colors and an information icon with the flag explanation.

### Role-session correction and Payroll

Missing-session and incorrect-role exceptions open the employee shift. Add session, edit, split, and gap assignment write through `/api/ta/payroll/time-records/.../segments`, the same records Payroll Time Records uses. Singh remains clocked in from 08:23:31 with Operator sessions and no Folder session. Management can add a folding session on that open attendance record. Scan times stay unchanged.

## Local increment after `e97c461d`

This increment keeps the `1cde2c53` database optimizations and does not repeat `a8e7a008` or `e97c461d`.

- Open attendance now shows display hours through the current Eastern time. Payable hours are unchanged.
- Open folding sessions are listed and marked on the employee row.
- Exception counts now open dedicated lists for outside attendance, missing start scans, missing completion scans, implausible durations, overlapping sessions, incorrect role sessions, and unresolved production. Counts stay labeled by bag, scan, session, or employee and are not added together.
- Outside-session and outside-attendance bags can be assigned to an existing eligible session through the existing attribution override. Scan times stay unchanged. Payroll hours are not extended.
- The duplicate unmapped-name panel is gone. Mapping stays on the unmapped exception view.
- The employee drawer reuses the already loaded team scan reference instead of a second employee scan-reference request.
- Supervisor Overview, Performance, Quality, Training, and Tasks use Payroll Paper, TableContainer, subtitle, and caption patterns.
- Pending calculated speed is shown before approval. Approved speed stays blank until sessions are approved.
- Scan-reference flags use colored indicators and information icons.
- Missing-session and incorrect-role exceptions open the shift editor directly.

Targeted regression: 97 backend tests and 18 frontend tests passed. The frontend production build succeeded.

## Remaining limitations

- Overview and Performance still rebuild the Folder day. Load time was not remeasured against the under-two-second target.
- Mapping writes were not executed. Malcolm Barbee and Shaquille Thompson remain unmapped until an authorized person chooses an existing employee.
- Aselisa and Umar still have open folding sessions. Singh still has an open attendance shift and no folding session.
- Authenticated production UI review is still required. Phase 1 stays open.
- Washpro Supervisor and external Rinse publishing stay disabled.
- Scraper development stays frozen on ACA image `01108992`.
