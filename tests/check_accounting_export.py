#!/usr/bin/env python3
"""Check scripts/accounting_export.py without a kernel, on a synthetic month served the way the kernel answers the
reports ekspor_akun, ekspor_jurnal_umum and neraca_saldo: the opening journal and the month's journals, numbering that
does not change between runs, lines never netted, a period split when the report is truncated, Accurate's files read
back to the same trial balance, and refusals (a journal that does not add up to 0, a fraction of a rupiah, opening
balances that do not balance, a voucher in akun.csv's absence). With rangka-connectors next to this repo (or
$CONNECTORS) and PyYAML, the month also goes through the jurnal mock by connector.rk and its trial balance is compared.
The same round trip on a real month runs in tests/month_one.py.

    python3 tests/check_accounting_export.py
"""
import copy
import csv
import io
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, HERE)
import accounting_export as X  # noqa: E402

fails = []


def check(name, cond, detail=""):
    print(("ok    " if cond else "FAIL  ") + name + ("" if cond else f"  {str(detail)[:500]}"))
    if not cond:
        fails.append(name)


def eq(name, got, want):
    check(name, got == want, f"got {got!r}, want {want!r}")


CHART = [("1-1100", "Kas", "CASH_BANK", "Kas & Bank"), ("1-1300", "Piutang usaha", "ACCOUNT_RECEIVABLE", "Akun Piutang"),
         ("2-1200", "PPN keluaran", "OTHER_CURRENT_LIABILITY", "Kewajiban Lancar Lainnya"),
         ("3-1900", "Ekuitas saldo awal", "EQUITY", "Ekuitas"), ("4-1100", "Pendapatan usaha", "REVENUE", "Pendapatan"),
         ("6-1400", "Beban sewa", "EXPENSE", "Beban")]
# (date, voucher_type, voucher, entry, line, account, amount); 31 October is before the month
LINES = [("2026-10-31", "opening_balance", "SA-1", "post", "1", "1-1100", 5_000_000), ("2026-10-31", "opening_balance", "SA-1", "post", "2", "3-1900", -5_000_000),
         ("2026-11-03", "sales_invoice", "SINV-1", "post", "1", "1-1300", 1_110_000), ("2026-11-03", "sales_invoice", "SINV-1", "post", "2", "4-1100", -1_000_000),
         ("2026-11-03", "sales_invoice", "SINV-1", "post", "3", "2-1200", -110_000),
         ("2026-11-10", "payment", "PAY-1", "post", "1", "1-1100", 1_110_000), ("2026-11-10", "payment", "PAY-1", "post", "2", "1-1300", -1_110_000),
         ("2026-11-25", "cash_entry", "KAS-1", "post", "1", "6-1400", 2_500_000), ("2026-11-25", "cash_entry", "KAS-1", "post", "2", "1-1100", -2_500_000),
         ("2026-11-25", "cash_entry", "KAS-1", "reverse", "1", "6-1400", -2_500_000), ("2026-11-25", "cash_entry", "KAS-1", "reverse", "2", "1-1100", 2_500_000),
         # one document with two lines on one account: kept as two lines (debit and credit sums, never netted)
         ("2026-11-28", "stock_count", "SC-1", "post", "1", "1-1100", 300_000), ("2026-11-28", "stock_count", "SC-1", "post", "2", "1-1100", -100_000),
         ("2026-11-28", "stock_count", "SC-1", "post", "3", "4-1100", -200_000),
         ("2026-12-01", "payment", "PAY-2", "post", "1", "1-1100", 1), ("2026-12-01", "payment", "PAY-2", "post", "2", "1-1300", -1)]
CUSTOMERS = [{"name": "CUST-0001", "customer_name": "Warung Contoh", "phone": "081200000001", "npwp": "", "address": "Jl. Contoh 1"}]
VENDORS = [{"name": "VND-0001", "vendor_name": "PT Pemasok Contoh", "email": "pemasok@contoh.test"}]
ITEMS = [{"name": "BRG-0001", "sku": "BRG-0001", "item_name": "Beras Contoh 5 kg", "kind": "good", "rate": 75000, "stock_uom": "Karung"},
         {"name": "BRG-0901", "sku": "", "item_name": "Sewa ruko", "kind": "service", "rate": 0, "stock_uom": "Bulan"}]


class Fake:
    """The kernel's answers to the export's GETs, from LINES; max_rows makes ekspor_jurnal_umum truncate."""

    def __init__(self, lines, max_rows=10000):
        self.lines, self.max_rows, self.calls = lines, max_rows, []

    def report(self, name, p):
        names = {c: n for c, n, _, _ in CHART}
        if name == "ekspor_akun":
            bal = {}
            for d, *_, acc, amt in self.lines:
                if d < p["dari"]:
                    bal[acc] = bal.get(acc, 0) + amt
            cols = ["akun", "nama", "jenis_accurate", "kategori_jurnal", "saldo_awal", "saldo_debit", "saldo_kredit"]
            rows = [[c, n, t, k, bal.get(c, 0), max(bal.get(c, 0), 0), max(-bal.get(c, 0), 0)] for c, n, t, k in CHART]
            return cols, rows
        if name == "ekspor_jurnal_umum":
            cols = ["nomor", "tanggal", "akun", "nama", "debit", "kredit", "keterangan", "pihak", "baris"]
            rows = [[f"{vt}:{v}:{e}", d, acc, names.get(acc, ""), max(amt, 0), max(-amt, 0), f"{vt} {v}", "", ln]
                    for d, vt, v, e, ln, acc, amt in self.lines if p["dari"] <= d <= p["sampai"]]
            return cols, rows
        if name == "neraca_saldo":
            g = {}
            for d, *_, acc, amt in self.lines:
                if d > p["sampai"]:
                    continue
                r = g.setdefault(acc.replace("-", ""), [0, 0, 0, 0])
                if d < p["dari"]:
                    r[0] += amt
                elif amt > 0:
                    r[1] += amt
                else:
                    r[2] -= amt
                r[3] += amt
            return ["akun", "nama", "saldo_awal", "debit", "kredit", "saldo_akhir"], [[a, "", *v] for a, v in sorted(g.items())]
        raise KeyError(name)

    def __call__(self, path):
        self.calls.append(path)
        if path == "/api/v1/meta":
            return 200, {"models": {"customer": {}, "vendor": {}, "item": {}}}
        if path.startswith("/api/v1/r/"):
            model = path.split("/")[4].split("?")[0]
            return 200, {"data": copy.deepcopy({"customer": CUSTOMERS, "vendor": VENDORS, "item": ITEMS}[model]) if "offset=0" in path else []}
        name, q = path[len("/api/v1/reports/"):].split("?")
        p = dict(x.split("=") for x in q.split("&"))
        p = {k[2:]: v for k, v in p.items()}
        cols, rows = self.report(name, p)
        trunc = len(rows) > self.max_rows
        return 200, {"columns": [{"name": c} for c in cols], "rows": rows[:self.max_rows], "truncated": trunc}


def main():
    fake = Fake(LINES)
    ex = X.read(fake, "2026-11")
    eq("five journals in November, numbered by date then key", [(j["number"], j["key"]) for j in ex["journals"]],
       [("RK2611-0001", "sales_invoice:SINV-1:post"), ("RK2611-0002", "payment:PAY-1:post"), ("RK2611-0003", "cash_entry:KAS-1:post"),
        ("RK2611-0004", "cash_entry:KAS-1:reverse"), ("RK2611-0005", "stock_count:SC-1:post")])
    eq("a second export gives the same numbers", [j["number"] for j in X.read(Fake(LINES), "2026-11")["journals"]], [j["number"] for j in ex["journals"]])
    eq("lines on one account in one document stay two lines", len(ex["journals"][4]["lines"]), 3)
    first, last = ex["first"], ex["last"]
    want = {r[0][0] + "-" + r[0][1:]: dict(zip(("saldo_awal", "debit", "kredit", "saldo_akhir"), (int(x) for x in r[2:])))
            for r in fake.report("neraca_saldo", {"dari": first, "sampai": last})[1]}
    eq("the exported month's trial balance = Neraca saldo", X.trial_balance(ex), want)
    check("December's line is not in November", all(j["date"] <= "2026-11-30" for j in ex["journals"]))

    small = Fake(LINES, max_rows=4)
    eq("a truncated report is split until every part fits; same journals", [j["key"] for j in X.read(small, "2026-11")["journals"]],
       [j["key"] for j in ex["journals"]])
    check("the split asked for smaller periods", sum("ekspor_jurnal_umum" in c for c in small.calls) > 1, small.calls)

    out = tempfile.mkdtemp(prefix="ekspor-check-")
    summary = X.write(ex, out)
    eq("summary", (summary["journals"], summary["accounts"], summary["customers"], summary["vendors"], summary["items"]), (5, 6, 1, 1, 2))
    akun = open(os.path.join(out, "accurate", "akun.csv"), encoding="utf-8").read()
    jv = open(os.path.join(out, "accurate", "jurnal_umum.csv"), encoding="utf-8").read()
    rows = list(csv.DictReader(io.StringIO(jv)))
    eq("Accurate's opening voucher is dated 31/10/2026 with the balances", sorted((r["accountNo"], r["amount"], r["amountType"]) for r in rows if r["number"] == "RK2611-0000"),
       [("1-1100", "5000000", "DEBIT"), ("3-1900", "5000000", "CREDIT")])
    check("Accurate's dates are dd/MM/yyyy", all(len(r["transDate"]) == 10 and r["transDate"][2] == "/" for r in rows))
    eq("Accurate account rows carry the spec's accountType and no opening balance of their own",
       [(r["no"], r["accountType"], r["openBalance"]) for r in csv.DictReader(io.StringIO(akun))][:2], [("1-1100", "CASH_BANK", "0"), ("1-1300", "ACCOUNT_RECEIVABLE", "0")])
    eq("Accurate's files read back to Neraca saldo", X.accurate_trial_balance(akun, jv, first), want)
    try:
        X.accurate_trial_balance(akun.replace("1-1300", "1-1399"), jv, first)
        check("a voucher on an account missing from akun.csv is refused", False)
    except X.ExportError as e:
        check("a voucher on an account missing from akun.csv is refused", "1-1300" in str(e), str(e))
    try:
        X.accurate_trial_balance(akun, jv.replace("1110000,DEBIT", "1110001,DEBIT", 1), first)
        check("an unbalanced voucher in the file is refused", False)
    except X.ExportError as e:
        check("an unbalanced voucher in the file is refused", "does not balance" in str(e), str(e))
    acc_calls = [json.loads(x) for x in open(os.path.join(out, "accurate", "requests.jsonl"), encoding="utf-8")]
    eq("Accurate calls in order: accounts, customers, vendors, items, vouchers",
       [c["action"] for c in acc_calls], ["save_account"] * 6 + ["save_customer", "save_vendor", "save_item", "save_item"] + ["save_journal_voucher"] * 6)
    eq("an item without a SKU uses its code; a service is SERVICE", acc_calls[9]["input"]["item_no"] + " " + acc_calls[9]["input"]["item_type"], "BRG-0901 SERVICE")
    jv0 = acc_calls[10]["input"]
    check("Accurate voucher lines balance", sum(x["amount"] for x in jv0["lines"] if x["amountType"] == "DEBIT") == sum(x["amount"] for x in jv0["lines"] if x["amountType"] == "CREDIT"))
    jur = [json.loads(x) for x in open(os.path.join(out, "jurnal", "requests.jsonl"), encoding="utf-8")]
    eq("Jurnal calls in order", [c["action"] for c in jur],
       ["create_account"] * 6 + ["create_customer", "create_vendor", "create_product", "create_product"] + ["create_journal_entry"] * 6)
    eq("Jurnal entry lines name the account and carry one side", jur[11]["input"]["lines"][:2],
       [{"account_name": "Piutang usaha", "debit": 1_110_000, "credit": 0, "description": "sales_invoice SINV-1"},
        {"account_name": "Pendapatan usaha", "debit": 0, "credit": 1_000_000, "description": "sales_invoice SINV-1"}])

    # refusals: nothing is written
    for name, lines, words in (
            ("a journal that does not add up to 0", LINES + [("2026-11-20", "cash_entry", "KAS-9", "post", "1", "1-1100", 10)], "does not add up to 0"),
            ("a fraction of a rupiah", [x if x[2] != "PAY-1" else x[:6] + (x[6] + 0.5,) for x in LINES], "whole rupiah"),
            ("opening balances that do not balance", LINES + [("2026-10-30", "x", "X-1", "post", "1", "1-1100", 7)], "do not add up to 0")):
        try:
            X.read(Fake(lines), "2026-11")
            check(f"{name} is refused", False)
        except X.ExportError as e:
            check(f"{name} is refused", words in str(e), str(e))
    try:
        X.month_bounds("2026/11")
        check("a month not YYYY-MM is refused", False)
    except X.ExportError:
        check("a month not YYYY-MM is refused", True)
    for url, good in (("https://kernel.contoh.test", True), ("http://127.0.0.1:8101", True), ("http://kernel.contoh.test", False)):
        try:
            X.check_rangka(url)
            check(f"--rangka {url} {'allowed' if good else 'refused'}", good)
        except SystemExit:
            check(f"--rangka {url} {'allowed' if good else 'refused'}", not good)

    # Jurnal through the connector, when rangka-connectors and PyYAML are here
    connectors = os.environ.get("CONNECTORS") or os.path.join(os.path.dirname(ROOT), "rangka-connectors")
    if not os.path.exists(os.path.join(connectors, "jurnal", "mock", "jurnal_mock.py")):
        print(f"skip  Jurnal round trip: no jurnal mock in {connectors}")
    else:
        import accounting_export_roundtrip as R
        refused, mock, tb, (st_tb, st_list, total) = R.jurnal_import(connectors, jur, first, last)
        check("Jurnal: every call accepted by the mock", not refused, refused)
        eq("Jurnal: entries read back", total, 6)
        eq("Jurnal: trial balance of November = Neraca saldo", tb, want)
    print(f"\n{len(fails)} failed" if fails else "\nall checks passed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
