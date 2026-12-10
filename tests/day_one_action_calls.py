#!/usr/bin/env python3
"""Day one with vendors that answer: Cek ongkir and Pesan kurir (module shipping) against a local Biteship, and the
account check of payout lines (module payouts) against Flip's local mock (rangka-os contract 0139, action calls).

    python3 tests/day_one_action_calls.py [--keep]

The real connectors answer: rangka-connectors biteship and flip, their actions, inputs and declared outputs as they
are. Only where they send changes: a copy of the connectors folder is made in the throwaway state with Biteship's base
URL and Flip's sandbox api_base pointing at 127.0.0.1 (and 127.0.0.1 added to Flip's hosts). The kernel sends a secret
only over https, so both mocks speak TLS with a certificate made for this run, which the kernel trusts through
SSL_CERT_FILE. Nothing leaves the machine; the keys are dummies.

- Biteship: tests/biteship_mock.py, whose rates are rangka-connectors biteship/fixtures/get_rates.json (jne reg 18.000,
  sicepat reg 15.000); destination postal code 99999 is a route no courier serves (400); /simulate/refuse_next_order
  makes the next booking fail (400).
- Flip: rangka-connectors flip/mock/flip_mock.py run in this process over TLS (its dummy accounts answer SUCCESS,
  SUSPECTED_ACCOUNT, BLACK_LISTED, INVALID_ACCOUNT_NUMBER; any other number SUCCESS with a made-up holder). One
  addition here: account bca 9999999999 is refused with 422 VALIDATION_ERROR, as Flip refuses an account number it
  cannot take, so a failed call shows on its line. Transfers are signed by the kernel with a key pair made for the run
  and checked by the mock; its callbacks go to the kernel's webhook.

demo-grosir (shipping): a note by courier makes a shipment Belum dipesan; Cek ongkir writes Biteship's rates exactly;
a pick that is not one of the rates is refused; Pesan kurir books the pick and writes order id, tracking id, waybill,
price, quoted_price and status; the booked courier is locked and the buttons are gone; a webhook still moves it; a
route without couriers writes the refusal; a refused booking writes it and the shipment can be booked again.
demo-manpower (payouts): a supplier batch of six lines is submitted; every account is checked with Flip one call after
the other, a refused call does not stop the batch; each line has Flip's holder, status, payable and mismatch exactly;
Cek rekening asks again; the owner is told and approves; Flip's refusals are held, the other four are sent as signed
transfers with the line as the key; Flip's DONE callbacks close them and the batch reconciles.

Each check is ok or fail (tests/day_one.py helpers); the last line reads `N ok · M gaps · K failed`, exit 1 on a fail.
"""
import argparse
import atexit
import io
import json
import os
import shutil
import signal
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_argv, sys.argv = sys.argv, [sys.argv[0]]
import day_one as D  # noqa: E402
import day_one_grosir  # noqa: E402
import day_one_payouts as P  # noqa: E402
import day_one_payroll  # noqa: E402
import day_one_shipping as S  # noqa: E402
import biteship_mock  # noqa: E402
sys.argv = _argv

ok, fail, check, eq, Api, CTX = D.ok, D.fail, D.check, D.eq, D.Api, D.CTX

BITESHIP_KEY = "biteship_test.dummy-key"
FLIP_SECRET, FLIP_TOKEN = "dummy-secret-key", "dummy-validation-token"
REFUSED_ACCOUNT = ("bca", "9999999999")
RATE_KEYS = ("courier_company", "courier_name", "courier_service", "service_name", "duration", "price")


def rec(x):
    return ((x or {}).get("record") or x or {}) if isinstance(x, dict) else {}


def run(cmd):
    subprocess.run(cmd, check=True, capture_output=True)


def tls_files(state):
    """A certificate for 127.0.0.1 (the mocks) and an RSA key pair for Flip's signature, made for this run."""
    d = os.path.join(state, "keys")
    os.makedirs(d)
    cert, key = os.path.join(d, "cert.pem"), os.path.join(d, "key.pem")
    run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert, "-days", "1",
         "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"])
    priv, pub = os.path.join(d, "flip_private.pem"), os.path.join(d, "flip_public.pem")
    run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", priv])
    run(["openssl", "pkey", "-in", priv, "-pubout", "-out", pub])
    return cert, key, priv, pub


def patched_connectors(state, connectors, biteship_port, flip_port):
    """The connectors folder with Biteship's and Flip's sandbox base URLs on the local mocks; nothing else changes."""
    dst = os.path.join(state, "connectors")
    shutil.copytree(connectors, dst, ignore=shutil.ignore_patterns(".git"))
    p = os.path.join(dst, "biteship", "connector.rk")
    src = open(p).read()
    assert src.count("https://api.biteship.com/") >= 6, "biteship: base URL not found"
    open(p, "w").write(src.replace("https://api.biteship.com/", f"https://127.0.0.1:{biteship_port}/"))
    p = os.path.join(dst, "flip", "connector.rk")
    src = open(p).read()
    for old, new in (("api_base: 'https://api-sandbox.flip.id/api'", f"api_base: 'https://127.0.0.1:{flip_port}/api'"),
                     ("hosts: [api-sandbox.flip.id, bigflip.id]", "hosts: [api-sandbox.flip.id, bigflip.id, 127.0.0.1]")):
        assert old in src, f"flip: {old} not found"
        src = src.replace(old, new)
    open(p, "w").write(src)
    return dst


def site_copy(state, site):
    """A throwaway copy of the site whose system.rk gives Biteship and Flip their keys (secrets driver env: keys come
    from system.rk connector_auth only), the values in this process's environment."""
    dst = os.path.join(state, "site", site)
    shutil.copytree(os.path.join(D.ROOT, "examples", "sites", site), dst)
    p = os.path.join(dst, "system.rk")
    lines = [l for l in open(p).read().split("\n") if not l.strip().startswith(("flip:", "biteship:"))]
    keys = ["  biteship: {api_key: '${BITESHIP_API_KEY}'}",
            "  flip: {secret_key: '${FLIP_SECRET_KEY}', private_key: '${FLIP_PRIVATE_KEY}', validation_token: '${FLIP_VALIDATION_TOKEN}'}"]
    if "connector_auth:" in lines:
        i = lines.index("connector_auth:") + 1
        lines[i:i] = keys
    else:
        lines += ["connector_auth:"] + keys
    open(p, "w").write("\n".join(lines))
    return dst


def press(cl, model, name, action):
    return cl.call("POST", f"/api/v1/r/{model}/{Api.q(name)}/actions/{action}", {})


def rules(resp):
    return S.rules(resp)


def wait_for(fn, timeout=30):
    return P.wait_for(fn, timeout)


def start(site, state, connectors, extra_env):
    os.environ.update(extra_env)
    k = D.Kernel(site, state, site_dir=site_copy(state, site))
    atexit.register(k.stop)
    k.start()
    CTX.clear()
    CTX["kernel"], CTX["site"] = k, site
    return k


# ---------- Biteship: Cek ongkir and Pesan kurir

def shipping(api, k, bs, pricing):
    day_one_grosir.setup_demo_grosir(api, k)
    hq = CTX.get("hq")
    if hq is None:
        fail("shipping: members signed in", CTX.get("login_error"))
        return
    st, o = api.create("shipping_origin", {"outlet": S.GUDANG, "contact_name": "Gudang Contoh", "contact_phone": "081100000000",
                                           "address": "Jl. Gudang No. 1, Bandung", "postal_code": "40132"})
    check("shipping: the warehouse's sender address", st == 201, (st, o))

    def shipment_for(po, **note):
        so = S.order(api, [(S.MI, 2)], po)
        st, dn = S.courier_note(hq, so, [(S.MI, 1)], **note)
        st, resp = hq.verb("delivery_note", (dn or {}).get("name", "x"), "submit")
        sh = S.shipments_of(api, rec(resp).get("name", "x")) if st == 200 else []
        return (sh[0] if sh else None), rec(resp).get("name")

    s, dn = shipment_for("AC-1")
    if not check("shipping: a submitted note by courier has one shipment, Belum dipesan, nothing asked of Biteship yet",
                 s is not None and s["state"] == "new" and s["rates"] == [] and not bs.calls, (s, bs.calls)):
        return
    name = s["name"]
    st, out = press(hq, "shipment", name, "cek_ongkir")
    got = rec(out)
    want = [{"courier_company": p["courier_code"], "courier_name": p["courier_name"], "courier_service": p["courier_service_code"],
             "service_name": p["courier_service_name"], "duration": p["duration"], "price": p["price"]} for p in pricing]
    eq("Cek ongkir: 200, the record comes back with Biteship's rates, one row per courier service, exactly",
       (st, [{k_: r.get(k_) for k_ in RATE_KEYS} for r in got.get("rates") or []], got.get("rates_error")), (200, want, ""))
    eq("Cek ongkir: the flow's message", (out or {}).get("message"),
       f"Ada {len(pricing)} pilihan kurir; isi kurir dan layanan dari salah satunya, lalu Pesan kurir")
    eq("Cek ongkir: the shipment holds the same rows", [{k_: r.get(k_) for k_ in RATE_KEYS} for r in api.get("shipment", name)["rates"]], want)
    body = bs.calls[-1]["body"] if bs.calls else {}
    eq("Cek ongkir: Biteship was asked once for this parcel (sender and destination postal codes, couriers from the connector's setting, one package)",
       ([c["path"] for c in bs.calls], body.get("origin_postal_code"), body.get("destination_postal_code"), body.get("couriers"),
        body.get("items"), "origin_area_id" in body),
       (["/v1/rates/couriers"], 40132, 40617, "jne,jnt,sicepat,anteraja,gojek,grab",
        [{"name": "Surat jalan " + dn, "value": round(s["package_value"]), "quantity": 1, "weight": 4500}], False))

    st, r = hq.patch("shipment", name, {"courier_company": "anteraja", "courier_service": "reg"})
    st, out = press(hq, "shipment", name, "pesan_kurir")
    check("Pesan kurir: a courier that is not one of the rates (anteraja reg) -> 422 rate_not_offered, nothing booked",
          st == 422 and "rate_not_offered" in rules(out) and len(bs.orders) == 0 and api.get("shipment", name)["shipment_ref"] == "", (st, out))
    st, r = hq.patch("shipment", name, {"courier_company": "sicepat", "courier_service": "reg"})
    check("the person picks sicepat reg from the rates", st == 200, (st, r))
    st, out = press(hq, "shipment", name, "pesan_kurir")
    got = rec(out)
    eq("Pesan kurir: 200 and the order is on the shipment at once (order id, tracking id, waybill, price, quoted_price, status)",
       (st, got.get("state"), got.get("courier_status"), got.get("shipment_ref"), got.get("tracking_id"), got.get("waybill"),
        got.get("price"), got.get("quoted_price"), got.get("book_error")),
       (200, "booked", "confirmed", "ord-" + name, "trk-" + name, "WYB-" + name, 15000, 15000, ""))
    eq("Pesan kurir: the flow's message", (out or {}).get("message"), f"Kurir dipesan: sicepat reg, ongkir Rp 15000, resi WYB-{name}")
    order = bs.orders.get(name, {})
    ob = next((c["body"] for c in bs.calls if c["path"] == "/v1/orders"), {})
    eq("Pesan kurir: Biteship got one order: our reference, the pick, sender and recipient, one package",
       (len(bs.orders), ob.get("reference_id"), ob.get("courier_company"), ob.get("courier_type"), ob.get("origin_postal_code"),
        ob.get("destination_postal_code"), ob.get("origin_contact_name"), ob.get("destination_contact_phone"), ob.get("delivery_type")),
       (1, name, "sicepat", "reg", 40132, 40617, "Gudang Contoh", "081300000000", "now"))
    check("Pesan kurir: the order's price is the rate's", order.get("price") == 15000, order)
    st, r = hq.patch("shipment", name, {"courier_company": "jne"})
    check("a booked shipment keeps its courier -> 422 courier_locked", st == 422 and "courier_locked" in rules(r), (st, r))
    st, out = press(hq, "shipment", name, "cek_ongkir")
    st2, out2 = press(hq, "shipment", name, "pesan_kurir")
    check("the buttons are gone once booked (Cek ongkir and Pesan kurir refused, Biteship not asked again)",
          st >= 400 and st2 >= 400 and len(bs.orders) == 1 and len([c for c in bs.calls if c["path"] == "/v1/rates/couriers"]) == 1, (st, out, st2, out2))
    st, out = S.biteship(api, "order_status", **S.status_event(name, "delivered", shipment_ref="ord-" + name, waybill="WYB-" + name, price=15000))
    got = api.get("shipment", name)
    eq("Biteship's webhook still moves the booked shipment (delivered)", (st, got["state"], got["price"], got["quoted_price"]),
       (200, "delivered", 15000, 15000))

    # a route no courier serves: the refusal is written, no rows
    s2, _ = shipment_for("AC-2", destination_postal_code="99999")
    if s2:
        st, out = press(hq, "shipment", s2["name"], "cek_ongkir")
        got = api.get("shipment", s2["name"])
        eq("Cek ongkir to a route without couriers: 200, Biteship's refusal on the shipment, no rows, still Belum dipesan",
           (st, got["rates"], got["rates_error"], got["state"], (out or {}).get("message")),
           (200, [], EXPECT["rates_refused"], "new", EXPECT["rates_refused"]))
    else:
        fail("shipping: the second note's shipment", "none")

    # a booking Biteship refuses: the reason is written, the shipment can be booked again
    s3, _ = shipment_for("AC-3")
    if s3:
        press(hq, "shipment", s3["name"], "cek_ongkir")
        req = urllib.request.Request(f"https://127.0.0.1:{bs_port(bs)}/simulate/refuse_next_order?message=Courier+is+not+available+at+the+moment",
                                     data=b"", method="POST")
        urllib.request.urlopen(req, context=CTX["mock_tls"], timeout=5).read()
        st, out = press(hq, "shipment", s3["name"], "pesan_kurir")
        got = api.get("shipment", s3["name"])
        eq("Pesan kurir refused by Biteship: 200, the reason on the shipment, still Belum dipesan, no order id",
           (st, got["book_error"], got["state"], got["shipment_ref"], got["quoted_price"], (out or {}).get("message")),
           (200, EXPECT["book_refused"], "new", "", 0, EXPECT["book_refused"]))
        st, out = press(hq, "shipment", s3["name"], "pesan_kurir")
        got = rec(out)
        eq("Pesan kurir again: the note's own pick (jne reg) is booked under the same reference, the error cleared",
           (st, got.get("state"), got.get("shipment_ref"), got.get("waybill"), got.get("price"), got.get("quoted_price"), got.get("book_error")),
           (200, "booked", "ord-" + s3["name"], "WYB-" + s3["name"], 18000, 18000, ""))
    else:
        fail("shipping: the third note's shipment", "none")


def bs_port(bs):
    return CTX["biteship_port"]


# What a refused call says, as the kernel hands it to on_fail (connector.action, the HTTP status and the vendor's answer).
EXPECT = {}


# ---------- Flip: account inquiry on payout lines

class RefusingFlip:
    """flip_mock's handler with one account Flip refuses (422 VALIDATION_ERROR), so a failed call reaches its line."""

    @staticmethod
    def handler(flip_mock):
        base = flip_mock.Handler

        class H(base):
            def do_POST(self):
                if urllib.parse.urlsplit(self.path).path == "/api/v2/disbursement/bank-account-inquiry":
                    n = int(self.headers.get("Content-Length") or 0)
                    raw = self.rfile.read(n)
                    try:
                        body = json.loads(raw) if raw else {}
                    except ValueError:
                        body = {}
                    if (str(body.get("bank_code")), str(body.get("account_number"))) == REFUSED_ACCOUNT:
                        if not self.gate("POST", raw):
                            return
                        return self.answer(422, {"code": "VALIDATION_ERROR", "errors": [
                            {"attribute": "account_number", "code": 1012, "message": "Account number is not valid"}]})
                    self.rfile = io.BytesIO(raw)   # the mock reads the body again
                return base.do_POST(self)
        return H


def payouts(api, k, flip, flip_calls):
    day_one_payroll.setup_demo_manpower(api, k)
    fm = CTX.get("fm")
    if fm is None:
        fail("payouts: finance signed in", CTX.get("login_error"))
        return
    st, v = api.create("vendor", {"vendor_name": "CV Contoh Rekening"})
    vendor = (v or {}).get("name", "")
    rows = [  # (bank, account, expected holder, amount) -> Flip's (holder, status, payable), mismatch, refused call
        ("bri", "570000002233331", "Dummy Bank Account BRI A", 100_000),
        ("bni", "6700012348", "Budi Santoso", 200_000),
        ("bri", "570000002233333", "Dummy Bank Account BRI C", 300_000),
        ("mandiri", "1360006473002", "Dummy Bank Account Mandiri B", 400_000),
        (REFUSED_ACCOUNT[0], REFUSED_ACCOUNT[1], "Rekening Ditolak", 500_000),
        ("bca", "5465327020", "Siti Rahayu", 600_000),
    ]
    st, b = fm.create("payout_batch", {"kind": "supplier", "remark": "Uji rekening",
                                       "rows": [{"payee": h, "vendor": vendor, "bank_code": bk, "account_number": acc, "account_holder": h, "amount": amt}
                                                for bk, acc, h, amt in rows]})
    if not check("payouts: finance drafts a supplier batch of six transfers", st == 201, (st, b)):
        return
    before = len(P.flow_approval(api))
    st, resp = P.submit_batch(fm, b["name"])
    B = rec(resp).get("name", "")
    if not check("payouts: finance submits it", st == 200 and rec(resp).get("state") == "submitted", (st, resp)):
        return
    t0 = time.time()
    P.approval_after(api, before, timeout=60)
    check("payouts: every account checked with Flip, then the owner is asked", len(P.flow_approval(api)) == before + 1, P.flow_approval(api))
    print(f"timing: six account checks and the approval request in {time.time() - t0:.1f}s")
    lines = P.lines_of(api, B)
    names = [l["name"] for l in lines]
    want = [
        ("Dummy Bank Account BRI A", "SUCCESS", True, False, ""),
        ("Dummy Bank Account BNI D", "SUSPECTED_ACCOUNT", True, True, ""),
        ("Dummy Bank Account BRI C", "BLACK_LISTED", False, False, ""),
        ("Dummy Bank Account Mandiri B", "INVALID_ACCOUNT_NUMBER", False, False, ""),
        ("", "", False, False, EXPECT["inquiry_refused"]),
        ("PENERIMA 7020", "SUCCESS", True, True, ""),
    ]
    eq("payouts: each line has Flip's answer exactly (holder, status, payable, name differs, failed call), all still waiting",
       [(l["bank_holder"], l["inquiry_status"], l["inquiry_payable"], l["holder_mismatch"], l["inquiry_error"], l["status"]) for l in lines],
       [w + ("pending",) for w in want])
    check("payouts: every line has when it was checked", all(l.get("inquired_at") for l in lines), [l.get("inquired_at") for l in lines])
    inq = [c for c in flip_calls() if c["path"] == "/api/v2/disbursement/bank-account-inquiry"]
    eq("payouts: Flip was asked once per line, one after the other in line order, INQ-<line> as the key",
       [(json.loads(c["body"]).get("account_number"), json.loads(c["body"]).get("inquiry_key")) for c in inq],
       [(r[1], "INQ-" + n) for r, n in zip(rows, names)])
    st, resp = api.call("GET", "/api/v1/notices?limit=200")
    check("payouts: the owner is told that some accounts need a look", st == 200 and any(
        n.get("kind", "").endswith("payout_accounts_checked") for n in (resp or {}).get("data", [])), (st, resp))

    st, out = press(fm, "payout_line", names[1], "cek_rekening")
    eq("Cek rekening on one line: 200, the holder and the difference in the message",
       (st, (out or {}).get("message"), rec(out).get("bank_holder"), rec(out).get("inquiry_status"), rec(out).get("holder_mismatch")),
       (200, "Nama di bank: Dummy Bank Account BNI D (SUSPECTED_ACCOUNT); berbeda dengan Budi Santoso", "Dummy Bank Account BNI D", "SUSPECTED_ACCOUNT", True))
    st, out = press(fm, "payout_line", names[4], "cek_rekening")
    eq("Cek rekening on the refused account: 200, Flip's refusal on the line", (st, (out or {}).get("message"), rec(out).get("inquiry_error")),
       (200, EXPECT["inquiry_refused"], EXPECT["inquiry_refused"]))
    eq("payouts: two more inquiries at Flip", len([c for c in flip_calls() if c["path"] == "/api/v2/disbursement/bank-account-inquiry"]), 8)

    P.approve_latest(api, "payouts")
    sent = [names[i] for i in (0, 1, 4, 5)]
    got = wait_for(lambda: len([c for c in flip_calls() if c["path"] == "/api/v3/disbursement"]) >= 4, timeout=30)
    keys = sorted(c["headers"].get("idempotency-key") or c["headers"].get("Idempotency-Key") for c in flip_calls() if c["path"] == "/api/v3/disbursement")
    eq("payouts: after the approval four signed transfers reach Flip, the line's name as the key (the refused accounts held back)",
       keys, sent)
    lines = P.lines_of(api, B)
    eq("payouts: Flip's refusals are held with the reason, the rest sent; the batch is with Flip",
       ([(l["status"], l["failure_reason"]) for l in lines], P.rec(api.get("payout_batch", B)).get("state")),
       ([("sent", ""), ("sent", ""), ("held", "Rekening ditolak Flip saat dicek: BLACK_LISTED"),
         ("held", "Rekening ditolak Flip saat dicek: INVALID_ACCOUNT_NUMBER"), ("sent", ""), ("sent", "")], "sent"))
    flip.hook_url = f"{k.base}/hooks/{CTX['org']}/flip/disbursement_done"
    for n in sent:
        tid = flip.by_key.get(n)
        req = urllib.request.Request(f"https://127.0.0.1:{CTX['flip_port']}/simulate/done/{tid}", data=b"", method="POST")
        urllib.request.urlopen(req, context=CTX["mock_tls"], timeout=15).read()
    wait_for(lambda: P.rec(api.get("payout_batch", B)).get("state") == "reconciled", timeout=30)
    lines = P.lines_of(api, B)
    eq("payouts: Flip's DONE callbacks pay the four lines and the batch reconciles (held lines are not open)",
       ([l["status"] for l in lines], P.rec(api.get("payout_batch", B)).get("state")),
       (["paid", "paid", "held", "held", "paid", "paid"], "reconciled"))
    eq("payouts: Flip took each callback (200)", [c["answer"] for c in flip.callbacks], [200, 200, 200, 200])
    pays = [P.rec(api.get("payment", l.get("payment") or "x")) for l in lines if l["status"] == "paid"]
    eq("payouts: each paid supplier line without a bill drafts its payment (pay, transfer, the line's amount, no allocation)",
       [(p_.get("docstatus"), p_.get("direction"), p_.get("vendor"), p_.get("amount"), p_.get("allocations")) for p_ in pays],
       [(0, "pay", vendor, r[3], []) for i, r in enumerate(rows) if i in (0, 1, 4, 5)])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--only", choices=["shipping", "payouts"], default="")
    a = ap.parse_args()
    state = tempfile.mkdtemp(prefix="day-one-ac-")
    _, _, connectors = D.lib_env()
    cert, key, priv, pub = tls_files(state)
    CTX_static = {"flip_private": priv}

    pricing = json.load(open(os.path.join(connectors, "biteship", "fixtures", "get_rates.json")))["pricing"]
    bsrv, bs = biteship_mock.serve(BITESHIP_KEY, pricing, cert, key)
    sys.path.insert(0, os.path.join(connectors, "flip", "mock"))
    import flip_mock  # noqa: E402  (rangka-connectors flip/mock, imported from the checkout)
    flip = flip_mock.Flip(FLIP_SECRET, FLIP_TOKEN, pub)
    from http.server import ThreadingHTTPServer
    import threading
    fsrv = ThreadingHTTPServer(("127.0.0.1", 0), type("BoundFlip", (RefusingFlip.handler(flip_mock),), {"flip": flip}))
    sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    sctx.load_cert_chain(cert, key)
    fsrv.socket = sctx.wrap_socket(fsrv.socket, server_side=True)
    threading.Thread(target=fsrv.serve_forever, daemon=True).start()
    cctx = ssl.create_default_context(cafile=cert)
    patched = patched_connectors(state, connectors, bsrv.server_port, fsrv.server_port)
    env = {"CONNECTORS": patched, "SSL_CERT_FILE": cert, "BITESHIP_API_KEY": BITESHIP_KEY, "FLIP_SECRET_KEY": FLIP_SECRET,
           "FLIP_PRIVATE_KEY": open(priv).read(), "FLIP_VALIDATION_TOKEN": FLIP_TOKEN}

    def statics():
        CTX.update(CTX_static, mock_tls=cctx, biteship_port=bsrv.server_port, flip_port=fsrv.server_port)

    # the refusals as the kernel words them: connector.action, the HTTP status, then Biteship's or Flip's own answer
    EXPECT["rates_refused"] = 'Cek ongkir gagal: biteship.get_rates: HTTP 400: {"success": false, "error": "No courier available for this route", "code": 40001010}'
    EXPECT["book_refused"] = 'Pesan kurir gagal: biteship.create_order: HTTP 400: {"success": false, "error": "Courier is not available at the moment", "code": 40002099}'
    EXPECT["inquiry_refused"] = 'Cek rekening gagal: flip.bank_account_inquiry: HTTP 422: {"code": "VALIDATION_ERROR", "errors": [{"attribute": "account_number", "code": 1012, "message": "Account number is not valid"}]}'

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    for site, fn in (("demo-grosir", lambda api, k: shipping(api, k, bs, pricing)),
                     ("demo-manpower", lambda api, k: payouts(api, k, flip, lambda: flip.calls))):
        if a.only and not site.endswith({"shipping": "grosir", "payouts": "manpower"}[a.only]):
            continue
        sd = os.path.join(state, site)
        os.makedirs(sd)
        k = start(site, sd, patched, env)
        statics()
        CTX["org"] = D.SITE_ORGS[site][0][0]
        api = Api(k.base)
        try:
            fn(api, k)
        except Exception as e:  # a crashed part is a failure, not a silent pass
            tb = e.__traceback__
            while tb.tb_next:
                tb = tb.tb_next
            fail(f"{site}: {fn.__name__}", f"{type(e).__name__}: {e} (line {tb.tb_lineno})")
        k.stop()
    bsrv.shutdown()
    fsrv.shutdown()
    _, n_gap, n_fail = D.report()
    if n_fail:
        print(f"kept for a look: {state} (serve.log of each site)")
    else:
        shutil.rmtree(state, ignore_errors=True)
    sys.exit(1 if n_fail else 0)


if __name__ == "__main__":
    main()
