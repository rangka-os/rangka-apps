"""The round trip of rangka-connectors#27 ("exported month re-imports with matching TB"), against a live kernel: one
month exported by scripts/accounting_export.py, then re-imported twice, and each trial balance compared with Rangka's
Neraca saldo of the month account by account (opening balance, debit, credit, closing balance, whole rupiah):

- Jurnal: every call of jurnal/requests.jsonl is built from rangka-connectors jurnal/connector.rk exactly as the kernel
  builds it (placeholders, Mekari's HMAC, the body Digest) and sent to jurnal/mock/jurnal_mock.py, which keeps the
  accounts, contacts, products and journal entries; its get_trial_balance is then read through the same connector.
- Accurate: akun.csv and jurnal_umum.csv read back the way Accurate's import rebuilds the books (every account known,
  every voucher balanced, whole positive DEBIT or CREDIT amounts).

Called by tests/month_one.py on November 2026 after the month is closed (run(...)); needs PyYAML for connector.rk.
"""
import importlib.util
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import accounting_export as X  # noqa: E402

CLIENT_ID, SECRET = "demo-jurnal-export", "test-dummy-jurnal-export"


def rangka_tb(get, first, last):
    """Neraca saldo of the period: {account code with dash: {saldo_awal, debit, kredit, saldo_akhir}}, accounts with any value."""
    rows, _ = X.report(get, "neraca_saldo", dari=first, sampai=last)
    out = {}
    for r in rows:
        v = {k: int(r[k]) for k in ("saldo_awal", "debit", "kredit", "saldo_akhir")}
        if any(v.values()):
            out[r["akun"][0] + "-" + r["akun"][1:]] = v
    return out


def load_mock(connectors):
    path = os.path.join(connectors, "jurnal", "mock", "jurnal_mock.py")
    spec = importlib.util.spec_from_file_location("jurnal_mock", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def send(method, url, headers, body):
    req = urllib.request.Request(url, data=body or None, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def jurnal_import(connectors, calls, first, last):
    """Send every call to a fresh jurnal mock through connector.rk; (refused calls, the mock, its trial balance by number)."""
    import yaml
    m = load_mock(connectors)
    spec = yaml.safe_load(open(os.path.join(connectors, "jurnal", "connector.rk")))
    mock = m.Mock(CLIENT_ID, SECRET)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), m.handler(mock))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    refused = []
    try:
        for c in calls:
            st, out = send(*m.render(spec, c["action"], c["input"], CLIENT_ID, SECRET, base))
            if st != 201:
                refused.append((c["action"], c["input"].get("number") or c["input"].get("custom_id") or c["input"].get("product_code"), st, out))
        st, out = send(*m.render(spec, "get_trial_balance", {"start_date": X.dmy(first), "end_date": X.dmy(last)}, CLIENT_ID, SECRET, base))
        tb = {}
        for r in (out.get("trial_balance") or {}).get("accounts", []):
            tb[r["account_number"]] = {"saldo_awal": int(r["opening_balance"]), "debit": int(r["debit"]), "kredit": int(r["credit"]),
                                       "saldo_akhir": int(r["ending_balance"])}
        st2, listed = send(*m.render(spec, "list_journal_entries", {"page": 1, "page_size": 1}, CLIENT_ID, SECRET, base))
        return refused, mock, tb, (st, st2, listed.get("total_count"))
    finally:
        srv.shutdown()


def run(cl, month, connectors, check, eq):
    """Export `month` as `cl` (a finance manager's Api), re-import it into Jurnal (mock) and Accurate (its files), and
    compare each trial balance with Neraca saldo."""
    get = lambda path: cl.call("GET", path)  # noqa: E731
    try:
        ex = X.read(get, month)
    except X.ExportError as e:
        check(f"export {month}: read and checked", False, str(e))
        return
    first, last = ex["first"], ex["last"]
    out = tempfile.mkdtemp(prefix="ekspor-")
    summary = X.write(ex, out)
    check(f"export {month}: {summary['journals']} journals, {summary['accounts']} accounts, {summary['customers']} customers, "
          f"{summary['vendors']} vendors, {summary['items']} items written", summary["journals"] > 0 and summary["accounts"] > 0, summary)
    want = rangka_tb(get, first, last)
    check(f"Neraca saldo {month} has accounts", bool(want), want)
    eq(f"export {month}: the trial balance of the exported lines = Neraca saldo", X.trial_balance(ex), want)
    eq(f"export {month}: total debit of the month = Neraca saldo's", summary["debit"], sum(v["debit"] for v in want.values()))

    # Accurate: the files read back as its import rebuilds them
    try:
        acc = X.accurate_trial_balance(open(os.path.join(out, "accurate", "akun.csv"), encoding="utf-8").read(),
                                       open(os.path.join(out, "accurate", "jurnal_umum.csv"), encoding="utf-8").read(), first)
        eq(f"Accurate re-import of {month}: trial balance = Neraca saldo, every account", acc, want)
    except X.ExportError as e:
        check(f"Accurate re-import of {month}: the files read back", False, str(e))
    acc_calls = [json.loads(x) for x in open(os.path.join(out, "accurate", "requests.jsonl"), encoding="utf-8")]
    eq(f"Accurate calls of {month}: one save_account per account, one voucher per journal plus the opening",
       (sum(c["action"] == "save_account" for c in acc_calls), sum(c["action"] == "save_journal_voucher" for c in acc_calls)),
       (summary["accounts"], summary["journals"] + (1 if any(a["saldo_awal"] for a in ex["accounts"]) else 0)))

    # Jurnal: through the connector into the mock
    calls = [json.loads(x) for x in open(os.path.join(out, "jurnal", "requests.jsonl"), encoding="utf-8")]
    try:
        refused, mock, tb, (st_tb, st_list, total) = jurnal_import(connectors, calls, first, last)
    except ImportError as e:
        check(f"Jurnal re-import of {month}: PyYAML reads connector.rk", False, str(e))
        return
    check(f"Jurnal re-import of {month}: all {len(calls)} calls accepted (signed as the kernel signs them)", not refused, refused[:3])
    eq(f"Jurnal re-import of {month}: accounts, customers, vendors, products in Jurnal",
       (len(mock.accounts), len(mock.contacts["customer"]), len(mock.contacts["vendor"]), len(mock.products)),
       (summary["accounts"], summary["customers"], summary["vendors"], summary["items"]))
    eq(f"Jurnal re-import of {month}: journal entries read back = exported", (st_list, total),
       (200, sum(c["action"] == "create_journal_entry" for c in calls)))
    check(f"Jurnal get_trial_balance {month} answers", st_tb == 200 and tb, (st_tb, tb))
    eq(f"Jurnal re-import of {month}: trial balance = Neraca saldo, every account (opening, debit, credit, closing)", tb, want)
