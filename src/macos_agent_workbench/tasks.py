from __future__ import annotations

import random
from dataclasses import asdict, dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class Task:
    task_id: str
    instance_id: str
    application: str
    instruction: str
    deliverables: tuple[str, ...]
    source: dict


def numbers_instance(instance_id: str) -> dict:
    if instance_id not in {f"ar-{i:02d}" for i in range(1, 7)}:
        raise ValueError("Numbers instance must be ar-01 through ar-06")
    seed = int(instance_id[-2:])
    rng = random.Random(7000 + seed)
    cutoff = date(2026, seed + 1, 1) - timedelta(days=1)
    customers = ["Alder Studio", "Cedar Books", "Juniper Supply", "Marlow Design"][:3 + seed % 2]
    invoices, payments = [], []
    for i in range(8 + (seed - 1) * 8 // 5):
        invoice_id = f"NS-{seed}{i + 1:03d}"
        amount = rng.randrange(15000, 95000, 100)
        due = cutoff + timedelta(days=[-28, -8, 0, 12][i % 4])
        invoices.append({"invoice_id": invoice_id, "customer": customers[i % len(customers)],
                         "issued": (due - timedelta(days=30)).isoformat(),
                         "due": due.isoformat(), "amount_cents": amount})
        # Every instance includes no payment, full, split, and future-only payments.
        mode = i % 4
        entries = [] if mode == 0 else (
            [(amount, -3)] if mode == 1 else
            [(amount // 4, -12), (amount // 4, 0), (amount // 4, 5)] if mode == 2 else
            [(amount // 2, 9)])
        for n, (value, days) in enumerate(entries):
            payments.append({"payment_id": f"PAY-{seed}{i + 1:03d}-{n + 1}",
                             "invoice_id": invoice_id,
                             "date": (cutoff + timedelta(days=days)).isoformat(),
                             "amount_cents": value})
    rng.shuffle(invoices)
    rng.shuffle(payments)
    rng.shuffle(customers)
    return {"reporting_date": cutoff.isoformat(), "invoices": invoices,
            "payments": payments, "customers": customers}


def get_task(task_id: str, instance_id: str) -> Task:
    if task_id == "receivables-close":
        from .receivables_close import instance, instruction
        source = instance(instance_id)
        return Task(task_id, instance_id, "com.apple.Numbers", instruction(source) + GUI_RULES,
                    ("month-end-close.numbers",), source)
    if task_id == "campaign" and instance_id in {"release-01", "release-02"}:
        from .campaign_release import deliverables, instruction, specification
        spec = specification(instance_id)
        return Task(task_id, instance_id, spec["application"], instruction(spec) + "\n" + GUI_RULES,
                    deliverables(spec), spec)
    if task_id == "receivables":
        source = numbers_instance(instance_id)
        instruction = (
            f"Complete the Northstar receivables close as of {source['reporting_date']}. "
            "The workbook is open. Instructions, Invoices, Payments, and Customer Summary "
            "sheets contain all source records. Use formulas to reconcile payments by invoice "
            "ID, including payments on the reporting date and excluding later payments. "
            "Fill Paid, Outstanding, and Overdue for every invoice. Overdue is Yes only when "
            "Due precedes the reporting date and Outstanding is positive; otherwise No. "
            "Fill Invoiced, Paid, Outstanding, and Overdue Balance per customer using formulas. "
            "Preserve all source records and the reporting date. Save the finished workbook "
            "as /Users/agent/Desktop/output/receivables-close.numbers. "
        )
        return Task(task_id, instance_id, "com.apple.Numbers", instruction + GUI_RULES,
                    ("receivables-close.numbers",), source)
    if task_id == "campaign" and instance_id == "winter-01":
        instruction = (
            "Repair the open Northstar Coffee campaign. Change the editable headline to "
            "WINTER WEEKEND and the editable offer to 20% OFF, preserving typography and "
            "placement. Show Midnight and hide Sunrise. Remove the visible draft overlay "
            "(hiding or deleting it is fine). Position the entire offer badge 48 pixels from "
            "both the top and right canvas edges. Preserve the background, logo, product "
            "artwork, and 1200×1200 canvas. Save editable winter-release.xcf and export a "
            "matching winter-release.png in /Users/agent/Desktop/output/. "
        )
        return Task(task_id, instance_id, "org.gimp.gimp", instruction + GUI_RULES,
                    ("winter-release.xcf", "winter-release.png"), {"canvas": [1200, 1200]})
    raise ValueError("Unknown task or instance")


GUI_RULES = (
    "Use only mouse and keyboard interaction with the task application and its native "
    "dialogs. Formulas and native editing commands are allowed. Do not use terminals, "
    "scripts, macros, application/developer consoles, plug-ins, or other applications. "
    "Only saved deliverables are graded. Call finish after saving."
)


def manifest() -> list[dict]:
    return [asdict(get_task("receivables-close", f"close-{i:02d}")) for i in range(1, 4)] + [
        asdict(get_task("campaign", "release-02"))]

