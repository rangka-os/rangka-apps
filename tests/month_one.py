#!/usr/bin/env python3
"""Month one: a whole business runs November 2026 inside Rangka (rangka-os#330, "Done when": a pilot business can run a
full month, sales, stock, purchases, payroll and month-end close, without leaving Rangka).

    python3 tests/month_one.py [--keep]

CV Contoh Sembako Makmur (examples/sites/demo-sembako, synthetic fixtures examples/fixtures/demo-sembako) buys groceries
from principals into its warehouse, sells them wholesale to warungs and retail at its shop's cashier, pays its own staff
and closes the month. Everything goes through the REST API as the people who do it: the owner (dev-open), Lina
(finance_manager), Hendra (warehouse_staff, the warehouse head), Ayu (cashier at the shop) and Asep (field_sales, the
salesman). Finance makes the invoices from the orders, the warehouse staff and the salesman record deliveries and clock
in like the cashier.

The kernel runs with its business clock on each day of the month (rangka-os `serve --dev-open --today`, restarted day
by day on the same database), so documents carry their own dates the way they would in a real month: a receipt is
paid on its day, staff clock in on the day, the depreciation and the period close wait until the month is over.

Opening (31 October): opening stock from "Saldo awal", an old invoice and an old bill still open, the delivery van with
its depreciation, cash, bank, capital and October's taxes and BPJS owed; PP 55 set; October is closed. November, a
month of a grocery wholesaler turning over about Rp 390 juta at a modest profit: two purchase orders received and
billed (one paid), four customer orders delivered (one by the salesman) and invoiced by finance from the order (two
collected), the shop's cashier every working day (cash and QRIS; each day's QRIS settled by the acquirer the next
working day net of its fee and matched on the statement), a transfer to the shop, a stock count and a damage
write-off, the shophouses' rent with PPh 4(2) withheld and deposited, electricity, a chest freezer bought on a bill,
an expense claim, October's taxes and BPJS deposited, cash taken to the bank, staff attendance every working day, the
payroll (BPJS, PPh 21) from the attendance, depreciation, the bank statement reconciled, the PPN recap and Coretax
files, then the month closed and exported for an accountant on Accurate or Jurnal (re-imported, the trial balance must
match: tests/accounting_export_roundtrip.py); in December November's taxes are settled. Every figure is asserted exactly, worked out
here from the documents (the stock moving average, PPN inside a cashier price, the payroll oracle
tests/payroll_oracle.py), never read back from the books it checks.

Each check is ok or fail (tests/day_one.py helpers); the last line reads `N ok · M gaps · K failed`, exit 1 on a fail.
A kernel without `serve --today` cannot run the month: the script says so and exits 0 with nothing checked, as CI steps
skip a feature their kernel lacks.
"""
import argparse
import atexit
import csv
import datetime
import io
import os
import secrets
import signal
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_argv, sys.argv = sys.argv, [sys.argv[0]]
import day_one as D  # noqa: E402
import payroll_oracle as oracle  # noqa: E402
import accounting_export_roundtrip  # noqa: E402
sys.argv = _argv

ok, fail, check, eq, Api = D.ok, D.fail, D.check, D.eq, D.Api

SITE, ORG = "demo-sembako", "sembako_contoh"
D.SITE_ORGS[SITE] = [(ORG, SITE)]
GUDANG, TOKO = "OUT-01", "OUT-02"
POINT = {GUDANG: (-6.9175, 107.6191), TOKO: (-6.9178, 107.6195)}
SALDO, PRINSIPAL, MINYAK, UTILITAS, PENDINGIN, PEMILIK = "VND-0000", "VND-0001", "VND-0002", "VND-0003", "VND-0004", "VND-0005"
BARAS, GULA, MINYAK_G, MI = "BRG-0001", "BRG-0002", "BRG-0003", "BRG-0004"
SEWA, LISTRIK, SALDO_ITEM, FREEZER = "BRG-0901", "BRG-0902", "BRG-0903", "BRG-0904"
BAROKAH, REZEKI = "CUST-0001", "CUST-0002"
# key, email, role, outlets, record, name
MEMBERS = [("lina", "lina@contohsembako.test", "finance_manager", GUDANG, "USR-001", "Lina Contoh"),
           ("hendra", "hendra@contohsembako.test", "warehouse_staff", f"{GUDANG},{TOKO}", "USR-002", "Hendra Contoh"),
           ("ayu", "ayu@contohsembako.test", "cashier", TOKO, "USR-003", "Ayu Contoh"),
           ("asep", "asep@contohsembako.test", "field_sales", GUDANG, "USR-004", "Asep Contoh")]
# the payroll run the business uses (synthetic UMK of the town)
RUN = {"run_kind": "internal", "umk": 4_600_000, "workdays_per_week": 6, "jkk_rate": 0.24, "jp_wage_cap": 11_086_300, "kes_wage_cap": 12_000_000}
# payroll profiles of the fixtures: (pay_basis, monthly_salary, fixed_allowance, ptkp)
PROFILES = {"USR-001": ("monthly", 7_000_000, 500_000, "k1"), "USR-002": ("monthly", 5_000_000, 300_000, "k2"),
            "USR-003": ("monthly", 4_300_000, 200_000, "tk0"), "USR-004": ("monthly", 4_500_000, 400_000, "tk1")}
CTX = {}


class Abort(Exception):
    """A step the rest of the month depends on failed (recorded as a fail): the month stops there."""


def must(name, cond, detail=""):
    if not check(name, cond, detail):
        raise Abort(name)


def rec(x):
    return ((x or {}).get("record") or x or {}) if isinstance(x, dict) else {}


def ppn(dpp):
    """PPN of a PKP document: 12% on DPP nilai lain 11/12 (PMK 131/2024), rounded half up."""
    return oracle.rnd(oracle.Decimal(dpp) * 11 / 12 * 12 / 100)


def ppn_inside(gross):
    """The PPN inside a PKP cashier price (pos_sale.ppn_in_sales): price x 12 x 11 / (1200 + 12 x 11)."""
    return oracle.rnd(oracle.Decimal(gross) * 132 / 1332)


def pph_final(gross):
    """PPh final 0,5% (PP 55/2022) of a cashier receipt, on its price without PPN."""
    return oracle.rnd(oracle.Decimal(gross - ppn_inside(gross)) * 5 / 1000)


def pph_final_of(revenue):
    """PPh final 0,5% (PP 55/2022) of an invoice's revenue (its DPP: subtotal less discount)."""
    return oracle.rnd(oracle.Decimal(revenue) * 5 / 1000)


def pp55(revenue, pph):
    """Keep the turnover that booked PPh final and its tax, for the monthly report pph_final_pp55."""
    CTX["pp55_omzet"] = CTX.get("pp55_omzet", 0) + revenue
    CTX["pp55_pph"] = CTX.get("pp55_pph", 0) + pph


class Stock:
    """The moving average by hand: (outlet, item) -> [qty, value]. The month's prices keep every average a whole rupiah."""

    def __init__(self):
        self.q = defaultdict(lambda: [0, 0])

    def put(self, outlet, item, qty, value):
        self.q[(outlet, item)][0] += qty
        self.q[(outlet, item)][1] += value

    def take(self, outlet, item, qty):
        q, v = self.q[(outlet, item)]
        assert v % q == 0, f"average of {outlet} {item} is not a whole rupiah: {v}/{q}"
        out = v // q * qty
        self.q[(outlet, item)] = [q - qty, v - out]
        return out

    def value(self, outlet=None):
        return sum(v for (o, _), (q, v) in self.q.items() if outlet in (None, o))


class Books:
    """The expected journal by hand: account -> balance (+ debit), per document as the posting rules book it."""

    def __init__(self):
        self.acc = defaultdict(int)       # every document
        self.acc_nov = defaultdict(int)   # documents dated up to 30 November (the books the month closes)
        self.pl_nov = defaultdict(int)    # profit and loss lines dated in November

    def post(self, day, lines):
        assert sum(lines.values()) == 0, lines
        for a, v in lines.items():
            self.acc[a] += v
            if day <= "2026-11-30":
                self.acc_nov[a] += v
                if day >= "2026-11-01" and a[0] in "456":
                    self.pl_nov[a] += v

    def at_nov(self):
        return {a: v for a, v in self.acc_nov.items() if v}


EXP_STOCK, EXP = Stock(), Books()


class MonthKernel(D.Kernel):
    """day_one's Kernel served with --today: the business clock of the day the scenarios are on (rangka-os serve
    --dev-open --today). Restarting it on another day moves the month on; the database stays."""

    today = None

    def serve(self):
        web = os.path.join(self.os_dir, "web")
        self.proc = subprocess.Popen([self.binary, "serve"] + self.args() + ["--org", ORG] + (["--web", web] if os.path.isdir(web) else [])
                                     + ["--dev-open", "--addr", f"127.0.0.1:{self.port}", "--files-dir", os.path.join(self.state_dir, "files")]
                                     + (["--today", self.today] if self.today else []),
                                     stdout=self.log, stderr=subprocess.STDOUT, env=self.env)
        for _ in range(300):
            if self.proc.poll() is not None:
                self.log.seek(0)
                sys.exit("serve exited:\n" + self.log.read()[-3000:])
            try:
                urllib.request.urlopen(self.base + "/api/v1/system/status", timeout=1).read()
                return
            except Exception:
                time.sleep(0.2)
        sys.exit("serve did not become ready")

    def on(self, day):
        """Serve again with the business clock on `day` (YYYY-MM-DD) and sign the members in for the day."""
        self.stop_serve()
        self.today = day
        self.serve()
        for key, email, *_ in MEMBERS:
            cl = Api.login(self.base, email, CTX["pw"])
            if cl is None:
                raise Abort(f"{email} signs in on {day}")
            CTX[key] = cl


def has_today_flag(binary):
    r = subprocess.run([binary, "serve", "--help"], capture_output=True, text=True)
    return "-today" in (r.stdout + r.stderr)


# ---------- small helpers


def submit(cl, model, name, label, body=None):
    st, r = cl.verb(model, name, "submit", body if body is not None else {"force": True})
    if st == 202:   # held for an approval: the owner (dev-open) decides
        appr = (r or {}).get("approval") or next((a for a in (r or {}).get("approvals", []) if a.get("state") == "pending"), {})
        st, r = CTX["owner"].call("POST", f"/api/v1/approvals/{appr.get('id')}/approve", {})
    must(f"{label}: submitted", st == 200 and rec(r).get("docstatus") == 1, (st, str(r)[:600]))
    return rec(r)


def make(cl, model, body, label, sub=True):
    st, r = cl.create(model, body)
    must(f"{label}: saved", st == 201, (st, str(r)[:600]))
    r = rec(r)
    return submit(cl, model, r["name"], label) if sub else r


def gl(api, voucher, entry="post"):
    out = defaultdict(int)
    for x in api.find("gl_entry", f"voucher == '{voucher}' && entry == '{entry}'"):
        out[x["account"]] += x["amount"]
    return {k: v for k, v in out.items() if v}


def books(label, api, voucher, lines, day):
    """The document's journal equals what the posting rules book by hand; the hand journal takes the lines."""
    want = {k: v for k, v in lines.items() if v}
    eq(f"{label}: journal", gl(api, voucher), want)
    EXP.post(day, want)


def balance(api, outlet, item):
    rows = api.find("stock_balance", f"outlet == '{outlet}' && item == '{item}'")
    return (rows[0]["qty"], rows[0]["value"]) if rows else (0, 0)


def pos(outlet, north_m=0.0):
    lat, lng = POINT[outlet]
    return {"lat": round(lat + north_m / 110574.0, 7), "lng": round(lng, 7), "accuracy_m": 8,
            "at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}


def photo(cl, name):
    jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"\x00" * 64 + b"\xff\xd9"
    st, resp = cl.upload(f"/api/v1/r/staff_attendance/{Api.q(name)}/attachments", {}, "selfie.jpg", jpeg)
    return (resp or {}).get("id", "") if st == 201 else ""


def clock(cl, day, outlet, t_in, t_out):
    """A day at work from the phone: clock in and out at the outlet with selfies, then submit."""
    st, lg = cl.create("staff_attendance", {"outlet": outlet, "work_date": day, "in_pos": pos(outlet, 20)})
    if st != 201:
        return st, lg
    n = lg["name"]
    cl.patch("staff_attendance", n, {"in_photo": photo(cl, n), "clock_in": f"{day}T{t_in}:00+07:00"})
    st, r = cl.patch("staff_attendance", n, {"clock_out": f"{day}T{t_out}:00+07:00", "out_pos": pos(outlet, 10), "out_photo": photo(cl, n)})
    if st != 200:
        return st, r
    return cl.verb("staff_attendance", n, "submit")


def report_rows(api, name, **params):
    q = "&".join(f"p.{k}={urllib.parse.quote(str(v))}" for k, v in params.items())
    st, r = api.call("GET", f"/api/v1/reports/{name}?{q}")
    if st != 200 or not isinstance(r, dict) or "rows" not in r:
        return st, [], {}
    cols = [c["name"] for c in r["columns"]]
    return st, [dict(zip(cols, row)) for row in r["rows"]], r.get("totals") or {}


# ---------- the month


def setup(api, k):
    pw = secrets.token_urlsafe(18)   # throwaway password of a throwaway database
    CTX.update(pw=pw, owner=api, kernel=k)
    for key, email, role, outlets, record, name in MEMBERS:
        code, out = k.user_add(email, role, ORG, name, outlets=outlets, record=record, password=pw)
        must(f"setup: {name} ({role}) added", code == 0, out)


def opening(api):
    """31 October, entered on 1 November: the balances the business starts from, then October is closed."""
    day = "2026-10-31"
    lina, hendra = CTX["lina"], CTX["hendra"]
    # opening stock: a goods receipt from "Saldo awal" per location, at cost
    for outlet, lines in ((GUDANG, [(BARAS, 300, 300_000), (GULA, 120, 700_000), (MINYAK_G, 500, 180_000), (MI, 600, 100_000)]),
                          (TOKO, [(MINYAK_G, 60, 180_000), (MI, 150, 100_000)])):
        gr = make(hendra, "goods_receipt", {"vendor": SALDO, "outlet": outlet, "received_on": day,
                                            "items": [{"item": i, "qty": q, "rate": r} for i, q, r in lines]}, f"opening stock {outlet}")
        total = sum(q * r for _, q, r in lines)
        for i, q, r in lines:
            EXP_STOCK.put(outlet, i, q, q * r)
        books(f"opening stock {outlet} ({total:,})", api, gr["name"], {"11400": total, "31900": -total}, day)
    eq("opening stock value 349.800.000 (gudang 324.000.000, toko 25.800.000)", (EXP_STOCK.value(GUDANG), EXP_STOCK.value(TOKO)), (324_000_000, 25_800_000))
    # an invoice of the old books Warung Barokah still owes (Saldo awal piutang): no PPN, no revenue
    inv = make(lina, "sales_invoice", {"kind": "opening", "customer": BAROKAH, "posting_date": day, "due_date": "2026-11-14",
                                        "items": [{"item": SALDO_ITEM, "description": "Sisa faktur lama 0921/X/2026", "qty": 1, "rate": 11_100_000}]},
               "opening invoice (Saldo awal piutang)")
    CTX["inv0"] = inv["name"]
    eq("opening invoice: no PPN, owed 11.100.000", (inv["tax_rate"], inv["ppn"], inv["grand_total"], inv["outstanding"]), (0, 0, 11_100_000, 11_100_000))
    books("opening invoice", api, inv["name"], {"11300": 11_100_000, "31900": -11_100_000}, day)
    # a bill of the old books still owed to the principal (Saldo awal utang)
    bill = make(CTX["owner"], "vendor_bill", {"vendor": PRINSIPAL, "posting": "opening", "bill_no": "PP/10/0388", "bill_date": "2026-10-25", "due_date": "2026-11-24",
                                        "items": [{"item": SALDO_ITEM, "description": "Sisa tagihan PP/10/0388", "qty": 1, "rate": 20_000_000}]},
                "opening bill (Saldo awal utang)", sub=False)
    bill = submit(lina, "vendor_bill", bill["name"], "opening bill: finance submits")
    CTX["bill0"] = bill["name"]
    eq("opening bill: no PPN, owed 20.000.000", (bill["tax_rate"], bill["ppn"], bill["outstanding"]), (0, 0, 20_000_000))
    books("opening bill", api, bill["name"], {"31900": 20_000_000, "21100": -20_000_000}, day)
    # the delivery van, bought 1 November 2024 for 180.000.000 over 8 years: 24 months (45.000.000) depreciated already
    cat = make(lina, "asset_category", {"category_name": "Kendaraan", "useful_life_months": 96, "fiscal_group": "kelompok_2"}, "asset category Kendaraan", sub=False)
    van = make(lina, "fixed_asset", {"asset_name": "Mobil boks pengiriman", "category": cat["name"], "source": "opening", "acquisition_date": "2024-11-01",
                                      "book_date": day, "cost": 180_000_000, "useful_life_months": 96, "opening_accumulated": 45_000_000,
                                      "outlet": GUDANG}, "the delivery van (opening asset)")
    CTX["van"] = van["name"]
    eq("van: 1.875.000 a month", van["monthly_depreciation"], 1_875_000)
    books("van", api, van["name"], {"12100": 180_000_000, "12900": -45_000_000, "31900": -135_000_000}, day)
    # cash, bank, capital and October's taxes and BPJS still owed
    ob = make(lina, "opening_balance", {"opening_date": day, "cash": 5_000_000, "bank": 150_000_000, "paid_in_capital": 100_000_000,
                                         "ppn_payable": 3_300_000, "pph21_payable": 450_000, "pph_final_payable": 150_000, "bpjs_payable": 2_100_000},
              "Saldo awal")
    eq("Saldo awal: Ekuitas saldo awal 49.000.000", ob["opening_equity"], 49_000_000)
    books("Saldo awal", api, ob["name"], {"11100": 5_000_000, "11200": 150_000_000, "31100": -100_000_000, "21200": -3_300_000, "21320": -450_000,
                                          "21310": -150_000, "21600": -2_100_000, "31900": -49_000_000}, day)
    # the business pays PPh final 0,5% of its turnover (PP 55): last year's turnover was under the Rp 4,8 miliar limit
    st, r = lina.create("tax_setting", {"pph_final_pp55": True, "prior_year_turnover": 5_100_000_000})
    check("PP 55 refused when last year's turnover was above Rp 4,8 miliar", st == 422 and "di atas batas" in str(r), (st, str(r)[:300]))
    cfg = make(lina, "tax_setting", {"pph_final_pp55": True, "prior_year_turnover": 3_400_000_000}, "Pengaturan pajak: PPh final 0,5% (PP 55)", sub=False)
    eq("Pengaturan pajak: one record per business, limit Rp 4.800.000.000", (cfg["key"], cfg["pph_final_pp55"], cfg["turnover_limit"]), ("usaha", True, 4_800_000_000))
    pc = make(lina, "period_close", {"closed_until": day, "notes": "Saldo awal masuk"}, "October closed")
    CTX["close_oct"] = pc["name"]
    st, r = lina.create("cash_entry", {"entry_date": day, "purpose": "bank_fee", "amount": 10_000})
    st, r = lina.verb("cash_entry", rec(r).get("name", "x"), "submit") if st == 201 else (st, r)
    check("nothing posts into October any more (closed)", st in (409, 422) and gl(api, rec(r).get("name", "x")) == {}, (st, str(r)[:300]))


def day_events():
    """Events of the month by date (Mon-Sat; 1 Nov 2026 is a Sunday). Attendance, the shop's cashier day and the
    settlement of the previous working day's QRIS run every working day apart (main)."""
    return {
        "2026-11-02": [rent, po_one],
        "2026-11-03": [order_one, bpjs_october],
        "2026-11-04": [receive_one, deliver_one],
        "2026-11-05": [bill_one, transfer_to_shop],
        "2026-11-06": [receive_transfer, order_two],
        "2026-11-07": [deliver_two],
        "2026-11-09": [invoice_two, po_two],
        "2026-11-10": [receive_two, taxes_october, cash_to_bank(10_000_000)],
        "2026-11-11": [bill_two],
        "2026-11-12": [collect_opening],
        "2026-11-13": [electricity],
        "2026-11-16": [order_three],
        "2026-11-17": [deliver_three, cash_to_bank(10_000_000)],
        "2026-11-18": [collect_one],
        "2026-11-19": [stock_count, damage],
        "2026-11-20": [pay_opening_bill, freezer],
        "2026-11-23": [order_four],
        "2026-11-24": [deliver_four],
        "2026-11-25": [pay_bill_two],
        "2026-11-26": [expense_claim],
        "2026-11-27": [collect_three],
        "2026-11-30": [ppn_october, pph42_november, cash_to_bank(15_000_000), bank_charges],
    }


# The shop's day at the cashier, every working day: a cash receipt and a QRIS one; the drawer is counted short on the
# 9th and over on the 23rd.
SHOP_DAY = [[(MINYAK_G, 4), (MI, 5)], [(MINYAK_G, 2), (MI, 3)]]
SHOP_QRIS = {1}
CASH_DIFF = {"2026-11-09": -10_000, "2026-11-23": 5_000}


RETAIL = {MINYAK_G: 222_000, MI: 133_200}   # PPN inside: 200.000 and 120.000 without it
WHOLESALE = {BARAS: 340_000, GULA: 760_000, MINYAK_G: 200_000, MI: 115_000}


def po_one(api, day):
    po = make(api, "purchase_order", {"vendor": PRINSIPAL, "outlet": GUDANG, "order_date": day,
                                      "items": [{"item": BARAS, "qty": 400, "rate": 300_000}, {"item": GULA, "qty": 100, "rate": 700_000}]}, "PO-1 to the principal")
    eq("PO-1: 190.000.000 + PPN 20.900.000 = 210.900.000", (po["subtotal"], po["ppn"], po["grand_total"]), (190_000_000, 20_900_000, 210_900_000))
    CTX["po1"] = po["name"]


def receive_one(api, day):
    gr = make(CTX["hendra"], "goods_receipt", {"purchase_order": CTX["po1"], "vendor": PRINSIPAL, "outlet": GUDANG, "received_on": day,
                                               "items": [{"item": BARAS, "qty": 400, "rate": 300_000}, {"item": GULA, "qty": 100, "rate": 700_000}]}, "GR-1 at the warehouse")
    CTX["gr1"] = gr["name"]
    EXP_STOCK.put(GUDANG, BARAS, 400, 120_000_000)
    EXP_STOCK.put(GUDANG, GULA, 100, 70_000_000)
    books("GR-1", api, gr["name"], {"11400": 190_000_000, "21150": -190_000_000}, day)
    eq("PO-1 fully received", api.get("purchase_order", CTX["po1"]).get("received_pct"), 100)


def bill_one(api, day):
    b = make(api, "vendor_bill", {"vendor": PRINSIPAL, "purchase_order": CTX["po1"], "goods_receipt": CTX["gr1"], "bill_no": "PP/11/0451", "bill_date": day,
                                            "items": [{"item": BARAS, "qty": 400, "rate": 300_000}, {"item": GULA, "qty": 100, "rate": 700_000}]}, "bill of PO-1", sub=False)
    b = submit(CTX["lina"], "vendor_bill", b["name"], "bill of PO-1: finance submits")
    CTX["bill1"] = b["name"]
    eq("bill of PO-1: 210.900.000, due 5 December", (b["grand_total"], b["due_date"], b["posting"]), (210_900_000, "2026-12-05", "stock"))
    books("bill of PO-1", api, b["name"], {"21150": 190_000_000, "11500": 20_900_000, "21100": -210_900_000}, day)


def po_two(api, day):
    po = make(api, "purchase_order", {"vendor": MINYAK, "outlet": GUDANG, "order_date": day, "items": [{"item": MINYAK_G, "qty": 300, "rate": 190_000}]}, "PO-2 (cooking oil)")
    eq("PO-2: 57.000.000 + PPN 6.270.000", (po["subtotal"], po["ppn"], po["grand_total"]), (57_000_000, 6_270_000, 63_270_000))
    CTX["po2"] = po["name"]


def receive_two(api, day):
    gr = make(CTX["hendra"], "goods_receipt", {"purchase_order": CTX["po2"], "vendor": MINYAK, "outlet": GUDANG, "received_on": day,
                                               "items": [{"item": MINYAK_G, "qty": 300, "rate": 190_000}]}, "GR-2 at the warehouse")
    CTX["gr2"] = gr["name"]
    EXP_STOCK.put(GUDANG, MINYAK_G, 300, 57_000_000)
    books("GR-2", api, gr["name"], {"11400": 57_000_000, "21150": -57_000_000}, day)
    eq("cooking oil at the warehouse: 200 at 180.000 + 300 at 190.000 = 500 at an average of 186.000", balance(api, GUDANG, MINYAK_G), (500, 93_000_000))


def bill_two(api, day):
    b = make(api, "vendor_bill", {"vendor": MINYAK, "purchase_order": CTX["po2"], "goods_receipt": CTX["gr2"], "bill_no": "MN-7781", "bill_date": day,
                                            "items": [{"item": MINYAK_G, "qty": 300, "rate": 190_000}]}, "bill of PO-2", sub=False)
    b = submit(CTX["lina"], "vendor_bill", b["name"], "bill of PO-2: finance submits")
    CTX["bill2"] = b["name"]
    eq("bill of PO-2: 63.270.000 due 25 November (14 days)", (b["grand_total"], b["due_date"]), (63_270_000, "2026-11-25"))
    books("bill of PO-2", api, b["name"], {"21150": 57_000_000, "11500": 6_270_000, "21100": -63_270_000}, day)


def pay(api, day, vendor, bill, amount, label):
    p = make(CTX["lina"], "payment", {"direction": "pay", "vendor": vendor, "payment_date": day, "method": "transfer", "reference": f"TRF-{bill}",
                                      "amount": amount, "allocations": [{"vendor_bill": bill, "amount": amount}]}, label)
    books(label, api, p["name"], {"21100": amount, "11200": -amount}, day)
    eq(f"{label}: the bill is paid", api.get("vendor_bill", bill)["outstanding"], 0)
    CTX.setdefault("paid_out", []).append((day, p["name"], amount))
    return p


def pay_opening_bill(api, day):
    pay(api, day, PRINSIPAL, CTX["bill0"], 20_000_000, "payment of the old bill")


def pay_bill_two(api, day):
    pay(api, day, MINYAK, CTX["bill2"], 63_270_000, "payment of the cooking oil bill")


def order(day, key, customer, lines, label):
    so = make(CTX["asep"], "customer_order", {"customer": customer, "po_number": f"PO-{customer[-4:]}-{day[-2:]}", "po_date": day,
                                              "items": [{"item": i, "qty": q} for i, q in lines]}, label)
    eq(f"{label}: wholesale prices", [(r["item"], r["rate"]) for r in so["items"]], [(i, WHOLESALE[i]) for i, _ in lines])
    CTX[key] = so["name"]
    return so


def order_one(api, day):
    so = order(day, "so1", BAROKAH, [(BARAS, 120), (MI, 200)], "order 1 (Warung Barokah) by Asep")
    # finance may press "Buat faktur" on a submitted order, nothing more: it neither takes nor changes an order
    st, r = CTX["lina"].create("customer_order", {"customer": BAROKAH, "items": [{"item": MI, "qty": 1}]})
    st2, r2 = CTX["lina"].patch("customer_order", so["name"], {"notes": "diubah keuangan"})
    check("finance cannot take an order nor change a submitted one", st == 403 and st2 in (403, 409), (st, st2, str(r2)[:200]))
    eq("order 1: 63.800.000", so["subtotal"], 63_800_000)


def order_two(api, day):
    so = order(day, "so2", REZEKI, [(MINYAK_G, 200), (GULA, 60)], "order 2 (Toko Sumber Rezeki)")
    eq("order 2: 85.600.000", so["subtotal"], 85_600_000)


def order_three(api, day):
    so = order(day, "so3", BAROKAH, [(BARAS, 250), (GULA, 60)], "order 3 (Warung Barokah)")
    eq("order 3: 130.600.000", so["subtotal"], 130_600_000)


def order_four(api, day):
    so = order(day, "so4", REZEKI, [(MINYAK_G, 100), (MI, 150), (BARAS, 100)], "order 4 (Toko Sumber Rezeki)")
    eq("order 4: 71.250.000", so["subtotal"], 71_250_000)


def deliver(api, day, key, lines, label, by="hendra"):
    dn = make(CTX[by], "delivery_note", {"customer_order": CTX[key], "outlet": GUDANG, "delivery_date": day, "driver": "Udin",
                                               "items": [{"item": i, "qty": q} for i, q in lines]}, label)
    cogs = sum(EXP_STOCK.take(GUDANG, i, q) for i, q in lines)
    eq(f"{label}: cost of goods at the moving average", api.get("delivery_note", dn["name"])["cogs_total"], cogs)
    books(label, api, dn["name"], {"51100": cogs, "11400": -cogs}, day)
    return dn


def invoice(api, day, key, label, want_dpp, due):
    # finance presses "Buat faktur" on the submitted order (the button is all finance may do on an order), checks the
    # draft and submits it
    st, r = CTX["lina"].action("customer_order", CTX[key], "make_invoice")
    name = ((r or {}).get("open") or {}).get("name")
    must(f"{label}: finance drafts it from the order (make_invoice)", st == 200 and name, (st, r))
    inv = submit(CTX["lina"], "sales_invoice", name, label)
    eq(f"{label}: DPP, PPN, total, due date", (inv["dpp"], inv["ppn"], inv["grand_total"], inv["due_date"], inv["salesman"]),
       (want_dpp, ppn(want_dpp), want_dpp + ppn(want_dpp), due, "USR-004"))
    # PP 55: the invoice's revenue books its 0,5% PPh final like a cashier receipt does
    pph = pph_final_of(want_dpp)
    books(label, api, inv["name"], {"11300": want_dpp + ppn(want_dpp), "41100": -want_dpp, "21200": -ppn(want_dpp), "69100": pph, "21310": -pph}, day)
    pp55(want_dpp, pph)
    return inv


def deliver_one(api, day):
    deliver(api, day, "so1", [(BARAS, 120), (MI, 200)], "delivery 1")
    CTX["inv1"] = invoice(api, day, "so1", "invoice 1", 63_800_000, "2026-11-18")["name"]


def deliver_two(api, day):
    # Asep takes his own customer's order out on the van and records the delivery himself
    deliver(api, day, "so2", [(MINYAK_G, 200), (GULA, 60)], "delivery 2 (recorded by Asep, the salesman)", by="asep")


def invoice_two(api, day):
    CTX["inv2"] = invoice(api, day, "so2", "invoice 2", 85_600_000, "2026-12-09")["name"]


def deliver_three(api, day):
    deliver(api, day, "so3", [(BARAS, 250), (GULA, 40)], "delivery 3 (20 sacks of sugar to follow)")
    CTX["inv3"] = invoice(api, day, "so3", "invoice 3 (what was delivered)", 85_000_000 + 30_400_000, "2026-12-01")["name"]
    ful = api.get("order_fulfilment", api.get("customer_order", CTX["so3"]).get("fulfilment") or "x") or {}
    eq("order 3: 20 sacks of sugar still to deliver", [(i["item"], i["ordered_qty"], i["delivered_qty"]) for i in ful.get("items", [])],
       [(BARAS, 250, 250), (GULA, 60, 40)])


def deliver_four(api, day):
    CTX["dn4"] = deliver(api, day, "so4", [(MINYAK_G, 100), (MI, 150), (BARAS, 100)], "delivery 4")["name"]
    CTX["inv4"] = invoice(api, day, "so4", "invoice 4", 71_250_000, "2026-12-24")["name"]


def collect(api, day, customer, inv, amount, label):
    p = make(CTX["lina"], "payment", {"direction": "receive", "customer": customer, "payment_date": day, "method": "transfer", "reference": f"BCA {inv}",
                                      "amount": amount, "allocations": [{"sales_invoice": inv, "amount": amount}]}, label)
    books(label, api, p["name"], {"11200": amount, "11300": -amount}, day)
    CTX.setdefault("paid_in", []).append((day, p["name"], amount))
    return p


def collect_opening(api, day):
    collect(api, day, BAROKAH, CTX["inv0"], 11_100_000, "Warung Barokah pays the old invoice")
    eq("the old invoice is settled", api.get("sales_invoice", CTX["inv0"])["outstanding"], 0)


def collect_one(api, day):
    collect(api, day, BAROKAH, CTX["inv1"], 70_818_000, "Warung Barokah pays invoice 1")


def collect_three(api, day):
    collect(api, day, BAROKAH, CTX["inv3"], 60_000_000, "Warung Barokah pays 60.000.000 of invoice 3")
    eq("invoice 3: 68.094.000 left", api.get("sales_invoice", CTX["inv3"])["outstanding"], 68_094_000)


def transfer_to_shop(api, day):
    t = make(CTX["hendra"], "stock_transfer", {"from_outlet": GUDANG, "to_outlet": TOKO, "transfer_date": day,
                                               "items": [{"item": MINYAK_G, "qty": 100}, {"item": MI, "qty": 100}]}, "transfer to the shop")
    CTX["trf"] = t
    v = EXP_STOCK.take(GUDANG, MINYAK_G, 100) + EXP_STOCK.take(GUDANG, MI, 100)
    CTX["trf_value"] = v
    eq("transfer: 28.000.000 in transit", v, 28_000_000)
    books("transfer out", api, t["name"], {"11410": v, "11400": -v}, day)


def receive_transfer(api, day):
    t = CTX["trf"]
    r = make(CTX["hendra"], "stock_transfer_receipt", {"stock_transfer": t["name"], "outlet": TOKO, "received_on": day,
                                                       "items": [{"item": MINYAK_G, "qty": 100}, {"item": MI, "qty": 100}]}, "the shop receives the transfer")
    EXP_STOCK.put(TOKO, MINYAK_G, 100, 18_000_000)
    EXP_STOCK.put(TOKO, MI, 100, 10_000_000)
    books("transfer in", api, r["name"], {"11400": CTX["trf_value"], "11410": -CTX["trf_value"]}, day)
    eq("transfer received", api.get("stock_transfer", t["name"]).get("state"), "received")


QRIS_MDR_PERMILLE = 7   # the acquirer's fee (MDR) of a small business's QRIS: 0,7% (Bank Indonesia); a micro business pays 0,3%


def pos_day(n, receipts, cash_diff, qris=()):
    """Ayu's day at the shop's cashier: float 500.000, receipts paid in cash (the ones whose index is in qris: paid with
    QRIS), then the count (cash_diff: counted minus expected). The close takes the cash to Kas and the QRIS to Bank at its
    full amount; the acquirer credits it a working day later, net of its fee (qris_settle)."""
    def run(api, day):
        ayu = CTX["ayu"]
        st, s = ayu.create("pos_shift", {"outlet": TOKO, "opening_cash": 500_000})
        must(f"cashier day {n}: Ayu opens the shift", st == 201, (st, s))
        shift = rec(s)["name"]
        total, cash_t, qris_t = 0, 0, 0
        for k, lines in enumerate(receipts):
            g = sum(RETAIL[i] * q for i, q in lines)
            body = {"shift": shift, "items": [{"item": i, "qty": q} for i, q in lines]}
            if k in qris:
                body["payments"] = [{"method": "qris", "amount": g, "ref": f"QR-{day[5:7]}{day[8:]}-{k + 1}"}]
            st, d = ayu.create("pos_sale", body)
            must(f"cashier day {n}: receipt drafted", st == 201, (st, d))
            r = submit(ayu, "pos_sale", rec(d)["name"], f"cashier day {n}: receipt {rec(d)['name']}", {})
            c = sum(EXP_STOCK.take(TOKO, i, q) for i, q in lines)
            eq(f"cashier day {n}: receipt total, paid by, PPN inside, PPh final, date", (r["grand_total"], r["method"], r["ppn_in_sales"], r["pph_final"], r["date"]),
               (g, "qris" if k in qris else "cash", ppn_inside(g), pph_final(g), day))
            books(f"cashier day {n}: receipt", api, r["name"], {"11150": g, "41100": -(g - ppn_inside(g)), "21200": -ppn_inside(g),
                                                                 "69100": pph_final(g), "21310": -pph_final(g), "51100": c, "11400": -c}, day)
            pp55(g - ppn_inside(g), pph_final(g))
            total += g
            if k in qris:
                qris_t += g
            else:
                cash_t += g
        counted = 500_000 + cash_t + cash_diff
        c = make(ayu, "pos_shift_close", {"shift": shift, "counted_cash": counted, "closing_note": f"Hari {n}"}, f"cashier day {n}: shift closed")
        books(f"cashier day {n}: close ({cash_t:,} cash, {qris_t:,} QRIS, difference {cash_diff:,})", api, c["name"],
              {"11100": cash_t + cash_diff, "11200": qris_t, "11150": -total, "61300": -cash_diff}, day)
        CTX.setdefault("pos_total", 0)
        CTX["pos_total"] += total
        CTX[f"close{n}"] = (c["name"], qris_t)
        CTX[f"shift{n}"] = shift
    run.__name__ = f"pos_day_{n}"
    return run


def qris_settle(n):
    """A working day after cashier day n the acquirer credits its QRIS to the bank, less the fee: finance records the
    settlement (Pencairan QRIS) against the shift close, which books the fee; the statement line is booked against it."""
    def run(api, day):
        close, gross = CTX[f"close{n}"]
        mdr = oracle.rnd(oracle.Decimal(gross) * QRIS_MDR_PERMILLE / 1000)
        st = make(CTX["lina"], "qris_settlement", {"settlement_date": day, "received": gross - mdr, "reference": f"STL-TKO-{day}",
                                                   "closes": [{"shift_close": close}]}, f"QRIS of cashier day {n} settled")
        eq(f"QRIS of cashier day {n}: {gross:,} less MDR 0,7% {mdr:,}", (st["gross"], st["received"], st["mdr"], st["mdr_permille"]), (gross, gross - mdr, mdr, 7))
        books(f"QRIS settlement of cashier day {n} (fee)", api, st["name"], {"61200": mdr, "11200": -mdr}, day)
        CTX.setdefault("qris_in", []).append((day, st["name"], gross - mdr))
        CTX["qris_mdr"] = CTX.get("qris_mdr", 0) + mdr
        if not CTX.get("qris_twice_checked"):
            CTX["qris_twice_checked"] = True
            st2, r = CTX["lina"].create("qris_settlement", {"settlement_date": day, "received": gross - mdr, "closes": [{"shift_close": close}]})
            st2, r = CTX["lina"].verb("qris_settlement", rec(r).get("name", "x"), "submit", {"force": True}) if st2 == 201 else (st2, r)
            check(f"QRIS of cashier day {n}: the same close cannot be settled twice", st2 in (409, 422), (st2, str(r)[:300]))
    run.__name__ = f"qris_settle_{n}"
    return run


def cash(api, day, purpose, amount, label, account, **extra):
    """Kas dan bank lain-lain: one money movement with no invoice or bill behind it."""
    e = make(CTX["lina"], "cash_entry", dict({"entry_date": day, "purpose": purpose, "amount": amount, "reference": label[:30]}, **extra), label)
    return e


def bpjs_october(api, day):
    e = cash(api, day, "pay_bpjs", 2_100_000, "October BPJS paid", "21600", tax_period="2026-10")
    books("October BPJS", api, e["name"], {"21600": 2_100_000, "11200": -2_100_000}, day)
    CTX.setdefault("entries", []).append((day, e["name"], -2_100_000))


def taxes_october(api, day):
    for purpose, amount, acc, label in (("pay_pph21", 450_000, "21320", "October PPh 21 deposited"), ("pay_pph_final", 150_000, "21310", "October PPh final deposited")):
        e = cash(api, day, purpose, amount, label, acc, tax_period="2026-10")
        books(label, api, e["name"], {acc: amount, "11200": -amount}, day)
        CTX.setdefault("entries", []).append((day, e["name"], -amount))


def ppn_october(api, day):
    e = cash(api, day, "pay_ppn", 3_300_000, "October PPN kurang bayar deposited", "21200", tax_period="2026-10")
    books("October PPN", api, e["name"], {"21200": 3_300_000, "11200": -3_300_000}, day)
    CTX.setdefault("entries", []).append((day, e["name"], -3_300_000))


def cash_to_bank(amount):
    def run(api, day):
        e = make(CTX["lina"], "cash_entry", {"entry_date": day, "purpose": "to_bank", "cash_account": "11100", "amount": amount}, f"cash {amount:,} taken to the bank")
        books(f"cash {amount:,} to the bank", api, e["name"], {"11200": amount, "11100": -amount}, day)
        CTX.setdefault("entries", []).append((day, e["name"], amount))
    run.__name__ = f"cash_to_bank_{amount}"
    return run


def bank_charges(api, day):
    e = cash(api, day, "bank_fee", 25_000, "bank admin fee", "61200")
    books("bank admin fee", api, e["name"], {"61200": 25_000, "11200": -25_000}, day)
    CTX.setdefault("entries", []).append((day, e["name"], -25_000))
    e = cash(api, day, "interest_in", 37_500, "bank interest", "49100")
    books("bank interest", api, e["name"], {"11200": 37_500, "49100": -37_500}, day)
    CTX.setdefault("entries", []).append((day, e["name"], 37_500))


RENT, RENT_PPH42 = 7_500_000, 750_000


def rent(api, day):
    """November's rent of the two shophouses (warehouse and shop) to their owner, a private person: the business
    withholds PPh 4(2) final 10% (rent of a building, object 28-403-01) and pays the owner the net."""
    b = make(api, "vendor_bill", {"vendor": PEMILIK, "bill_no": "SEWA-2026-11", "bill_date": day, "posting": "expense", "expense_account": "61400",
                                  "pph42_amount": RENT_PPH42, "items": [{"item": SEWA, "description": "Sewa ruko gudang dan toko November 2026", "qty": 1, "rate": RENT}]},
             "rent bill", sub=False)
    eq("rent bill: PPh 4(2) 10% of 7.500.000 withheld on 28-403-01, the owner is owed 6.750.000",
       (b["pph42_object_code"], b["pph42_rate"], b["pph42_base"], b["pph42_amount"], b["amount_due"]), ("28-403-01", 10, RENT, RENT_PPH42, RENT - RENT_PPH42))
    b = submit(CTX["lina"], "vendor_bill", b["name"], "rent bill: finance submits")
    CTX["rent_bill"] = b["name"]
    books("rent bill", api, b["name"], {"61400": RENT, "21100": -(RENT - RENT_PPH42), "21340": -RENT_PPH42}, day)
    pay(api, day, PEMILIK, b["name"], RENT - RENT_PPH42, "rent paid net of PPh 4(2)")


def pph42_november(api, day):
    """The PPh 4(2) withheld from November's rent, deposited with Kas dan bank lain-lain (before the 15th of December)."""
    st, rows, tot = report_rows(CTX["lina"], "pph_dipotong", dari="2026-11-01", sampai="2026-11-30")
    eq("PPh yang dipotong in November: the rent bill's PPh 4(2) only",
       (st, [(r["tagihan"], r["jenis"], r["kode_objek"], r["dasar"], r["pph"]) for r in rows], tot.get("pph")),
       (200, [(CTX["rent_bill"], "pph42", "28-403-01", RENT, RENT_PPH42)], RENT_PPH42))
    e = cash(api, day, "pay_pph42", RENT_PPH42, "November PPh 4(2) deposited", "21340", tax_period="2026-11")
    eq("Setor PPh 4(2) books Utang PPh 4(2) (2-1340)", e["account"], "21340")
    books("November PPh 4(2) deposited", api, e["name"], {"21340": RENT_PPH42, "11200": -RENT_PPH42}, day)
    CTX.setdefault("entries", []).append((day, e["name"], -RENT_PPH42))


def electricity(api, day):
    """October's electricity and water of the warehouse and the shop, billed in November and paid the same day."""
    b = make(api, "vendor_bill", {"vendor": UTILITAS, "bill_no": "REK-2026-10", "bill_date": day, "posting": "expense", "expense_account": "61500",
                                  "items": [{"item": LISTRIK, "description": "Listrik dan air Oktober", "qty": 1, "rate": 1_800_000}]}, "electricity bill", sub=False)
    b = submit(CTX["lina"], "vendor_bill", b["name"], "electricity bill: finance submits")
    books("electricity bill", api, b["name"], {"61500": 1_800_000, "21100": -1_800_000}, day)
    pay(api, day, UTILITAS, b["name"], 1_800_000, "electricity paid")


def freezer(api, day):
    lina = CTX["lina"]
    b = make(api, "vendor_bill", {"vendor": PENDINGIN, "bill_no": "CP-118", "bill_date": day, "posting": "asset",
                                            "items": [{"item": FREEZER, "description": "Freezer box 300 liter", "qty": 1, "rate": 9_000_000}]}, "freezer bill", sub=False)
    b = submit(lina, "vendor_bill", b["name"], "freezer bill: finance submits")
    CTX["bill_freezer"] = b["name"]
    books("freezer bill (Aset tetap)", api, b["name"], {"12100": 9_000_000, "11500": 990_000, "21100": -9_990_000}, day)
    drafts = lina.find("fixed_asset", f"vendor_bill == '{b['name']}'")
    must("freezer: one draft asset from the bill", len(drafts) == 1, drafts)
    cat = make(lina, "asset_category", {"category_name": "Peralatan toko", "useful_life_months": 48, "fiscal_group": "kelompok_1"}, "asset category Peralatan toko", sub=False)
    st, r = lina.patch("fixed_asset", drafts[0]["name"], {"category": cat["name"], "useful_life_months": 48, "outlet": TOKO})
    a = submit(lina, "fixed_asset", drafts[0]["name"], "freezer: finance completes the asset")
    eq("freezer: 9.000.000 over 48 months, from December", (a["cost"], a["monthly_depreciation"], a["depreciation_start"]), (9_000_000, 187_500, "2026-12-01"))
    eq("an asset from a bill posts no journal of its own", gl(api, a["name"]), {})
    pay(api, day, PENDINGIN, b["name"], 9_990_000, "freezer paid")


def stock_count(api, day):
    c = make(CTX["hendra"], "stock_count", {"outlet": TOKO, "count_date": day, "items": [{"item": MINYAK_G, "counted_qty": 63}, {"item": MI, "counted_qty": 122}]},
             "stock count at the shop")
    rows = {i["item"]: (i["system_qty"], i["difference"]) for i in api.get("stock_count", c["name"])["items"]}
    eq("stock count: one carton of oil missing, noodles right", rows, {MINYAK_G: (64, -1), MI: (122, 0)})
    loss = EXP_STOCK.take(TOKO, MINYAK_G, 1)
    books("stock count", api, c["name"], {"11400": -loss, "51200": loss}, day)


def damage(api, day):
    a = make(CTX["hendra"], "stock_adjustment", {"outlet": GUDANG, "adjustment_date": day, "reason": "damage", "notes": "Karung sobek",
                                                 "items": [{"item": GULA, "qty": 1}]}, "a torn sack of sugar written off")
    loss = EXP_STOCK.take(GUDANG, GULA, 1)
    books("write-off", api, a["name"], {"11400": -loss, "51200": loss}, day)


def expense_claim(api, day):
    hendra, lina = CTX["hendra"], CTX["lina"]
    st, cats = 200, lina.find("expense_category", "true")
    fuel = next((c for c in cats if c.get("expense_account") == "61600"), None)
    if fuel is None:
        fuel = make(api, "expense_category", {"category_name": "Bensin dan tol", "expense_account": "61600", "needs_receipt": False}, "expense category fuel", sub=False)
    cl = make(hendra, "expense_claim", {"category": fuel["name"], "amount": 250_000, "description": "Bensin antar pesanan", "pay_with": "cash", "outlet": GUDANG},
              "Hendra's fuel claim")
    books("fuel claim", api, cl["name"], {"61600": 250_000, "21510": -250_000}, day)
    p = make(lina, "claim_payment", {"claim": cl["name"], "payment_date": day, "method": "cash"}, "fuel claim paid in cash")
    books("fuel claim paid", api, p["name"], {"21510": 250_000, "11100": -250_000}, day)


def attendance(api, day):
    """Hendra (warehouse staff) and Asep (the salesman, who leaves from the warehouse) clock in at the warehouse, Ayu at
    the shop, every working day (Ayu 25 minutes late on the 12th)."""
    for key, outlet, t_in, t_out in (("hendra", GUDANG, "06:58", "16:05"), ("asep", GUDANG, "06:55", "16:10"),
                                     ("ayu", TOKO, "08:25" if day == "2026-11-12" else "07:57", "17:02")):
        st, r = clock(CTX[key], day, outlet, t_in, t_out)
        must(f"{day}: {key} clocks a day at {outlet}", st == 200 and rec(r).get("docstatus") == 1, (st, str(r)[:400]))


def payroll(api, day):
    """1 December: the owner submits November's attendance, finance fills the run from it, checks every slip against
    the oracle, submits them and closes the run (its journal dated 30 November); the salaries go out by transfer."""
    lina, hendra = CTX["lina"], CTX["hendra"]
    per = make(api, "attendance_period", {"period_from": "2026-11-01", "period_to": "2026-11-30"}, "November attendance")
    sums = {s["employee"]: s for s in api.find("attendance_summary", f"attendance_period == '{per['name']}'")}
    eq("attendance: Hendra, Asep and Ayu each present all 25 working days; Ayu 15 minutes late (25 less the 10-minute grace)",
       {u: (s["days_present"], s["late_min_total"]) for u, s in sums.items()}, {"USR-002": (25, 0), "USR-003": (25, 15), "USR-004": (25, 0)})
    st, run = lina.create("payroll_run", dict(RUN, period_from="2026-11-01", period_to="2026-11-30", tax_year=2026, tax_month=11, pay_date="2026-12-01"))
    must("finance opens the November run", st == 201, (st, run))
    R = rec(run)["name"]
    eq("the run books the staff as Beban gaji kantor", rec(run).get("wage_account"), "61100")
    st, r = lina.patch("payroll_run", R, {"fill_from_attendance": True})
    slips = {s["employee"]: s for s in lina.find("payslip", f"payroll_run == '{R}'")}
    must("a draft slip per employee (Lina, exempt, without attendance)", sorted(slips) == ["USR-001", "USR-002", "USR-003", "USR-004"], sorted(slips))
    o = {"umk": RUN["umk"], "jkk": RUN["jkk_rate"], "jp_cap": RUN["jp_wage_cap"], "kes_cap": RUN["kes_wage_cap"], "workdays": 6}
    want = {}
    fields = ["base_pay", "allowance_pay", "cash_gross", "bpjs_base", "jkk", "jkm", "jht_employer", "jht_employee", "jp_employer", "jp_employee",
              "kes_employer", "kes_employee", "gross_taxable", "pph21", "net_pay", "employer_cost"]
    okey = {"base_pay": "base", "allowance_pay": "allowance", "jht_employer": "jht_er", "jht_employee": "jht_ee", "jp_employer": "jp_er",
            "jp_employee": "jp_ee", "kes_employer": "kes_er", "kes_employee": "kes_ee"}
    for u, s in slips.items():
        basis, salary, allow, ptkp = PROFILES[u]
        w = oracle.slip({"pay_basis": basis, "monthly_salary": salary, "fixed_allowance": allow, "day_rate": 0, "ptkp": ptkp, "jp": True,
                         "days": s.get("days", 0), "late_min": s.get("late_min_total", 0), "employment": "permanent"}, o)
        want[u] = w
        eq(f"slip {u}: every amount equals the payroll oracle", {f: s.get(f) for f in fields}, {f: w[okey.get(f, f)] for f in fields})
    # by hand, Lina: 7.500.000 gross; BPJS base 7.500.000; PPh 21 TER B (K/1) on 7.500.000 + JKK 18.000 + JKM 22.500 + Kes 300.000
    eq("by hand: Lina's JKK 18.000, JKM 22.500, JHT 2% 150.000, JP 1% 75.000, Kesehatan 1% 75.000, PPh 21 1% of 7.840.500 = 78.405",
       tuple(slips["USR-001"].get(f) for f in ("jkk", "jkm", "jht_employee", "jp_employee", "kes_employee", "gross_taxable", "pph21")),
       (18_000, 22_500, 150_000, 75_000, 75_000, 7_840_500, 78_405))
    for u, s in slips.items():
        submit(lina, "payslip", s["name"], f"slip {u}")
    c = make(lina, "payroll_close", {"payroll_run": R}, "the November run closed")
    tot = {k: sum(w[k] for w in want.values()) for k in ("employer_cost", "net_pay", "pph21", "employer_bpjs", "cash_gross")}
    ee_bpjs = sum(w["jht_ee"] + w["jp_ee"] + w["kes_ee"] for w in want.values())
    books("payroll close (dated 30 November)", api, c["name"], {"61100": tot["employer_cost"], "21500": -tot["net_pay"], "21320": -tot["pph21"],
                                                                "21600": -(tot["employer_bpjs"] + ee_bpjs)}, "2026-11-30")
    eq("the close is dated on the period's last day", {x["posting_date"] for x in api.find("gl_entry", f"voucher == '{c['name']}'")}, {"2026-11-30"})
    CTX["payroll"] = dict(tot, ee_bpjs=ee_bpjs, run=R)
    # the salaries go out on 1 December: one bulk transfer of the net pay (December's bank statement)
    e = make(lina, "cash_entry", {"entry_date": day, "purpose": "pay_wages", "payroll_run": R, "amount": tot["net_pay"], "reference": "Gaji 2026-11"}, "salaries transferred")
    books("salaries transferred (December)", api, e["name"], {"21500": tot["net_pay"], "11200": -tot["net_pay"]}, day)
    flt = f"payroll_run == '{R}' && docstatus == 1 && bank_account != '' && net_pay > 0"
    st, body, ctype = lina.html(f"/api/v1/export/r/payslip?filter={Api.q(flt)}&columns=bank_account,account_holder,net_pay&sort=account_holder")
    rows = list(csv.reader(io.StringIO(body.lstrip("﻿"))))[1:] if st == 200 else []
    eq("the transfer list for the bank: four accounts, the run's net pay", (st, len([x for x in rows if x]), sum(int(x[2]) for x in rows if x)), (200, 4, tot["net_pay"]))


def depreciation(api, day):
    lina = CTX["lina"]
    run = make(lina, "depreciation_run", {"period": "2026-11-01"}, "November depreciation")
    eq("November depreciation: the van only (the freezer starts in December), dated 30 November",
       ([(l["asset"], l["amount"]) for l in run["lines"]], run["posting_date"]), ([(CTX["van"], 1_875_000)], "2026-11-30"))
    books("November depreciation", api, run["name"], {"61950": 1_875_000, "12900": -1_875_000}, "2026-11-30")


def bank_statement(api, day):
    """2 December: finance imports November's statement from the bank (CSV) and books every line against what is already
    on the books (payments in and out, Kas dan bank lain-lain); the reconciliation at 30 November comes out at 0."""
    lina = CTX["lina"]
    moves = sorted(CTX["paid_in"] + [(d, n, -a) for d, n, a in CTX["paid_out"]] + CTX["entries"] + CTX.get("qris_in", []))
    moves = [m for m in moves if m[0] <= "2026-11-30"]
    bal, rows, per_day, keys = 150_000_000, ["Rekening,Tanggal,Urutan,Keterangan,Masuk,Keluar,Saldo"], defaultdict(int), []
    for d, name, amt in moves:
        bal += amt
        per_day[d] += 1
        dd = f"{d[8:10]}/{d[5:7]}/{d[:4]}"
        rows.append(f'0123456789,{dd},{per_day[d]},"{"CR" if amt > 0 else "DB"} {name}",{max(amt, 0)},{max(-amt, 0)},{bal}')
        keys.append((d, per_day[d], name, amt))
    CTX["statement_close"] = bal
    st, pv = lina.upload("/api/v1/imports/bank_statement_csv", {}, "mutasi-2026-11.csv", ("\n".join(rows) + "\n").encode())
    must("November statement previewed", st == 200 and pv.get("id"), (st, pv))
    st, cm = lina.call("POST", f"/api/v1/imports/bank_statement_csv/{pv['id']}/commit")
    must(f"November statement imported ({len(keys)} lines)", st == 200 and len(cm.get("records") or []) == len(keys), (st, cm))
    lines = {(x["date"], x["seq"]): x for x in lina.find("bank_transaction", "date <= '2026-11-30'")}
    bad = []
    for d, seq, name, amt in keys:
        ln = lines.get((d, seq))
        field = "booked_entry" if name.startswith("KBL") else ("booked_qris" if name.startswith("QRS") else "booked_payment")
        st, r = lina.patch("bank_transaction", ln["name"], {field: name, "status": "confirmed", "suggested_invoice": ""})
        got = lina.get("bank_transaction", ln["name"])
        if st != 200 or got.get("status") != "booked":
            bad.append((d, seq, name, amt, st, str(r)[:300]))
    check(f"every statement line booked against its payment, cash entry or QRIS settlement (money in and out, {len(keys)} lines)", not bad, bad[:4])
    st, rows_, tot = report_rows(lina, "rekonsiliasi_bank", per_tanggal="2026-11-30")
    must("report rekonsiliasi_bank runs", st == 200, (st, rows_))
    close30, qris30 = CTX["qris_dec"]
    eq("bank reconciliation at 30 November: the statement balance, the QRIS of 30 November's close still on its way (credited 1 "
       "December), Bank in the books, difference 0",
       [(r["urut"], r["dokumen"], r["jumlah"]) for r in rows_], [(1, "", bal), (3, close30, qris30), (4, "", EXP.acc_nov["11200"]), (5, "", 0)])


def tax_period(api, day):
    """2 December: the PPN recap and the Coretax faktur file of November."""
    lina = CTX["lina"]
    tp = make(lina, "tax_period", {"year": "2026", "month": "11"}, "tax period 2026-11", sub=False)
    eq("tax period: the business's NPWP and NITKU", (tp["seller_tin"], tp["seller_nitku"]), ("0000000000000012", "0000000000000012000000"))
    st, body, ct = lina.print_html("tax_period", tp["name"], "rekap_ppn")
    invs = [CTX["inv1"], CTX["inv2"], CTX["inv3"], CTX["inv4"]]
    check("rekap PPN lists the four invoices of November and not the old one", st == 200 and all(f'data-invoice="{i}"' in body for i in invs)
          and f'data-invoice="{CTX["inv0"]}"' not in body, (st, body[:300]))
    want_ppn = sum(ppn(x) for x in (63_800_000, 85_600_000, 115_400_000, 71_250_000))
    check(f"rekap PPN: PPN keluaran of the invoices {want_ppn:,}", f"{want_ppn:,}".replace(",", ".") in body, body[-1500:])
    st, xml, ct = lina.html(f"/api/v1/r/tax_period/{Api.q(tp['name'])}/print?format=coretax_faktur")
    check("Coretax XML: four faktur keluaran, the buyers' and the seller's tax ids", st == 200 and xml.count("<TaxInvoice>") == 4
          and "0000000000000012" in xml, (st, ct, xml[:400]))
    # the withholding slip (BPPU) of the rent's PPh 4(2), to the owner's NIK
    st, xml, ct = lina.html(f"/api/v1/r/tax_period/{Api.q(tp['name'])}/print?format=coretax_bupot")
    check("Coretax BPPU: one slip, the rent's PPh 4(2) (28-403-01, base 7.500.000 at 10%) to the owner's NIK",
          st == 200 and xml.count("<Bpu>") == 1 and "<TaxObjectCode>28-403-01</TaxObjectCode>" in xml and "<TaxBase>7500000</TaxBase>" in xml
          and "<Rate>10</Rate>" in xml and "<CounterpartTin>9999320000000301</CounterpartTin>" in xml
          and "<DocumentNumber>SEWA-2026-11</DocumentNumber>" in xml, (st, ct, xml[:1500]))


def ppn_month(api, day):
    """2 December: the PPN of November for the SPT Masa PPN: the input VAT bill by bill, and the return's figures from
    the books (output of the invoices and of the shop's receipts, input of the bills, what is left to pay)."""
    lina = CTX["lina"]
    st, rows, tot = report_rows(lina, "ppn_masukan", dari="2026-11-01", sampai="2026-11-30")
    eq("Rekap PPN masukan of November: the two principals' bills and the freezer's, with their NPWP (the opening bill has none)",
       (st, [(r["tagihan"], r["npwp"], r["dpp"], r["ppn"]) for r in rows], tot.get("dpp"), tot.get("ppn")),
       (200, [(CTX["bill1"], "0000000000000101", 190_000_000, 20_900_000), (CTX["bill2"], "0000000000000102", 57_000_000, 6_270_000),
              (CTX["bill_freezer"], "0000000000000104", 9_000_000, 990_000)], 256_000_000, 28_160_000))
    st, rows, tot = report_rows(lina, "rekap_spt_ppn", dari="2026-11-01", sampai="2026-11-30")
    out_inv = sum(ppn(x) for x in (63_800_000, 85_600_000, 115_400_000, 71_250_000))
    out_retail = 25 * (ppn_inside(1_554_000) + ppn_inside(843_600))
    eq("Rekap SPT Masa PPN of November: output 36.965.500 (invoices) + 5.940.000 (the shop's receipts, digunggung), input "
       "28.160.000, kurang bayar 14.745.500", (st, [(r["urut"], r["jumlah"]) for r in rows]),
       (200, [(1, out_inv), (2, out_retail), (3, 0), (4, out_inv + out_retail), (5, 28_160_000), (6, 0), (7, 28_160_000),
              (8, out_inv + out_retail - 28_160_000)]))
    eq("the return's figures by hand", (out_inv, out_retail, out_inv + out_retail - 28_160_000), (36_965_500, 5_940_000, 14_745_500))
    CTX["ppn_nov"] = (out_inv + out_retail, 28_160_000)


def pph_final_month(api, day):
    """2 December: the PPh final of November (PP 55) from the report, which finance deposits by the 15th."""
    lina = CTX["lina"]
    st, rows, tot = report_rows(lina, "pph_final_pp55", dari="2026-11-01", sampai="2026-11-30")
    eq("PPh final per bulan: November's turnover of receipts and invoices, its 0,5% booked, under the Rp 4,8 miliar limit",
       (st, [(r["bulan"], r["omzet"], r["pph_final"], r["omzet_tahun_berjalan"], r["batas"], r["lewat_batas"]) for r in rows]),
       (200, [("2026-11", CTX["pp55_omzet"], CTX["pp55_pph"], CTX["pp55_omzet"], 4_800_000_000, "")]))
    eq("PPh final of November = what Utang PPh final (2-1310) gained in November", CTX["pp55_pph"],
       -sum(x["amount"] for x in api.find("gl_entry", "account == '21310' && posting_date >= '2026-11-01' && posting_date <= '2026-11-30' && amount < 0")))
    CTX["pph_final_nov"] = CTX["pp55_pph"]


def close_month(api, day):
    """2 December: the closing reports of November against the hand books, then Tutup buku up to 30 November."""
    lina = CTX["lina"]
    want = EXP
    # trial balance
    st, rows, tot = report_rows(lina, "neraca_saldo", dari="2026-11-01", sampai="2026-11-30")
    must("report neraca_saldo runs", st == 200 and rows, (st, rows))
    eq("trial balance: debits = credits, closing debit balances = closing credit balances", (tot.get("debit"), tot.get("saldo_debit")),
       (tot.get("kredit"), tot.get("saldo_kredit")))
    eq("trial balance: every account's balance at 30 November equals the hand books",
       {r["akun"]: r["saldo_akhir"] for r in rows if r["saldo_akhir"]}, {a: v for a, v in want.at_nov().items() if v})
    # profit and loss and balance sheet
    st, rep = lina.create("financial_report", {"period_from": "2026-11-01", "period_to": "2026-11-30"})
    rep = rec(rep)
    must("Laporan keuangan November computed", st == 201 and rep.get("computed_at"), (st, rep))
    pl = want.pl_nov
    revenue = -pl["41100"]
    cogs = pl["51100"]
    opex = sum(v for a, v in pl.items() if a.startswith("61"))
    other = -sum(v for a, v in pl.items() if a.startswith("49"))
    taxx = pl["69100"]
    net = -sum(pl.values())
    eq("P&L November: revenue, HPP, stock loss, operating expenses, other income, tax, net profit",
       tuple(rep.get(f) for f in ("revenue", "cogs", "stock_loss", "direct_labour", "operating_expenses", "other_income", "tax_expense", "net_profit")),
       (revenue, cogs, pl["51200"], 0, opex, other, taxx, net))
    # the same month added up by hand from the documents above (cashier receipts net of their PPN inside)
    eq("by hand: revenue 390.050.000 (invoices 336.050.000 + cashier 59.940.000 less PPN 5.940.000), HPP 347.600.000 (deliveries "
       "300.600.000 + cashier 47.000.000), stock loss 880.000, PPh final 1.950.250 (invoices 1.680.250 + receipts 270.000), interest 37.500",
       tuple(rep.get(f) for f in ("revenue", "cogs", "stock_loss", "tax_expense", "other_income")), (390_050_000, 347_600_000, 880_000, 1_950_250, 37_500))
    eq("by hand: operating expenses = salaries (employer cost 24.483.520) + rent 7.500.000 + electricity 1.800.000 + depreciation 1.875.000 "
       "+ fuel 250.000 + bank fee 25.000 + cash short 5.000 + QRIS fees (MDR, 24 settlements x 5.905) 141.720",
       (CTX["payroll"]["employer_cost"], rep.get("operating_expenses")), (24_483_520, 24_483_520 + 11_596_720))
    eq("a modest profit: gross profit 41.570.000 (after the stock loss), net profit 3.577.010 (0,9% of revenue)",
       (rep.get("gross_profit"), rep.get("net_profit")), (41_570_000, 3_577_010))
    print(f"month one November: revenue {rep.get('net_revenue'):,} gross profit {rep.get('gross_profit'):,} net profit {rep.get('net_profit'):,} "
          f"assets {rep.get('total_assets'):,} liabilities {rep.get('total_liabilities'):,} equity {rep.get('total_equity'):,}")
    acc = want.at_nov()
    eq("balance sheet: cash and bank, receivables, inventory, fixed assets net, payables",
       tuple(rep.get(f) for f in ("cash_and_bank", "receivables", "inventory", "fixed_assets_net", "trade_payables")),
       (acc.get("11100", 0) + acc.get("11150", 0) + acc["11200"], acc["11300"], acc["11400"] + acc.get("11410", 0), acc["12100"] + acc["12900"], -acc["21100"]))
    eq("balance sheet balances, and its profit is the P&L's", (rep.get("balanced"), rep.get("difference"), rep.get("current_profit")), (True, 0, net))
    eq("total assets = liabilities + equity", rep.get("total_assets"), rep.get("total_liabilities") + rep.get("total_equity"))
    # stock valuation = the inventory account
    vals = api.find("stock_balance", "qty != 0")
    stock_value = sum(b["value"] for b in vals)
    eq("stock: every item and outlet at its moving average (hand ledger)", sorted((b["outlet"], b["item"], b["qty"], b["value"]) for b in vals),
       sorted((o, i, q, v) for (o, i), (q, v) in EXP_STOCK.q.items() if q))
    eq("stock valuation 248.320.000 = Persediaan (1-1400) at 30 November, nothing in transit", (stock_value, acc["11400"], acc.get("11410", 0)), (248_320_000, 248_320_000, 0))
    # receivables and payables aging at 30 November = their accounts
    st, ar, art = report_rows(lina, "umur_piutang", per_tanggal="2026-11-30")
    eq("receivables aging at 30 November: invoice 2, the rest of invoice 3 and invoice 4, none due yet",
       sorted((r["faktur"], r["sisa"], r["belum_jatuh_tempo"]) for r in ar),
       sorted([(CTX["inv2"], 95_016_000, 95_016_000), (CTX["inv3"], 68_094_000, 68_094_000), (CTX["inv4"], 79_087_500, 79_087_500)]))
    eq("receivables aging total 242.197.500 = Piutang usaha (1-1300)", (art.get("sisa"), acc["11300"]), (242_197_500, 242_197_500))
    st, ap, apt = report_rows(lina, "umur_utang", per_tanggal="2026-11-30")
    eq("payables aging at 30 November: the bill of PO-1 (due 5 December)", [(r["tagihan"], r["sisa"], r["belum_jatuh_tempo"]) for r in ap], [(CTX["bill1"], 210_900_000, 210_900_000)])
    eq("payables aging total = Utang usaha (2-1100)", apt.get("sisa"), -acc["21100"])
    # Tutup buku
    pc = make(lina, "period_close", {"closed_until": "2026-11-30", "notes": "Tutup buku November"}, "November closed")
    CTX["close_nov"] = pc["name"]


def after_close(api, day):
    """Nothing posts into November once it is closed; December goes on."""
    lina, hendra = CTX["lina"], CTX["hendra"]
    st, b = api.create("vendor_bill", {"vendor": UTILITAS, "bill_no": "REK-LATE", "bill_date": "2026-11-29", "posting": "expense", "expense_account": "61500",
                                          "items": [{"item": LISTRIK, "qty": 1, "rate": 100_000}]})
    st, r = lina.verb("vendor_bill", rec(b).get("name", "x"), "submit", {"force": True})
    check("a bill dated 29 November is refused after the close", st in (409, 422) and gl(api, rec(b).get("name", "x")) == {}, (st, str(r)[:300]))
    st, r = lina.verb("sales_invoice", CTX["inv2"], "cancel")
    check("a November invoice cannot be cancelled after the close", st in (409, 422) and api.get("sales_invoice", CTX["inv2"])["docstatus"] == 1, (st, str(r)[:300]))
    st, r = lina.create("cash_entry", {"entry_date": "2026-11-30", "purpose": "bank_fee", "amount": 5_000})
    st, r = lina.verb("cash_entry", rec(r).get("name", "x"), "submit") if st == 201 else (st, r)
    check("a cash entry dated 30 November is refused after the close", st in (409, 422), (st, str(r)[:300]))
    st, r = lina.create("opening_balance", {"opening_date": "2026-11-15", "cash": 1})
    st, r = lina.verb("opening_balance", rec(r).get("name", "x"), "submit") if st == 201 else (st, r)
    check("nor a second Saldo awal inside November", st in (409, 422), (st, str(r)[:300]))
    # December goes on: November's PPN settled (the input credited against the output, the rest paid), its PPh final
    # deposited, and a receipt at the shop today posts on 2 December
    out, inp = CTX["ppn_nov"]
    e = cash(api, day, "pay_ppn", out - inp, "November PPN kurang bayar deposited", "21200", tax_period="2026-11", ppn_input=inp)
    books("November PPN settled (December): output off 2-1200, input off 1-1500, the rest from the bank", api, e["name"],
          {"21200": out, "11500": -inp, "11200": -(out - inp)}, day)
    st, tb, _ = report_rows(lina, "neraca_saldo", dari="2026-12-01", sampai=day)
    led = {r["akun"]: r["saldo_akhir"] for r in tb}
    eq("after the settlement PPN keluaran (2-1200) and PPN masukan (1-1500) are both 0, in the books and by hand",
       (led.get("21200", 0), led.get("11500", 0), EXP.acc["21200"], EXP.acc["11500"]), (0, 0, 0, 0))
    e = cash(api, day, "pay_pph_final", CTX["pph_final_nov"], "November PPh final deposited", "21310", tax_period="2026-11")
    books("November PPh final deposited (December)", api, e["name"], {"21310": CTX["pph_final_nov"], "11200": -CTX["pph_final_nov"]}, day)
    before = (CTX["pp55_omzet"], CTX["pp55_pph"])
    pos_day(26, [[(MI, 1)]], 0)(api, day)
    december_return(api, day, before)
    st, rep = lina.create("financial_report", {"period_from": "2026-11-01", "period_to": "2026-11-30"})
    eq("November's profit is unchanged by December", rec(rep).get("net_profit"), -sum(EXP.pl_nov.values()))


def december_return(api, day, before):
    """2 December: Toko Sumber Rezeki sends back 2 sacks of rice of delivery 4 (invoice 4 booked its PPh final in
    November). The return gives back 0,5% of its value on its own date (accounting 1.19), in December, which is open,
    and the month's PPh final report nets it. (demo-sembako's payment has no Potong retur option, the overlay of
    demo-grosir; the credit of its value is outside this test.)"""
    lina, value = CTX["lina"], 2 * WHOLESALE[BARAS]
    unit = next(i["cogs"] for i in api.get("delivery_note", CTX["dn4"])["items"] if i["item"] == BARAS) // 100
    r = make(api, "sales_return", {"delivery_note": CTX["dn4"], "return_date": day, "reason": "damaged",
                                   "items": [{"item": BARAS, "qty": 2, "condition": "good"}]}, "December return of 2 sacks of rice")
    pph = pph_final_of(value)
    eq("the return's value before PPN and with it", (r["return_value"], r["return_total"]), (value, value + ppn(value)))
    books("December return: the rice back into stock at its delivery cost, its PPh final 0,5% given back on the return's date",
          api, r["name"], {"11400": 2 * unit, "51100": -2 * unit, "21310": pph, "69100": -pph}, day)
    eq("the PPh final given back is dated on the return", {x["posting_date"] for x in api.find("gl_entry", f"voucher == '{r['name']}' && account == '21310'")}, {day})
    st, rows, _ = report_rows(lina, "pph_final_pp55", dari="2026-12-01", sampai=day)
    omzet, rpph = CTX["pp55_omzet"] - before[0], CTX["pp55_pph"] - before[1]
    eq("PPh final per bulan, December: the receipt's turnover, its PPh final less what the return gave back",
       (st, [(x["bulan"], x["omzet"], x["pph_final"]) for x in rows]), (200, [("2026-12", omzet, rpph - pph)]))


class Device:
    """A browser paired as the shop's cashier device (rangka-os contract 0058): its rk_device cookie and the receipts
    it sends from its queue (screen.write events), as tests/day_one_offline.py drives one."""

    def __init__(self, base):
        import http.cookiejar
        import json
        self.json, self.base, self.seq = json, base, 0
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method, path, body=None, edge=False):
        h = {"Content-Type": "application/json", "Accept": "application/json"}
        if edge:
            h["Rangka-Edge-Sync"] = "v1"
        req = urllib.request.Request(self.base + path, method=method, headers=h, data=None if body is None else self.json.dumps(body).encode())
        try:
            with self.op.open(req, timeout=30) as r:
                raw = r.read()
                return r.status, (self.json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            return e.code, {"raw": e.read().decode(errors="replace")[:300]}

    def send(self, payload, actor, at):
        self.seq += 1
        ev = {"key": "k-" + secrets.token_hex(8), "kind": "screen.write", "seq": self.seq,
              "occurred_at": at.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z", "actor": str(actor), "payload": payload}
        st, r = self.call("POST", "/api/v1/edge/events", {"events": [ev]}, edge=True)
        return ((r or {}).get("results") or [{}])[0] if st == 200 else {"status": f"http_{st}", "message": str(r)}


def late_receipts(api, k):
    """3 to 5 December: the shop's cashier device sends receipts from its queue after the shift was closed (late
    receipts, rangka-os contract 0058 §10). Their QRIS reached the acquirer with the day's other QRIS, so Pencairan QRIS
    brings them in (bank_statement 1.4): one that arrived before its close's settlement goes into that settlement, the
    ones after it into the next settlement of the shop; none is counted twice. One was paid after the drawer was counted,
    so its QRIS waited in 1-1150 until its settlement moved it to Bank."""
    k.on("2026-12-03")
    ayu, lina = CTX["ayu"], CTX["lina"]
    st, r = ayu.call("PUT", "/auth/pin", {"pin": "2468"})
    must("Ayu sets her cashier PIN", st == 204, (st, r))
    st, c = api.call("POST", "/api/v1/devices/codes", {"outlet": TOKO})
    dev = Device(k.base)
    st2, info = dev.call("POST", "/auth/device/pair", {"code": (c or {}).get("code", ""), "name": "Kasir toko"})
    must("the shop's cashier device is paired", st == 201 and st2 == 201 and (info or {}).get("code"), (st, c, st2, info))
    st, staff = dev.call("GET", "/auth/device/staff")
    actor = next((x["id"] for x in (staff or []) if x.get("name") == "Ayu Contoh"), None) if st == 200 else None
    must("Ayu is on the device's staff list", actor, (st, staff))
    code, shop = info["code"], api.get("outlet", TOKO)["code"]
    pos_day(27, [[(MI, 1)]], 0, qris=(0,))(api, "2026-12-03")
    shift, (close, close_qris) = CTX["shift27"], CTX["close27"]
    closed_at = datetime.datetime.fromisoformat(api.get("pos_shift", shift)["closed_at"].replace("Z", "+00:00"))

    def late(n, qty, minutes, label):
        g = RETAIL[MI] * qty
        st, body = CTX["ayu"].call("POST", "/api/v1/compute/pos_sale", {"shift": shift, "outlet": TOKO, "date": "2026-12-03", "items": [{"item": MI, "qty": qty}],
                                                                 "payments": [{"method": "qris", "amount": g, "ref": f"QR-DEV-{n}"}]})
        body = dict({"shift": shift, "outlet": TOKO, "date": "2026-12-03", "items": [{"item": MI, "qty": qty}], "payments": [{"method": "qris", "amount": g, "ref": f"QR-DEV-{n}"}]},
                    **{f: v for f, v in ((body or {}).get("record") or {}).items() if f not in ("name", "docstatus")})
        name = f"STRK-{shop}-{code}-2612-{n:05d}"
        r = dev.send({"screen": "kasir", "model": "pos_sale", "op": "create", "submit": True, "name": name, "body": body}, actor,
                     closed_at + datetime.timedelta(minutes=minutes))
        must(f"{label}: the device's receipt {name} is accepted after the close", r.get("status") == "accepted", r)
        rows = api.find("pos_late_sale", f"sale == '{name}'")
        eq(f"{label}: tracked as a late receipt with its QRIS", [(x["kind"], x["qris_amount"], x["close_date"]) for x in rows],
           [("settled" if minutes < 0 else "after_count", g, "2026-12-03")])
        EXP_STOCK.take(TOKO, MI, qty)
        return name, rows[0]["name"], g

    a, la, ga = late(1, 2, -3, "late receipt A (paid before the count)")
    eq("late receipt A: its own journal books its QRIS to Bank on the close's date", gl(api, a).get("11200"), ga)
    # 4 December: the acquirer's credit of 3 December holds the close's QRIS and late receipt A's
    k.on("2026-12-04")
    lina = CTX["lina"]
    gross = close_qris + ga
    mdr = oracle.rnd(oracle.Decimal(gross) * QRIS_MDR_PERMILLE / 1000)
    st, r = lina.create("qris_settlement", {"settlement_date": "2026-12-04", "received": gross - mdr, "reference": "STL-TKO-2026-12-04",
                                            "closes": [{"shift_close": close}]})
    must("QRIS of 3 December: the draft takes the bank's credit", st == 201, (st, str(r)[:300]))
    sa = submit(lina, "qris_settlement", rec(r)["name"], "QRIS of 3 December settled")
    eq("QRIS of 3 December: the close and late receipt A, less MDR 0,7%", (sa["gross"], sa["mdr"], [x["late_sale"] for x in sa.get("late_sales", [])], sa["late_outlet_qris"]),
       (gross, mdr, [la], 0))
    eq("QRIS of 3 December: only the fee is booked (A's QRIS is in Bank already)", gl(api, sa["name"]), {"61200": mdr, "11200": -mdr})
    # two more receipts of 3 December arrive after that settlement: B paid before the count, C after it
    b, lb, gb = late(2, 1, -1, "late receipt B (paid before the count, arrives after the settlement)")
    c, lc, gc = late(3, 3, 4, "late receipt C (paid after the count)")
    eq("late receipt C: its QRIS waits in Kas outlet belum disetor", (gl(api, c).get("11150"), gl(api, c).get("11200")), (gc, None))
    pos_day(28, [[(MI, 1)]], 0, qris=(0,))(api, "2026-12-04")
    close28, q28 = CTX["close28"]
    # 5 December: the next settlement of the shop brings in 4 December's close and B and C, not A again
    k.on("2026-12-05")
    lina = CTX["lina"]
    gross = q28 + gb + gc
    mdr = oracle.rnd(oracle.Decimal(gross) * QRIS_MDR_PERMILLE / 1000)
    st, r = lina.create("qris_settlement", {"settlement_date": "2026-12-05", "received": gross - mdr, "reference": "STL-TKO-2026-12-05",
                                            "closes": [{"shift_close": close28}]})
    must("QRIS of 4 December: the draft takes the bank's credit", st == 201, (st, str(r)[:300]))
    sb = submit(lina, "qris_settlement", rec(r)["name"], "QRIS of 4 December settled")
    eq("QRIS of 4 December: its close, late receipts B and C (A is settled already), less MDR 0,7%",
       (sb["gross"], sb["mdr"], sorted(x["late_sale"] for x in sb.get("late_sales", [])), sb["late_outlet_qris"]), (gross, mdr, sorted([lb, lc]), gc))
    eq("QRIS of 4 December: the fee, and C's QRIS from Kas outlet belum disetor to Bank", gl(api, sb["name"]), {"61200": mdr, "11200": gc - mdr, "11150": -gc})
    held = {x["shift_close"]: x["settlement"] for x in api.find("qris_settlement_claim", f"shift_close in ['{la}', '{lb}', '{lc}']")}
    eq("each late receipt is claimed by one settlement", held, {la: sa["name"], lb: sb["name"], lc: sb["name"]})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--keep", action="store_true", help="keep the kernel and its data running after the month (Ctrl-C stops it)")
    a = ap.parse_args()
    os_dir, binary, _ = D.lib_env()
    if not has_today_flag(binary):
        print("this rangka-os has no `serve --today` (business clock) yet: the month cannot run; skipped")
        return
    state = tempfile.mkdtemp(prefix="month-one-")
    k = MonthKernel(SITE, state)
    atexit.register(k.stop)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    k.today = "2026-11-01"
    k.start()
    api = Api(k.base)
    t0 = time.time()
    try:
        setup(api, k)
        k.on("2026-11-01")
        opening(api)
        events = day_events()
        d, n = datetime.date(2026, 11, 2), 0
        while d <= datetime.date(2026, 11, 30):
            day = d.isoformat()
            if d.weekday() != 6:   # Monday to Saturday
                k.on(day)
                attendance(api, day)
                if n:   # the acquirer credits the previous working day's QRIS
                    qris_settle(n)(api, day)
                n += 1
                pos_day(n, SHOP_DAY, CASH_DIFF.get(day, 0), qris=SHOP_QRIS)(api, day)
                for ev in events.get(day, []):
                    ev(api, day)
            d += datetime.timedelta(days=1)
        # November ends: what stands at 30 November, then December's first days close it
        k.on("2026-12-01")
        qris_settle(n)(api, "2026-12-01")   # Monday 30 November's QRIS reaches the bank in December
        CTX["qris_dec"] = CTX[f"close{n}"]
        payroll(api, "2026-12-01")
        depreciation(api, "2026-12-01")
        k.on("2026-12-02")
        bank_statement(api, "2026-12-02")
        tax_period(api, "2026-12-02")
        ppn_month(api, "2026-12-02")
        pph_final_month(api, "2026-12-02")
        close_month(api, "2026-12-02")
        # rangka-connectors#27: the closed month exported for Accurate and Jurnal re-imports with the same trial balance
        accounting_export_roundtrip.run(CTX["lina"], "2026-11", D.lib_env()[2], check, eq)
        after_close(api, "2026-12-02")
        late_receipts(api, k)
    except Abort as e:
        fail("month one stopped", f"a step the rest depends on failed: {e}")
    print(f"month one: {time.time() - t0:.0f}s")
    if a.keep:
        D.report()
        print(f"\nkernel running: {k.base}/ (business clock {k.today}); Ctrl-C stops it")
        try:
            k.proc.wait()
        except KeyboardInterrupt:
            pass
    k.stop()
    _, n_gap, n_fail = D.report()
    sys.exit(1 if n_fail else 0)


if __name__ == "__main__":
    main()
