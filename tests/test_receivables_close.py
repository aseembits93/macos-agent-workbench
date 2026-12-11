from copy import deepcopy

import pytest

from macos_agent_workbench.receivables_close import BUCKETS, accounting, instance, probes


def worked_source():
    return {"reporting_date": "2026-11-30", "customers": [], "invoices": [
        {"invoice_id": "A1", "customer_id": "A", "issued": "2026-10-01",
         "due": "2026-10-31", "amount_cents": 100000},
        {"invoice_id": "A2", "customer_id": "A", "issued": "2026-11-01",
         "due": "2026-11-30", "amount_cents": 60000},
        {"invoice_id": "B1", "customer_id": "B", "issued": "2026-10-01",
         "due": "2026-10-30", "amount_cents": 80000}], "payments": [
        {"source_row_id": "01", "event_id": "E1", "date": "2026-11-30",
         "customer_id": "A", "invoice_id": "A1", "amount_cents": 30000},
        {"source_row_id": "09", "event_id": "E1", "date": "2026-11-30",
         "customer_id": "A", "invoice_id": "A1", "amount_cents": 30000},
        {"source_row_id": "02", "event_id": "E2", "date": "2026-11-01",
         "customer_id": "A", "invoice_id": "A1", "amount_cents": 10000},
        {"source_row_id": "03", "event_id": "E3", "date": "2026-11-01",
         "customer_id": "A", "invoice_id": "A2", "amount_cents": 80000},
        {"source_row_id": "04", "event_id": "E4", "date": "2026-12-01",
         "customer_id": "B", "invoice_id": "B1", "amount_cents": 80000},
        {"source_row_id": "05", "event_id": "E5", "date": "2026-11-01",
         "customer_id": "A", "invoice_id": "", "amount_cents": 25000},
        {"source_row_id": "06", "event_id": "E6", "date": "2026-11-01",
         "customer_id": "A", "invoice_id": "B1", "amount_cents": 10000}], "credits": [
        {"credit_id": "C1", "customer_id": "B", "invoice_id": "B1",
         "date": "2026-11-30", "amount_cents": 20000},
        {"credit_id": "C2", "customer_id": "A", "invoice_id": "A1",
         "date": "2026-12-01", "amount_cents": 10000}]}


def test_independently_worked_accounting_example():
    actual = accounting(worked_source())
    assert actual["Controls"] == {
        "Recognized Cash": 155000, "Applied Cash": 120000, "Unapplied Cash": 35000,
        "Eligible Gross": 240000, "Credits": 20000, "Signed Balance": 100000,
        "Positive Balance": 120000, "Credit Balance": 20000,
        "Review Count": 3, "Review Amount": 65000,
        "Cash Residual": 0, "Close Residual": 0, "Aging Residual": 0}
    assert actual["Invoice Close"]["A1"]["Aging Bucket"] == "1–30"
    assert actual["Invoice Close"]["B1"]["Aging Bucket"] == "31–60"
    assert actual["Invoice Close"]["A2"]["Signed Balance"] == -20000
    assert actual["aging_pivot"] == {("A", "1–30"): 60000, ("B", "31–60"): 60000}
    assert actual["exception_pivot"] == {
        ("DUPLICATE", "A"): {"count": 1, "amount": 30000},
        ("NO_INVOICE", "A"): {"count": 1, "amount": 25000},
        ("CUSTOMER_MISMATCH", "A"): {"count": 1, "amount": 10000}}


def test_canonical_identity_not_import_order_and_conflicts_rejected():
    source = worked_source()
    wanted = accounting(source)
    source["payments"].reverse()
    assert accounting(source) == wanted
    source["payments"][-1]["amount_cents"] += 1
    with pytest.raises(ValueError, match="Conflicting"):
        accounting(source)


@pytest.mark.parametrize("ident,count", [("close-01", 12), ("close-02", 14), ("close-03", 16)])
def test_three_deterministic_starts_cover_material_categories(ident, count):
    source = instance(ident)
    assert source == instance(ident)
    assert len(source["invoices"]) == count
    assert len({x["name"] for x in source["customers"]}) < len(source["customers"])
    result = accounting(source)
    assert set(BUCKETS) <= {x[1] for x in result["aging_pivot"]}
    assert {"DUPLICATE", "NO_INVOICE", "UNKNOWN_INVOICE", "CUSTOMER_MISMATCH",
            "FUTURE_INVOICE", "APPLIED", "CREDIT_APPLIED", "FUTURE"} == {
                x["Reason"] for x in result["Exceptions"].values()}
    controls = result["Controls"]
    assert all(controls[x] == 0 for x in ["Cash Residual", "Close Residual", "Aging Residual"])
    assert controls["Credit Balance"] == 12345
    assert sum(result["aging_pivot"].values()) == controls["Positive Balance"]
    assert sum(x["count"] for x in result["exception_pivot"].values()) == controls["Review Count"]
    assert sum(x["amount"] for x in result["exception_pivot"].values()) == controls["Review Amount"]
    for name, modified in probes(source):
        changed = accounting(modified)
        assert (changed == result) is (name == "source_order")
    assert accounting(dict(probes(source))["cutoff"])["Controls"]["Eligible Gross"] > controls["Eligible Gross"]


def test_duplicate_precedes_future_and_invalid_credit_is_not_cash():
    source = deepcopy(worked_source())
    for row in source["payments"]:
        if row["event_id"] == "E1":
            row["date"] = "2026-12-01"
    source["credits"][0]["customer_id"] = "A"
    actual = accounting(source)
    assert actual["Exceptions"]["P:09"]["Reason"] == "DUPLICATE"
    assert actual["Exceptions"]["P:01"]["Reason"] == "FUTURE"
    assert actual["Exceptions"]["C:C1"]["Reason"] == "CUSTOMER_MISMATCH"
    assert actual["Exceptions"]["C:C1"]["Recognized Cash"] == 0
    assert actual["Exceptions"]["C:C1"]["Recognized Credit"] == 0
