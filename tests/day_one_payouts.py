"""Day-one scenarios: bank statements pulled from BCA and payouts through Flip (rangka-connectors#23), on demo-manpower
(jasa_proyek: payroll, procurement, payments, bank_statement, accounting and payouts).

Loaded by tests/day_one.py. Nothing leaves the machine: Flip's keys are never set (only the callback's validation token),
so every queued flip call ends refused for missing keys before a request is built, and BCA is a poll the test feeds by
hand. The events are the connectors' own fixtures (rangka-connectors bca/fixtures, flip/fixtures), checked there against
the local mocks (tests/check_bca_mock.py, tests/check_flip_mock.py):
- BCA statement lines (trigger statement_line) go through flow bank_transaction_from_bca by POST /flows/<name>/run, with
  the values the connector emits (bca/fixtures/expect.json): a line becomes a bank_transaction (source bca, bank_ref, seq
  the day's count + 1) and money in is suggested to the invoice its note names; two equal lines (occurrences 2) are two
  lines, a repeat adds nothing, a third equal line adds one; a fraction of a rupiah is not booked and tells the owner.
- Flip callbacks are POSTed to the kernel's webhook, /hooks/<org>/flip/disbursement_done, as Flip sends them (form body,
  data and token, from flip/fixtures/disbursement_done*.json with our line names): the kernel checks the token, emits the
  event and runs every flow on it (payout_line_done, gl_payout_line_post).
Covered: a payroll batch filled from the run's submitted payslips (bank code read from the bank name, a slip without an
account left out), submit refused until every row has a bank code, one line per row named <batch>-<nn>, every account
checked with Flip before the owner is asked (refused here for missing keys: the reason on each line, which is still
sent), the owner's approval before anything is sent, one create_disbursement per line with the line as the key, DONE and CANCELLED
callbacks, a redelivered callback booking nothing more, the batch reconciled, the journals (Utang upah, fee, bank) with
cost centers, a wrong token refused, a callback for an unknown transfer told to the owner, a second batch of the run
paying only the failed slip, a rejected batch sending nothing after a late approval; a supplier batch over a bill (over
the outstanding refused, a draft payment after DONE that settles the bill once finance submits it, the same bill in two
live batches refused, fee-only journal).
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

H = {}
TOKEN = "dummy-validation-token"
ACCOUNT = "1234567890"


def bind(m):
    for k in ("ok", "fail", "check", "eq", "CTX", "installed", "invoice_body", "services", "lib_env"):
        H[k] = getattr(m, k)
    globals().update(H)
    # Flip's callback token through system.rk connector_auth (driver env); no other Flip key exists on the site
    prev = m.SITE_ENV.get("demo-manpower")
    m.SITE_ENV["demo-manpower"] = lambda: dict(prev() if prev else {}, FLIP_VALIDATION_TOKEN=TOKEN)


def rec(x):
    return (x or {}).get("record", x) or {}


def rules(resp):
    return [e.get("rule") for e in (resp or {}).get("errors", [])] if isinstance(resp, dict) else []


def fixture(connector, name):
    return json.load(open(os.path.join(lib_env()[2], connector, "fixtures", name)))


def wait_for(fn, timeout=20):
    """Webhook events run their flows on the kernel's queue: wait until fn() is truthy."""
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.3)
    return fn()


def flip_callback(line, status="DONE", fid="1234567890123456789", amount=None, fee=2500, reason="", token=TOKEN, key=None):
    """POST Flip's callback for one line the way Flip sends it: application/x-www-form-urlencoded with data (the
    transaction as a JSON string, Flip's fixture with our values) and token."""
    tx = json.loads(fixture("flip", "disbursement_done.json")["data"])
    tx.update(id=fid, amount=str(int(amount if amount is not None else line["amount"])), status=status, reason=reason,
              fee=fee, idempotency_key=key or line["name"], bank_code=line.get("bank_code", "bca"),
              account_number=line.get("account_number", "5465327020"))
    if status != "DONE":
        tx.update(receipt="", time_served="0000-00-00 00:00:00")
    body = urllib.parse.urlencode({"data": json.dumps(tx, separators=(",", ":")), "token": token}).encode()
    req = urllib.request.Request(f"{CTX['kernel'].base}/hooks/{CTX['org']}/flip/disbursement_done", data=body, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def call_jobs(api, action):
    """The queued connector calls of one flip action (GET /system/jobs, kind call), newest first."""
    st, resp = api.call("GET", "/api/v1/system/jobs?kind=call&limit=200")
    out = []
    for j in (resp or {}).get("data", []) if st == 200 else []:
        a = j.get("args") or {}
        if a.get("connector") == "flip" and a.get("action") == action:
            out.append(j)
    return out


def flow_approval(api):
    """The pending approval of flow payout_batch_send (newest first)."""
    st, resp = api.call("GET", "/api/v1/approvals?state=pending&limit=200")
    return [a for a in (resp or {}).get("data", []) if a.get("verb") == "flow:payout_batch_send"] if st == 200 else []


def lines_of(api, batch):
    return sorted(api.find("payout_line", f"batch == '{batch}'"), key=lambda l: l["name"])


def gl_of(api, voucher):
    return api.find("gl_entry", f"voucher_type == 'payout_line' && voucher == '{voucher}'")


def by_account(rows):
    out = {}
    for r in rows:
        out[r["account"]] = out.get(r["account"], 0) + r["amount"]
    return out


ROW_KEYS = ("payee", "worker", "payslip", "vendor", "vendor_bill", "bank_code", "account_number", "account_holder", "amount", "remark", "cost_center")


def editable(rows, **over):
    """Rows of a batch as a save sends them back (the fields a person types, not the computed ones)."""
    return [dict({k: r.get(k) for k in ROW_KEYS if r.get(k) is not None}, **over) for r in rows]


def submit_batch(cl, name):
    st, resp = cl.call("POST", f"/api/v1/r/payout_batch/{urllib.parse.quote(name, safe='')}/transition", {"transition": "ajukan"})
    return st, resp


def approval_after(api, before, timeout=30):
    """Wait for the approval request of a batch just submitted: payout_batch_send checks every line's account with Flip
    first (one queued call after the other, rangka-os contract 0139), then asks the owner."""
    return wait_for(lambda: len(flow_approval(api)) > before, timeout=timeout)


def approve_latest(api, label):
    aps = flow_approval(api)
    if not check(f"{label}: the owner has the batch's approval waiting (Persetujuan)", len(aps) >= 1, aps):
        return None
    st, resp = api.call("POST", f"/api/v1/approvals/{aps[0]['id']}/approve", {})
    check(f"{label}: the owner approves", st == 200, (st, resp))
    return aps[0]


# ---------- BCA statement lines

def scenario_bca_statement(api):
    if not installed(api, "bank_transaction"):
        fail("bca statement", "bank_statement module not installed on this site")
        return
    expect = fixture("bca", "expect.json")
    base = expect["statement_line.json"]
    customer = api.list("customer")[0]["name"]
    item = (services(api) or api.list("item"))[0]["name"]
    st, inv = api.create("sales_invoice", invoice_body(customer, item, rate=2_500_000, tax_rate=0, tax_rate_reason="not_taxable"))
    st, resp = api.verb("sales_invoice", inv.get("name", ""), "submit", {"force": True})
    inv_name = rec(resp).get("name", inv.get("name"))
    check("bca: an open invoice of 2.500.000 to be paid by transfer", st == 200 and rec(api.get("sales_invoice", inv_name)).get("outstanding") == 2_500_000, (st, resp))

    def line_event(**over):
        ev = {k: base.get(k) for k in ("account", "date", "posted_at", "description", "type", "amount_raw", "currency", "amount",
                                       "credit", "debit", "occurrences", "line_key")}
        ev.update(over)
        return ev

    def run(ev):
        st, out = api.call("POST", "/api/v1/flows/bank_transaction_from_bca/run", {"event": ev})
        return st, out or {}

    eq("bca fixture: the emitted line is a credit of the account 1234567890", (base.get("account"), base.get("type"), base.get("credit")),
       (ACCOUNT, "CREDIT", 2_500_000))
    desc = f"TRSF E-BANKING CR 0912/FTSCY/WS95051 {inv_name} CV MAJU"
    key_in = "bca-day-one-credit-" + inv_name
    st, out = run(line_event(description=desc, line_key=key_in))
    got = api.find("bank_transaction", f"bank_ref == '{key_in}'")
    check("bca: a credit line becomes one bank_transaction (source bca, bank_ref the line key, seq 1 of its day)",
          st == 200 and len(got) == 1 and got[0]["source"] == "bca" and got[0]["account"] == ACCOUNT and got[0]["date"] == base["date"]
          and got[0]["credit"] == 2_500_000 and got[0]["seq"] >= 1, (st, out, got))
    check("bca: the existing reconciliation suggests the invoice its note names", got and got[0]["status"] == "suggested"
          and got[0]["suggested_invoice"] == inv_name, got)
    st, out = run(line_event(description=desc, line_key=key_in))
    check("bca: the same event again is skipped (idempotency line_key:occurrences)", out.get("skipped") is True
          and len(api.find("bank_transaction", f"bank_ref == '{key_in}'")) == 1, out)
    if got:
        st, r = api.patch("bank_transaction", got[0]["name"], {"status": "confirmed"})
        line = rec(api.get("bank_transaction", got[0]["name"]))
        check("bca: the owner confirms it; the payment is drafted as for an imported line", st == 200 and bool(line.get("draft_payment")), (st, r, line))

    twin = expect["statement_line_twin.json"]
    day_before = len(api.find("bank_transaction", f"account == '{ACCOUNT}' && date == '{base['date']}'"))
    ev2 = line_event(description=twin.get("description", "TRSF E-BANKING DB 0912/FTFVA/WS95051 BIAYA ADM"), type="DEBIT", credit=0,
                     debit=150_000, amount=150_000, amount_raw="150000.00", occurrences=2, line_key="bca-day-one-twin")
    st, out = run(ev2)
    twins = sorted(api.find("bank_transaction", "bank_ref == 'bca-day-one-twin'"), key=lambda l: l["seq"])
    eq("bca: two equal lines (occurrences 2) are two lines, seq following the day's lines",
       (st, [(l["debit"], l["seq"], l["status"]) for l in twins]), (200, [(150_000, day_before + 1, "unmatched"), (150_000, day_before + 2, "unmatched")]))
    st, out = run(ev2)
    eq("bca: the same twin event again adds nothing", len(api.find("bank_transaction", "bank_ref == 'bca-day-one-twin'")), 2)
    st, out = run(dict(ev2, occurrences=3))
    eq("bca: a third equal line later (occurrences 3) adds exactly one", len(api.find("bank_transaction", "bank_ref == 'bca-day-one-twin'")), 3)

    frac = expect["statement_line_fraction.json"]
    st, out = run(line_event(description="BUNGA", amount=None, credit=None, amount_raw="12500.50", line_key="bca-day-one-frac"))
    check("bca fixture: a fraction of a rupiah is emitted as null", frac.get("amount") is None, frac)
    check("bca: a line with a fraction of a rupiah is not booked; the owner is told",
          st == 200 and not api.find("bank_transaction", "bank_ref == 'bca-day-one-frac'")
          and any("tidak dicatat otomatis" in n.get("text", "") + n.get("title", "") for n in out.get("notifications", [])), (st, out))
    st, out = run(line_event(account=None, line_key="bca-day-one-noacc"))
    check("bca: a line whose account could not be read is not booked either", st == 200 and not api.find("bank_transaction", "bank_ref == 'bca-day-one-noacc'"), (st, out))
    st, r = api.patch("bank_transaction", twins[0]["name"] if twins else "x", {"source": "import"})
    check("bca: source is set by the flow only (read only for people)", st >= 400 or rec(api.get("bank_transaction", twins[0]["name"])).get("source") == "bca", (st, r))


# ---------- payroll payouts

def payroll_setup(api, fm):
    import day_one_payroll
    g = day_one_payroll.gen()
    run = {"run_kind": "internal", "period_from": "2033-01-01", "period_to": "2033-01-31", "tax_year": 2033, "tax_month": 1,
           "pay_date": "2033-01-31", "umk": g.UMK, "jkk_rate": 0.24, "jp_wage_cap": 11_086_300, "kes_wage_cap": 12_000_000,
           "workdays_per_week": 6}
    st, r = fm.create("payroll_run", run)
    if not check("payouts: finance opens an internal payroll run for January 2033", st == 201, (st, r)):
        return None, []
    cc = None
    if installed(api, "cost_center"):
        st, c = api.create("cost_center", {"cost_center_name": "Kantor pusat payout", "code": "KPP"})
        cc = c.get("name") if st == 201 else None
    people = []
    for no, name, salary, bank, acct in (("KRY-951", "Ani Contoh", 6_000_000, "BCA", "1234 567-890"),
                                          ("KRY-952", "Budi Contoh", 7_000_000, "Bank Syariah Indonesia", "7101234567"),
                                          ("KRY-953", "Citra Contoh", 5_500_000, "Bank Contoh", "5550001112"),
                                          ("KRY-954", "Dedi Contoh", 5_000_000, "", "")):
        st, w = fm.create("worker", {"worker_name": name, "employee_no": no, "active": True})
        prof = {"worker": (w or {}).get("name", ""), "ptkp_status": "tk0", "pay_basis": "monthly", "monthly_salary": salary,
                "nik": f"99990000000{no[-3:]}02", "bank_name": bank, "bank_account": acct}
        if cc and no == "KRY-951":
            prof["cost_center"] = cc
        st2, p = fm.create("payroll_profile", prof)
        if not check(f"payouts: employee {no} ({bank or 'no account'})", st == 201 and st2 == 201, (st, w, st2, p)):
            return None, []
        st, s = fm.create("payslip", {"payroll_run": r["name"], "profile": p["name"], "days": 25})
        st2, sub = fm.verb("payslip", (s or {}).get("name", ""), "submit", {"force": True})   # below the UMK: a warning
        if not check(f"payouts: {name}'s slip submitted", st == 201 and st2 == 200, (st, s, st2, sub)):
            return None, []
        people.append((name, rec(sub)))
    CTX["payout_cc"] = cc
    return r["name"], people


def scenario_payouts_payroll(api):
    fm = CTX.get("fm")
    if not (fm and installed(api, "payout_batch")):
        fail("payouts payroll", "finance member or module payouts missing")
        return
    run, people = payroll_setup(api, fm)
    if not run:
        return
    slips = {n: s for n, s in people}
    # the transfer list of the dashboard transfer_gaji: submitted, an account, net pay above 0
    listed = api.find("payslip", f"payroll_run == '{run}' && docstatus == 1 && bank_account != '' && net_pay > 0")
    eq("payouts: transfer_gaji lists the three slips with an account", len(listed), 3)

    st, b = fm.create("payout_batch", {"kind": "payroll", "payroll_run": run, "pay_date": "2033-01-31"})
    b = rec(fm.get("payout_batch", b.get("name", ""))) if st == 201 else {}
    rows = b.get("rows") or []
    if not check("payouts: finance makes a payroll batch; it fills itself from the run's slips", st == 201 and len(rows) == 3, (st, b)):
        return
    want = sorted([(slips["Ani Contoh"]["name"], "bca", "1234567890", slips["Ani Contoh"]["net_pay"]),
                   (slips["Budi Contoh"]["name"], "bsm", "7101234567", slips["Budi Contoh"]["net_pay"]),
                   (slips["Citra Contoh"]["name"], "", "5550001112", slips["Citra Contoh"]["net_pay"])])
    eq("payouts: a row per slip with an account: net pay, account without spaces, Flip bank code from the bank name",
       sorted((r["payslip"], r["bank_code"], r["account_number"], r["amount"]) for r in rows), want)
    eq("payouts: holder and note come from the slip", sorted((r["account_holder"], r["remark"]) for r in rows),
       sorted((slips[n]["account_holder"], slips[n]["transfer_note"]) for n in ("Ani Contoh", "Budi Contoh", "Citra Contoh")))
    check("payouts: the fill note counts the slip without an account and the empty bank code",
          "1 slip tanpa nomor rekening" in (b.get("fill_note") or "") and "kode bank" in (b.get("fill_note") or "") and b.get("fill_from_payslips") is False, b.get("fill_note"))
    eq("payouts: total and count", (b.get("total"), b.get("line_count")), (sum(r["amount"] for r in rows), 3))
    if CTX.get("payout_cc"):
        eq("payouts: the worker's cost center comes with the row", [r.get("cost_center") for r in rows if r["payslip"] == slips["Ani Contoh"]["name"]], [CTX["payout_cc"]])

    st, resp = submit_batch(fm, b["name"])
    check("payouts: submit is refused while a row has no Flip bank code", st == 422 and "accounts_complete" in rules(resp), (st, resp))
    fixed = [dict(r, bank_code=r["bank_code"] or "bni") for r in editable(rows)]
    st, r = fm.patch("payout_batch", b["name"], {"rows": fixed})
    check("payouts: finance types the missing bank code", st == 200, (st, r))
    sm = CTX.get("sm")
    if sm:
        st, resp = sm.call("GET", f"/api/v1/r/payout_batch?limit=1")
        check("payouts: a sales manager cannot read payout batches (net pay and accounts)", st == 403, (st, resp))
    approvals_before = len(flow_approval(api))
    st, resp = submit_batch(fm, b["name"])
    sub = rec(resp)
    B = sub.get("name", "")
    if not check("payouts: finance submits the batch: it gets its number and waits for the owner", st == 200 and B.startswith("TRF-")
                 and sub.get("state") == "submitted" and sub.get("docstatus") == 1, (st, resp)):
        return
    lines = lines_of(api, B)
    eq("payouts: one line per row, named <batch>-<nn>, waiting for approval",
       [(l["name"], l["status"]) for l in lines], [(f"{B}-0{i}", "pending") for i in (1, 2, 3)])
    eq("payouts: the lines carry the rows (payslip, bank, account, amount, kind)",
       sorted((l["payslip"], l["bank_code"], l["account_number"], l["amount"], l["kind"]) for l in lines),
       sorted((r["payslip"], r["bank_code"], r["account_number"], r["amount"], "payroll") for r in fixed))
    approval_after(api, approvals_before)
    eq("payouts: once every account was checked, the owner has one more approval waiting", len(flow_approval(api)), approvals_before + 1)
    inq = [j for j in call_jobs(api, "bank_account_inquiry") if str((j.get("args") or {}).get("input", {}).get("inquiry_key", "")).startswith(f"INQ-{B}-")]
    eq("payouts: Flip is asked for each account's holder before the approval", len(inq), 3)
    lines = lines_of(api, B)
    check("payouts: without Flip keys every check fails and says so on its line (bank_holder empty), the line still waits",
          all(l["status"] == "pending" and l["bank_holder"] == "" and l["inquiry_status"] == "" and l["inquiry_error"].startswith("Cek rekening gagal: ")
              and not l["holder_mismatch"] for l in lines), [(l["name"], l["inquiry_error"]) for l in lines])
    eq("payouts: nothing is sent before the owner approves", [j for j in call_jobs(api, "create_disbursement")
                                                              if str((j.get("args") or {}).get("input", {}).get("payout_ref", "")).startswith(B)], [])
    l1 = lines[0]
    st, r = fm.patch("payout_line", l1["name"], {"amount": 1})
    check("payouts: a line cannot be changed by hand", st >= 400 or rec(fm.get("payout_line", l1["name"])).get("amount") == l1["amount"], (st, r))
    st, r = fm.create("payout_line", {"batch": B, "payee": "Siapa saja", "bank_code": "bca", "account_number": "1111111111", "amount": 5_000_000})
    check("payouts: a line cannot be made by hand", st >= 400, (st, r))
    aps = flow_approval(api)
    if aps:
        st, r = fm.call("POST", f"/api/v1/approvals/{aps[0]['id']}/approve", {})
        check("payouts: finance cannot approve its own batch (the owner approves)", st == 403, (st, r))
    approve_latest(api, "payouts")
    b2 = rec(api.get("payout_batch", B))
    lines = lines_of(api, B)
    eq("payouts: after the approval the batch is with Flip and every line is sent", (b2.get("state"), [l["status"] for l in lines]),
       ("sent", ["sent", "sent", "sent"]))
    sends = {(j.get("args") or {}).get("input", {}).get("payout_ref"): (j.get("args") or {}).get("input", {}) for j in call_jobs(api, "create_disbursement")}
    eq("payouts: one create_disbursement per line, the line's name as the key, whole rupiah",
       sorted((n, sends.get(n, {}).get("amount"), sends.get(n, {}).get("account_number")) for n in (l["name"] for l in lines)),
       sorted((l["name"], int(l["amount"]), l["account_number"]) for l in lines))
    # Flip has no keys here: every call is refused before a request exists (nothing reaches Flip)
    done = wait_for(lambda: all(j.get("state") not in ("available", "running") for j in call_jobs(api, "create_disbursement")), timeout=15)
    check("payouts: without Flip keys no call completes (nothing is sent anywhere)",
          not [j for j in call_jobs(api, "create_disbursement") + call_jobs(api, "bank_account_inquiry") if j.get("state") == "completed"], done)

    st, r = api.call("GET", "/api/v1/connectors/flip/auth")
    keys = {f.get("field"): f.get("set") for f in (r or {}).get("fields", [])} if isinstance(r, dict) else {}
    check("payouts: the site holds Flip's callback token only (no secret key, no private key: nothing can be sent)",
          st == 200 and keys.get("validation_token") and not keys.get("secret_key") and not keys.get("private_key"), (st, r))
    st = flip_callback(lines[0], token="wrong-token")
    check("payouts: a callback with a wrong token is refused and changes nothing",
          st in (401, 403) and rec(api.get("payout_line", lines[0]["name"])).get("status") == "sent", st)
    st = flip_callback(lines[0], fid="9100000000000000001")
    got = wait_for(lambda: rec(api.get("payout_line", lines[0]["name"])).get("status") == "paid" and len(gl_of(api, lines[0]["name"])) == 3)
    l0 = rec(api.get("payout_line", lines[0]["name"]))
    eq("payouts: DONE closes the line: paid, Flip's id, fee, time and receipt",
       (st, l0.get("status"), l0.get("gateway_ref"), l0.get("fee"), l0.get("done_at"), bool(l0.get("receipt"))),
       (200, "paid", "9100000000000000001", 2500, "2026-12-10 09:35:40", True))
    gl = gl_of(api, lines[0]["name"])
    eq("payouts: the books: net pay off Utang upah, Flip's fee as an expense, both out of the bank",
       by_account(gl), {"21500": l0["amount"], "61200": 2500, "11200": -(l0["amount"] + 2500)})
    eq("payouts: dated the day Flip finished", sorted({x["posting_date"] for x in gl}), ["2026-12-10"])
    if CTX.get("payout_cc"):
        eq("payouts: every journal line carries the worker's cost center", sorted({x.get("cost_center") for x in gl}), [CTX["payout_cc"]])
    eq("payouts: the batch waits for the other lines", rec(api.get("payout_batch", B)).get("state"), "sent")
    st = flip_callback(lines[0], fid="9100000000000000001")
    time.sleep(1.5)
    eq("payouts: the same callback redelivered books nothing more", (st, len(gl_of(api, lines[0]["name"]))), (200, 3))

    st = flip_callback(lines[1], fid="9100000000000000002", fee=0)
    wait_for(lambda: rec(api.get("payout_line", lines[1]["name"])).get("status") == "paid")
    eq("payouts: a free transfer (fee 0) books the net pay only", by_account(gl_of(api, lines[1]["name"])),
       {"21500": lines[1]["amount"], "11200": -lines[1]["amount"]})
    st = flip_callback(lines[2], status="CANCELLED", fid="9100000000000000003", reason="INACTIVE_ACCOUNT")
    wait_for(lambda: rec(api.get("payout_batch", B)).get("state") == "reconciled")
    l2 = rec(api.get("payout_line", lines[2]["name"]))
    eq("payouts: CANCELLED fails the line with Flip's reason and books nothing",
       (l2.get("status"), l2.get("failure_reason"), l2.get("fee"), len(gl_of(api, lines[2]["name"]))), ("failed", "INACTIVE_ACCOUNT", 0, 0))
    eq("payouts: no line open: the batch reconciles itself", rec(api.get("payout_batch", B)).get("state"), "reconciled")
    st = flip_callback(lines[0], status="CANCELLED", fid="9100000000000000001", reason="LATE")
    time.sleep(1.5)
    eq("payouts: a late CANCELLED for a paid line leaves it paid", rec(api.get("payout_line", lines[0]["name"])).get("status"), "paid")
    st = flip_callback({"name": "SUP0042", "amount": 1_500_000}, fid="9100000000000000099", key="SUP0042")
    time.sleep(1.5)
    st2, resp = api.call("GET", "/api/v1/notices?limit=200")
    check("payouts: a callback for a transfer no batch made changes nothing and tells the owner",
          st == 200 and any(n.get("kind", "").endswith("payout_unknown") for n in (resp or {}).get("data", [])), (st, st2))

    # a second batch of the same run pays only what is still unpaid: the failed slip
    st, c = fm.create("payout_batch", {"kind": "payroll", "payroll_run": run})
    c = rec(fm.get("payout_batch", c.get("name", ""))) if st == 201 else {}
    eq("payouts: a second batch of the run fills only the failed slip", [r["payslip"] for r in c.get("rows") or []], [l2.get("payslip")])
    if c.get("rows"):
        st, r = fm.patch("payout_batch", c["name"], {"rows": editable(c["rows"][:1], bank_code="bni", account_number="5550009999")})
        before = len(flow_approval(api))
        st, resp = submit_batch(fm, c["name"])
        C = rec(resp).get("name", "")
        check("payouts: finance submits it with the corrected account", st == 200 and rec(resp).get("state") == "submitted", (st, resp))
        approval_after(api, before)
        st, resp = fm.call("POST", f"/api/v1/r/payout_batch/{urllib.parse.quote(C, safe='')}/transition", {"transition": "tolak"})
        check("payouts: finance rejects it before the owner approves", st == 200 and rec(resp).get("state") == "rejected", (st, resp))
        eq("payouts: its line is cancelled", [l["status"] for l in lines_of(api, C)], ["cancelled"])
        approve_latest(api, "payouts (rejected batch)")
        eq("payouts: approving the old request afterwards sends nothing",
           ([l["status"] for l in lines_of(api, C)], [j for j in call_jobs(api, "create_disbursement")
                                                        if str((j.get("args") or {}).get("input", {}).get("payout_ref", "")).startswith(C)]),
           (["cancelled"], []))
        st, d = fm.create("payout_batch", {"kind": "payroll", "payroll_run": run})
        eq("payouts: the slip of a rejected batch can be paid again", [r["payslip"] for r in rec(fm.get("payout_batch", d.get("name", ""))).get("rows") or []],
           [l2.get("payslip")])
        # a slip already in a live line of another batch refuses the submit
        st, e = fm.create("payout_batch", {"kind": "payroll", "payroll_run": run, "fill_from_payslips": False,
                                           "rows": [{"payee": "Ani Contoh", "payslip": slips["Ani Contoh"]["name"], "bank_code": "bca",
                                                     "account_number": "1234567890", "amount": slips["Ani Contoh"]["net_pay"]}]})
        st, resp = submit_batch(fm, e.get("name", ""))
        check("payouts: a slip paid in another batch cannot be sent again (refused at submit)", st == 422 and "payslip_in_batch" in rules(resp), (st, resp))
        st, r = fm.call("DELETE", f"/api/v1/r/payout_batch/{urllib.parse.quote(e.get('name', ''), safe='')}")
        st, r = fm.call("DELETE", f"/api/v1/r/payout_batch/{urllib.parse.quote(d.get('name', ''), safe='')}")


# ---------- supplier payouts

def scenario_payouts_supplier(api):
    fm = CTX.get("fm")
    if not (fm and installed(api, "payout_batch") and installed(api, "vendor_bill")):
        fail("payouts supplier", "finance member, module payouts or procurement missing")
        return
    st, v = api.create("vendor", {"vendor_name": "CV Contoh Seragam"})
    vendor = v.get("name", "")
    item = (services(api) or api.list("item"))[0]["name"]
    st2, bill = api.create("vendor_bill", {"vendor": vendor, "bill_no": "SRG-001", "bill_date": "2026-12-08",
                                           "items": [{"item": item, "qty": 10, "rate": 300_000}]})
    st3, resp = api.verb("vendor_bill", bill.get("name", ""), "submit", {"force": True})
    vb = rec(resp)
    if not check("supplier: a submitted bill of 3.000.000 to pay", st == 201 and st2 == 201 and st3 == 200 and vb.get("outstanding", 0) > 0,
                 (st, v, st2, bill, st3, resp)):
        return
    owed = vb["outstanding"]
    row = {"payee": "CV Contoh Seragam", "vendor": vendor, "vendor_bill": vb["name"], "bank_code": "mandiri",
           "account_number": "1230009876543", "account_holder": "CV CONTOH SERAGAM"}
    st, b = fm.create("payout_batch", {"kind": "supplier", "remark": "Bayar seragam", "rows": [dict(row, amount=owed + 1)]})
    st, resp = submit_batch(fm, b.get("name", ""))
    check("supplier: paying more than the bill still owes is refused", st == 422 and "bill_within_outstanding" in rules(resp), (st, resp))
    st, r = fm.patch("payout_batch", b["name"], {"rows": [dict(row)]})
    got = rec(fm.get("payout_batch", b["name"]))
    eq("supplier: a row's amount defaults to what the bill still owes", [x["amount"] for x in got.get("rows") or []], [owed])
    before = len(flow_approval(api))
    st, resp = submit_batch(fm, b["name"])
    B = rec(resp).get("name", "")
    check("supplier: finance submits the supplier batch", st == 200 and rec(resp).get("state") == "submitted", (st, resp))
    approval_after(api, before)
    st, o = fm.create("payout_batch", {"kind": "supplier", "rows": [dict(row, amount=1000)]})
    st, resp = submit_batch(fm, o.get("name", ""))
    check("supplier: the same bill in another live batch is refused", st == 422 and "bill_in_batch" in rules(resp), (st, resp))
    approve_latest(api, "supplier")
    lines = lines_of(api, B)
    eq("supplier: one line, sent, with the batch's note", [(l["status"], l["remark"], l["kind"]) for l in lines], [("sent", "Bayar seragam", "supplier")])
    if not lines:
        return
    st = flip_callback(lines[0], fid="9200000000000000001", fee=3000)
    l0 = wait_for(lambda: (lambda x: x if x.get("payment") else None)(rec(api.get("payout_line", lines[0]["name"]))))
    pay = rec(api.get("payment", (l0 or {}).get("payment", "x")))
    eq("supplier: DONE drafts the bill's payment (pay, transfer, reference the line, allocated to the bill)",
       (pay.get("docstatus"), pay.get("direction"), pay.get("vendor"), pay.get("method"), pay.get("reference"), pay.get("amount"),
        [(a.get("vendor_bill"), a.get("amount")) for a in pay.get("allocations") or []]),
       (0, "pay", vendor, "transfer", lines[0]["name"], owed, [(vb["name"], owed)]))
    eq("supplier: the transfer's own books are Flip's fee only (the payment clears Utang usaha)",
       by_account(gl_of(api, lines[0]["name"])), {"61200": 3000, "11200": -3000})
    eq("supplier: the batch reconciles", rec(api.get("payout_batch", B)).get("state"), "reconciled")
    st, o2 = fm.create("payout_batch", {"kind": "supplier", "rows": [dict(row, amount=1000)]})
    st, resp = submit_batch(fm, o2.get("name", ""))
    check("supplier: the bill cannot go out again while its Flip payment is a draft", st == 422 and "bill_payment_draft" in rules(resp), (st, resp))
    st, resp = fm.verb("payment", pay.get("name", "x"), "submit")
    check("supplier: finance submits the drafted payment: the bill is settled", st == 200 and rec(api.get("vendor_bill", vb["name"])).get("outstanding") == 0, (st, resp))
    for n in (o.get("name"), o2.get("name")):
        fm.call("DELETE", f"/api/v1/r/payout_batch/{urllib.parse.quote(n or '', safe='')}")


SCENARIOS = [scenario_bca_statement, scenario_payouts_payroll, scenario_payouts_supplier]
