"""Hand-written oracle of the month-end foreign-currency revaluation and the deferrals (rangka-apps#167,
docs/fx-and-deferrals.md), read by tests/day_one_fx_deferrals.py and by the books check of tests/day_one_accounting.py.
Plain Python from the documents' own fields, never from the .rk files: a deferred row's share, a schedule's month,
a revaluation line's value."""
import math


def rha(x):
    """round() of the kernel's CEL: half away from zero."""
    return int(math.floor(abs(x) + 0.5)) * (1 if x >= 0 else -1)


def foreign(doc):
    return (doc.get("currency") or "IDR") != "IDR"


def weight(doc, row):
    """A row's weight in its document: its foreign amount on a foreign-currency document, else its rupiah amount."""
    return float(row.get("amount_fx") or 0) if foreign(doc) else float(row.get("amount") or 0)


def row_share(amount, doc, row):
    """The share of `amount` that belongs to `row`, in proportion of the row's weight, rounded per row."""
    total = sum(weight(doc, y) for y in doc.get("items") or [])
    return rha(amount * weight(doc, row) / total) if total else 0


def invoice_deferred(inv):
    """{row idx: the revenue it defers} of a regular invoice: each row with defer_months > 0 takes its share of the
    revenue net of the header discount."""
    if inv.get("kind") != "regular":
        return {}
    base = inv["subtotal"] - inv["discount_amount"]
    out = {}
    for r in inv.get("items") or []:
        if (r.get("defer_months") or 0) > 0:
            s = row_share(base, inv, r)
            if s > 0:
                out[r["idx"]] = s
    return out


def bill_deferred(bill, kind):
    """{row idx: the cost it defers} of a bill booked as an expense (kind: what the bill pays for)."""
    if kind != "expense":
        return {}
    out = {}
    for r in bill.get("items") or []:
        if (r.get("defer_months") or 0) > 0:
            s = row_share(bill["dpp"], bill, r)
            if s > 0:
                out[r["idx"]] = s
    return out


def recognised_after(total, months, k):
    """What a schedule has recognised in all after k of its months: round(total x k / months), all of it at the last."""
    return total if k >= months else rha(total * k / months)


def month_index(iso):
    return int(iso[:4]) * 12 + int(iso[5:7]) - 1


def months_due(start, months, period):
    """The schedule's months recognised once the month of `period` is (first-of-month dates)."""
    return min(months, month_index(period) - month_index(start) + 1)


def reval_line(kind, book, book_rate, closing):
    """(revalued, adjustment, gain) of a revaluation line: the rupiah value at the month-end rate, its change, and the
    profit (+) or loss (-) it means (a payable that grows is a loss)."""
    revalued = rha(book * closing / book_rate) if book_rate > 0 else 0
    adj = revalued - book
    return revalued, adj, (-adj if kind == "payable" else adj)


def reval_gl_effect(line):
    """The signed amount a revaluation line books on its own account on the last day of the month (lines 1); 4-9500
    takes the opposite, and both are reversed on the 1st of the next month."""
    return -line["adjustment"] if line["kind"] == "payable" else line["adjustment"]
