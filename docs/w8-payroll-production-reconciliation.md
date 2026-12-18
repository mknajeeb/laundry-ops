# W8 production payroll reconciliation

Evidence: Dec 16, 2026, 6:10–6:13 PM ET on `c83d57e4d7fd8e5bee56002c213f6d393b8ec114`; reconfirmed at 6:47–6:48 PM ET on `d31d464bcad08ee0d67039f08483e4dcd86fd99b`. The live Azure API revision stamps agreed before and after the latest reads, and `/health/db` passed. No W8 deployments, migrations, production writes, changes to wages or payment dates, or commits were made.

The [W1 Planner API release](https://github.com/mknajeeb/laundry-ops/actions/runs/49932803418) fast-forwarded `origin/main` to `d31d464b` at 6:34 PM ET, per W1's successful push and remote ref check. The local `origin/main` tracking ref matches that SHA; a fresh GitHub ref check from W8 was unavailable because `gh` was not authenticated. The two Git trees differ only in Planner source, tests, migration, and handoff docs; no payroll API or mobile payroll source changed. W1's before/after fingerprints also match for all 101 payout batches, 553 payout lines, and 58 employment-category rows.

## W8 blocker-resolution replay — Dec 17, 2026

Live API revision (`https://laundryops-api-dscucxa8c6dbghd9.centralus-01.azurewebsites.net/health`) and `origin/main` both matched `c91b2e1b0c365a5145a5ddab1eff2d7657880f52`; the delta from `879e00e2` is two W3 Planner-only commits (`7dac7fab`, `c91b2e1b`, zero payroll files). Read-only replay of the final blocker-resolved candidate against production Azure MySQL (`REPEATABLE READ`, `START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY`, rolled back in `finally`, zero writes) ran with `--cutoff-et 2026-12-17` and verified:

- **15 VeeWash batches (`174..185, 187, 188, 189`), 111 historical entries, 0 Washpro entries.**
- **Total recorded (all dates):** **$57,432.36** | **Remaining to record:** **$0.00**.
- **Effective paid through `2026-12-17 ET`:** **$50,220.60** across **11 distinct effective payment dates** (100 entries).
- **Future-dated recorded (`2026-12-19 ET`, batch #188, 11 entries):** **$7,211.76** — separated from effective paid on Dec 17 ET, reported as `Future-dated payment recorded` / `Paid (future-dated record)`, and blocked from duplicate payment recording (`$0.00` remaining to record) without altering any stored dates or records.
- **Official-date monthly reporting:** **85 of 111** included; **26 entries** without an official batch Pay Date (`#178`, `#182`, `#183`) preserved as excluded.
- **Export parity:** CSV retained **111 entries**; PDF detail HTML retained **111 entries**. Actual downloaded All History and Actual Paid Date PDFs were additionally rendered and visually inspected on isolated InnoDB data with zero layout clipping.

## Payroll Report follow-up — Dec 17, 2026

Live API revision and `origin/main` both matched `879e00e2a114fa14d2d6de49041ea90f7279df8a`; the delta from `d31d464b` is Planner-only. Replay of candidate code against the read-only production snapshot ran **3:38:02–3:38:55 PM ET**. The report verified the exact line membership, status, outstanding balance and recorded amount for each of the 15 affected VeeWash batches. Washpro had no report entries in these tables.

- **111 entries** matched either Paid filter independently or both together, and matched Pay Period for the applicable periods. None matched Partially Paid or Unpaid. This includes the 26 entries in #178, #182 and #183 whose relational `approved_unpaid` value was stale relative to explicit JSON Paid.
- **111 entries, $57,432.36 recorded paid and $0.00 outstanding** in the all-history verification. All 111 also matched Actual Paid Date for Nov 25–Dec 19, 2026 ET using the stored effective employee dates. The analytics cash total agreed, and CSV and the PDF detail formatter each retained all 111 entries.
- **85 of the 111** matched official-date monthly reporting across the applicable months. The remaining 26 have no official batch Pay Date. The candidate does not invent an official date from individual dates or period end.
- The independent replay also found that the four relevant pay periods were unpublished for Analysis trends. The original follow-up still showed $0 in Pay Period Analysis even though the report detail matched. The final candidate now offers all four pay periods in the report picker and shows **$57,432.36** in Pay Period Analysis, without publishing weeks or changing the comparison week rules. The read-only replay on `879e00e2` verified this separately.
- The recorded total includes **11 entries / $7,211.76** in batch #188 with a Dec 19 ET payment date, after the Dec 17 check. These are stored records, not evidence that a transfer cleared. A paid-date range ending Dec 17 excludes those entries; no dates were corrected.
- The final date-count replay at **3:46 PM ET** found **12 distinct actual payment dates** among those 111 entries. Actual Paid Date summaries now count these ET event dates, not official batch Pay Dates.
- No historical header or financial data was changed. The read-only transaction was rolled back. The candidate needs no historical status backfill.

To repeat the candidate replay from the worktree root, run the evidence script with `PYTHONPATH=.`, `--report-replay`, and `--expected-revision` set to the currently verified W1 revision. It prints aggregate totals and batch IDs only.

## Nov 16–22, 2026: 1099, VeeWash batch 175

**$6,260.09 net and $6,260.09 paid are consistent with the production records. “Ready To Pay” comes from a different field: the batch header still says `hours_reviewed`.** Washpro (organization 1) has no payout batch for this period or any other period in the queried production tables.

- VeeWash (organization 3): all 11 lines are `line_status=approved`, `payment_status=paid`, and JSON `settlement.payment_recorded=paid`. All 11 store positive `settlement.amount_paid`, totaling **$6,260.09**; the sum of line gross and the sum of line `total_amount` are also **$6,260.09**. Recorded withholding is **$0.00**. No line relies on a paid-batch fallback.
- All 11 JSON payment dates and the official pay date are **Nov 28, 2026**; the separate relational `payment_date` is empty on all 11. The batch was finalized at **Nov 28, 2026, 01:43:37 ET**. The batch has no `paid_at`, `sent_to_accountant_at`, or `accountant_payment_confirmed_at`. It is not included in the observed mobile Paid/Sent filter because neither timestamp is present.
- The persisted audit has six `details_updated` events followed by `payout_details_finalized` and `official_pay_date_set`; no `payment_recorded_set`, `pay_all`, or `batch_marked_paid`. On the attested revision, finalization can synchronize explicit JSON payment records to line statuses without setting the batch Paid. Worker-payment actions separately attempt to promote the batch when every line is explicitly paid. This explains how the observed state can persist; the retained audit does not establish a bank transfer or every historical action.
- The deployed summary functions replayed from these facts produce **Ready To Pay**, **$6,260.09 gross / net / paid**, **$0.00 outstanding**, and no tax-withheld value. For a standard non-W-2 batch, the summary displays net as line gross and sums `total_amount` for paid lines; the independently summed persisted settlement amounts agree for this batch.

## Both organizations: header status vs. line evidence

The snapshot contains **101 batches and 553 line entries**, all VeeWash. Washpro had **0** W-2, 1099, Temp, or Try Out payout batches or lines in this source; that is not a conclusion about payroll activity outside these tables. VeeWash had no Try Out batches.

- **W-2:** 35 batches / 183 lines. 28 headers `paid`; seven `approved_for_payment` (**Ready For Payroll**) despite all **31** lines in those seven being explicitly paid: **#174, #177, #178, #181, #184, #185, #187**. These seven have sent timestamps, no paid timestamps, **$15,185.79 gross**, and **$12,511.67** in stored paid amounts. Across all W-2 lines: **$98,966.40** gross, **$17,115.38** stored withheld, **$81,851.02** stored paid.
- **1099:** 32 batches / 194 lines. 28 headers `paid`; four `hours_reviewed` (**Ready To Pay**) despite all **44** lines in those four being explicitly paid: **#175, #179, #182, #188**. All 194 lines are explicitly paid; stored paid totals **$110,986.23**.
- **Temp:** 34 batches / 176 lines. 29 headers `paid`; four `hours_reviewed` (**Ready To Pay**) despite all **36** lines in those four being explicitly paid: **#176, #180, #183, #189**. One draft contains one line without explicit paid or unpaid evidence (**$661.81** gross). The other 175 lines are explicitly paid; stored paid totals **$105,758.52**.

Overall: **85 Paid headers**, **15 non-Paid headers with all 111 lines explicitly paid**, and one draft. There were no paid headers with unpaid or ambiguous lines, no cross-company or orphaned line joins, no line/batch category mismatches, and no contradictory JSON vs. relational Paid/Unpaid statuses in this snapshot. No row relied on the legacy paid-header fallback.

## Mobile Paid/Sent: where the extra $417.69 comes from

The deployed mobile functions replayed on the production list inputs and reproduced **91 batches, 469 employee entries, $269,037.23 gross, and $269,454.92 payout**, all in VeeWash. Those 469 lines represent **38 distinct workers** across categories. MySQL counted distinct tenant/worker keys in exactly the batches selected for this view; all 469 lines had a populated key linked to a user in the same tenant. The category counts below overlap and must not be added. Mobile sums stored header `total_gross_amount` and `total_payout_amount`; the latter is not `settlement.amount_paid`. It uses the 100 newest tenant list rows, removes draft rows, and in the unbounded Paid/Sent view includes an approved row if it has `paid_at` or `sent_to_accountant_at`. Of the 91, **84** have a paid stamp (438 entries) and **7** are W-2 sent-only (31 entries). Of the ten excluded VeeWash batches, one paid Temp batch ($510.00, three entries) falls outside the list cap, eight have neither stamp, and one is draft. No date-range assumptions were needed.

Mobile category bridge (header gross → header payout; then line gross and recorded settlement):

- **W-2, 35 batches / 183 entries / 12 distinct workers:** $98,966.40 → $98,966.40 (**+$0.00**). Line gross and line `total_amount` both $98,966.40; stored settlement paid **$81,851.02**. No header amount drift.
- **1099, 28 batches / 150 entries / 11 distinct workers:** $86,408.44 → $86,637.94 (**+$229.50**). Line gross, line `total_amount`, and stored settlement paid each **$86,815.77**. Gross header is $407.33 below its lines; payout header is $177.83 below.
- **Temp, 28 batches / 136 entries / 19 distinct workers:** $83,662.39 → $83,850.58 (**+$188.19**). Line gross, line `total_amount`, and stored settlement paid each **$84,498.29**. Gross header is $835.90 below its lines; payout header is $647.71 below.
- **Washpro, all categories:** no rows in the source or mobile view.

The line totals reconcile to **$270,280.46 gross and $270,280.46 total amount**. Across these lines, adjustments, health credits, bonuses/tips, reimbursements, and sick pay are all zero. **$253,165.08 is the sum of persisted settlement paid amounts**, after **$17,115.38** in stored W-2 withholding. No individual stored positive paid amount exceeds its corresponding line gross. These are payroll records, not bank-verified cash movements.

The **entire $417.69 header payout-over-gross gap** comes from three historical VeeWash headers: **1099 #79 +$229.50; Temp #68 +$68.00 and #65 +$120.19**. In each, payout agrees with both current line gross and stored settlement; only the gross header is below them. Example: #79 is **$2,120.92 header gross vs. $2,350.42 header payout, line gross, and stored paid**. These three have August 30, 2026 ET update stamps and do not match a straight-time-only calculation on the current line hours; this snapshot does not establish which historical action left the headers out of sync.

Another **11** paid batches had *both* header totals below their lines by the same amount, contributing **$825.54** to the header-to-line gap but **$0.00** to mobile payout minus gross. In each, both header figures exactly match the rounded current line hours valued entirely at the regular rate; the persisted lines include the overtime premium. These are **1099 #22, #33, #41, #45, #54 ($177.83)** and **Temp #21, #27, #28, #42, #59, #61 ($647.71)**. This proves the numerical basis of the difference, not who changed the rows or when cash moved.

## Verification and reproduction

The live API returned HTTP 200 on `/health/db`; unauthenticated list, batch 175 and batch 175 details requests returned 401 during the baseline check. No authenticated payroll GET was used as evidence: the list/detail implementations invoke schema ensure functions, and detail GET can persist a rate backfill. Instead, the W1 production Azure MySQL route was used with server and TLS hostname verification, then `START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY` (via the MySQL connector at `REPEATABLE READ`), fixed `SELECT` queries, and rollback in `finally`. The schema and the `(1, washpro)` / `(3, veewash)` mappings were attested.

The historical display replay remains pinned to clean `c83d57e4` payroll source: `build_payroll_display`, `apply_manual_tax_batch_summary_totals`, and the actual `pinPayrollModel.js` filters and totals. Replaying that unchanged source against the `d31d464b` production data at 6:47 PM ET reproduced the same bug: batch #175 was **Ready To Pay** with **$6,260.09 net, $6,260.09 paid, and $0.00 outstanding**; the mobile totals matched the original replay. No fixture or legacy UI was used as evidence.

The audited payout lines contain **no payment references or settlement payment history**. Legacy `payroll_payments` has no rows for users in either tenant. The six VeeWash `contractor_payment_summaries` rows contain no transfer references, no source batch links, and no Nov 16–22 entries. No independent bank or provider ledger was available to match against payroll. A header badge or a stored settlement amount cannot establish whether a second transfer is owed; reconcile against a bank/provider record before using either to make a payment decision.

Run [the evidence script](w8-payroll-production-evidence.py) from the worktree root with Python 3.11+, `mysql-connector-python`, `python-dotenv`, and the same approved local W1 Azure configuration. Select the config file by path; do not print or source it into the shell.

```shell
PYTHON_DOTENV_DISABLED=1 python3 -B docs/w8-payroll-production-evidence.py \
  --config /path/to/approved/local/W1/.env
```

Look for `target`, `target_line_status_matrix`, `target_audit`, `summary`, `affected_batch_ids`, `header_drift`, `mobile_worker_counts`, `mobile_excluded`, `reported_mobile_match`, and `complete`. The script defaults to `d31d464b` and rejects a nonmatching live revision unless an approved replacement is supplied via `--expected-revision`. It outputs batch IDs and aggregate evidence only, and does not print names, worker IDs, rates, transfer references, or connection secrets. A later snapshot can differ from these point-in-time results.
