"""Day-one scenarios of demo-kasir (piece kasir + module pos): a shop and a coffee kiosk ringing up a day in Juragan.

Loaded by tests/day_one.py (bind() hands over its helpers and registers the site): `python3 tests/day_one.py --site
demo-kasir`. Fixtures are synthetic (examples/fixtures/demo-kasir). Covered: a shift opened with a float and closed
with the counted drawer (selisih kas journalled), sales in any unit of an item with line and receipt discounts, paid
in cash with change, QRIS or split, receipts numbered per outlet (kernel contract 0009 §2a), goods and recipe
materials out of the outlet's stock (contract 0021 declared moves), a void and a partial return on the same day,
the cashier role limited to its own outlet, two sales at the same moment on one shift, the printed receipt, the
dashboard against the shifts and the journal, and Jalur A next to Jalur B (an outlet takes one sales source). The
books are checked by scenario_accounting after.

Members: Dika (cashier, Toko Dago), Sari (cashier, Kedai Riau), Bayu (cashier, Toko Dago, second register) and Rina
(head_office). The owner (seeded) can do everything.
"""
import math
import os
import threading

H = {}
HQ_OUT, DGO, RIU, CMH = "OUT-01", "OUT-02", "OUT-03", "OUT-04"
AIR, MI, GULA, PULSA = "BRG-0001", "BRG-0002", "BRG-0003", "BRG-0004"
KOPI, SUSU, AREN, GELAS, ROTI = "BRG-0011", "BRG-0012", "BRG-0013", "BRG-0014", "BRG-0015"
KSA, KHT = "BRG-0021", "BRG-0022"
DUS_AIR, DUS_MI, PAK_MI = "KONV-0001", "KONV-0002", "KONV-0003"
COST = {AIR: 2500, MI: 2600, GULA: 15000, KOPI: 120000, SUSU: 20000, AREN: 40000, GELAS: 600, ROTI: 6000}
RECIPE = {KSA: {KOPI: 0.018, SUSU: 0.15, AREN: 0.025, GELAS: 1}, KHT: {KOPI: 0.015, GELAS: 1}}

_R, _RP = {"read"}, {"read", "print"}
_ALL = {"read", "create", "write", "delete", "submit", "cancel", "amend", "export", "print"}
MATRIX = {
    "pos_shift": {"head_office": {"read", "create", "write", "export", "print"}, "cashier": {"read", "create", "write", "print"}},
    "pos_shift_close": {"head_office": _ALL - {"amend"}, "cashier": {"read", "create", "write", "delete", "submit", "print"}},
    "pos_sale": {"head_office": _ALL, "cashier": _ALL - {"export"}, "outlet_staff": _R},
    "dining_area": {"head_office": {"read", "create", "write", "delete"}, "cashier": _R, "outlet_staff": _R},
    "dining_table": {"head_office": {"read", "create", "write", "delete"}, "cashier": _R, "outlet_staff": _R},
    "pos_guard": {"head_office": {"create"}, "cashier": {"create"}, "outlet_staff": {"create"}},   # never stored (a flow's refusal)
    # a late device receipt's tracker (t_d7335f28): written by the flows of the cashier who sends or voids the receipt
    "pos_late_sale": {"head_office": {"read", "create", "write", "export"}, "cashier": {"read", "create", "write"}},
}
# what the cashier reads besides its own models (role scope: its outlets only)
CASHIER_READS = ("item", "item_category", "uom", "uom_conversion", "outlet", "stock_balance", "gl_entry", "period_close", "outlet_sales", "outlet_takings")
MEMBERS = [("dika", "cashier", "dika.dago@contohwarung.test", "Dika Contoh", DGO),
           ("sari", "cashier", "sari.riau@contohwarung.test", "Sari Contoh", RIU),
           ("bayu", "cashier", "bayu.dago@contohwarung.test", "Bayu Contoh", DGO),
           ("hq", "head_office", "rina@contohwarung.test", "Rina Contoh", "")]


def bind(m):
    for k in ("ok", "fail", "check", "eq", "CTX", "Api", "denied", "dashboard", "num", "chart_map", "secrets", "messages",
              "kernel_today", "page_text", "decide", "approvals_of", "import_commit", "rows_all"):
        H[k] = getattr(m, k)
    globals().update(H)
    H["day_one"] = m    # Kernel, Api and SITE_ORGS for the kasir-only site (scenario_pos_kasir_only_site)
    m.SITE_ORGS["demo-kasir"] = [("warung_contoh", "demo-kasir")]
    # the shared matrix check runs for a cashier (its 403s on every other money model); head office is checked here
    m.SITE_MEMBERS["demo-kasir"] = [("dika", "cashier")]
    m.MATRIX.update(MATRIX)
    for model in CASHIER_READS:
        m.MATRIX[model] = dict(m.MATRIX[model], cashier=_R)


def rec(x):
    return (x or {}).get("record", x) or {}


def rules(resp):
    return [e.get("rule") for e in (resp or {}).get("errors", [])] if isinstance(resp, dict) else []


def rnd(x):
    """CEL round(): half away from zero (amounts here are positive)."""
    return int(math.floor(x + 0.5)) if x >= 0 else -int(math.floor(-x + 0.5))


def yymm():
    return kernel_today().strftime("%y%m")


def ppn_of(total):
    return rnd(total * 12 * 11 / (100 * 12 + 12 * 11))


def gl(api, model, name, entry="post"):
    out = {}
    for r in api.find("gl_entry", f"voucher_type == '{model}' && voucher == '{name}' && entry == '{entry}'"):
        out[r["account"]] = out.get(r["account"], 0) + r["amount"]
    return out


def bal(api, outlet, item):
    rows = api.find("stock_balance", f"outlet == '{outlet}' && item == '{item}'")
    return round(rows[0]["qty"], 4) if rows else 0


def setup_demo_kasir(api, k):
    st, me = api.call("GET", "/auth/me")
    org = ((me or {}).get("org") or {}).get("id") or "warung_contoh"
    CTX.update(kernel=k, org=org)
    pw = secrets.token_urlsafe(18)   # throwaway password of a throwaway database
    for key, role, email, name, outlets in MEMBERS:
        code, out = k.user_add(email, role, org, name, outlets=outlets, password=pw)
        cl = Api.login(k.base, email, pw) if code == 0 else None
        if cl is None:
            CTX["login_error"] = f"{email}: " + (out if code else "login refused")
            fail("setup: add and sign in the members", CTX["login_error"])
            return
        CTX[key] = cl


def open_shift(cl, outlet, cash, label):
    st, s = cl.create("pos_shift", {"outlet": outlet, "opening_cash": cash})
    check(f"{label}: shift opened -> 201", st == 201, (st, s))
    return rec(s) if st == 201 else {}


def sale(cl, shift, lines, label, submit=True, **extra):
    """A draft sale (and its payment when submit); returns (status, record or error body)."""
    st, s = cl.create("pos_sale", dict({"shift": shift, "items": lines}, **extra))
    if st != 201:
        return st, s
    s = rec(s)
    if not submit:
        return st, s
    st, r = cl.verb("pos_sale", s["name"], "submit")
    return st, (rec(r) if st == 200 else r)


def void(cl, name, approve=True):
    """A cashier's void waits for head office (approval void, contract 0007): ask, then let Rina decide. Returns the
    (status, body) of the cancel as it finally ran, or of the request when approve is False."""
    st, r = cl.verb("pos_sale", name, "cancel")
    if st != 202 or not approve:
        return st, r
    return H["decide"](CTX["hq"], r["approval"]["id"])


def drop(cl, name):
    """Delete a draft pos_sale (an open bill the scenario no longer needs)."""
    return cl.call("DELETE", f"/api/v1/r/pos_sale/{cl.q(name)}")


def shift_of(api, name):
    return api.get("pos_shift", name) or {}


KASIR_ONLY_FIXTURES = """# Synthetic: the smallest site of the kasir piece alone, one outlet, one service and one stocked good.
uom:
  - {name: UOM-001, uom_name: Pcs}
outlet:
  - {name: OUT-01, outlet_name: Kantor Contoh, code: HO, city: Bandung, is_head_office: true, active: true}
  - {name: OUT-02, outlet_name: Laundry Contoh, code: LDR, city: Depok, sales_source: kasir, active: true}
item:
  - {name: BRG-0001, item_name: Cuci kiloan, kind: service, stock_uom: UOM-001, rate: 8000}
  - {name: BRG-0002, item_name: Deterjen sachet, kind: good, stock_uom: UOM-001, rate: 3000, standard_cost: 1800}
"""


def scenario_pos_kasir_only_site(api):
    """A site of the kasir piece alone, as Cloud's studio builds one (apps: [kasir], no outlet_sales): a cash receipt
    submits. pos_sale_on_submit read `forms` of a find_all its `if: app_installed('outlet_sales')` had skipped, and every
    receipt failed with 500 "undeclared reference to forms" (host smoke 13 Nov, kartu t_e5c261bb)."""
    import os
    import shutil
    import tempfile
    d1 = H["day_one"]
    state, k = None, None
    try:
        state = tempfile.mkdtemp(prefix="day-one-kasir-only-")
        site_dir = os.path.join(state, "site")
        shutil.copytree(os.path.join(d1.ROOT, "examples", "sites", "demo-kasir"), site_dir)
        for name in ("config.rk", "features.rk"):
            path = os.path.join(site_dir, name)
            text = open(path).read()
            assert "apps: [kasir, penjualan_harian, stok_outlet, dapur, pembukuan, pesan_meja, pesan_online]" in text, name
            open(path, "w").write(text.replace("apps: [kasir, penjualan_harian, stok_outlet, dapur, pembukuan, pesan_meja, pesan_online]", "apps: [kasir]"))
        fixtures = os.path.join(state, "fixtures")
        os.makedirs(fixtures)
        open(os.path.join(fixtures, "demo.rk"), "w").write(KASIR_ONLY_FIXTURES)
        d1.SITE_ORGS["demo-kasir-only"] = [("warung_contoh", fixtures)]   # an absolute path: os.path.join keeps it
        k = d1.Kernel("demo-kasir-only", state, site_dir=site_dir)
        k.start()
        owner = d1.Api(k.base)
        st, resp = owner.call("GET", "/api/v1/r/outlet_sales")
        check("kasir-only site: outlet_sales is not installed (its records answer 404)", st == 404, (st, resp))
        s = open_shift(owner, "OUT-02", 100_000, "kasir-only site")
        if not s:
            return
        st, r = sale(owner, s["name"], [{"item": "BRG-0001", "qty": 3}], "", payments=[{"method": "cash", "amount": 30_000}])
        check("kasir-only site: a cash receipt submits -> 200 (no 'undeclared reference to forms')", st == 200, (st, r))
        got = shift_of(owner, s["name"])
        eq("kasir-only site: the shift counts the receipt (1 sale, net 24.000, cash 24.000)",
           (got.get("sales_count"), got.get("net_total"), got.get("cash_total")), (1, 24_000, 24_000))
        # a stocked good (audit #74 I1): the opening count, then the sale takes it out of the outlet at standard cost
        st, c = owner.create("stock_count", {"outlet": "OUT-02", "items": [{"item": "BRG-0002", "counted_qty": 10}]})
        if check("kasir-only site: opening count of the good -> 201", st == 201, (st, c)):
            st, r = owner.verb("stock_count", rec(c)["name"], "submit")
            check("kasir-only site: opening count submitted", st == 200, (st, r))
        eq("kasir-only site: the outlet holds 10 sachets", bal(owner, "OUT-02", "BRG-0002"), 10)
        st, r = sale(owner, s["name"], [{"item": "BRG-0002", "qty": 2}], "", payments=[{"method": "cash", "amount": 10_000}])
        check("kasir-only site: a receipt of a stocked good submits -> 200", st == 200, (st, r))
        eq("kasir-only site: the sale takes 2 out of the outlet's stock", bal(owner, "OUT-02", "BRG-0002"), 8)
        eq("kasir-only site: the head office's stock of the good is untouched", bal(owner, "OUT-01", "BRG-0002"), 0)
        got = shift_of(owner, s["name"])
        eq("kasir-only site: the shift counts both receipts and the good's cost (2 sales, net 30.000, cogs 3.600)",
           (got.get("sales_count"), got.get("net_total"), got.get("cogs_total")), (2, 30_000, 3_600))
    finally:
        if k is not None:
            k.stop()
        if state is not None:
            shutil.rmtree(state, ignore_errors=True)


def scenario_pos_day_source_kept_after_removal(api):
    """Audit rangka-apps#74 L1: an outlet's daily form submitted today, the outlet moved to the cashier, then the daily
    sales app removed from the site: the cashier's receipt for that day is still refused (outlets/outlet_day keeps
    the day's source; the old guard could not see a daily form of an app no longer installed)."""
    import os
    import shutil
    import subprocess
    import tempfile
    d1 = H["day_one"]
    state, k = None, None
    try:
        state = tempfile.mkdtemp(prefix="day-one-day-source-")
        site_dir = os.path.join(state, "site")
        shutil.copytree(os.path.join(d1.ROOT, "examples", "sites", "demo-kasir"), site_dir)
        k = d1.Kernel("demo-kasir", state, site_dir=site_dir)
        k.start()
        owner = d1.Api(k.base)
        today = kernel_today().isoformat()
        st, f = owner.create("outlet_sales", {"outlet": CMH, "date": today, "lines": [{"item": GULA, "qty": 2, "gross": 36_000}]})
        if not check("day source: Cimahi's daily form -> 201", st == 201, (st, f)):
            return
        st, r = owner.verb("outlet_sales", rec(f)["name"], "submit")
        check("day source: Cimahi's daily form submitted", st == 200, (st, r))
        day = owner.find("outlet_day", f"outlet == '{CMH}' && date == '{today}'")
        eq("day source: the day is marked 'harian' with the form", [(x.get("source"), x.get("document")) for x in day], [("harian", rec(r).get("name") or rec(f)["name"])])
        # nobody writes the marker by hand (audit #77 F1/F2): a new one is refused, a change is dropped
        st, resp = owner.create("outlet_day", {"outlet": CMH, "date": today, "source": "", "day_key": "x"})
        check("day source: a marker cannot be made through the API (read_only fields)", st in (400, 403, 422), (st, resp))
        if day:
            owner.patch("outlet_day", day[0]["name"], {"source": "", "day_key": "y"})
            again = owner.find("outlet_day", f"outlet == '{CMH}' && date == '{today}'")
            eq("day source: an edit through the API leaves the marker as it was", [(x.get("source"), x.get("day_key")) for x in again],
               [("harian", day[0].get("day_key"))])
        owner.patch("outlet", CMH, {"sales_source": "kasir"})
        # the owner removes the daily sales app (penjualan_harian) the same day
        k.stop_serve()
        for name in ("config.rk", "features.rk"):
            path = os.path.join(site_dir, name)
            text = open(path).read()
            assert "apps: [kasir, penjualan_harian, stok_outlet, dapur, pembukuan, pesan_meja, pesan_online]" in text, name
            open(path, "w").write(text.replace("apps: [kasir, penjualan_harian, stok_outlet, dapur, pembukuan, pesan_meja, pesan_online]", "apps: [kasir, stok_outlet, dapur, pembukuan, pesan_meja]"))
        r = subprocess.run([k.binary, "migrate"] + k.args(), capture_output=True, text=True)
        check("day source: migrate without penjualan_harian", r.returncode == 0, r.stderr[-400:])
        k.serve()
        st, resp = owner.call("GET", "/api/v1/r/outlet_sales")
        check("day source: outlet_sales is gone from the site (404)", st == 404, st)
        s = open_shift(owner, CMH, 0, "day source: Cimahi")
        if not s:
            return
        st, resp = sale(owner, s["name"], [{"item": PULSA, "qty": 1}], "", payments=[{"method": "cash", "amount": 5_000}])
        check("day source: a receipt for that day is still refused -> 422 daily_sales_same_day", st == 422 and "daily_sales_same_day" in rules(resp), (st, resp))
    finally:
        if k is not None:
            k.stop()
        if state is not None:
            shutil.rmtree(state, ignore_errors=True)


def scenario_pos_day_source_backfill(api):
    """Audit rangka-apps#77 F3: days submitted before outlets/outlet_day existed get their marker from the backfill
    flows (outlet_day_backfill_kasir in pos, outlet_day_backfill_harian in outlet_sales), with the right source, and a
    second run adds nothing. Card t_0dba5917: the kasir backfill walks back 30 days per run (the first run only records
    where it starts), marks a day with its first receipt, and records done once no receipt is older."""
    import datetime
    import os
    import shutil
    import subprocess
    import tempfile
    d1 = H["day_one"]
    state, k = None, None
    try:
        state = tempfile.mkdtemp(prefix="day-one-day-backfill-")
        site_dir = os.path.join(state, "site")
        shutil.copytree(os.path.join(d1.ROOT, "examples", "sites", "demo-kasir"), site_dir)
        k = d1.Kernel("demo-kasir", state, site_dir=site_dir)
        k.start()
        owner = d1.Api(k.base)
        today = kernel_today().isoformat()
        old = (kernel_today() - datetime.timedelta(days=40)).isoformat()
        s = open_shift(owner, DGO, 0, "backfill: Dago")
        names = []
        for what in ("a receipt at Toko Dago", "a second receipt at Toko Dago the same day", "a receipt moved 40 days back"):
            st, r = sale(owner, s.get("name"), [{"item": PULSA, "qty": 1}], "", payments=[{"method": "cash", "amount": 5_000}]) if s else (0, None)
            check(f"backfill: {what} -> 200", st == 200, (st, r))
            names.append(rec(r).get("name") if isinstance(r, dict) else None)
        st, f = owner.create("outlet_sales", {"outlet": CMH, "date": today, "lines": [{"item": GULA, "qty": 1, "gross": 18_000}]})
        if check("backfill: Cimahi's daily form -> 201", st == 201, (st, f)):
            st, sub = owner.verb("outlet_sales", rec(f)["name"], "submit")
            check("backfill: Cimahi's daily form submitted", st == 200, (st, sub))
        # as before outlet_day existed: no marker at all; one receipt of Dago belongs to a day 40 days back
        psql = os.path.join(os.environ.get("PGBIN", ""), "psql")
        if not os.access(psql, os.X_OK):
            psql = shutil.which("psql") or "psql"
        sql = f"delete from r_outlet_day; delete from r_outlet_day_backfill; update r_pos_sale set date = '{old}' where name = '{names[2]}'"
        out = subprocess.run([psql, k.db, "-X", "-v", "ON_ERROR_STOP=1", "-c", sql], capture_output=True, text=True)
        check("backfill: markers removed (the state before outlet_day), a receipt dated 40 days back", out.returncode == 0, out.stderr[-300:])
        eq("backfill: no marker left", len(owner.find("outlet_day", "true")), 0)

        def run(flow):
            st, res = owner.call("POST", f"/api/v1/flows/{flow}/run", {})
            check(f"backfill: {flow} runs -> 200", st == 200, (st, res))
            return (res or {}).get("steps") or []

        def kasir_state():
            x = owner.find("outlet_day_backfill", "key == 'kasir'")
            return (x[0].get("before"), bool(x[0].get("done"))) if x else None

        run("outlet_day_backfill_kasir")
        tomorrow = (kernel_today() + datetime.timedelta(days=1)).isoformat()
        eq("backfill kasir run 1: only records where it starts (before tomorrow, not done), marks nothing",
           (kasir_state(), len(owner.find("outlet_day", "source == 'kasir'"))), ((tomorrow, False), 0))
        run("outlet_day_backfill_kasir")
        start2 = (kernel_today() - datetime.timedelta(days=29)).isoformat()
        eq("backfill kasir run 2: today's Dago day marked with its first receipt; a receipt is older, so not done",
           ([(x["outlet"], x["date"], x.get("document")) for x in owner.find("outlet_day", "source == 'kasir'")], kasir_state()),
           ([(DGO, today, names[0])], (start2, False)))
        run("outlet_day_backfill_kasir")
        eq("backfill kasir run 3: the day 40 days back marked, nothing older, done",
           (sorted((x["date"], x.get("document")) for x in owner.find("outlet_day", "source == 'kasir'")), kasir_state()[1]),
           (sorted([(today, names[0]), (old, names[2])]), True))
        run("outlet_day_backfill_harian")
        got = sorted((x["outlet"], x["date"], x["source"]) for x in owner.find("outlet_day", "true"))
        eq("backfill: Dago marked kasir (two days), Cimahi marked harian", got, sorted([(DGO, today, "kasir"), (DGO, old, "kasir"), (CMH, today, "harian")]))
        for flow in ("outlet_day_backfill_kasir", "outlet_day_backfill_harian"):
            run(flow)
        eq("backfill: a further run adds nothing", len(owner.find("outlet_day", "true")), 3)
        eq("backfill: each source is recorded done", sorted((x["key"], bool(x.get("done"))) for x in owner.find("outlet_day_backfill", "true")),
           [("harian", True), ("kasir", True)])
        # audit rangka-apps#79 F1: once done, a run reads only its done row, not the receipts or daily records
        for flow, models in (("outlet_day_backfill_kasir", ("pos_sale",)), ("outlet_day_backfill_harian", ("outlet_sales", "outlet_takings"))):
            steps = run(flow)
            read = [x for x in steps if any(f"find_all {m} " in x or f"find {m} " in x for m in models)]
            check(f"backfill: {flow} after done reads no document, skipped", not read and any("skipped" in x for x in steps), steps)
    finally:
        if k is not None:
            k.stop()
        if state is not None:
            shutil.rmtree(state, ignore_errors=True)


def scenario_pos_opening_stock(api):
    """Head office counts the opening stock of both outlets (stock_count: in at the items' standard cost)."""
    hq = CTX.get("hq")
    if not hq:
        fail("demo-kasir members signed in", CTX.get("login_error"))
        return
    for outlet, items in ((DGO, {AIR: 200, MI: 200, GULA: 20}), (RIU, {KOPI: 2, SUSU: 10, AREN: 2, GELAS: 200, ROTI: 20})):
        st, c = hq.create("stock_count", {"outlet": outlet, "items": [{"item": i, "counted_qty": q} for i, q in items.items()]})
        if check(f"opening count {outlet}: draft -> 201", st == 201, (st, c)):
            st, r = hq.verb("stock_count", rec(c)["name"], "submit")
            check(f"opening count {outlet}: submitted", st == 200, (st, r))
    eq("Toko Dago holds 200 bottles of water", bal(api, DGO, AIR), 200)
    eq("Kedai Riau holds 2 kg of coffee", bal(api, RIU, KOPI), 2)


def scenario_pos_shift(api):
    """A cashier opens one shift per outlet with a float; a second one, another outlet's or a changed float is refused."""
    dika, sari = CTX.get("dika"), CTX.get("sari")
    if not (dika and sari):
        return
    s = open_shift(dika, DGO, 200_000, "Dika at Toko Dago")
    if not s:
        return
    CTX["shift_dgo"] = s["name"]
    eq("the shift is numbered per outlet when it opens; it carries the cashier, today and state open", (s["name"], s.get("cashier"), s.get("opening_date"), s.get("state")),
       (f"SESI-DGO-{yymm()}-0001", "dika.dago@contohwarung.test", kernel_today().isoformat(), "open"))
    st, resp = dika.create("pos_shift", {"outlet": DGO, "opening_cash": 50_000})
    check("a second open shift of the same cashier at the same outlet -> 422 shift_already_open", st == 422 and "shift_already_open" in rules(resp), (st, resp))
    st, resp = dika.create("pos_shift", {"outlet": RIU, "opening_cash": 50_000})
    check("Dika cannot open a shift at Kedai Riau (not their outlet) -> 403", denied(st, resp), (st, resp))
    st, resp = dika.patch("pos_shift", s["name"], {"opening_cash": 900_000})
    check("the float cannot be raised once the shift is open -> 422 shift_changed", st == 422 and "shift_changed" in rules(resp), (st, resp))
    st, resp = dika.patch("pos_shift", s["name"], {"sales_count": 99, "net_total": 1, "state": "closed"})
    eq("the totals and the state of a shift are the flows' to write (read_only)",
       tuple(shift_of(api, s["name"]).get(f) for f in ("sales_count", "net_total", "state")), (0, 0, "open"))
    r = open_shift(sari, RIU, 150_000, "Sari at Kedai Riau")
    CTX["shift_riu"] = r.get("name")
    st, resp = api.create("outlet", {"outlet_name": "Pop-up Salah", "code": "Pop up"})
    check("an outlet code takes capitals, digits and '-' only -> 422 code_shape", st == 422 and "code_shape" in rules(resp), (st, resp))
    # an outlet without a code cannot number receipts
    st, o = api.create("outlet", {"outlet_name": "Pop-up Contoh", "sales_source": "kasir"})
    if check("owner adds an outlet without a code", st == 201, (st, o)):
        st, resp = api.create("pos_shift", {"outlet": rec(o)["name"], "opening_cash": 0})
        check("a shift at an outlet without a code -> 409 numbering (its number carries the code)", st == 409 and (resp or {}).get("error", {}).get("code") == "numbering", (st, resp))
        api.patch("outlet", rec(o)["name"], {"active": False})


def scenario_pos_retail_sale(api):
    """Toko Dago: bottles, a dus (its own price), a pak of noodles, a line discount and a receipt discount, cash with
    change. The receipt is numbered per outlet, stock leaves in the stock unit, the journal splits PPN out."""
    dika, shift = CTX.get("dika"), CTX.get("shift_dgo")
    if not (dika and shift):
        return
    lines = [{"item": AIR, "qty": 2}, {"item": AIR, "qty": 1, "packing": DUS_AIR}, {"item": MI, "qty": 1, "packing": PAK_MI},
             {"item": MI, "qty": 1, "packing": DUS_MI}, {"item": GULA, "qty": 1, "discount_pct": 10}]
    st, draft = sale(dika, shift, lines, "", submit=False, discount_amount=1_000, payments=[{"method": "cash", "amount": 500_000}])
    if not check("Dika drafts a sale -> 201", st == 201, (st, draft)):
        return
    gross = 8_000 + 84_000 + 16_500 + 140_000 + 18_000    # dus of noodles: no own price, 40 x 3.500
    sub = gross - 1_800
    eq("prices per unit: item, the dus's own price, the pak's own price, item x factor; line discount 10%",
       [(l["rate"], l["stock_qty"], l["amount"]) for l in draft["items"]],
       [(4000, 2, 8000), (84000, 24, 84000), (16500, 5, 16500), (140000, 40, 140000), (18000, 1, 16200)])
    total = sub - 1_000
    eq("totals: subtotal, discounts, total, cash, change", (draft["gross_total"], draft["subtotal"], draft["discount_total"], draft["grand_total"],
                                                           draft["cash_amount"], draft["qris_amount"], draft["change_amount"]),
       (gross, sub, 2_800, total, total, 0, 500_000 - total))
    # a cashier sees the receipt's prices, never its cost or margin (card t_09a89bcd; pos_shift already hides its COGS)
    cost = sorted(k for k in ("cogs_total", "margin") if k in draft) + sorted({"items.cogs" for l in draft["items"] if "cogs" in l})
    check("a cashier's receipt carries no cost or margin", not cost, cost)
    # a cashier gives discounts, never a price
    st, resp = dika.patch("pos_sale", draft["name"], {"items": [dict(l, rate=1) for l in lines]})
    eq("a typed price is ignored (rate is computed from the item)", [l["rate"] for l in rec(api.get("pos_sale", draft["name"]))["items"]][:1], [4000])
    st, r = dika.verb("pos_sale", draft["name"], "submit")
    r = rec(r)
    if not check("Dika takes the payment (submit) -> 200", st == 200 and r.get("docstatus") == 1, (st, r)):
        return
    CTX["sale1"] = r
    eq("the receipt is numbered per outlet: STRK-DGO-YYMM-00001", r["name"], f"STRK-DGO-{yymm()}-00001")
    eq("stock left Toko Dago in the stock unit (2 + 24 bottles, 5 + 40 packs, 1 sugar)",
       (bal(api, DGO, AIR), bal(api, DGO, MI), bal(api, DGO, GULA)), (174, 155, 19))
    cogs = 26 * 2500 + 45 * 2600 + 15000
    own = rec(api.get("pos_sale", r["name"]))   # the owner's view: the cashier does not see cost or margin
    eq("cogs: goods out at their average cost", (own["cogs_total"], own["margin"]), (cogs, total - cogs))
    ppn = ppn_of(total)
    pph = rnd((total - ppn) * 5 / 1000)
    eq("PPN inside the PKP price and the final PPh", (r["ppn_in_sales"], r["pph_final"]), (ppn, pph))
    eq("journal: takings held, revenue net of PPN, PPN, final PPh, HPP out of stock", gl(api, "pos_sale", r["name"]),
       {"11150": total, "41100": -(total - ppn), "21200": -ppn, "69100": pph, "21310": -pph, "51100": cogs, "11400": -cogs})
    s = shift_of(api, shift)
    eq("the shift counts the receipt (count, net, cash)", (s["sales_count"], s["net_total"], s["cash_total"], s["qris_total"], s["expected_cash"]),
       (1, total, total, 0, 200_000 + total))
    # QRIS, then split
    st, q = sale(dika, shift, [{"item": AIR, "qty": 3}], "", payments=[{"method": "qris", "amount": 12_000, "ref": "QR-0001"}])
    if check("QRIS sale -> 200, numbered 00002", st == 200 and q.get("name") == f"STRK-DGO-{yymm()}-00002", (st, q)):
        CTX["sale_qris"] = q
        eq("QRIS: no cash, no change", (q["method"], q["cash_amount"], q["qris_amount"], q["change_amount"]), ("qris", 0, 12_000, 0))
    st, sp = sale(dika, shift, [{"item": GULA, "qty": 2}], "", payments=[{"method": "qris", "amount": 16_000, "ref": "QR-0002"}, {"method": "cash", "amount": 50_000}])
    if check("split sale -> 200, numbered 00003", st == 200 and sp.get("name") == f"STRK-DGO-{yymm()}-00003", (st, sp)):
        CTX["sale_split"] = sp
        eq("split: 16.000 QRIS, 50.000 cash handed over, 20.000 kept, change 30.000",
           (sp["method"], sp["qris_amount"], sp["cash_received"], sp["cash_amount"], sp["change_amount"]), ("split", 16_000, 50_000, 20_000, 30_000))
    st, big = dika.create("pos_sale", {"shift": shift, "items": [{"item": GULA, "qty": 1, "discount_pct": 50}]})
    st, resp = dika.verb("pos_sale", rec(big)["name"], "submit") if st == 201 else (st, big)
    if check("a 50% discount waits for head office -> 202", st == 202 and resp.get("approval", {}).get("approvers") == ["head_office"], (st, resp)):
        st, resp = decide(CTX["hq"], resp["approval"]["id"])
        check("Rina approves the discount: the receipt is paid", st == 200, (st, resp))
        CTX["sale_big"] = rec(resp).get("record", rec(resp))
    st, sv = sale(dika, shift, [{"item": PULSA, "qty": 1}], "")
    if check("a service sale (no stock) -> 200", st == 200, (st, sv)):
        eq("a service moves no stock", api.find("stock_move", f"voucher == '{sv['name']}'"), [])
    s = shift_of(api, shift)
    eq("shift after five receipts", (s["sales_count"], s["cash_total"], s["qris_total"]), (5, total + 20_000 + 9_000 + 3_000, 12_000 + 16_000))


def scenario_pos_variants(api):
    """Variants (#267): an import makes one group of three sizes, a cashier sells the Large one at its own price, and the
    stock and the sale lines roll up per product through the hidden variant_group."""
    dika, shift = CTX.get("dika"), CTX.get("shift_dgo")
    if not (dika and shift):
        return
    csv = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "examples", "fixtures", "imports", "item_master_varian.csv"), "rb").read()
    pv, c = import_commit(api, "item_master", "varian.csv", csv, label="variants import")
    if not c:
        return
    eq("variants import: 4 items created", len(c["records"]), 4)
    by = {i["sku"]: i for i in rows_all(api, "item", "sku.startsWith('KAOS-POLOS') || sku == 'TOPI-HITAM'")}
    eq("a group of 3 sizes shares one variant_group (the tile title falls back to the shared name prefix)",
       sorted((by[k]["variant_group"], by[k]["variant_label"], by[k]["item_name"]) for k in ("KAOS-POLOS-S", "KAOS-POLOS-M", "KAOS-POLOS-L")),
       [("KAOS-POLOS", "L", "Kaos Polos L"), ("KAOS-POLOS", "M", "Kaos Polos M"), ("KAOS-POLOS", "S", "Kaos Polos S")])
    eq("an item without variants has no group", by["TOPI-HITAM"].get("variant_group") or "", "")
    st, bad = api.create("item", {"item_name": "Kaos tanpa varian", "sku": "KAOS-X", "kind": "good", "stock_uom": by["TOPI-HITAM"]["stock_uom"],
                                   "rate": 1000, "variant_group": "KAOS-X"})
    check("a group without a variant name is refused", st in (400, 422), (st, bad))
    large, small = by["KAOS-POLOS-L"]["name"], by["KAOS-POLOS-S"]["name"]
    st, r = sale(dika, shift, [{"item": large, "qty": 2}, {"item": small, "qty": 1}, {"item": by["TOPI-HITAM"]["name"], "qty": 1}], "variants", payments=[{"method": "cash", "amount": 500_000}])
    if not check("Dika sells Large x2 and Small x1 -> submitted", st == 200 and r.get("docstatus") == 1, (st, r)):
        return
    eq("picking Large adds the Large item at its own price", sorted((l["item"], l["rate"], l["qty"]) for l in r["items"] if l["item"] != by["TOPI-HITAM"]["name"]),
       sorted([(large, 60000, 2), (small, 50000, 1)]))
    eq("sale lines carry the product group", {l["variant_group"] for l in rec(api.get("pos_sale", r["name"]))["items"]}, {"KAOS-POLOS", ""})
    rows = api.find("stock_balance", f"outlet == '{DGO}' && variant_group == 'KAOS-POLOS'")
    eq("stock per product rolls up the 3 variants (sum of the sizes)", round(sum(b["qty"] for b in rows), 4), -3)
    topi = by["TOPI-HITAM"]["name"]
    hq = CTX.get("hq") or api
    st, _r = hq.patch("item", topi, {"variant_group": "TOPI", "variant_label": "Hitam"})
    check("head office groups an item after its balance exists -> 200 (no stock_balance write needed)", st == 200, (st, _r))
    st, _r = api.call("POST", "/api/v1/flows/stock_balance_variant_group/run", {})
    check("the scheduled refresh runs -> 200", st == 200, (st, _r))
    tb = api.find("stock_balance", f"outlet == '{DGO}' && item == '{topi}'")
    eq("the balance follows the item's new group (roll-up never goes stale)", [b["variant_group"] for b in tb], ["TOPI"])
    moves = api.find("stock_move", f"outlet == '{DGO}' && variant_group == 'KAOS-POLOS'")
    check("stock moves carry the product group", len(moves) >= 2 and all(m["variant_group"] == "KAOS-POLOS" for m in moves), len(moves))


def scenario_pos_fnb_sale(api):
    """Kedai Riau: menu items take their recipe's materials out; a good without a recipe goes out as itself. The
    receipts of this outlet count from 00001 on their own."""
    sari, shift = CTX.get("sari"), CTX.get("shift_riu")
    if not (sari and shift):
        return
    st, r = sale(sari, shift, [{"item": KSA, "qty": 2, "note": "kurang manis"}, {"item": KHT, "qty": 1}, {"item": ROTI, "qty": 1}], "", buyer="Meja 4",
                 payments=[{"method": "cash", "amount": 100_000}])
    if not check("Sari sells two kopi susu aren, a kopi hitam and a roti -> 200", st == 200, (st, r)):
        return
    CTX["sale_riu"] = r
    eq("Kedai Riau numbers its own receipts: STRK-RIU-YYMM-00001", r["name"], f"STRK-RIU-{yymm()}-00001")
    used = {KOPI: 2 * 0.018 + 0.015, SUSU: 0.3, AREN: 0.05, GELAS: 3}
    eq("materials out through the recipes, roti as itself",
       {i: bal(api, RIU, i) for i in (KOPI, SUSU, AREN, GELAS, ROTI)},
       {KOPI: round(2 - used[KOPI], 4), SUSU: 9.7, AREN: 1.95, GELAS: 197, ROTI: 19})
    # per line, per material: round(qty x average)
    cogs = (rnd(0.036 * 120000) + rnd(0.3 * 20000) + rnd(0.05 * 40000) + rnd(2 * 600)) + (rnd(0.015 * 120000) + rnd(600)) + 6000
    eq("cogs of the receipt = the recipe materials and the roti at their average", rec(api.get("pos_sale", r["name"]))["cogs_total"], cogs)
    eq("change", r["change_amount"], 100_000 - (2 * 22_000 + 15_000 + 15_000))


def scenario_pos_guards(api):
    """Rules of a sale: one shift per cashier, the outlet's own, no negative or oversized discounts, enough cash; the
    cashier role sees its own outlet only."""
    dika, sari, bayu, hq = CTX.get("dika"), CTX.get("sari"), CTX.get("bayu"), CTX.get("hq")
    shift = CTX.get("shift_dgo")
    if not (dika and sari and bayu and hq and shift):
        return
    st, resp = sale(sari, shift, [{"item": AIR, "qty": 1}], "", submit=False)
    check("Sari cannot sell on a Toko Dago shift (outlet out of scope, or not her shift) -> 403/422", denied(st, resp) or (st == 422 and "own_shift" in rules(resp)), (st, resp))
    st, resp = sale(bayu, shift, [{"item": AIR, "qty": 1}], "", submit=False)
    check("Bayu (same outlet) cannot ring up on Dika's shift -> 422 own_shift", st == 422 and "own_shift" in rules(resp), (st, resp))
    for label, body, rule in (
            ("qty 0", {"items": [{"item": AIR, "qty": 0}]}, "qty_positive"),
            ("line discount 120%", {"items": [{"item": AIR, "qty": 1, "discount_pct": 120}]}, "line_discount_range"),
            ("receipt discount above the subtotal", {"items": [{"item": AIR, "qty": 1}], "discount_amount": 5_000}, "receipt_discount_range"),
            ("a unit of another item", {"items": [{"item": GULA, "qty": 1, "packing": DUS_AIR}]}, "unit_of_item"),
            ("QRIS above the total (change only from cash)", {"items": [{"item": AIR, "qty": 1}], "payments": [{"method": "qris", "amount": 5_000}]}, "qris_not_over"),
            ("cash handed over below the total", {"items": [{"item": GULA, "qty": 1}], "payments": [{"method": "cash", "amount": 10_000}]}, "paid_enough"),
            ("a payment of 0", {"items": [{"item": AIR, "qty": 1}], "payments": [{"method": "cash", "amount": 0}, {"method": "cash", "amount": 4_000}]}, "payment_positive"),
            ("an item without a price", {"items": [{"item": KOPI, "qty": 1}]}, "priced")):
        st, resp = dika.create("pos_sale", dict({"shift": shift}, **body))
        check(f"refused: {label} -> 422 {rule}", st == 422 and rule in rules(resp), (st, resp))
    # cashier screens: own outlet's records only, no other money documents, no journal of other documents
    st, resp = dika.call("GET", "/api/v1/r/pos_sale?limit=200")
    outlets = {r["outlet"] for r in (resp or {}).get("data", [])}
    check("Dika lists only Toko Dago receipts", st == 200 and outlets == {DGO}, (st, outlets, (resp or {}).get("data", [])[:2], resp if st != 200 else ""))
    st, resp = sari.call("GET", "/api/v1/r/stock_balance?limit=200")
    check("Sari reads the stock of Kedai Riau only", st == 200 and {r["outlet"] for r in resp.get("data", [])} == {RIU}, (st, resp))
    check("a cashier reads stock quantities without value or average cost (card t_a8bbc2bf)",
          st == 200 and resp.get("data") and not any(k in r for r in resp["data"] for k in ("value", "avg_cost")), [sorted(r) for r in resp.get("data", [])[:1]])
    for model in ("stock_move", "financial_report", "stock_count"):
        st, resp = dika.call("GET", f"/api/v1/r/{model}?limit=1")
        check(f"a cashier cannot list {model} -> 403", denied(st, resp), (st, resp))
    st, resp = dika.call("GET", "/api/v1/dashboards/kasir_ringkas")
    check("a cashier does not open the owner's dashboard", st in (403, 404), (st, resp))
    st, resp = dika.call("GET", "/api/v1/r/gl_entry?limit=200")
    check("a cashier reads only the journal lines of its own outlet's receipts (not a close's cash difference)",
          st == 200 and {r["voucher_type"] for r in resp.get("data", [])} == {"pos_sale"} and {r.get("outlet") for r in resp.get("data", [])} <= {DGO}, (st, resp))
    # the amounts of those lines (the receipt's COGS and revenue split) are not the cashier's to see (card t_8074a56a)
    leaked = sorted({k for r in resp.get("data", []) for k in ("amount", "debit", "credit", "bill_left") if k in r}) if st == 200 else []
    check("a cashier's journal lines carry no amounts", st == 200 and resp.get("data") and not leaked, leaked)
    st, resp = dika.call("GET", "/api/v1/aggregate/gl_entry?fn=sum:amount")
    check("a cashier cannot sum journal amounts -> 403", st == 403, (st, resp))
    st, resp = dika.patch("item", AIR, {"rate": 1})
    check("a cashier cannot change a price on the item -> 403", denied(st, resp), (st, resp))
    # Jalur A and Jalur B: one sales source per outlet, and never both on one outlet and day
    today = kernel_today().isoformat()
    st, resp = hq.create("outlet_sales", {"outlet": DGO, "date": today, "lines": [{"item": AIR, "qty": 1}]})
    check("a daily form for a cashier outlet -> 422 source_matches_outlet", st == 422 and "source_matches_outlet" in rules(resp), (st, resp))
    hq.patch("outlet", DGO, {"sales_source": "form"})
    st, tk = hq.create("outlet_takings", {"outlet": DGO, "date": today, "lines": [{"method": "cash", "expected": 1_000, "received": 1_000}]})
    st, resp = hq.verb("outlet_takings", rec(tk)["name"], "submit") if st == 201 else (st, tk)
    check("a setoran for a day the outlet rang up in the cashier (even after switching its source) -> 422 cashier_takings",
          st == 422 and "cashier_takings" in rules(resp), (st, resp))
    st, f = hq.create("outlet_sales", {"outlet": DGO, "date": today, "lines": [{"item": AIR, "qty": 1, "gross": 4_000}]})
    if check("head office switches Toko Dago to the daily form and drafts one for today", st == 201, (st, f)):
        st, resp = hq.verb("outlet_sales", rec(f)["name"], "submit")
        check("a daily form for a day the outlet already rang up in the cashier -> 422 cashier_same_day", st == 422 and "cashier_same_day" in rules(resp), (st, resp))
        hq.call("DELETE", f"/api/v1/r/outlet_sales/{Api.q(rec(f)['name'])}")
    hq.patch("outlet", DGO, {"sales_source": "kasir"})
    # module pos installed: a new outlet sells through the cashier unless told otherwise (a build that adds kasir next
    # to an outlet_sales app gets outlets the cashier can ring up in), an outlet on Moka keeps no source
    st, o = hq.create("outlet", {"outlet_name": "Kios Contoh Sore", "code": "SRE"})
    if check("a new outlet without a sales source (Kios Sore)", st == 201, (st, o)):
        eq("its sales source defaults to the cashier", rec(o).get("sales_source"), "kasir")
        hq.patch("outlet", rec(o)["name"], {"active": False})
    st, o = hq.create("outlet", {"outlet_name": "Kios Contoh Moka", "code": "MKA", "moka_name": "Kios Contoh Moka"})
    if check("a new outlet on Moka (Kios Moka)", st == 201, (st, o)):
        eq("an outlet on Moka gets no default sales source", rec(o).get("sales_source") or "", "")
        hq.patch("outlet", rec(o)["name"], {"active": False})
    # a cashier outlet that has not rung up yet today: a setoran first, then the receipts, would book the cash twice
    st, o = hq.create("outlet", {"outlet_name": "Kios Contoh Pagi", "code": "PGI", "sales_source": "kasir"})
    if check("a new cashier outlet (Kios Pagi)", st == 201, (st, o)):
        st, tk = hq.create("outlet_takings", {"outlet": rec(o)["name"], "date": today, "lines": [{"method": "cash", "expected": 5_000, "received": 5_000}]})
        st, resp = hq.verb("outlet_takings", rec(tk)["name"], "submit") if st == 201 else (st, tk)
        check("a setoran for a cashier outlet with no daily sales that day -> 422 cashier_takings (even before its first receipt)",
              st == 422 and "cashier_takings" in rules(resp), (st, resp))
        # the other order: a setoran booked while the outlet was on the daily form, then the cashier the same day
        pgi = rec(o)["name"]
        hq.patch("outlet", pgi, {"sales_source": "form"})
        st, tk = hq.create("outlet_takings", {"outlet": pgi, "date": today, "lines": [{"method": "cash", "expected": 5_000, "received": 5_000}]})
        st, resp = hq.verb("outlet_takings", rec(tk)["name"], "submit") if st == 201 else (st, tk)
        check("Kios Pagi on the daily form takes a setoran", st == 200, (st, resp))
        hq.patch("outlet", pgi, {"sales_source": "kasir"})
        st, sh = hq.create("pos_shift", {"outlet": pgi, "opening_cash": 0})
        if check("head office opens a shift at Kios Pagi", st == 201, (st, sh)):
            st, resp = sale(hq, rec(sh)["name"], [{"item": AIR, "qty": 1}], "")
            check("a receipt on a day that already has a setoran -> 422 daily_sales_same_day", st == 422 and "daily_sales_same_day" in rules(resp), (st, resp))
            CTX["shift_pgi"] = rec(sh)["name"]
    st, sh = hq.create("pos_shift", {"outlet": CMH, "opening_cash": 0})
    if check("head office opens a shift at Cimahi (still on the daily form)", st == 201, (st, sh)):
        st, resp = sale(hq, rec(sh)["name"], [{"item": AIR, "qty": 1}], "", submit=False)
        check("a sale at an outlet on the daily form -> 422 outlet_uses_cashier", st == 422 and "outlet_uses_cashier" in rules(resp), (st, resp))
        CTX["shift_cmh"] = rec(sh)["name"]


def scenario_pos_daily_form_next_door(api):
    """Cimahi stays on Jalur A: its daily form is outlet_sales, untouched by the cashier."""
    hq = CTX.get("hq")
    if not hq:
        return
    st, f = hq.create("outlet_sales", {"outlet": CMH, "date": kernel_today().isoformat(), "lines": [{"item": GULA, "qty": 2, "gross": 36_000}]})
    if check("Cimahi's daily form -> 201", st == 201, (st, f)):
        st, r = hq.verb("outlet_sales", rec(f)["name"], "submit")
        check("Cimahi's daily form submitted", st == 200, (st, r))
        CTX["form_cmh"] = rec(r)
    # Cimahi switched to the cashier the same day: its receipts for today are refused (the form already counted it)
    sh = CTX.get("shift_cmh")
    if sh and CTX.get("form_cmh"):
        hq.patch("outlet", CMH, {"sales_source": "kasir"})
        st, resp = sale(hq, sh, [{"item": GULA, "qty": 1}], "")
        check("a receipt on a day the outlet already has a daily form -> 422 daily_sales_same_day", st == 422 and "daily_sales_same_day" in rules(resp), (st, resp))
        if isinstance(resp, dict) and resp.get("errors") is None and st != 200:
            pass
        hq.patch("outlet", CMH, {"sales_source": "form"})


def scenario_pos_void_and_return(api):
    """Same day, shift open: a QRIS receipt voided brings its goods back and leaves the shift's QRIS; a partial return
    is a void plus an amended receipt without the returned item."""
    dika, shift = CTX.get("dika"), CTX.get("shift_dgo")
    q, s1 = CTX.get("sale_qris"), CTX.get("sale1")
    if not (dika and shift and q and s1):
        return
    bayu = CTX.get("bayu")
    if bayu:
        st, resp = void(bayu, q["name"])
        check("Bayu (same outlet, other drawer) cannot void Dika's receipt -> 422 void_not_own", st == 422 and "void_not_own" in rules(resp), (st, resp))
    before = shift_of(api, shift)
    air_before = bal(api, DGO, AIR)
    st, resp = void(dika, q["name"])
    check("Dika voids the QRIS receipt -> 200", st == 200, (st, resp))
    eq("its three bottles are back", bal(api, DGO, AIR), air_before + 3)
    after = shift_of(api, shift)
    eq("the shift: one receipt less, QRIS down, one void counted",
       (after["sales_count"], after["qris_total"], after["void_count"], after["void_total"]),
       (before["sales_count"] - 1, before["qris_total"] - 12_000, 1, 12_000))
    eq("the void's journal is reversed line by line", gl(api, "pos_sale", q["name"], "reverse"), {k: -v for k, v in gl(api, "pos_sale", q["name"]).items()})
    # the buyer of receipt 1 brings the sugar back: void, then amend without it
    st, resp = void(dika, s1["name"])
    if not check("Dika voids receipt 1 for a return -> 200", st == 200, (st, resp)):
        return
    st, am = dika.verb("pos_sale", s1["name"], "amend")
    am = rec(am)
    if not check("Dika amends it -> a new draft", st in (200, 201) and am.get("docstatus") == 0, (st, am)):
        return
    keep = [{"item": l["item"], "qty": l["qty"], "packing": l.get("packing") or "", "discount_pct": l["discount_pct"]} for l in s1["items"] if l["item"] != GULA]
    st, resp = dika.patch("pos_sale", am["name"], {"items": keep, "payments": []})
    check("the amended draft keeps everything but the sugar", st == 200, (st, resp))
    gula = bal(api, DGO, GULA)
    st, r = dika.verb("pos_sale", am["name"], "submit")
    r = rec(r)
    if check("the amended receipt is paid -> 200, numbered -1", st == 200 and r.get("name") == s1["name"] + "-1", (st, r)):
        CTX["sale1b"] = r
        eq("the sugar stays in stock; the rest left again", bal(api, DGO, GULA), gula)
        eq("the amended total is the old one minus the sugar line", r["grand_total"], s1["grand_total"] - 16_200)
    s = shift_of(api, shift)
    sales = api.find("pos_sale", f"shift == '{shift}' && docstatus == 1")
    eq("shift totals = the live receipts of the shift", (s["sales_count"], s["net_total"], s["cash_total"], s["qris_total"]),
       (len(sales), sum(x["grand_total"] for x in sales), sum(x["cash_amount"] for x in sales), sum(x["qris_amount"] for x in sales)))


def scenario_pos_race(api):
    """Two receipts paid at the same moment on one shift are both counted (the flows add one after the other)."""
    sari, shift = CTX.get("sari"), CTX.get("shift_riu")
    if not (sari and shift):
        return
    drafts = []
    for _ in range(4):
        st, d = sale(sari, shift, [{"item": KHT, "qty": 1}], "", submit=False)
        if st == 201:
            drafts.append(d["name"])
    if not check("four drafts for the race", len(drafts) == 4, drafts):
        return
    res, gate = [None] * 4, threading.Barrier(4)

    def go(i):
        gate.wait()
        res[i] = sari.verb("pos_sale", drafts[i], "submit")

    ts = [threading.Thread(target=go, args=(i,)) for i in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    check("four receipts paid at the same moment all pass", all(r and r[0] == 200 for r in res), [r and r[0] for r in res])
    names = sorted(rec(r[1]).get("name", "") for r in res if r and r[0] == 200)
    nums = [int(n.rsplit("-", 1)[1]) for n in names]
    check("they get four different consecutive numbers", len(nums) == 4 and nums == list(range(nums[0], nums[0] + 4)), names)
    s = shift_of(api, shift)
    sales = api.find("pos_sale", f"shift == '{shift}' && docstatus == 1")
    eq("the shift counts every one of them", (s["sales_count"], s["net_total"]), (len(sales), sum(x["grand_total"] for x in sales)))


def close(cl, shift, counted, note=""):
    st, c = cl.create("pos_shift_close", {"shift": shift, "counted_cash": counted, "closing_note": note})
    if st != 201:
        return st, c
    return cl.verb("pos_shift_close", rec(c)["name"], "submit")


def scenario_pos_close(api):
    """Closing (Tutup sesi), blind: the cashier counts without seeing what should be there; the difference is
    journalled as selisih kas and shown to head office. The shift closes and takes no sale and no void after; a close
    reads the shift again at submit; head office reopens by cancelling a close."""
    dika, hq, shift = CTX.get("dika"), CTX.get("hq"), CTX.get("shift_dgo")
    if not (dika and hq and shift):
        return
    mine = dika.get("pos_shift", shift) or {}
    eq("blind count: the cashier sees no money total of the shift",
       sorted(k for k in ("expected_cash", "cash_total", "cash_difference", "net_total", "gross_total", "qris_total", "void_total", "cogs_total") if k in mine), [])
    # the float is head office's to set per outlet; setting it does not stop a shift that is open
    hq.patch("outlet", DGO, {"cash_float": 150_000})
    st, r = sale(dika, shift, [{"item": AIR, "qty": 1}], "")
    check("a float set on the outlet while the shift is open: the shift sells on", st == 200, (st, r))
    st, resp = bayu.create("pos_shift", {"outlet": DGO, "opening_cash": 900_000}) if (bayu := CTX.get("bayu")) else (0, {})
    check("a new shift with a float other than the outlet's -> 422 float_of_outlet", st == 422 and "float_of_outlet" in rules(resp), (st, resp))
    hq.patch("outlet", DGO, {"cash_float": 200_000})
    st, late = sale(dika, shift, [{"item": AIR, "qty": 1}], "", submit=False)   # a draft left open on the shift
    s = shift_of(api, shift)
    st, c = close(dika, shift, s["expected_cash"] - 2_000, "Hitung akhir hari")
    c = rec(c)
    if not check("Dika closes the shift -> 200", st == 200 and c.get("docstatus") == 1, (st, c)):
        return
    eq("the close is numbered per outlet", c["name"], f"TUTUP-DGO-{yymm()}-0001")
    eq("the close's answer to the cashier has no expected cash or difference", sorted(k for k in ("expected_cash", "cash_difference") if k in c), [])
    closed = api.get("pos_shift_close", c["name"])
    eq("head office sees the shift's figures and a difference of -2.000", (closed["net_total"], closed["expected_cash"], closed["cash_difference"]),
       (s["net_total"], s["expected_cash"], -2_000))
    s = shift_of(api, shift)
    eq("the shift is closed with the counted cash", (s["state"], s["closed_by"], s["cash_difference"]), ("closed", c["name"], -2_000))
    eq("journal of the close: cash counted less float to Kas, QRIS to Bank, Kas outlet cleared, Selisih kas 2.000",
       gl(api, "pos_shift_close", c["name"]),
       {"11100": closed["counted_cash"] - closed["opening_cash"], "11200": closed["qris_total"], "11150": -(closed["cash_total"] + closed["qris_total"]), "61300": 2_000})
    left = sum(r["amount"] for r in api.find("gl_entry", f"account == '11150' && outlet == '{DGO}'"))
    eq("Kas outlet belum disetor of Toko Dago is 0 once its only shift closed", left, 0)
    if late.get("name"):
        st, resp = dika.verb("pos_sale", late["name"], "submit")
        check("a draft paid after its shift closed -> 422 shift_open", st == 422 and "shift_open" in rules(resp), (st, resp))
        dika.call("DELETE", f"/api/v1/r/pos_sale/{Api.q(late['name'])}")
    sp = CTX.get("sale_split")
    if sp:
        st, resp = void(dika, sp["name"])
        check("a receipt of a closed shift cannot be voided -> 422 void_shift_closed", st == 422 and "void_shift_closed" in rules(resp), (st, resp))
    st, resp = close(dika, shift, 0)
    check("a closed shift cannot be closed again -> 422 shift_open", st == 422 and "shift_open" in rules(resp), (st, resp))
    st, resp = dika.verb("pos_shift_close", c["name"], "cancel")
    check("a cashier cannot reopen a shift (cancel its close) -> 403", denied(st, resp), (st, resp))
    st, resp = hq.verb("pos_shift_close", c["name"], "cancel")
    if not check("head office cancels the close (a miscount) -> 200", st == 200, (st, resp)):
        return
    s = shift_of(api, shift)
    eq("the shift is open again, counted figures cleared", (s["state"], s["closed_by"], s["cash_difference"]), ("open", "", 0))
    eq("the close's journal is reversed", gl(api, "pos_shift_close", c["name"], "reverse"), {k: -v for k, v in gl(api, "pos_shift_close", c["name"]).items()})
    # Dika saves a new close with the right count, then sells once more before submitting: the close reads the shift
    # again at submit, so the 4.000 of that sale is short in the drawer count
    st, c2 = dika.create("pos_shift_close", {"shift": shift, "counted_cash": s["expected_cash"]})
    st2, r = sale(dika, shift, [{"item": AIR, "qty": 1}], "")
    if check("a close drafted, then one more sale", st == 201 and st2 == 200, (st, c2, st2, r)):
        st, resp = dika.verb("pos_shift_close", rec(c2)["name"], "submit")
        if check("the close submits -> 200", st == 200, (st, resp)):
            again = api.get("pos_shift_close", rec(resp)["name"])
            eq("it counted the last sale: numbered 0002, expected up by 4.000, difference -4.000",
               (again["name"], again["expected_cash"], again["cash_difference"]), (f"TUTUP-DGO-{yymm()}-0002", s["expected_cash"] + 4_000, -4_000))
    # the next shift of the same cashier
    s2 = open_shift(dika, DGO, 200_000, "Dika's next shift")
    if s2:
        eq("the next shift is 0002 of the outlet", s2["name"], f"SESI-DGO-{yymm()}-0002")
        st, r = sale(dika, s2["name"], [{"item": AIR, "qty": 1}], "")
        check("the next shift sells on: receipt number continues for the outlet", st == 200 and r.get("name", "").startswith(f"STRK-DGO-{yymm()}-"), (st, r))


def scenario_pos_close_race(api):
    """Contract 0025: a close submitted at the same moment as sales on the shift. Each sale is either counted before
    the close (and in its figures) or refused after it; the close's expected cash is the shift's."""
    sari, shift = CTX.get("sari"), CTX.get("shift_riu")
    if not (sari and shift):
        return
    drafts = []
    for _ in range(3):
        st, d = sale(sari, shift, [{"item": ROTI, "qty": 1}], "", submit=False)
        if st == 201:
            drafts.append(d["name"])
    st, c = sari.create("pos_shift_close", {"shift": shift, "counted_cash": 0, "closing_note": "Uji tutup bersamaan"})
    if not check("three sale drafts and a close draft for the race", len(drafts) == 3 and st == 201, (drafts, st, c)):
        return
    jobs = [("pos_sale", n) for n in drafts] + [("pos_shift_close", rec(c)["name"])]
    res, gate = [None] * 4, threading.Barrier(4)

    def go(i):
        gate.wait()
        res[i] = sari.verb(jobs[i][0], jobs[i][1], "submit")

    ts = [threading.Thread(target=go, args=(i,)) for i in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    codes = [r and r[0] for r in res]
    check("every submit of the race answers 200 or 422", all(x in (200, 422) for x in codes), res)
    s = shift_of(api, shift)
    sales = api.find("pos_sale", f"shift == '{shift}' && docstatus == 1")
    eq("after the race the shift's totals are its live receipts", (s["sales_count"], s["net_total"], s["cash_total"]),
       (len(sales), sum(x["grand_total"] for x in sales), sum(x["cash_amount"] for x in sales)))
    if codes[3] == 200:
        cl = api.get("pos_shift_close", rec(res[3][1])["name"])
        eq("the close took the shift's figures at the moment it closed", (s["state"], cl["expected_cash"], cl["net_total"]),
           ("closed", s["opening_cash"] + s["cash_total"], s["net_total"]))
        late = [r for r in res[:3] if r and r[0] == 422]
        check("a sale that lost the race to the close was refused as closed", all({"shift_open", "shift_closed"} & set(rules(r[1])) for r in late), late)
    else:
        check("the close lost only to a sale (close_stale), never silently", "close_stale" in rules(res[3][1]), res[3])


def scenario_pos_print(api):
    """The receipt prints from the browser on 80 mm paper."""
    r = CTX.get("sale_riu")
    if not r:
        return
    st, raw, ctype = api.print_html("pos_sale", r["name"], "pos_receipt")
    if not check("struk: print answers 200 text/html", st == 200 and ctype.startswith("text/html"), (st, ctype, raw[:200])):
        return
    text = page_text(raw)
    for needle in (r["name"], "CV Contoh Warung Rasa", "Kedai Contoh Riau", "Meja 4", "Kopi susu aren", "Tunai", "Kembalian", "LUNAS", "Termasuk PPN"):
        check(f"struk shows {needle!r}", needle in text, text[:600])
    q = CTX.get("sale_qris")
    if q:
        st, raw, _ = api.print_html("pos_sale", q["name"], "pos_receipt")
        check("a voided receipt prints BATAL", "BATAL" in page_text(raw), page_text(raw)[:400])


def scenario_pos_dashboard(api):
    """kasir_ringkas against the receipts; per outlet and day, the receipts, the shifts and the journal agree."""
    ws = dashboard(api, "kasir_ringkas")
    if not ws:
        return
    sales = api.list("pos_sale", filter="docstatus == 1", limit=500)
    voids = api.list("pos_sale", filter="docstatus == 2", limit=500)
    eq("dashboard: Penjualan kasir = paid receipts", num(ws["net_total"]), sum(s["grand_total"] for s in sales))
    eq("dashboard: Struk and Struk dibatalkan", (num(ws["receipts"]), num(ws["voids"])), (len(sales), len(voids)))
    per = {}
    for s in sales:
        per[s["outlet"]] = per.get(s["outlet"], 0) + s["grand_total"]
    eq("dashboard: per outlet = receipts per outlet", chart_map(ws["net_by_outlet"]), per)
    shifts = api.list("pos_shift", limit=500)
    by_shift = {}
    for sh in shifts:
        by_shift[sh["outlet"]] = by_shift.get(sh["outlet"], 0) + sh["net_total"]
    eq("daily recap per outlet: the shifts' net = the receipts", {k: v for k, v in by_shift.items() if v}, per)
    led = {}
    for r in api.find("gl_entry", "voucher_type == 'pos_sale' && account == '11150'"):
        led[r["outlet"]] = led.get(r["outlet"], 0) + r["amount"]
    eq("daily recap per outlet: Kas outlet belum disetor from receipts (posts minus voids) = the receipts", {k: v for k, v in led.items() if v}, per)
    # the closed shifts' Selisih kas is their close's count less the cash of the late device receipts it held
    # (t_d7335f28), which is what 6-1300 books
    closed = [sh for sh in shifts if sh["state"] == "closed"]
    eq("dashboard: Selisih kas = closed shifts", num(ws["cash_difference"]), round(sum(sh["cash_difference"] for sh in closed)))
    closes = {c["name"]: c for c in api.list("pos_shift_close", filter="docstatus == 1", limit=500)}
    eq("closed shifts: Selisih kas = their close's less the late cash it counted",
       {sh["name"]: sh["cash_difference"] for sh in closed},
       {sh["name"]: (closes.get(sh.get("closed_by")) or {}).get("cash_difference", 0) - (sh.get("late_cash_total") or 0) for sh in closed})
    eq("dashboard: Sesi kasir terbuka", num(ws["open_shifts"]), sum(1 for sh in shifts if sh["state"] == "open"))
    # the Jalur A dashboard next door stays on outlet_sales: Cimahi's form only
    wp = dashboard(api, "penjualan_ringkas")
    f = CTX.get("form_cmh")
    if wp and f:
        eq("penjualan_ringkas counts the daily forms (Cimahi), not the cashier", chart_map(wp["net_by_outlet"]), {CMH: f["net_total"]})
        eq("penjualan_ringkas shows the cashier's sales in their own widget", num(wp["pos_net_total"]), sum(s["grand_total"] for s in sales))


def scenario_pos_head_office(api):
    """Head office: /meta matches the matrix on the cashier models; it reads every outlet and voids on any shift."""
    hq = CTX.get("hq")
    if not hq:
        return
    st, mm = hq.call("GET", "/api/v1/meta")
    wrong = []
    for n, row in MATRIX.items():
        can = ((mm or {}).get("models", {}).get(n) or {}).get("can", {})
        got = {x for x in ("read", "create", "write", "delete", "submit", "cancel", "amend", "export", "import", "print") if can.get(x)}
        if got != row.get("head_office", set()):
            wrong.append(f"{n}: got {sorted(got)} want {sorted(row.get('head_office', set()))}")
    check("Kantor pusat: /meta can matches the matrix on the cashier models", not wrong, wrong)
    st, resp = hq.call("GET", "/api/v1/r/pos_sale?limit=200")
    check("Kantor pusat lists receipts of both outlets", st == 200 and {r["outlet"] for r in resp.get("data", [])} >= {DGO, RIU}, (st, resp))
    st, resp = hq.call("GET", "/api/v1/dashboards/kasir_ringkas")
    check("Kantor pusat opens kasir_ringkas -> 200", st == 200, (st, resp))
    pgi = CTX.get("shift_pgi")
    if pgi:
        st, resp = close(hq, pgi, 0)
        check("head office closes the empty Kios Pagi shift", st == 200, (st, resp))
    cmh = CTX.get("shift_cmh")
    if cmh:
        st, resp = close(hq, cmh, 0)
        check("head office closes the empty Cimahi shift", st == 200, (st, resp))


def scenario_pos_catalogue_hides_inactive(api):
    """An item switched off (active false: it cannot be deleted once sold) leaves the cashier's catalogue; the screen's
    own catalogue filter, read from /meta as the cashier's web app does, decides (rangka-os card t_542e70e1)."""
    dika = CTX.get("dika")
    if not dika:
        return
    st, it = api.create("item", {"item_name": "Teh kotak lama contoh", "kind": "good", "stock_uom": "UOM-001", "sku": "TEH-LAMA", "rate": 5000, "active": False})
    if not check("an item switched off -> 201", st == 201 and it, (st, it)):
        return
    st, mm = dika.call("GET", "/api/v1/meta")
    flt = (((((mm or {}).get("screens") or {}).get("kasir") or {}).get("counter") or {}).get("catalogue") or {}).get("filter")
    if not check("Dika's /meta carries the kasir catalogue filter", st == 200 and flt, (st, flt)):
        return
    names = [r["name"] for r in dika.find("item", flt)]
    check("the cashier's catalogue leaves out the item switched off, keeps the others",
          it["name"] not in names and AIR in names and MI in names, (flt, it["name"], names))


def scenario_pos_tables(api):
    """Kedai Riau, tables (rangka-apps#122): an open bill per table, a busy table refused, move, merge, split, stock moving
    once at payment, and two devices editing one bill getting a conflict, not a lost update."""
    sari, shift, hq = CTX.get("sari"), CTX.get("shift_riu"), CTX.get("hq")
    if not (sari and shift and hq):
        return
    T = {n: f"MJA-RIU-{i:03d}" for i, n in enumerate(["A1", "A2", "A3", "A4", "A5", "A6", "B1", "B2", "B3", "B4"], 1)}
    eq("Kedai Riau has ten tables in two areas", (len(api.find("dining_table", f"outlet == '{RIU}'")), len(api.find("dining_area", f"outlet == '{RIU}'"))), (10, 2))
    roti0 = bal(api, RIU, ROTI)

    def L(key, item, qty, **x):
        return dict({"item": item, "qty": qty, "line_key": key}, **x)

    st, b3 = sale(sari, shift, [L("a1", KSA, 1), L("a2", ROTI, 1)], "", submit=False, table=T["A3"], guests=2)
    if not check("open bill on A3 (2 lines, 2 guests) -> 201, dine in, a draft", st == 201 and b3.get("order_type") == "dine_in" and b3.get("docstatus") == 0, (st, b3)):
        return
    eq("the draft moves no stock", bal(api, RIU, ROTI), roti0)
    st, r = sale(sari, shift, [L("x1", KHT, 1)], "", submit=False, table=T["A3"], guests=1)
    check("a second bill on A3 is refused: table_busy", st != 201 and "table_busy" in str(r), (st, r))
    st, r = sale(sari, shift, [L("x1", KHT, 1)], "", submit=False, table=T["A4"], guests=0)
    check("a bill on a table needs guests >= 1", st != 201 and "table_guests" in str(r), (st, r))
    st, r = sale(sari, shift, [L("x1", KHT, 1)], "", submit=False, table=T["A5"], guests=1, outlet=DGO)
    check("a table of another outlet is refused", st != 201, (st, r))
    # move A3 -> A5 as a conditional PATCH; a busy target is refused
    st, r = sale(sari, shift, [L("y1", KHT, 1)], "", submit=False, table=T["A6"], guests=1)
    st2, r2 = sari.patch("pos_sale", b3["name"], {"table": T["A6"], "_if": {"table": T["A3"]}})
    check("move onto the busy A6 is refused", st2 != 200 and "table_busy" in str(r2), (st2, r2))
    st, r = sari.patch("pos_sale", b3["name"], {"table": T["A5"], "_if": {"table": T["A3"]}})
    check("move A3 -> A5 -> 200 and A3 is free again", st == 200 and rec(r).get("table") == T["A5"] and not api.find("pos_sale", f"table == '{T['A3']}' && docstatus == 0"), (st, r))
    st, r = sari.patch("pos_sale", b3["name"], {"table": T["A4"], "_if": {"table": T["A3"]}})
    check("a stale move (the bill is not on A3 any more) is refused", st in (409, 412), (st, r))
    b6 = rec(api.find("pos_sale", f"table == '{T['A6']}' && docstatus == 0")[0]) if api.find("pos_sale", f"table == '{T['A6']}' && docstatus == 0") else None
    if not b6:
        return
    total = lambda n: api.get("pos_sale", n).get("grand_total")
    # a bill discount on the source and "Minta tagihan" on the target before the merge
    st, r = sari.patch("pos_sale", b3["name"], {"discount_amount": 2_000})
    st2, r2 = sari.patch("pos_sale", b6["name"], {"bill_asked": True})
    check("A5 gets a Rp 2.000 bill discount and A6 asks for its bill -> 200", st == 200 and st2 == 200, (st, r, st2, r2))
    t5, t6 = total(b3["name"]), total(b6["name"])
    # merge A5 into A6: every line, one total, the discount carried over
    st, r = sari.patch("pos_sale", b3["name"], {"merge_into": b6["name"]})
    m6 = sari.get("pos_sale", b6["name"])
    src = sari.get("pos_sale", b3["name"])
    check("merge A5 into A6 -> 200: A6 has all three lines and one total, A5 is merged and frees its table",
          st == 200 and len(m6.get("items") or []) == 3 and m6.get("grand_total") == t5 + t6 and src.get("merged") and src.get("table") in ("", None)
          and m6.get("guests") == 3, (st, r, m6, src))
    eq("the merged total is the sum of both totals: A5's bill discount is carried over", (m6.get("discount_amount"), m6.get("grand_total")), (2_000, t5 + t6))
    check("the merge clears A6's Minta tagihan (the bill changed)", not m6.get("bill_asked"), m6)
    check("the merged bill cannot be paid", sari.verb("pos_sale", b3["name"], "submit")[0] != 200, None)
    st, r = sari.patch("pos_sale", b3["name"], {"table": T["A6"]})
    check("the merged bill cannot be put back on a busy table", st != 200 and ("merged_no_table" in str(r) or "table_busy" in str(r)), (st, r))
    st, r = sari.patch("pos_sale", b3["name"], {"table": T["A1"]})
    check("nor on a free one (merged_no_table)", st != 200 and "merged_no_table" in str(r), (st, r))
    st, r = sari.patch("pos_sale", b6["name"], {"merge_into": b6["name"]})
    check("a bill cannot be merged into itself", st != 200 and "merge_invalid" in str(r), (st, r))
    # split A6: the roti line goes to a new bill on the same table
    keys = [l.get("line_key") for l in m6["items"]]
    roti_key = [l["line_key"] for l in m6["items"] if l["item"] == ROTI][0]
    st, r = sari.patch("pos_sale", b6["name"], {"split_lines": [roti_key]})
    kids = api.find("pos_sale", f"split_of == '{b6['name']}'")
    old = sari.get("pos_sale", b6["name"])
    check("split A6 by line -> 200: a new bill on A6 with split_of, the old bill keeps the rest",
          st == 200 and len(kids) == 1 and kids[0]["table"] == T["A6"] and len(old.get("items") or []) == 2 and not old.get("split_lines"), (st, r, kids, old))
    if not kids:
        return
    eq("the two bills add up to the original total", old["grand_total"] + kids[0]["grand_total"], t5 + t6)
    st, r = sari.patch("pos_sale", b6["name"], {"split_lines": [l["line_key"] for l in old["items"]]})
    check("a split that would leave no line is refused", st != 200 and "split_invalid" in str(r), (st, r))
    st, r = sale(sari, shift, [L("z1", KHT, 1)], "", submit=False, table=T["A6"], guests=1)
    check("a hand-made third bill on A6 is still refused", st != 201 and "table_busy" in str(r), (st, r))
    # the split child is guarded like any bill once it changes table; it still edits fine on its own table
    st, a1 = sale(sari, shift, [L("w1", KHT, 1)], "", submit=False, table=T["A1"], guests=1)
    check("an open bill on A1 -> 201", st == 201, (st, a1))
    st, r = sari.patch("pos_sale", kids[0]["name"], {"table": T["A1"]})
    check("the split child moved onto the busy A1 is refused: table_busy", st != 200 and "table_busy" in str(r), (st, r))
    st, r = sari.patch("pos_sale", kids[0]["name"], {"guests": 2})
    check("the split child still saves on its own table (A6 shared with its parent)", st == 200, (st, r))
    st, r = sari.patch("pos_sale", b6["name"], {"table": T["A2"]})
    check("the parent moves to the free A2 -> 200", st == 200, (st, r))
    st, r = sale(sari, shift, [L("z2", KHT, 1)], "", submit=False, table=T["A6"], guests=1)
    check("a new bill on A6, whose only bill is the split child, is refused: table_busy", st != 201 and "table_busy" in str(r), (st, r))
    if st == 201:
        drop(sari, rec(r)["name"])
    st, r = drop(sari, rec(a1)["name"]) if a1 else (0, None)
    check("the A1 bill is deleted", st in (200, 204), (st, r))
    # two devices on one draft: the second PATCH built on the old value gets a conflict
    seen = sari.get("pos_sale", b6["name"])["guests"]
    rev0 = sari.get("pos_sale", b6["name"]).get("rev") or 0
    st, _ = hq.patch("pos_sale", b6["name"], {"guests": seen + 1, "rev": rev0 + 1, "_if": {"rev": rev0}})
    st2, r2 = sari.patch("pos_sale", b6["name"], {"guests": seen + 5, "rev": rev0 + 1, "_if": {"rev": rev0}})
    check("two devices on one bill: the later PATCH gets a conflict, the first change stays",
          st == 200 and st2 in (409, 412) and sari.get("pos_sale", b6["name"])["guests"] == seen + 1, (st, st2, r2))
    # pay both bills: stock moves once per line, at payment only
    st1, p1 = sari.verb("pos_sale", b6["name"], "submit", {"payments": [{"method": "cash", "amount": 100_000}]})
    st2, p2 = sari.verb("pos_sale", kids[0]["name"], "submit", {"payments": [{"method": "cash", "amount": 100_000}]})
    check("both bills of A6 paid -> 200", st1 == 200 and st2 == 200, (st1, st2, p1, p2))
    eq("the roti left the stock once (merged and split lines counted once)", bal(api, RIU, ROTI), roti0 - 1)
    # a paid table bill voided and amended (a return): the copy is not an open bill and loses its table on its first write
    paid_kid = rec(p2).get("name") or kids[0]["name"]
    st, r = void(sari, paid_kid)
    st2, am = sari.verb("pos_sale", paid_kid, "amend")
    am = rec(am)
    check("the split bill of A6 voided and amended -> a draft", st == 200 and st2 in (200, 201) and am.get("docstatus") == 0, (st, r, st2, am))
    st, nb = sale(sari, shift, [L("v1", KHT, 1)], "", submit=False, table=T["A6"], guests=1)
    check("A6 takes a new open bill while the amended copy exists -> 201", st == 201, (st, nb))
    if am.get("name") and rec(nb).get("name"):
        akeys = [l.get("line_key") for l in am.get("items") or [] if l.get("line_key")]
        st, r = sari.patch("pos_sale", am["name"], {"split_lines": akeys[:1]})
        check("the amended copy cannot be split (split_invalid)", st != 200 and "split_invalid" in str(r), (st, r))
        st, r = sari.patch("pos_sale", am["name"], {"merge_into": rec(nb)["name"]})
        st2, r2 = sari.patch("pos_sale", rec(nb)["name"], {"merge_into": am["name"]})
        check("the amended copy is never merged, as source or as target (merge_invalid)",
              st != 200 and "merge_invalid" in str(r) and st2 != 200 and "merge_invalid" in str(r2), (st, r, st2, r2))
        # two lines without a key (a bill from the plain form) merge fine: empty keys stay empty
        st, kb = sari.create("pos_sale", {"shift": shift, "table": T["A1"], "guests": 1, "items": [{"item": KHT, "qty": 1}, {"item": ROTI, "qty": 1}]})
        st2, r2 = sari.patch("pos_sale", rec(kb).get("name") or "-", {"merge_into": rec(nb)["name"]})
        check("a bill with two keyless lines merges -> 200, the target has three lines",
              st == 201 and st2 == 200 and len(sari.get("pos_sale", rec(nb)["name"]).get("items") or []) == 3, (st, kb, st2, r2))
        if rec(kb).get("name"):
            drop(sari, rec(kb)["name"])
    if am.get("name"):
        st, r = sari.patch("pos_sale", am["name"], {"items": [{"item": l["item"], "qty": l["qty"], "line_key": l.get("line_key") or ""} for l in am.get("items") or []], "send_kitchen": True})
        check("Kirim ke dapur on the amended copy sends nothing (its tickets come at payment)", st == 200 and not api.find("kitchen_ticket", f"sale == '{am['name']}'"), (st, r))
        cp = sari.get("pos_sale", am["name"])
        check("the amended copy's first write clears its table: one open bill on A6", st == 200 and cp.get("table") in ("", None)
              and len(api.find("pos_sale", f"table == '{T['A6']}' && docstatus == 0")) == 1, (st, r, cp))
        drop(sari, am["name"])
    if rec(nb).get("name"):
        drop(sari, rec(nb)["name"])
    check("the tables are free after payment", not api.find("pos_sale", f"table != '' && docstatus == 0 && outlet == '{RIU}'"), None)
    CTX["tables_ok"] = True



def scenario_pos_charges(api):
    """Service charge (dine-in only), PBJT outside the price (no PPN), rounding on every method, journal lines and the
    split bill (rangka-apps#121). Head office opens the shifts at the two charge outlets."""
    hq = CTX.get("hq")
    if not hq:
        return
    BRG, STB = "OUT-05", "OUT-06"
    SET, ODD, UP = "BRG-0031", "BRG-0032", "BRG-0033"
    s5 = open_shift(hq, BRG, 0, "Rina at Restoran Braga")
    s6 = open_shift(hq, STB, 0, "Rina at Kafe Setiabudi")
    if not (s5 and s6):
        return
    CTX["shift_brg"] = s5["name"]
    nz = lambda d: {k: v for k, v in d.items() if v}
    st, r = sale(hq, s5["name"], [{"item": SET, "qty": 1}], "", order_type="dine_in", payments=[{"method": "cash", "amount": 120_000}])
    if check("dine-in Rp 100.000, service 5%, PBJT 10% -> paid", st == 200, (st, r)):
        eq("dine-in: service 5.000, PBJT 10.500 on net plus service, total 115.500, no rounding",
           (r["service_charge"], r["pbjt"], r["raw_total"], r["rounding"], r["grand_total"]), (5_000, 10_500, 115_500, 0, 115_500))
        eq("PPN is 0 when PBJT applies; the final PPh base leaves PBJT out", (r["ppn_in_sales"], r["pph_final"]), (0, rnd((115_500 - 10_500) * 5 / 1000)))
        eq("change from the rounded total", r["change_amount"], 4_500)
        eq("journal balances with service 4-1300 and PBJT 2-1330", nz(gl(api, "pos_sale", r["name"])),
           {"11150": 115_500, "41100": -100_000, "69100": r["pph_final"], "21310": -r["pph_final"], "41300": -5_000, "21330": -10_500})
        eq("the voucher sums to 0", sum(gl(api, "pos_sale", r["name"]).values()), 0)
        sh = shift_of(api, s5["name"])
        eq("the shift counts service, PBJT and rounding", (sh["service_total"], sh["pbjt_total"], sh["rounding_total"]), (5_000, 10_500, 0))
    # a client cannot send its own rates or rounding unit: the outlet's values stand (audit F1, F2)
    st, f = sale(hq, s5["name"], [{"item": SET, "qty": 1}], "", order_type="dine_in", pbjt_pct=0, service_pct=0, rounding_unit=1_000_000,
                 rounding_mode="down", payments=[{"method": "cash", "amount": 120_000}])
    check("rates sent by the client are refused or ignored", st in (422, 403) or (st == 200 and f.get("grand_total") == 115_500), (st, f))
    st, dr = sale(hq, s5["name"], [{"item": SET, "qty": 1}], "", submit=False, order_type="dine_in", payments=[{"method": "cash", "amount": 120_000}])
    if check("a draft at the outlet's rates -> 201", st == 201, (st, dr)):
        st, pr = hq.patch("pos_sale", dr["name"], {"pbjt_pct": 0, "service_pct": 0, "rounding_unit": 7, "rounding_mode": "down"})
        after = api.get("pos_sale", dr["name"]) or {}
        check("a PATCH of the rates or rounding unit on a draft leaves the outlet's values",
              st in (200, 403, 422) and (after.get("pbjt_pct"), after.get("service_pct"), after.get("rounding_unit"), after.get("pbjt"), after.get("grand_total"))
              == (10, 5, 100, 10_500, 115_500), (st, pr, after))
    # a draft moved from the cafe's shift to the restaurant's takes the restaurant's rates (re-audit N2)
    st, mv = sale(hq, s6["name"], [{"item": SET, "qty": 1}], "", submit=False, order_type="dine_in", payments=[{"method": "cash", "amount": 120_000}])
    if check("a dine-in draft at the cafe (no charges) -> 201", st == 201 and mv.get("pbjt") == 0, (st, mv)):
        st, pr = hq.patch("pos_sale", mv["name"], {"shift": s5["name"], "outlet": BRG})
        after = api.get("pos_sale", mv["name"]) or {}
        check("moved to the restaurant's shift: its service 5.000, PBJT 10.500, total 115.500",
              st == 200 and (after.get("outlet"), after.get("service_charge"), after.get("pbjt"), after.get("grand_total")) == (BRG, 5_000, 10_500, 115_500), (st, pr, after))
        hq.call("DELETE", f"/api/v1/r/pos_sale/{mv['name']}")
    st, t = sale(hq, s5["name"], [{"item": SET, "qty": 1}], "", order_type="takeaway", payments=[{"method": "qris", "amount": 110_000}])
    if check("takeaway at the same outlet -> paid", st == 200, (st, t)):
        eq("takeaway: no service charge, PBJT on the net, total 110.000", (t["service_charge"], t["pbjt"], t["grand_total"]), (0, 10_000, 110_000))
    st, d = sale(hq, s5["name"], [{"item": ODD, "qty": 1}], "", order_type="dine_in", payments=[{"method": "cash", "amount": 116_000}])
    if check("dine-in Rp 100.001 -> paid", st == 200, (st, d)):
        eq("rounded down to the nearest Rp 100 (115.501 -> 115.500)", (d["raw_total"], d["rounding"], d["grand_total"]), (115_501, -1, 115_500))
        eq("a negative rounding is a debit on 4-9400", nz(gl(api, "pos_sale", d["name"])).get("49400"), 1)
    st, u = sale(hq, s5["name"], [{"item": UP, "qty": 1}], "", order_type="dine_in", payments=[{"method": "qris", "amount": 115_600}])
    if check("dine-in Rp 100.060, paid by QRIS -> paid", st == 200, (st, u)):
        eq("rounded up on a QRIS sale too (115.569 -> 115.600)", (u["raw_total"], u["rounding"], u["grand_total"]), (115_569, 31, 115_600))
        eq("a positive rounding is a credit on 4-9400 and the voucher balances", (nz(gl(api, "pos_sale", u["name"])).get("49400"), sum(gl(api, "pos_sale", u["name"]).values())), (-31, 0))
    st, v = sale(hq, s5["name"], [{"item": SET, "qty": 1}], "", order_type="dine_in", payments=[{"method": "qris", "amount": 115_500}], submit=True)
    if st == 200:
        st, c = void(hq, v["name"])
        sh = shift_of(api, s5["name"])
        eq("a void takes the receipt's service, PBJT and rounding back out of the shift", (sh["service_total"], sh["pbjt_total"]), (20_003, 52_006))
    # a partial return at a charges outlet (void, then amend) keeps service and PBJT on the new receipt (re-audit N1)
    st, a0 = sale(hq, s5["name"], [{"item": SET, "qty": 1}, {"item": SET, "qty": 1}], "", order_type="dine_in", payments=[{"method": "cash", "amount": 231_000}])
    if check("dine-in 2 x Rp 100.000 -> paid", st == 200 and a0.get("grand_total") == 231_000, (st, a0)):
        st, c0 = void(hq, a0["name"])
        st, am = hq.verb("pos_sale", a0["name"], "amend")
        am = rec(am)
        if check("voided and amended -> a new draft", st in (200, 201) and am.get("docstatus") == 0, (st, am)):
            st, _ = hq.patch("pos_sale", am["name"], {"items": [{"item": SET, "qty": 1}], "payments": [{"method": "cash", "amount": 120_000}]})
            st, a1 = hq.verb("pos_sale", am["name"], "submit")
            a1 = rec(a1)
            if check("the amended receipt is paid -> 200", st == 200, (st, a1)):
                eq("the amended receipt keeps the outlet's service and PBJT, no PPN",
                   (a1.get("service_pct"), a1.get("pbjt_pct"), a1.get("service_charge"), a1.get("pbjt"), a1.get("grand_total"), a1.get("ppn_in_sales")),
                   (5, 10, 5_000, 10_500, 115_500, 0))
                eq("its journal has service 4-1300 and PBJT 2-1330", (nz(gl(api, "pos_sale", a1["name"])).get("41300"), nz(gl(api, "pos_sale", a1["name"])).get("21330")), (-5_000, -10_500))
    # split bill into 3 equal parts at the cafe (no rounding): Rp 100.001 = 33.335 + 33.333 + 33.333
    st, p = sale(hq, s6["name"], [{"item": ODD, "qty": 1}], "", parties=3, split_mode="equal", submit=False,
                 payments=[{"method": "cash", "amount": 40_000, "party": 1}, {"method": "qris", "amount": 33_333, "party": 2}, {"method": "cash", "amount": 33_333, "party": 3}])
    if check("split bill draft saved", st == 201, (st, p)):
        eq("equal split: part 1 carries the remainder", (p["party_first_share"], p["party_share"]), (33_335, 33_333))
        st, r2 = hq.verb("pos_sale", p["name"], "submit")
        check("split bill paid -> 200", st == 200, (st, r2))
        r2 = rec(r2)
        eq("the three parts add up to the total; cash change is the first part's", (r2.get("grand_total"), r2.get("change_amount")), (100_001, 6_665))
    st, bad = sale(hq, s6["name"], [{"item": ODD, "qty": 1}], "", parties=3, submit=False,
                   payments=[{"method": "cash", "amount": 20_000, "party": 1}, {"method": "cash", "amount": 80_001, "party": 2}])
    check("a part that pays less than its share is refused", st == 422 and "party_pays_share" in rules(bad), (st, bad))
    st, bad = sale(hq, s6["name"], [{"item": ODD, "qty": 1}], "", parties=2, submit=False, payments=[{"method": "cash", "amount": 100_001, "party": 3}])
    check("a payment for a part beyond the number of parties is refused", st == 422 and "payment_party_range" in rules(bad), (st, bad))
    st, plain = sale(hq, s6["name"], [{"item": SET, "qty": 1}], "", order_type="dine_in", payments=[{"method": "cash", "amount": 100_000}])
    if check("no charges outlet: dine-in has no service, PBJT or rounding", st == 200, (st, plain)):
        eq("plain total", (plain["service_charge"], plain["pbjt"], plain["rounding"], plain["grand_total"]), (0, 0, 0, 100_000))


def scenario_pos_table_charges(api):
    """Restoran Braga (service 5%, PBJT 10%, rounding to Rp 100), tables with #121's charges (rangka-apps#122): a bill
    opened on a table is dine-in and takes service and PBJT; a merged bill recomputes the charges on all its lines and
    totals the sum of both bills; a bill split by line gives each bill its own service, PBJT and rounding, and the two
    add up to the original; an amended dine-in receipt stays dine-in after its table is cleared."""
    hq, s5 = CTX.get("hq"), CTX.get("shift_brg")
    if not (hq and s5):
        return
    BRG, SET, ODD, UP = "OUT-05", "BRG-0031", "BRG-0032", "BRG-0033"
    T1, T2, T3 = "MJA-BRG-001", "MJA-BRG-002", "MJA-BRG-003"
    charges = lambda r: (r.get("order_type"), r.get("service_charge"), r.get("pbjt"), r.get("rounding"), r.get("grand_total"))

    def L(key, item):
        return {"item": item, "qty": 1, "line_key": key}

    # (a) two dine-in bills, then merged
    st, b1 = sale(hq, s5, [L("s1", SET)], "", submit=False, table=T1, guests=2)
    st2, b2 = sale(hq, s5, [L("o1", ODD)], "", submit=False, table=T2, guests=1)
    if not check("two table bills at Braga -> 201, no order type sent", st == 201 and st2 == 201, (st, b1, st2, b2)):
        return
    eq("a bill opened on a table is dine-in: service 5.000, PBJT 10.500, total 115.500", charges(b1), ("dine_in", 5_000, 10_500, 0, 115_500))
    eq("the other: Rp 100.001 -> service 5.000, PBJT 10.500, rounded 115.501 -> 115.500", charges(b2), ("dine_in", 5_000, 10_500, -1, 115_500))
    st, r = hq.create("pos_sale", {"shift": s5, "items": [L("t1", SET)]})
    check("a counter sale without a table still defaults to takeaway (no service)", st == 201 and charges(rec(r))[:2] == ("takeaway", 0), (st, r))
    if st == 201:
        drop(hq, rec(r)["name"])
    st, r = hq.create("pos_sale", {"shift": s5, "items": [L("t1", SET)], "table": T3, "guests": 1, "order_type": "takeaway"})
    check("an order type the cashier picks on a table bill is kept", st == 201 and rec(r).get("order_type") == "takeaway", (st, r))
    if st == 201:
        drop(hq, rec(r)["name"])
    st, r = hq.patch("pos_sale", b2["name"], {"merge_into": b1["name"]})
    m = api.get("pos_sale", b1["name"]) or {}
    check("merge T2 into T1 -> 200, both lines on T1", st == 200 and len(m.get("items") or []) == 2, (st, r, m))
    eq("the merged bill recomputes the charges on both lines: service 10.000, PBJT 21.000, total 231.000",
       charges(m), ("dine_in", 10_000, 21_000, -1, 231_000))
    eq("the merged total is the sum of both bills' totals with charges", m.get("grand_total"), b1["grand_total"] + b2["grand_total"])
    drop(hq, b2["name"])
    st, p = hq.verb("pos_sale", b1["name"], "submit", {"payments": [{"method": "cash", "amount": 231_000}]})
    check("the merged bill is paid -> 200", st == 200 and rec(p).get("grand_total") == 231_000, (st, p))

    # (b) a three-line bill split by line
    st, b3 = sale(hq, s5, [L("s1", SET), L("o1", ODD), L("u1", UP)], "", submit=False, table=T3, guests=3)
    if not check("a three-line bill on T3 -> 201", st == 201, (st, b3)):
        return
    eq("Rp 300.061 dine-in: service 15.003, PBJT 31.506, 346.570 rounded to 346.600", charges(b3), ("dine_in", 15_003, 31_506, 30, 346_600))
    st, r = hq.patch("pos_sale", b3["name"], {"split_lines": ["u1"]})
    kids = api.find("pos_sale", f"split_of == '{b3['name']}'")
    old = api.get("pos_sale", b3["name"]) or {}
    if not check("split the Rp 100.060 line off -> 200, one new bill on T3", st == 200 and len(kids) == 1, (st, r, kids)):
        return
    kid = api.get("pos_sale", kids[0]["name"]) or {}
    eq("the old bill computes its own charges: service 10.000, PBJT 21.000, total 231.000", charges(old), ("dine_in", 10_000, 21_000, -1, 231_000))
    eq("the new bill too: service 5.003, PBJT 10.506, 115.569 rounded to 115.600", charges(kid), ("dine_in", 5_003, 10_506, 31, 115_600))
    check("the two bills add up to the original within the rounding unit (Rp 100)",
          abs(old["grand_total"] + kid["grand_total"] - b3["grand_total"]) <= kid.get("rounding_unit", 100), (old["grand_total"], kid["grand_total"], b3["grand_total"]))
    eq("here they add up exactly", old["grand_total"] + kid["grand_total"], b3["grand_total"])
    st1, p1 = hq.verb("pos_sale", b3["name"], "submit", {"payments": [{"method": "cash", "amount": 231_000}]})
    st2, p2 = hq.verb("pos_sale", kid["name"], "submit", {"payments": [{"method": "qris", "amount": 115_600}]})
    check("both bills of T3 paid -> 200", st1 == 200 and st2 == 200, (st1, p1, st2, p2))
    # an amended dine-in receipt loses its table on its first write but stays dine-in, with its service charge
    paid = rec(p2).get("name") or kid["name"]  # a paid receipt takes its number at submit
    st, c = void(hq, paid)
    st2, am = hq.verb("pos_sale", paid, "amend")
    am = rec(am)
    if check("the split bill voided and amended -> a draft", st == 200 and st2 in (200, 201) and am.get("docstatus") == 0, (st, c, st2, am)):
        st, r = hq.patch("pos_sale", am["name"], {"items": [{"item": UP, "qty": 1}]})
        cp = api.get("pos_sale", am["name"]) or {}
        check("the amended copy's table is cleared, it stays dine-in with service 5.003 and total 115.600",
              st == 200 and cp.get("table") in ("", None) and charges(cp) == ("dine_in", 5_003, 10_506, 31, 115_600), (st, r, cp))
        drop(hq, am["name"])
    check("Braga's tables are free", not api.find("pos_sale", f"table != '' && docstatus == 0 && outlet == '{BRG}'"), None)


def scenario_pos_rounding(api):
    """Rounding of the bill total (owner decision, 1 Dec 2026): a new outlet rounds up to Rp 1.000 unless head office
    changes it; the unit is free (0 or a multiple of Rp 100 up to Rp 10.000) and the mode is up, down or nearest. A
    raw Rp 120.120 per mode and unit, an exact total in every mode, a custom unit typed with a thousands dot, invalid
    units refused, a split bill and a QRIS payment of the rounded total, the journal on 4-9400 and its reversal on a
    void, and an outlet set before the change (Rp 500 nearest) that keeps its values."""
    hq = CTX.get("hq")
    if not hq:
        return
    st, o = api.create("outlet", {"outlet_name": "Kafe Contoh Pembulatan", "code": "BLT", "location_type": "store", "supply_from": HQ_OUT,
                                  "city": "Bandung", "sales_source": "kasir"})
    if not check("an outlet created without rounding fields -> 201", st == 201, (st, o)):
        return
    out = rec(o)["name"]
    o = api.get("outlet", out) or {}
    eq("a new outlet rounds up to Rp 1.000 by default", (o.get("rounding_unit"), o.get("rounding_mode")), ("1000", "up"))
    st, old = api.create("outlet", {"outlet_name": "Kafe Contoh Lama", "code": "BLM", "location_type": "store", "supply_from": HQ_OUT,
                                    "city": "Bandung", "sales_source": "kasir", "rounding_unit": "500", "rounding_mode": "nearest"})
    if check("an outlet with Rp 500 nearest -> 201", st == 201, (st, old)):
        st2, r = api.patch("outlet", rec(old)["name"], {"city": "Cimahi"})
        o2 = api.get("outlet", rec(old)["name"]) or {}
        eq("an outlet's own rounding is kept when it is edited", (st2, o2.get("rounding_unit"), o2.get("rounding_mode")), (200, "500", "nearest"))
    for bad in ("150", "-100", "20.000", "20000", "1.5", "seribu", "", "0.500", "01000", " 1000", "1,000"):
        st, r = api.patch("outlet", out, {"rounding_unit": bad})
        check(f"rounding unit {bad!r} refused -> 422 rounding_unit_valid with an Indonesian message",
              st == 422 and "rounding_unit_valid" in rules(r) and "kelipatan 100" in str(r), (st, r))
    st, r = api.patch("outlet", out, {"rounding_mode": ""})
    check("an empty rounding mode on a selling outlet -> 422 rounding_unit_valid", st == 422 and "rounding_unit_valid" in rules(r), (st, r))
    eq("the refused units and mode left the outlet as it was", ((api.get("outlet", out) or {}).get("rounding_unit"), (api.get("outlet", out) or {}).get("rounding_mode")), ("1000", "up"))
    st, it = api.create("item", {"item_name": "Paket keluarga uji pembulatan", "kind": "service", "stock_uom": "UOM-005", "rate": 120_120})
    st2, ex = api.create("item", {"item_name": "Paket pas uji pembulatan", "kind": "service", "stock_uom": "UOM-005", "rate": 121_000})
    if not check("two service items at Rp 120.120 and Rp 121.000 -> 201", st == 201 and st2 == 201, (st, it, st2, ex)):
        return
    MENU, PAS = rec(it)["name"], rec(ex)["name"]
    sh = open_shift(hq, out, 0, "Rina at the rounding cafe")
    if not sh:
        return
    nz = lambda d: {k: v for k, v in d.items() if v}
    tot = lambda r: (r.get("raw_total"), r.get("rounding"), r.get("grand_total"))

    # the default: up to Rp 1.000, paid in cash with change
    st, a = sale(hq, sh["name"], [{"item": MENU, "qty": 1}], "", payments=[{"method": "cash", "amount": 150_000}])
    if check("Rp 120.120 at the default (up, Rp 1.000) -> paid", st == 200, (st, a)):
        eq("up at Rp 1.000: 120.120 -> rounding +880, total 121.000", tot(a), (120_120, 880, 121_000))
        eq("change from the rounded total: 150.000 - 121.000", a.get("change_amount"), 29_000)
        g = gl(api, "pos_sale", a["name"])
        # PKP shop: PPN 12% x 11/12 is inside the whole 121.000 (11.991); the 880 holds round(11.991 x 880 / 121.000) =
        # 87 of it (audit 2026-12-01 F1), so 4-9400 gets 793 and 4-1100 the price net of PPN of the 120.120 price (120.120 - 11.904)
        ppn = ppn_of(121_000)
        eq("the +880 less its PPN share (87) is a credit on 4-9400, the cash 121.000 waits in 1-1150, the voucher sums to 0",
           (g.get("49400"), g.get("11150"), sum(g.values())), (-793, 121_000, 0))
        eq("2-1200 is the receipt's PPN (11.991) and 4-1100 the price net of PPN of the unrounded price (120.120 - 11.904)",
           (g.get("21200"), g.get("41100"), ppn_of(120_120)), (-ppn, -(120_120 - ppn_of(120_120)), 11_904))
        eq("4-1100 + 4-9400 is the sale's price net of PPN (121.000 - PPN)", -(g.get("41100", 0) + g.get("49400", 0)), 121_000 - ppn)
        shv = shift_of(api, sh["name"])
        eq("the shift counts the rounding", shv.get("rounding_total"), 880)
        st, c = void(hq, a["name"])
        check("the rounded receipt is voided -> 200", st == 200, (st, c))
        eq("the void reverses 4-9400 with the rest of the journal", gl(api, "pos_sale", a["name"], "reverse"), {k: -v for k, v in g.items()})
        eq("the void reversal of 4-9400 is +793", gl(api, "pos_sale", a["name"], "reverse").get("49400"), 793)
        eq("the void takes the rounding back out of the shift", shift_of(api, sh["name"]).get("rounding_total"), 0)
    # every mode and unit on the same Rp 120.120 (drafts: each takes the outlet's current values), and Rp 121.000 exact
    cases = [("1000", "up", 880, 121_000), ("1000", "nearest", -120, 120_000), ("500", "down", -120, 120_000), ("100", "up", 80, 120_200),
             ("2.500", "up", 2_380, 122_500), ("2500", "down", -120, 120_000), ("10.000", "up", 9_880, 130_000), ("0", "up", 0, 120_120)]
    for unit, mode, rnd_, total in cases:
        st, r = api.patch("outlet", out, {"rounding_unit": unit, "rounding_mode": mode})
        if not check(f"head office sets {mode} at {unit} -> 200", st == 200, (st, r)):
            continue
        st, d = sale(hq, sh["name"], [{"item": MENU, "qty": 1}], "", submit=False)
        if check(f"a draft of Rp 120.120 at {mode} {unit} -> 201", st == 201, (st, d)):
            eq(f"{mode} at {unit}: 120.120 -> rounding {rnd_}, total {total}", tot(d), (120_120, rnd_, total))
            drop(hq, d["name"])
        if unit in ("1000", "500", "100"):
            for m in ("up", "down", "nearest"):
                api.patch("outlet", out, {"rounding_mode": m})
                st, d = sale(hq, sh["name"], [{"item": PAS, "qty": 1}], "", submit=False)
                if st == 201:
                    eq(f"an exact Rp 121.000 at {m} {unit} is not rounded", tot(d), (121_000, 0, 121_000))
                    drop(hq, d["name"])
                else:
                    check(f"a draft of Rp 121.000 at {m} {unit} -> 201", False, (st, d))
    # a split bill in two and a QRIS payment pay the rounded total
    api.patch("outlet", out, {"rounding_unit": "1000", "rounding_mode": "up"})
    st, p = sale(hq, sh["name"], [{"item": MENU, "qty": 1}], "", parties=2, split_mode="equal",
                 payments=[{"method": "qris", "amount": 60_500, "party": 1}, {"method": "cash", "amount": 70_000, "party": 2}])
    if check("a split bill of Rp 120.120 in two, QRIS and cash, at up Rp 1.000 -> paid", st == 200, (st, p)):
        eq("each part pays half of 121.000; change only on the cash part",
           (p.get("grand_total"), p.get("party_first_share"), p.get("party_share"), p.get("qris_amount"), p.get("cash_amount"), p.get("change_amount")),
           (121_000, 60_500, 60_500, 60_500, 60_500, 9_500))
        eq("the split bill's voucher sums to 0 with 880 - 87 PPN on 4-9400", (gl(api, "pos_sale", p["name"]).get("49400"), sum(gl(api, "pos_sale", p["name"]).values())), (-793, 0))
    st, q = sale(hq, sh["name"], [{"item": MENU, "qty": 1}], "", payments=[{"method": "qris", "amount": 121_000}])
    if check("Rp 120.120 paid by QRIS for the rounded 121.000 -> paid", st == 200, (st, q)):
        eq("QRIS pays the rounded total, no change", (q.get("grand_total"), q.get("qris_amount"), q.get("change_amount")), (121_000, 121_000, 0))
    st, q = sale(hq, sh["name"], [{"item": MENU, "qty": 1}], "", payments=[{"method": "qris", "amount": 120_120}])
    check("QRIS for the raw 120.120 is short of the rounded total -> refused", st != 200, (st, q))
    # a PKP outlet with a service charge and no PBJT: the PPN inside the total is split over 4-1100, 4-1300 and 4-9400
    # by their share of it. 120.120 + service 5% 6.006 = 126.126 -> up to 127.000 (rounding 874); PPN of 127.000 =
    # 12.586; service share round(12.586 x 6.006 / 127.000) = 595, rounding share round(12.586 x 874 / 127.000) = 87,
    # 4-1100 = 120.120 - (12.586 - 595 - 87) = 108.216
    st, r = api.patch("outlet", out, {"service_pct": 5, "pbjt_pct": 0})
    if check("head office adds a 5% service charge to the rounding cafe (no PBJT) -> 200", st == 200, (st, r)):
        st, sv = sale(hq, sh["name"], [{"item": MENU, "qty": 1}], "", order_type="dine_in", payments=[{"method": "cash", "amount": 130_000}])
        if check("dine-in Rp 120.120 with 5% service, up Rp 1.000 -> paid", st == 200, (st, sv)):
            eq("service 6.006, rounding 874, total 127.000, PPN 12.586", (sv.get("service_charge"), sv.get("rounding"), sv.get("grand_total"), sv.get("ppn_in_sales")),
               (6_006, 874, 127_000, ppn_of(127_000)))
            g = nz(gl(api, "pos_sale", sv["name"]))
            eq("journal: 4-1100 108.216, 4-1300 5.411, 4-9400 787, 2-1200 12.586, 1-1150 127.000, sums to 0",
               ({k: g.get(k) for k in ("11150", "41100", "41300", "49400", "21200")}, sum(g.values())),
               ({"11150": 127_000, "41100": -108_216, "41300": -5_411, "49400": -787, "21200": -12_586}, 0))
            eq("the three revenue lines add up to the price net of PPN (total - PPN)", -(g["41100"] + g["41300"] + g["49400"]), 127_000 - ppn_of(127_000))
        api.patch("outlet", out, {"service_pct": 0})
    # a negative rounding (down) gives back its PPN share too: 120.120 down to 120.000 (-120): share round(11.892 x -120 /
    # 120.000) = -12, so 4-9400 is a debit of 108 and 4-1100 the price net of PPN of 120.120 (108.216)
    api.patch("outlet", out, {"rounding_unit": "1000", "rounding_mode": "down"})
    st, dn = sale(hq, sh["name"], [{"item": MENU, "qty": 1}], "", payments=[{"method": "cash", "amount": 120_000}])
    if check("Rp 120.120 rounded down to 120.000 at a PKP outlet -> paid", st == 200, (st, dn)):
        g = nz(gl(api, "pos_sale", dn["name"]))
        eq("down: 4-9400 debit 108 (120 less its PPN 12), 4-1100 108.216, 2-1200 11.892, sums to 0",
           (g.get("49400"), g.get("41100"), g.get("21200"), sum(g.values())), (108, -108_216, -ppn_of(120_000), 0))
    api.patch("outlet", out, {"rounding_unit": "1000", "rounding_mode": "up"})


SCENARIOS = [scenario_pos_opening_stock, scenario_pos_shift, scenario_pos_retail_sale, scenario_pos_variants, scenario_pos_fnb_sale, scenario_pos_guards, scenario_pos_tables,
             scenario_pos_daily_form_next_door, scenario_pos_void_and_return, scenario_pos_race, scenario_pos_close, scenario_pos_close_race, scenario_pos_print,
             scenario_pos_dashboard, scenario_pos_head_office, scenario_pos_catalogue_hides_inactive, scenario_pos_kasir_only_site, scenario_pos_day_source_kept_after_removal, scenario_pos_day_source_backfill, scenario_pos_charges,
             scenario_pos_table_charges, scenario_pos_rounding]
