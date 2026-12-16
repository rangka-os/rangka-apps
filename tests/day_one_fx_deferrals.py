"""Day-one scenarios of the month-end foreign currency and deferrals of module accounting (rangka-apps#167,
docs/fx-and-deferrals.md).

Loaded by tests/day_one.py (bind() hands over its helpers): `python3 tests/day_one.py --site demo-jasa --only fx_revaluation` (or `--only deferrals`).
Every amount is worked out by hand in tests/fx_deferrals_oracle.py from the documents, never read back from the books.

demo-jasa (PKP, modules currency, invoicing, procurement, payments, accounting), in euro so the site's own dollar
documents stay out of it: a currency added in the app (named CUR-nnn, matched by its code), Kurs of 31 October,
28 November and 5 December. An invoice of 12 October at 16.800, a bill of 20 October at 16.900 and 300 euro received
on 25 October at 16.700, left in the bank. Revaluasi valas October at 17.000: the receivable, the payable and the
money each revalued on 31 October, reversed on 1 November (the acceptance of the issue). The invoice paid on
3 December; Revaluasi valas November (at 16.500, the Kurs of 28 November, not the later one) still sees it open at
month end. Guards: a draft gone stale, a second revaluation of a month, a cancel that reverses all lines on their own
dates, a role without access.
Deferrals in rupiah: a 12-month maintenance contract of Rp 10.000.000 invoiced on 10 December 2025 by the sales
manager (with a line recognised at once), a year's rent of Rp 24.000.000 billed on 5 December 2025 from January 2026
by the purchasing manager. Pengakuan bulanan by finance: December 2025, February 2026 catching up January, March to
October, November drafted by the scheduled flow: the contract recognised in full (833.333 or 833.334 a month, the
last one taking the rest), the rent 2.000.000 a month with December 2026 left. Guards: the document rules, a stale
draft, only the latest run cancels, one run per month, no run for the current month, a document whose deferral was
recognised cannot be cancelled while one not recognised yet can.
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fx_deferrals_oracle as O  # noqa: E402

H = {}
_ALL = {"read", "create", "write", "delete", "submit", "cancel", "amend", "export", "print"}
_SCHED = {"read", "create", "write", "export", "print"}
# the permission matrix rows of the new accounting models (every site with module accounting checks them)
MATRIX = {
    "fx_revaluation": {"finance_manager": _ALL - {"amend"}, "head_office": {"read", "export", "print"}},
    "deferral_run": {"finance_manager": _ALL - {"amend"}, "head_office": _ALL - {"amend"}},
    "deferral_schedule": {"finance_manager": _SCHED, "head_office": _SCHED, "sales_manager": {"read", "create", "write"},
                          "purchasing_manager": {"read", "create", "write"}},
    "accounting_guard": {r: {"create"} for r in ("finance_manager", "head_office", "sales_manager", "purchasing_manager")},  # never stored
}


def bind(m):
    for k in ("ok", "fail", "gap", "check", "eq", "CTX", "Api", "denied", "services"):
        H[k] = getattr(m, k)
    globals().update(H)
    m.MATRIX.update(MATRIX)


def rec(x):
    return (x or {}).get("record", x) or {}


def rules(resp):
    return [e.get("rule") for e in (resp or {}).get("errors", [])] if isinstance(resp, dict) else []


def submit(cl, model, name, force=False):
    st, resp = cl.verb(model, name, "submit", {"force": True} if force else None)
    return st, rec(resp) if st == 200 else resp


def cancel(cl, model, name):
    st, resp = cl.verb(model, name, "cancel")
    return st, rec(resp) if st == 200 else resp


def lines_of(cl, model, name, entry=None):
    w = f"voucher_type == '{model}' && voucher == '{name}'" + (f" && entry == '{entry}'" if entry else "")
    return cl.list("gl_entry", filter=w, limit=500)


def by(lines, *keys):
    out = {}
    for r in lines:
        k = tuple(r[x] for x in keys) if len(keys) > 1 else r[keys[0]]
        out[k] = out.get(k, 0) + r["amount"]
    return {k: v for k, v in out.items() if v != 0}


def made(cl, model, body, label, force=False):
    """Create and submit; the submitted record, or {} after a fail."""
    st, d = cl.create(model, body)
    if not check(f"{label}: draft -> 201", st == 201, (st, d)):
        return {}
    st, r = submit(cl, model, rec(d)["name"], force)
    if not check(f"{label}: submitted -> 200", st == 200 and r.get("docstatus") == 1, (st, r)):
        return {}
    return cl.get(model, r["name"])


# ---------- revaluation

EUR = {}


def scenario_fx_revaluation(api):
    """Revaluasi valas October and November in euro (see the module docstring)."""
    fm, sm = CTX.get("fm"), CTX.get("sm")
    if not (fm and sm):
        fail("fx revaluation: members", CTX.get("login_error", "finance or sales manager missing"))
        return
    st, cur = api.create("currency", {"code": "EUR", "currency_name": "Euro", "symbol": "€"})
    check("EUR added in the app (its record is CUR-nnn, its code EUR)", st == 201 and rec(cur)["name"] != "EUR", (st, cur))
    for day, r in (("2026-10-31", 17000), ("2026-11-28", 16500), ("2026-12-05", 18000)):
        st, x = fm.create("exchange_rate", {"currency": rec(cur).get("name"), "rate_date": day, "rate": r})
        check(f"Kurs EUR {day} = {r}", st == 201, (st, x))
    ndt = services(api)[0]["name"]
    eur = lambda kurs: {"currency": "EUR", "exchange_rate": kurs}
    a = made(api, "sales_invoice", dict(eur(16800), customer="CUST-0001", posting_date="2026-10-12",
                                        items=[{"item": ndt, "qty": 1, "rate_fx": 1000}]), "EUR invoice 12 Oct at 16.800", force=True)
    b = made(api, "vendor_bill", dict(eur(16900), vendor="VND-0001", bill_no="EUR-1", bill_date="2026-10-20", posting="expense",
                                      items=[{"item": "BRG-0004", "qty": 1, "rate": 0, "rate_fx": 500}]), "EUR bill 20 Oct at 16.900", force=True)
    p1 = made(api, "payment", dict(eur(16700), direction="receive", customer="CUST-0001", payment_date="2026-10-25", method="transfer",
                                   amount_fx=300, amount=5_010_000), "300 euro received 25 Oct at 16.700, kept in the bank", force=True)
    if not (a and b and p1):
        return
    EUR.update(a=a, b=b)
    book_a, book_b = a["amount_due"], b["amount_due"]

    st, resp = sm.create("fx_revaluation", {"period": "2026-10-01"})
    check("a sales manager cannot make a Revaluasi valas -> 403", denied(st, resp), (st, resp))
    st, r1 = fm.create("fx_revaluation", {"period": "2026-10-01"})
    if not check("Revaluasi valas October drafted by finance -> 201", st == 201, (st, r1)):
        return
    r1 = rec(r1)
    eq("October: journal on the last day, reversed on the 1st", (r1.get("posting_date"), r1.get("reversal_date")), ("2026-10-31", "2026-11-01"))
    got = {(l["kind"], l.get("document") or l.get("cash_account")): l for l in r1.get("lines") or [] if l["currency"] == "EUR"}
    want = {
        ("receivable", a["name"]): (book_a, 16800, 17000, "CUST-0001"),
        ("payable", b["name"]): (book_b, 16900, 17000, "VND-0001"),
        ("bank", "11200"): (5_010_000, 16700, 17000, ""),
    }
    eq("October: the euro balances listed (the invoice, the bill, the money in the bank)", sorted(got), sorted(want))
    total = 0
    for key, (bk, br, cr, party) in want.items():
        line = got.get(key) or {}
        rv, adj, gain = O.reval_line(key[0], bk, br, cr)
        total += gain
        eq(f"October {key[0]}: book {bk:,} at {br} -> {rv:,} at {cr} (Kurs of 31 Oct), gain {gain:,}",
           (line.get("book_value"), float(line.get("book_rate") or 0), float(line.get("closing_rate") or 0), line.get("revalued"),
            line.get("adjustment"), line.get("gain"), line.get("party") or ""), (bk, br, cr, rv, adj, gain, party))
    eq("October: 300 euro held, from the payment", float((got.get(("bank", "11200")) or {}).get("amount_fx") or 0), 300.0)
    eq("October: the invoice's foreign amount is its book value at its own rate", float((got.get(("receivable", a["name"])) or {}).get("amount_fx") or 0),
       round(book_a / 16800, 2))
    st, s1 = submit(fm, "fx_revaluation", r1["name"])
    if not check("Revaluasi valas October submitted", st == 200, (st, s1)):
        return
    r1 = fm.get("fx_revaluation", s1["name"])
    eq("October: total unrealised gain = the lines'", r1.get("total_gain"), sum(l["gain"] for l in r1["lines"]))
    gl = lines_of(fm, "fx_revaluation", r1["name"])
    mine = {l["idx"]: l for l in r1["lines"]}
    eq("October journal: per line its account and 4-9500 on 31 Oct, the opposite on 1 Nov",
       by(gl, "posting_date", "account"),
       by([{"posting_date": d, "account": acc, "amount": amt} for l in r1["lines"] for d, acc, amt in (
           ("2026-10-31", l["account"], O.reval_gl_effect(l)), ("2026-10-31", "49500", -O.reval_gl_effect(l)),
           ("2026-11-01", l["account"], -O.reval_gl_effect(l)), ("2026-11-01", "49500", O.reval_gl_effect(l)))], "posting_date", "account"))
    eq("October: 4-9500 credits the gain on 31 Oct and takes it back on 1 Nov (the revaluation reverses at the next period start)",
       (by([x for x in gl if x["account"] == "49500"], "posting_date")), {k: v for k, v in {"2026-10-31": -r1["total_gain"], "2026-11-01": r1["total_gain"]}.items() if v})
    ar = [x for x in gl if x["account"] == "11300"]
    eq("October: the customer's receivable is worth its revalued amount on 31 Oct only",
       (sum(x["amount"] for x in ar if x["posting_date"] <= "2026-10-31"), sum(x["amount"] for x in ar)),
       (O.reval_line("receivable", book_a, 16800, 17000)[1], 0))
    eq("October: each journal line belongs to a revaluation line (party kept)", sorted({x["party"] or "" for x in gl}),
       sorted({l.get("party") or "" for l in mine.values()}))

    # the invoice is paid on 3 December, at 17.500: November's revaluation still sees it open on 30 November
    st, p2 = api.create("payment", dict(eur(17500), direction="receive", customer="CUST-0001", payment_date="2026-12-03",
                                        amount_fx=float(a["amount_due_fx"]), amount=O.rha(float(a["amount_due_fx"]) * 17500),
                                        allocations=[{"sales_invoice": a["name"], "amount": book_a}]))
    st, p2s = submit(api, "payment", rec(p2).get("name", "x"), True)
    check("the euro invoice paid on 3 December", st == 200 and api.get("sales_invoice", a["name"]).get("outstanding") == 0, (st, p2s))

    st, r2 = fm.create("fx_revaluation", {"period": "2026-11-01"})
    r2 = rec(r2)
    c = made(api, "sales_invoice", dict(eur(16600), customer="CUST-0001", posting_date="2026-11-20",
                                        items=[{"item": ndt, "qty": 2, "rate_fx": 250}]), "EUR invoice 20 Nov at 16.600 (after the draft)", force=True)
    st, resp = submit(fm, "fx_revaluation", r2.get("name", "x"))
    check("a draft made before an invoice of the month was submitted: refused 422 (reval_stale)", st == 422 and "reval_stale" in rules(resp), (st, resp))
    st, _ = fm.call("DELETE", f"/api/v1/r/fx_revaluation/{Api.q(r2.get('name', 'x'))}")
    check("the stale draft is deleted", st in (200, 204), st)
    st, r2 = fm.create("fx_revaluation", {"period": "2026-11-01"})
    r2 = rec(r2)
    got = {(l["kind"], l.get("document") or l.get("cash_account")): l for l in r2.get("lines") or [] if l["currency"] == "EUR"}
    want = {("receivable", a["name"]): (book_a, 16800), ("receivable", c.get("name")): (c.get("amount_due"), 16600),
            ("payable", b["name"]): (book_b, 16900), ("bank", "11200"): (5_010_000, 16700)}
    eq("November: the invoice paid on 3 December is still open on 30 November; the new one is in; the money held",
       sorted(got), sorted(want))
    for key, (bk, br) in want.items():
        line = got.get(key) or {}
        rv, adj, gain = O.reval_line(key[0], bk, br, 16500)
        eq(f"November {key[0]} {key[1]}: book {bk:,} -> {rv:,} at 16.500 (the Kurs of 28 Nov, not of 5 Dec)",
           (line.get("book_value"), float(line.get("closing_rate") or 0), line.get("revalued"), line.get("gain")), (bk, 16500.0, rv, gain))
    st, s2 = submit(fm, "fx_revaluation", r2.get("name", "x"))
    check("Revaluasi valas November submitted", st == 200, (st, s2))
    st, r3 = fm.create("fx_revaluation", {"period": "2026-11-01"})
    st, resp = submit(fm, "fx_revaluation", rec(r3).get("name", "x"))
    check("a second revaluation of November: refused 422 (reval_exists)", st == 422 and "reval_exists" in rules(resp), (st, resp))
    fm.call("DELETE", f"/api/v1/r/fx_revaluation/{Api.q(rec(r3).get('name', 'x'))}")
    # cancelling November reverses every line on its own date (30 November and 1 December); made again, it posts again
    st, cx = cancel(fm, "fx_revaluation", s2.get("name", "x"))
    post, rev = lines_of(fm, "fx_revaluation", s2.get("name", "x"), "post"), lines_of(fm, "fx_revaluation", s2.get("name", "x"), "reverse")
    eq("November cancelled: one reversal per line, on the line's own date, the voucher nets to 0",
       (st, len(rev), by(post + rev, "posting_date", "account"), sorted({x["posting_date"] for x in rev})),
       (200, len(post), {}, ["2026-11-30", "2026-12-01"]))
    st, r4 = fm.create("fx_revaluation", {"period": "2026-11-01"})
    st, s4 = submit(fm, "fx_revaluation", rec(r4).get("name", "x"))
    check("November made again after the cancel -> submitted", st == 200, (st, s4))
    st, resp = fm.create("fx_revaluation", {"period": datetime.date.today().replace(day=1).isoformat()})
    check("the current month before its last day: refused 422 (month_ended)",
          st == 422 and "month_ended" in rules(resp) or datetime.date.today().day == 1, (st, resp))


# ---------- deferrals

def scenario_deferrals(api):
    """Pendapatan diterima di muka and Biaya dibayar di muka (see the module docstring)."""
    fm, sm, pm = CTX.get("fm"), CTX.get("sm"), CTX.get("pm")
    if not (fm and sm and pm):
        fail("deferrals: members", CTX.get("login_error", "finance, sales or purchasing manager missing"))
        return
    ndt = services(api)[0]["name"]
    # the document rules
    st, resp = sm.create("sales_invoice", {"customer": "CUST-0001", "kind": "down_payment", "posting_date": "2025-12-10",
                                           "items": [{"item": ndt, "qty": 1, "rate": 1_000_000, "defer_months": 12}]})
    check("a down payment invoice with a deferred line: refused 422 (defer_where_it_applies)", st == 422 and "defer_where_it_applies" in rules(resp), (st, resp))
    st, resp = sm.create("sales_invoice", {"customer": "CUST-0001", "posting_date": "2025-12-10",
                                           "items": [{"item": ndt, "qty": 1, "rate": 1_000_000, "defer_months": 121}]})
    check("a line deferred over 121 months: refused 422 (defer_months_range)", st == 422 and "defer_months_range" in rules(resp), (st, resp))
    st, resp = pm.create("vendor_bill", {"vendor": "VND-0001", "bill_no": "DEF-X", "bill_date": "2025-12-05", "posting": "opening",
                                         "items": [{"item": "BRG-0004", "qty": 1, "rate": 1_000_000, "defer_months": 12}]})
    check("an opening bill with a deferred line: refused 422 (defer_where_it_applies)", st == 422 and "defer_where_it_applies" in rules(resp), (st, resp))

    # the contract, invoiced by the sales manager: 10.000.000 over 12 months from December 2025, 1.000.000 at once
    d = made(sm, "sales_invoice", {"customer": "CUST-0001", "posting_date": "2025-12-10", "items": [
        {"item": ndt, "qty": 1, "rate": 10_000_000, "defer_months": 12, "description": "Kontrak perawatan 12 bulan"},
        {"item": ndt, "qty": 1, "rate": 1_000_000}]}, "12-month contract invoiced 10 Dec 2025", force=True)   # past the credit limit by now
    # the rent, billed by the purchasing manager: 24.000.000 for January to December 2026
    e = made(pm, "vendor_bill", {"vendor": "VND-0001", "bill_no": "SEWA-2026", "bill_date": "2025-12-05", "posting": "expense",
                                 "expense_account": "61400", "items": [
                                     {"item": "BRG-0004", "qty": 1, "rate": 24_000_000, "defer_months": 12, "defer_start": "2026-01-01"}]},
             "a year's rent billed 5 Dec 2025")
    if not (d and e):
        return
    eq("the contract line defers its revenue (oracle)", O.invoice_deferred(d), {1: 10_000_000})
    eq("the rent line defers its cost (oracle)", O.bill_deferred(e, "expense"), {1: 24_000_000})
    gd = by(lines_of(fm, "sales_invoice", d["name"]), "account")
    eq("invoice journal: 4-1100 keeps 1.000.000, 2-1700 Pendapatan diterima di muka 10.000.000",
       (gd.get("41100"), gd.get("21700")), (-1_000_000, -10_000_000))
    ge = by(lines_of(fm, "vendor_bill", e["name"]), "account")
    eq("bill journal: 6-1400 Beban sewa nets 0, 1-1600 Biaya dibayar di muka 24.000.000", (ge.get("61400"), ge.get("11600")), (None, 24_000_000))
    sd = fm.list("deferral_schedule", filter=f"source == '{d['name']}'")
    se = fm.list("deferral_schedule", filter=f"source == '{e['name']}'")
    eq("the contract's schedule: revenue, 10.000.000 over 12 months from December 2025, on 4-1100 and 2-1700",
       [(s["kind"], s["total"], s["months"], s["start"], s["account"], s["deferral_account"], s["months_done"], s["state"], s["last_month"]) for s in sd],
       [("revenue", 10_000_000, 12, "2025-12-01", "41100", "21700", 0, "active", "2026-11-01")])
    eq("the rent's schedule: expense, 24.000.000 over 12 months from January 2026, on 6-1400 and 1-1600",
       [(s["kind"], s["total"], s["months"], s["start"], s["account"], s["deferral_account"]) for s in se],
       [("expense", 24_000_000, 12, "2026-01-01", "61400", "11600")])
    if not (sd and se):
        return
    S = {"d": sd[0]["name"], "e": se[0]["name"]}
    done = {"d": 0, "e": 0}
    total = {"d": 10_000_000, "e": 24_000_000}
    start = {"d": "2025-12-01", "e": "2026-01-01"}

    def expect(period):
        out = {}
        for k in ("d", "e"):
            if start[k] > period:
                continue
            due = O.months_due(start[k], 12, period)
            if due > done[k]:
                out[S[k]] = (due, O.recognised_after(total[k], 12, due) - O.recognised_after(total[k], 12, done[k]))
        return out

    def run(period, label):
        st, r = fm.create("deferral_run", {"period": period})
        r = rec(r)
        got = {l["schedule"]: (l["months_due"], l["amount"]) for l in r.get("lines") or [] if l["schedule"] in S.values()}
        want = expect(period)
        eq(f"{label}: the schedules due and their amounts", got, want)
        st, s = submit(fm, "deferral_run", r.get("name", "x"))
        if check(f"{label}: submitted", st == 200, (st, s)):
            gl = by(lines_of(fm, "deferral_run", s["name"]), "account")
            rev = sum(a for (sch, (m, a)) in want.items() if sch == S["d"])
            exp = sum(a for (sch, (m, a)) in want.items() if sch == S["e"])
            eq(f"{label}: journal Dr 2-1700 / Cr 4-1100 {rev:,}, Dr 6-1400 / Cr 1-1600 {exp:,}", gl,
               {k: v for k, v in {"21700": rev, "41100": -rev, "61400": exp, "11600": -exp}.items() if v})
            for k in ("d", "e"):
                if S[k] in want:
                    done[k] = want[S[k]][0]
        return s if st == 200 else {}

    runs = {}
    runs["2025-12"] = run("2025-12-01", "Pengakuan December 2025 (the contract's first month)")
    runs["2026-02"] = run("2026-02-01", "Pengakuan February 2026 (January caught up: 2 months of rent, 2 of the contract)")
    # a March draft goes stale when February is cancelled under it
    st, m = fm.create("deferral_run", {"period": "2026-03-01"})
    st, cx = cancel(fm, "deferral_run", runs["2026-02"].get("name", "x"))
    check("February cancelled (the latest run)", st == 200, (st, cx))
    done.update(d=1, e=0)
    sched = fm.get("deferral_schedule", S["d"])
    eq("the contract's schedule back to 1 month and 833.333 after the cancel", (sched.get("months_done"), sched.get("recognized"), sched.get("state")),
       (1, 833_333, "active"))
    st, resp = submit(fm, "deferral_run", rec(m).get("name", "x"))
    check("the March draft made before the cancel: refused 422 (deferral_run_stale)", st == 422 and "deferral_run_stale" in rules(resp), (st, resp))
    fm.call("DELETE", f"/api/v1/r/deferral_run/{Api.q(rec(m).get('name', 'x'))}")
    runs["2026-02"] = run("2026-02-01", "Pengakuan February 2026 again")
    runs["2026-03"] = run("2026-03-01", "Pengakuan March 2026")
    st, resp = cancel(fm, "deferral_run", runs["2026-02"].get("name", "x"))
    check("February after March: refused 422 (deferral_run_not_latest)", st == 422 and "deferral_run_not_latest" in rules(resp), (st, resp))
    st, x = fm.create("deferral_run", {"period": "2026-03-01"})
    st, resp = submit(fm, "deferral_run", rec(x).get("name", "x"))
    check("a second run for March: refused 422 (deferral_run_exists)", st == 422 and "deferral_run_exists" in rules(resp), (st, resp))
    fm.call("DELETE", f"/api/v1/r/deferral_run/{Api.q(rec(x).get('name', 'x'))}")
    for mth in range(4, 11):
        p = f"2026-{mth:02d}-01"
        runs[p[:7]] = run(p, f"Pengakuan {p[:7]}")
    st, resp = cancel(sm, "sales_invoice", d["name"])
    check("the contract invoice cannot be cancelled once months are recognised: 422 (deferral_recognized)",
          st == 422 and "deferral_recognized" in rules(resp), (st, resp))
    # November: the scheduled flow drafts it (as on the 1st at 06:00) and finance submits it
    today = datetime.date.today()
    if today.isoformat()[:7] == "2026-12":
        st, out = api.call("POST", "/api/v1/flows/deferral_run_monthly/run", {})
        drafts = fm.list("deferral_run", filter="period == '2026-11-01' && docstatus == 0")
        check("the 1st's flow drafts November's run", st == 200 and len(drafts) == 1, (st, out, drafts))
        if drafts:
            draft = fm.get("deferral_run", drafts[0]["name"])   # a list leaves the lines out
            got = {l["schedule"]: (l["months_due"], l["amount"]) for l in draft.get("lines") or [] if l["schedule"] in S.values()}
            eq("November's draft: the contract's last month takes the rest, the rent its 11th month", got, expect("2026-11-01"))
            st, s = submit(fm, "deferral_run", drafts[0]["name"])
            check("November submitted", st == 200, (st, s))
            done.update(d=12, e=11)
        st, out = api.call("POST", "/api/v1/flows/deferral_run_monthly/run", {})
        eq("the flow again: November is there, no second draft", len(fm.list("deferral_run", filter="period == '2026-11-01' && docstatus != 2")), 1)
    else:
        run("2026-11-01", "Pengakuan November 2026")
    st, resp = fm.create("deferral_run", {"period": today.replace(day=1).isoformat()})
    check("a run for the current month: refused 422 (period_over)", st == 422 and "period_over" in rules(resp), (st, resp))
    sd, se = fm.get("deferral_schedule", S["d"]), fm.get("deferral_schedule", S["e"])
    eq("the contract recognised in full by November 2026: 12 months, 10.000.000, Selesai diakui",
       (sd.get("months_done"), sd.get("recognized"), sd.get("remaining"), sd.get("state")), (12, 10_000_000, 0, "done"))
    eq("the rent: 11 months, 22.000.000, December 2026's 2.000.000 left",
       (se.get("months_done"), se.get("recognized"), se.get("remaining"), se.get("state")), (11, 22_000_000, 2_000_000, "active"))
    months = [O.recognised_after(10_000_000, 12, k) - O.recognised_after(10_000_000, 12, k - 1) for k in range(1, 13)]
    eq("the contract month by month (oracle): 833.333 or 833.334, 10.000.000 in all", (min(months), max(months), sum(months)), (833_333, 833_334, 10_000_000))
    dl = [x for x in fm.list("gl_entry", filter="voucher_type == 'deferral_run' && entry == 'post' && account == '41100'", limit=500)
          if x["party"] == "CUST-0001"]
    eq("4-1100 from the runs for the contract = 10.000.000, live runs only",
       sum(x["amount"] for x in dl) + sum(x["amount"] for x in fm.list("gl_entry", filter="voucher_type == 'deferral_run' && entry == 'reverse' && account == '41100'", limit=500)
                                          if x["party"] == "CUST-0001"), -10_000_000)
    st, rep = fm.create("financial_report", {"period_from": "2026-11-01", "period_to": "2026-11-30"})
    rep = rec(rep)
    eq("Laporan keuangan 30 Nov 2026: Biaya dibayar di muka = the rent's last month", rep.get("prepaid_expenses"), 2_000_000)
    # a deferred document not recognised yet cancels with its schedule
    f = made(sm, "sales_invoice", {"customer": "CUST-0001", "posting_date": "2026-12-01", "items": [
        {"item": ndt, "qty": 1, "rate": 600_000, "defer_months": 6}]}, "a 6-month line invoiced on 1 Dec 2026", force=True)
    if f:
        st, cx = cancel(sm, "sales_invoice", f["name"])
        sf = fm.list("deferral_schedule", filter=f"source == '{f['name']}'")
        eq("cancelled before any month: the schedule is cancelled and the journal nets to 0",
           (st, [s["state"] for s in sf], by(lines_of(fm, "sales_invoice", f["name"]), "account")), (200, ["cancelled"], {}))


SCENARIOS_JASA = [scenario_fx_revaluation, scenario_deferrals]
