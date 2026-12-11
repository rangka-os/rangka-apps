"""Day-one scenario: QRIS through DOKU from Rangka Cloud (module payments_hosted, host connector doku_hosted) and the
gateway ledger (gateway_entry, core payments) on site demo-whatsapp, plus the pay_link record of core payments.

Loaded by tests/day_one.py, after day_one_whatsapp (its kernel serves the host connectors rangka_whatsapp and
doku_hosted, keeps connector values in the database, and its scenarios leave a paid cashier receipt). Rangka Cloud's
events reach the kernel the way it sends them: POST /hooks/<org>/doku_hosted/entry_posted, signed over the raw body
with the business's own webhook_key, which the host writes with a secrets:host token. The ledger is append-only
(contract 0026), so its rows can only come from those signed events, never from a hand-started flow run.
Nothing reaches DOKU: create_payment calls stay in the kernel's job queue, where the scenarios read what would go.

Covered: the host writes the keys; a capture for a submitted invoice posts one ledger row and drafts one payment
(gateway doku, method from the event, allocated, gateway id claimed); the same entry again, identical or with another
body, changes nothing, nor do DOKU's retries of a QRIS capture or the same payment under another entry_key; captures and refunds use
DOKU's real shapes (QRIS without a request id: gateway_ref is the invoice; refunds keyed by DOKU's Back Office id,
partial, card and void); a capture for an unknown invoice posts the row, makes no payment and tells the owner; a capture
for a cashier receipt is ledger only and tells the owner; a refund posts a negative row linked to the payment, tells
the owner and cancels nothing; an entry whose sign does not match its kind is not posted and the owner is told; nobody
writes the ledger through the API; a pay_link asks doku_hosted (or the owner's own doku keys) for a page, one attempt
more for each new link of the same invoice and amount, and a draft invoice gets none. The books (module accounting):
every kind 1-1250 Saldo DOKU holds is journaled on its WIB day (chargebacks and adjustments too, and the owner is told),
payout rows are not, Jurnal susulan DOKU books a row left without a journal, and Pencairan DOKU moves what a payout
covers to the bank, refusing overlaps, stale drafts and cancelling an earlier payout under a later one.
"""
import datetime
import hashlib
import hmac
import json
import secrets
import time
import urllib.error
import urllib.request

H = {}
ORG = "warung_contoh"   # demo-whatsapp's org (day_one_whatsapp)


def bind(m):
    for k in ("ok", "fail", "check", "eq", "CTX", "Api", "invoice_body", "kernel_today", "messages", "sql"):
        H[k] = getattr(m, k)
    globals().update(H)


# ---------- helpers

def hook(event, key=None, sign=True):
    """POST one ledger entry the way Rangka Cloud forwards it: signed over the raw body with the business's key."""
    k = CTX["kernel"]
    body = json.dumps(event, separators=(",", ":")).encode()
    sig = "sha256=" + hmac.new((key or CTX.get("dh_webhook_key", "")).encode(), body, hashlib.sha256).hexdigest()
    headers = {"Content-Type": "application/json"}
    if sign:
        headers["X-Rangka-Signature"] = sig
    req = urllib.request.Request(f"{k.base}/hooks/{ORG}/doku_hosted/entry_posted", data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def wait_for(fn, timeout=15):
    """Hook events run their flows on the kernel's queue: wait until fn() is truthy."""
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.3)
    return fn()


def settle(seconds=2.0):
    """Give the queue time to run what an event started, when the check is that nothing happened."""
    time.sleep(seconds)


def entry(ext, kind="capture", amount=150_000, ref=None, rid="", method="qris", **extra):
    """One ledger entry as Rangka Cloud forwards it (contract rules of 9 Dec 2026): a capture is keyed
    doku:<invoice>:capture, a refund doku:<invoice>:refund:<DOKU's refund id>; gateway_ref is DOKU's original request id,
    or the invoice number when DOKU sends none (QRIS), and a refund's is always the invoice number."""
    key = f"doku:{ext}:capture" if kind == "capture" else f"doku:{ext}:{kind}:{rid}"
    e = {"entry_key": key, "kind": kind, "amount": amount, "gateway_ref": ref or ext,
         "external_id": ext, "method": method, "occurred_at": "2026-12-08T10:15:00+07:00", "payout_ref": "", "note": ""}
    e.update(extra)
    return e


def entries(api, where):
    return api.find("gateway_entry", where)


def payments_of(api, ref):
    return api.find("payment", f"gateway_ref == '{ref}' && docstatus != 2")


def told(api, text):
    """An owner notice from a flow run on the queue: the kernel audits each notify.email with its text."""
    return any(text in json.dumps(a, ensure_ascii=False) for a in api.audit("notify.email"))


def calls(api, connector, action):
    """The kernel's queued calls to <connector>.<action>: what would have gone to DOKU."""
    st, resp = api.call("GET", "/api/v1/system/jobs?kind=call&limit=500")
    out = []
    for j in (resp or {}).get("data", []) if st == 200 else []:
        args = j.get("args") or j.get("payload") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        if args.get("connector") == connector and args.get("action") == action:
            out.append(args.get("input") or {})
    return out


def submitted_invoice(api, rate):
    customers = api.list("customer")
    if not customers:
        st, c = api.create("customer", {"customer_name": "Kantor Contoh (katering)"})
        customers = [c]
    item = api.list("item")[0]["name"]
    st, inv = api.create("sales_invoice", invoice_body(customers[0]["name"], item, rate=rate, tax_rate=0, tax_rate_reason="not_taxable"))
    st, resp = api.verb("sales_invoice", inv.get("name", ""), "submit", {"force": True})
    check(f"doku_hosted: submit invoice {rate}", st == 200, (st, resp))
    return resp.get("name", inv.get("name")) if isinstance(resp, dict) else inv.get("name")


# ---------- scenarios

def scenario_dh_host_keys(api):
    """doku_hosted is a host connector this kernel serves; Rangka Cloud writes its keys with a secrets:host token."""
    st, cat = api.call("GET", "/api/v1/catalogue")
    conns = {c.get("name"): c for c in (cat or {}).get("connectors", [])} if st == 200 else {}
    c = conns.get("doku_hosted") or {}
    check("catalogue: doku_hosted is provided by the host and installed", c.get("provided_by") == "host" and c.get("state") != "host_unavailable", c)
    owner = CTX.get("owner")
    if not owner:
        fail("doku_hosted: owner signs in", "login refused")
        return
    st, r = owner.call("PUT", "/api/v1/connectors/doku_hosted/auth/shared_key", {"value": "dummy"})
    check("the owner cannot set doku_hosted's shared key -> 409 secret_host_provided",
          st == 409 and (r or {}).get("error", {}).get("code") == "secret_host_provided", (st, r))
    st, tok = owner.call("POST", "/api/v1/tokens", {"name": "rangka-cloud-pay", "scopes": ["secrets:host"]})
    if not check("a secrets:host token for Rangka Cloud -> 201", st == 201 and (tok or {}).get("token"), (st, tok)):
        return
    host = Api(api.base)
    host.headers = lambda extra=None, t=tok["token"]: dict(extra or {}, Authorization="Bearer " + t)
    CTX["dh_webhook_key"] = "test-" + secrets.token_hex(24)
    for field, value in (("brand_id", "BRN-0000-TEST"), ("shared_key", "SK-test-" + secrets.token_hex(12)),
                         ("webhook_key", CTX["dh_webhook_key"]), ("api_host", "api-sandbox.doku.com")):
        st, r = host.call("PUT", f"/api/v1/connectors/doku_hosted/auth/{field}", {"value": value})
        check(f"the host writes doku_hosted {field} -> 2xx", st in (200, 201, 204), (st, r))


def scenario_dh_capture(api):
    """A QRIS capture (no request id at DOKU: gateway_ref is the invoice number) for a submitted invoice: one ledger
    row, one draft payment; the same entry again, and DOKU's retries of it, change nothing."""
    if not CTX.get("dh_webhook_key"):
        fail("doku_hosted capture", "no webhook key (scenario_dh_host_keys)")
        return
    inv = submitted_invoice(api, 150_000)
    CTX["dh_invoice"] = inv
    ev = entry(inv)
    check("a forged entry (wrong key) -> refused", hook(ev, key="not-the-key") in (401, 403), "")
    check("an unsigned entry -> refused", hook(ev, sign=False) in (401, 403), "")
    check("the signed QRIS capture -> 200", hook(ev) == 200, "")
    rows = wait_for(lambda: entries(api, f"entry_key == '{ev['entry_key']}'"))
    check("one ledger row: capture +150.000, gateway doku_hosted, gateway_ref = the invoice, method qris, DOKU's time",
          len(rows) == 1 and rows[0]["kind"] == "capture" and rows[0]["amount"] == 150_000 and rows[0]["gateway"] == "doku_hosted"
          and rows[0]["external_id"] == inv and rows[0]["gateway_ref"] == inv and rows[0]["method"] == "qris"
          and str(rows[0].get("occurred_at", "")).startswith("2026-12-08T03:15"), rows)
    pays = wait_for(lambda: payments_of(api, inv))
    check("one draft payment for the invoice: gateway doku_hosted, method qris, all of it allocated",
          len(pays) == 1 and pays[0]["docstatus"] == 0 and pays[0]["gateway"] == "doku_hosted" and pays[0]["method"] == "qris"
          and pays[0]["reference"] == inv and pays[0]["amount"] == 150_000 and pays[0]["allocated_total"] == 150_000, pays)
    check("the gateway id is claimed by that payment",
          [c["payment"] for c in api.find("gateway_ref_claim", f"gateway_ref == '{inv}'")] == [p["name"] for p in pays], "")
    CTX["dh_payment"] = pays[0]["name"] if pays else ""

    check("the same body again -> 200 (the kernel drops it as seen)", hook(ev) == 200, "")
    for n in (1, 2):   # DOKU retries the notification; Rangka Cloud forwards each under the same entry_key
        check(f"DOKU's retry {n} of the QRIS capture (same entry_key, another body) -> 200",
              hook(dict(ev, note=f"retry {n}", occurred_at=f"2026-12-08T10:4{n}:00+07:00")) == 200, "")
    settle()
    eq("two retries of one QRIS capture: one ledger row", len(entries(api, f"gateway_ref == '{inv}' && kind == 'capture'")), 1)
    eq("two retries of one QRIS capture: one payment", len(payments_of(api, inv)), 1)
    hook(dict(ev, entry_key=ev["entry_key"] + ":other", note="another key, same payment"))
    settle()
    eq("a capture with another entry_key but the same gateway_ref: still one capture row",
       len(entries(api, f"gateway_ref == '{inv}' && kind == 'capture'")), 1)
    eq("a capture with another entry_key but the same gateway_ref: still one payment", len(payments_of(api, inv)), 1)

    inv2 = submitted_invoice(api, 80_000)
    hook(entry(inv2, amount=80_000, method="va"))
    p2 = wait_for(lambda: payments_of(api, inv2))
    check("a VA capture: method va", len(p2) == 1 and p2[0]["method"] == "va", p2)
    inv3 = submitted_invoice(api, 50_000)
    hook(entry(inv3, amount=50_000, ref="req-card-0003", method="other"))
    p3 = wait_for(lambda: payments_of(api, "req-card-0003"))
    r3 = wait_for(lambda: entries(api, "gateway_ref == 'req-card-0003'"))
    check("a card capture keyed on DOKU's request id: method other, on the payment and the ledger row",
          len(p3) == 1 and p3[0]["method"] == "other" and p3[0]["reference"] == inv3 and len(r3) == 1 and r3[0]["method"] == "other", (p3, r3))
    CTX["dh_card"] = (inv3, p3[0]["name"] if p3 else "")


def scenario_dh_unknown(api):
    """A capture for a document this business does not have: the row is posted, no payment, the owner is told."""
    if not CTX.get("dh_webhook_key"):
        return
    hook(entry("INV-TIDAK-ADA", amount=99_000))
    rows = wait_for(lambda: entries(api, "gateway_ref == 'INV-TIDAK-ADA'"))
    check("unknown invoice: the money is in the ledger", len(rows) == 1 and rows[0]["amount"] == 99_000, rows)
    check("unknown invoice: the owner is told", wait_for(lambda: told(api, "INV-TIDAK-ADA")), "")
    eq("unknown invoice: no payment", payments_of(api, "INV-TIDAK-ADA"), [])

    inv = submitted_invoice(api, 70_000)
    api.verb("sales_invoice", inv, "cancel")
    hook(entry(inv, amount=70_000))
    check("a cancelled invoice: no payment, the owner is told", wait_for(lambda: told(api, f"{inv}: Rp 70000 untuk {inv}")) and not payments_of(api, inv), "")

    sale = (CTX.get("wa_plain_sale") or {}).get("name")
    if not sale:
        fail("doku_hosted: a cashier receipt to pay", "day_one_whatsapp left no paid sale")
        return
    hook(entry(sale, amount=12_000))
    rows = wait_for(lambda: entries(api, f"gateway_ref == '{sale}'"))
    check("a capture for a cashier receipt: in the ledger", len(rows) == 1 and rows[0]["external_id"] == sale, rows)
    check("a capture for a cashier receipt: the owner is told it is in the gateway ledger",
          wait_for(lambda: told(api, f"struk {sale} dicatat di buku besar gateway")), "")
    eq("a capture for a cashier receipt: no invoice payment", payments_of(api, sale), [])


def scenario_dh_refund(api):
    """Refunds as DOKU sends them: keyed by DOKU's refund id, gateway_ref the invoice, linked to the payment through
    the invoice; the owner is told and nothing is cancelled."""
    if not (CTX.get("dh_webhook_key") and CTX.get("dh_payment")):
        fail("doku_hosted refund", "no captured payment (scenario_dh_capture)")
        return
    inv, pay = CTX["dh_invoice"], CTX["dh_payment"]
    ev = entry(inv, kind="refund", amount=-50_000, rid="BO-34201")
    check("a partial refund of the QRIS payment -> 200", hook(ev) == 200, "")
    rows = wait_for(lambda: entries(api, f"entry_key == '{ev['entry_key']}'"))
    check("one refund row: -50.000, linked to the QRIS payment",
          len(rows) == 1 and rows[0]["kind"] == "refund" and rows[0]["amount"] == -50_000 and rows[0]["payment"] == pay, rows)
    check("the owner is told, with the payment", wait_for(lambda: told(api, f"Refund DOKU Rp -50000 untuk {inv}, pembayaran {pay}")), "")
    check("the payment is not cancelled", api.get("payment", pay).get("docstatus") == 0, "")
    hook(dict(ev, note="retry"))
    ev2 = entry(inv, kind="refund", amount=-50_000, rid="BO-34202")
    hook(ev2)
    wait_for(lambda: entries(api, f"entry_key == '{ev2['entry_key']}'"))
    settle()
    eq("the first refund again: one row; a second partial refund of the same amount (its own BO id): its own row",
       sorted(r["entry_key"] for r in entries(api, f"external_id == '{inv}' && kind == 'refund'")), sorted([ev["entry_key"], ev2["entry_key"]]))
    eq("the ledger of the invoice: 150.000 - 50.000 - 50.000", sum(r["amount"] for r in entries(api, f"external_id == '{inv}'")), 50_000)

    card_inv, card_pay = CTX.get("dh_card", ("", ""))
    if card_pay:
        # a card refund: DOKU sends REFUNDED with its Back Office id; the capture's gateway_ref was the request id
        cr = entry(card_inv, kind="refund", amount=-50_000, rid="BO-34204", method="other")
        hook(cr)
        rows = wait_for(lambda: entries(api, f"entry_key == '{cr['entry_key']}'"))
        check("a card refund (REFUNDED, BO id, gateway_ref the invoice): linked to the card payment by the invoice",
              len(rows) == 1 and rows[0]["gateway_ref"] == card_inv and rows[0]["payment"] == card_pay, rows)
    vinv = submitted_invoice(api, 30_000)
    hook(entry(vinv, amount=30_000))
    vpay = wait_for(lambda: payments_of(api, vinv))
    vd = entry(vinv, kind="refund", amount=-30_000, rid="BO-34205")
    hook(vd)
    rows = wait_for(lambda: entries(api, f"entry_key == '{vd['entry_key']}'"))
    check("a void (VOIDED: a refund of the whole amount): one row, the invoice's ledger nets to 0",
          len(rows) == 1 and vpay and rows[0]["payment"] == vpay[0]["name"]
          and sum(r["amount"] for r in entries(api, f"external_id == '{vinv}'")) == 0, rows)


def scenario_dh_unreadable(api):
    """An entry whose sign does not match its kind is not posted; the owner is told. Nobody writes the ledger by hand."""
    if not CTX.get("dh_webhook_key"):
        return
    bad = entry("INV-X", kind="refund", amount=50_000, rid="BO-9")
    hook(bad)
    check("a refund with a positive amount: the owner is told", wait_for(lambda: told(api, f"mutasi {bad['entry_key']}")), "")
    eq("a refund with a positive amount: not in the ledger", entries(api, f"entry_key == '{bad['entry_key']}'"), [])
    st, r = api.create("gateway_entry", {"entry_key": "tangan-1", "kind": "capture", "amount": 1, "gateway": "doku", "occurred_at": "2026-12-08T10:00:00+07:00"})
    check("the owner cannot write a ledger row through the API -> 409 append_only",
          st == 409 and (r or {}).get("error", {}).get("code") == "append_only", (st, r))
    rows = entries(api, "true")
    if rows:
        st, r = api.patch("gateway_entry", rows[0]["name"], {"note": "ubah"})
        check("nor change one -> 409 append_only", st == 409, (st, r))
        st, r = api.call("DELETE", f"/api/v1/r/gateway_entry/{Api.q(rows[0]['name'])}")
        check("nor delete one -> 409 append_only", st == 409, (st, r))


def scenario_dh_pay_link(api):
    """A pay_link asks DOKU for a QRIS page: through Rangka Cloud by default here, or with the owner's own keys."""
    inv = submitted_invoice(api, 210_000)
    st, link = api.create("pay_link", {"sales_invoice": inv})
    check("a pay link for a submitted invoice -> 201, through Rangka Cloud, the whole outstanding",
          st == 201 and link.get("connector") == "doku_hosted" and link.get("amount") == 210_000, (st, link))
    got = api.get("pay_link", link.get("name", "")) if st == 201 else {}
    check("the flow notes attempt 1 and the queued request", got.get("attempt") == 1 and (got.get("request_job") or 0) > 0, got)
    cs = [c for c in calls(api, "doku_hosted", "create_payment") if c.get("external_id") == inv]
    check("one create_payment queued: the invoice, 210.000, QRIS, attempt 1",
          len(cs) == 1 and cs[0].get("amount") == 210_000 and cs[0].get("method") == "QRIS" and cs[0].get("attempt") == 1, cs)
    st, again = api.create("pay_link", {"sales_invoice": inv})
    cs = [c for c in calls(api, "doku_hosted", "create_payment") if c.get("external_id") == inv]
    check("a second link for the same invoice and amount: attempt 2, a new request",
          st == 201 and api.get("pay_link", again["name"]).get("attempt") == 2 and sorted(c.get("attempt") for c in cs) == [1, 2], (st, again, cs))
    st, own = api.create("pay_link", {"sales_invoice": inv, "connector": "doku", "amount": 100_000})
    cd = [c for c in calls(api, "doku", "create_checkout") if c.get("external_id") == inv]
    check("with the owner's own DOKU keys: one create_checkout, 100.000, QRIS, attempt 1",
          st == 201 and len(cd) == 1 and cd[0].get("amount") == 100_000 and cd[0].get("methods") == ["QRIS"] and cd[0].get("attempt") == 1, (st, own, cd))
    st, d = api.create("sales_invoice", invoice_body(api.list("customer")[0]["name"], api.list("item")[0]["name"], rate=10_000, tax_rate=0, tax_rate_reason="not_taxable"))
    st, r = api.create("pay_link", {"sales_invoice": d.get("name")})
    check("a draft invoice gets no pay link -> 422 invoice_submitted",
          st == 422 and any(e.get("rule") == "invoice_submitted" for e in (r or {}).get("errors", [])), (st, r))
    st, r = api.create("pay_link", {"sales_invoice": inv, "amount": 999_999})
    check("more than the outstanding -> 422 amount_within_outstanding",
          st == 422 and any(e.get("rule") == "amount_within_outstanding" for e in (r or {}).get("errors", [])), (st, r))


def gl_of(api, voucher_type, voucher):
    """The post lines one voucher wrote, as sorted (account, amount, posting_date)."""
    return sorted((r["account"], r["amount"], r["posting_date"]) for r in api.find(
        "gl_entry", f"voucher_type == '{voucher_type}' && voucher == '{voucher}' && entry == 'post'"))


def every(api, model, where):
    """Every record of `model` matching `where`, paged."""
    out, offset = [], 0
    while True:
        page = api.list(model, filter=where, limit=500, offset=offset)
        out += page
        if len(page) < 500:
            return out
        offset += 500


# The ledger kinds 1-1250 Saldo DOKU holds (GW_HELD in scripts/gen_accounting_flows.py): payout and payout_returned
# rows post no journal, the Pencairan DOKU document books the money reaching the bank.
HELD = ("capture", "refund", "fee", "chargeback", "adjustment")


def held(api):
    """The ledger rows of doku_hosted whose kind 1-1250 holds."""
    return [r for r in every(api, "gateway_entry", "gateway == 'doku_hosted'") if r["kind"] in HELD]


def balance(api, account):
    return sum(r["amount"] for r in every(api, "gl_entry", f"account == '{account}'"))


def books_match_ledger(api, step):
    """1-1250 Saldo DOKU is driven by the ledger only: its GL balance equals the ledger's sum for doku_hosted over the
    kinds it holds (payout rows are booked by Pencairan DOKU, not by the ledger)."""
    ledger = sum(r["amount"] for r in held(api))
    eq(f"books: after {step}, 1-1250 Saldo DOKU equals the ledger sum", balance(api, "11250"), ledger)


def scenario_dh_books(api):
    """Accounting from the DOKU ledger: every gateway_entry of doku_hosted posts to the GL when it is recorded
    (capture Dr 1-1250 / Cr 2-1450, refund Dr 2-1450 / Cr 1-1250, fee Dr 6-1200 / Cr 1-1250), dated on its WIB day,
    or the day after the last Tutup buku when that day is closed; submitting the draft payment of a capture debits
    2-1450 instead of Bank, so the capture is matched to its invoice."""
    if not CTX.get("dh_webhook_key"):
        fail("doku_hosted books", "no webhook key (scenario_dh_host_keys)")
        return
    books_match_ledger(api, "the earlier DOKU scenarios")

    inv = submitted_invoice(api, 150_000)
    cap = entry(inv)
    hook(cap)
    row = wait_for(lambda: entries(api, f"entry_key == '{cap['entry_key']}'"))
    lines = wait_for(lambda: gl_of(api, "gateway_entry", row[0]["name"]) if row else [])
    eq("capture 150.000 (08 Dec, WIB): Dr 1-1250 Saldo DOKU, Cr 2-1450 Dana DOKU belum dicocokkan",
       lines, [("11250", 150_000, "2026-12-08"), ("21450", -150_000, "2026-12-08")])
    # the fee Rangka Cloud sends next to its capture: same time, here written in UTC (17:30Z is 00:30 WIB next day)
    fee = entry(inv, kind="fee", amount=-1_050, entry_key=f"doku:{inv}:fee", occurred_at="2026-12-08T17:30:00Z",
                note="perkiraan biaya · rate-qris-1")
    hook(fee)
    frow = wait_for(lambda: entries(api, f"entry_key == '{fee['entry_key']}'"))
    lines = wait_for(lambda: gl_of(api, "gateway_entry", frow[0]["name"]) if frow else [])
    eq("fee -1.050 (17:30 UTC = 09 Dec WIB): Dr 6-1200 Biaya admin pembayaran, Cr 1-1250",
       lines, [("11250", -1_050, "2026-12-09"), ("61200", 1_050, "2026-12-09")])
    books_match_ledger(api, "a capture and its fee")

    pays = wait_for(lambda: payments_of(api, inv))
    if not check("the capture drafted its payment", len(pays) == 1, pays):
        return
    before = (balance(api, "21450"), balance(api, "11200"))
    st, resp = api.verb("payment", pays[0]["name"], "submit")
    check("the draft payment of the capture submits", st == 200, (st, str(resp)[:300]))
    pname = ((resp or {}).get("record", resp) or {}).get("name") or pays[0]["name"]   # a draft is numbered on submit
    lines = gl_of(api, "payment", pname)
    eq("its journal: Dr 2-1450 (not Bank), Cr 1-1300 Piutang",
       [(a, amt) for a, amt, _ in lines], [("11300", -150_000), ("21450", 150_000)])
    eq("2-1450 back by 150.000, 1-1200 Bank untouched",
       (balance(api, "21450") - before[0], balance(api, "11200") - before[1]), (150_000, 0))
    books_match_ledger(api, "the payment")

    unk = entry("INV-BUKU-TIDAK-ADA", amount=80_000)
    hook(unk)
    urow = wait_for(lambda: entries(api, f"entry_key == '{unk['entry_key']}'"))
    lines = wait_for(lambda: gl_of(api, "gateway_entry", urow[0]["name"]) if urow else [])
    eq("a capture for an unknown invoice: 1-1250 +80.000 and 2-1450 -80.000 stay (no payment to match)",
       [(a, amt) for a, amt, _ in lines], [("11250", 80_000), ("21450", -80_000)])
    eq("an unknown invoice: no payment", payments_of(api, "INV-BUKU-TIDAK-ADA"), [])
    books_match_ledger(api, "a capture for an unknown invoice")

    ref = entry(inv, kind="refund", amount=-50_000, rid="BO-BUKU-1")
    hook(ref)
    rrow = wait_for(lambda: entries(api, f"entry_key == '{ref['entry_key']}'"))
    lines = wait_for(lambda: gl_of(api, "gateway_entry", rrow[0]["name"]) if rrow else [])
    eq("a refund -50.000: Dr 2-1450, Cr 1-1250",
       [(a, amt) for a, amt, _ in lines], [("11250", -50_000), ("21450", 50_000)])
    books_match_ledger(api, "a refund")

    # Tutup buku through yesterday: a fee DOKU dated two days ago is still recorded, its journal on the day after
    today = kernel_today()
    yesterday, two_ago = (today - datetime.timedelta(days=1)).isoformat(), (today - datetime.timedelta(days=2)).isoformat()
    st, pc = api.create("period_close", {"closed_until": yesterday})
    pc = (pc or {}).get("record", pc) or {}
    st, s = api.verb("period_close", pc.get("name", "x"), "submit")
    if check(f"Tutup buku sampai {yesterday} submitted", st == 200, (st, str(s)[:300])):
        late = entry(inv, kind="fee", amount=-560, entry_key=f"doku:{inv}:fee:late", occurred_at=f"{two_ago}T10:00:00+07:00")
        hook(late)
        lrow = wait_for(lambda: entries(api, f"entry_key == '{late['entry_key']}'"))
        check("a fee dated in the closed period: the ledger row is recorded", len(lrow) == 1, lrow)
        lines = wait_for(lambda: gl_of(api, "gateway_entry", lrow[0]["name"]) if lrow else [])
        eq("its journal is dated the day after the lock (today), not refused",
           lines, [("11250", -560, today.isoformat()), ("61200", 560, today.isoformat())])
        books_match_ledger(api, "a fee in a closed period")
        st, c = api.verb("period_close", ((s or {}).get("record", s) or {}).get("name", pc.get("name", "x")), "cancel")
        check("Tutup buku cancelled again", st == 200, (st, str(c)[:300]))


def scenario_dh_books_kinds(api):
    """accounting 1.18 / payments_hosted 1.3: every kind 1-1250 Saldo DOKU holds is booked, payouts are not.
    - a capture at 23:30 WIB (16:30Z) is booked on that WIB day, not the next;
    - a chargeback: Dr 2-1450, Cr 1-1250, like a refund, and the owner is told with the payment;
    - an adjustment, either sign: 1-1250 against 6-1200 (a positive one reduces the fee expense), the owner is told;
    - a payout row: in the ledger, no journal (Pencairan DOKU books it);
    - Jurnal susulan DOKU books a row that has no journal (here: its lines removed behind the kernel's back, as for a
      row recorded before accounting was installed), once."""
    if not CTX.get("dh_webhook_key"):
        fail("doku_hosted books by kind", "no webhook key (scenario_dh_host_keys)")
        return
    books_match_ledger(api, "the earlier DOKU scenarios")
    day = "2026-12-08"

    inv = submitted_invoice(api, 120_000)
    cap = entry(inv, amount=120_000, occurred_at=f"{day}T16:30:00Z")
    hook(cap)
    crow = wait_for(lambda: entries(api, f"entry_key == '{cap['entry_key']}'"))
    lines = wait_for(lambda: gl_of(api, "gateway_entry", crow[0]["name"]) if crow else [])
    eq("a capture at 23:30 WIB (16:30Z): booked on the same WIB day",
       lines, [("11250", 120_000, day), ("21450", -120_000, day)])
    pays = wait_for(lambda: payments_of(api, inv))
    if not check("the capture drafted its payment", len(pays) == 1, pays):
        return
    pay = pays[0]["name"]

    cb = entry(inv, kind="chargeback", amount=-120_000, rid="CB-BUKU-1")
    hook(cb)
    cbrow = wait_for(lambda: entries(api, f"entry_key == '{cb['entry_key']}'"))
    check("a chargeback: one row, linked to the payment", len(cbrow) == 1 and cbrow[0]["payment"] == pay, cbrow)
    lines = wait_for(lambda: gl_of(api, "gateway_entry", cbrow[0]["name"]) if cbrow else [])
    eq("a chargeback -120.000: Dr 2-1450, Cr 1-1250 (like a refund)",
       lines, [("11250", -120_000, day), ("21450", 120_000, day)])
    check("a chargeback: the owner is told, with the payment",
          wait_for(lambda: told(api, f"Chargeback DOKU Rp -120000 untuk {inv}, pembayaran {pay}")), "")
    check("a chargeback cancels nothing", api.get("payment", pay).get("docstatus") == 0, "")

    plus = entry(inv, kind="adjustment", amount=2_000, rid="ADJ-BUKU-1", note="koreksi biaya QRIS")
    minus = entry(inv, kind="adjustment", amount=-700, rid="ADJ-BUKU-2")
    for e, want, text in ((plus, [("11250", 2_000, day), ("61200", -2_000, day)], "Penyesuaian saldo DOKU Rp 2000: koreksi biaya QRIS"),
                          (minus, [("11250", -700, day), ("61200", 700, day)], f"Penyesuaian saldo DOKU Rp -700 ({minus['entry_key']}), tanpa catatan")):
        hook(e)
        arow = wait_for(lambda: entries(api, f"entry_key == '{e['entry_key']}'"))
        lines = wait_for(lambda: gl_of(api, "gateway_entry", arow[0]["name"]) if arow else [])
        eq(f"an adjustment {e['amount']}: 1-1250 against 6-1200", lines, want)
        check(f"an adjustment {e['amount']}: the owner is told", wait_for(lambda: told(api, text)), text)

    po = entry("PO-BUKU-1", kind="payout", amount=-60_000, rid="PO-BUKU-1", payout_ref="BCA ****1234")
    hook(po)
    prow = wait_for(lambda: entries(api, f"entry_key == '{po['entry_key']}'"))
    check("a payout row is recorded in the ledger", len(prow) == 1 and prow[0]["kind"] == "payout", prow)
    settle()
    eq("a payout row posts no journal (Pencairan DOKU books it)", gl_of(api, "gateway_entry", prow[0]["name"]) if prow else None, [])
    books_match_ledger(api, "a chargeback, two adjustments and a payout row")

    # Jurnal susulan DOKU: the capture's lines go, as if it was recorded before accounting was installed
    if not crow:
        return
    out = sql(f"delete from r_gl_entry where voucher_type = 'gateway_entry' and voucher = '{crow[0]['name']}'")
    if not check("the capture's journal removed behind the kernel's back", out == "DELETE 2", out):
        return
    eq("1-1250 is short by the capture", balance(api, "11250") - sum(r["amount"] for r in held(api)), -120_000)
    st, b = api.create("gateway_journal_backfill", {"from_date": day, "until_date": day})
    b = record(b)
    check("Jurnal susulan DOKU for that day -> 201", st == 201 and b.get("name"), (st, str(b)[:300]))
    got = api.get("gateway_journal_backfill", b.get("name", "x")) or {}
    eq("it found one row without a journal and booked it", (got.get("found"), got.get("booked")), (1, 1))
    eq("the capture has its journal again, on its WIB day",
       gl_of(api, "gateway_entry", crow[0]["name"]), [("11250", 120_000, day), ("21450", -120_000, day)])
    books_match_ledger(api, "Jurnal susulan DOKU")
    st, b2 = api.create("gateway_journal_backfill", {"until_date": kernel_today().isoformat()})
    got = api.get("gateway_journal_backfill", record(b2).get("name", "x")) or {}
    eq("asked again over every day: nothing left to book", (st, got.get("found"), got.get("booked")), (201, 0, 0))
    eq("nothing booked twice", len(gl_of(api, "gateway_entry", crow[0]["name"])), 2)


WIB = datetime.timezone(datetime.timedelta(hours=7))


def ledger_before(api, day):
    """The ledger's sum for doku_hosted over the rows 1-1250 holds that happened before `day` started in WIB."""
    start = datetime.datetime.combine(day, datetime.time(), WIB)
    return sum(r["amount"] for r in held(api)
               if datetime.datetime.fromisoformat(r["occurred_at"].replace("Z", "+00:00")) < start)


def record(resp):
    return ((resp or {}).get("record", resp) or {}) if isinstance(resp, dict) else {}


def scenario_dh_payout(api):
    """Pencairan DOKU (gateway_payout, payments_hosted 1.2): the owner confirms the money DOKU paid into the bank.
    Saved as a draft, it computes `expected`, the ledger's sum for doku_hosted after the last submitted payout's day up
    to the end of covers_until (WIB); submitted, it books Dr 1-1200 Bank received, Cr 1-1250 Saldo DOKU expected, the
    difference on 6-1200. A payout covering a day already covered is refused on save and on submit; cancel reverses.
    The earlier scenarios left ledger rows on days this payout covers too, so the draft is saved first (their sum),
    then this scenario's four rows arrive and the draft is saved again: it must grow by exactly 228.390."""
    if not CTX.get("dh_webhook_key"):
        fail("doku_hosted payout", "no webhook key (scenario_dh_host_keys)")
        return
    today = kernel_today()
    yesterday = (today - datetime.timedelta(days=1)).isoformat()
    two_ago, three_ago = (today - datetime.timedelta(days=2)).isoformat(), (today - datetime.timedelta(days=3)).isoformat()
    body = {"covers_until": yesterday, "received_on": today.isoformat(), "received": 1}

    st, a = api.create("gateway_payout", body)
    a = record(a)
    if not check("a draft Pencairan DOKU covering up to yesterday saves", st in (200, 201) and a.get("name"), (st, str(a)[:300])):
        return
    st, b = api.create("gateway_payout", body)     # a second draft before either is submitted
    b = record(b)
    check("a second draft for the same days also saves (only submitted payouts may not overlap)", st in (200, 201), (st, str(b)[:300]))
    before = ledger_before(api, today)
    eq("expected: the ledger's sum up to the end of yesterday (WIB), rows of earlier scenarios included",
       api.get("gateway_payout", a["name"]).get("expected"), before)

    for ext, kind, amount, day, key in (("INV-CAIR-1", "capture", 150_000, three_ago, None),
                                        ("INV-CAIR-1", "fee", -1_050, three_ago, "doku:INV-CAIR-1:fee"),
                                        ("INV-CAIR-2", "capture", 80_000, two_ago, None),
                                        ("INV-CAIR-2", "fee", -560, two_ago, "doku:INV-CAIR-2:fee")):
        e = entry(ext, kind=kind, amount=amount, occurred_at=f"{day}T10:00:00+07:00", **({"entry_key": key} if key else {}))
        hook(e)
        check(f"payout: {kind} {amount} of {day} recorded", wait_for(lambda: entries(api, f"entry_key == '{e['entry_key']}'")), e)
    # today's row is not in a payout up to yesterday (17:00 UTC yesterday is 00:00 WIB today)
    late = entry("INV-CAIR-3", amount=40_000, occurred_at=f"{yesterday}T17:00:00Z")
    hook(late)
    wait_for(lambda: entries(api, f"entry_key == '{late['entry_key']}'"))

    st, r = api.patch("gateway_payout", a["name"], {"note": "Email settlement DOKU"})
    check("the draft saves again", st == 200, (st, str(r)[:300]))
    a = api.get("gateway_payout", a["name"])
    eq("expected grows by the four rows: 150.000 + 80.000 - 1.050 - 560 = 228.390", a.get("expected") - before, 228_390)
    expected = a.get("expected")

    received = expected - 390
    st, r = api.patch("gateway_payout", a["name"], {"received": received})
    eq("difference = received - expected", api.get("gateway_payout", a["name"]).get("difference"), -390)
    bal = balance(api, "11250")
    st, s = api.verb("gateway_payout", a["name"], "submit")
    if not check("the payout submits", st == 200, (st, str(s)[:400])):
        return
    aname = record(s).get("name") or a["name"]
    eq("its journal: Dr 1-1200 Bank received, Cr 1-1250 expected, Dr 6-1200 the 390 DOKU took more",
       gl_of(api, "gateway_payout", aname),
       sorted([("11200", received, today.isoformat()), ("11250", -expected, today.isoformat()),
               ("61200", 390, today.isoformat())]))
    ledger = sum(r["amount"] for r in held(api))
    eq("1-1250 Saldo DOKU: what the payout covered is gone, only today's rows stay (the ledger after yesterday, WIB)",
       (balance(api, "11250"), balance(api, "11250")), (bal - expected, ledger - ledger_before(api, today)))

    st, c = api.create("gateway_payout", body)
    check("a new draft covering yesterday again is refused on save",
          st == 422 and any("sudah tercakup" in m for m in messages(c)), (st, str(c)[:300]))
    if b.get("name"):
        st, r = api.verb("gateway_payout", b["name"], "submit")
        check("the other draft (saved before the first was submitted) cannot be submitted: the days overlap",
              st == 422 and any("sudah tercakup" in m for m in messages(r)), (st, str(r)[:300]))
        eq("the refused submit booked nothing", gl_of(api, "gateway_payout", b["name"]), [])

    st, x = api.verb("gateway_payout", aname, "cancel")
    check("the payout cancels", st == 200, (st, str(x)[:300]))
    rev = api.find("gl_entry", f"voucher_type == 'gateway_payout' && voucher == '{aname}' && entry == 'reverse'")
    eq("cancel reverses its journal", sorted((r["account"], r["amount"]) for r in rev),
       sorted([("11200", -received), ("11250", expected), ("61200", -390)]))
    eq("1-1250 back to what it held before the payout", balance(api, "11250"), bal)

    if b.get("name"):
        st, r = api.verb("gateway_payout", b["name"], "submit")
        check("a draft saved before the ledger changed cannot be submitted until it is saved again",
              st == 422 and any("simpan ulang" in m.lower() for m in messages(r)), (st, str(r)[:300]))
        api.patch("gateway_payout", b["name"], {"received": expected})
        eq("saved again, its expected is today's", api.get("gateway_payout", b["name"]).get("expected"), expected)


def instant(row):
    return datetime.datetime.fromisoformat(row["occurred_at"].replace("Z", "+00:00"))


def held_in_window(api, lo, hi, skip_prefix=""):
    """What 1-1250 Saldo DOKU holds for rows in [lo, hi): the ledger's rows of the kinds the books post (HELD),
    optionally without the rows of this scenario (external_id starting with skip_prefix)."""
    return sum(r["amount"] for r in held(api)
               if lo <= instant(r) < hi
               and not (skip_prefix and r.get("external_id", "").startswith(skip_prefix)))


def scenario_dh_payout_chain(api):
    """Pencairan DOKU in a chain (payments_hosted 1.3), on days ten to seven days ago so it stays clear of the other
    scenarios' rows (their sums are taken as they are, the oracle is the ledger itself):
    - the window is [end of previous_until, end of covers_until) in WIB: a row at <covers_until>T16:59:59Z is in, one at
      T17:00:00Z is the next day's; a chargeback and an adjustment inside the window are in (1-1250 holds them), a
      payout row is not (Pencairan DOKU itself books the money reaching the bank);
    - a second payout starts after the first one's covers_until; received above expected books a credit on 6-1200;
    - two drafts saved before either is submitted: once one is submitted the other is stale and must be saved again;
    - payouts cancel newest first: an earlier one is refused while a later one is submitted."""
    if not CTX.get("dh_webhook_key"):
        fail("doku_hosted payout chain", "no webhook key (scenario_dh_host_keys)")
        return
    today = kernel_today()
    d1, d2, d3, d4 = [(today - datetime.timedelta(days=n)).isoformat() for n in (10, 9, 8, 7)]
    utc = datetime.timezone.utc

    def end_of(day):   # the end of a WIB day, as an instant
        return datetime.datetime.combine(datetime.date.fromisoformat(day), datetime.time(17, 0), utc)

    far = datetime.datetime(2000, 1, 1, tzinfo=utc)
    st, p1 = api.create("gateway_payout", {"covers_until": d1, "received_on": today.isoformat(), "received": 1})
    p1 = record(p1)
    if not check("chain: a draft covering the first day saves", st in (200, 201) and p1.get("name"), (st, str(p1)[:300])):
        return
    base1 = api.get("gateway_payout", p1["name"]).get("expected")

    rows = [("INV-CH-1", "capture", 100_000, f"{d1}T16:59:59Z", None),          # the last second of D1 in WIB: in
            ("INV-CH-2", "capture", 7_000, f"{d1}T17:00:00Z", None),            # the first second of D2: out of P1
            ("INV-CH-CB", "chargeback", -9_000, f"{d1}T05:00:00Z", "doku:INV-CH-CB:chargeback:CB-1"),
            ("INV-CH-3", "capture", 30_000, f"{d2}T10:00:00+07:00", None),
            ("INV-CH-3", "fee", -210, f"{d2}T10:00:00+07:00", "doku:INV-CH-3:fee"),
            ("INV-CH-ADJ", "adjustment", 300, f"{d2}T11:00:00+07:00", "doku:INV-CH-ADJ:adjustment:ADJ-CH-1"),
            ("INV-CH-PO", "payout", -5_000, f"{d2}T12:00:00+07:00", "doku:INV-CH-PO:payout:PO-CH-1")]
    for ext, kind, amount, at, key in rows:
        e = entry(ext, kind=kind, amount=amount, occurred_at=at, **({"entry_key": key} if key else {}))
        hook(e)
        check(f"chain: {kind} {amount} at {at} recorded", wait_for(lambda: entries(api, f"entry_key == '{e['entry_key']}'")), e)

    st, r = api.patch("gateway_payout", p1["name"], {"note": "Pencairan pertama"})
    check("chain: the first draft saves again", st == 200, (st, str(r)[:300]))
    p1 = api.get("gateway_payout", p1["name"])
    eq("P1 expected grows by 100.000 - 9.000: the T16:59:59Z row and the chargeback are in, T17:00:00Z is not",
       p1.get("expected") - base1, 100_000 - 9_000)
    eq("P1 expected is what 1-1250 holds in its window", p1.get("expected"), held_in_window(api, far, end_of(d1)))
    e1 = p1["expected"]
    bal0 = balance(api, "11250")
    st, s1 = api.verb("gateway_payout", p1["name"], "submit")
    if not check("P1 submits", st == 200, (st, str(s1)[:300])):
        return
    n1 = record(s1).get("name") or p1["name"]
    eq("1-1250 after P1: down by what it expected", balance(api, "11250"), bal0 - e1)

    st, p2 = api.create("gateway_payout", {"covers_until": d2, "received_on": today.isoformat(), "received": 1})
    p2 = record(p2)
    if not check("chain: a second draft covering the next day saves", st in (200, 201) and p2.get("name"), (st, str(p2)[:300])):
        return
    p2 = api.get("gateway_payout", p2["name"])
    eq("P2 previous_until is P1's covers_until", p2.get("previous_until"), d1)
    eq("P2 expected counts only rows after P1's window end", p2.get("expected"), held_in_window(api, end_of(d1), end_of(d2)))
    eq("P2 expected: this scenario's 7.000 + 30.000 - 210 + 300 (adjustment), not the -5.000 payout row",
       p2["expected"] - held_in_window(api, end_of(d1), end_of(d2), "INV-CH"), 7_000 + 30_000 - 210 + 300)
    e2, received = p2["expected"], p2["expected"] + 500
    st, r = api.patch("gateway_payout", p2["name"], {"received": received})
    bal1 = balance(api, "11250")
    st, s2 = api.verb("gateway_payout", p2["name"], "submit")
    if not check("P2 submits", st == 200, (st, str(s2)[:300])):
        return
    n2 = record(s2).get("name") or p2["name"]
    lines = gl_of(api, "gateway_payout", n2)
    eq("received 500 above expected: Dr 1-1200 received, Cr 1-1250 expected, a credit line of 500 on 6-1200",
       lines, sorted([("11200", received, today.isoformat()), ("11250", -e2, today.isoformat()),
                      ("61200", -500, today.isoformat())]))
    eq("that journal balances", sum(a for _, a, _ in lines), 0)
    eq("1-1250 after P2: down by P2's expected only", balance(api, "11250"), bal1 - e2)

    # Two drafts for consecutive days, both saved while P2 is the last submitted payout
    st, a = api.create("gateway_payout", {"covers_until": d3, "received_on": today.isoformat(), "received": 1})
    st2, b = api.create("gateway_payout", {"covers_until": d4, "received_on": today.isoformat(), "received": 1})
    a, b = record(a), record(b)
    if not check("chain: two drafts for D3 and D4 save", st in (200, 201) and st2 in (200, 201) and a.get("name") and b.get("name"),
                 (st, st2, str(a)[:200], str(b)[:200])):
        return
    a, b = api.get("gateway_payout", a["name"]), api.get("gateway_payout", b["name"])
    eq("both start after P2", (a.get("previous_until"), b.get("previous_until")), (d2, d2))
    api.patch("gateway_payout", a["name"], {"received": a["expected"]})
    st, s3 = api.verb("gateway_payout", a["name"], "submit")
    check("the first of the two submits", st == 200, (st, str(s3)[:300]))
    st, r = api.verb("gateway_payout", b["name"], "submit")
    check("the other is stale (another payout was submitted after it was saved): refused, told to save again",
          st == 422 and any("simpan ulang" in m.lower() for m in messages(r)), (st, str(r)[:300]))
    eq("the refused submit booked nothing", gl_of(api, "gateway_payout", b["name"]), [])
    api.patch("gateway_payout", b["name"], {"note": "disimpan ulang"})
    eq("saved again, its previous_until is the one just submitted", api.get("gateway_payout", b["name"]).get("previous_until"), d3)

    # Cancel newest first, leaving the site as found: an earlier payout under a later one is refused
    n3 = record(s3).get("name") or a["name"]

    def refused_cancel(n, label):
        st, x = api.verb("gateway_payout", n, "cancel")
        check(f"chain: {label}: cancelling {n} is refused, cancel the newer one first",
              st == 422 and any("batalkan dulu pencairan yang lebih baru" in m.lower() for m in messages(x)), (st, str(x)[:300]))
        eq(f"chain: {label}: the refused cancel reversed nothing",
           api.find("gl_entry", f"voucher_type == 'gateway_payout' && voucher == '{n}' && entry == 'reverse'"), [])
        eq(f"chain: {label}: {n} stays submitted", api.get("gateway_payout", n).get("docstatus"), 1)

    refused_cancel(n1, "P1 under P2 and D3")
    st, x = api.verb("gateway_payout", n3, "cancel")
    check(f"chain: the newest ({n3}) cancels", st == 200, (st, str(x)[:300]))
    refused_cancel(n1, "P1 under P2")
    for n in (n2, n1):
        st, x = api.verb("gateway_payout", n, "cancel")
        check(f"chain: {n} cancels once nothing newer is submitted", st == 200, (st, str(x)[:300]))
    eq("1-1250 back to what it held before P1", balance(api, "11250"), bal0 + 0)


SCENARIOS = [scenario_dh_host_keys, scenario_dh_capture, scenario_dh_unknown, scenario_dh_refund, scenario_dh_unreadable, scenario_dh_pay_link,
             scenario_dh_books, scenario_dh_books_kinds, scenario_dh_payout, scenario_dh_payout_chain]
