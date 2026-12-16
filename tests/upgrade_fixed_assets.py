"""Upgrade check for fixed_assets 1.2 (tests/upgrade.py --site demo-jasa --check fixed_assets, rangka-apps#174): a
straight-line asset, its register row and a depreciation run written before the method, life end and year basis existed
keep depreciating exactly as before. A run drafted before the upgrade (its lines have no through or basis) submits and
cancels, and the next month's run lists the same Rp 100.000 straight-line line."""


def _rec(x):
    return (x or {}).get("record", x) or {}


def before(api):
    st, cat = api.create("asset_category", {"category_name": "Komputer sebelum 1.2", "useful_life_months": 48, "fiscal_group": "kelompok_1"})
    st, a = api.create("fixed_asset", {"asset_name": "Laptop sebelum 1.2", "category": _rec(cat)["name"], "acquisition_date": "2026-08-10",
                                       "cost": 4_800_000, "useful_life_months": 48, "source": "other", "paid_from": "bank"})
    st, a = api.verb("fixed_asset", _rec(a)["name"], "submit")
    asset = _rec(a)["name"]
    st, sep = api.create("depreciation_run", {"period": "2026-09-01"})
    st, sep = api.verb("depreciation_run", _rec(sep)["name"], "submit")
    st, oct_ = api.create("depreciation_run", {"period": "2026-10-01"})   # drafted before the upgrade, submitted after
    return {"asset": asset, "sep": _rec(sep)["name"], "oct": _rec(oct_)["name"]}


def after(api, s, d1):
    def book():
        rows = api.find("asset_book", f"asset == '{s['asset']}'")
        return rows[0] if rows else {}

    b = book()
    d1.eq("old register row: no method (straight line), September depreciated, book value 4.700.000",
          (b.get("depreciation_method") or "", b.get("depreciated_through"), b.get("book_value")), ("", "2026-09-01", 4_700_000))
    st, r = api.verb("depreciation_run", s["oct"], "submit")
    d1.check("October's run drafted before the upgrade submits -> 200", st == 200, (st, r))
    oct_name = _rec(r).get("name", s["oct"])   # a draft takes its number at submit
    b = book()
    d1.eq("after it: October depreciated, book value 4.600.000, still active", (b.get("depreciated_through"), b.get("book_value"), b.get("state")),
          ("2026-10-01", 4_600_000, "active"))
    rows = api.find("gl_entry", f"voucher_type == 'depreciation_run' && voucher == '{oct_name}' && entry == 'post'")
    d1.eq("October's journal as before: 6-1950 100.000 against 1-2900", sorted((x["account"], x["amount"]) for x in rows),
          [("12900", -100_000), ("61950", 100_000)])
    st, nov = api.create("depreciation_run", {"period": "2026-11-01"})
    nov = api.get("depreciation_run", _rec(nov).get("name", "x")) or {}
    ln = [(l["months"], l["amount"], l.get("through")) for l in nov.get("lines", []) if l["asset"] == s["asset"]]
    d1.eq("November's run after the upgrade: one month of 100.000 through November", ln, [(1, 100_000, "2026-11-01")])
    st, r = api.verb("depreciation_run", nov.get("name", "x"), "submit")
    d1.check("November's run submits -> 200", st == 200, (st, r))
    for name, back in ((_rec(r).get("name", "x"), "2026-10-01"), (oct_name, "2026-09-01")):
        st, r = api.verb("depreciation_run", name, "cancel")
        d1.check(f"{name} cancels -> 200 and the register goes back to {back}", st == 200 and book().get("depreciated_through") == back, (st, r, book()))
