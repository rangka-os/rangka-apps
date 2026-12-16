#!/usr/bin/env python3
"""Day one of pick lists and packing (module delivery 1.4, shipping 1.2, rangka-apps#169) on demo-grosir: a warehouse
batch-picks two orders of lot items by FEFO, packs one note into two packages, and the packages go to Biteship.

    python3 tests/day_one_pick_pack.py          # standalone: demo-grosir with a local Biteship (tests/biteship_mock.py)

Also loaded by tests/day_one.py (bind() hands over its helpers and the permission matrix rows of the new models);
tests/day_one.py --site demo-grosir runs scenario_pick_pack without Biteship (the Biteship part is skipped there).

Known numbers. Two lot items at the warehouse (OUT-01): Sirup has lot PP-OLD (5, expired 3 days ago), PP-A1 (6,
expires in 30 days) and PP-A2 (10, in 60 days); Vitamin has PP-B1 (4, in 90 days). Bins: Vitamin A-01-3, Sirup B-02-1,
Mi instan none. Order 1 wants Sirup 8, Vitamin 3, Mi 2; order 2 Sirup 7, Vitamin 2. Susun daftar ambil gives seven
lines in bin order: Vitamin PP-B1 3 (order 1), PP-B1 1 (order 2), Vitamin without lot 1 (order 2, short); Sirup PP-A1
6 and PP-A2 2 (order 1), PP-A2 7 (order 2); Mi 2 without lot (order 1); PP-OLD is skipped and named in the message. An
expired lot, another item's lot, or more than asked is refused on the pick list. The picker takes 0 of the short line;
the submit drafts two notes with exactly the picked lots. A note from the pick list refuses another lot or more than
picked. Order 1's note is packed into two packages, 2500 g (30 x 20 x 15 cm) and 1200 g: the weight 3700 lands on the
note; an incomplete slip or a changed weight refuses the submit (packing_mismatch); the submit takes the stock from
the picked lots (PP-A1 0, PP-A2 8, PP-B1 1, PP-OLD untouched); the slip is then locked. Note 2 dated after PP-A2
expires is refused. Order 2's note (own driver, no slip) submits as before (PP-A2 1, PP-B1 0). Cek ongkir and Pesan
kurir send the two packages to Biteship with the note's value split by weight. A cancelled pick list leaves its draft
note unsubmittable; a note made by hand still takes a picked expired lot as before (non-breaking). Prints of the pick
list and the packing slip.

Each check is ok or fail (tests/day_one.py helpers); the last line reads `N ok · M gaps · K failed`, exit 1 on a fail.
"""
import datetime
import json
import os
import shutil
import signal
import sys
import tempfile

H = {}
GUDANG = "OUT-01"
MI = "BRG-0001"

_ALL = {"read", "create", "write", "delete", "submit", "cancel", "amend", "export", "print"}
MATRIX = {
    # module delivery 1.4: the warehouse picks and packs; head office and the sales manager too, and they cancel
    "pick_list": {"head_office": _ALL, "sales_manager": _ALL, "warehouse_staff": {"read", "create", "write", "delete", "submit", "print"},
                  "field_sales": {"read"}},
    "packing_slip": {"head_office": {"read", "create", "write", "delete", "export", "print"}, "sales_manager": {"read", "create", "write", "delete", "export", "print"},
                     "warehouse_staff": {"read", "create", "write", "delete", "print"}, "field_sales": {"read"}},
    "pick_bin": {"head_office": {"read", "create", "write", "delete", "export", "import"}, "sales_manager": {"read"},
                 "warehouse_staff": {"read", "create", "write", "delete"}},
    # never stored (a flow's refusal); 1.4: the warehouse's and a salesman's submit checks the packing slip
    "delivery_guard": {"head_office": {"create"}, "sales_manager": {"create"}, "finance_manager": {"create"},
                       "warehouse_staff": {"create"}, "field_sales": {"create"}},
}


def bind(m):
    for k in ("ok", "fail", "gap", "check", "eq", "CTX", "Api", "kernel_today", "check_print"):
        H[k] = getattr(m, k)
    globals().update(H)
    m.MATRIX.update(MATRIX)


def rec(x):
    return ((x or {}).get("record") or x or {}) if isinstance(x, dict) else {}


def rules(resp):
    return [e.get("rule") for e in (resp or {}).get("errors", [])] if isinstance(resp, dict) else []


def refused(st, resp, rule):
    return st in (409, 422) and rule in rules(resp)


def day(n):
    return (kernel_today() + datetime.timedelta(days=n)).isoformat()


def lots(api, item):
    """{lot number or '' (the no-lot bucket): qty} of the warehouse and an item."""
    names = {r["name"]: r["lot_no"] for r in api.find("stock_lot", f"item == '{item}'")}
    return {names.get(r.get("lot") or "", ""): r.get("qty") or 0
            for r in api.find("stock_lot_balance", f"outlet == '{GUDANG}' && item == '{item}'") if (r.get("qty") or 0) or r.get("lot")}


def lot_no(api, name):
    return (api.get("stock_lot", name) or {}).get("lot_no", "") if name else ""


def warehouse_member(api):
    """A warehouse_staff member (the picker and packer of month one)."""
    if CTX.get("wh"):
        return CTX["wh"]
    k = CTX["kernel"]
    email = "picker@contohniaga.test"
    code, out = k.user_add(email, "warehouse_staff", CTX["org"], "Gudang Contoh", password=CTX["member_pw"])
    cl = Api.login(k.base, email, CTX["member_pw"]) if code == 0 else None
    check("pick and pack: a warehouse member signs in", cl is not None, out)
    CTX["wh"] = cl
    return cl


def setup_stock(api):
    """Two lot items with known lots at the warehouse, their bins, two customers."""
    base = api.get("item", MI)
    uom = base.get("stock_uom")
    names = {}
    for key, label in (("sirup", "Sirup uji ambil 60 ml"), ("vit", "Vitamin uji ambil")):
        st, it = api.create("item", {"item_name": label, "kind": "good", "stock_uom": uom, "rate": 15000, "rate_wholesale": 14000,
                                     "rate_agent": 13500, "tracking": "lot_expiry"})
        if not check(f"pick and pack: lot item {label} -> 201", st == 201, (st, it)):
            return None
        names[key] = rec(it)["name"]
    vendor = (api.list("vendor", limit=5) or [{}])[0].get("name")
    lines = [{"item": names["sirup"], "qty": 5, "rate": 8000, "lot_no": "PP-OLD", "expiry_date": day(-3)},
             {"item": names["sirup"], "qty": 6, "rate": 8000, "lot_no": "PP-A1", "expiry_date": day(30)},
             {"item": names["sirup"], "qty": 10, "rate": 8000, "lot_no": "PP-A2", "expiry_date": day(60)},
             {"item": names["vit"], "qty": 4, "rate": 9000, "lot_no": "PP-B1", "expiry_date": day(90)}]
    st, gr = api.create("goods_receipt", {"vendor": vendor, "outlet": GUDANG, "received_on": day(-10), "items": lines})
    st, r = api.verb("goods_receipt", rec(gr).get("name", "x"), "submit")
    if not check("pick and pack: goods receipt of four lots -> 200", st == 200, (st, r)):
        return None
    eq("pick and pack: Sirup's lots at the warehouse", lots(api, names["sirup"]), {"PP-OLD": 5, "PP-A1": 6, "PP-A2": 10})
    wh = warehouse_member(api)
    for item, b in ((names["vit"], "A-01-3"), (names["sirup"], "B-02-1")):
        st, r = (wh or api).create("pick_bin", {"outlet": GUDANG, "item": item, "bin": b})
        check(f"pick and pack: the warehouse records bin {b} -> 201", st == 201, (st, r))
    st, r = api.create("pick_bin", {"outlet": GUDANG, "item": names["vit"], "bin": "C-09-9"})
    check("a second bin for the same location and item -> refused (one code per location and item)", st in (409, 422), (st, r))
    custs = []
    for nm in ("Apotek Ambil Satu", "Apotek Ambil Dua"):
        st, c = api.create("customer", {"customer_name": nm, "phone": "081300000000", "address": "Jl. Tujuan No. 2, Bandung", "credit_limit": 0})
        custs.append(rec(c).get("name"))
    return names, custs


def order(api, customer, lines, po, submit=True):
    st, so = api.create("customer_order", {"customer": customer, "po_number": po, "po_date": day(0),
                                           "items": [{"item": i, "qty": q} for i, q in lines]})
    if submit:
        st, so = api.verb("customer_order", rec(so).get("name", "x"), "submit")
    return rec(so).get("name")


def pl_lines(pl):
    return [(l.get("bin") or "", l["item"], l.get("lot_no") or "", l["customer_order"], l["qty"], l["picked_qty"], bool(l.get("short")))
            for l in pl.get("items", [])]


# ---------- the scenario

def scenario_pick_pack(api, bs=None):
    hq = CTX.get("hq")
    if hq is None:
        fail("pick and pack: members signed in", CTX.get("login_error"))
        return
    got = setup_stock(api)
    if not got:
        return
    (names, (c1, c2)), wh = got, CTX.get("wh")
    S, V = names["sirup"], names["vit"]
    so1 = order(api, c1, [(S, 8), (V, 3), (MI, 2)], "PP-1")
    so2 = order(api, c2, [(S, 7), (V, 2)], "PP-2")
    draft_so = order(api, c2, [(S, 1)], "PP-DRAFT", submit=False)

    # a pick list for two orders
    st, pl = wh.create("pick_list", {"outlet": GUDANG, "picker": "Ujang", "orders": [{"customer_order": draft_so}]})
    check("a pick list with an order that is not submitted -> 422 orders_submitted", refused(st, pl, "orders_submitted"), (st, pl))
    st, pl = wh.create("pick_list", {"outlet": GUDANG, "picker": "Ujang", "orders": [{"customer_order": so1}, {"customer_order": so1}]})
    check("the same order twice -> 422 orders_once", refused(st, pl, "orders_once"), (st, pl))
    st, pl = wh.create("pick_list", {"outlet": GUDANG, "picker": "Ujang", "orders": [{"customer_order": so1}, {"customer_order": so2}]})
    if not check("the warehouse drafts a pick list for two orders -> 201", st == 201, (st, pl)):
        return
    P = rec(pl)["name"]
    st, out = wh.action("pick_list", P, "susun")
    pl = rec(out)
    want = [("A-01-3", V, "PP-B1", so1, 3, 3, False), ("A-01-3", V, "PP-B1", so2, 1, 1, False), ("A-01-3", V, "", so2, 1, 1, True),
            ("B-02-1", S, "PP-A1", so1, 6, 6, False), ("B-02-1", S, "PP-A2", so1, 2, 2, False), ("B-02-1", S, "PP-A2", so2, 7, 7, False),
            ("", MI, "", so1, 2, 2, False)]
    eq("Susun daftar ambil: seven lines in bin order, lots by FEFO across both orders, the expired lot skipped, the rest short",
       (st, pl_lines(pl)), (200, want))
    eq("Susun daftar ambil: the message names the short line and the skipped lot", (out or {}).get("message"),
       "Daftar ambil: 7 baris dari 2 pesanan, 1 baris tanpa lot karena stok lot kurang; lot kedaluwarsa dilewati: PP-OLD")
    eq("the pick list's totals", (pl.get("order_count"), pl.get("total_qty"), pl.get("picked_total"), pl.get("short_lines")), (2, 22, 22, 1))
    st, out = wh.action("pick_list", P, "susun")
    eq("pressing again gives the same lines (rebuilt, not added)", pl_lines(rec(out)), want)
    lines = rec(out)["items"]
    old = next((r["name"] for r in api.find("stock_lot", f"item == '{S}' && lot_no == 'PP-OLD'")), "")
    b1 = next((r["name"] for r in api.find("stock_lot", f"item == '{V}' && lot_no == 'PP-B1'")), "")

    def with_line(i, **chg):
        rows = [dict(r) for r in lines]
        rows[i].update(chg)
        return wh.patch("pick_list", P, {"items": rows})
    st, r = with_line(3, lot=old)
    check("the picker swaps in the expired lot PP-OLD -> 422 lot_not_expired", refused(st, r, "lot_not_expired"), (st, r))
    st, r = with_line(3, lot=b1)
    check("another item's lot -> 422 lot_of_item", refused(st, r, "lot_of_item"), (st, r))
    st, r = with_line(3, picked_qty=7)
    check("more than asked -> 422 picked_within", refused(st, r, "picked_within"), (st, r))
    st, r = with_line(2, picked_qty=0)
    check("the picker takes nothing of the short line -> 200", st == 200, (st, r))
    check_print("pick list", api, "pick_list", P, "", ["Daftar ambil barang", "Ujang", "A-01-3", "B-02-1", "PP-A1", "PP-A2", "PP-B1", "Lot tidak cukup"], ["PP-OLD"])
    st, r = wh.verb("pick_list", P, "submit")
    if not check("the warehouse submits the pick list (Selesai diambil) -> 200", st == 200, (st, r)):
        return
    P = rec(r).get("name") or P
    notes = sorted(api.find("delivery_note", f"pick_list == '{P}'"), key=lambda n: n["customer_order"] != so1)
    eq("one draft delivery note per order, from the warehouse, naming the pick list",
       [(n["customer_order"], n["docstatus"], n["outlet"]) for n in notes], [(so1, 0, GUDANG), (so2, 0, GUDANG)])
    if len(notes) != 2:
        return
    dn1, dn2 = (api.get("delivery_note", n["name"]) for n in notes)
    eq("note 1 has exactly the picked lines and lots of order 1",
       sorted((l["item"], lot_no(api, l.get("lot")), l["qty"]) for l in dn1["items"]),
       sorted([(V, "PP-B1", 3), (S, "PP-A1", 6), (S, "PP-A2", 2), (MI, "", 2)]))
    eq("note 2 has order 2's picked lines (the short line not taken)",
       sorted((l["item"], lot_no(api, l.get("lot")), l["qty"]) for l in dn2["items"]), sorted([(V, "PP-B1", 1), (S, "PP-A2", 7)]))

    # a note from a pick list keeps to the picked lots
    a1 = next((r["name"] for r in api.find("stock_lot", f"item == '{S}' && lot_no == 'PP-A1'")), "")
    rows = [dict(l) for l in dn2["items"]]
    for l in rows:
        if l["item"] == S:
            l["lot"] = a1
    st, r = wh.patch("delivery_note", dn2["name"], {"items": rows})
    check("note 2 sends lot PP-A1, which was not picked for its order -> 422 picked_lots", refused(st, r, "picked_lots"), (st, r))
    rows = [dict(l) for l in dn2["items"]]
    for l in rows:
        if l["item"] == S:
            l["qty"] = 8
    st, r = wh.patch("delivery_note", dn2["name"], {"items": rows})
    check("note 2 sends more than picked -> 422 picked_lots", refused(st, r, "picked_lots"), (st, r))

    # packing note 1 into two packages
    items1 = {(l["item"], l.get("lot") or ""): l["qty"] for l in dn1["items"]}
    pk_items = [{"package_no": 1, "item": S, "lot": l, "qty": q} for (i, l), q in items1.items() if i == S] + \
               [{"package_no": 2, "item": V, "lot": l, "qty": q} for (i, l), q in items1.items() if i == V]
    packages = [{"package_no": 1, "weight": 2500, "length": 30, "width": 20, "height": 15}, {"package_no": 2, "weight": 1200}]
    st, pk = wh.create("packing_slip", {"delivery_note": dn1["name"], "packed_by": "Ujang", "packages": [{"package_no": 1, "weight": 0}]})
    check("a package without weight -> 422 package_weight", refused(st, pk, "package_weight"), (st, pk))
    st, pk = wh.create("packing_slip", {"delivery_note": dn1["name"], "packed_by": "Ujang", "packages": packages,
                                        "items": pk_items + [{"package_no": 3, "item": MI, "qty": 2}]})
    check("an item into a package that does not exist -> 422 items_in_packages", refused(st, pk, "items_in_packages"), (st, pk))
    st, pk = wh.create("packing_slip", {"delivery_note": dn1["name"], "packed_by": "Ujang", "packages": packages, "items": pk_items})
    if not check("the warehouse packs note 1 into two packages (Mi not packed yet) -> 201", st == 201, (st, pk)):
        return
    K = rec(pk)["name"]
    eq("the slip: two packages, 3700 g, not complete", (rec(pk).get("package_count"), rec(pk).get("total_weight"), rec(pk).get("complete")), (2, 3700, False))
    eq("the slip's weight is the note's parcel weight", api.get("delivery_note", dn1["name"])["parcel_weight"], 3700)
    st, r = wh.patch("delivery_note", dn1["name"], {"ship_by": "courier", "courier_company": "jne", "courier_service": "reg",
                                                    "destination_postal_code": "40617", "recipient_phone": "081300000000"})
    check("note 1 goes by courier -> 200", st == 200, (st, r))
    st, r = api.create("shipping_origin", {"outlet": GUDANG, "contact_name": "Gudang Contoh", "contact_phone": "081100000000",
                                           "address": "Jl. Gudang No. 1, Bandung", "postal_code": "40132"})
    st, r = hq.verb("delivery_note", dn1["name"], "submit")
    check("submit with Mi not packed -> 422 packing_mismatch, nothing leaves",
          refused(st, r, "packing_mismatch") and lots(api, S).get("PP-A1") == 6, (st, r))
    st, out = wh.action("packing_slip", K, "isi_barang")
    eq("Isi dari surat jalan: every line of the note into package 1", (st, sorted((x["package_no"], x["item"], x["qty"]) for x in rec(out).get("items", []))),
       (200, sorted([(1, S, 6), (1, S, 2), (1, V, 3), (1, MI, 2)])))
    st, r = wh.patch("packing_slip", K, {"items": pk_items + [{"package_no": 2, "item": MI, "qty": 2}]})
    check("the packer puts Vitamin and Mi into package 2 -> 200, complete", st == 200 and rec(r).get("complete") is True, (st, r))
    st, r = wh.patch("delivery_note", dn1["name"], {"parcel_weight": 4000})
    st, r = hq.verb("delivery_note", dn1["name"], "submit")
    check("a note by courier whose weight is not the packages' -> 422 packing_mismatch", refused(st, r, "packing_mismatch"), (st, r))
    st, r = wh.patch("packing_slip", K, {"packed_by": "Ujang dan Asep"})
    eq("saving the slip again writes its weight back onto the note", api.get("delivery_note", dn1["name"])["parcel_weight"], 3700)
    check_print("packing slip", api, "packing_slip", K, "", ["Slip kemas", "Paket 1", "Paket 2", "2.500", "1.200", "PP-A1", "Ujang dan Asep"])
    # head office submits the courier note: the submit makes the shipment, which warehouse staff may not create (shipping)
    st, r = hq.verb("delivery_note", dn1["name"], "submit")
    if not check("note 1 submits (head office) -> 200", st == 200, (st, r)):
        return
    D1 = rec(r)["name"]
    eq("the stock left from the picked lots (PP-A1 0, PP-A2 8, PP-B1 1, PP-OLD untouched)",
       (lots(api, S), lots(api, V)), ({"PP-OLD": 5, "PP-A1": 0, "PP-A2": 8}, {"PP-B1": 1}))
    eq("the slip follows the note's number", api.get("packing_slip", K)["delivery_note"], D1)
    st, r = wh.patch("packing_slip", K, {"packed_by": "Lain"})
    check("the slip of a submitted note is kept -> 422 note_draft", refused(st, r, "note_draft"), (st, r))
    st, r = wh.patch("delivery_note", dn2["name"], {"delivery_date": day(61)})
    check("note 2 dated after PP-A2 expires -> 422 picked_lot_fresh", refused(st, r, "picked_lot_fresh"), (st, r))
    st, r = wh.verb("delivery_note", dn2["name"], "submit")
    check("note 2 (own driver, no slip) submits as before -> 200", st == 200, (st, r))
    eq("the stock after both notes (PP-A2 1, PP-B1 0)", (lots(api, S), lots(api, V)), ({"PP-OLD": 5, "PP-A1": 0, "PP-A2": 1}, {"PP-B1": 0}))

    # a cancelled pick list leaves its draft note unsubmittable; a note by hand is as before
    so3 = order(api, c2, [(S, 1)], "PP-3")
    st, pl3 = wh.create("pick_list", {"outlet": GUDANG, "orders": [{"customer_order": so3}]})
    st, out = wh.action("pick_list", rec(pl3).get("name", "x"), "susun")
    eq("a third order's pick list: the last fresh unit of PP-A2", pl_lines(rec(out)), [("B-02-1", S, "PP-A2", so3, 1, 1, False)])
    st, r = wh.verb("pick_list", rec(pl3).get("name", "x"), "submit")
    P3 = rec(r).get("name")
    dn3 = (api.find("delivery_note", f"pick_list == '{P3}'") or [{}])[0]
    st, r = wh.verb("pick_list", P3, "cancel")
    check("the warehouse may not cancel a pick list -> 403", st == 403, (st, r))
    st, r = hq.verb("pick_list", P3, "cancel")
    check("head office cancels it -> 200", st == 200, (st, r))
    st, r = wh.verb("delivery_note", dn3.get("name", "x"), "submit")
    check("its draft note cannot be submitted -> 422 pick_list_live", refused(st, r, "pick_list_live"), (st, r))
    api.call("DELETE", f"/api/v1/r/delivery_note/{Api.q(dn3.get('name', 'x'))}")
    st, dn = hq.create("delivery_note", {"customer_order": so3, "outlet": GUDANG, "items": [{"item": S, "qty": 1, "lot": old}]})
    st, r = hq.verb("delivery_note", rec(dn).get("name", "x"), "submit")
    check("a note made by hand still takes a picked expired lot, as before (no pick list rules) -> 200", st == 200, (st, r))
    eq("PP-OLD gave one", lots(api, S).get("PP-OLD"), 4)

    if bs is None:
        return
    # ---------- Biteship: the packages, through the mock
    sh = api.find("shipment", f"delivery_note == '{D1}'")
    if not check("note 1 has its shipment, Belum dipesan", len(sh) == 1 and sh[0]["state"] == "new", sh):
        return
    s = sh[0]
    v = round(s["package_value"])
    v1 = round(v * 2500 / 3700)
    want_items = [{"name": f"Paket 1/2 surat jalan {D1}", "value": v1, "quantity": 1, "weight": 2500, "length": 30, "width": 20, "height": 15},
                  {"name": f"Paket 2/2 surat jalan {D1}", "value": v - v1, "quantity": 1, "weight": 1200}]
    st, out = hq.action("shipment", s["name"], "cek_ongkir")
    body = bs.calls[-1]["body"] if bs.calls else {}
    eq("Cek ongkir: Biteship gets the two packages, the value split by weight", (st, s["parcel_weight"], body.get("items")), (200, 3700, want_items))
    check("Cek ongkir: the rates are on the shipment", len(rec(out).get("rates") or []) > 0, out)
    st, r = hq.patch("shipment", s["name"], {"courier_company": "sicepat", "courier_service": "reg"})
    st, out = hq.action("shipment", s["name"], "pesan_kurir")
    ob = next((c["body"] for c in bs.calls if c["path"] == "/v1/orders"), {})
    eq("Pesan kurir: booked, the order carries the same two packages", (st, rec(out).get("state"), ob.get("items")), (200, "booked", want_items))


# ---------- standalone: demo-grosir with a local Biteship

def main():
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    _argv, sys.argv = sys.argv, [sys.argv[0]]
    import day_one as D  # noqa: E402
    import day_one_grosir  # noqa: E402
    import day_one_action_calls as AC  # noqa: E402
    import biteship_mock  # noqa: E402
    sys.argv = _argv
    bind(D)
    state = tempfile.mkdtemp(prefix="day-one-pp-")
    _, _, connectors = D.lib_env()
    cert, key, _, _ = AC.tls_files(state)
    pricing = json.load(open(os.path.join(connectors, "biteship", "fixtures", "get_rates.json")))["pricing"]
    bsrv, bs = biteship_mock.serve(AC.BITESHIP_KEY, pricing, cert, key)
    patched = AC.patched_connectors(state, connectors, bsrv.server_port, 1)
    env = {"CONNECTORS": patched, "SSL_CERT_FILE": cert, "BITESHIP_API_KEY": AC.BITESHIP_KEY, "FLIP_SECRET_KEY": "x",
           "FLIP_PRIVATE_KEY": "x", "FLIP_VALIDATION_TOKEN": "x"}
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    sd = os.path.join(state, "demo-grosir")
    os.makedirs(sd)
    k = AC.start("demo-grosir", sd, patched, env)
    D.CTX["org"] = D.SITE_ORGS["demo-grosir"][0][0]
    api = D.Api(k.base)
    try:
        day_one_grosir.setup_demo_grosir(api, k)
        scenario_pick_pack(api, bs)
    except Exception as e:  # a crashed part is a failure, not a silent pass
        tb = e.__traceback__
        while tb.tb_next:
            tb = tb.tb_next
        D.fail("pick and pack", f"{type(e).__name__}: {e} (line {tb.tb_lineno})")
    k.stop()
    bsrv.shutdown()
    _, n_gap, n_fail = D.report()
    if n_fail:
        print(f"kept for a look: {state} (serve.log)")
    else:
        shutil.rmtree(state, ignore_errors=True)
    sys.exit(1 if n_fail else 0)


SCENARIOS = {"demo-grosir": [scenario_pick_pack]}

if __name__ == "__main__":
    main()
