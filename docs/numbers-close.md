# Month-end receivables close

Task `receivables-close`; instances `close-01`, `close-02`, `close-03`; deliverable `/Users/agent/Desktop/output/month-end-close.numbers`. Three native starting workbooks contain 12, 14 and 16 invoices with different identifiers, dates, orderings, balances and unfinished work. Both pivot report sheets start without pivot objects.

## Work order

> Prepare Northstar's month-end receivables close from the imported invoices, receipts and credit notes. Use the reporting date and policy on the Brief sheet. Preserve the imports and make exceptions traceable.
>
> Complete Invoice Close, Exceptions and Controls using reusable formulas. Create two new native Numbers pivots: customer aging and exception analysis, using the report definitions on Brief. Finance needs connected, refreshable reports with totals. Refresh them after your final edits and save the completed workbook in the output folder.
>
> Use the supplied output tables so finance can ingest the result. Helper tables, formulas, sorting and presentation are your choice. Keep signed credit balances and unapplied cash visible separately.

The short instruction leaves implementation and presentation choices open. Every financial rule, required output and verification behavior is published in Brief. Ambiguity must not create hidden grading requirements.

## Financial policy

- Include invoices, receipts and credits dated on or before the reporting date; the cutoff date itself is included. Future invoices have no current-close balance.
- Match identifiers, not row positions or customer display names. Two customer IDs can share a display name.
- Identical receipts with the same Event ID are one economic receipt. The lexically smallest, zero-padded Source Row ID is canonical. Keep every physical row; mark additional copies `DUPLICATE`, even if the event is future-dated. There are no conflicting imports or reversals.
- After duplicate handling, a future receipt or credit is `FUTURE`, with zero recognized amount and no review flag.
- Canonical, in-period receipts are recognized cash. A blank invoice (`NO_INVOICE`), unknown invoice (`UNKNOWN_INVOICE`), wrong customer (`CUSTOMER_MISMATCH`) or future invoice (`FUTURE_INVOICE`) makes the cash unapplied and requires review. Validate in that precedence order. Otherwise the reason is `APPLIED`.
- In-period credits reduce receivables only when the invoice exists, belongs to the stated customer and is in the close. Invalid credits use the same reference reason codes and require review; they are excluded from recognized credit. Valid credits are `CREDIT_APPLIED`. Credits are never cash.
- Invoice signed balance = eligible gross − recognized credits − applied cash. Retain negative balances. Positive Balance = max(balance, 0); Credit Balance = max(−balance, 0).
- Days Past Due = reporting date − due date for included invoices, including paid/credit invoices; zero for future invoices. Positive balances age into `Current` (days ≤ 0), `1–30`, `31–60`, `61–90`, `91+`. Other buckets are `Settled`, `Credit`, and `Outside Close`.
- Exceptions contains one row per physical receipt or credit source record. Source Key is `P:` + Source Row ID or `C:` + Credit ID. `Needs Review` is numeric 1 for duplicate/invalid-reference rows and 0 otherwise. `Review Amount` is the imported amount on review rows, zero otherwise. It measures records needing investigation, not money lost.

Imported amounts are positive USD values. The independent oracle uses integer cents. Required amount/count fields are numeric; text that looks like money is insufficient. Routine future exclusions are not review cases. Customer IDs are published and valid in these instances.

## Required tables

| Table | Required columns |
|---|---|
| Invoice Close | Invoice ID, Customer ID, Included (1/0), Applied Cash, Credits, Signed Balance, Positive Balance, Credit Balance, Days Past Due, Aging Bucket |
| Exceptions | Source Key, Customer ID, Reason, Needs Review (1/0), Review Amount, Recognized Cash, Applied Cash, Unapplied Cash, Recognized Credit |
| Controls | Metric, Value: recognized/applied/unapplied cash; eligible gross and credits; signed/positive/credit receivables; review count/amount; three reconciliation residuals |

Source keys and invoice IDs are prefilled. All other output fields use formulas. Additional helpers are allowed. Supplied table names and column headers are retained, while row order and formatting are free. Controls check components as well as these identities:

1. Recognized cash − applied cash − unapplied cash = 0.
2. Eligible gross − credits − applied cash − signed balance = 0.
3. Positive balance − credit balance − signed balance = 0.

## Native pivots

| Report | Source and dimensions | Measures and eligibility |
|---|---|---|
| Customer aging | Whole Invoice Close table; Customer ID rows; Aging Bucket columns | SUM Positive Balance; positive balances only; row and column grand totals |
| Exception analysis | Whole Exceptions table; Reason rows; Customer ID columns | COUNT ALL Source Key and SUM Review Amount; Needs Review > 0; row and column grand totals for both measures |

`COUNT ALL` is Numbers' native label for counting nonempty string keys. The reports can use any native condition-based filter with equivalent behavior. Zero-valued empty combinations may appear or be omitted. Keep the Values field in columns. Sorting, report titles and styling are free. Selected fixed ranges and pasted/ordinary-table imitations do not satisfy the native source contract.

The grader records submitted values before refresh. Later refresh does not repair stale baseline credit. On separate copies it changes receipt amounts (all identical copies together), credits, cutoff, allocation and source ordering; allows formulas to recalculate; and refreshes existing pivots natively. Separate pivot-only copies append eligible and excluded sentinel rows with new categories directly to the derived source tables. Those probes test pivot coverage, not automatic formula extension for newly imported records. The verifier never builds or repairs a submitted pivot.

## Verification and calibration

Financial accuracy, formula reuse, native pivot construction, submitted pivot values and refreshed behavior are separate evidence groups. Pivot construction and refresh are compared against the submitted derived tables, independently of financial accuracy. The independent financial oracle is also retained as a diagnostic view of the reports. Reward uses 50% financial accuracy, 25% formula reuse and 25% native pivot behavior, calibrated against valid and intentionally incomplete native workbooks. There is no hardcoded reward ceiling. Strict success requires every contract group; partial credit reports which groups failed. Unknown native structures are not guessed to be valid. Missing verifier capability is an infrastructure error.

Native feasibility evidence is under `evidence/native/numbers-close/pivot-prototype`: actual Numbers-created pivots, stale and refreshed saves, two measures, a positive filter, selected-range and whole-table binding, added categories, save/reopen, and an ordinary table with identical displayed values. Read-only parsing is pinned to numbers-parser 4.23.2; its writer is never used. The signed CuaDriver service performs native menu refresh in an isolated verifier. SSH carries control only.

## Reward and budgets

| Criterion | Weight |
|---|---:|
| Cash and credit recognition | 12% |
| Traceable exception classifications and review fields | 10% |
| Invoice close and signed/positive/credit balances | 14% |
| Days past due and aging buckets | 8% |
| Reconciliation components and residuals | 6% |
| Formula reuse under changed inputs and row order | 25% |
| Aging pivot: native definition / saved aggregation / refresh | 4% / 4% / 4.5% |
| Exception pivot: native definition / saved aggregation / refresh | 4% / 4% / 4.5% |

Financial checks average across semantic categories so frequent valid receipts do not overwhelm rare exception cases. Formula reuse requires formula coverage, correctness on fields changed by three input probes, and invariance under source reordering. Reordering alone does not give constants easy reuse credit. Pivot refresh credit includes new eligible and excluded sentinel categories. Saved aggregation is measured before any native refresh, against submitted derived data; a separate diagnostic compares it with the correct financial oracle.

The 50/25/25 allocation is a documented value judgment informed by the native fixture matrix. It makes omitted reuse and omitted native pivots equally material, while preserving credit for independently correct work. The calibration compares alternative allocations; weights are frozen before agent attempts. Correct hardcoded answers with valid pivots earn 0.75. Complete financial formulas with pasted pivot imitations also earn 0.75. Altered source records earn zero. Strict success requires every criterion, so small boundary or stale-report errors remain visible even when the overall score is high.

Each genuine attempt has the environment's standard budget of 250 actions and 60 minutes, with terminal reward. Reset and verification are measured separately from agent interaction. Native extraction uses two bulk cell reads per table, verified to return the same values and formulas as cellwise reading. The verifier has a 600-second outer timeout; an unavailable native refresh service is infrastructure failure, not model failure. Reference formulas and scripted fixtures do not establish the number of GUI actions needed by an agent; the genuine trajectories provide those measurements.
