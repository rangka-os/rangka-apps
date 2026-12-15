"""Day-one scenarios of FIFO stock valuation (rangka-apps#168, docs/stock-valuation.md): the same fixture sequence run on
an item valued at moving average and on one valued FIFO, with the known results of both, through every posting path
that moves stock, and the journals that follow FIFO for the FIFO item.

- demo-grosir: goods receipt, delivery note, stock adjustment, sales return, stock count, two-step transfer and its
  receipt, negative stock filled by the next receipt, and cancellations (adjustment, sales return) that put back the
  exact layers. Members: head office (Hana) and the sales manager (delivery notes and returns).
- demo-fnb: daily outlet sales (through a recipe) and a return to stock, then (last, after the books) the business
  switched to FIFO: existing stock becomes the first layer at its moving-average value, and the switch back is refused.
- demo-kasir: a cashier receipt (pos_sale) and its void.
- demo-produksi: a production batch whose output takes the FIFO cost of its materials, and its cancellation.

Loaded by tests/day_one.py (bind() hands over its helpers).
"""
H = {}

_R = {"read"}
_RC = {"read", "create"}
_RCW = {"read", "create", "write"}
MATRIX = {
    # an item's own method: head office or finance; every role whose documents move stock reads it
    "item_valuation": {"head_office": {"read", "create", "write", "delete", "export"}, "finance_manager": {"read", "create", "write", "delete", "export"},
                       "purchasing_manager": _R, "sales_manager": _R, "outlet_staff": _R, "warehouse_staff": _R, "cashier": _R},
    # the business's valuation method: head office or finance set it; every role whose documents move stock reads it
    "stock_setting": {"head_office": _RCW, "finance_manager": _RCW, "purchasing_manager": _R, "sales_manager": _R,
                      "outlet_staff": _R, "warehouse_staff": _R, "cashier": _R},
    # written by flow stock_fifo_move as whoever moves the stock (all fields read_only)
    "stock_layer": {"head_office": _RCW | {"export"}, "finance_manager": {"read", "export"}, "purchasing_manager": _RCW, "sales_manager": _RCW,
                    "outlet_staff": _RCW, "warehouse_staff": _RCW, "cashier": _RCW},
    # append_only (contract 0026): /meta reports no create; the create grant is what the flow needs
    "stock_layer_use": {"head_office": _RC | {"export"}, "finance_manager": {"read", "export"}, "purchasing_manager": _RC, "sales_manager": _RC,
                        "outlet_staff": _RC, "warehouse_staff": _RC, "cashier": _RC},
    "stock_valuation": {"head_office": _RC | {"export"}, "finance_manager": {"read", "export"}, "purchasing_manager": _RC, "sales_manager": _RC,
                        "outlet_staff": _RC, "warehouse_staff": _RC, "cashier": _RC},
}
APPEND_ONLY = {"stock_layer_use", "stock_valuation"}


def bind(m):
    for k in ("ok", "fail", "gap", "check", "eq", "CTX", "Api", "denied", "installed", "decide"):
        H[k] = getattr(m, k)
    globals().update(H)
    m.MATRIX.update(MATRIX)
    m.APPEND_ONLY.update(APPEND_ONLY)


def rec(x):
    return (x or {}).get("record", x) or {}


def code(resp):
    return ((resp or {}).get("error") or {}).get("code") or ""


def rules(resp):
    return [e.get("rule") for e in (resp or {}).get("errors", [])] if isinstance(resp, dict) else []


def layers(api, outlet, item):
    """The open FIFO layers of an outlet and item, oldest first: [(qty, value)]."""
    rows = api.find("stock_layer", f"outlet == '{outlet}' && item == '{item}' && (qty != 0 || value != 0)")
    rows.sort(key=lambda r: r["name"])
    return [(round(r["qty"], 6), r["value"]) for r in rows]


def balance(api, outlet, item):
    rows = api.find("stock_balance", f"outlet == '{outlet}' && item == '{item}'")
    return (round(rows[0]["qty"], 6), rows[0]["value"]) if rows else (0, 0)


def valuation(api, voucher, item):
    """[(qty, move value, FIFO value, difference)] of a document's moves of an item, in move order."""
    rows = api.find("stock_valuation", f"voucher == '{voucher}' && item == '{item}'")
    rows.sort(key=lambda r: r["name"])
    return [(round(r["qty"], 6), r["move_value"], r["fifo_value"], r["difference"]) for r in rows]


def gl(api, voucher, account):
    """The sum of a voucher's journal lines on one account (post and reverse)."""
    return sum(r["amount"] for r in api.find("gl_entry", f"voucher == '{voucher}' && account == '{account}'"))


def invariants(api, item, outlets, label):
    """Every layer is the sum of its uses; the open layers of each outlet hold its stock balance's quantity."""
    bad = []
    for lay in api.find("stock_layer", f"item == '{item}'"):
        uses = api.find("stock_layer_use", f"layer == '{lay['name']}'")
        if round(sum(u["qty"] for u in uses), 6) != round(lay["qty"], 6) or sum(u["value"] for u in uses) != lay["value"]:
            bad.append((lay["name"], lay["qty"], lay["value"], [(u["kind"], u["qty"], u["value"]) for u in uses]))
    check(f"{label}: every layer is the sum of its uses", not bad, bad[:3])
    for o in outlets:
        eq(f"{label}: the layers at {o} hold its stock quantity", round(sum(q for q, _ in layers(api, o, item)), 6), balance(api, o, item)[0])


def submit(cl, model, body):
    """Create and submit; (status, record or response)."""
    st, r = cl.create(model, body)
    if st != 201:
        return st, r
    st, r = cl.verb(model, rec(r)["name"], "submit")
    return st, r


def set_method(api, item, method):
    """The item's own valuation method (item_valuation; no record = follow the business). (status, response)."""
    rows = api.find("item_valuation", f"item == '{item}'")
    if rows:
        return api.patch("item_valuation", rows[0]["name"], {"valuation_method": method})
    return api.create("item_valuation", {"item": item, "valuation_method": method})


def new_item(api, name, method, base="BRG-0001", **extra):
    """A new item; method 'business' leaves it following the business, else it gets its own item_valuation."""
    b = api.get("item", base)
    body = {"item_name": name, "kind": "good", "stock_uom": b.get("stock_uom"), "rate": 5000}
    body.update(extra)
    st, r = api.create("item", body)
    if not check(f"fifo: item '{name}' -> 201", st == 201, (st, r)):
        return None
    if method != "business":
        st, v = set_method(api, rec(r)["name"], method)
        if not check(f"fifo: item '{name}' valued {method} -> 201", st == 201, (st, v)):
            return None
    return rec(r).get("name")


# ---------- demo-grosir: the fixture sequence on a moving-average item and a FIFO item

GUDANG, KANVAS = "OUT-01", "OUT-02"


def _sequence(api, hq, sm, item, vendor, tag):
    """Runs the fixture sequence on one item; returns {step: document name} (missing steps stop the sequence)."""
    docs = {}

    def rcpt(step, outlet, qty, rate):
        st, r = submit(hq, "goods_receipt", {"vendor": vendor, "outlet": outlet, "received_on": "2026-11-10", "items": [{"item": item, "qty": qty, "rate": rate}]})
        if check(f"fifo {tag}: {step} receipt {qty} @ {rate} at {outlet} -> 200", st == 200, (st, r)):
            docs[step] = rec(r)["name"]
        return st == 200

    def deliver(step, outlet, qty):
        st, so = submit(sm, "customer_order", {"customer": "CUST-0001", "po_number": f"FIFO-{tag}-{step}", "po_date": "2026-11-10",
                                               "items": [{"item": item, "qty": qty}]})
        if not check(f"fifo {tag}: {step} order submitted", st == 200, (st, so)):
            return False
        st, r = submit(sm, "delivery_note", {"customer_order": rec(so)["name"], "outlet": outlet, "delivery_date": "2026-11-11", "items": [{"item": item, "qty": qty}]})
        if check(f"fifo {tag}: {step} delivery note {qty} from {outlet} (sales manager) -> 200", st == 200, (st, r)):
            docs[step] = rec(r)["name"]
        return st == 200

    if not (rcpt("gr1", GUDANG, 10, 1000) and rcpt("gr2", GUDANG, 10, 1300) and deliver("dn1", GUDANG, 15) and rcpt("gr3", GUDANG, 10, 1600)):
        return docs
    st, r = submit(hq, "stock_adjustment", {"outlet": GUDANG, "adjustment_date": "2026-11-12", "reason": "waste", "items": [{"item": item, "qty": 7}]})
    if not check(f"fifo {tag}: adj waste 7 -> 200", st == 200, (st, r)):
        return docs
    docs["adj"] = rec(r)["name"]
    st, r = submit(sm, "sales_return", {"delivery_note": docs["dn1"], "return_date": "2026-11-13", "outlet": GUDANG,
                                        "items": [{"item": item, "qty": 3, "condition": "good"}]})
    if not check(f"fifo {tag}: sales return 3 of the delivery note (sales manager) -> 200", st == 200, (st, r)):
        return docs
    docs["sr"] = rec(r)["name"]
    st, r = hq.verb("stock_adjustment", docs["adj"], "cancel")
    if not check(f"fifo {tag}: the waste adjustment cancelled -> 200", st == 200, (st, r)):
        return docs
    docs["adj_cancel"] = docs["adj"]
    st, r = submit(hq, "stock_count", {"outlet": GUDANG, "count_date": "2026-11-14", "items": [{"item": item, "counted_qty": 16}]})
    if not check(f"fifo {tag}: count 16 (system 18) -> 200", st == 200, (st, r)):
        return docs
    docs["count"] = rec(r)["name"]
    st, r = submit(hq, "stock_transfer", {"from_outlet": GUDANG, "to_outlet": KANVAS, "transfer_date": "2026-11-15", "items": [{"item": item, "qty": 4}]})
    if not check(f"fifo {tag}: transfer 4 to the canvas van -> 200", st == 200, (st, r)):
        return docs
    docs["trf"] = rec(r)["name"]
    st, r = submit(hq, "stock_transfer_receipt", {"stock_transfer": docs["trf"], "outlet": KANVAS, "received_on": "2026-11-15", "items": [{"item": item, "qty": 4}]})
    if not check(f"fifo {tag}: the van receives the 4 -> 200", st == 200, (st, r)):
        return docs
    docs["trf_rcpt"] = rec(r)["name"]
    if not (deliver("dn2", KANVAS, 6) and rcpt("gr4", KANVAS, 5, 1500)):
        return docs
    st, r = sm.verb("sales_return", docs["sr"], "cancel")
    if check(f"fifo {tag}: the sales return cancelled -> 200", st == 200, (st, r)):
        docs["sr_cancel"] = docs["sr"]
    return docs


def scenario_fifo_sequence_grosir(api):
    """Acceptance (rangka-apps#168): FIFO and moving average give known results on one fixture sequence.

    step                       moving average (kernel)         FIFO layers at the warehouse (qty, value)
    gr1  +10 @ 1.000           10   10.000  avg 1.000          (10, 10.000)
    gr2  +10 @ 1.300           20   23.000  avg 1.150          (10, 10.000) (10, 13.000)
    dn1  -15                   -17.250 -> 5  5.750             -16.500 (10.000 + 6.500)  -> (5, 6.500)
    gr3  +10 @ 1.600           15   21.750  avg 1.450          (5, 6.500) (10, 16.000)
    adj  -7 waste              -10.150 -> 8  11.600            -9.700 (6.500 + 3.200)    -> (8, 12.800)
    sr   +3 of dn1             +3.450 (dn1's 1.150) -> 11 15.050    +3.300 (dn1's FIFO 16.500 x 3/15) -> (8, 12.800) (3, 3.300)
    adj cancelled              +10.150 -> 18 25.200 avg 1.400   +9.700, the same layers back -> (5, 6.500) (10, 16.000) (3, 3.300)
    count 16 (system 18)       -2.800 -> 16 22.400             -2.600 (6.500 x 2/5)      -> (3, 3.900) (10, 16.000) (3, 3.300)
    transfer 4 to the van      -5.600 -> 12 16.800             -5.500 (3.900 + 1.600)    -> (9, 14.400) (3, 3.300)
    van receives 4             van +5.600                      van +5.500: (4, 5.500)
    dn2  -6 from the van       van -8.400 -> -2 -2.800         van -8.300: 5.500 + 2 short at 1.400 -> (-2, -2.800)
    gr4  +5 @ 1.500 at the van van +7.500 -> 3  4.700          van: the 2 short filled at 2.800 -> (3, 4.700)
    sr cancelled               -3.450 -> 9 13.350              -3.300, the return's layer emptied -> (9, 14.400)
    """
    hq, sm = CTX.get("hq"), CTX.get("sm")
    if not (hq and sm):
        fail("fifo: grosir members signed in", CTX.get("login_error"))
        return
    vendor = (api.list("vendor", limit=5) or [{}])[0].get("name")
    extra = {"rate_wholesale": 4800, "rate_agent": 4600}
    avg = new_item(api, "Sabun uji rata-rata", "moving_average", **extra)
    fifo = new_item(api, "Sabun uji FIFO", "fifo", **extra)
    if not (avg and fifo):
        return
    st, r = api.create("item_valuation", {"item": avg, "valuation_method": "fifo"})
    check("fifo: one valuation method per item -> refused", st in (409, 422), (st, r))
    da = _sequence(api, hq, sm, avg, vendor, "avg")
    df = _sequence(api, hq, sm, fifo, vendor, "fifo")
    if "sr_cancel" not in da or "sr_cancel" not in df:
        return
    CTX["fifo_grosir"] = (fifo, df)
    # the kernel's moving average is the same for both items: FIFO is kept beside it
    for it, tag in ((avg, "avg"), (fifo, "fifo")):
        eq(f"fifo {tag}: kernel balance at the warehouse after the sequence (9, Rp 13.350)", balance(api, GUDANG, it), (9, 13350))
        eq(f"fifo {tag}: kernel balance at the van after the sequence (3, Rp 4.700)", balance(api, KANVAS, it), (3, 4700))
    eq("fifo avg: an item valued at moving average has no FIFO rows", (api.find("stock_valuation", f"item == '{avg}'"), api.find("stock_layer", f"item == '{avg}'")), ([], []))
    # FIFO per move: (qty, moving-average value, FIFO value, difference)
    eq("fifo: dn1 takes 10 @ 1.000 and 5 @ 1.300", valuation(api, df["dn1"], fifo), [(-15, -17250, -16500, 750)])
    eq("fifo: the waste adjustment takes the rest of 1.300 and 2 @ 1.600, its cancel puts them back",
       valuation(api, df["adj"], fifo), [(-7, -10150, -9700, 450), (7, 10150, 9700, -450)])
    eq("fifo: the sales return comes in at dn1's FIFO cost, its cancel takes that layer out again",
       valuation(api, df["sr"], fifo), [(3, 3450, 3300, -150), (-3, -3450, -3300, 150)])
    eq("fifo: the count takes 2 of the oldest layer (round(6.500 x 2 / 5))", valuation(api, df["count"], fifo), [(-2, -2800, -2600, 200)])
    eq("fifo: the transfer takes 3 @ 1.300 and 1 @ 1.600", valuation(api, df["trf"], fifo), [(-4, -5600, -5500, 100)])
    eq("fifo: the van receives at the FIFO cost that left the warehouse", valuation(api, df["trf_rcpt"], fifo), [(4, 5600, 5500, -100)])
    eq("fifo: dn2 empties the van's layer, the 2 short at the move's own cost", valuation(api, df["dn2"], fifo), [(-6, -8400, -8300, 100)])
    eq("fifo: a receipt comes in at its own value", valuation(api, df["gr4"], fifo), [(5, 7500, 7500, 0)])
    eq("fifo: layers at the warehouse after the sequence", layers(api, GUDANG, fifo), [(9, 14400)])
    eq("fifo: layers at the van after the sequence (the negative layer filled first)", layers(api, KANVAS, fifo), [(3, 4700)])
    neg = api.find("stock_layer", f"item == '{fifo}' && origin == 'shortfall'")
    eq("fifo: the shortfall layer was opened by dn2 and is closed", [(round(n["in_qty"], 6), n["in_value"], n["qty"], n["value"]) for n in neg], [(-2, -2800, 0, 0)])
    invariants(api, fifo, (GUDANG, KANVAS), "fifo")
    # the journals: the FIFO item's stock lines are FIFO, the moving-average item's are the kernel's
    for step, acct, want_avg, want_fifo in (("dn1", "51100", 17250, 16500), ("adj", "51200", 0, 0), ("sr", "51100", 0, 0),
                                            ("count", "51200", 2800, 2600), ("trf", "11410", 5600, 5500), ("trf_rcpt", "11410", -5600, -5500),
                                            ("dn2", "51100", 8400, 8300), ("gr4", "11400", 7500, 7500)):
        eq(f"fifo: journal of {step} on {acct}: moving average {want_avg}", gl(api, da[step], acct), want_avg)
        eq(f"fifo: journal of {step} on {acct}: FIFO {want_fifo}", gl(api, df[step], acct), want_fifo)
    for step, want_avg, want_fifo in (("dn1", 17250, 16500), ("dn2", 8400, 8300)):
        eq(f"fifo: {step}'s cogs_total on the document: moving average {want_avg}", api.get("delivery_note", da[step])["cogs_total"], want_avg)
        eq(f"fifo: {step}'s cogs_total on the document: FIFO {want_fifo} (rangka-os contract 0141)", api.get("delivery_note", df[step])["cogs_total"], want_fifo)
    for step, label in (("adj", "waste adjustment"), ("sr", "sales return")):
        posts = [r for r in api.find("gl_entry", f"voucher == '{df[step]}' && account == '11400'")]
        eq(f"fifo: the {label}'s post is FIFO and its cancel reverses it", sorted(r["amount"] for r in posts),
           sorted([-9700, 9700] if step == "adj" else [3300, -3300]))
    fifo_docs = sorted(set(df.values()))
    stock_gl = sum(gl(api, d, "11400") for d in fifo_docs)
    eq("fifo: Persediaan from the FIFO item's documents = the value of its FIFO layers (14.400 + 4.700)", stock_gl, 19100)
    eq("fifo avg: Persediaan from the moving-average item's documents = its kernel value (13.350 + 4.700)", sum(gl(api, d, "11400") for d in sorted(set(da.values()))), 18050)


def scenario_fifo_lock_grosir(api):
    """An item valued FIFO keeps FIFO; an item without FIFO moves may change freely."""
    got = CTX.get("fifo_grosir")
    if not got:
        return
    fifo, _ = got
    iv = api.find("item_valuation", f"item == '{fifo}'")[0]["name"]
    st, r = api.patch("item_valuation", iv, {"valuation_method": "moving_average"})
    check("fifo: a FIFO item cannot go back to moving average -> 422 valuation_locked", st == 422 and "valuation_locked" in rules(r), (st, r))
    st, r = api.call("DELETE", f"/api/v1/r/item_valuation/{Api.q(iv)}")
    check("fifo: nor follow the business again (moving average here) by deleting its method -> 422 valuation_locked",
          st == 422 and "valuation_locked" in str(r), (st, r))
    other = new_item(api, "Sabun uji pindah", "business", rate_wholesale=1, rate_agent=1)
    if other:
        st, r = api.patch("item_valuation", iv, {"item": other})
        check("fifo: nor move its FIFO method to another item -> 422 valuation_locked", st == 422 and "valuation_locked" in rules(r), (st, r))
    eq("fifo: the item is still FIFO", api.get("item_valuation", iv).get("valuation_method"), "fifo")
    fresh = new_item(api, "Sabun uji ganti metode", "fifo", rate_wholesale=1, rate_agent=1)
    if fresh:
        st, r = set_method(api, fresh, "moving_average")
        check("fifo: an item without FIFO moves goes back to moving average -> 200", st == 200, (st, r))


def take(lays, qty):
    """The FIFO oracle of an outgoing move (docs/stock-valuation.md): the value taken from the oldest layers, an emptied
    layer whole, a partly taken one round(value x qty / layer qty) half away from zero."""
    total, left = 0, qty
    for q, v in lays:
        if left <= 1e-9:
            break
        if q <= 0:
            continue
        t = min(q, left)
        total += v if t >= q - 1e-9 else _round(v * t / q)
        left -= t
    return total, round(left, 6)


def _round(x):
    return int(x + 0.5) if x >= 0 else -int(-x + 0.5)


# ---------- demo-fnb: daily sales through a recipe, a return to stock, cancellations

FNB_DAGO, FNB_CIMAHI = "OUT-02", "OUT-04"


def scenario_fifo_outlet_sales_fnb(api):
    """A menu portion uses 2 of a FIFO material: the day's sales take the oldest layer, the Retur ke stok of the refunded
    portions brings the material back at the FIFO cost the sales took, and the cancellations put the layers back.
    Dago staff receive and return (outlet_staff); head office books the Moka day and cancels."""
    hq, dago = CTX.get("hq"), CTX.get("staff_dago")
    if not (hq and dago):
        fail("fifo: fnb members signed in", CTX.get("login_error"))
        return
    mat = new_item(api, "Kecap uji FIFO", "fifo", kind="material")
    menu = new_item(api, "Tahu kecap uji", "business", kind="product")
    if not (mat and menu):
        return
    st, r = api.create("recipe", {"product": menu, "recipe_name": "Porsi uji FIFO", "yield_qty": 1, "active": True, "lines": [{"material": mat, "qty": 2}]})
    if not check("fifo: recipe of the menu item (2 of the material per portion) -> 201", st == 201, (st, r)):
        return
    vendor = (api.list("vendor", limit=5) or [{}])[0].get("name")
    for qty, rate in ((10, 1000), (10, 1300)):
        st, r = submit(dago, "goods_receipt", {"vendor": vendor, "outlet": FNB_DAGO, "received_on": "2026-11-20", "items": [{"item": mat, "qty": qty, "rate": rate}]})
        if not check(f"fifo: Dago staff receive {qty} @ {rate} -> 200", st == 200, (st, r)):
            return
    eq("fifo: two layers at Dago", layers(api, FNB_DAGO, mat), [(10, 10000), (10, 13000)])
    st, sales = submit(hq, "outlet_sales", {"outlet": FNB_DAGO, "date": "2026-11-21", "source": "moka", "moka_outlet": "Tahu Contoh - Dago",
                                            "lines": [{"item": menu, "qty": 5, "gross": 75000}, {"item": menu, "qty": -2, "gross": 0, "refund": 30000}]})
    if not check("fifo: a Moka day with 5 portions sold and 2 refunded -> 200", st == 200, (st, sales)):
        return
    sales = rec(sales)["name"]
    eq("fifo: the day takes 10 of the material from the oldest layer (moving average would be 10 x 1.150)",
       valuation(api, sales, mat), [(-10, -11500, -10000, 1500)])
    eq("fifo: the day's HPP journal is FIFO", gl(api, sales, "51100"), 10000)
    eq("fifo: the day's cogs on the document is FIFO too (rangka-os contract 0141)", api.get("outlet_sales", sales)["cogs_total"], 10000)
    rf = (api.find("pos_refund", f"sales == '{sales}'") or [{}])[0].get("name")
    if not check("fifo: the refund is waiting as a Retur di kasir", rf, rf):
        return
    st, ret = submit(dago, "outlet_return", {"refund": rf, "return_date": "2026-11-21", "items": [{"item": menu, "qty": 2}]})
    if not check("fifo: Dago staff return the 2 refunded portions to stock -> 200", st == 200, (st, ret)):
        return
    ret = rec(ret)["name"]
    eq("fifo: the material comes back at the FIFO cost the day took (10.000 x 4 / 10)", valuation(api, ret, mat), [(4, 4600, 4000, -600)])
    eq("fifo: the return's journal is FIFO", gl(api, ret, "11400"), 4000)
    eq("fifo: layers after the return", layers(api, FNB_DAGO, mat), [(10, 13000), (4, 4000)])
    st, r = hq.verb("outlet_return", ret, "cancel")
    if check("fifo: head office cancels the return -> 200", st == 200, (st, r)):
        eq("fifo: the return's layer is emptied", layers(api, FNB_DAGO, mat), [(10, 13000)])
    st, r = hq.verb("outlet_sales", sales, "cancel")
    if check("fifo: head office cancels the day -> 200", st == 200, (st, r)):
        eq("fifo: the day's layer is back, oldest first", layers(api, FNB_DAGO, mat), [(10, 10000), (10, 13000)])
        eq("fifo: the cancelled day's journal nets to 0", (gl(api, sales, "51100"), gl(api, sales, "11400")), (0, 0))
    invariants(api, mat, (FNB_DAGO,), "fifo fnb")


def scenario_fifo_business_switch_fnb(api):
    """Last on demo-fnb (after the books): the business switches to FIFO. An item that follows the business turns FIFO
    on its next move, its stock becoming the first layer at its moving-average value; an item set to moving average
    stays out; the business cannot switch back, nor drop the setting."""
    hq = CTX.get("hq")
    if not hq:
        return
    eq("fifo: no stock setting yet (moving average)", api.list("stock_setting"), [])
    vendor = (api.list("vendor", limit=5) or [{}])[0].get("name")
    item = new_item(api, "Cuka uji usaha", "business", kind="material")
    avg_item = new_item(api, "Garam uji rata-rata", "moving_average", kind="material")
    if not item:
        return
    for qty, rate in ((2, 2000), (1, 2300)):
        st, r = submit(hq, "goods_receipt", {"vendor": vendor, "outlet": FNB_CIMAHI, "received_on": "2026-11-24", "items": [{"item": item, "qty": qty, "rate": rate}]})
        check(f"fifo: before the switch, {qty} @ {rate} at Cimahi -> 200", st == 200, (st, r))
    eq("fifo: before the switch the item has no FIFO rows (moving average)", api.find("stock_valuation", f"item == '{item}'"), [])
    q0, v0 = balance(api, FNB_CIMAHI, item)
    eq("fifo: its kernel balance (3, Rp 6.300)", (q0, v0), (3, 6300))
    st, cfg = hq.create("stock_setting", {"valuation_method": "fifo"})
    if not check("fifo: head office sets the business to FIFO -> 201", st == 201, (st, cfg)):
        return
    cfg = rec(cfg)["name"]
    st, gr = submit(hq, "goods_receipt", {"vendor": vendor, "outlet": FNB_CIMAHI, "received_on": "2026-11-25",
                                          "items": [{"item": item, "qty": 2, "rate": 7000}] + ([{"item": avg_item, "qty": 3, "rate": 500}] if avg_item else [])})
    if not check("fifo: a receipt after the switch -> 200", st == 200, (st, gr)):
        return
    gr = rec(gr)["name"]
    eq("fifo: the item's stock became its first layer at its moving-average value, then the receipt's layer",
       layers(api, FNB_CIMAHI, item), [(q0, v0), (2, 14000)])
    op = api.find("stock_layer", f"outlet == '{FNB_CIMAHI}' && item == '{item}' && origin == 'opening'")
    eq("fifo: one opening layer", len(op), 1)
    row = api.find("stock_valuation", f"voucher == '{gr}' && item == '{item}'")
    eq("fifo: the receipt is valued FIFO through the business setting", [(r["via"], r["fifo_value"], r["difference"]) for r in row], [("business", 14000, 0)])
    if avg_item:
        eq("fifo: an item set to moving average stays out of FIFO", api.find("stock_valuation", f"item == '{avg_item}'"), [])
    st, sale = submit(hq, "stock_adjustment", {"outlet": FNB_CIMAHI, "adjustment_date": "2026-11-25", "reason": "damage", "items": [{"item": item, "qty": 1}]})
    if check("fifo: an adjustment after the switch -> 200", st == 200, (st, sale)):
        want, _ = take([(q0, v0), (2, 14000)], 1)
        eq("fifo: it takes 1 from the opening layer at its own value", valuation(api, rec(sale)["name"], item)[0][2], -want)
    st, r = hq.patch("stock_setting", cfg, {"valuation_method": "moving_average"})
    check("fifo: the business cannot switch back to moving average -> 422 business_valuation_locked", st == 422 and "business_valuation_locked" in rules(r), (st, r))
    st, r = api.call("DELETE", f"/api/v1/r/stock_setting/{Api.q(cfg)}")
    check("fifo: nor drop the setting (owner) -> 422 business_valuation_locked", st == 422 and "business_valuation_locked" in str(r), (st, r))
    eq("fifo: the business is still FIFO", api.get("stock_setting", cfg).get("valuation_method"), "fifo")
    st, r = api.create("stock_setting", {"valuation_method": "fifo"})
    check("fifo: one stock setting per business -> refused", st in (409, 422), (st, r))
    invariants(api, item, (FNB_CIMAHI,), "fifo switch")


# ---------- demo-kasir: a cashier receipt and its void

def scenario_fifo_pos_kasir(api):
    """Dago holds 10 @ 1.000 (opening count) and 10 @ 1.600 (sent from the warehouse); Dika sells 15 at the counter: the
    receipt's HPP is FIFO (10.000 + 8.000, moving average 19.500); the void puts both layers back."""
    hq, dika = CTX.get("hq"), CTX.get("dika")
    if not (hq and dika):
        fail("fifo: kasir members signed in", CTX.get("login_error"))
        return
    DGO, WH = "OUT-02", "OUT-01"
    item = new_item(api, "Minyak uji FIFO", "fifo", standard_cost=1000)
    if not item:
        return
    st, r = submit(hq, "stock_count", {"outlet": DGO, "items": [{"item": item, "counted_qty": 10}]})
    check("fifo: opening count at Dago (standard cost 1.000) -> 200", st == 200, (st, r))
    api.patch("item", item, {"standard_cost": 1600})
    st, r = submit(hq, "stock_count", {"outlet": WH, "items": [{"item": item, "counted_qty": 10}]})
    check("fifo: opening count at the warehouse (standard cost 1.600) -> 200", st == 200, (st, r))
    st, t = submit(hq, "stock_transfer", {"from_outlet": WH, "to_outlet": DGO, "items": [{"item": item, "qty": 10}]})
    if not check("fifo: the warehouse sends 10 to Dago -> 200", st == 200, (st, t)):
        return
    st, r = submit(hq, "stock_transfer_receipt", {"stock_transfer": rec(t)["name"], "outlet": DGO, "items": [{"item": item, "qty": 10}]})
    check("fifo: Dago receives them -> 200", st == 200, (st, r))
    eq("fifo: two layers at Dago", layers(api, DGO, item), [(10, 10000), (10, 16000)])
    eq("fifo: kernel balance at Dago (moving average 1.300)", balance(api, DGO, item), (20, 26000))
    shifts = [s for s in api.find("pos_shift", f"outlet == '{DGO}' && state == 'open'") if s.get("cashier") == "dika.dago@contohwarung.test"]
    shift = shifts[0]["name"] if shifts else None
    if not shift:
        st, s = dika.create("pos_shift", {"outlet": DGO, "opening_cash": 0})
        shift = rec(s).get("name") if check("fifo: Dika opens a shift -> 201", st == 201, (st, s)) else None
    if not shift:
        return
    st, sale = submit(dika, "pos_sale", {"shift": shift, "items": [{"item": item, "qty": 15}], "payments": [{"method": "cash", "amount": 75000}]})
    if not check("fifo: Dika sells 15 -> 200", st == 200, (st, sale)):
        return
    sale = rec(sale)["name"]
    eq("fifo: the receipt takes 10 @ 1.000 and 5 @ 1.600", valuation(api, sale, item), [(-15, -19500, -18000, 1500)])
    eq("fifo: the receipt's HPP journal is FIFO", gl(api, sale, "51100"), 18000)
    got = api.get("pos_sale", sale)
    eq("fifo: the receipt's cogs (line and total) is FIFO (rangka-os contract 0141)", (got["items"][0]["cogs"], got["cogs_total"]), (18000, 18000))
    eq("fifo: layers after the receipt", layers(api, DGO, item), [(5, 8000)])
    st, r = dika.verb("pos_sale", sale, "cancel")
    if st == 202:
        st, r = decide(hq, r["approval"]["id"])
    if check("fifo: the receipt is voided -> 200", st == 200, (st, r)):
        eq("fifo: the void puts back exactly what the receipt took", valuation(api, sale, item)[1:], [(15, 19500, 18000, -1500)])
        eq("fifo: both layers back", layers(api, DGO, item), [(10, 10000), (10, 16000)])
        eq("fifo: the voided receipt's HPP nets to 0", gl(api, sale, "51100"), 0)
    invariants(api, item, (DGO, WH), "fifo kasir")


# ---------- demo-produksi: a batch whose output takes the FIFO cost of its materials

def scenario_fifo_production(api):
    """Meat (BRG-0010) and the bakso it makes (BRG-0032) turn FIFO. A dearer receipt of meat raises its moving average,
    but the batch takes the older, cheaper layer: the output comes in at the materials' FIFO cost (its kernel value
    less the materials' FIFO difference), the batch's stock journal nets to 0, and the cancel restores every layer."""
    hq = CTX.get("hq")
    if not hq:
        fail("fifo: produksi members signed in", CTX.get("login_error"))
        return
    BAHAN, PRODUKSI, JADI, MEAT, BAKSO = "OUT-01", "OUT-02", "OUT-03", "BRG-0010", "BRG-0032"
    for it in (MEAT, BAKSO):
        st, r = set_method(api, it, "fifo")
        check(f"fifo: {it} switched to FIFO -> 201", st == 201, (st, r))
    mats = [{"item": i, "qty": round(q * 48 / 100, 3)} for i, q in ((MEAT, 40), ("BRG-0004", 8), ("BRG-0005", 0.6), ("BRG-0006", 0.4), ("BRG-0011", 6), ("BRG-0008", 100))]
    need = mats[0]["qty"]
    q0, v0 = balance(api, PRODUKSI, MEAT)
    vendor = (api.list("vendor", limit=5) or [{}])[0].get("name")
    if q0 < need:   # enough meat in the opening layer for the batch
        st, r = submit(hq, "stock_transfer", {"from_outlet": BAHAN, "to_outlet": PRODUKSI, "items": [{"item": MEAT, "qty": need}]})
        if check("fifo: meat sent to the production room -> 200", st == 200, (st, r)):
            submit(hq, "stock_transfer_receipt", {"stock_transfer": rec(r)["name"], "outlet": PRODUKSI, "items": [{"item": MEAT, "qty": need}]})
    st, r = submit(hq, "goods_receipt", {"vendor": vendor, "outlet": PRODUKSI, "received_on": "2026-11-20", "items": [{"item": MEAT, "qty": 10, "rate": 400000}]})
    if not check("fifo: a dear receipt of meat at the production room -> 200", st == 200, (st, r)):
        return
    before_meat = layers(api, PRODUKSI, MEAT)
    before_out = layers(api, JADI, BAKSO)
    if not before_out:   # the batch is the bakso's first FIFO move there: its stock so far becomes the opening layer
        bq, bv = balance(api, JADI, BAKSO)
        before_out = [(bq, bv)] if (bq or bv) else []
    check("fifo: the meat's older stock is its first layer", len(before_meat) >= 2 and before_meat[-1] == (10, 4000000), before_meat)
    st, wo = submit(api, "work_order", {"item": BAKSO, "qty": 50, "outlet": PRODUKSI})
    if not check("fifo: work order for 50 bakso -> 200", st == 200, (st, wo)):
        return
    st, pb = submit(hq, "production_batch", {"work_order": rec(wo)["name"], "output_outlet": JADI, "materials": mats,
                                             "outputs": [{"item": BAKSO, "qty": 48, "cost_share": 100}]})
    if not check("fifo: the batch is submitted -> 200", st == 200, (st, pb)):
        return
    pb = rec(pb)["name"]
    rows = valuation(api, pb, MEAT)
    want, _ = take(before_meat, need)
    eq("fifo: the meat leaves from its oldest layer", [r[2] for r in rows], [-want])
    d = sum(r[3] for r in rows)
    check("fifo: the older meat is cheaper than the moving average now", d > 0, rows)
    out = valuation(api, pb, BAKSO)
    eq("fifo: the bakso comes in at its kernel value less the meat's FIFO difference", [(r[0], r[2]) for r in out], [(48, out[0][1] - d)] if out else [])
    eq("fifo: the batch's stock journal nets to 0 (materials out = output in, both FIFO)", gl(api, pb, "11400"), 0)
    st, r = hq.verb("production_batch", pb, "cancel")
    if check("fifo: the batch is cancelled -> 200", st == 200, (st, r)):
        eq("fifo: the meat's layers are back", layers(api, PRODUKSI, MEAT), before_meat)
        eq("fifo: the bakso's layers are as before the batch (with its stock from before as the opening layer)", layers(api, JADI, BAKSO), before_out)
    invariants(api, MEAT, (PRODUKSI,), "fifo produksi meat")
    invariants(api, BAKSO, (JADI,), "fifo produksi bakso")


SCENARIOS = {
    "demo-grosir": [scenario_fifo_sequence_grosir, scenario_fifo_lock_grosir],
    "demo-fnb": [scenario_fifo_outlet_sales_fnb],
    "demo-kasir": [scenario_fifo_pos_kasir],
    "demo-produksi": [scenario_fifo_production],
}
# after the books: the switch turns every item of the business FIFO
SCENARIOS_LAST = {"demo-fnb": [scenario_fifo_business_switch_fnb]}
