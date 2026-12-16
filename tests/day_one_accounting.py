"""Accounting (module accounting) on every site that installs it, after the site's own scenarios have run.

Loaded by tests/day_one.py (bind() hands over its helpers). The books are checked against the documents, not against
themselves: the profit and loss of the busiest month and the stock, receivable and payable balances are recomputed
here from the submitted documents (the manual calculation), then compared with the Laporan keuangan the flows fill.
Then: every voucher adds up to 0, a cancelled document has one reversal per line, the balance sheet balances, journal
lines cannot be written by hand (contract 0026), Tutup buku refuses dates it closed, and an opening balance comes in
through the import opening_balance_sheet.
"""
import math
import calendar
import datetime
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fx_deferrals_oracle as FXO  # noqa: E402

H = {}

STOCK_VOUCHERS = ("goods_receipt", "outlet_sales", "stock_adjustment", "stock_count", "stock_transfer",
                  "stock_transfer_receipt", "delivery_note", "sales_return", "outlet_return", "production_batch", "pos_sale",
                  "purchase_return")


def bind(m):
    for k in ("ok", "fail", "gap", "check", "eq", "CTX", "Api", "installed"):
        H[k] = getattr(m, k)
    globals().update(H)


def rows(api, model, where=""):
    """Every record of `model` the caller reads (paged), optionally filtered by a CEL `where`."""
    out, offset = [], 0
    while True:
        q = {"limit": 500, "offset": offset}
        if where:
            q["filter"] = where
        page = api.list(model, **q)
        out += page
        if len(page) < 500:
            return out
        offset += 500


def has(api, model):
    return installed(api, model)


def docs(api, model, where="docstatus == 1"):
    return rows(api, model, where) if has(api, model) else []


def pp55(api):
    """PPh final 0,5% of PP 55 (tax_setting.pph_final_pp55), as (receipts, invoices): whether cashier receipts and days
    of outlet sales book it, and whether regular invoices do. Without the record receipts do and invoices do not, as
    before accounting 1.15 (accounting 1.18); with it, the setting decides both."""
    cfg = docs(api, "tax_setting", "key == 'usaha'")
    if not cfg:
        return True, False
    on = bool(cfg[0].get("pph_final_pp55"))
    return on, on


def fifo_rows(api):
    """rangka-apps#168: the FIFO value of each move of an item valued FIFO, by stock move, and the FIFO difference of
    each document ((voucher_type, voucher) -> sum of fifo_value - move_value). The journals book these items at FIFO."""
    vals = rows(api, "stock_valuation") if has(api, "stock_valuation") else []
    diff = defaultdict(int)
    for r in vals:
        diff[(r["voucher_type"], r["voucher"])] += r["difference"]
    return {r["stock_move"]: r["fifo_value"] for r in vals}, diff


def month_of(rows_):
    """(first, last) day of the month with the most journal lines."""
    per = defaultdict(int)
    for r in rows_:
        per[r["posting_date"][:7]] += 1
    ym = max(per, key=per.get)
    y, m = int(ym[:4]), int(ym[5:7])
    return f"{ym}-01", f"{ym}-{calendar.monthrange(y, m)[1]:02d}"


def _ppn_share(ppn, part, grand_total):
    """The PPN inside one part of a receipt (rounding), rounded like the GL flow's CEL round(): floor(x + 0.5)."""
    if not grand_total:
        return 0
    return math.floor(ppn * part / grand_total + 0.5)


def deferred_docs(api):
    """(invoices, bills) with a line deferred over months to come (rangka-apps#167), read whole (a list leaves the
    lines out): the live schedules name them."""
    if not has(api, "deferral_schedule"):
        return [], []
    names = defaultdict(set)
    for sch in rows(api, "deferral_schedule", "state != 'cancelled'"):
        names[sch["source_type"]].add(sch["source"])
    return ([api.get("sales_invoice", n) for n in sorted(names["sales_invoice"])],
            [api.get("vendor_bill", n) for n in sorted(names["vendor_bill"])])


def revaluations(api):
    """The submitted Revaluasi valas, read whole (their lines)."""
    return [api.get("fx_revaluation", r["name"]) for r in docs(api, "fx_revaluation")]


def expected_pl(api, d0, d1):
    """The month's profit and loss from the documents (what an accountant would add up by hand)."""
    inm = lambda d: d0 <= (d or "") <= d1
    e = defaultdict(int)
    fifo, _ = fifo_rows(api)  # cogs_total is already FIFO for FIFO items (stock 1.9, rangka-os contract 0141)
    final, final_invoice = pp55(api)
    for s in docs(api, "outlet_sales"):
        if inm(s["date"]):
            e["revenue"] += s["net_total"] - s["ppn_in_sales"]
            e["cogs"] += s["cogs_total"]
            e["tax_expense"] += s["pph_final"] if final else 0
    for s in docs(api, "pos_sale"):                     # a cashier receipt (module pos) books like a day of outlet_sales
        if inm(s["date"]):
            # PBJT is owed to the region; rounding books on 4-9400 net of its share of the PPN in the price
            por = _ppn_share(s["ppn_in_sales"], s["rounding"], s["grand_total"])
            e["revenue"] += s["grand_total"] - s["ppn_in_sales"] - s["pbjt"] - s["rounding"] + por
            e["other_income"] += s["rounding"] - por
            e["cogs"] += s["cogs_total"]
            e["tax_expense"] += s["pph_final"] if final else 0
    for sh in docs(api, "pos_shift_close"):             # a shift's counted drawer: selisih kas (6-1300)
        if inm(sh["close_date"]):
            e["operating_expenses"] -= sh["cash_difference"]
    # a device receipt that arrived after head office closed its shift, paid before the count (late receipt,
    # t_d7335f28): the counted drawer held its cash, so the close booked it as a surplus; the receipt takes it back on
    # the close's date. One paid after the count, or voided, takes nothing back.
    for lt in docs(api, "pos_late_sale", "kind == 'settled' && !voided"):
        if inm(lt["close_date"]):
            e["operating_expenses"] += lt["cash_amount"]
    for i in docs(api, "sales_invoice"):
        if inm(i["posting_date"]) and i["kind"] == "regular":
            e["revenue"] += i["subtotal"] - i["discount_amount"]
            # PPh final 0,5% of PP 55 on a regular invoice's revenue, when the business pays it (half up, as CEL round())
            e["tax_expense"] += math.floor((i["subtotal"] - i["discount_amount"]) * 5 / 1000 + 0.5) if final_invoice else 0
    returns = {r["name"]: r for r in docs(api, "sales_return")}
    # a sales return gives back the PPh final of its goods on its own date (accounting 1.19): when a live regular invoice
    # of its order booked PPh final, or the order is not invoiced yet and the business is under PP 55
    inv_of = defaultdict(list)
    for i in docs(api, "sales_invoice"):
        if i["kind"] == "regular" and i.get("customer_order"):
            inv_of[i["customer_order"]].append(i)
    for r in returns.values():
        if inm(r["return_date"]):
            invs = inv_of.get(r.get("customer_order") or "", [])
            booked = any((i["subtotal"] - i["discount_amount"]) * 5 >= 500 for i in invs) and final_invoice
            if booked or (not invs and final_invoice):
                e["tax_expense"] -= math.floor(r["return_value"] * 5 / 1000 + 0.5)
    for p in docs(api, "payment"):
        if inm(p["payment_date"]) and p["direction"] == "receive" and p["method"] == "sales_return":
            r = returns[p["sales_return"]]
            e["sales_returns"] += round(p["amount"] * r["return_value"] / r["return_total"])   # its PPN is not revenue
    for d in docs(api, "delivery_note"):
        if inm(d["delivery_date"]):
            e["cogs"] += d["cogs_total"]
    moves = rows(api, "stock_move") if has(api, "stock_move") else []
    live = {(t, x["name"]) for t in STOCK_VOUCHERS for x in docs(api, t)}
    adj_reason = {a["name"]: a["reason"] for a in docs(api, "stock_adjustment")}
    for mv in moves:
        key = (mv["voucher_type"], mv["voucher"])
        if key not in live or not inm(mv["posting_date"]):
            continue
        # goods back in stock (grosir sales_return, a cashier's Retur ke stok): their cost leaves HPP
        value = fifo.get(mv["name"], mv["value"])
        if mv["voucher_type"] in ("sales_return", "outlet_return"):
            e["cogs"] -= value
        elif mv["voucher_type"] == "purchase_return":       # goods sent back: their stock value against the price returned
            e["stock_loss"] -= value
        elif mv["voucher_type"] in ("stock_count", "production_batch") or (
                mv["voucher_type"] == "stock_adjustment" and adj_reason.get(mv["voucher"]) != "consignment_return"):
            e["stock_loss"] -= value
    # a purchase return (module procurement): 5-1200 takes the purchase price returned (net of PPN) against the stock
    # value that left (above); a business that is not PKP gets the PPN of a billed return back off HPP, as its bill
    # booked it there
    for r in docs(api, "purchase_return") if has(api, "purchase_return") else []:
        if inm(r["return_date"]):
            e["stock_loss"] -= r["return_value"]
            if not org_pkp(api):
                e["cogs"] -= r["ppn"]
    for t in docs(api, "timesheet"):
        if inm(t["work_date"]):
            e["direct_labour"] += t["cost_amount"] or 0
    for b in docs(api, "production_batch"):
        if inm(b["production_date"]):
            e["direct_labour"] += b["labour_cost"] or 0
            # rangka-apps#171: job cards at the workstations' rates, applied factory overhead: into cost of revenue,
            # out of operating expenses (6-1990)
            e["factory_overhead"] += b.get("operation_cost") or 0
            e["operating_expenses"] -= b.get("operation_cost") or 0
    for c in docs(api, "payroll_close"):                 # employer cost above the attendance already booked
        if inm(c["period_to"]):                          # a business's own staff: Beban gaji kantor (wage_account 61100)
            e["operating_expenses" if c.get("wage_account") == "61100" else "direct_labour"] += c["extra_cost"]
    bills = {b["name"]: b for b in docs(api, "vendor_bill")}
    pkp_org, stock = org_pkp(api), has(api, "stock_move")
    on_bill = defaultdict(int)
    for x in docs(api, "project_expense"):
        if inm(x["expense_date"]):
            e["project_costs"] += x["amount"]
            if x.get("vendor_bill"):
                on_bill[x["vendor_bill"]] += x["amount"]
    # expenses on a bill take that bill's cost into the project (never more than it: refused above)
    for bn, total in on_bill.items():
        b = bills.get(bn)
        if b and bill_kind(b, stock) == "expense":
            e["operating_expenses"] -= total
    for b in docs(api, "vendor_bill"):
        if not inm(b["bill_date"]):
            continue
        kind = bill_kind(b, stock)
        ppn = 0 if pkp_org else b["ppn"]      # not PKP: input PPN cannot be credited, it is a cost
        if kind == "project":
            e["project_costs"] += b["dpp"] + ppn
        elif kind == "expense":
            e["operating_expenses"] += b["dpp"] + ppn
        elif kind == "asset":                            # module fixed_assets: Aset tetap, PPN of a non-PKP org included
            pass
        else:
            e["cogs"] += ppn
    for t in docs(api, "outlet_takings"):
        if inm(t["date"]):
            e["operating_expenses"] += t["fee_total"] - t["difference_total"]
    for r in docs(api, "rental_return"):                # late fee and damage kept from a rental deposit (4-9200)
        if inm(r["return_date"]):
            e["other_income"] += r["covered_late"] + r["covered_damage"]
    for r in docs(api, "depreciation_run"):             # module fixed_assets: Beban penyusutan (6-1950)
        if inm(r["posting_date"]):
            e["operating_expenses"] += r["total_depreciation"]
    for x in docs(api, "asset_disposal"):               # gain (+) or loss (-) on selling or writing off (4-9300)
        if inm(x["disposal_date"]):
            e["other_income"] += x["gain_loss"]
    for x in docs(api, "asset_revaluation"):            # a decrease beyond the asset's surplus (6-1960, rangka-apps#174)
        if inm(x["revaluation_date"]):
            e["operating_expenses"] += x["loss"]
    for x in docs(api, "expense_claim"):                # module reimbursement: an approved claim, on its category's account
        if inm(x["claim_date"]):
            e["project_costs" if x["expense_account"] == "51400" else "operating_expenses"] += x["amount"]
    # module payouts (rangka-connectors#23): Flip's fee of every transfer Flip reported done is Biaya admin pembayaran
    # (6-1200), on the day Flip finished it (the day the callback came when Flip sends no time)
    for x in rows(api, "payout_line", "status == 'paid'") if has(api, "payout_line") else []:
        done = x.get("done_at") or ""
        day = done[:10] if done[:4].isdigit() and not done.startswith("0000") else datetime.date.today().isoformat()
        if inm(day):
            e["operating_expenses"] += x["fee"] or 0
    # rangka-apps#167: a deferred line's share leaves revenue or the expense on the document's date, and Pengakuan
    # bulanan brings each month's part back on the month's last day; a revaluation's gain (+) or loss (-) on 4-9500 on
    # the last day of its month is taken back on the 1st of the next
    deferred_invoices, deferred_bills = deferred_docs(api)
    for i in deferred_invoices:
        if i.get("docstatus") == 1 and inm(i["posting_date"]):
            e["revenue"] -= sum(FXO.invoice_deferred(i).values())
    for b in deferred_bills:
        if b.get("docstatus") == 1 and inm(b["bill_date"]):
            e["operating_expenses"] -= sum(FXO.bill_deferred(b, bill_kind(b, stock)).values())
    for r in docs(api, "deferral_run"):
        if inm(r["posting_date"]):
            for ln in api.get("deferral_run", r["name"]).get("lines") or []:
                if ln["kind"] == "revenue":
                    e["revenue"] += ln["amount"]
                else:
                    e["operating_expenses" if ln["account"].startswith("61") else "project_costs"] += ln["amount"]
    for r in docs(api, "fx_revaluation"):
        e["other_income"] += (r["total_gain"] if inm(r["posting_date"]) else 0) - (r["total_gain"] if inm(r["reversal_date"]) else 0)
    e["net_revenue"] = e["revenue"] - e["sales_returns"]
    e["net_profit"] = (e["net_revenue"] - e["cogs"] - e["stock_loss"] - e["direct_labour"] - e["project_costs"] - e["factory_overhead"]
                       - e["operating_expenses"] - e["tax_expense"] + e["other_income"])
    return e


def org_pkp(api):
    """tax.pkp of the signed-in org: a regular invoice carries the org's PPN rate; else the site config."""
    inv = docs(api, "sales_invoice", "docstatus == 1 && kind == 'regular'")
    if inv:
        return any(i["tax_rate"] > 0 for i in inv)
    st, meta = api.call("GET", "/api/v1/meta")
    return bool((((meta or {}).get("config") or {}).get("tax") or {}).get("pkp"))


def bill_kind(b, stock):
    """What a bill pays for, from its links: a project's cost; goods received into stock (only where stock is kept,
    or a consignment bill, which the consignment flow marks stock); else an expense."""
    if b.get("posting") == "expense":            # the person chose an expense account
        return "expense"
    if b.get("posting") == "asset":              # module fixed_assets: a fixed asset (1-2100)
        return "asset"
    if b.get("project"):
        return "project"
    if stock and (b.get("goods_receipt") or b.get("purchase_order") or b.get("posting") == "stock"):
        return "stock"
    return "expense"


def expected_balances(api, d1):
    """Stock, receivable and payable balances at d1 from the documents."""
    upto = lambda d: (d or "") <= d1
    live = {(t, x["name"]) for t in STOCK_VOUCHERS for x in docs(api, t)}
    adj_reason = {a["name"]: a["reason"] for a in docs(api, "stock_adjustment")}
    inv, consign_back = 0, 0
    fifo, _ = fifo_rows(api)
    for mv in (rows(api, "stock_move") if has(api, "stock_move") else []):
        if (mv["voucher_type"], mv["voucher"]) in live and upto(mv["posting_date"]):
            value = fifo.get(mv["name"], mv["value"])   # an item valued FIFO is booked at its FIFO value
            inv += value
            if mv["voucher_type"] == "stock_adjustment" and adj_reason.get(mv["voucher"]) == "consignment_return":
                consign_back += value
    recv = 0
    for i in docs(api, "sales_invoice"):
        if upto(i["posting_date"]):
            recv += i["amount_due"] + i["retention_amount"]
            if i["kind"] == "retention":
                recv -= i["subtotal"] - i["discount_amount"]
    pay, stock = 0, has(api, "stock_move")
    opening_vendors = {v["name"] for v in docs(api, "vendor", "vendor_name == 'Saldo awal'")}
    for g in docs(api, "goods_receipt"):
        if stock and upto(g["received_on"]) and g["vendor"] not in opening_vendors:   # no stock module: no stock journal
            pay += g["total_value"]
    pay += consign_back   # consigned goods sent back clear the unbilled payable (their moves are negative)
    for b in docs(api, "vendor_bill"):
        if upto(b["bill_date"]):
            pay += b["amount_due"] - (b["dpp"] if bill_kind(b, stock) == "stock" else 0)
    for r in docs(api, "purchase_return") if has(api, "purchase_return") else []:   # module procurement: the nota retur
        if upto(r["return_date"]):                       # off Utang usaha (billed part) and Utang belum ditagih (the rest)
            pay -= r["return_total"]
    for x in docs(api, "asset_disposal"):                # an asset sold on credit (module fixed_assets)
        if upto(x["disposal_date"]) and x.get("received_in") == "receivable":
            recv += x["proceeds"]
    for k in docs(api, "cash_advance"):                  # kasbon given to a worker: Piutang karyawan
        if upto(k["advance_date"]):
            recv += k["amount"]
    for k in docs(api, "employee_loan") if has(api, "employee_loan") else []:   # payroll 2.11: Piutang pinjaman karyawan
        if upto(k["loan_date"]):
            recv += k["amount"]
    for c in docs(api, "payroll_close"):                 # kasbon and loans repaid from wages; fee_only: the client funds the wages
        if upto(c["period_to"]):
            recv -= c["total_other_deduction"] + c.get("total_loan_deduction", 0)
            if c["billing_mode"] == "fee_only":
                recv += c["total_employer_cost"]
    for p in docs(api, "payment"):
        if not upto(p["payment_date"]):
            continue
        if p["direction"] == "receive":
            recv -= p["amount"] + p["withheld_total"]
        else:
            pay -= p["amount"] + p["withheld_total"]
    # rangka-apps#167: a Revaluasi valas carries the open documents at the month-end rate from its last day up to the
    # 1st of the next month, when it is reversed
    for r in revaluations(api) if has(api, "fx_revaluation") else []:
        if r["posting_date"] <= d1 < r["reversal_date"]:
            recv += sum(ln["adjustment"] for ln in r.get("lines") or [] if ln["kind"] == "receivable")
            pay += sum(ln["adjustment"] for ln in r.get("lines") or [] if ln["kind"] == "payable")
    return {"inventory": inv, "receivables": recv, "trade_payables": pay}


def fixed_assets_net(api, d1):
    """Aset tetap minus Akumulasi penyusutan at d1 from the documents of module fixed_assets (0 without it)."""
    upto = lambda d: (d or "") <= d1
    net, pkp_org = 0, org_pkp(api)
    for a in docs(api, "fixed_asset"):              # bought without a bill, or brought in with its old depreciation
        if a["source"] != "vendor_bill" and upto(a["book_date"]):
            net += a["cost"] - a["opening_accumulated"]
    for b in docs(api, "vendor_bill", "docstatus == 1 && posting == 'asset'"):
        if upto(b["bill_date"]):
            net += b["dpp"] + (0 if pkp_org else b["ppn"])
    for r in docs(api, "depreciation_run"):
        if upto(r["posting_date"]):
            net -= r["total_depreciation"]
    for x in docs(api, "asset_disposal"):
        if upto(x["disposal_date"]):
            net -= x["book_value"]
    for x in docs(api, "asset_revaluation"):        # restated at the new value (a move changes nothing in total)
        if upto(x["revaluation_date"]):
            net += x["change"]
    return net


def report(api, d0, d1, **extra):
    st, r = api.create("financial_report", dict(period_from=d0, period_to=d1, **extra))
    return st, (r or {}).get("record", r) or {}


def scenario_accounting(api):
    """Module accounting: journals from the documents, Laporan keuangan against a manual calculation, Tutup buku,
    saldo awal, append-only lines."""
    if not has(api, "gl_entry"):
        fail("accounting: module installed (gl_entry)", "gl_entry is not a model of this site")
        return
    gl = rows(api, "gl_entry")
    check("accounting: documents of the scenarios wrote journal lines", len(gl) > 0, len(gl))
    if not gl:
        return
    # every voucher (document and post/reverse) adds up to 0, and has at least two lines
    per = defaultdict(list)
    for r in gl:
        per[(r["voucher_type"], r["voucher"], r["entry"])].append(r)
    unbalanced = [(k, sum(x["amount"] for x in v)) for k, v in per.items() if sum(x["amount"] for x in v) != 0 or len(v) < 2]
    check(f"accounting: each of the {len(per)} vouchers balances (debit = kredit)", not unbalanced, unbalanced[:5])
    # every reverse line undoes the post line it names (same account and date, opposite amount); a cancelled document
    # has every post line reversed. A document still submitted may have some lines reversed: a reopened shift reverses
    # the settlement lines 12 to 14 of its late receipts (t_d7335f28), which a later void then leaves out.
    by_name = {r["name"]: r for r in gl}
    bad = []
    for (t, v, e), lines in per.items():
        if e != "reverse":
            continue
        post = per.get((t, v, "post"), [])
        undone = {x["reverses"] for x in lines}
        wrong = [x for x in lines if (by_name.get(x["reverses"]) or {}).get("entry") != "post"
                 or (by_name[x["reverses"]]["account"], by_name[x["reverses"]]["amount"], by_name[x["reverses"]]["posting_date"], by_name[x["reverses"]]["voucher"])
                 != (x["account"], -x["amount"], x["posting_date"], v)]
        partial = (api.get(t, v) or {}).get("docstatus") == 2 and {x["name"] for x in post} != undone
        if wrong or partial or len(undone) != len(lines):
            bad.append((t, v))
    rev = [k for k in per if k[2] == "reverse"]
    check(f"accounting: {len(rev)} reversed documents undo their lines one by one on their own date (all of them when cancelled)", not bad, bad[:5])
    still = [(t, v) for (t, v, e) in per if e == "post" and (t, v, "reverse") not in per
             and (api.get(t, v) or {}).get("docstatus") == 2]
    check("accounting: no cancelled document keeps its journal", not still, still[:5])

    d0, d1 = month_of(gl)
    st, rep = report(api, d0, d1)
    if not check(f"accounting: Laporan keuangan {d0}..{d1} created", st in (200, 201) and rep.get("computed_at"), (st, rep)):
        return
    exp = expected_pl(api, d0, d1)
    for f in ("revenue", "sales_returns", "net_revenue", "cogs", "stock_loss", "direct_labour", "project_costs", "factory_overhead",
              "operating_expenses", "other_income", "tax_expense", "net_profit"):
        eq(f"accounting: {f} {d0[:7]} = manual calculation from the documents", rep.get(f), exp[f])
    # a factory site sells through another app (grosir): its month can have no revenue, but it always has journal lines
    check(f"accounting: the report counts the month's journal lines ({rep.get('line_count')})", (rep.get("line_count") or 0) > 0, rep.get("line_count"))
    eq("accounting: balance sheet balances (aset = liabilitas + ekuitas)", (rep.get("balanced"), rep.get("difference")), (True, 0))
    bal = expected_balances(api, d1)
    for f in ("inventory", "receivables", "trade_payables"):
        eq(f"accounting: {f} at {d1} = documents", rep.get(f), bal[f])
    eq("accounting: current profit of the whole business = net profit (no outlet filter)", rep.get("current_profit"), rep.get("net_profit"))
    eq("accounting: closing cash = opening + in - out", rep.get("cash_closing"), rep.get("cash_opening", 0) + rep.get("cash_in", 0) - rep.get("cash_out", 0))
    # the owner downloads the report for the accountant: CSV and Excel (kernel contract 0024 §8)
    q = f"/api/v1/export/r/financial_report?filter=name%20%3D%3D%20%27{rep['name']}%27&columns=name,net_profit,balanced"
    st, body, ct = api.html(q)
    lines = body.lstrip("\ufeff").strip().splitlines()
    eq("accounting: the report exports as CSV (number, net profit, balanced)", (st, ct.split(";")[0], lines[1:] if len(lines) > 1 else lines),
       (200, "text/csv", [f"{rep['name']},{rep['net_profit']},Ya"]))
    st, body, ct = api.html(q + "&format=xlsx")
    check("accounting: the report exports as an Excel workbook", st == 200 and ct == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
          and body.startswith("PK"), (st, ct, body[:20]))
    print(f"accounting {CTX.get('site')} {d0[:7]}: pendapatan {rep.get('net_revenue'):,} HPP {rep.get('cogs'):,} laba bersih {rep.get('net_profit'):,} "
          f"aset {rep.get('total_assets'):,} liabilitas {rep.get('total_liabilities'):,} ekuitas {rep.get('total_equity'):,}")

    # every other month with journal lines (e.g. payroll periods closed in later months): profit and loss and balances
    months = sorted({r["posting_date"][:7] for r in gl} - {d0[:7]})
    for ym in months[-4:]:
        y, m = int(ym[:4]), int(ym[5:7])
        m0, m1 = f"{ym}-01", f"{ym}-{calendar.monthrange(y, m)[1]:02d}"
        st, rm = report(api, m0, m1)
        em, bm = expected_pl(api, m0, m1), expected_balances(api, m1)
        eq(f"accounting: {ym}: net profit, labour and receivables = documents",
           (rm.get("net_profit"), rm.get("direct_labour"), rm.get("receivables"), rm.get("balanced")),
           (em["net_profit"], em["direct_labour"], bm["receivables"], True))

    # profit and loss of one outlet: its outlet sales only
    sales = [s for s in docs(api, "outlet_sales") if d0 <= s["date"] <= d1]
    if sales:
        per_outlet = defaultdict(int)
        for s in sales:
            per_outlet[s["outlet"]] += s["net_total"] - s["ppn_in_sales"]
        outlet = max(per_outlet, key=per_outlet.get)
        inv_outlet = sum(i["subtotal"] - i["discount_amount"] for i in docs(api, "sales_invoice")
                         if d0 <= i["posting_date"] <= d1 and i["kind"] == "regular" and i.get("outlet") == outlet)
        st, ro = report(api, d0, d1, outlet=outlet)
        eq(f"accounting: revenue of outlet {outlet} = its sales", ro.get("revenue"), per_outlet[outlet] + inv_outlet)
        eq("accounting: the balance sheet stays the whole business with an outlet filter", ro.get("total_assets"), rep.get("total_assets"))

    # a project's costs in its profit and loss = the costs in its project_ledger (labour, expenses, vendor bills)
    if has(api, "project_ledger"):
        led = defaultdict(int)
        for r in rows(api, "project_ledger"):
            if d0 <= r["posting_date"] <= d1 and r["kind"] != "revenue":
                led[r["project"]] -= r["amount"]
        for prj in sorted(led, key=led.get, reverse=True)[:3]:
            st, rp = report(api, d0, d1, project=prj)
            eq(f"accounting: costs of project {prj} = its project ledger", (rp.get("direct_labour") or 0) + (rp.get("project_costs") or 0), led[prj])
            eq(f"accounting: project {prj} carries no operating expense (a moved bill cost leaves the company's expense, not the project)",
               rp.get("operating_expenses"), 0)
    bills = [b for b in docs(api, "vendor_bill", "docstatus == 1") if b.get("project")]
    eq("accounting: every bill on a project is a project cost (not goods)", sorted({b.get("posting") for b in bills} - {"project"}), [])

    # saving the report again recomputes it (after new documents)
    st, again = api.patch("financial_report", rep["name"], {"period_to": d1})
    eq("accounting: saving a report again recomputes the same numbers", ((again or {}).get("record", again) or {}).get("net_profit"), rep.get("net_profit"))

    # append-only: not even the owner writes a journal line by hand
    st, resp = api.create("gl_entry", {"posting_date": d1, "account": "11100", "amount": 1000, "voucher_type": "manual",
                                       "voucher": "X", "entry": "post", "line": "1"})
    eq("accounting: a journal line cannot be created by hand (409 append_only)", (st, (resp or {}).get("error", {}).get("code")), (409, "append_only"))
    st, resp = api.patch("gl_entry", gl[0]["name"], {"amount": 1})
    eq("accounting: a journal line cannot be edited", st, 409)
    st, resp = api.call("DELETE", f"/api/v1/r/gl_entry/{Api.q(gl[0]['name'])}")
    eq("accounting: a journal line cannot be deleted", st, 409)

    scenario_non_pkp(api)
    scenario_expenses_on_one_bill(api)
    scenario_period_close_and_opening(api, gl)
    scenario_cost_centers(api)



def _rec(x):
    return ((x or {}).get("record", x) or {}) if isinstance(x, dict) else {}


def _submit(cl, model, name):
    st, r = cl.verb(model, name, "submit", {"force": True})
    return st, _rec(r)


def _by_cc(lines, accounts=None):
    """Sum of the lines per cost center (None = none), optionally only on accounts starting with one of `accounts`."""
    out = defaultdict(int)
    for x in lines:
        if accounts is None or x["account"].startswith(accounts):
            out[x.get("cost_center") or None] += x["amount"]
    return {k: v for k, v in out.items() if v}


def scenario_cost_centers(api):
    """Cost centers (rangka-apps#166, docs/cost-centers.md): a tree of cost centers; every journal line carries the
    document's cost center, else its outlet's; an invoice or bill line, a worker's payslip with its own cost center
    moves its share there; Laporan keuangan narrowed to a cost center (a group takes in its subtree); the report
    laba_rugi_pusat_biaya per cost center adds up to the company's profit and loss."""
    if not check("cost centers: model cost_center installed with accounting", has(api, "cost_center"), "no cost_center"):
        return
    site = CTX.get("site")
    today = datetime.date.today().isoformat()

    def cc(name, **extra):
        st, r = api.create("cost_center", dict(cost_center_name=f"{name} ({site})", **extra))
        check(f"cost centers: {name} created", st == 201, (st, r))
        return _rec(r).get("name", "x")

    G = cc("Operasional", is_group=True)
    A = cc("Toko", parent_cost_center=G)
    B = cc("Kantor", parent_cost_center=G, code=f"KTR-{site}")
    H = cc("Gudang", parent_cost_center=G, is_group=True)
    A2 = cc("Gudang utama", parent_cost_center=H)
    C = cc("Pemasaran")
    st, r = api.create("cost_center", {"cost_center_name": "Di bawah daun", "parent_cost_center": C})
    check("cost centers: a cost center under a leaf (not a group) is refused (tree_parent_not_group)", st == 422 and "tree_parent_not_group" in str(r), (st, r))
    st, r = api.patch("cost_center", G, {"parent_cost_center": H})
    check("cost centers: a group moved under its own child is refused (tree_cycle)", st == 422 and "tree_cycle" in str(r), (st, r))
    sub = sorted(x["name"] for x in api.list("cost_center", descendants_of=G, limit=50))
    eq("cost centers: the subtree of Operasional (descendants_of)", sub, sorted([A, B, H, A2]))

    # an outlet's cost center (cost_center.outlet): one per outlet, never a group
    outlet = None
    if has(api, "outlet"):
        outs = rows(api, "outlet")
        if outs:
            outlet = outs[0]["name"]
            st, r = api.patch("cost_center", G, {"outlet": outlet})
            check("cost centers: a group as an outlet's cost center is refused (outlet_on_leaf)", st == 422 and "outlet_on_leaf" in str(r), (st, r))
            st, r = api.patch("cost_center", A, {"outlet": outlet})
            check(f"cost centers: Toko is the cost center of outlet {outlet}", st == 200, (st, r))
            st, r = api.patch("cost_center", B, {"outlet": outlet})
            check("cost centers: a second cost center for the same outlet is refused (unique)", st in (409, 422), (st, r))
    vouchers = []

    def gl_of(v):
        return rows(api, "gl_entry", f"voucher == '{v}'")

    def balanced(label, v):
        lines = gl_of(v)
        eq(f"cost centers: {label}: the voucher still adds up to 0", (sum(x["amount"] for x in lines), len(lines) > 0), (0, True))
        return lines

    # sales invoice: the header cost center, a line with its own takes its share of the revenue net of the discount
    custs, items = (rows(api, "customer") if has(api, "customer") else []), (rows(api, "item") if has(api, "item") else [])
    if has(api, "sales_invoice") and custs and items:
        item = items[0]["name"]
        body = {"customer": custs[0]["name"], "posting_date": today, "cost_center": B, "discount_amount": 15_000,
                "items": [{"item": item, "qty": 1, "rate": 100_000}, {"item": item, "qty": 1, "rate": 50_000, "cost_center": C}]}
        if outlet:
            body["outlet"] = outlet
        st, inv = api.create("sales_invoice", body)
        st, inv = _submit(api, "sales_invoice", _rec(inv).get("name", "x"))
        if check("cost centers: an invoice on Kantor with a line on Pemasaran submitted", st == 200, (st, inv)):
            lines = balanced("invoice", inv["name"])
            share = math.floor(-135_000 * 50_000 / 150_000 + 0.5)
            eq("cost centers: revenue 135.000 net of the discount: Kantor 90.000, Pemasaran 45.000 (its line's share)",
               _by_cc(lines, ("41",)), {B: -135_000 - share, C: share})
            eq("cost centers: every other line of the invoice carries Kantor", {x.get("cost_center") for x in lines if not x["account"].startswith("41")}, {B})
            eq("cost centers: the revenue line 5 keeps the invoice's whole revenue", [x["amount"] for x in lines if x["line"] == "5"], [-135_000])
            st, r = api.patch("cost_center", B, {"is_group": True})
            check("cost centers: a leaf with journal lines cannot become a group (tree_leaf_has_postings)", st == 422 and "tree_leaf_has_postings" in str(r), (st, r))
            st, c = api.verb("sales_invoice", inv["name"], "cancel")
            lines = gl_of(inv["name"])
            check("cost centers: the cancelled invoice nets to 0 in every cost center", st == 200 and not _by_cc(lines), (st, _by_cc(lines)))
            st, inv2 = api.create("sales_invoice", dict(body, cost_center=""))
            st, inv2 = _submit(api, "sales_invoice", _rec(inv2).get("name", "x"))
            if check("cost centers: the second invoice submitted", st == 200, (st, inv2)):
                lines = balanced("second invoice", inv2["name"])
                vouchers.append(inv2["name"])
                if outlet:
                    eq("cost centers: an invoice without its own cost center books on its outlet's (Toko), the Pemasaran line moves",
                       _by_cc(lines, ("41",)), {A: -135_000 - share, C: share})

    # vendor bill: an expense split by line; line 1 keeps the bill's whole cost (a project expense reads it)
    vendors = rows(api, "vendor") if has(api, "vendor") else []
    if has(api, "vendor_bill") and vendors and items:
        st, b = api.create("vendor_bill", {"vendor": vendors[0]["name"], "bill_date": today, "bill_no": f"CC-{site}", "posting": "expense",
                                           "expense_account": "61400", "cost_center": B,
                                           "items": [{"item": items[0]["name"], "qty": 1, "rate": 200_000},
                                                     {"item": items[0]["name"], "qty": 1, "rate": 100_000, "cost_center": C}]})
        st, bill = _submit(api, "vendor_bill", _rec(b).get("name", "x"))
        if check("cost centers: a rent bill on Kantor with a line on Pemasaran submitted", st == 200, (st, bill)):
            lines = balanced("bill", bill["name"])
            rent = sum(x["amount"] for x in lines if x["account"] == "61400")
            eq("cost centers: Beban sewa: Pemasaran 100.000 (its line), Kantor the rest", _by_cc(lines, ("614",)), {B: rent - 100_000, C: 100_000})
            eq("cost centers: the bill's line 1 is still its whole DPP", [x["amount"] for x in lines if x["line"] == "1"], [bill["dpp"]])
            vouchers.append(bill["name"])

    # project expense: the project's cost center
    if has(api, "project_expense") and has(api, "project"):
        prjs = rows(api, "project", "docstatus != 2")
        if prjs:
            p = prjs[0]["name"]
            st, r = api.patch("project", p, {"cost_center": C})
            st, ex = api.create("project_expense", {"project": p, "category": "travel", "description": "Bensin (pusat biaya)", "amount": 70_000})
            st, ex = _submit(api, "project_expense", _rec(ex).get("name", "x"))
            if check("cost centers: an expense of a project on Pemasaran submitted", st == 200, (st, ex)):
                lines = balanced("project expense", ex["name"])
                eq("cost centers: the project expense carries the project's cost center", _by_cc(lines, ("514",)), {C: 70_000})
                vouchers.append(ex["name"])

    # expense claim (head office claims without an approval)
    hq = CTX.get("hq") if site == "demo-karyawan" else None
    if hq and has(api, "expense_claim"):
        cats = [x for x in rows(api, "expense_category") if not x.get("needs_receipt") and not x.get("max_per_claim")]
        if cats:
            st, cl = hq.create("expense_claim", {"category": cats[0]["name"], "amount": 40_000, "description": "Spanduk promo", "pay_with": "cash", "cost_center": C})
            st, cl = _submit(hq, "expense_claim", _rec(cl).get("name", "x"))
            if check("cost centers: head office's claim on Pemasaran submitted", st == 200, (st, cl)):
                lines = balanced("expense claim", cl["name"])
                eq("cost centers: both lines of the claim carry Pemasaran", {x.get("cost_center") for x in lines}, {C})
                vouchers.append(cl["name"])

    # payroll: the run's cost center, a worker's own cost center (payroll profile) takes their slip's part
    if site == "demo-karyawan" and has(api, "payroll_close"):
        scenario_cost_centers_payroll(api, B, C, vouchers)

    # fixed assets bought without a bill: the asset's cost center, else its outlet's, on the journal and the register
    if has(api, "asset_category"):
        cats = rows(api, "asset_category")
        if not cats:
            st, c = api.create("asset_category", {"category_name": f"Peralatan ({site})", "useful_life_months": 48})
            cats = [_rec(c)] if st == 201 else []
        for label, extra, want in (("on Gudang utama", {"cost_center": A2}, A2), ("of the outlet, without a cost center", {"outlet": outlet}, A)):
            if want == A and not outlet:
                continue
            st, a = api.create("fixed_asset", dict({"asset_name": f"Etalase {label}", "category": cats[0].get("name") if cats else "", "useful_life_months": 48,
                                                    "source": "other", "paid_from": "cash", "cost": 3_000_000, "acquisition_date": today, "book_date": today}, **extra))
            st, fa = _submit(api, "fixed_asset", _rec(a).get("name", "x"))
            if check(f"cost centers: a fixed asset {label} submitted", st == 200, (st, fa)):
                lines = balanced("fixed asset", fa["name"])
                eq(f"cost centers: the journal of the asset {label} carries {want}", {x.get("cost_center") for x in lines}, {want})
                bk = rows(api, "asset_book", f"asset == '{fa['name']}'")
                eq(f"cost centers: the register row of the asset {label} keeps {want} for its depreciation", [x.get("cost_center") for x in bk], [want])

    # the acceptance: profit and loss by cost center adds up to the company's
    gl = rows(api, "gl_entry")
    d0, d1 = min(r["posting_date"] for r in gl), max(r["posting_date"] for r in gl)
    st, comp = report(api, d0, d1)
    st, rp = api.call("GET", f"/api/v1/reports/laba_rugi_pusat_biaya?p.dari={d0}&p.sampai={d1}")
    if not check("cost centers: report laba_rugi_pusat_biaya runs", st == 200 and isinstance(rp, dict) and "rows" in rp, (st, str(rp)[:300])):
        return
    cols = [c["name"] for c in rp["columns"]]
    got = [dict(zip(cols, r)) for r in rp["rows"]]
    tot = rp.get("totals") or {}
    eq("cost centers: P&L by cost center sums to the company P&L (net profit, net revenue, cost of revenue, operating expenses)",
       (tot.get("laba_bersih"), tot.get("pendapatan_bersih"), tot.get("beban_pokok"), tot.get("beban_operasional"), tot.get("pendapatan_lain"), tot.get("beban_pajak")),
       (comp.get("net_profit"), comp.get("net_revenue"), comp.get("cost_of_revenue"), comp.get("operating_expenses"), comp.get("other_income"), comp.get("tax_expense")))
    eq("cost centers: the rows add up to the totals line", sum(r["laba_bersih"] for r in got), tot.get("laba_bersih"))
    manual = defaultdict(int)
    for x in gl:
        if d0 <= x["posting_date"] <= d1 and x["account"][0] in "456":
            manual[x.get("cost_center") or None] -= x["amount"]
    eq("cost centers: each row = the manual sum of its journal lines (lines without one in the Tanpa pusat biaya row)",
       {r["cost_center"]: r["laba_bersih"] for r in got if r["laba_bersih"]}, {k: v for k, v in manual.items() if v})
    eq("cost centers: groups are not rows (they take no postings), leaves are", ({G, H} & {r["cost_center"] for r in got}, {A, B, C, A2} <= {r["cost_center"] for r in got}), (set(), True))
    per = {}
    for x in (A, B, C, A2, G, H):
        st, r = report(api, d0, d1, cost_center=x)
        per[x] = r.get("net_profit")
    row = {r["cost_center"]: r["laba_bersih"] for r in got}
    eq("cost centers: Laporan keuangan of each leaf = its row of the report", [per[x] for x in (A, B, C, A2)], [row.get(x, 0) for x in (A, B, C, A2)])
    eq("cost centers: Laporan keuangan of a group = the sum of its subtree (Operasional = Toko + Kantor + Gudang utama, Gudang = Gudang utama)",
       (per[G], per[H]), (row.get(A, 0) + row.get(B, 0) + row.get(A2, 0), row.get(A2, 0)))
    eq("cost centers: the balance sheet stays the whole business with a cost center filter",
       (report(api, d0, d1, cost_center=C)[1].get("total_assets")), comp.get("total_assets"))
    # the journal list groups by cost center with the tree's totals (rangka-os contract 0112 §4 roll-up)
    st, ag = api.call("GET", "/api/v1/aggregate/gl_entry?group=cost_center&rollup=1&fn=sum:amount&filter=" + Api.q("account_class in ['cost', 'expense']"))
    groups = {g_.get("key"): g_ for g_ in (ag or {}).get("groups", [])} if st == 200 else {}
    costs = sum(x["amount"] for x in gl if x["account"][0] in "56" and x.get("cost_center") in (A, B, A2))
    val = lambda g_: ((g_ or {}).get("values") or {}).get("sum:amount") or 0
    check("cost centers: Jurnal grouped by Pusat biaya rolls the costs of Operasional up over its subtree", st == 200 and val(groups.get(G)) == costs,
          (st, val(groups.get(G)), costs, str(ag)[:400]))
    if groups.get(B):
        eq("cost centers: the roll-up nests Kantor under Operasional", (groups[B].get("parent"), groups[B].get("depth")), (G, 1))


def scenario_cost_centers_payroll(api, B, C, vouchers):
    """A run on Kantor; one worker's payroll profile on Pemasaran: the close's employer cost (line 1, 6-1100 for the business's own staff) moves that
    worker's part (their slip's employer cost less what the attendance booked) to Pemasaran, the rest stays on Kantor."""
    import day_one_karyawan
    g = day_one_karyawan.gen()
    runs = rows(api, "payroll_run")
    last = max(datetime.date.fromisoformat(r["period_to"]) for r in runs) if runs else datetime.date(2026, 11, 30)
    m = (last + datetime.timedelta(days=1)).replace(day=1)
    end = (m + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
    profiles = [p for p in rows(api, "payroll_profile", "active") if p.get("pay_basis") == "monthly"][:2]
    if not check("cost centers: two monthly payroll profiles to pay", len(profiles) == 2, profiles):
        return
    st, r = api.patch("payroll_profile", profiles[1]["name"], {"cost_center": C})
    check("cost centers: the second worker's payroll profile on Pemasaran", st == 200, (st, r))
    st, run = api.create("payroll_run", dict(g.RUN, period_from=str(m), period_to=str(end), tax_year=m.year, tax_month=m.month, pay_date=str(end), cost_center=B))
    run = _rec(run)
    if not check("cost centers: an internal run on Kantor", st == 201 and run.get("cost_center") == B, (st, run)):
        return
    slips = {}
    for p in profiles:
        st, sl = api.create("payslip", {"payroll_run": run["name"], "profile": p["name"]})
        st, sl = _submit(api, "payslip", _rec(sl).get("name", "x"))
        check(f"cost centers: slip of {p['name']} submitted", st == 200, (st, sl))
        slips[p["name"]] = sl
    eq("cost centers: the slips carry their worker's cost center (empty = the run's)",
       [slips[p["name"]].get("cost_center") or "" for p in profiles], ["", C])
    st, cl = api.create("payroll_close", {"payroll_run": run["name"]})
    st, cl = _submit(api, "payroll_close", _rec(cl).get("name", "x"))
    if not check("cost centers: the run closed", st == 200, (st, cl)):
        return
    lines = rows(api, "gl_entry", f"voucher == '{cl['name']}'")
    eq("cost centers: the close's voucher adds up to 0", sum(x["amount"] for x in lines), 0)
    s2 = slips[profiles[1]["name"]]
    part = s2.get("employer_cost", 0) - s2.get("timesheet_cost", 0)
    eq("cost centers: Upah langsung of the close: the Pemasaran worker's employer cost there, the rest on Kantor",
       _by_cc(lines, ("513", "611")), {k: v for k, v in {B: cl.get("extra_cost", 0) - part, C: part}.items() if v})
    vouchers.append(cl["name"])

def scenario_expenses_on_one_bill(api):
    """Project expenses on a vendor bill without a project (audit N1-N3): together they move at most the bill's cost
    (DPP, plus PPN in a business that is not PKP) out of its expense account into the project; the rest is cash."""
    if CTX.get("site") != "demo-jasa":
        return
    k = CTX["kernel"]
    for org, pkp in (("pt_contoh_inspeksi", True), ("cv_contoh_pelatihan", False)):
        cl = Api.login(k.base, k.owner_email, k.owner_pw, org=org)
        if not check(f"accounting {org}: owner signs in", cl is not None, "login refused"):
            continue
        rec = lambda x: (x or {}).get("record", x) or {}
        cust = rows(cl, "customer")[0]["name"]
        st, prj = cl.create("project", {"project_name": "Proyek uji biaya atas tagihan", "customer": cust})
        prj = rec(prj)
        if prj.get("docstatus") == 0:
            prj = rec(cl.verb("project", prj["name"], "submit")[1]) or prj
        st, v = cl.create("vendor", {"vendor_name": "Pemasok PKP uji akuntansi", "pkp": True})
        v, item = rec(v), rows(cl, "item")[0]["name"]
        st, b = cl.create("vendor_bill", {"vendor": v.get("name"), "bill_date": "2026-11-06", "bill_no": "ACC-ONE-BILL", "posting": "expense",
                                          "expense_account": "61400", "items": [{"item": item, "qty": 1, "rate": 1_000_000}]})
        st, sb = cl.verb("vendor_bill", rec(b).get("name", "x"), "submit")
        bill = rec(sb)
        if not check(f"accounting {org}: bill of 1.000.000 to Beban sewa submitted", st == 200, (st, str(sb)[:300])):
            continue
        cost = bill["dpp"] + (0 if pkp else bill["ppn"])
        eq(f"accounting {org}: the bill's expense = DPP{'' if pkp else ' + PPN (not PKP)'}",
           sum(l["amount"] for l in rows(cl, "gl_entry", f"voucher == '{bill['name']}' && account == '61400'")), cost)
        def expense(amt, submit=True):
            st, x = cl.create("project_expense", {"project": prj["name"], "expense_date": "2026-11-06", "description": "Atas tagihan",
                                                  "vendor_bill": bill["name"], "amount": amt})
            x = rec(x)
            if not submit:
                return x.get("name"), None, None
            st, sx = cl.verb("project_expense", x.get("name", "x"), "submit")
            return rec(sx).get("name", x.get("name")), st, sx
        beban = lambda names: sum(l["amount"] for l in rows(cl, "gl_entry", "account == '61400'") if l["voucher"] in [bill["name"]] + names)
        cash = lambda names: sum(l["amount"] for l in rows(cl, "gl_entry", "account == '11100'") if l["voucher"] in names)
        a, st, sa = expense(cost)                                     # A: the whole bill, by mistake
        check(f"accounting {org}: expense A = the bill's cost submitted", st == 200, (st, str(sa)[:300]))
        b, st, sb = expense(400_000)                                  # B: nothing left on the bill
        check(f"accounting {org}: expense B above what is left of the bill is refused", st == 422 and "melebihi" in str(sb), (st, str(sb)[:300]))
        st, c = cl.verb("project_expense", a, "cancel")              # correct A: cancel ...
        check(f"accounting {org}: cancel A", st == 200, (st, str(c)[:300]))
        st, sb = cl.verb("project_expense", b, "submit")              # ... B now fits ...
        check(f"accounting {org}: expense B fits after A is cancelled", st == 200, (st, str(sb)[:300]))
        b = rec(sb).get("name", b)
        st, am = cl.verb("project_expense", a, "amend")               # ... and A comes back smaller
        am = rec(am)
        st, _ = cl.patch("project_expense", am.get("name", "x"), {"amount": cost - 400_000})
        st, sa2 = cl.verb("project_expense", am.get("name", "x"), "submit")
        check(f"accounting {org}: amended A of the rest submitted", st == 200, (st, str(sa2)[:300]))
        a2 = rec(sa2).get("name", "")
        names = [a, b, a2]
        eq(f"accounting {org}: cancel and amend in any order move the bill's cost once (Beban sewa nets to 0)", beban(names), 0)
        eq(f"accounting {org}: no cash moves for expenses on a bill", cash(names), 0)
        for n in (b, a2):
            cl.verb("project_expense", n, "cancel")
        eq(f"accounting {org}: cancelling them gives the bill's cost back to Beban sewa", beban(names), cost)


def scenario_non_pkp(api):
    """demo-jasa's second PT is not PKP: PPN on its vendor bills is a cost, never PPN masukan (audit M2)."""
    if CTX.get("site") != "demo-jasa":
        return
    k = CTX["kernel"]
    org2 = Api.login(k.base, k.owner_email, k.owner_pw, org="cv_contoh_pelatihan")
    if not check("accounting: owner signs in to the non-PKP PT", org2 is not None, "login refused"):
        return
    taxed = [b for b in docs(org2, "vendor_bill") if b["ppn"] > 0]
    lines = rows(org2, "gl_entry", "account == '11500'")
    check(f"accounting: non-PKP PT: {len(taxed)} taxed vendor bills, no PPN masukan line", not lines, [(l["voucher"], l["amount"]) for l in lines][:5])
    for b in taxed[:3]:
        got = sum(l["amount"] for l in rows(org2, "gl_entry", f"voucher == '{b['name']}' && entry == 'post'") if l["amount"] > 0)
        eq(f"accounting: non-PKP bill {b['name']}: cost = DPP + PPN", got, b["dpp"] + b["ppn"])
    gl2 = rows(org2, "gl_entry")
    if gl2:
        d0, d1 = month_of(gl2)
        st, rep = report(org2, d0, d1)
        eq("accounting: non-PKP PT balance sheet balances", (rep.get("balanced"), rep.get("difference")), (True, 0))


def scenario_period_close_and_opening(api, gl):
    """Tutup buku locks the dates it closes; Saldo awal posts the opening balance sheet (import)."""
    first = min(r["posting_date"] for r in gl)
    day = (datetime.date.fromisoformat(first) - datetime.timedelta(days=40)).isoformat()   # before any document
    later = (datetime.date.fromisoformat(day) + datetime.timedelta(days=1)).isoformat()
    st, ob = api.create("opening_balance", {"opening_date": day, "cash": 5_000_000})
    ob = (ob or {}).get("record", ob) or {}
    st, s1 = api.verb("opening_balance", ob.get("name", "x"), "submit")
    check("accounting: a Saldo awal before any document submits", st == 200, (st, s1))
    obn = ((s1 or {}).get("record", s1) or {}).get("name", ob.get("name"))
    lines = rows(api, "gl_entry", f"voucher == '{obn}'")
    eq("accounting: Saldo awal kas 5 juta: Kas debit, Ekuitas saldo awal kredit",
       sorted((l["account"], l["amount"]) for l in lines), [("11100", 5_000_000), ("31900", -5_000_000)])
    st, fut = api.create("period_close", {"closed_until": "2999-12-31"})
    check("accounting: Tutup buku for a future date is refused", st == 422, (st, str(fut)[:200]))
    st, pc = api.create("period_close", {"closed_until": day})
    pc = (pc or {}).get("record", pc) or {}
    st, s = api.verb("period_close", pc.get("name", "x"), "submit")
    check(f"accounting: Tutup buku sampai {day} submitted", st == 200, (st, s))
    pcn = ((s or {}).get("record", s) or {}).get("name", pc.get("name"))
    st, c = api.verb("opening_balance", obn, "cancel")
    msg = str(c)
    check("accounting: cancelling a document of a closed period is refused", st != 200 and "ditutup" in msg, (st, msg[:300]))
    st, ob2 = api.create("opening_balance", {"opening_date": day, "bank": 1_000})
    ob2 = (ob2 or {}).get("record", ob2) or {}
    st, s2 = api.verb("opening_balance", ob2.get("name", "x"), "submit")
    check("accounting: submitting a document dated in the closed period is refused", st != 200 and "ditutup" in str(s2), (st, str(s2)[:300]))
    st, ob3 = api.create("opening_balance", {"opening_date": later, "bank": 1_000})
    ob3 = (ob3 or {}).get("record", ob3) or {}
    st, s3 = api.verb("opening_balance", ob3.get("name", "x"), "submit")
    check("accounting: a document dated after the closed date still submits", st == 200, (st, str(s3)[:300]))
    st, c = api.verb("period_close", pcn, "cancel")
    check("accounting: cancelling Tutup buku opens the period", st == 200, (st, c))
    st, c = api.verb("opening_balance", obn, "cancel")
    check("accounting: after opening, the old document cancels", st == 200, (st, str(c)[:300]))
    lines = rows(api, "gl_entry", f"voucher == '{obn}'")
    eq("accounting: its reversal nets the voucher to 0 on the original date",
       (sum(l["amount"] for l in lines), {l["posting_date"] for l in lines}, len(lines)), (0, {day}, 4))
    ob3n = ((s3 or {}).get("record", s3) or {}).get("name", ob3.get("name"))
    api.verb("opening_balance", ob3n, "cancel")

    # import: Neraca awal from a spreadsheet arrives as a draft Saldo awal
    csv = ("Tanggal,Kas,Bank,Piutang,Persediaan,Aset tetap,Akumulasi penyusutan,Utang usaha,Utang bank,Utang lain,Modal\n"
           f"{day},2000000,15000000,0,7000000,40000000,10000000,3000000,20000000,0,20000000\n")
    st, pv = api.upload("/api/v1/imports/opening_balance_sheet", {}, "neraca-awal.csv", csv.encode())
    if not check("accounting: Neraca awal import preview without errors", st == 200 and pv.get("errors") == [], (st, pv)):
        return
    st, cm = api.call("POST", f"/api/v1/imports/opening_balance_sheet/{pv['id']}/commit")
    recs = (cm or {}).get("records", [])
    check("accounting: Neraca awal import commits one draft Saldo awal", st == 200 and len(recs) == 1, (st, cm))
    if not recs:
        return
    name = recs[0] if isinstance(recs[0], str) else recs[0].get("name")
    draft = api.get("opening_balance", name)
    eq("accounting: imported Saldo awal: equity difference = assets - liabilities - modal", draft.get("opening_equity"),
       2_000_000 + 15_000_000 + 7_000_000 + 40_000_000 - 10_000_000 - 3_000_000 - 20_000_000 - 20_000_000)
    opening_assets = 30_000_000
    if docs(api, "fixed_asset", "docstatus == 1 && source == 'opening'"):
        # module fixed_assets: old assets were brought in one by one, so Saldo awal may not carry them again (audit F5)
        st, s = api.verb("opening_balance", name, "submit")
        check("accounting: Saldo awal with fixed assets after per-asset opening assets: refused 422 (opening_twice)",
              st == 422 and "opening_twice" in str(s), (st, str(s)[:300]))
        api.patch("opening_balance", name, {"fixed_assets": 0, "accumulated_depreciation": 0})
        opening_assets = 0
    st, s = api.verb("opening_balance", name, "submit")
    check("accounting: imported Saldo awal submits", st == 200, (st, str(s)[:300]))
    name = ((s or {}).get("record", s) or {}).get("name", name)
    last = max(r["posting_date"] for r in rows(api, "gl_entry"))
    st, rep = report(api, day, last)
    eq("accounting: with the opening balance the balance sheet still balances", (rep.get("balanced"), rep.get("difference")), (True, 0))
    eq("accounting: fixed assets net of depreciation in the balance sheet", rep.get("fixed_assets_net"), opening_assets + fixed_assets_net(api, last))
    eq("accounting: opening stock value (a business with stock before the books) in Persediaan",
       sum(l["amount"] for l in rows(api, "gl_entry", f"voucher == '{name}' && account == '11400'")), 7_000_000)


SCENARIOS = [scenario_accounting]
