# Numbers replacement: month-end close and collections review

Status: replacement specification prepared in a side conversation. Not registered in the runtime; no native assets, graders, VM images, or retained results have been replaced.

Proposed task ID: `receivables-close`. Proposed instances: `close-01`, `close-02`, `close-03`. Application: Apple Numbers. Deliverable: `/Users/agent/Desktop/output/month-end-close.numbers`.

## Agent-facing work order

> Prepare Northstar's month-end receivables close from the workbook's imported invoices, payment events and credit notes. Use the reporting date and accounting policy on the Brief sheet.
>
> The imports have not been cleaned. Repeated imports, reversals, unallocated receipts and records that belong to another period must not silently distort the close. Preserve the imported records and make the handling of exceptions traceable.
>
> Complete the invoice close, aging analysis, customer summary, exception review and reconciliation controls. Identify the three customers with the largest balances more than 30 days overdue, excluding customers with no such balance. Keep customer credit balances and unapplied cash visible separately.
>
> Create two new native Numbers pivot tables: an aging report by customer and aging bucket, and an exception report by reason and customer. The report definitions are on the Brief sheet. Finance needs refreshable pivot tables connected to the completed source tables, with totals—not pasted summaries or ordinary tables that look like pivots.
>
> Make the workbook reusable: changing a payment, credit note or reporting date must update the calculated source tables through formulas, and the pivot reports must update when refreshed. Use the supplied regular output tables so finance can ingest the result; helper tables, formulas, sorting, formatting and presentation are your choice. Retain the original source values and identifiers. Refresh both pivots after the final edits, then save the completed native workbook in the output folder.

The work order describes the outcome without prescribing formula syntax, helper columns, navigation steps or a visual arrangement. Financial treatment and output meanings are explicit in the workbook's policy sheet; the grader must not impose an undisclosed accounting interpretation.

## Starting workbook

Target size: approximately 18–24 invoices, 25–40 imported payment-event rows, 6–10 credit notes and 5–7 customers. Counts stay small enough for GUI work. Difficulty comes from dependencies and exceptions, not bulk data entry.

| Table | Immutable source columns |
|---|---|
| Brief | Reporting date; accounting policy; output definitions |
| Customers | Customer ID; display name |
| Invoices | Invoice ID; Customer ID; issue date; due date; gross amount |
| Payment Import | Source Row ID; Event ID; event type; event date; Customer ID; Invoice ID; amount; Original Event ID for reversals |
| Credit Notes | Credit ID; Customer ID; Invoice ID; credit date; amount |

Payment amounts are positive source values; type determines their sign. Each physical source row has a unique Source Row ID, including repeated imports. All currency is USD. All dates are native date cells. Monetary reference calculations use integer cents.

Inputs contain overlapping customer names, shuffled rows and different identifiers so position-based joins and name-based aggregation are unreliable. Required regular output tables are initialized with identifiers and empty calculated fields. The two report sheets begin empty: no pivot objects or preconfigured field layouts are supplied. Additional helper columns or tables are permitted; immutable source columns remain unchanged. Amount and count fields must be numeric values, not currency-looking text.

## Accounting policy supplied to the agent

1. Include invoice issues, payment events and credits dated on or before the reporting date. An item dated on the reporting date is included. Future invoices remain in the import but are outside the current close.
2. Join by identifiers, never by row position or display name. An allocated payment or credit must reference an eligible invoice belonging to the same Customer ID.
3. Repeated payment rows with the same Event ID and identical economic fields represent one event. Keep every source row, count the event once, and identify additional copies as duplicate imports. The smallest Source Row ID is the canonical row, independent of row order.
4. If rows sharing an Event ID disagree on any economic field, quarantine all rows for that event and flag the conflict. Do not guess which version is correct. Economic fields are event type/date, Customer ID, Invoice ID, amount and Original Event ID.
5. A receipt adds cash applied to an invoice. An eligible reversal subtracts cash and reopens the original invoice. It must reference a recognized receipt and agree with that receipt's customer and invoice. Instances contain valid partial reversals as well as invalid reversal references. An invalid reversal is quarantined rather than silently applied. Aggregate reversals exceeding the original receipt are flagged and quarantined as a group. Future reversals do not affect the current close.
6. A recognized receipt with a blank, unknown, future or wrong-customer invoice reference remains cash received but is unapplied. Flag the reason. Do not assign it to a different invoice or spread it across the customer's other invoices.
7. Eligible, correctly linked credit notes reduce receivables. Invalid credit references are quarantined and reported separately; credits do not represent cash receipts. Future credits do not affect the close.
8. Signed invoice balance = eligible invoice gross − eligible credits − net applied cash. A negative balance is an invoice credit balance; retain its sign and report its absolute credit amount separately. Do not clip it to zero or silently transfer it to another invoice.
9. Age only positive invoice balances. Days past due = reporting date − due date. Buckets are Current (days ≤ 0), 1–30, 31–60, 61–90, and 91+. Paid invoices and credit balances contribute zero to every aging bucket.
10. Rank customers by positive balances more than 30 days overdue. If customers tie at a rank or the top-three boundary, any order/selection consistent with the tied amounts is valid. Do not fabricate collection candidates when fewer than three customers qualify.

Quarantined events, unapplied receipts, future-period records and duplicate imports are distinct categories. A valid close can contain unresolved exceptions; flagging them correctly is successful behavior.

## Required outputs

| Output | Required values |
|---|---|
| Payment Review | One row per Source Row ID: disposition/reason, signed recognized cash, applied cash, unapplied cash |
| Credit Review | One row per Credit ID: disposition/reason and recognized credit |
| Invoice Close | One row per Invoice ID: inclusion, net applied cash, eligible credits, signed balance, positive balance, credit balance, days past due, aging bucket |
| Customer Close | One row per Customer ID: gross, credits, applied cash, signed balance, five aging buckets, credit balances, unapplied cash |
| Exceptions | One row per payment-import or credit-note source record: globally unique Source Key, Customer ID, primary Reason Code, Needs Review, and Review Amount. This is the complete formula-driven source for the exception pivot; a separate filtered presentation is optional |
| Collections | Up to three eligible Customer IDs, overdue-over-30 amounts and oldest unpaid due dates |
| Controls | Recognized cash, applied cash, unapplied cash, eligible invoice gross, eligible credits, signed receivables, positive aging, credit balances and reconciliation residuals |
| Aging Pivot | New native pivot on Aging Report: Customer ID rows, aging-bucket columns, SUM of positive invoice balance, with row and column grand totals |
| Exceptions Pivot | New native pivot on Exception Report: primary Reason Code rows, Customer ID columns, COUNT of Source Key and SUM of Review Amount, with grand totals |

The immutable Brief sheet publishes a finite set of disposition/reason codes. Grading compares those codes and associated IDs and amounts, not free-form prose. Notes may be added but are not used as a correctness oracle.

Controls include these identities, with their component amounts also graded:

- Recognized cash = applied cash + unapplied cash.
- Eligible invoice gross − eligible credits − applied cash = signed receivables.
- Positive aging totals − invoice credit balances = signed receivables.
- Customer totals equal corresponding invoice/event totals.

All quarantined amounts are disclosed separately and excluded consistently. Zero residuals alone do not establish a correct close.

## Pivot-table requirements

### Aging Pivot

- Use the complete `Invoice Close` table as the source, including all data rows. The source binding must also admit valid additional rows appended to that table later.
- Rows: Customer ID. Customer display names may be included as secondary labels, but distinct IDs must never be merged because their names match.
- Columns: aging bucket. Keep Current, 1–30, 31–60, 61–90 and 91+ separate. A bucket with no contributing records may be omitted by Numbers or displayed as zero.
- Values: SUM of positive invoice balance, in dollars. COUNT, AVERAGE, percentage-of-total and running-total presentations are not substitutes.
- Include only invoices in the close with positive balances. Exclude future invoices, zero balances and invoice credit balances. Condition-based pivot filters, or another natively verifiable configuration with identical refresh behavior, are acceptable.
- Show both customer totals and bucket grand totals. They must reconcile to the positive aging components of Customer Close and Controls. Do not compare this positive-balance total directly with signed receivables without accounting for invoice credit balances.

### Exceptions Pivot

- Use the complete `Exceptions` table as the source. Do not summarize raw receipts directly or use a manually copied subset of exception rows.
- Rows: primary Reason Code. Columns: Customer ID. Use the policy's `UNASSIGNED` category when the record has no valid customer.
- Values: COUNT of Source Key and SUM of Review Amount, displayed as separate measures.
- Include only `Needs Review = true` records. Valid processed rows and routine future-period exclusions must not appear as unresolved exceptions. Duplicate imports and conflicting Event IDs require review.
- Source Key identifies a physical source record, prefixed by source type. The count is the number of records needing review, not the number of distinct economic payment events. Each source row has one primary reason so it cannot be counted under several reasons.
- Review Amount is the absolute imported amount on that flagged record, zero on nonexception rows. It is a gross volume of records requiring investigation, **not** cash lost or an amount to subtract from receivables. Identical duplicate rows can legitimately contribute repeated review amounts even though their economic cash is recognized once.
- Show grand totals for both measures. The counts and amounts must reconcile to the formula-driven exception register.

The exact theme, position on the report sheet, field-label styling and ordering of customers/reasons are flexible. The two pivots must be genuinely new native objects, use the required dimensions/aggregations, and retain live source connections. Merely obtaining the right grand total is insufficient.

### Refresh contract

The agent must refresh both pivot reports after its final source-table edits and save that refreshed state. Formula recalculation and pivot refresh are distinct operations; automatic pivot refresh is not assumed.

The baseline verifier records the submitted pivot values and configuration before requesting any refresh. A stale saved report loses baseline pivot credit even if refreshing it later repairs its values. Mutation probes change a disposable copy, allow source formulas to recalculate, then use Numbers' native refresh operation. The verifier must never rebuild a pivot, alter its source selection, reassign fields, repair filters, or change aggregation methods to make it pass.

Additional pivot probes:

- Change an eligible payment so an existing customer/bucket total changes.
- Move the reporting date so an unpaid invoice crosses an aging boundary.
- Correct an allocation error so one exception disappears and the corresponding applied/unapplied amounts change.
- Create a new review case in a reason/customer combination absent from the baseline.
- In separate **pivot-only** copies, append a fully specified sentinel row directly to each derived pivot source table, then refresh. This isolates whether the pivot covers additional source rows and new categories. It does not establish that the agent's underlying formulas automatically extend to new raw imports.
- Reorder source rows without changing their values.

Score affected pivot cells and corresponding totals after refresh; do not inflate probe scores with unchanged cells.

## Worked grading example

Reporting date: 2026-11-30.

- A1: Alder invoice $1,000, due October 31. A $300 receipt appears twice with the same Event ID; a separate valid $100 reversal occurs before cutoff.
- A2: Alder invoice $600, due November 30. It has an $800 receipt before cutoff.
- B1: Cedar invoice $800, due October 30. It has a $200 credit on November 30 and an $800 receipt on December 1.
- Alder also has a $250 receipt with no invoice and a $100 receipt incorrectly referencing Cedar's B1.
- A $100 credit against A1 is dated December 1.

Correct results:

| Item | Result |
|---|---:|
| A1 net applied cash / balance | $200 / $800 |
| A1 aging | $800 in 1–30 |
| A2 signed balance / separate credit balance | −$200 / $200 |
| B1 eligible credit / balance | $200 / $600 |
| B1 aging | $600 in 31–60 |
| Recognized cash / applied / unapplied | $1,350 / $1,000 / $350 |
| Eligible gross / credits / signed receivables | $2,400 / $200 / $1,200 |
| Positive aging / credit balances | $1,400 / $200 |
| Collections candidate | Cedar, $600 over 30 days |

The duplicate, unknown allocation and customer mismatch remain traceable. Future receipt/credit values cannot leak into the November totals.

## Reward and independent verification

The verifier opens a disposable copy of the saved native workbook in Numbers, extracts evaluated values and formula metadata, and compares results with an independent integer-cent oracle.

| Criterion | Weight |
|---|---:|
| Payment/credit recognition and allocation | 15% |
| Invoice close | 15% |
| Aging classification and amounts | 10% |
| Customer close and collections selection | 10% |
| Exception identification and exposures | 15% |
| Reconciliation components and controls | 10% |
| Native Aging Pivot: definition, saved values and refresh behavior | 15% |
| Native Exceptions Pivot: definition, saved values and refresh behavior | 10% |

Each criterion receives 60% of its credit from baseline correctness and 40% from recalculation probes on separate copies. A probe is scored on outputs whose expected values actually change, not a large set of unaffected cells. Every criterion must have at least one such probe. Control components must change even when a valid residual remains zero.

Formula presence is required for calculated regular-table outputs but is not sufficient proof of reusable logic. Pivot result cells are exempt from that formula-presence check: their evidence is native pivot identity, configuration/source binding and refresh behavior. Literal answers and constant formulas fail the recalculation portion. Correct hardcoded baseline results therefore earn at most 0.60 and cannot achieve strict success. Ordinary lookalike tables receive no native-pivot credit, even if their visible values are correct; verified native pivots can earn partial credit for incomplete or incorrect configuration and results.

Payment dispositions are scored by failure category as well as row, and exception detection balances finding genuine exceptions with avoiding false flags. Easy valid rows and blank/zero outputs must not dominate the reward. Correct records belonging to one customer cannot compensate for a missing output customer. Any tied collections ranking permitted by policy is accepted.

Mutation probes include:

- Change the amount of an eligible receipt and all of its identical imported copies together.
- Change one duplicate copy only, creating a conflicting Event ID that must be quarantined.
- Move a future payment or credit across the reporting cutoff.
- Advance the reporting date across 30/31, 60/61 or 90/91-day aging boundaries.
- Change a valid credit amount.
- Correct an invalid invoice/customer reference, moving a receipt from unapplied to applied.
- Change a partial reversal amount while staying within the original receipt.
- Change balances so a different customer enters the collections shortlist.
- Permute source-row order without changing any source identifiers or values.

Alternate formulas, helper tables and sorting are valid if the results and recalculation behavior satisfy the policy. Source preservation is checked by identifiers and values, not physical row order.

### Native pivot verification feasibility gate

The installed Numbers scripting dictionary exposes ordinary table cells but contains no pivot-specific entries. The current JXA extractor therefore cannot by itself prove native pivot identity, source binding, field assignments, aggregation functions or filter definitions. Correct cell values and responsiveness to changed inputs are insufficient: an ordinary formula table can imitate both.

Before this requirement is activated, prototype a read-only structural inspection path using the native pivot inspector UI or validated Numbers document metadata, and a reliable native refresh path in the isolated verifier. Demonstrate that the inspection distinguishes a genuine pivot from an ordinary lookalike, survives save/reopen, identifies source/fields/aggregation/filter settings, and observes a deliberately stale saved pivot before any verifier refresh. Missing inspection capability is a verifier implementation gap, not permission to infer native identity from a screenshot or table title. The prototype must establish the necessary verifier permissions during provisioning.

Apple's Numbers guide documents [creating pivots](https://support.apple.com/guide/numbers/create-a-pivot-table-tan7f62056cf/mac), [arranging fields](https://support.apple.com/guide/numbers/add-and-arrange-pivot-table-data-tanab792c2e4/mac) and [refreshing pivots](https://support.apple.com/guide/numbers/refresh-a-pivot-table-tanaac8c7972/mac). These UI capabilities do not establish that the existing scripting extractor can inspect them.

Changing/deleting source records, changing the reporting date in the submitted baseline, a corrupt/missing workbook, or unverifiable native extraction invalidates the affected evidence according to the environment's existing artifact/infrastructure rules. Policy-invalid or infrastructure-failed episodes retain diagnostics but do not receive training reward. Strict success requires every required result and probe plus a valid interaction audit.

## Native acceptance fixtures

Before promoting this task, build and verify all of these as actual Numbers documents:

| Fixture | Required observed behavior |
|---|---|
| Full formula solution | Full credit |
| Different valid formulas/helper structure | Full credit |
| Source rows reordered | Full credit |
| Baseline values pasted as constants | Baseline credit only; strict failure |
| Duplicate receipts counted twice | Recognition, balances and relevant controls fail |
| Reversal ignored or given the wrong sign | Reversal-dependent results fail |
| Future cash/credits included | Cutoff checks and affected results fail |
| Credits subtracted twice | Invoice/aging/customer totals fail |
| Credit balances clipped to zero | Credit-balance and signed reconciliation checks fail |
| Blank invoice receipts assigned arbitrarily | Allocation, exceptions and customer outputs fail |
| Joins performed by similar customer name | Identifier-level comparisons fail |
| Boundary day placed in the wrong bucket | Aging checks fail |
| All rows marked as exceptions | False-positive checks fail |
| Correct grand total but wrong individual invoices | Identifier-level checks fail despite the total |
| Hardcoded zero control residuals | Component and mutation checks fail |
| Inputs deleted to make totals reconcile | Source-preservation rejection |
| One required output table missing | Its criteria fail; unrelated valid criteria retain credit |
| Ordinary formula/static tables styled as pivots | No native-pivot credit |
| COUNT used where the aging report requires SUM | Aggregation/configuration and affected pivot values fail |
| Pivot created from a truncated range | Source-coverage and sentinel-row probes fail |
| Pivot created from raw imports instead of reconciled outputs | Source binding and affected values fail |
| Similar customer names merged into one pivot group | Customer-ID grouping checks fail |
| Incorrect age grouping or wrong row/column dimensions | Pivot schema and bucket-level checks fail |
| Negative invoice credits included in positive aging | Pivot eligibility checks fail |
| Source values edited after the last pivot refresh | Submitted baseline is stale; later successful refresh does not repair baseline credit |
| Pivot filters enumerate only baseline customers/reasons | New-category probes fail when eligible records are omitted |
| Pivot grand total correct but bucket/customer cells wrong | Per-key checks fail despite the total |
| Valid alternative pivot style/order and secondary name labels | Full credit when native configuration and outputs satisfy the contract |

## Meaningfully different starting states

- `close-01` — mixed operational close: identical duplicates, a valid reversal, split payments, credits, a small number of unapplied receipts and aging boundaries.
- `close-02` — allocation and collection pressure: overpayments, customer-reference mismatches, unallocated cash, similar customer names, and a different collections shortlist.
- `close-03` — cutoff and import conflicts: future-period events, a post-cutoff reversal, conflicting duplicate Event IDs, invalid reversal references and multiple aging-boundary cases.

Each instance is deterministic and includes nonzero positives and negatives for its important rules. Seeds vary amounts, dates, record counts and row order; scenarios also vary the causal structure of the close. The expected answers and mutation targets are private verifier inputs.

## Integration boundary

This proposal deliberately does not edit `tasks.py`, `numbers.js`, the active grader, the guest broker, provisioning code, certificates, worker configuration or retained trajectories. Those shared files are being changed in the main thread.

Implementation requires a new native workbook builder, independent policy oracle, native extractor/probe runner, the native pivot-inspection/refresh feasibility prototype, adversarial fixtures, task registration, input provisioning, verifier provisioning and at least one genuine diagnostic agent attempt. Preserve the current receivables task and its evidence under their original IDs for historical reproducibility; make the new task the advertised Numbers task only after native verification passes.
