"""Day-one scenarios of module shipping on demo-grosir: a delivery note sent by courier through Biteship.

Loaded by tests/day_one.py (bind() hands over its helpers), after the grosir scenarios (members and opening stock).
Nothing reaches Biteship: the site has no Biteship key, so Cek ongkir and Pesan kurir answer with the refused call's
reason, cancel_order stays in the kernel's job queue, where the scenarios read what would go, and Biteship's webhooks are fed to the flows as the connector emits them after its confirm with Biteship
(confirm: get_order, rangka-connectors biteship; the confirm itself is rangka-os TestConfirmedWebhook and the emits are
checked against fixtures by rangka connector test). The real hook route is used only where it sends nothing out: the
dashboard's empty test POST (handshake, 200) and a request without the header secret (401).

Covered: no sender address refuses the submit; a note by courier needs courier, service, weight, postal code and phone;
submit makes one shipment, Belum dipesan, sender from the location's address, and sends nothing to Biteship (booking is
the Cek ongkir and Pesan kurir buttons: their answers against a local Biteship are tests/day_one_action_calls.py); the
pick stays editable until Biteship has the order, then is locked; without keys Cek ongkir writes why; an own-driver
note makes none; Biteship's
confirmed status moves the shipment booked, picking up, on the way, delivered (delivered_at once), never back; the
waybill and driver arrive; a re-weigh changes the cost and tells head office once; an order that is not ours, or whose
order id differs, changes nothing; a delivered note cannot be cancelled; courier not found fails the shipment and tells
the sales manager; booking again by hand, and only one live shipment per note; Minta batal before Biteship's
confirmation cancels at once and a late confirmation is cancelled at Biteship; after confirmation it queues
cancel_order and Biteship's cancelled closes it without a problem notice; too late once the parcel is on its way; a note
whose parcel is with the courier cannot be cancelled, one whose shipments all ended can; the parcel label; the
hook's handshake and refusal.
"""
import json
import urllib.error
import urllib.request

H = {}
GUDANG, KANVAS = "OUT-01", "OUT-02"
MI, TEH = "BRG-0001", "BRG-0002"

MATRIX = {
    # module shipping (grosir): the warehouse and the sales manager book couriers; the booking flows run as whoever
    # submits the note or saves the shipment, so those roles create and write shipments (Biteship's fields are read_only)
    "shipment": {"head_office": {"read", "create", "write", "export", "print"}, "sales_manager": {"read", "create", "write", "export", "print"},
                 "finance_manager": {"read", "print"}, "warehouse_staff": {"read", "print"}, "field_sales": {"read"}},
    "shipping_origin": {"head_office": {"read", "create", "write", "delete"}, "sales_manager": {"read", "create", "write"}, "warehouse_staff": {"read"}},
    "shipment_guard": {"head_office": {"create"}, "sales_manager": {"create"}},   # never stored (a flow's refusal)
}


def bind(m):
    for k in ("ok", "fail", "gap", "check", "eq", "CTX", "Api", "installed", "check_print", "messages"):
        H[k] = getattr(m, k)
    globals().update(H)
    m.MATRIX.update(MATRIX)


# ---------- helpers

def rules(resp):
    return [e.get("rule") for e in (resp or {}).get("errors", [])] if isinstance(resp, dict) else []


def refused(st, resp, rule):
    return st in (409, 422) and rule in rules(resp)


def calls(api, action):
    """The kernel's queued calls to biteship.<action>: what would have gone to Biteship."""
    st, resp = api.call("GET", "/api/v1/system/jobs?kind=call&limit=500")
    out = []
    for j in (resp or {}).get("data", []) if st == 200 else []:
        args = j.get("args") or j.get("payload") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        if args.get("connector") == "biteship" and args.get("action") == action:
            out.append(args.get("input") or {})
    return out


def told(out, text):
    """How many notices of a flow run carry text, and to whom."""
    return sorted(n.get("to") for n in (out or {}).get("notifications", []) if text in n.get("text", ""))


def biteship(api, trigger, **event):
    """Run the flow of one Biteship webhook with the event the connector emits once Biteship confirmed it."""
    flow = {"order_status": "shipment_from_biteship_status", "order_price": "shipment_from_biteship_price",
            "order_waybill": "shipment_from_biteship_waybill"}[trigger]
    return api.call("POST", f"/api/v1/flows/{flow}/run", {"event": event})


def status_event(sh, status, **extra):
    e = {"event": "order.status", "shipment_ref": extra.pop("shipment_ref", "ord-" + sh), "reference": sh, "status": status,
         "notified_status": status, "tracking_id": "trk-" + sh, "waybill": extra.pop("waybill", None), "courier": "jne",
         "service": "reg", "price": extra.pop("price", 18000), "driver_name": None, "driver_phone": None, "driver_plate": None,
         "link": None, "delivered": status == "delivered", "failed": status in ("cancelled", "courier_not_found", "returned"),
         "on_the_way": status in ("picked", "dropping_off")}
    e.update(extra)
    return e


def hook(path, body=b"", headers=None):
    req = urllib.request.Request(CTX["kernel"].base + path, data=body, method="POST", headers=headers or {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def customer(api):
    """A customer of its own, so the credit holds and overdue invoices of the grosir scenarios never hold the notes."""
    if not CTX.get("ship_customer"):
        st, c = api.create("customer", {"customer_name": "Toko Kirim Kurir", "phone": "081300000000", "address": "Jl. Tujuan No. 2, Bandung",
                                        "credit_limit": 0})
        CTX["ship_customer"] = (c or {}).get("name")
    return CTX["ship_customer"]


def order(api, lines, po):
    st, so = api.create("customer_order", {"customer": customer(api), "po_number": po, "po_date": "2026-11-03",
                                           "items": [{"item": i, "qty": q} for i, q in lines]})
    st, so = api.verb("customer_order", so["name"], "submit")
    return so["name"]


def courier_note(hq, so, lines, outlet=GUDANG, **extra):
    body = {"customer_order": so, "outlet": outlet, "delivery_date": "2026-11-10", "items": [{"item": i, "qty": q} for i, q in lines],
            "ship_by": "courier", "courier_company": "JNE ", "courier_service": "REG", "parcel_weight": 4500,
            "destination_postal_code": "40617", "recipient_phone": "081300000000", "ship_to": "Jl. Tujuan No. 2, Bandung"}
    body.update(extra)
    return hq.create("delivery_note", body)


def shipments_of(api, dn):
    return api.find("shipment", f"delivery_note == '{dn}'", sort="name")


# ---------- scenarios

def scenario_shipping_book_on_submit(api):
    """Submit of a note by courier books Biteship: one shipment, one queued create_order."""
    hq, sm = CTX.get("hq"), CTX.get("sm")
    if hq is None or not installed(api, "shipment"):
        fail("shipping: members signed in and module installed", CTX.get("login_error") or "no shipment model")
        return
    so = order(api, [(MI, 6), (TEH, 4)], "KRM-1")
    st, dn = courier_note(hq, so, [(MI, 2)], parcel_weight=0)
    check("a note by courier without a weight -> 422 courier_parcel", refused(st, dn, "courier_parcel"), (st, dn))
    st, dn = courier_note(hq, so, [(MI, 2)], destination_postal_code="4061")
    check("a postal code that is not 5 digits -> 422 courier_destination", refused(st, dn, "courier_destination"), (st, dn))
    st, dn = courier_note(hq, so, [(MI, 2)], courier_service="")
    check("no courier service -> 422 courier_chosen", refused(st, dn, "courier_chosen"), (st, dn))
    st, dn = courier_note(hq, so, [(MI, 2)])
    if not check("a draft note by courier -> 201", st == 201, (st, dn)):
        return
    st, resp = hq.verb("delivery_note", dn["name"], "submit")
    check("the warehouse has no sender address yet: submit refused -> 422 no_origin, nothing booked",
          refused(st, resp, "no_origin") and not calls(api, "create_order") and api.get("delivery_note", dn["name"]).get("docstatus") == 0, (st, resp))
    st, o = api.create("shipping_origin", {"outlet": GUDANG, "contact_name": "Gudang Contoh", "contact_phone": "081100000000",
                                           "address": "Jl. Gudang No. 1, Bandung", "postal_code": "4013"})
    check("a sender postal code that is not 5 digits -> 422", refused(st, o, "postal_code_digits"), (st, o))
    st, o = api.create("shipping_origin", {"outlet": GUDANG, "contact_name": "Gudang Contoh", "contact_phone": "081100000000",
                                           "address": "Jl. Gudang No. 1, Bandung", "postal_code": "40132"})
    check("the warehouse's sender address -> 201, picked up by default", st == 201 and o.get("collection_method") == "pickup", (st, o))
    st, resp = hq.verb("delivery_note", dn["name"], "submit")
    if not check("submit again -> 200", st == 200, (st, resp)):
        return
    dn = resp["name"]
    sh = shipments_of(api, dn)
    check("one shipment for the note: Belum dipesan, the note's courier and service in Biteship's lower case as the pick, weight, recipient, sender copied",
          len(sh) == 1 and sh[0]["state"] == "new" and sh[0]["courier_company"] == "jne" and sh[0]["courier_service"] == "reg"
          and sh[0]["parcel_weight"] == 4500 and sh[0]["recipient_name"] == "Toko Kirim Kurir" and sh[0]["rates"] == []
          and sh[0]["origin_name"] == "Gudang Contoh" and sh[0]["origin_postal_code"] == "40132" and not sh[0].get("request_job"), sh)
    if not sh:
        return
    s = sh[0]
    check("the submit sends nothing to Biteship (booking is Pesan kurir)", not calls(api, "create_order") and not calls(api, "get_rates"), calls(api, "create_order"))
    CTX["ship_dn"], CTX["ship"] = dn, s["name"]
    st, r = hq.patch("shipment", s["name"], {"courier_company": "sicepat"})
    st2, r2 = hq.patch("shipment", s["name"], {"courier_company": "jne"})
    check("the pick is editable before booking (sicepat, then back to jne)", st == 200 and st2 == 200 and api.get("shipment", s["name"])["courier_company"] == "jne", (st, r, st2, r2))
    st, out = hq.call("POST", f"/api/v1/r/shipment/{Api.q(s['name'])}/actions/cek_ongkir", {})
    got = api.get("shipment", s["name"])
    check("Cek ongkir without a Biteship key: the refused call's reason on the shipment, no rates, still Belum dipesan",
          st == 200 and got["rates"] == [] and got["rates_error"].startswith("Cek ongkir gagal: ") and got["state"] == "new"
          and (out or {}).get("message", "").startswith("Cek ongkir gagal: "), (st, out, got))
    st, out = hq.call("POST", f"/api/v1/r/shipment/{Api.q(s['name'])}/actions/pesan_kurir", {})
    check("Pesan kurir is not offered without rates -> refused, nothing booked", st >= 400 and api.get("shipment", s["name"])["shipment_ref"] == "", (st, out))
    st, r = hq.patch("shipment", s["name"], {"state": "delivered", "waybill": "PALSU"})
    got = api.get("shipment", s["name"])
    check("people cannot move the state or write a waybill (read-only: refused or ignored)", got["state"] == "new" and got["waybill"] == "", (st, r, got))
    asep = CTX.get("asep")
    if asep:
        st, r = asep.create("shipment", {"delivery_note": dn})
        check("a salesman cannot book a courier -> 403", st == 403, (st, r))

    # an own-driver note: no shipment, no call
    st, own = hq.create("delivery_note", {"customer_order": so, "outlet": GUDANG, "items": [{"item": TEH, "qty": 1}], "driver": "Pak Dadang"})
    st, own = hq.verb("delivery_note", own["name"], "submit")
    check("a note with its own driver -> submitted, no shipment", st == 200 and not shipments_of(api, own["name"]), (st, own))
    CTX["own_dn"] = own.get("name")
    # insured note: Biteship insures the note's value with VAT
    st, ins = courier_note(hq, so, [(TEH, 1)], insure=True)
    st, ins = hq.verb("delivery_note", ins["name"], "submit")
    si = shipments_of(api, ins.get("name", "x"))
    ci = [c for c in calls(api, "create_order") if si and c.get("reference") == si[0]["name"]]
    check("an insured note: insured_value is the note's value with VAT, nothing sent", st == 200 and not ci and si[0]["insured_value"] > 0
          and si[0]["insured_value"] == api.get("delivery_note", ins["name"])["delivery_total"], (st, si, ci))
    CTX["ship_ins_dn"], CTX["ship_ins"] = ins.get("name"), (si[0]["name"] if si else None)


def scenario_shipping_status_to_delivered(api):
    """Biteship's confirmed statuses move the shipment to delivered; the waybill, driver and cost arrive."""
    s, dn, hq = CTX.get("ship"), CTX.get("ship_dn"), CTX.get("hq")
    if not s:
        fail("shipping: a booked shipment from the submit scenario", "none")
        return
    st, out = biteship(api, "order_status", **status_event(s, "confirmed"))
    got = api.get("shipment", s)
    check("confirmed -> Dipesan, Biteship's order id and cost", st == 200 and got["state"] == "booked" and got["shipment_ref"] == "ord-" + s
          and got["price"] == 18000 and got["courier_status"] == "confirmed", (st, out, got))
    st, r = hq.patch("shipment", s, {"courier_company": "sicepat"})
    check("once Biteship has the order the courier is locked -> 422 courier_locked", refused(st, r, "courier_locked")
          and api.get("shipment", s)["courier_company"] == "jne", (st, r))
    biteship(api, "order_status", **status_event(s, "allocated", driver_name="Kurir Contoh", driver_phone="081200000000", driver_plate="D 0000 XX"))
    got = api.get("shipment", s)
    check("allocated -> Kurir menjemput, with the driver", got["state"] == "picking_up" and got["driver_name"] == "Kurir Contoh" and got["driver_plate"] == "D 0000 XX", got)
    biteship(api, "order_waybill", event="order.waybill_id", shipment_ref="ord-" + s, reference=s, tracking_id="trk-" + s, waybill="WYB-" + s, status="picked")
    got = api.get("shipment", s)
    check("order.waybill_id -> the waybill, and picked -> Dalam perjalanan", got["waybill"] == "WYB-" + s and got["state"] == "on_the_way", got)
    check_print("label with the waybill", api, "shipment", s, "shipment_label", ["JNE", "REG", "WYB-" + s, "Gudang Contoh", "40617", "4.500 gram", dn, s],
                ["Resi belum terbit"])
    st, out = biteship(api, "order_price", event="order.price", shipment_ref="ord-" + s, reference=s, tracking_id="trk-" + s, waybill="WYB-" + s,
                       status="picked", price=27000, notified_price=27000, shipping_fee=27000, cod_fee=0, pod_fee=0)
    got = api.get("shipment", s)
    check("a re-weigh: the cost becomes 27.000 and head office is told (from 18000 to 27000)",
          got["price"] == 27000 and told(out, "dari Rp 18000 jadi") == ["head_office"], (got, out))
    st, out = biteship(api, "order_status", **status_event(s, "dropping_off", waybill="WYB-" + s, price=27000))
    check("the same cost again on the next status: no second notice", not told(out, "ongkir Biteship berubah"), out)
    st, out = biteship(api, "order_status", **status_event(s, "delivered", waybill="WYB-" + s, price=27000, link="https://track.example.test/x"))
    got = api.get("shipment", s)
    check("delivered -> Terkirim, with delivered_at and the tracking link (the acceptance of rangka-apps#175)",
          st == 200 and got["state"] == "delivered" and got.get("delivered_at") and got["tracking_link"] == "https://track.example.test/x", (st, out, got))
    at = got.get("delivered_at")
    biteship(api, "order_status", **status_event(s, "delivered", waybill="WYB-" + s, price=27000))
    eq("the same delivered again: delivered_at unchanged", api.get("shipment", s).get("delivered_at"), at)
    biteship(api, "order_status", **status_event(s, "dropping_off", waybill="WYB-" + s, price=27000))
    eq("a crossed older confirmation (dropping_off) after delivered: still Terkirim", api.get("shipment", s)["state"], "delivered")
    # orders that are not ours change nothing
    n = len(api.find("shipment", "true"))
    st, out = biteship(api, "order_status", **status_event("KRM-TIDAK-ADA", "delivered"))
    check("an order whose reference is no shipment (made in Biteship's dashboard): nothing changes", st == 200 and len(api.find("shipment", "true")) == n, (st, out))
    st, out = biteship(api, "order_status", **status_event(s, "returned", shipment_ref="ord-lain"))
    eq("another Biteship order id under our reference: nothing changes", api.get("shipment", s)["state"], "delivered")
    st, out = biteship(api, "order_status", **dict(status_event(s, "returned"), reference=""))
    check("an event without a reference does not run the flow", (out or {}).get("skipped") is True, out)
    # the delivered note cannot be cancelled
    st, resp = hq.verb("delivery_note", dn, "cancel")
    check("cancel of a delivered note -> refused (shipment_delivered)", refused(st, resp, "shipment_delivered"), (st, resp))
    if CTX.get("own_dn"):
        st, resp = hq.verb("delivery_note", CTX["own_dn"], "cancel")
        check("an own-driver note cancels as before -> 200", st == 200, (st, resp))


def scenario_shipping_failed_rebook_cancel(api):
    """Courier not found fails the shipment; staff book again; Minta batal before and after Biteship's confirmation."""
    hq, sm = CTX.get("hq"), CTX.get("sm")
    dn, s1 = CTX.get("ship_ins_dn"), CTX.get("ship_ins")
    if not s1:
        fail("shipping: the insured shipment from the submit scenario", "none")
        return
    st, resp = hq.verb("delivery_note", dn, "cancel")
    check("cancel of a note whose shipment waits for Biteship -> refused (shipment_live)", refused(st, resp, "shipment_live"), (st, resp))
    st, r = hq.create("shipment", {"delivery_note": dn})
    check("a second shipment while the first is live -> refused (shipment_exists)", refused(st, r, "shipment_exists"), (st, r))
    st, out = biteship(api, "order_status", **status_event(s1, "courier_not_found", price=15000))
    got = api.get("shipment", s1)
    check("courier_not_found -> Gagal, and the sales manager and head office are told", got["state"] == "failed"
          and told(out, "courier_not_found") == ["head_office", "sales_manager"], (got, out))
    st, out = biteship(api, "order_status", **status_event(s1, "courier_not_found", price=15000))
    check("the same failure again: told once", not told(out, "courier_not_found"), out)
    st, s2 = hq.create("shipment", {"delivery_note": dn})
    check("book again by hand -> 201, courier and parcel from the note, Belum dipesan, nothing sent until Pesan kurir",
          st == 201 and s2.get("courier_company") == "jne" and s2.get("parcel_weight") == 4500 and s2.get("state") == "new"
          and not [c for c in calls(api, "create_order") if c.get("reference") == s2.get("name")], (st, s2))
    if st != 201:
        return
    s2 = s2["name"]
    eq("the new shipment has its sender copied", api.get("shipment", s2)["origin_name"], "Gudang Contoh")
    # Minta batal before Biteship confirmed: cancelled at once; a late confirmation is cancelled at Biteship
    st, r = hq.patch("shipment", s2, {"cancel_requested": True, "cancel_reason": "Pelanggan minta ditunda"})
    got = api.get("shipment", s2)
    check("Minta batal before Biteship's confirmation -> Dibatalkan at once, nothing sent", st == 200 and got["state"] == "cancelled"
          and not [c for c in calls(api, "cancel_order") if c.get("shipment_ref") == "ord-" + s2], (st, r, got))
    biteship(api, "order_status", **status_event(s2, "confirmed"))
    got = api.get("shipment", s2)
    cc = [c for c in calls(api, "cancel_order") if c.get("shipment_ref") == "ord-" + s2]
    check("Biteship confirms it after all: the shipment stays Dibatalkan and cancel_order is queued", got["state"] == "cancelled" and len(cc) == 1, (got, cc))
    # a third shipment, confirmed, then Minta batal: cancel_order, then Biteship's cancelled closes it, no problem notice
    st, s3 = hq.create("shipment", {"delivery_note": dn})
    s3 = (s3 or {}).get("name")
    biteship(api, "order_status", **status_event(s3, "confirmed"))
    st, r = sm.patch("shipment", s3, {"cancel_requested": True})
    cc = [c for c in calls(api, "cancel_order") if c.get("shipment_ref") == "ord-" + s3]
    check("Minta batal after confirmation -> cancel_order queued for Biteship's order, reason others",
          st == 200 and len(cc) == 1 and cc[0].get("reason_code") == "others" and (api.get("shipment", s3).get("cancel_job") or 0) > 0, (st, r, cc))
    st, out = biteship(api, "order_status", **status_event(s3, "cancelled"))
    got = api.get("shipment", s3)
    check("Biteship's cancelled -> Dibatalkan, no problem notice (we asked)", got["state"] == "cancelled" and not (out or {}).get("notifications"), (got, out))
    # a fourth one on its way cannot be cancelled here
    st, s4 = hq.create("shipment", {"delivery_note": dn})
    s4 = (s4 or {}).get("name")
    biteship(api, "order_status", **status_event(s4, "picked", waybill="WYB-" + str(s4)))
    st, r = hq.patch("shipment", s4, {"cancel_requested": True})
    check("Minta batal once the parcel is on its way -> refused (cancel_too_late)", refused(st, r, "cancel_too_late")
          and not api.get("shipment", s4).get("cancel_requested"), (st, r))
    st, resp = hq.verb("delivery_note", dn, "cancel")
    check("the note cannot be cancelled while its parcel is on the way", refused(st, resp, "shipment_live"), (st, resp))
    biteship(api, "order_status", **status_event(s4, "return_in_transit", waybill="WYB-" + str(s4)))
    eq("return_in_transit -> Dikembalikan", api.get("shipment", s4)["state"], "returning")
    st, resp = hq.verb("delivery_note", dn, "cancel")
    check("still not while the parcel is coming back", refused(st, resp, "shipment_live"), (st, resp))
    biteship(api, "order_status", **status_event(s4, "returned", waybill="WYB-" + str(s4)))
    eq("returned -> Sudah kembali", api.get("shipment", s4)["state"], "returned")
    st, resp = hq.verb("delivery_note", dn, "cancel")
    check("every shipment of the note ended (failed, cancelled, returned): the note cancels -> 200", st == 200, (st, resp))
    # a shipment for a note that is not submitted, or not by courier
    st, draft = courier_note(hq, order(api, [(MI, 1)], "KRM-DRAF"), [(MI, 1)])
    st, r = hq.create("shipment", {"delivery_note": draft.get("name", "x")})
    check("a shipment for a draft note -> refused (not_by_courier)", refused(st, r, "not_by_courier"), (st, r))
    hq.call("DELETE", f"/api/v1/r/delivery_note/{Api.q(draft.get('name', 'x'))}")
    own = CTX.get("own_dn")
    if own:
        st, r = hq.create("shipment", {"delivery_note": own})
        check("a shipment for an own-driver note -> 422 (no courier to book)", st == 422, (st, r))


def scenario_shipping_label_and_hook(api):
    """The label before the waybill; the hook answers Biteship's empty test POST and refuses a request without the secret."""
    hq = CTX.get("hq")
    so = order(api, [(MI, 1)], "KRM-LABEL")
    st, dn = courier_note(hq, so, [(MI, 1)])
    st, dn = hq.verb("delivery_note", dn["name"], "submit")
    sh = shipments_of(api, dn.get("name", "x"))
    if sh:
        check_print("label before the waybill", api, "shipment", sh[0]["name"], "shipment_label",
                    ["Resi belum terbit", sh[0]["name"], "Gudang Contoh"], ["Diasuransikan"])
    org = CTX.get("org") or "niaga_contoh"
    n = len(api.find("shipment", "true"))
    eq("Biteship's empty test POST when the webhook is saved -> 200 (handshake), nothing runs",
       (hook(f"/hooks/{org}/biteship/order_status"), len(api.find("shipment", "true"))), (200, n))
    eq("a status POST without x-biteship-secret -> 401, nothing confirmed or run",
       hook(f"/hooks/{org}/biteship/order_status", json.dumps({"event": "order.status", "order_id": "ord-x", "status": "delivered"}).encode()), 401)
    eq("the same with a wrong secret -> 401", hook(f"/hooks/{org}/biteship/order_waybill", json.dumps({"order_id": "ord-x"}).encode(),
                                                    {"Content-Type": "application/json", "x-biteship-secret": "salah"}), 401)


SCENARIOS = [scenario_shipping_book_on_submit, scenario_shipping_status_to_delivered, scenario_shipping_failed_rebook_cancel,
             scenario_shipping_label_and_hook]
