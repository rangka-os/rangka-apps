"""Upgrade check for the free rounding unit and the up mode (tests/upgrade.py --site demo-kasir --check rounding):
outlets written while rounding_unit was a select of '0'/'100'/'500'/'1000' keep their stored unit and mode after
migrate (the column stays text, nothing is rewritten), their sales round as before, and only an outlet created after
the upgrade takes the new default (up, Rp 1.000; owner decision, 1 Dec 2026)."""


def before(api):
    st, a = api.create("outlet", {"outlet_name": "Kafe Contoh Lima Ratus", "code": "UPA", "location_type": "store", "supply_from": "OUT-01",
                                  "city": "Bandung", "sales_source": "kasir", "rounding_unit": "500", "rounding_mode": "nearest"})
    st2, b = api.create("outlet", {"outlet_name": "Kafe Contoh Tanpa Bulat", "code": "UPB", "location_type": "store", "supply_from": "OUT-01",
                                   "city": "Bandung", "sales_source": "kasir"})
    st3, it = api.create("item", {"item_name": "Paket uji upgrade", "kind": "service", "stock_uom": "UOM-005", "rate": 120_120})
    assert st == 201 and st2 == 201 and st3 == 201, (st, a, st2, b, st3, it)
    rec = lambda x: (x or {}).get("record", x) or {}
    return {"a": rec(a)["name"], "b": rec(b)["name"], "item": rec(it)["name"]}


def after(api, s, d1):
    a, b = api.get("outlet", s["a"]) or {}, api.get("outlet", s["b"]) or {}
    d1.eq("an outlet set to Rp 500 nearest before the upgrade keeps it", (a.get("rounding_unit"), a.get("rounding_mode")), ("500", "nearest"))
    d1.eq("an outlet created before the upgrade without rounding keeps the old default (no rounding)",
          (b.get("rounding_unit"), b.get("rounding_mode")), ("0", "nearest"))
    d1.eq("the demo restaurant keeps Rp 100 nearest", ((api.get("outlet", "OUT-05") or {}).get("rounding_unit"), (api.get("outlet", "OUT-05") or {}).get("rounding_mode")),
          ("100", "nearest"))
    st, r = api.patch("outlet", s["a"], {"city": "Cimahi"})
    d1.check("the old outlet is still valid when edited after the upgrade -> 200", st == 200, (st, r))
    rec = lambda x: (x or {}).get("record", x) or {}
    for out, want in ((s["a"], (120_120, -120, 120_000)), (s["b"], (120_120, 0, 120_120))):
        st, sh = api.create("pos_shift", {"outlet": out, "opening_cash": 0})
        st2, d = api.create("pos_sale", {"shift": rec(sh).get("name", ""), "items": [{"item": s["item"], "qty": 1}]}) if st == 201 else (st, sh)
        d = rec(d)
        d1.check(f"a sale at {out} after the upgrade rounds as before: {want}", st2 == 201 and (d.get("raw_total"), d.get("rounding"), d.get("grand_total")) == want,
                 (st, sh, st2, d))
    st, c = api.create("outlet", {"outlet_name": "Kafe Contoh Baru", "code": "UPC", "location_type": "store", "supply_from": "OUT-01",
                                  "city": "Bandung", "sales_source": "kasir"})
    c = api.get("outlet", rec(c).get("name", "")) or {}
    d1.eq("an outlet created after the upgrade rounds up to Rp 1.000", (st, c.get("rounding_unit"), c.get("rounding_mode")), (201, "1000", "up"))
