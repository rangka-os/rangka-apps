#!/usr/bin/env python3
"""A local stand-in for Biteship's rates and orders API as connector `biteship` (rangka-connectors) calls it, for
tests/day_one_action_calls.py: Cek ongkir and Pesan kurir without a Biteship account. Stdlib only, 127.0.0.1 only.

    from biteship_mock import serve
    srv, bs = serve(api_key="biteship_test.dummy", pricing=[...], certfile=..., keyfile=...)

Rules (biteship.com/docs/api: rates/retrieve, orders/create, orders/delete; the answers have the shapes of
rangka-connectors biteship/fixtures/get_rates.json and create_order.json):

- Every call: the Authorization header must be the API key (as is or as "Bearer <key>"), else 401
  {success: false, error, code: 40101001}.
- POST /v1/rates/couriers: items required (400 code 40001001). The pricing rows given to serve() are the answer
  (Biteship's final price per courier service). destination_postal_code 99999 is a route no courier serves: 400
  {success: false, error: "No courier available for this route", code: 40001010}.
- POST /v1/orders: reference_id, courier_company, courier_type and items required (400 code 40002001); a reference_id
  already used is refused (400 code 40002020, "Reference id has already been used"), as Biteship does; a courier and
  service that is not one of the pricing rows is refused (400 code 40002030). The order: id ord-<reference_id>, the
  courier's tracking id trk-<reference_id> and waybill WYB-<reference_id>, the row's price, status confirmed.
  POST /simulate/refuse_next_order?message=... makes the next order answer 400 code 40002099 with that message.
- POST /v1/orders/<id>/cancel: status cancelled.
- GET /calls: every request (Authorization redacted), GET /healthz.
"""
from __future__ import annotations

import json
import ssl
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

NO_ROUTE_POSTAL_CODE = 99999


class Biteship:
    def __init__(self, api_key: str, pricing: list[dict]):
        self.api_key, self.pricing = api_key, pricing
        self.orders: dict[str, dict] = {}       # reference_id -> order
        self.calls: list[dict] = []
        self.refuse_next: str | None = None
        self.lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    bs: Biteship = None

    def log_message(self, *a):
        pass

    def answer(self, status: int, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def error(self, status: int, code: int, message: str):
        self.answer(status, {"success": False, "error": message, "code": code})

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        if u.path == "/healthz":
            return self.answer(200, {"ok": True})
        if u.path == "/calls":
            return self.answer(200, {"calls": self.bs.calls})
        self.error(404, 40400001, "Not found")

    def do_POST(self):
        bs = self.bs
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        u = urllib.parse.urlsplit(self.path)
        if u.path == "/simulate/refuse_next_order":
            bs.refuse_next = dict(urllib.parse.parse_qsl(u.query)).get("message", "Courier is not available at the moment")
            return self.answer(200, {"ok": True})
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            return self.error(400, 40000001, "Body is not JSON")
        with bs.lock:
            bs.calls.append({"method": "POST", "path": u.path, "body": body})
        auth = self.headers.get("Authorization", "")
        if auth not in (bs.api_key, "Bearer " + bs.api_key):
            return self.error(401, 40101001, "Authentication failed")
        if u.path == "/v1/rates/couriers":
            return self.rates(body)
        if u.path == "/v1/orders":
            return self.order(body)
        parts = u.path.split("/")
        if len(parts) == 5 and parts[1:3] == ["v1", "orders"] and parts[4] == "cancel":
            return self.answer(200, {"success": True, "id": parts[3], "status": "cancelled",
                                     "cancellation_reason_code": body.get("cancellation_reason_code", "others")})
        self.error(404, 40400001, "Not found")

    def rates(self, body: dict):
        if not body.get("items"):
            return self.error(400, 40001001, "Items is required")
        if body.get("destination_postal_code") == NO_ROUTE_POSTAL_CODE:
            return self.error(400, 40001010, "No courier available for this route")
        self.answer(200, {"success": True, "object": "courier_pricing", "message": "Success to retrieve courier pricing",
                          "code": 20001003, "origin": {"postal_code": body.get("origin_postal_code")},
                          "destination": {"postal_code": body.get("destination_postal_code")}, "pricing": self.bs.pricing})

    def order(self, body: dict):
        bs = self.bs
        ref = body.get("reference_id")
        if not ref or not body.get("courier_company") or not body.get("courier_type") or not body.get("items"):
            return self.error(400, 40002001, "reference_id, courier_company, courier_type and items are required")
        with bs.lock:
            if bs.refuse_next is not None:
                msg, bs.refuse_next = bs.refuse_next, None
                return self.error(400, 40002099, msg)
            if ref in bs.orders:
                return self.error(400, 40002020, "Reference id has already been used")
            row = next((p for p in bs.pricing if p["courier_code"] == body["courier_company"]
                        and p["courier_service_code"] == body["courier_type"]), None)
            if row is None:
                return self.error(400, 40002030, "Courier service is not available for this route")
            o = {"success": True, "message": "Order successfully created", "object": "order", "id": "ord-" + ref,
                 "shipper": {"name": body.get("shipper_contact_name"), "phone": body.get("shipper_contact_phone")},
                 "origin": {"contact_name": body.get("origin_contact_name"), "address": body.get("origin_address"),
                            "postal_code": body.get("origin_postal_code")},
                 "destination": {"contact_name": body.get("destination_contact_name"), "address": body.get("destination_address"),
                                 "postal_code": body.get("destination_postal_code")},
                 "courier": {"tracking_id": "trk-" + ref, "waybill_id": "WYB-" + ref, "company": row["courier_code"],
                             "type": row["courier_service_code"], "insurance": {"amount": body.get("courier_insurance") or 0, "fee": 0}},
                 "delivery": {"type": body.get("delivery_type", "now")}, "reference_id": ref, "items": body["items"],
                 "currency": "IDR", "price": row["price"], "note": body.get("order_note", ""), "status": "confirmed"}
            bs.orders[ref] = o
        self.answer(200, o)


def serve(api_key: str, pricing: list[dict], certfile: str, keyfile: str, port: int = 0):
    """Start the mock over TLS on 127.0.0.1 (the kernel sends a secret only over https). Returns (server, state)."""
    bs = Biteship(api_key, pricing)
    srv = ThreadingHTTPServer(("127.0.0.1", port), type("BoundHandler", (Handler,), {"bs": bs}))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile, keyfile)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, bs
