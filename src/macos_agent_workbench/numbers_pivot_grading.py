"""Native pivot definitions and displayed cell comparisons, independent of UI layout styling."""
from __future__ import annotations

from collections import defaultdict

from .graders.receivables_close import average, cents, numeric, outputs
from .receivables_close import accounting, probes

REPORTS = {
    "aging": {"sheet": "Aging Report", "source": "Invoice Close", "row": "Customer ID",
              "column": "Aging Bucket", "values": {("Positive Balance", "sum")}},
    "exceptions": {"sheet": "Exception Report", "source": "Exceptions", "row": "Reason",
                   "column": "Customer ID", "values": {("Source Key", "count_all"),
                                                         ("Review Amount", "sum")}},
}


def column_name(field):
    source = field.get("source_column") or {}
    headers = source.get("headers") or []
    return headers[-1] if headers else None


def valid_category(value):
    return (isinstance(value, str) and bool(value)) or numeric(value)


def definition_checks(record, kind):
    required = REPORTS[kind]
    if not record or not record.get("native_pivot_flag") or not record.get("has_pivot_owner"):
        return {"native_identity": False}
    source = record.get("source") or {}
    filters = [v for k, v in record.get("filter_archives", {}).items()
               if k.startswith("pivot_source_cache.")]
    return {
        "native_identity": True,
        "source_binding": record.get("source_resolved") and source.get("name") == required["source"],
        "whole_table": source.get("coverage") == "whole_table",
        "row_dimension": [column_name(x) for x in record.get("rows", [])] == [required["row"]]
                         and all(x["raw"].get("grouping_type") == 0 for x in record.get("rows", [])),
        "column_dimension": [column_name(x) for x in record.get("columns", [])] == [required["column"]]
                            and all(x["raw"].get("grouping_type") == 0 for x in record.get("columns", [])),
        "aggregations": (len(record.get("values", [])) == len(required["values"])
                         and {(column_name(x), x.get("aggregation")) for x in record.get("values", [])}
                         == required["values"]
                         and all(x.get("show_as_type") == 0 for x in record.get("values", []))),
        "measure_columns": record.get("pivot_owner_raw", {}).get("flattening_dimension") == 1,
        "grand_totals": record.get("grand_totals") == {"rows": True, "columns": True},
        "source_filter": any(x.get("is_enabled") and x.get("filter_rules") for x in filters),
    }


def report_record(structure, kind):
    candidates = [x for x in structure.get("tables", [])
                  if x.get("sheet") == REPORTS[kind]["sheet"] and x.get("native_pivot_flag")]
    if len(candidates) == 1:
        return candidates[0]
    valid = [x for x in candidates if all(definition_checks(x, kind).values())]
    return valid[0] if len(valid) == 1 else None


def semantic_definition(record):
    """Refresh may change cache, IDs for revisions and totals, never these settings."""
    return {k: record.get(k) for k in ["table_uuid", "source", "rows", "columns", "values", "grand_totals"]} | {
        "source_filters": {k: v for k, v in record.get("filter_archives", {}).items()
                           if k.startswith("pivot_source_cache.") and v.get("is_enabled")}}


def displayed_cells(snapshot, record):
    if not record or record.get("visibility_resolved") is False:
        return {}
    matches = [t for s in snapshot.get("sheets", []) if s["name"] == record["sheet"]
               for t in s["tables"] if t["name"] == record["name"]]
    if len(matches) != 1:
        return {}
    matrix = matches[0].get("values", [])
    measures = [(column_name(x), x.get("aggregation")) for x in record.get("values", [])]
    # Report contract fixes one row field, one column field, and measures in
    # columns. Category ordering and native custom measure labels remain free.
    if len(matrix) < 3 or not measures or record.get("header_rows") != 2:
        return {}
    top = matrix[0]
    category, columns = None, []
    for index in range(1, len(top)):
        if top[index] is not None and top[index] != "":
            category = top[index]
        if not valid_category(category):
            return {}
        columns.append((category, measures[(index - 1) % len(measures)]))
    out = {}
    hidden_rows = set(record.get("hidden_rows", []))
    hidden_columns = {(x["category"], x["measure_index"]) for x in record.get("hidden_columns", [])}
    for row in matrix[2:]:
        if len(row) != len(top) or not valid_category(row[0]):
            return {}
        if row[0] in hidden_rows:
            continue
        for index, (category, measure) in enumerate(columns, 1):
            if (category, (index - 1) % len(measures)) in hidden_columns:
                continue
            key = (row[0], category, *measure)
            if key in out:
                return {}
            out[key] = row[index]
    return out


def expected_cells(source, kind, appended=None):
    reference = accounting(source)
    cells = {}
    if kind == "aging":
        for (row, column), value in reference["aging_pivot"].items():
            cells[row, column, "Positive Balance", "sum"] = value
    else:
        for (row, column), value in reference["exception_pivot"].items():
            cells[row, column, "Source Key", "count_all"] = value["count"]
            cells[row, column, "Review Amount", "sum"] = value["amount"]
    for row in appended or []:
        if kind == "aging" and row["Positive Balance"] > 0:
            cells[row["Customer ID"], row["Aging Bucket"], "Positive Balance", "sum"] = cents(row["Positive Balance"])
        elif kind == "exceptions" and row["Needs Review"] > 0:
            cells[row["Reason"], row["Customer ID"], "Source Key", "count_all"] = 1
            cells[row["Reason"], row["Customer ID"], "Review Amount", "sum"] = cents(row["Review Amount"])
    return with_totals(cells)


def with_totals(cells):
    totals = defaultdict(int)
    for (row, column, name, aggregation), value in cells.items():
        totals[row, "Grand Total", name, aggregation] += value
        totals["Grand Total", column, name, aggregation] += value
        totals["Grand Total", "Grand Total", name, aggregation] += value
    return cells | dict(totals)


def source_cells(snapshot, kind, appended=None):
    """Expected native aggregation of the submitted derived table.

    Financial correctness is scored independently. A faithfully constructed
    report should not lose construction credit again for a bad invoice formula.
    """
    report = REPORTS[kind]
    records = list(outputs(snapshot)[report["source"]].values()) + list(appended or [])
    cells = defaultdict(int)
    for row in records:
        eligible = row.get("Positive Balance" if kind == "aging" else "Needs Review")
        if not numeric(eligible) or eligible <= 0:
            continue
        row_key, column_key = row.get(report["row"]), row.get(report["column"])
        if not valid_category(row_key) or not valid_category(column_key):
            raise ValueError("Nonnumeric or missing report source category")
        if kind == "aging":
            amount = cents(row.get("Positive Balance"))
            if amount is None:
                raise ValueError("Invalid pivot amount")
            cells[row_key, column_key, "Positive Balance", "sum"] += amount
        else:
            amount = cents(row.get("Review Amount"))
            if amount is None:
                raise ValueError("Invalid pivot amount")
            cells[row_key, column_key, "Source Key", "count_all"] += 1
            cells[row_key, column_key, "Review Amount", "sum"] += amount
    return with_totals(dict(cells))


def eligible_dimensions(actual, wanted):
    rows = {x[0] for x in wanted}
    columns = {x[1] for x in wanted}
    return bool(actual) and all(x[0] in rows and x[1] in columns for x in actual)


def cell_score(actual, wanted, previous=None):
    groups = defaultdict(list)
    for key in wanted.keys() | actual.keys() | (previous or {}).keys():
        target = wanted.get(key, 0)
        if previous is not None and target == previous.get(key, 0):
            continue
        value = actual.get(key)
        converted = (0 if value is None else cents(value) if key[-1] == "sum"
                     else value if numeric(value) else None)
        # Empty combinations are allowed, but carry no easy credit. Incorrect
        # nonzero values and unexpected labels are still counted as failures.
        if not target and converted == 0 and key not in wanted and previous is None:
            continue
        category = ("grand_total" if key[:2] == ("Grand Total", "Grand Total")
                    else "column_totals" if key[0] == "Grand Total"
                    else "row_totals" if key[1] == "Grand Total" else "cells")
        groups[category].append(converted == target)
    return average(average(values) for values in groups.values())


def saved_scores(source, snapshot, structure):
    result = {}
    for kind in REPORTS:
        record = report_record(structure, kind)
        checks = definition_checks(record, kind)
        actual = displayed_cells(snapshot, record)
        try:
            wanted = source_cells(snapshot, kind)
        except (KeyError, TypeError, ValueError) as error:
            checks["eligible_dimensions"] = False
            result[kind] = {"definition_checks": checks, "definition_score": average(checks.values()),
                            "saved_score": 0.0, "financial_display_score": 0.0,
                            "source_aggregation_error": str(error)}
            continue
        checks["eligible_dimensions"] = eligible_dimensions(actual, wanted)
        result[kind] = {"definition_checks": checks, "definition_score": average(checks.values()),
                        "saved_score": cell_score(actual, wanted),
                        "financial_display_score": cell_score(actual, expected_cells(source, kind))}
    return result


def pivot_components(source, evidence):
    baseline = evidence["baseline"]
    result = saved_scores(source, baseline, evidence["baseline_structure"])
    for kind in REPORTS:
        if result[kind].get("source_aggregation_error"):
            result[kind].update(probe_scores={}, sentinel_score=0.0, refresh_score=0.0)
            continue
        previous = source_cells(baseline, kind)
        trials = {}
        for name, _ in probes(source):
            snapshot = evidence.get("probes", {}).get(name)
            if not snapshot:
                trials[name] = 0.0
                continue
            structure = evidence.get("probe_structures", {}).get(name, {})
            record = report_record(structure, kind)
            actual = displayed_cells(snapshot, record)
            try:
                wanted = source_cells(snapshot, kind)
            except (KeyError, TypeError, ValueError):
                trials[name] = 0.0
                continue
            changed = any(wanted.get(key, 0) != previous.get(key, 0)
                          for key in wanted.keys() | previous.keys())
            trials[name] = (cell_score(actual, wanted, previous if changed else None)
                            * eligible_dimensions(actual, wanted))
        sentinel = evidence.get("sentinels", {}).get(kind, {})
        if sentinel.get("snapshot"):
            record = report_record(sentinel["structure"], kind)
            actual = displayed_cells(sentinel["snapshot"], record)
            wanted = source_cells(baseline, kind, sentinel["rows"])
            sentinel_score = cell_score(actual, wanted, previous) * eligible_dimensions(actual, wanted)
        else:
            sentinel_score = 0.0
        result[kind].update(probe_scores=trials, sentinel_score=sentinel_score,
                            refresh_score=average([average(trials.values()), sentinel_score]))
    return result
