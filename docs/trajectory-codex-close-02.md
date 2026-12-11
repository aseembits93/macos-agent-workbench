# A partial financial close: successful fill recovery, faulty references, and missing reports

Codex `gpt-6-sol` at medium effort earned **0.50347404 artifact score and reward** on `receivables-close/close-02`. It preserved the source records, populated the required calculation tables, and saved a native workbook. Strict success was false: financial errors remained, changed-input behavior was incomplete, and neither required native pivot existed. The interaction audit passed and no infrastructure error was reported.

This is episode `8bb9ce6e54694b67b3d87b6660e760d3`, from the [v22 batch](../evidence/trajectories/refinement-v22/codex-medium-batch-02/batch.json). The starting workbook was an unfinished, incorrect draft containing 14 invoices; its untouched artifact score was 0.01333491. The final score therefore represents substantial progress, not credit inherited from the starting state. The agent used only screenshots and native mouse/keyboard actions, with the unchanged 250-action/60-minute limits. Host code, task assets and certification stayed unchanged during interaction.

[Result](../evidence/trajectories/refinement-v22/codex-medium-batch-02/close-02/8bb9ce6e54694b67b3d87b6660e760d3/result.json) · [Native saved-work inspection](../evidence/trajectories/refinement-v22/codex-medium-batch-02/close-02/8bb9ce6e54694b67b3d87b6660e760d3/verifier-evidence.json) · [Saved financial differences](../evidence/trajectories/refinement-v22/codex-medium-batch-02/close-02/8bb9ce6e54694b67b3d87b6660e760d3/financial-failure-analysis.json) · [Selected actions and frames](../evidence/trajectories/refinement-v22/codex-medium-batch-02/close-02/8bb9ce6e54694b67b3d87b6660e760d3/trajectory-excerpt.json)

The agent read Brief and the imports, moved its working copy into the output folder, and built an exception-register row with customer, invoice, date, amount and event-ID lookups. It classified duplicate and invalid allocations and separated cash from credit. Applying those formulas to the remaining rows was much harder than creating the first row. Command-D at action 85 duplicated the table; action 86 undid it. Several selection and menu attempts followed while the remaining rows stayed blank. Actions 133–137 finally copied the completed row and pasted it into the selected remaining range; action 138 saved. The agent later reused that working copy/paste method for Invoice Close, then saved again at action 173. This was a successful recovery from an editing mistake.

![Populated Invoice Close during the genuine attempt](figures/codex-close-02-populated-close.png)

The saved workbook reveals failures that a populated table alone would conceal:

- **Relative cutoff references moved during filling.** The original Reason formula used `Brief::B2` without fixing its row. Saved later rows refer to `Brief::B3`, `Brief::B4`, and subsequent cells containing instructions rather than the reporting date. A $282.22 future receipt and a $182.06 future credit were treated as current. Payments and credits against a future invoice were also applied incorrectly. Late corrections changed only the first Reason cell to a literal January 1 boundary; the other rows retained their shifted references.
- **Formula presence did not establish reuse.** Required formula coverage was 100%, but Invoice Close's inclusion and days-past-due formulas embedded `DATE(2026,12,31)`. They did not follow the reporting-date cell under mutation. Amount, cutoff, allocation and source-order probes each exposed remaining errors; the reuse criterion scored 0.41689617.
- **Blank lookup results were misclassified.** The saved helper returned numeric zero for an absent invoice reference. The classifier checked for an empty string, so `P:ROW-2011` became `UNKNOWN_INVOICE` instead of `NO_INVOICE`. Its cash remained unapplied, but the exception reason was wrong.
- **Reconciliation and native reports remained incomplete.** The saved Close Residual was $129.92 rather than zero. Neither native pivot was present, so construction, saved results and refresh behavior earned no report credit. Evaluation did not build reports or repair the workbook.

The current grader also compares aging labels exactly. ASCII hyphens in `1-30`, `31-60` and `61-90` lost label credit against the published en-dash categories, and `Closed` differed from `Outside Close`. Part of the aging penalty is therefore typographic rather than a different aging calculation; accepting equivalent typography is a useful future grader improvement. The retained result has not been rescored.

| Reward group | Earned contribution | Available |
|---|---:|---:|
| Financial accuracy | 0.39925000 | 0.50 |
| Reuse under changed inputs | 0.10422404 | 0.25 |
| Native pivot behavior | 0.00000000 | 0.25 |
| Total, with passing interaction audit | **0.50347404** | **1.00** |

During late formula edits, Numbers displayed “Updating spreadsheet…” with an unfinished editor. The agent tried waits and Return; later captures show the dialog cleared and selection resumed. The cause of this delay is not established. It consumed budget but was not a terminal application failure in this attempt. The final analysis uses the saved native formulas, not unfinished expressions visible during that delay.

The run completed 250 actions: 239 native-input calls and 11 waits. It ended at the action limit and then called `finish`. Recorded interaction/termination time was 3,603.5 seconds; reset took 90.8 seconds and independent evaluation 178.0 seconds. There were no stale-action refusals or unfinished input calls. The monitor counted 7,076 keyboard and 499 mouse events. All 1,324 frames were retained, the FFV1 recording fully decoded, the audit chain verified, and cleanup released the worker. The largest capture gap was 20.8 seconds, so the recording is sampled evidence rather than continuous coverage.

This trajectory shows both recovery and incomplete verification: the agent overcame a lengthy fill operation and corrected the draft's raw-import cash aggregation, yet did not validate copied references across rows, maintain reporting-date dependence, or complete native reports before its budget ended. It is one diagnostic attempt, not a model ranking or success-rate estimate.
