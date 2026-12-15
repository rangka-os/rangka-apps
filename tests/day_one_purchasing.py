"""Day-one scenarios of supplier RFQs, quotation comparison and purchase returns (rangka-apps#170, module procurement
1.7), on demo-grosir (PKP, PPN 12% with DPP 11/12, accounting, FIFO valuation per item). Head office (Hendra) buys.

- RFQ: a request for quotation to three suppliers, sent (workflow transition kirim): WhatsApp links per supplier with
  the request written out, the portal page a supplier opens without signing in (only what is wanted, never the other
  suppliers or internal notes); quotations recorded and received; Perbandingan penawaran ranks them per stock unit;
  choosing the cheapest drafts the purchase order with its prices, marks the others not chosen and closes the RFQ, and
  a second choice is refused.
- Purchase return: goods received in two receipts of a FIFO item, the second billed. A return of billed goods takes
  the oldest FIFO layer out of stock and reduces the bill and the supplier's payable by its value with PPN; a return of
  unbilled goods reduces Utang belum ditagih. The journals (FIFO value, PPN masukan, the price difference on 5-1200,
  cost center), the guards (more than received, a receipt or a bill with a live return), and the cancellation that
  puts the same layers, the payable and the journal back. The same on an item at moving average.

Loaded by tests/day_one.py (bind() hands over its helpers).
"""
import urllib.parse

H = {}

_R = {"read"}
_RP = {"read", "print"}
_ALL = {"read", "create", "write", "delete", "submit", "cancel", "amend", "export", "print"}
MATRIX = {
    "supplier_rfq": {"purchasing_manager": _ALL, "head_office": _ALL, "finance_manager": _RP},
    "supplier_quotation": {"purchasing_manager": _ALL, "head_office": _ALL, "finance_manager": _RP},
    "purchase_return": {"purchasing_manager": _ALL, "head_office": _ALL, "finance_manager": _RP | {"export"}, "warehouse_staff": _RP},
    "procurement_guard": {"purchasing_manager": {"create"}, "head_office": {"create"}},   # never stored (a flow's refusal)
}

GUDANG = "OUT-01"


def bind(m):
    for k in ("ok", "fail", "gap", "check", "eq", "CTX", "Api", "installed", "check_print"):
        H[k] = getattr(m, k)
    globals().update(H)
    m.MATRIX.update(MATRIX)


def rec(x):
    return (x or {}).get("record", x) or {}


def code(resp):
    return ((resp or {}).get("error") or {}).get("code") or ""


def rules(resp):
    return [e.get("rule") for e in (resp or {}).get("errors", [])] if isinstance(resp, dict) else []


def msgs(resp):
    out = [((resp or {}).get("error") or {}).get("message") or ""] if isinstance(resp, dict) else []
    out += [e.get("message") or "" for e in (resp or {}).get("errors", [])] if isinstance(resp, dict) else []
    return " | ".join(out)


def transition(cl, model, name, tname, values=None):
    body = {"transition": tname}
    if values:
        body["values"] = values
    return cl.call("POST", f"/api/v1/r/{model}/{Api.q(name)}/transition", body)


def submit(cl, model, body):
    st, r = cl.create(model, body)
    if st != 201:
        return st, r
    return cl.verb(model, rec(r)["name"], "submit")


def gl(api, voucher, account=None):
    w = f"voucher == '{voucher}'" + (f" && account == '{account}'" if account else "")
    return sum(r["amount"] for r in api.find("gl_entry", w))


def layers(api, outlet, item):
    rows = api.find("stock_layer", f"outlet == '{outlet}' && item == '{item}' && (qty != 0 || value != 0)")
    rows.sort(key=lambda r: r["name"])
    return [(round(r["qty"], 6), r["value"]) for r in rows]


def balance(api, outlet, item):
    rows = api.find("stock_balance", f"outlet == '{outlet}' && item == '{item}'")
    return (round(rows[0]["qty"], 6), rows[0]["value"]) if rows else (0, 0)


def new_item(api, name, method):
    b = api.get("item", "BRG-0001")
    st, r = api.create("item", {"item_name": name, "kind": "good", "stock_uom": b.get("stock_uom"), "rate": 5000,
                                "rate_wholesale": 4800, "rate_agent": 4600})
    if not check(f"purchasing: item '{name}' -> 201", st == 201, (st, r)):
        return None
    if method:
        st, v = api.create("item_valuation", {"item": rec(r)["name"], "valuation_method": method})
        if not check(f"purchasing: item '{name}' valued {method} -> 201", st == 201, (st, v)):
            return None
    return rec(r)["name"]


# ---------- RFQ, quotations, comparison, award

def scenario_rfq_to_po_grosir(api):
    hq = CTX.get("hq")
    if not hq:
        fail("purchasing: head office signed in", CTX.get("login_error"))
        return
    a, b = "BRG-0001", "BRG-0002"
    st, r = api.patch("vendor", "VND-0002", {"phone": "0812-3456-7890"})
    check("rfq: (setup) the first supplier has a mobile number", st == 200, (st, r))
    api.patch("vendor", "VND-0003", {"phone": "+62 813 1111 2222"})
    api.patch("vendor", "VND-0004", {"phone": ""})
    body = {"subject": "Stok sabun dan minyak Desember", "outlet": GUDANG, "rfq_date": "2026-11-20", "reply_by": "2026-11-25",
            "needed_by": "2099-12-01", "terms": "Harga franco gudang Bandung",
            "items": [{"item": a, "qty": 100, "spec": "Kemasan 1 kg"}, {"item": b, "qty": 50}],
            "vendors": [{"vendor": "VND-0002"}, {"vendor": "VND-0003"}, {"vendor": "VND-0004"}], "notes": "RAHASIA-INTERNAL"}
    st, bad = hq.create("supplier_rfq", dict(body, vendors=[{"vendor": "VND-0002"}, {"vendor": "VND-0002"}]))
    check("rfq: the same supplier twice -> 422 vendor_once", st == 422 and "vendor_once" in rules(bad), (st, bad))
    st, bad = hq.create("supplier_rfq", dict(body, reply_by="2026-11-19"))
    check("rfq: a reply date before the RFQ -> 422 reply_after_rfq", st == 422 and "reply_after_rfq" in rules(bad), (st, bad))
    st, r = hq.create("supplier_rfq", body)
    if not check("rfq: head office drafts an RFQ to three suppliers -> 201", st == 201, (st, r)):
        return
    draft = rec(r)["name"]
    eq("rfq: a new RFQ starts in Draft", rec(r).get("state"), "draft")
    st, resp = hq.verb("supplier_rfq", draft, "submit")
    check("rfq: a plain submit is refused: the RFQ is sent with Kirim ke pemasok (409 transition_required)",
          st == 409 and code(resp) == "transition_required", (st, resp))
    st, resp = transition(hq, "supplier_rfq", draft, "kirim")
    if not check("rfq: Kirim ke pemasok submits the RFQ -> 200", st == 200, (st, resp)):
        return
    rfq = rec(resp)
    name = rfq["name"]
    eq("rfq: sent RFQ is submitted and waiting for quotations", (rfq.get("docstatus"), rfq.get("state")), (1, "open"))
    check("rfq: numbered RFQ-YYYY-#####", name.startswith("RFQ-"), name)
    links = rfq.get("send_links") or ""
    check("rfq: a WhatsApp link per supplier with a number (08... and +62 ... both as 62...)",
          "https://wa.me/6281234567890?text=" in links and "https://wa.me/6281311112222?text=" in links, links)
    check("rfq: a supplier without a number gets no link", "(tanpa nomor WhatsApp)" in links and links.count("wa.me/") == 2, links)
    eq("rfq: one markdown list line per supplier", [ln[:3] for ln in links.split("\n")], ["- [", "- [", "- P"])
    text = urllib.parse.unquote_plus(links.split("?text=", 1)[1].split(")", 1)[0]) if "?text=" in links else ""
    check("rfq: the WhatsApp message carries the subject, the items, the quantities and the reply date",
          "Stok sabun dan minyak Desember" in text and "100" in text and "50" in text and "2026-11-25" in text and "franco" in text
          and "Kemasan 1 kg" in text and "UOM-" not in text, text)

    # portal: one link shared with the suppliers
    st, link = api.call("POST", "/api/v1/portal/permintaan_penawaran/links", {"record": name})
    if check("rfq portal: head office's owner makes a supplier link (201)", st == 201 and "/permintaan_penawaran/" in link.get("path", ""), (st, link)):
        st, d = Api(api.base).call("GET", link["path"] + "/data")
        lines = ((d or {}).get("lines") or {}).get("rows", [])
        check("rfq portal: a supplier opens it without signing in and sees the two items", st == 200 and len(lines) == 2, (st, d))
        raw = str(d)
        check("rfq portal: never the other suppliers, their numbers or internal notes",
              not any(x in raw for x in ("RAHASIA-INTERNAL", "VND-0003", "6281311112222", "Contoh Minuman")), raw[:400])
        st, ptxt, _ = Api(api.base).html(link["path"] + "/print")
        check("rfq portal: the printable RFQ opens", st == 200 and name in ptxt, (st, ptxt[:200]))
    check_print("rfq print", hq, "supplier_rfq", name, "", [name, "Permintaan penawaran", "Kemasan 1 kg", "franco"], ["RAHASIA-INTERNAL", "VND-0003"])

    # quotations
    def quote(vendor, ra, rb, **extra):
        body = dict({"supplier_rfq": name, "vendor": vendor, "quote_date": "2026-11-22", "valid_until": "2099-12-31", "lead_time_days": 3,
                     "items": [{"item": a, "qty": 100, "rate": ra}, {"item": b, "qty": 50, "rate": rb}]}, **extra)
        st, r = hq.create("supplier_quotation", body)
        if not check(f"rfq: quotation of {vendor} recorded -> 201", st == 201, (st, r)):
            return None
        st, r = transition(hq, "supplier_quotation", rec(r)["name"], "terima")
        if not check(f"rfq: quotation of {vendor} received (terima) -> 200", st == 200 and rec(r).get("state") == "received", (st, r)):
            return None
        return rec(r)

    st, bad = hq.create("supplier_quotation", {"supplier_rfq": name, "vendor": "VND-0002", "items": [{"item": "BRG-0003", "qty": 1, "rate": 1}]})
    check("rfq: an item not asked for -> 422 items_on_rfq", st == 422 and "items_on_rfq" in rules(bad), (st, bad))
    st, bad = hq.create("supplier_quotation", {"supplier_rfq": draft, "vendor": "VND-0002", "items": [{"item": a, "qty": 1, "rate": 1}]})
    check("rfq: a quotation for an RFQ not sent -> refused", st in (404, 422), (st, bad))
    q2 = quote("VND-0002", 10_000, 21_000)
    q3 = quote("VND-0003", 9_500, 22_000)
    q4 = quote("VND-0004", 11_000, 20_000, valid_until="2026-11-23")
    if not (q2 and q3 and q4):
        return
    eq("rfq: PPN of a PKP supplier on the quotation: round(1.950.000 x 11/12 x 12%)", (q3["subtotal"], q3["ppn"], q3["grand_total"]), (2_050_000, 225_500, 2_275_500))

    st, rep = api.call("GET", f"/api/v1/reports/perbandingan_penawaran?p.rfq={Api.q(name)}")
    if check("rfq: Perbandingan penawaran runs for the RFQ -> 200", st == 200 and isinstance(rep, dict), (st, rep)):
        cols = [c["name"] for c in rep.get("columns", [])]
        rows = [dict(zip(cols, r)) for r in rep.get("rows", [])]
        eq("rfq: one row per item and supplier", len(rows), 6)
        got = [(x["item"], x["vendor"], x["peringkat"], x["selisih"]) for x in rows]
        eq("rfq: cheapest first per item, rank and difference from the cheapest per stock unit", got,
           [(a, "VND-0003", 1, 0), (a, "VND-0002", 2, 500), (a, "VND-0004", 3, 1500),
            (b, "VND-0004", 1, 0), (b, "VND-0002", 2, 1000), (b, "VND-0003", 3, 2000)])
    st, rep = CTX["fm"].call("GET", f"/api/v1/reports/perbandingan_penawaran?p.rfq={Api.q(name)}") if CTX.get("fm") else (None, None)
    check("rfq: finance may read the comparison", st == 200, (st, rep))
    st, rep = CTX["sm"].call("GET", f"/api/v1/reports/perbandingan_penawaran?p.rfq={Api.q(name)}") if CTX.get("sm") else (None, None)
    check("rfq: the sales manager may not (403)", st == 403, (st, rep))

    st, r = transition(hq, "supplier_quotation", q4["name"], "pilih")
    check("rfq: a quotation past its validity cannot be chosen (422 transition_condition)", st == 422 and code(r) == "transition_condition", (st, r))
    import day_one_automation
    day_one_automation.room_for_notices(api, need=5)
    st, r = transition(hq, "supplier_quotation", q3["name"], "pilih")
    if not check("rfq: head office chooses the cheapest total (pilih) -> 200", st == 200 and rec(r).get("state") == "awarded", (st, r)):
        return
    eq("rfq: the RFQ moved to Sudah dipilih", (api.get("supplier_rfq", name) or {}).get("state"), "awarded")
    eq("rfq: the other quotations are Tidak dipilih", [(api.get("supplier_quotation", q["name"]) or {}).get("state") for q in (q2, q4)], ["lost", "lost"])
    pos = api.find("purchase_order", f"supplier_quotation == '{q3['name']}'")
    if not check("rfq: one draft purchase order from the chosen quotation", len(pos) == 1, pos):
        return
    po = api.get("purchase_order", pos[0]["name"])
    eq("rfq: the PO takes the supplier, the outlet, the prices and the PPN of the quotation",
       (po["docstatus"], po["vendor"], po["outlet"], [(i["item"], i["qty"], i["rate"]) for i in po["items"]], po["tax_rate"], po["grand_total"]),
       (0, "VND-0003", GUDANG, [(a, 100, 9_500), (b, 50, 22_000)], q3["tax_rate"], 2_275_500))
    eq("rfq: delivery on the RFQ's needed-by date", po.get("delivery_date"), "2099-12-01")
    got = day_one_automation.inbox(api, "app.procurement.po_from_quotation")
    check("rfq: the owner is told a draft PO was made from the chosen quotation (notice po_from_quotation)",
          any(po["name"] in str(n.get("link", "")) for n in got), got[:2])
    st, r = transition(hq, "supplier_quotation", q2["name"], "pilih")
    check("rfq: a second choice on the same RFQ is refused", st in (409, 422), (st, r))
    st, r = hq.verb("purchase_order", po["name"], "submit")
    check("rfq: head office submits the PO made from the quotation -> 200", st == 200, (st, r))
    st, r = hq.patch("purchase_order", (rec(r) or {}).get("name", po["name"]), {"notes": "x"})
    check("rfq: (the submitted PO is immutable)", st == 409, (st, r))

    # an RFQ closed without a winner takes no choice
    st, r = hq.create("supplier_rfq", dict(body, subject="RFQ tanpa pemenang"))
    st, r = transition(hq, "supplier_rfq", rec(r).get("name", ""), "kirim")
    other = rec(r).get("name", "")
    st, q = hq.create("supplier_quotation", {"supplier_rfq": other, "vendor": "VND-0002", "items": [{"item": a, "qty": 100, "rate": 1}]})
    st, q = transition(hq, "supplier_quotation", rec(q).get("name", ""), "terima")
    st, r = transition(hq, "supplier_rfq", other, "tutup")
    check("rfq: an RFQ closed without a winner (tutup) -> 200", st == 200 and rec(r).get("state") == "closed", (st, r))
    st, r = transition(hq, "supplier_quotation", rec(q).get("name", ""), "pilih")
    check("rfq: a quotation of a closed RFQ cannot be chosen (422 transition_condition)", st == 422 and code(r) == "transition_condition", (st, r))
    st, r = hq.create("supplier_quotation", {"supplier_rfq": other, "vendor": "VND-0003", "items": [{"item": a, "qty": 100, "rate": 1}]})
    check("rfq: nor take new quotations (422 rfq_open)", st == 422 and "rfq_open" in rules(r), (st, r))


# ---------- purchase returns

def _receipt(hq, item, qty, rate, vendor="VND-0002"):
    st, r = submit(hq, "goods_receipt", {"vendor": vendor, "outlet": GUDANG, "received_on": "2026-11-20", "items": [{"item": item, "qty": qty, "rate": rate}]})
    check(f"return: receipt {qty} @ {rate} -> 200", st == 200, (st, r))
    return rec(r).get("name") if st == 200 else None


def _bill(hq, gr, item, qty, rate, vendor="VND-0002"):
    st, r = submit(hq, "vendor_bill", {"vendor": vendor, "goods_receipt": gr, "bill_no": f"FP-{gr}", "bill_date": "2026-11-21",
                                       "items": [{"item": item, "qty": qty, "rate": rate}]})
    check(f"return: bill of {gr} -> 200", st == 200, (st, r))
    return rec(r) if st == 200 else None


def scenario_purchase_return_grosir(api):
    """Acceptance (rangka-apps#170): a return posts stock out and reduces the payable.

    FIFO item at the warehouse:        kernel (moving average)      FIFO layers
      gr1 +10 @ 1.000                  10  10.000                   (10, 10.000)
      gr2 +10 @ 1.300, billed          20  23.000 avg 1.150         (10, 10.000) (10, 13.000)
      return 4 of gr2 with its bill    -4.600 -> 16 18.400          -4.000 (the oldest layer)  -> (6, 6.000) (10, 13.000)
        nota retur: 4 x 1.300 = 5.200, PPN round(5.200 x 11/12 x 12%) = 572, total 5.772 off the bill and the payable
        journal: 1-1400 -4.000, 2-1100 +5.772, 1-1500 -572, 5-1200 -1.200 (5.200 returned for 4.000 of stock)
      return 2 of gr1, not billed      -2.300 -> 14 16.100          -2.000                     -> (4, 4.000) (10, 13.000)
        journal: 1-1400 -2.000, 2-1150 +2.000 (no PPN, no difference)
      the billed return cancelled      +4.600 -> 18 20.700          the 4 back into their layer -> (8, 8.000) (10, 13.000)
    """
    hq = CTX.get("hq")
    if not hq:
        fail("purchasing: head office signed in", CTX.get("login_error"))
        return
    item = new_item(api, "Sabun uji retur FIFO", "fifo")
    avg_item = new_item(api, "Sabun uji retur rata-rata", "moving_average")
    if not (item and avg_item):
        return
    gr1 = _receipt(hq, item, 10, 1000)
    gr2 = _receipt(hq, item, 10, 1300)
    if not (gr1 and gr2):
        return
    bill = _bill(hq, gr2, item, 10, 1300)
    if not bill:
        return
    out0 = (api.get("vendor", "VND-0002") or {}).get("outstanding", 0)
    st, ccr = api.create("cost_center", {"cost_center_name": "Pembelian (uji retur)"}) if installed(api, "cost_center") else (None, {})
    cc = rec(ccr).get("name", "")

    body = {"goods_receipt": gr2, "return_date": "2026-11-22", "reason": "damaged", "items": [{"item": item, "qty": 4}]}
    st, r = hq.create("purchase_return", dict(body, items=[{"item": item, "qty": 11}]))
    check("return: more than the receipt brought in -> 422 within_receipt", st == 422 and "within_receipt" in rules(r), (st, r))
    st, r = hq.create("purchase_return", dict(body, items=[{"item": avg_item, "qty": 1}]))
    check("return: an item not on the receipt -> 422 items_on_receipt", st == 422 and "items_on_receipt" in rules(r), (st, r))
    st, r = hq.create("purchase_return", dict(body, vendor_bill=bill["name"], cost_center=cc))
    if not check("return: head office drafts the return of 4 against the bill -> 201", st == 201, (st, r)):
        return
    ret = rec(r)
    eq("return: vendor, outlet and order from the receipt", (ret.get("vendor"), ret.get("outlet")), ("VND-0002", GUDANG))
    eq("return: value at the receipt's price, PPN at the bill's rate and DPP factor", (ret["return_value"], ret["ppn"], ret["return_total"]), (5200, 572, 5772))
    d = api.get("purchase_return", ret["name"])
    eq("return: the allocation row names the bill for the nota retur's total (flow)", [(x["vendor_bill"], x["amount"]) for x in d.get("allocations", [])], [(bill["name"], 5772)])
    st, r = hq.patch("purchase_return", ret["name"], {"items": [{"item": item, "qty": 2}]})
    d = api.get("purchase_return", ret["name"])
    eq("return: changing the quantity keeps the allocation equal to the new total", [x["amount"] for x in d.get("allocations", [])], [d.get("return_total")])
    hq.patch("purchase_return", ret["name"], {"items": [{"item": item, "qty": 4}]})
    st, r = hq.verb("purchase_return", ret["name"], "submit")
    if not check("return: submitted -> 200", st == 200, (st, r)):
        return
    rn = rec(r).get("name", ret["name"])
    check("return: numbered RB-YYYY-#####", rn.startswith("RB-"), rn)
    eq("return: kernel stock after the return (16, 18.400)", balance(api, GUDANG, item), (16, 18400))
    eq("return: the FIFO return took the oldest layer", layers(api, GUDANG, item), [(6, 6000), (10, 13000)])
    sv = api.find("stock_valuation", f"voucher == '{rn}'")
    eq("return: FIFO value of the move (qty, move value, FIFO value, difference)", [(round(x["qty"], 6), x["move_value"], x["fifo_value"], x["difference"]) for x in sv], [(-4, -4600, -4000, 600)])
    eq("return: its stock value on the nota retur is the FIFO 4.000 (rangka-os contract 0141)", api.get("purchase_return", rn).get("stock_value"), 4000)
    b = api.get("vendor_bill", bill["name"])
    eq("return: the bill's outstanding dropped by the nota retur (paid_amount includes it)", (b["paid_amount"], b["outstanding"]), (5772, bill["amount_due"] - 5772))
    eq("return: the supplier's payable dropped by 5.772", (api.get("vendor", "VND-0002") or {}).get("outstanding"), out0 - 5772)
    want = {"11400": -4000, "21100": 5772, "11500": -572, "21150": 0, "51200": -1200}
    eq("return: journal of the billed return", {k: gl(api, rn, k) for k in want}, want)
    lines = api.find("gl_entry", f"voucher == '{rn}'")
    eq("return: the voucher balances", sum(x["amount"] for x in lines), 0)
    if cc:
        eq("return: every line carries the return's cost center", sorted({x["cost_center"] for x in lines}), [cc])
    check_print("nota retur", hq, "purchase_return", rn, "", [rn, "Nota retur", "Sabun uji retur FIFO", "Rp 5.772", "FP-" + gr2], ["Barang ini belum ditagih"])

    st, r = hq.verb("vendor_bill", bill["name"], "cancel")
    check("return: the bill cannot be cancelled while the return reduces it (409 has_payments)", st == 409 and code(r) == "has_payments", (st, r))
    st, r = hq.verb("goods_receipt", gr2, "cancel")
    check("return: nor the receipt (procurement_guard receipt_returned)", st in (409, 422) and "retur pembelian" in msgs(r), (st, r))
    st, r = submit(hq, "purchase_return", dict(body, items=[{"item": item, "qty": 7}]))
    check("return: a second return beyond what is left of the receipt is refused at submit (4 + 7 > 10)",
          st in (409, 422) and "melebihi barang yang diterima" in msgs(r), (st, r))
    st, r = hq.create("purchase_return", dict(body, vendor_bill=bill["name"], items=[{"item": item, "qty": 6}]))
    st2, r2 = hq.create("purchase_return", dict(body, goods_receipt=gr1, vendor_bill=bill["name"]))
    check("return: a bill that is not of this receipt -> 422 bill_matches", st2 == 422 and "bill_matches" in rules(r2), (st2, r2))
    if st == 201:
        hq.call("DELETE", f"/api/v1/r/purchase_return/{Api.q(rec(r)['name'])}")

    # unbilled goods
    st, r = submit(hq, "purchase_return", {"goods_receipt": gr1, "return_date": "2026-11-22", "reason": "quality", "items": [{"item": item, "qty": 2}]})
    if not check("return: 2 of the unbilled receipt -> 200", st == 200, (st, r)):
        return
    rn2 = rec(r)["name"]
    eq("return: unbilled goods carry no PPN (total = value)", (rec(r)["return_value"], rec(r)["ppn"], rec(r)["return_total"], rec(r)["amount"]), (2000, 0, 2000, 0))
    eq("return: layers after the unbilled return", layers(api, GUDANG, item), [(4, 4000), (10, 13000)])
    want = {"11400": -2000, "21100": 0, "21150": 2000, "51200": 0}
    eq("return: journal of the unbilled return: Utang belum ditagih", {k: gl(api, rn2, k) for k in want}, want)
    check_print("nota retur (unbilled)", hq, "purchase_return", rn2, "", ["Barang ini belum ditagih"])

    # cancel the billed one
    st, r = hq.verb("purchase_return", rn, "cancel")
    if not check("return: the billed return cancelled -> 200", st == 200, (st, r)):
        return
    eq("return: the units come back into the layer they left", layers(api, GUDANG, item), [(8, 8000), (10, 13000)])
    eq("return: kernel stock after the cancel", balance(api, GUDANG, item), (18, 20700))
    b = api.get("vendor_bill", bill["name"])
    eq("return: the bill is owed again in full", (b["paid_amount"], b["outstanding"]), (0, bill["amount_due"]))
    eq("return: the supplier's payable is back", (api.get("vendor", "VND-0002") or {}).get("outstanding"), out0)
    eq("return: the cancel reverses the journal", {k: gl(api, rn, k) for k in ("11400", "21100", "11500", "51200")}, {"11400": 0, "21100": 0, "11500": 0, "51200": 0})

    # an item at moving average: the stock leaves at the kernel's value
    gr3 = _receipt(hq, avg_item, 10, 2000)
    gr4 = _receipt(hq, avg_item, 10, 2600)
    if gr3 and gr4:
        st, r = submit(hq, "purchase_return", {"goods_receipt": gr4, "return_date": "2026-11-23", "items": [{"item": avg_item, "qty": 5}]})
        if check("return: moving-average item, 5 of the 2.600 receipt -> 200", st == 200, (st, r)):
            rn3 = rec(r)["name"]
            eq("return: stock value out at the average 2.300 (cogs)", (rec(r).get("stock_value"), balance(api, GUDANG, avg_item)), (11500, (15, 34500)))
            eq("return: no FIFO rows for an item at moving average", api.find("stock_valuation", f"voucher == '{rn3}'"), [])
            want = {"11400": -11500, "21150": 13000, "51200": -1500}
            eq("return: journal: 13.000 returned for 11.500 of stock, 1.500 on 5-1200", {k: gl(api, rn3, k) for k in want}, want)

    # who may
    fm = CTX.get("fm")
    if fm:
        st, r = fm.create("purchase_return", body)
        check("return: finance reads returns but does not make them (403)", st == 403, (st, r))


def scenario_purchase_return_fnb(api):
    """demo-fnb is not PKP: its bills from a PKP supplier book their PPN into HPP (5-1100), so the nota retur gives the
    PPN back there. Dago staff receive goods but do not return them (head office does)."""
    hq, dago = CTX.get("hq"), CTX.get("staff_dago")
    if not (hq and dago):
        fail("purchasing: fnb members signed in", CTX.get("login_error"))
        return
    outlet = "OUT-02"
    item = new_item(api, "Kecap uji retur", None)
    if not item:
        return
    st, r = submit(dago, "goods_receipt", {"vendor": "VND-0002", "outlet": outlet, "received_on": "2026-11-20", "items": [{"item": item, "qty": 12, "rate": 2500}]})
    if not check("return fnb: Dago staff receive 12 @ 2.500 from a PKP supplier -> 200", st == 200, (st, r)):
        return
    gr = rec(r)["name"]
    bill = _bill(hq, gr, item, 12, 2500)
    if not bill:
        return
    eq("return fnb: the bill carries the supplier's PPN (12% on DPP 11/12)", (bill["dpp"], bill["ppn"]), (30000, 3300))
    body = {"goods_receipt": gr, "return_date": "2026-11-21", "reason": "expired", "vendor_bill": bill["name"], "items": [{"item": item, "qty": 2}]}
    st, r = dago.create("purchase_return", body)
    check("return fnb: outlet staff may not make a purchase return (403)", st == 403, (st, r))
    st, r = submit(hq, "purchase_return", body)
    if not check("return fnb: head office returns 2 against the bill -> 200", st == 200, (st, r)):
        return
    rn = rec(r)["name"]
    eq("return fnb: nota retur 5.000 + PPN 550", (rec(r)["return_value"], rec(r)["ppn"], rec(r)["return_total"]), (5000, 550, 5550))
    want = {"11400": -5000, "21100": 5550, "51100": -550, "11500": 0, "51200": 0}
    eq("return fnb: journal of a business that is not PKP: the PPN back off HPP", {k: gl(api, rn, k) for k in want}, want)
    eq("return fnb: the bill's outstanding dropped by 5.550", (api.get("vendor_bill", bill["name"]) or {}).get("outstanding"), bill["amount_due"] - 5550)


SCENARIOS = {
    "demo-grosir": [scenario_rfq_to_po_grosir, scenario_purchase_return_grosir],
    "demo-fnb": [scenario_purchase_return_fnb],
}
