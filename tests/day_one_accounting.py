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
from collections import defaultdict

H = {}

STOCK_VOUCHERS = ("goods_receipt", "outlet_sales", "stock_adjustment", "stock_count", "stock_transfer",
                  "stock_transfer_receipt", "delivery_note", "sales_return", "outlet_return", "production_batch", "pos_sale")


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


def expected_pl(api, d0, d1):
    """The month's profit and loss from the documents (what an accountant would add up by hand)."""
    inm = lambda d: d0 <= (d or "") <= d1
    e = defaultdict(int)
    for s in docs(api, "outlet_sales"):
        if inm(s["date"]):
            e["revenue"] += s["net_total"] - s["ppn_in_sales"]
            e["cogs"] += s["cogs_total"]
            e["tax_expense"] += s["pph_final"]
    for s in docs(api, "pos_sale"):                     # a cashier receipt (module pos) books like a day of outlet_sales
        if inm(s["date"]):
            # PBJT is owed to the region; rounding books on 4-9400 net of its share of the PPN in the price
            por = _ppn_share(s["ppn_in_sales"], s["rounding"], s["grand_total"])
            e["revenue"] += s["grand_total"] - s["ppn_in_sales"] - s["pbjt"] - s["rounding"] + por
            e["other_income"] += s["rounding"] - por
            e["cogs"] += s["cogs_total"]
            e["tax_expense"] += s["pph_final"]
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
    returns = {r["name"]: r for r in docs(api, "sales_return")}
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
        if mv["voucher_type"] in ("sales_return", "outlet_return"):
            e["cogs"] -= mv["value"]
        elif mv["voucher_type"] in ("stock_count", "production_batch") or (
                mv["voucher_type"] == "stock_adjustment" and adj_reason.get(mv["voucher"]) != "consignment_return"):
            e["stock_loss"] -= mv["value"]
    for t in docs(api, "timesheet"):
        if inm(t["work_date"]):
            e["direct_labour"] += t["cost_amount"] or 0
    for b in docs(api, "production_batch"):
        if inm(b["production_date"]):
            e["direct_labour"] += b["labour_cost"] or 0
    for c in docs(api, "payroll_close"):                 # employer cost above the attendance already booked
        if inm(c["period_to"]):
            e["direct_labour"] += c["extra_cost"]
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
    for x in docs(api, "expense_claim"):                # module reimbursement: an approved claim, on its category's account
        if inm(x["claim_date"]):
            e["project_costs" if x["expense_account"] == "51400" else "operating_expenses"] += x["amount"]
    e["net_revenue"] = e["revenue"] - e["sales_returns"]
    e["net_profit"] = (e["net_revenue"] - e["cogs"] - e["stock_loss"] - e["direct_labour"] - e["project_costs"]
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
    for mv in (rows(api, "stock_move") if has(api, "stock_move") else []):
        if (mv["voucher_type"], mv["voucher"]) in live and upto(mv["posting_date"]):
            inv += mv["value"]
            if mv["voucher_type"] == "stock_adjustment" and adj_reason.get(mv["voucher"]) == "consignment_return":
                consign_back += mv["value"]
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
    for x in docs(api, "asset_disposal"):                # an asset sold on credit (module fixed_assets)
        if upto(x["disposal_date"]) and x.get("received_in") == "receivable":
            recv += x["proceeds"]
    for k in docs(api, "cash_advance"):                  # kasbon given to a worker: Piutang karyawan
        if upto(k["advance_date"]):
            recv += k["amount"]
    for c in docs(api, "payroll_close"):                 # kasbon repaid from wages; fee_only: the client funds the wages
        if upto(c["period_to"]):
            recv -= c["total_other_deduction"]
            if c["billing_mode"] == "fee_only":
                recv += c["total_employer_cost"]
    for p in docs(api, "payment"):
        if not upto(p["payment_date"]):
            continue
        if p["direction"] == "receive":
            recv -= p["amount"] + p["withheld_total"]
        else:
            pay -= p["amount"] + p["withheld_total"]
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
    for f in ("revenue", "sales_returns", "net_revenue", "cogs", "stock_loss", "direct_labour", "project_costs",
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
