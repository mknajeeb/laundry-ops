# T03 Supervisor acceptance review handover

**Date:** 2026-12-31 16:05 ET  
**Timezone:** America/New_York  
**Phase 1 acceptance:** Open. Management has not accepted Phase 1.  
**Engineering baseline requested:** `1cde2c53`  
**Production before this deploy:** `8059a535`

This handover records the December 30 and 31 management findings and the shared-logic corrections. It does not declare acceptance.

## December 31 findings and corrections

Same tenant VeeWash org 3. Facts below were rechecked against production data on 2026-12-31. No mapping, approval, session, or payroll write was made during verification.

### 1. Folding duration thresholds

Supervisor scan-reference flags use absolute start-to-completion duration. They do not use bag weight or minutes per pound.

Stored bounds are 10 minutes minimum and 240 minutes maximum in `system_settings.rinse_folding_exception_rules_json`. Org 3 currently has the productivity min/max rule switches off. Reference flags still apply the stored 10 and 240 minute defaults until management reviews them on `/performance/settings`.

An implausible bag tooltip now names the bound that was violated, the configured threshold, and the actual duration.

### 2. Reference productivity

December 31 team scan reference after the overlap correction:

| Metric | Value |
|---|---|
| Valid bags | 128 |
| Excluded bags | 43 |
| Flagged bags | 71 |
| Average Bag Speed | 49.54 lb/hr |
| Aggregate Scan Speed | 41.06 lb/hr |
| Average minutes per bag | 33.35 |
| Average minutes per pound | 1.4614 |

Average Bag Speed is the arithmetic average of individual valid bag speeds. Aggregate Scan Speed is valid pounds divided by valid scan hours. Average minutes per bag is valid minutes divided by valid bag count. Average minutes per pound is valid minutes divided by valid pounds.

Excluded bags contribute neither weight nor duration. These figures stay separate from approved productivity, internal adjustments, payroll, and Rinse reporting.

### 3. Overlap detection

The previous overlap check compared bags across employees, so every valid December 31 bag could be flagged. Overlap now compares distinct bag cycles for the same employee only. Adjacent intervals are not overlapping.

Evelin bags `7DV07LXGV0` 08:58–09:34, `5TJHQ3AY9Q` 09:36–10:05, and `CTEY68G8KS` 10:06–10:22 are no longer flagged.

Remaining genuine same-employee overlaps stay flagged. The tooltip names the conflicting bag IDs, intervals, and overlap duration.

Overlapping bags remain valid for scan reference. Each recorded bag duration is still summed. Elapsed minutes are the sum of bag durations, not a wall-clock union. That methodology is unchanged and is stated in the tooltip.

### 4. Missing completion

Maria Rivera bag `4MZZ7YATUT` has a verified folding start at 13:11. There is no Clean-rack folding completion scan. Production completed at 13:37 from the weight-entry / processed-by-vendor path. The earlier screen showed that production timestamp as a folding completion.

The bag remains completed production. It is classified missing completion, has no verified folding end, and is excluded from scan-reference averages.

### 5. Breaks, cleaning, and non-folding activities

Eligible folding hours now deduct the union of overlapping non-Folder role sessions, completed breaks, and timed tasks once. Group-task child checkoffs (`activity_kind=group_item`) are skipped.

Scan-reference duration remains raw elapsed start-to-completion. Interruptions between start and completion are not deducted from that scan duration. The drawer states that distinction.

December 30–31 production had no folder-session overlap with breaks or timed tasks, so eligible hours for those days are unchanged by the deduction.

### 6. External scan identities

Marguerite Smith is still unmatched and unclassified. She has no employee map and no identity-review row. She was not auto-classified.

Supervisor mapping now offers Map to existing employee, External / Non-employee, and Unresolved. External classification uses `rinse_identity_reviews` with tenant scope. The Supervisor write also records audit history. External names leave the unresolved mapping exception list. Raw scans stay in chronology.

Malcolm Barbee and Shaquille Thompson remain unmapped until an authorized person classifies them.

### 7. Lily Chen role assignment

December 31 attendance 3201 is 01:58:47–11:31:09. Stored segments remain:

- SORT 5319 01:58:47–05:00:51
- FOLDER 5330 07:54:00–08:06:04
- FOLDER 5346 08:36:47–11:31:09

The failed assignment did not persist. Validation runs before insert, and the pool rolls back an uncommitted request. The display rounded the gap to 05:00–07:54 and previously posted 05:00:00, which overlapped SORT ending 05:00:51.

Gap assignment now posts the exact stored timestamps. The shared payroll create and edit paths also restore adjacent seconds when a client posts a minute-rounded boundary. Adjacent sessions are allowed. A validation failure keeps the timeline visible and highlights the conflicting segments named in the error.

Writes continue through `/api/ta/payroll/time-records/<rid>/segments`.

### 8. Outside-attendance contradictions

Ingris on December 30 has two attendance records: 04:55:48–09:38:44 and 10:02:44–15:07:32. The drawer previously evaluated every day bag against every attendance record, so an afternoon bag inside 10:02–15:07 could also be labeled Outside attendance against the morning clock-out.

Each bag now appears on the attendance record that contains its completion. Outside-attendance counts use every attendance interval for the employee. This was a display and exception-classification defect. Approved productivity uses Folder sessions, not that drawer label.

### 9. Performance

Warm December 31 Supervisor day assembly against production, after reusing already-loaded role segments for non-folding deductions:

| Sample | Day path | Queries |
|---|---|---|
| 1 | 2.518 s | 30 |
| 2 | 2.518 s | 30 |
| 3 | 3.733 s | 30 |

Scan reference is a separate request, about 0.38 s, and the Performance tab starts it in parallel with the day load. Quiet refresh after mapping, approval, and role edits keeps the current result on screen.

The under-two-second warm day-load target is not yet met. The remaining bottleneck is Folder day reconstruction: order-instance windows, bounded scan timelines, and canonical PRE. Caching was not added to hide that cost.

Before this increment, a local completed-bag read plus Folder day was about 1.483 s + 1.927 s, and a later Folder day measurement after an extra segment load was 3.341 s. That extra segment load is removed.

### 10. Interface

The Performance tab now uses four compact totals and colored exception chips. Scan-reference metrics sit on one line with a settings link. The employee table stays compact. The chronological drawer remains the place for session correction, scan flags, and approvals.

## Validation

Focused regression: 148 backend tests and 38 Supervisor frontend tests passed. The frontend production build succeeded.

## Remaining limitations

- Warm day load is still above two seconds.
- Marguerite Smith, Malcolm Barbee, and Shaquille Thompson remain unclassified until authorized review.
- Authenticated production UI review is still required. Phase 1 stays open.
- Washpro Supervisor and external Rinse publishing stay disabled.
- Scraper development stays frozen on ACA image `01108992`.
