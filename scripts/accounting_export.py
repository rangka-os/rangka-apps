#!/usr/bin/env python3
"""Export one month of Rangka's books for an accountant who keeps them in Accurate Online or Mekari Jurnal
(rangka-connectors#27): the chart of accounts, the customers, vendors and items, an opening journal (each account's
balance before the month) and every journal of the month, so the trial balance in the other software equals Rangka's
Neraca saldo account by account.

    RANGKA_TOKEN=... python3 scripts/accounting_export.py --rangka https://<kernel> --month 2026-11 --out ekspor-2026-11

Reads the reports Ekspor bagan akun (ekspor_akun) and Ekspor jurnal umum (ekspor_jurnal_umum) of module accounting and
the customer, vendor and item lists, with an API token of a finance manager or head office (RANGKA_TOKEN goes only over
https, or plain http to 127.0.0.1 or localhost). Writes, under --out:

    accurate/akun.csv, jurnal_umum.csv, pelanggan.csv, pemasok.csv, barang.csv   the rows, with the field names of
        Accurate's API (glaccount/save.do, journal-voucher/save.do detailJournalVoucher, customer, vendor, item save.do)
    accurate/requests.jsonl   one {"action", "input"} per line for rangka-connectors accurate (save_account,
        save_customer, save_vendor, save_item, save_journal_voucher), in the order to send them
    jurnal/requests.jsonl     the same for rangka-connectors jurnal (create_account, create_customer, create_vendor,
        create_product, create_journal_entry)
    neraca_saldo.json         the month's trial balance worked out from the exported lines (opening, debit, credit,
        closing per account): what the other software must show after the import

Rules: money is whole rupiah; every journal adds up to 0 (refused otherwise, nothing is written); lines are kept as
booked, never netted, so debit and credit totals per account equal Neraca saldo's; journal numbers are RK<yymm>-<nnnn>
in the order of date and Rangka key (the key itself, <voucher type>:<voucher>:<post|reverse>, is the description), so
an export of a closed month gives the same numbers every time. Accounts are created with no opening balance of their
own: the opening journal, dated the last day of the month before, carries the balances.

Stdlib only. Nothing is sent to Accurate or Jurnal: the requests files are what a flow, or tests/accounting_export_check.py
against the jurnal mock, sends through the connectors.
"""
from __future__ import annotations

import argparse
import calendar
import csv
import datetime
import io
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

LOCAL = ("127.0.0.1", "localhost", "::1")
MAX_ROWS = 10000   # the kernel's query report limit (rangka-os contract 0120)


class ExportError(Exception):
    pass


# ---- reading Rangka --------------------------------------------------------------------------------------------------

def month_bounds(month: str) -> tuple[datetime.date, datetime.date]:
    try:
        y, m = (int(x) for x in month.split("-"))
        first = datetime.date(y, m, 1)
    except ValueError:
        raise ExportError(f"--month must be YYYY-MM, not {month!r}")
    return first, datetime.date(y, m, calendar.monthrange(y, m)[1])


def report(get, name: str, **params) -> tuple[list[dict], bool]:
    q = "&".join(f"p.{k}={urllib.parse.quote(str(v))}" for k, v in params.items())
    st, r = get(f"/api/v1/reports/{name}?{q}")
    if st != 200 or not isinstance(r, dict) or "rows" not in r:
        raise ExportError(f"report {name}: HTTP {st}: {str(r)[:300]}")
    cols = [c["name"] for c in r["columns"]]
    return [dict(zip(cols, row)) for row in r["rows"]], bool(r.get("truncated"))


def journal_lines(get, first: datetime.date, last: datetime.date) -> list[dict]:
    """Every line of [first, last]; a period with more lines than one report run holds is split in halves."""
    rows, truncated = report(get, "ekspor_jurnal_umum", dari=first.isoformat(), sampai=last.isoformat())
    if not truncated and len(rows) < MAX_ROWS:
        return rows
    if first == last:
        raise ExportError(f"{first}: more than {MAX_ROWS} journal lines on one day; export cannot split it further")
    mid = first + (last - first) // 2
    return journal_lines(get, first, mid) + journal_lines(get, mid + datetime.timedelta(days=1), last)


def records(get, model: str) -> list[dict]:
    st, meta = get("/api/v1/meta")
    if st != 200 or model not in (meta or {}).get("models", {}):
        return []
    out, offset = [], 0
    while True:
        st, r = get(f"/api/v1/r/{model}?limit=500&offset={offset}")
        if st != 200:
            raise ExportError(f"list {model}: HTTP {st}: {str(r)[:300]}")
        page = (r or {}).get("data") or []
        out += page
        if len(page) < 500:
            return out
        offset += 500


def whole(v, what: str) -> int:
    if isinstance(v, bool) or v is None:
        raise ExportError(f"{what}: not an amount ({v!r})")
    f = float(v)
    if f != int(f):
        raise ExportError(f"{what}: {v} is not whole rupiah")
    return int(f)


def read(get, month: str) -> dict:
    """Everything of one month, checked: accounts, opening balances, journals, master data."""
    first, last = month_bounds(month)
    accounts, _ = report(get, "ekspor_akun", dari=first.isoformat())
    for a in accounts:
        a["saldo_awal"] = whole(a["saldo_awal"], f"opening balance of {a['akun']}")
        a["nama"] = a.get("nama") or a["akun"]
        a["jenis_accurate"] = a.get("jenis_accurate") or ("EXPENSE" if a["akun"][:1] in "56" else "OTHER_CURRENT_ASSET")
        a["kategori_jurnal"] = a.get("kategori_jurnal") or "Beban Lainnya"
    if sum(a["saldo_awal"] for a in accounts) != 0:
        raise ExportError("the opening balances do not add up to 0: the books before the month do not balance")
    groups: dict[tuple, list] = {}
    for ln in journal_lines(get, first, last):
        d, c = whole(ln["debit"], f"{ln['nomor']} debit"), whole(ln["kredit"], f"{ln['nomor']} credit")
        groups.setdefault((str(ln["tanggal"])[:10], ln["nomor"]), []).append(
            {"akun": ln["akun"], "nama": ln.get("nama") or ln["akun"], "debit": d, "kredit": c, "keterangan": ln.get("keterangan") or ""})
    journals = []
    yymm = first.strftime("%y%m")
    for n, ((day, key), lines) in enumerate(sorted(groups.items()), 1):
        if sum(x["debit"] for x in lines) != sum(x["kredit"] for x in lines):
            raise ExportError(f"journal {key} on {day} does not add up to 0")
        journals.append({"number": f"RK{yymm}-{n:04d}", "key": key, "date": day, "lines": lines})
    return {"month": month, "first": first.isoformat(), "last": last.isoformat(), "accounts": accounts, "journals": journals,
            "customers": records(get, "customer"), "vendors": records(get, "vendor"), "items": records(get, "item")}


# ---- the month's trial balance from the export -----------------------------------------------------------------------

def trial_balance(ex: dict) -> dict:
    """{account code: {"saldo_awal", "debit", "kredit", "saldo_akhir"}} of the exported month, accounts with any value."""
    tb = {a["akun"]: {"saldo_awal": a["saldo_awal"], "debit": 0, "kredit": 0} for a in ex["accounts"]}
    for j in ex["journals"]:
        for ln in j["lines"]:
            r = tb.setdefault(ln["akun"], {"saldo_awal": 0, "debit": 0, "kredit": 0})
            r["debit"] += ln["debit"]
            r["kredit"] += ln["kredit"]
    out = {}
    for k, r in sorted(tb.items()):
        if r["saldo_awal"] or r["debit"] or r["kredit"]:
            out[k] = dict(r, saldo_akhir=r["saldo_awal"] + r["debit"] - r["kredit"])
    return out


# ---- Accurate and Jurnal ---------------------------------------------------------------------------------------------

def dmy(iso: str) -> str:
    return datetime.date.fromisoformat(iso[:10]).strftime("%d/%m/%Y")


def opening_date(ex: dict) -> str:
    return (datetime.date.fromisoformat(ex["first"]) - datetime.timedelta(days=1)).isoformat()


def opening_lines(ex: dict) -> list[dict]:
    return [{"akun": a["akun"], "nama": a["nama"], "debit": max(a["saldo_awal"], 0), "kredit": max(-a["saldo_awal"], 0),
             "keterangan": "Saldo awal"} for a in ex["accounts"] if a["saldo_awal"]]


def item_kind(it: dict) -> str:
    return "SERVICE" if it.get("kind") == "service" else "INVENTORY"


def accurate(ex: dict) -> tuple[dict[str, list[list]], list[dict]]:
    """Accurate's rows (file name -> rows with a header) and its connector calls in order."""
    as_of = dmy(opening_date(ex))
    files = {"akun.csv": [["no", "name", "accountType", "asOf", "currencyCode", "openBalance"]],
             "jurnal_umum.csv": [["number", "transDate", "description", "accountNo", "amount", "amountType", "memo"]],
             "pelanggan.csv": [["customerNo", "name", "transDate", "email", "mobilePhone", "npwpNo", "billStreet"]],
             "pemasok.csv": [["vendorNo", "name", "transDate", "email", "mobilePhone", "npwpNo"]],
             "barang.csv": [["no", "name", "itemType", "unitPrice", "unit1Name"]]}
    calls = []
    for a in ex["accounts"]:
        files["akun.csv"].append([a["akun"], a["nama"], a["jenis_accurate"], as_of, "IDR", 0])
        calls.append({"action": "save_account", "input": {"number": a["akun"], "name": a["nama"], "account_type": a["jenis_accurate"],
                                                           "as_of": as_of, "currency_code": "IDR"}})
    for c in ex["customers"]:
        row = {"customer_no": c["name"], "name": c.get("customer_name") or c["name"], "date": as_of, "email": c.get("email") or "",
               "mobile_phone": c.get("phone") or "", "npwp_no": c.get("npwp") or "", "bill_street": c.get("address") or ""}
        files["pelanggan.csv"].append([row["customer_no"], row["name"], as_of, row["email"], row["mobile_phone"], row["npwp_no"], row["bill_street"]])
        calls.append({"action": "save_customer", "input": {k: v for k, v in row.items() if v != ""}})
    for v in ex["vendors"]:
        row = {"vendor_no": v["name"], "name": v.get("vendor_name") or v["name"], "date": as_of, "email": v.get("email") or "",
               "mobile_phone": v.get("phone") or "", "npwp_no": v.get("npwp") or ""}
        files["pemasok.csv"].append([row["vendor_no"], row["name"], as_of, row["email"], row["mobile_phone"], row["npwp_no"]])
        calls.append({"action": "save_vendor", "input": {k: x for k, x in row.items() if x != ""}})
    for it in ex["items"]:
        no = it.get("sku") or it["name"]
        price = whole(it.get("rate") or 0, f"price of {no}")
        files["barang.csv"].append([no, it.get("item_name") or no, item_kind(it), price, it.get("stock_uom") or ""])
        calls.append({"action": "save_item", "input": {k: x for k, x in {"item_no": no, "name": it.get("item_name") or no, "item_type": item_kind(it),
                                                                          "unit_price": price, "unit_name": it.get("stock_uom") or ""}.items() if x != ""}})
    vouchers = []
    if opening_lines(ex):
        vouchers.append({"number": f"RK{ex['first'][2:4]}{ex['first'][5:7]}-0000", "date": opening_date(ex), "key": "saldo_awal", "lines": opening_lines(ex)})
    vouchers += ex["journals"]
    for j in vouchers:
        lines = []
        for ln in j["lines"]:
            side, amount = ("DEBIT", ln["debit"]) if ln["debit"] else ("CREDIT", ln["kredit"])
            files["jurnal_umum.csv"].append([j["number"], dmy(j["date"]), j["key"], ln["akun"], amount, side, ln["keterangan"]])
            lines.append({"accountNo": ln["akun"], "amount": amount, "amountType": side, "memo": ln["keterangan"]})
        calls.append({"action": "save_journal_voucher", "input": {"number": j["number"], "date": dmy(j["date"]), "description": j["key"], "lines": lines}})
    return files, calls


def jurnal(ex: dict) -> list[dict]:
    """Jurnal's connector calls in order: accounts, contacts, products, the opening entry, the month's entries."""
    calls = [{"action": "create_account", "input": {"number": a["akun"], "name": a["nama"], "category_name": a["kategori_jurnal"],
                                                    "description": f"Rangka {a['akun']}"}} for a in ex["accounts"]]
    for kind, rows, name_field in (("customer", ex["customers"], "customer_name"), ("vendor", ex["vendors"], "vendor_name")):
        for c in rows:
            inp = {"display_name": c.get(name_field) or c["name"], "custom_id": c["name"], "email": c.get("email") or "",
                   "phone": c.get("phone") or "", "tax_no": c.get("npwp") or "", "billing_address": c.get("address") or ""}
            calls.append({"action": f"create_{kind}", "input": {k: v for k, v in inp.items() if v != ""}})
    for it in ex["items"]:
        no = it.get("sku") or it["name"]
        inp = {"name": it.get("item_name") or no, "product_code": no, "unit_name": it.get("stock_uom") or "",
               "sell_price": whole(it.get("rate") or 0, f"price of {no}"), "is_sold": True, "is_bought": it.get("kind") != "product",
               "track_inventory": False}
        calls.append({"action": "create_product", "input": {k: v for k, v in inp.items() if v != ""}})

    def entry(number, day, memo, lines):
        return {"action": "create_journal_entry", "input": {"number": number, "date": dmy(day), "memo": memo,
                "lines": [{"account_name": ln["nama"], "debit": ln["debit"], "credit": ln["kredit"], "description": ln["keterangan"]} for ln in lines]}}
    if opening_lines(ex):
        calls.append(entry(f"RK{ex['first'][2:4]}{ex['first'][5:7]}-0000", opening_date(ex), "Saldo awal", opening_lines(ex)))
    calls += [entry(j["number"], j["date"], j["key"], j["lines"]) for j in ex["journals"]]
    return calls


def write(ex: dict, out: str) -> dict:
    files, acc_calls = accurate(ex)
    jur_calls = jurnal(ex)
    for sub in ("accurate", "jurnal"):
        os.makedirs(os.path.join(out, sub), exist_ok=True)
    for name, rows in files.items():
        with open(os.path.join(out, "accurate", name), "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows(rows)
    for sub, calls in (("accurate", acc_calls), ("jurnal", jur_calls)):
        with open(os.path.join(out, sub, "requests.jsonl"), "w", encoding="utf-8") as f:
            for c in calls:
                f.write(json.dumps(c, ensure_ascii=False) + "\n")
    tb = trial_balance(ex)
    with open(os.path.join(out, "neraca_saldo.json"), "w", encoding="utf-8") as f:
        json.dump({"month": ex["month"], "accounts": tb}, f, indent=1, ensure_ascii=False)
    return {"accounts": len(ex["accounts"]), "journals": len(ex["journals"]), "customers": len(ex["customers"]),
            "vendors": len(ex["vendors"]), "items": len(ex["items"]), "debit": sum(r["debit"] for r in tb.values())}


# ---- reading Accurate's files back (what Accurate rebuilds from them) ------------------------------------------------

def accurate_trial_balance(akun_csv: str, jurnal_csv: str, first: str) -> dict:
    """The trial balance of the month Accurate would show after importing akun.csv and jurnal_umum.csv: every account
    must exist in akun.csv, every voucher must balance, amounts whole and positive, one side per line."""
    accounts = {r["no"]: r for r in csv.DictReader(io.StringIO(akun_csv))}
    vouchers: dict[str, list] = {}
    for r in csv.DictReader(io.StringIO(jurnal_csv)):
        if r["accountNo"] not in accounts:
            raise ExportError(f"{r['number']}: account {r['accountNo']} is not in akun.csv")
        if r["amountType"] not in ("DEBIT", "CREDIT") or not r["amount"].isdigit() or int(r["amount"]) <= 0:
            raise ExportError(f"{r['number']}: line {r} is not a whole positive DEBIT or CREDIT")
        vouchers.setdefault(r["number"], []).append(r)
    start = datetime.date.fromisoformat(first)
    tb: dict[str, dict] = {}
    for number, lines in vouchers.items():
        if sum(int(x["amount"]) for x in lines if x["amountType"] == "DEBIT") != sum(int(x["amount"]) for x in lines if x["amountType"] == "CREDIT"):
            raise ExportError(f"voucher {number} does not balance")
        day = datetime.datetime.strptime(lines[0]["transDate"], "%d/%m/%Y").date()
        for x in lines:
            r = tb.setdefault(x["accountNo"], {"saldo_awal": 0, "debit": 0, "kredit": 0})
            amt = int(x["amount"]) * (1 if x["amountType"] == "DEBIT" else -1)
            if day < start:
                r["saldo_awal"] += amt
            elif amt > 0:
                r["debit"] += amt
            else:
                r["kredit"] -= amt
    return {k: dict(v, saldo_akhir=v["saldo_awal"] + v["debit"] - v["kredit"]) for k, v in sorted(tb.items())
            if v["saldo_awal"] or v["debit"] or v["kredit"]}


# ---- command line ----------------------------------------------------------------------------------------------------

def check_rangka(url: str) -> str:
    u = urllib.parse.urlsplit(url or "")
    if (u.scheme == "https" and u.hostname) or (u.scheme == "http" and u.hostname in LOCAL):
        return url.rstrip("/")
    raise SystemExit("--rangka must be https://<kernel> or http://127.0.0.1:<port>: RANGKA_TOKEN never goes over plain http to another machine")


def http_get(base: str, token: str):
    def get(path):
        req = urllib.request.Request(base + path, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"null")
            except ValueError:
                return e.code, None
    return get


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rangka", required=True)
    ap.add_argument("--month", required=True, help="YYYY-MM")
    ap.add_argument("--out", required=True, help="folder for the files (created)")
    a = ap.parse_args(argv)
    base = check_rangka(a.rangka)
    token = os.environ.get("RANGKA_TOKEN", "")
    if not token:
        sys.exit("set RANGKA_TOKEN (an API token of a finance manager or head office)")
    try:
        ex = read(http_get(base, token), a.month)
        print(json.dumps(write(ex, a.out)))
    except ExportError as e:
        sys.exit(f"accounting export: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
