"""Financial projection only. Never alter the receipt rendered to the employee."""

import re
from app.core.family_rules import to_english_digits

TOTAL = "جمع اقساط وام"
COLUMNS = ("نام وام", "مبلغ قسط", "مانده")


def money(value):
    text = to_english_digits(str(value)).strip()
    if re.fullmatch(r"[0-9]{1,3}([,٬،٫])[0-9]{3}(?:\1[0-9]{3})*", text):
        text = re.sub("[,٬،٫]", "", text)
    if not re.fullmatch(r"[0-9]{1,18}", text):
        return None
    return int(text)


def excel_table(sheet, start, end, ranges):
    """Read the three SSRS columns before the generic display parser flattens them."""
    bands = [(a, b) for a, b, name in ranges if name == "وام"]
    if len(bands) != 1:
        return None
    a, b = bands[0]

    def cells(r):
        return {
            c: str(v).strip()
            for c in range(a, b + 1)
            if (v := sheet.cell(r, c).value) is not None and str(v).strip()
        }

    cols = None
    rows = []
    for r in range(start, end + 1):
        line = cells(r)
        if TOTAL in line.values():
            values = [v for v in line.values() if v != TOTAL]
            if not values and r < end:
                values = list(cells(r + 1).values())
            if not rows and not values:
                return None
            return rows, values
        if not line:
            continue
        if set(COLUMNS) <= set(line.values()) and len(line) == 3 and cols is None:
            cols = {v: c for c, v in line.items()}
        elif cols and set(line) == set(cols.values()):
            rows.append([line[cols[k]] for k in COLUMNS])
        else:
            return [None], []
    return (rows, []) if cols or rows else None


def evidence(fields, table=None):
    from app.core.loan_rules import payslip_month

    period = payslip_month(fields)
    info = [r for r in fields if not r.get("section")]
    if any(sum(word in str(r.get("label")) for r in info) > 1 for word in ("سال", "ماه")):
        period = None
    if table is None:
        flat = [r for r in fields if r.get("section") == "وام"]
        totals = [r["value"] for r in fields if r.get("label") == TOTAL]
        rows = []
        for i in range(0, len(flat), 3):
            block = {r["label"]: r["value"] for r in flat[i : i + 3]}
            rows.append([block[k] for k in COLUMNS] if set(block) == set(COLUMNS) else None)
    else:
        rows, totals = table
    total = money(totals[0]) if len(totals) == 1 else None
    data = {"month": period, "total": total, "rows": []}

    def finish(state):
        return dict(data, state=state)

    if not rows and (not totals or total == 0):
        return finish("empty")
    for row in rows:
        if not row:
            return finish("format")
        name, amount, balance = row
        amount, balance = money(amount), money(balance)
        if not amount or balance is None:
            return finish("number")
        data["rows"].append([amount, balance])
    if not period:
        return finish("period")
    if not rows or total != sum(x[0] for x in data["rows"]):
        return finish("total")
    return finish("ready")


def project(item):
    try:
        return evidence(item.fields, item.loan_table)
    except Exception:
        return {"state": "format", "rows": [], "month": None, "total": None}
