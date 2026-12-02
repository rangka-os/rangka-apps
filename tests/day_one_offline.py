"""Day-one scenarios of a paired cashier device on demo-kasir (rangka-os contract 0058, rangka-os#262 slice b).

Loaded by tests/day_one.py after day_one_pos (its members and helpers): `python3 tests/day_one.py --site demo-kasir`.
A browser is paired to Toko Dago the way #/pasang does it (owner's pairing code, POST /auth/device/pair, the rk_device
cookie) and sends what the counter sends: screen.write events to POST /api/v1/edge/events. Covered:
  - device_sale_named: the shift and the receipt carry the device's numbers (SESI-DGO-<code>-YYMM-0001,
    STRK-DGO-<code>-YYMM-00001), the money the device computed is stored as sent (no edge_price_drift when it is the
    kernel's), sold_at is the press time (occurred_at) and the shift's totals grow; /edge/config gives the patterns
  - device_price_drift: a sale computed at the old price after head office changed it is kept at the device's
    total (sales win) with an edge_price_drift exception
  - device_number_gap: a skipped number is accepted with a device_number_gap exception; a wrong pattern is refused
  - device_offline_after_close: a sale paid offline on a shift head office closed meanwhile is accepted (rule shift_open
    becomes rule_overridden, flow pos_sale_on_submit does not refuse it); the closed shift keeps its counted totals
  - device_late_*: late receipts after head office closed the shift (t_d7335f28), the seven hard cases of plans/pilot-fnb.md
    G5: two cashiers with three queued receipts, a month boundary, a receipt paid after the count, a void while closed,
    a reopen with a late receipt and a void, a locked period, and 15 on-time receipts that post exactly as before
  - device_second_shift: a shift a device opened offline is accepted though the cashier has another open one
  - device_not_a_store: a device paired at the warehouse cannot open a shift nor sell on a store's shift
    (rangka-apps#104, guard not_a_store)
  - audit_cross_outlet: a device at Toko Dago cannot sell on a shift open at Kedai Riau (guard shift_other_outlet),
    whether the sale names its own outlet or the shift's; the Riau shift's totals stay unchanged
  - audit_other_cashier_shift: a device cannot sell on a head-office shift another cashier opened at its own outlet
    (guard shift_not_own); that shift's totals stay unchanged, while the cashier's own browser shift still takes it
  - browser numbering unchanged: a sale made in the browser keeps STRK-DGO-YYMM-n without a device code
"""
import datetime
import http.cookiejar
import json
import os
import time
import urllib.request
import zoneinfo

from day_one_pos import gl

H = {}
DGO, HQ_OUT, RIU = "OUT-02", "OUT-01", "OUT-03"
TOTALS = ("sales_count", "gross_total", "net_total", "cash_total", "qris_total", "cogs_total")
AIR, MI = "BRG-0001", "BRG-0002"
PIN = "2468"
GUDANG = ("gudang", "cashier", "kasir.gudang@contohwarung.test", "Kasir Gudang Contoh", HQ_OUT)
# the cashier at the paired device of Toko Dago (a member of her own, so the PIN does not touch day_one_pos's members)
DEWI = ("dewi", "cashier", "dewi.dago@contohwarung.test", "Dewi Contoh", DGO)


def bind(m):
    for k in ("ok", "fail", "check", "eq", "CTX", "Api", "kernel_today", "secrets", "decide", "dashboard", "num"):
        H[k] = getattr(m, k)
    globals().update(H)


class Device:
    """A paired browser: its rk_device cookie and the events it sends."""

    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.seq = 0
        self.info = {}

    def call(self, method, path, body=None, edge=False):
        h = {"Content-Type": "application/json", "Accept": "application/json"}
        if edge:
            h["Rangka-Edge-Sync"] = "v1"
        req = urllib.request.Request(self.base + path, method=method, headers=h,
                                     data=None if body is None else json.dumps(body).encode())
        try:
            with self.op.open(req, timeout=30) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except Exception:
                return e.code, {"raw": raw.decode(errors="replace")[:200]}

    def send(self, payload, actor, at=None, key=None):
        """One screen.write event; returns its result {status, code, message, ref}."""
        self.seq += 1
        at = at or datetime.datetime.now(datetime.timezone.utc)
        ev = {"key": key or "k-" + secrets.token_hex(8), "kind": "screen.write", "seq": self.seq,
              "occurred_at": at.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z", "actor": str(actor), "payload": payload}
        st, r = self.call("POST", "/api/v1/edge/events", {"events": [ev]}, edge=True)
        res = ((r or {}).get("results") or [{}])[0] if st == 200 else {"status": "http_" + str(st), "message": str(r)}
        return res


def pair(owner, outlet, name):
    st, c = owner.call("POST", "/api/v1/devices/codes", {"outlet": outlet})
    check(f"pairing code for {outlet} -> 201", st == 201, (st, c))
    d = Device(owner.base)
    st, info = d.call("POST", "/auth/device/pair", {"code": (c or {}).get("code", ""), "name": name})
    check(f"device paired at {outlet} -> 201", st == 201 and (info or {}).get("code"), (st, info))
    d.info = info or {}
    return d


def staff_id(dev, name):
    st, staff = dev.call("GET", "/auth/device/staff")
    for s in (staff or []) if st == 200 else []:
        if s.get("name") == name:
            return s["id"]
    fail(f"{name} on the device's staff list", (st, staff))
    return 0


def set_pin(email, pw, org):
    cl = Api.login(CTX["kernel"].base, email, pw, org)
    if cl is None:
        fail(f"sign in {email} to set a PIN", "login refused")
        return
    st, r = cl.call("PUT", "/auth/pin", {"pin": PIN})
    check(f"{email} sets a cashier PIN -> 204", st == 204, (st, r))


def money_of(cl, body):
    """The kernel's numbers for an unsaved sale (POST /compute, contract 0034): what engine.js computes on the device
    (the shared parity fixture keeps the two equal)."""
    st, r = cl.call("POST", "/api/v1/compute/pos_sale", body)
    check("compute the sale like the device -> 200", st == 200, (st, r))
    return dict(body, **{k: v for k, v in ((r or {}).get("record") or {}).items() if k not in ("name", "docstatus")})


def exceptions(owner, kind):
    st, r = owner.call("GET", "/api/v1/exceptions?kind=" + kind)
    return (r or {}).get("items") or (r or {}).get("data") or [] if st == 200 else []


def yymm(d=None):
    return (d or kernel_today()).strftime("%y%m")


def scenario_device_sale_named(api):
    owner, k = api, CTX["kernel"]
    pw = secrets.token_urlsafe(18)
    # Dewi (Toko Dago) sets a PIN so the device lists her (contract 0058 §2)
    CTX["device_pw"] = pw
    key, role, email, name, outlet = DEWI
    code, out = k.user_add(email, role, CTX["org"], name, outlets=outlet, password=pw)
    check("a cashier member for the device", code == 0, out)
    set_pin(email, pw, CTX["org"])
    dev = pair(owner, DGO, "Kasir depan")
    CTX["dev"] = dev
    dcode = dev.info.get("code", "")
    st, cfg = dev.call("GET", "/api/v1/edge/config", edge=True)
    naming = (cfg or {}).get("naming") or {}
    eq("/edge/config names the device patterns", {k: naming.get(k) for k in ("pos_sale", "pos_shift")},
       {"pos_sale": "STRK-{outlet.code}-{device.code}-{YY}{MM}-{#####}", "pos_shift": "SESI-{outlet.code}-{device.code}-{YY}{MM}-{####}"})
    actor = staff_id(dev, name)
    CTX["dev_actor"] = actor
    # the outlet's own float when head office set one (flow pos_shift_on_create, guard float_of_outlet)
    flt = (api.get("outlet", DGO) or {}).get("cash_float") or 300000
    CTX["dev_float"] = flt
    ym = yymm()
    shift = f"SESI-DGO-{dcode}-{ym}-0001"
    r = dev.send({"screen": "kasir", "model": "pos_shift", "op": "create", "name": shift, "body": {"outlet": DGO, "opening_cash": flt}}, actor)
    check("device shift accepted with its own number", r.get("status") == "accepted" and str(r.get("ref", "")).endswith(shift), r)
    CTX["dev_shift"] = shift
    cashier = Api.login(k.base, DEWI[2], pw, CTX["org"])
    body = money_of(cashier, {"shift": shift, "outlet": DGO, "items": [{"item": AIR, "qty": 3}, {"item": MI, "qty": 2}], "payments": [{"method": "cash", "amount": 50000}]})
    pressed = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=7)
    name = f"STRK-DGO-{dcode}-{ym}-00001"
    r = dev.send({"screen": "kasir", "model": "pos_sale", "op": "create", "submit": True, "name": name, "body": body}, actor, at=pressed)
    check("device sale accepted", r.get("status") == "accepted", r)
    CTX["dev_sale"] = name
    s = api.get("pos_sale", name) or {}
    eq("the receipt keeps the device's number, paid", (s.get("name"), s.get("docstatus")), (name, 1))
    eq("its totals are the device's", (s.get("grand_total"), s.get("change_amount")), (body["grand_total"], body["change_amount"]))
    check("sold_at is when the button was pressed (occurred_at), not when it synced",
          str(s.get("sold_at", "")).startswith(pressed.strftime("%Y-%m-%dT%H:%M")), (s.get("sold_at"), pressed.isoformat()))
    eq("no edge_price_drift for a sale computed like the kernel", [e for e in exceptions(owner, "edge_price_drift") if name in str(e.get("ref"))], [])
    sh = api.get("pos_shift", shift) or {}
    eq("the device shift's totals grow", (sh.get("sales_count"), sh.get("net_total")), (1, body["grand_total"]))
    # a sale in the browser (head office, no device) keeps the outlet's series without a device code
    names = [x.get("name", "") for x in api.find("pos_shift", f"outlet == '{DGO}'")]
    if not [n for n in names if n.startswith(f"SESI-DGO-{ym}-")]:
        st, h = api.create("pos_shift", {"outlet": DGO, "opening_cash": flt})
        names.append(((h or {}).get("record", h) or {}).get("name", ""))
    check("a browser shift keeps SESI-DGO-YYMM-n", any(n.startswith(f"SESI-DGO-{ym}-") for n in names), names)


def scenario_device_price_drift(api):
    dev, actor, shift = CTX.get("dev"), CTX.get("dev_actor"), CTX.get("dev_shift")
    if not dev:
        fail("device_price_drift", "no paired device (device_sale_named failed)")
        return
    k, dcode = CTX["kernel"], dev.info.get("code", "")
    cashier = Api.login(k.base, DEWI[2], CTX["device_pw"], CTX["org"])
    body = money_of(cashier, {"shift": shift, "outlet": DGO, "items": [{"item": AIR, "qty": 2}]})
    old = (api.get("item", AIR) or {}).get("rate")
    st, _ = api.patch("item", AIR, {"rate": old + 1000})   # head office raises the price; the device still has the old one
    check("head office raises the price -> 200", st == 200, st)
    name = f"STRK-DGO-{dcode}-{yymm()}-00002"
    r = dev.send({"screen": "kasir", "model": "pos_sale", "op": "create", "submit": True, "name": name, "body": body}, actor)
    check("the old-price sale is accepted (sales win)", r.get("status") == "accepted", r)
    s = api.get("pos_sale", name) or {}
    eq("the device's total is kept", s.get("grand_total"), body["grand_total"])
    drift = [e for e in exceptions(api, "edge_price_drift") if name in str(e.get("ref"))]
    check("edge_price_drift for head office", len(drift) >= 1, drift)
    api.patch("item", AIR, {"rate": old})


def scenario_device_number_gap(api):
    dev, actor, shift = CTX.get("dev"), CTX.get("dev_actor"), CTX.get("dev_shift")
    if not dev:
        fail("device_number_gap", "no paired device")
        return
    k, dcode = CTX["kernel"], dev.info.get("code", "")
    cashier = Api.login(k.base, DEWI[2], CTX["device_pw"], CTX["org"])
    body = money_of(cashier, {"shift": shift, "outlet": DGO, "items": [{"item": MI, "qty": 1}]})
    name = f"STRK-DGO-{dcode}-{yymm()}-00005"
    r = dev.send({"screen": "kasir", "model": "pos_sale", "op": "create", "submit": True, "name": name, "body": body}, actor)
    check("a skipped number is accepted", r.get("status") == "accepted", r)
    gap = [e for e in exceptions(api, "device_number_gap") if name in str(e.get("ref"))]
    check("device_number_gap for head office", len(gap) == 1, gap)
    r = dev.send({"screen": "kasir", "model": "pos_sale", "op": "create", "submit": True, "name": f"STRK-DGO-{yymm()}-00006", "body": body}, actor)
    eq("a name without the device code is refused", (r.get("status"), r.get("code")), ("rejected", "device_name_invalid"))


def scenario_device_offline_after_close(api):
    dev, actor = CTX.get("dev"), CTX.get("dev_actor")
    if not dev:
        fail("offline_after_close", "no paired device")
        return
    k, dcode, ym, shift = CTX["kernel"], dev.info.get("code", ""), yymm(), CTX["dev_shift"]
    t0 = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=2)
    cashier = Api.login(k.base, DEWI[2], CTX["device_pw"], CTX["org"])
    # the sale the device paid offline two minutes ago, still in its queue
    body = money_of(cashier, {"shift": shift, "outlet": DGO, "items": [{"item": AIR, "qty": 1}]})
    # head office closes the device's shift meanwhile, counting the drawer
    st, c = api.create("pos_shift_close", {"shift": shift, "counted_cash": CTX.get("dev_float", 300000)})
    c = (c or {}).get("record", c) or {}
    st2, _ = api.verb("pos_shift_close", c.get("name", ""), "submit") if st == 201 else (st, None)
    check("head office closes the device shift", st == 201 and st2 == 200, (st, st2, c))
    before = api.get("pos_shift", shift) or {}
    name = f"STRK-DGO-{dcode}-{ym}-00006"
    r = dev.send({"screen": "kasir", "model": "pos_sale", "op": "create", "submit": True, "name": name, "body": body}, actor, at=t0)
    check("a sale paid offline before the close arrived is accepted", r.get("status") == "accepted", r)
    over = [e for e in exceptions(api, "rule_overridden") if (e.get("detail") or {}).get("rule") == "shift_open"]
    check("rule_overridden shift_open for head office", len(over) >= 1, over)
    after = api.get("pos_shift", shift) or {}
    eq("the closed shift keeps its counted totals", (after.get("state"), after.get("net_total")), ("closed", before.get("net_total")))
    # t_d7335f28: the late receipt was paid before the count (sold_at <= closed_at), so it posts the settlement the
    # close would have made: 1-1150 holds nothing of it and the surplus the close booked for its cash in 6-1300 is
    # taken back
    g = gl(api, "pos_sale", name)
    check("late receipt journalled (demo-kasir has accounting)", "11150" in g, g)
    if g:
        sale = api.get("pos_sale", name) or {}
        cash, qris = sale.get("cash_amount", 0), sale.get("qris_amount", 0)
        eq("late receipt: 1-1150 cleared by its own journal", round(g.get("11150", 0), 2), 0)
        eq("late receipt: cash takes back the close's surplus (6-1300)", round(g.get("61300", 0), 2), round(cash, 2))
        eq("late receipt: QRIS to Bank (1-1200)", round(g.get("11200", 0), 2), round(qris, 2))
        eq("late receipt: the voucher sums to 0", round(sum(g.values()), 2), 0)
        # an on-time device receipt posts no settlement lines (its shift's close settles it)
        on_time = gl(api, "pos_sale", CTX.get("dev_sale", ""))
        check("on-time device receipt: no 6-1300 or 1-1200 lines", "61300" not in on_time and "11200" not in on_time, on_time)


def scenario_device_second_shift(api):
    """A cashier with a shift open elsewhere (here: in the browser) still gets the shift her device opened offline:
    refusing it would refuse every receipt queued on it (contract 0058 §6)."""
    dev, actor = CTX.get("dev"), CTX.get("dev_actor")
    if not dev:
        fail("device_second_shift", "no paired device")
        return
    k, dcode, ym, flt = CTX["kernel"], dev.info.get("code", ""), yymm(), CTX.get("dev_float", 300000)
    cashier = Api.login(k.base, DEWI[2], CTX["device_pw"], CTX["org"])
    st, b = cashier.create("pos_shift", {"outlet": DGO, "opening_cash": flt})
    check("Dewi opens a shift in the browser", st == 201, (st, b))
    shift = f"SESI-DGO-{dcode}-{ym}-0002"
    r = dev.send({"screen": "kasir", "model": "pos_shift", "op": "create", "name": shift, "body": {"outlet": DGO, "opening_cash": flt}}, actor)
    check("the shift her device opened offline is accepted too", r.get("status") == "accepted", r)
    body = money_of(cashier, {"shift": shift, "outlet": DGO, "items": [{"item": MI, "qty": 2}]})
    r = dev.send({"screen": "kasir", "model": "pos_sale", "op": "create", "submit": True, "name": f"STRK-DGO-{dcode}-{ym}-00007", "body": body}, actor)
    check("and the receipt queued on it", r.get("status") == "accepted", r)
    # a second shift opened live in the browser is still refused
    st, b2 = cashier.create("pos_shift", {"outlet": DGO, "opening_cash": flt})
    check("a second browser shift is still refused (shift_already_open)", st == 422, (st, b2))


def scenario_device_not_a_store(api):
    k = CTX["kernel"]
    pw = secrets.token_urlsafe(18)
    key, role, email, name, outlet = GUDANG
    code, out = k.user_add(email, role, CTX["org"], name, outlets=outlet, password=pw)
    check("a cashier member at the warehouse", code == 0, out)
    set_pin(email, pw, CTX["org"])
    dev = pair(api, HQ_OUT, "Perangkat gudang")
    actor = staff_id(dev, name)
    shift = f"SESI-HO-{dev.info.get('code', '')}-{yymm()}-0001"
    r = dev.send({"screen": "kasir", "model": "pos_shift", "op": "create", "name": shift, "body": {"outlet": HQ_OUT, "opening_cash": 0}}, actor)
    check("a device at the warehouse cannot open a shift (only a store sells)",
          r.get("status") == "rejected" and "Toko" in str(r.get("message")), r)
    # nor sell on a store's shift head office opened (no device): the sale's own rules are exceptions for a device
    # event, the flow's guard is not
    open_ho = [x for x in api.find("pos_shift", f"outlet == '{DGO}' && state == 'open'") if x.get("name", "").startswith(f"SESI-DGO-{yymm()}-")]
    if not open_ho:
        st, h = api.create("pos_shift", {"outlet": DGO, "opening_cash": CTX.get("dev_float", 300000)})
        open_ho = [(h or {}).get("record", h) or {}]
    r = dev.send({"screen": "kasir", "model": "pos_sale", "op": "create", "submit": True, "name": f"STRK-HO-{dev.info.get('code', '')}-{yymm()}-00001",
                  "body": {"shift": open_ho[0].get("name"), "outlet": HQ_OUT, "items": [{"item": AIR, "qty": 1}]}}, actor)
    check("a device at the warehouse cannot sell on a store's shift", r.get("status") == "rejected" and "Toko" in str(r.get("message")), r)


def totals(api, shift):
    sh = api.get("pos_shift", shift) or {}
    return {k: sh.get(k) for k in TOTALS}


def open_shift(api, outlet, cashier_not=None):
    """An open shift head office opened at outlet without a device (its name has no device code)."""
    ym = yymm()
    code = (api.get("outlet", outlet) or {}).get("code", "")
    for x in api.find("pos_shift", f"outlet == '{outlet}' && state == 'open'"):
        if x.get("name", "").startswith(f"SESI-{code}-{ym}-") and x.get("cashier") != cashier_not:
            return x.get("name")
    flt = (api.get("outlet", outlet) or {}).get("cash_float") or 300000
    st, h = api.create("pos_shift", {"outlet": outlet, "opening_cash": flt})
    check(f"head office opens a shift at {outlet} -> 201", st == 201, (st, h))
    return ((h or {}).get("record", h) or {}).get("name", "")


def scenario_audit_cross_outlet(api):
    """Audit 21 Nov (High, money): a device sale must not add to another outlet's drawer, which would book a false
    shortage when that shift closes."""
    dev, actor = CTX.get("dev"), CTX.get("dev_actor")
    if not dev:
        fail("audit_cross_outlet", "no paired device")
        return
    k, dcode, ym = CTX["kernel"], dev.info.get("code", ""), yymm()
    riu = open_shift(api, RIU)
    before = totals(api, riu)
    cashier = Api.login(k.base, DEWI[2], CTX["device_pw"], CTX["org"])
    for n, outlet in (("00008", DGO), ("00009", RIU)):
        # head office computes the money: Dewi is no member of Kedai Riau (the device sends what it computed)
        body = money_of(api if outlet == RIU else cashier, {"shift": riu, "outlet": outlet, "items": [{"item": AIR, "qty": 2}], "payments": [{"method": "cash", "amount": 50000}]})
        name = f"STRK-DGO-{dcode}-{ym}-{n}"
        r = dev.send({"screen": "kasir", "model": "pos_sale", "op": "create", "submit": True, "name": name, "body": body}, actor)
        check(f"a Dago device sale (outlet {outlet}) on Riau's shift is refused", r.get("status") == "rejected", r)
        print(f"      refusal: {r.get('code')} {r.get('message')}")
        if outlet == DGO:
            check("by guard shift_other_outlet", "outlet lain" in str(r.get("message")), r)
        check("no paid receipt is stored", (api.get("pos_sale", name) or {}).get("docstatus") != 1, name)
    eq("Riau's shift totals are unchanged", totals(api, riu), before)


def scenario_audit_other_cashier_shift(api):
    """Audit 21 Nov (High, money): a device sale must not land on another cashier's head-office shift at its outlet."""
    dev, actor = CTX.get("dev"), CTX.get("dev_actor")
    if not dev:
        fail("audit_other_cashier_shift", "no paired device")
        return
    k, dcode, ym = CTX["kernel"], dev.info.get("code", ""), yymm()
    other = open_shift(api, DGO, cashier_not=DEWI[2])
    check("the head-office shift is not Dewi's", (api.get("pos_shift", other) or {}).get("cashier") != DEWI[2], other)
    before = totals(api, other)
    cashier = Api.login(k.base, DEWI[2], CTX["device_pw"], CTX["org"])
    body = money_of(cashier, {"shift": other, "outlet": DGO, "items": [{"item": MI, "qty": 1}], "payments": [{"method": "cash", "amount": 20000}]})
    name = f"STRK-DGO-{dcode}-{ym}-00010"
    r = dev.send({"screen": "kasir", "model": "pos_sale", "op": "create", "submit": True, "name": name, "body": body}, actor)
    check("a device sale on another cashier's shift is refused", r.get("status") == "rejected" and "kasir lain" in str(r.get("message")), r)
    eq("that shift's totals are unchanged", totals(api, other), before)
    # Dewi's own browser shift (device_second_shift opened it, no device code) still takes her device's sale
    own = [x.get("name") for x in api.find("pos_shift", f"outlet == '{DGO}' && state == 'open'")
           if x.get("cashier") == DEWI[2] and x.get("name", "").startswith(f"SESI-DGO-{ym}-")]
    if not own:
        fail("audit_other_cashier_shift", "Dewi has no open browser shift (device_second_shift failed)")
        return
    body = money_of(cashier, {"shift": own[0], "outlet": DGO, "items": [{"item": MI, "qty": 1}]})
    r = dev.send({"screen": "kasir", "model": "pos_sale", "op": "create", "submit": True, "name": f"STRK-DGO-{dcode}-{ym}-00011", "body": body}, actor)
    check("her device sale on her own browser shift is accepted", r.get("status") == "accepted", r)


# ---- Late receipts (t_d7335f28, plans/pilot-fnb.md G5) ------------------------------------------------------------
# A paired till keeps selling while it is offline; head office may close its shift before the queue arrives. A receipt
# paid before the count (sold_at <= pos_shift.closed_at) was in the counted drawer: its journal settles it on the
# close's date (6-1300 takes back the surplus the close booked, QRIS to 1-1200, 1-1150 cleared) and the shift's Selisih
# kas leaves it out. One paid after the count stays in 1-1150 with an exception for head office.

JKT = zoneinfo.ZoneInfo("Asia/Jakarta")
MIN = datetime.timedelta(minutes=1)
# the accounts and line numbers of a receipt's journal before t_d7335f28 (lines 1 to 11 of gl_pos_sale_post)
SALE_ACCOUNTS = {"11150", "41100", "21200", "69100", "21310", "51100", "11400", "21400", "41300", "21330", "49400"}


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc)


def day_of(t):
    return t.astimezone(JKT).date().isoformat()


def squeeze(span_min):
    """A factor (<= 1) that keeps a window of span_min minutes back from now inside today (Jakarta), so the receipts
    of a scenario that voids one stay on the day a void is allowed (void_other_day)."""
    j = utcnow().astimezone(JKT)
    since = (j - j.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds() / 60 - 2
    return max(0.05, min(1.0, since / span_min))


class Till:
    """One more paired till at Toko Dago with Dewi on it; numbers its own shifts and receipts per period."""

    def __init__(self, api, label):
        self.api = api
        self.dev = pair(api, DGO, label)
        self.code = self.dev.info.get("code", "")
        self.actor = staff_id(self.dev, DEWI[3])
        self.cashier = Api.login(CTX["kernel"].base, DEWI[2], CTX["device_pw"], CTX["org"])
        self.n = {}

    def _next(self, kind, at):
        ym = at.astimezone(JKT).strftime("%y%m")
        self.n[(kind, ym)] = self.n.get((kind, ym), 0) + 1
        return ym, self.n[(kind, ym)]

    def open(self, at):
        ym, n = self._next("shift", at)
        name = f"SESI-DGO-{self.code}-{ym}-{n:04d}"
        r = self.dev.send({"screen": "kasir", "model": "pos_shift", "op": "create", "name": name,
                           "body": {"outlet": DGO, "opening_cash": CTX["dev_float"]}}, self.actor, at=at)
        check(f"{name} opened on the till", r.get("status") == "accepted", r)
        return name

    def body(self, shift, pay, qty):
        items = [{"item": AIR, "qty": qty}]
        b = money_of(self.cashier, {"shift": shift, "outlet": DGO, "items": items})
        gt = int(b.get("grand_total") or 0)
        pays = {"cash": [{"method": "cash", "amount": gt + 5000}],
                "qris": [{"method": "qris", "amount": gt}],
                "split": [{"method": "qris", "amount": gt // 2}, {"method": "cash", "amount": gt - gt // 2 + 2000}]}[pay]
        b = money_of(self.cashier, {"shift": shift, "outlet": DGO, "items": items, "payments": pays})
        # the date and the press time come from the event's occurred_at, as on the till
        return {k: v for k, v in b.items() if k not in ("date", "sold_at")}

    def sale(self, shift, pay, at, qty=1):
        """A receipt paid at `at`, not sent yet: (name, event, at, body)."""
        ym, n = self._next("sale", at)
        name = f"STRK-DGO-{self.code}-{ym}-{n:05d}"
        b = self.body(shift, pay, qty)
        return {"name": name, "ev": {"screen": "kasir", "model": "pos_sale", "op": "create", "submit": True, "name": name, "body": b},
                "at": at, "cash": b.get("cash_amount", 0), "qris": b.get("qris_amount", 0), "total": b.get("grand_total", 0)}

    def send(self, q, label="", want="accepted"):
        r = self.dev.send(q["ev"], self.actor, at=q["at"])
        if want:
            check(f"{label or q['name']} -> {want}", r.get("status") == want, r)
        return r

    def close(self, shift, counted, at):
        """The till's own Tutup sesi, pressed at `at` (its date and closed_at are that moment)."""
        r = self.dev.send({"screen": "kasir", "model": "pos_shift_close", "op": "create", "submit": True,
                           "body": {"shift": shift, "counted_cash": counted}}, self.actor, at=at)
        check(f"{shift} closed on the till", r.get("status") == "accepted", r)
        return (self.api.get("pos_shift", shift) or {}).get("closed_by", "")


def hq_close(api, shift, counted, label):
    st, c = api.create("pos_shift_close", {"shift": shift, "counted_cash": counted})
    c = (c or {}).get("record", c) or {}
    st2, r2 = api.verb("pos_shift_close", c.get("name", ""), "submit") if st == 201 else (st, None)
    check(f"{label}: head office closes {shift}", st == 201 and st2 == 200, (st, st2, c, r2))
    return (api.get("pos_shift", shift) or {}).get("closed_by", "")


def close_dewis_other_shifts(api, label):
    """One open shift per cashier and outlet: a reopen is refused while Dewi has another one open at Toko Dago, so
    head office closes those first, counted as expected."""
    for x in api.list("pos_shift", filter=f"outlet == '{DGO}' && state == 'open' && cashier == '{DEWI[2]}'", limit=100):
        hq_close(api, x["name"], x.get("expected_cash", 0), label)


def reopen(api, close, label):
    st, r = api.verb("pos_shift_close", close, "cancel")
    check(f"{label}: head office reopens the shift (cancels {close}) -> 200", st == 200, (st, r))


def per_month(api, vouchers, account="61300"):
    out = {}
    for model, name in vouchers:
        for r in api.find("gl_entry", f"voucher_type == '{model}' && voucher == '{name}' && account == '{account}'"):
            out[r["posting_date"][:7]] = round(out.get(r["posting_date"][:7], 0) + r["amount"], 2)
    return {k: v for k, v in out.items() if v}


def ledger(api, vouchers, accounts=("61300", "11150", "11200", "11100")):
    """Net per account over [(model, name)], posts and reversals."""
    out = {a: 0 for a in accounts}
    for model, name in vouchers:
        for r in api.find("gl_entry", f"voucher_type == '{model}' && voucher == '{name}'"):
            if r["account"] in out:
                out[r["account"]] += r["amount"]
    return {k: round(v, 2) for k, v in out.items()}


def rows_of(api, name, entry="post"):
    return api.find("gl_entry", f"voucher_type == 'pos_sale' && voucher == '{name}' && entry == '{entry}'")


def late_rows(api, shift):
    return {x["sale"]: x for x in api.find("pos_late_sale", f"shift == '{shift}'")}


def settled_on(api, name):
    """The dates of a receipt's settlement lines (12 to 14)."""
    return sorted({r["posting_date"] for r in rows_of(api, name) if r["line"] in ("12", "13", "14")})


def scenario_device_late_two_cashiers(api):
    """G5 case 1: two cashiers at one outlet; cashier A's till is offline two hours and head office closes A's shift;
    A's three queued receipts (two cash, one QRIS, all paid before the count) arrive after. 6-1300 nets to the real
    drawer difference, 1-1150 of the shift is 0, the shift and kasir_ringkas show the adjusted difference, and cashier
    B's shift is untouched."""
    if not CTX.get("dev"):
        fail("device_late_two_cashiers", "no paired device")
        return
    flt, f = CTX["dev_float"], squeeze(140)
    now = utcnow()
    t = Till(api, "Kasir A terlambat")
    sa = t.open(now - 140 * f * MIN)
    sb = open_shift(api, DGO, cashier_not=DEWI[2])       # cashier B's drawer at the same outlet
    b_before = totals(api, sb)
    on = t.sale(sa, "cash", now - 130 * f * MIN, qty=1)
    t.send(on, "A's receipt before the till went offline")
    q = [t.sale(sa, "cash", now - 110 * f * MIN, qty=2), t.sale(sa, "cash", now - 80 * f * MIN, qty=3),
         t.sale(sa, "qris", now - 50 * f * MIN, qty=1)]
    late_cash, late_qris = sum(x["cash"] for x in q), sum(x["qris"] for x in q)
    # the real drawer: float, every cash receipt, 2,000 short
    close = hq_close(api, sa, flt + on["cash"] + late_cash - 2000, "case 1")
    c = api.get("pos_shift_close", close) or {}
    eq("case 1: the close's own difference holds the queued cash", round(c.get("cash_difference", 0)), round(late_cash - 2000))
    for x in q:
        t.send(x, "case 1: queued receipt arrives after the close")
    CTX["late_case1"] = {"shift": sa, "close": close, "q": q, "on": on}
    lt = late_rows(api, sa)
    eq("case 1: three late receipts, all paid before the count", sorted(x["kind"] for x in lt.values()), ["settled"] * 3)
    sh = api.get("pos_shift", sa) or {}
    eq("case 1: shift late totals", (sh.get("late_count"), round(sh.get("late_cash_total", 0)), round(sh.get("late_qris_total", 0))),
       (3, round(late_cash), round(late_qris)))
    eq("case 1: the shift's Selisih kas is the real one (-2,000)", round(sh.get("cash_difference", 0)), -2000)
    eq("case 1: Tunai seharusnya counts the late cash", round(sh.get("expected_cash", 0)), round(flt + on["cash"] + late_cash))
    vs = [("pos_shift_close", close), ("pos_sale", on["name"])] + [("pos_sale", x["name"]) for x in q]
    eq("case 1: 6-1300 = the real shortage, 1-1150 = 0, 1-1200 = the QRIS", {k: v for k, v in ledger(api, vs).items() if k != "11100"},
       {"61300": 2000, "11150": 0, "11200": round(late_qris)})
    for x in q:
        g = gl(api, "pos_sale", x["name"])
        eq(f"case 1: {x['name']} sums to 0", round(sum(g.values()), 2), 0)
        eq(f"case 1: {x['name']} settled on the close's date", settled_on(api, x["name"]), [c.get("close_date")])
    eq("case 1: cashier B's shift is untouched", totals(api, sb), b_before)
    # kasir_ringkas (a period no other scenario asks for, so its 5-minute cache is fresh): the closed shifts' figure
    ws = dashboard(api, "kasir_ringkas", 29)
    if ws:
        closed = api.list("pos_shift", filter="state == 'closed'", limit=500)
        eq("case 1: kasir_ringkas Selisih kas = the closed shifts' adjusted difference", num(ws["cash_difference"]),
           round(sum(x["cash_difference"] for x in closed)))
        listed = {r.get("name"): r.get("cash_difference") for r in (ws["shifts_short"].get("data") or ws["shifts_short"].get("rows") or [])}
        if sa in listed:
            eq("case 1: Sesi dengan selisih kas lists the shift at -2,000", round(listed[sa]), -2000)


def scenario_device_late_after_count(api):
    """G5 case 3: a receipt paid after head office counted the drawer (sold_at > closed_at) was not in the count: it
    stays in 1-1150, head office gets the exception sold_after_count, and no shortage is booked."""
    if not CTX.get("dev"):
        fail("device_late_after_count", "no paired device")
        return
    flt, f = CTX["dev_float"], squeeze(30)
    now = utcnow()
    t = Till(api, "Kasir C terlambat")
    sc = t.open(now - 30 * f * MIN)
    on = t.sale(sc, "cash", now - 20 * f * MIN)
    t.send(on, "case 3: receipt before the count")
    close = hq_close(api, sc, flt + on["cash"], "case 3")
    time.sleep(1.5)
    after = t.sale(sc, "cash", utcnow(), qty=2)
    t.send(after, "case 3: a receipt paid after the count is still accepted")
    over = [e for e in exceptions(api, "rule_overridden")
            if (e.get("detail") or {}).get("rule") == "sold_after_count" and after["name"] in str(e.get("ref"))]
    eq("case 3: exception sold_after_count for head office", len(over), 1)
    eq("case 3: tracked as paid after the count", [x["kind"] for x in late_rows(api, sc).values()], ["after_count"])
    g = gl(api, "pos_sale", after["name"])
    check("case 3: no settlement lines (no 6-1300, no 1-1200)", "61300" not in g and "11200" not in g, g)
    eq("case 3: its money stays in 1-1150", round(g.get("11150", 0)), round(after["total"]))
    sh = api.get("pos_shift", sc) or {}
    eq("case 3: the shift is left as counted", (sh.get("late_count"), round(sh.get("cash_difference", 0))), (0, 0))
    led = ledger(api, [("pos_shift_close", close), ("pos_sale", on["name"]), ("pos_sale", after["name"])])
    eq("case 3: no shortage in 6-1300; 1-1150 holds the late receipt", (led["61300"], led["11150"]), (0, round(after["total"])))
    # head office acts on the exception: reopens the shift and counts the drawer again, the late cash in it
    close_dewis_other_shifts(api, "case 3 setup")
    reopen(api, close, "case 3")
    sh = api.get("pos_shift", sc) or {}
    eq("case 3: the reopened shift takes the late receipt into its totals",
       (sh.get("sales_count"), round(sh.get("cash_total", 0))), (2, round(on["cash"] + after["cash"])))
    eq("case 3: its tracker is counted", [x["kind"] for x in late_rows(api, sc).values()], ["counted"])
    close2 = hq_close(api, sc, flt + on["cash"] + after["cash"], "case 3 recount")
    eq("case 3: the recount has no difference", round((api.get("pos_shift", sc) or {}).get("cash_difference", 0)), 0)
    led = ledger(api, [("pos_shift_close", close), ("pos_shift_close", close2), ("pos_sale", on["name"]), ("pos_sale", after["name"])])
    eq("case 3: after the recount 6-1300 and 1-1150 net to 0", (led["61300"], led["11150"]), (0, 0))


def scenario_device_late_void_closed(api):
    """G5 case 4: head office voids a settled late receipt while its shift stays closed: every line is reversed (the
    settlement on the close's date), 6-1300 and 1-1150 go back to where they were without it; the cashier cannot."""
    c1 = CTX.get("late_case1")
    if not c1:
        fail("device_late_void_closed", "case 1 did not run")
        return
    sa, close, q = c1["shift"], c1["close"], c1["q"]
    x = q[0]
    vs_rest = [("pos_shift_close", close), ("pos_sale", c1["on"]["name"])] + [("pos_sale", y["name"]) for y in q[1:]]
    if (api.get("pos_sale", x["name"]) or {}).get("date") != kernel_today().isoformat():
        fail("device_late_void_closed", f"{x['name']} is not of today (void_other_day); run after 02:30 WIB")
        return
    before = ledger(api, vs_rest)
    sh0 = api.get("pos_shift", sa) or {}
    cashier = Api.login(CTX["kernel"].base, DEWI[2], CTX["device_pw"], CTX["org"])
    st, r = cashier.verb("pos_sale", x["name"], "cancel")
    if st == 202:
        st, r = decide(api, r["approval"]["id"])
    check("case 4: the cashier cannot void a receipt of her closed shift", st != 200, (st, r))
    eq("case 4: still paid", (api.get("pos_sale", x["name"]) or {}).get("docstatus"), 1)
    st, r = api.verb("pos_sale", x["name"], "cancel")
    check("case 4: head office voids the late receipt -> 200", st == 200, (st, r))
    post, rev = gl(api, "pos_sale", x["name"]), gl(api, "pos_sale", x["name"], "reverse")
    eq("case 4: every line reversed", {k: round(-v, 2) for k, v in rev.items()}, {k: round(v, 2) for k, v in post.items()})
    c = api.get("pos_shift_close", close) or {}
    eq("case 4: the settlement is reversed on the close's date",
       sorted({r_["posting_date"] for r_ in rows_of(api, x["name"], "reverse") if r_["line"] in ("12", "13", "14")}), [c.get("close_date")])
    eq("case 4: 6-1300 and 1-1150 of the rest are unchanged", ledger(api, vs_rest), before)
    eq("case 4: the receipt nets to 0", ledger(api, [("pos_sale", x["name"])]), {"61300": 0, "11150": 0, "11200": 0, "11100": 0})
    sh = api.get("pos_shift", sa) or {}
    eq("case 4: off the shift's late totals; its cash back in Selisih kas",
       (sh.get("late_count"), round(sh.get("late_cash_total", 0)), round(sh.get("cash_difference", 0)), sh.get("cash_total"), sh.get("void_count")),
       (sh0.get("late_count", 0) - 1, round(sh0.get("late_cash_total", 0) - x["cash"]), round(sh0.get("cash_difference", 0) + x["cash"]),
        sh0.get("cash_total"), sh0.get("void_count")))
    eq("case 4: the tracker is marked voided", (late_rows(api, sa).get(x["name"]) or {}).get("voided"), True)


def scenario_device_late_busy_till(api):
    """G5 case 7: 15 receipts in 10 minutes on one till, cash, QRIS and split, none late: each posts lines 1 to 11
    only, as before t_d7335f28, and the shift closes to 0. The generated flow keeps lines 1 to 11 free of the late test
    and reads the late shift after the period lock (lock order period_close, then pos_shift)."""
    if not CTX.get("dev"):
        fail("device_late_busy_till", "no paired device")
        return
    flt, f = CTX["dev_float"], squeeze(15)
    now = utcnow()
    t = Till(api, "Kasir ramai")
    si = t.open(now - 15 * f * MIN)
    pays = ["cash", "qris", "split"]
    sent = []
    for i in range(15):
        x = t.sale(si, pays[i % 3], now - (10 - i * 10 / 15) * f * MIN, qty=1 + i % 4)
        t.send(x, f"busy till receipt {i + 1}")
        sent.append(x)
    bad = []
    for x in sent:
        rs = rows_of(api, x["name"])
        if {r["account"] for r in rs} - SALE_ACCOUNTS or any(int(r["line"]) > 11 for r in rs):
            bad.append((x["name"], sorted((r["line"], r["account"]) for r in rs)))
        g = gl(api, "pos_sale", x["name"])
        if round(g.get("11150", 0)) != round(x["total"]) or round(sum(g.values()), 2) != 0:
            bad.append((x["name"], g))
    eq("case 7: 15 on-time receipts post lines 1 to 11 only, 1-1150 = total", bad, [])
    sh = api.get("pos_shift", si) or {}
    eq("case 7: the shift counts all 15", (sh.get("sales_count"), round(sh.get("cash_total", 0)), round(sh.get("qris_total", 0)), sh.get("late_count")),
       (15, round(sum(x["cash"] for x in sent)), round(sum(x["qris"] for x in sent)), 0))
    eq("case 7: no late receipts tracked", late_rows(api, si), {})
    close = hq_close(api, si, flt + sum(x["cash"] for x in sent), "case 7")
    led = ledger(api, [("pos_shift_close", close)] + [("pos_sale", x["name"]) for x in sent])
    eq("case 7: closed to 0 (6-1300, 1-1150)", (led["61300"], led["11150"]), (0, 0))
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "modules", "accounting", "flows", "gl_pos_sale_post.rk")).read()
    blocks = src.split("  - create: gl_entry")
    check("case 7: lines 1 to 11 of gl_pos_sale_post do not read the late shift", all("late" not in b for b in blocks[1:12]), blocks[1:12])
    check("case 7: the late find comes after the period lock",
          0 <= src.find("find_all: period_close") < src.find("find: pos_shift"), src[:600])


def at_utc(t):
    return t.astimezone(datetime.timezone.utc)


def month_edge():
    """The newest midnight (Jakarta) that starts a month and lies far enough back for occurred_at (30 days) and ahead
    of now for a close five minutes after it; else the newest plain midnight (a day edge)."""
    j = utcnow().astimezone(JKT)
    b = j.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if datetime.timedelta(minutes=10) < j - b < datetime.timedelta(days=29):
        return at_utc(b), True
    b = j.replace(hour=0, minute=0, second=0, microsecond=0)
    if j - b < datetime.timedelta(minutes=10):
        b -= datetime.timedelta(days=1)
    return at_utc(b), False


def scenario_device_late_month_end(api):
    """G5 case 2: a receipt paid at 23:50 on the last day of the month, the shift closed at 23:55, the receipt arriving
    in the next month: its settlement is dated the close's date. And the case of round 1's finding 1: paid at 23:50,
    closed at 00:05 in the next month: the receipt's sale stays in its own month, the settlement goes with the close."""
    if not CTX.get("dev"):
        fail("device_late_month_end", "no paired device")
        return
    flt = CTX["dev_float"]
    b, month = month_edge()
    if not month:
        print("      (no month edge within 30 days of today; testing the day edge instead)")
    t = Till(api, "Kasir akhir bulan")
    sf = t.open(b - 40 * MIN)
    on = t.sale(sf, "cash", b - 30 * MIN)
    t.send(on, "case 2: receipt sent before the close")
    late = t.sale(sf, "cash", b - 10 * MIN, qty=2)
    close = t.close(sf, flt + on["cash"] + late["cash"], b - 5 * MIN)
    t.send(late, "case 2: 23:50 receipt arrives after the 23:55 close")
    c = api.get("pos_shift_close", close) or {}
    eq("case 2: the close is dated the last day", c.get("close_date"), day_of(b - 5 * MIN))
    eq("case 2: settlement on the close's date", settled_on(api, late["name"]), [day_of(b - 5 * MIN)])
    eq("case 2: 6-1300 and 1-1150 of the shift net to 0",
       {k: v for k, v in ledger(api, [("pos_shift_close", close), ("pos_sale", on["name"]), ("pos_sale", late["name"])]).items() if k in ("61300", "11150")},
       {"61300": 0, "11150": 0})
    # closed after midnight: the receipt's own lines stay on its day, the settlement and the surplus on the close's
    t2 = Till(api, "Kasir lewat tengah malam")
    sg = t2.open(b - 40 * MIN)
    late2 = t2.sale(sg, "cash", b - 10 * MIN, qty=3)
    close2 = t2.close(sg, flt + late2["cash"], b + 5 * MIN)
    t2.send(late2, "case 2b: 23:50 receipt after a 00:05 close")
    rs = rows_of(api, late2["name"])
    eq("case 2b: the sale's own lines on its day", sorted({r["posting_date"] for r in rs if int(r["line"]) <= 11}), [day_of(b - 10 * MIN)])
    eq("case 2b: the settlement on the close's day", settled_on(api, late2["name"]), [day_of(b + 5 * MIN)])
    per = {}
    for model, name in (("pos_shift_close", close2), ("pos_sale", late2["name"])):
        for r in api.find("gl_entry", f"voucher_type == '{model}' && voucher == '{name}' && account == '61300'"):
            per[r["posting_date"][:7]] = round(per.get(r["posting_date"][:7], 0) + r["amount"], 2)
    eq("case 2b: 6-1300 nets to 0 in every month (no phantom loss or gain)", {k: v for k, v in per.items() if v}, {})
    CTX["late_edge"] = b
    # head office reopens the month-end shift today and closes it again: the settlement made on the first close's day
    # is reversed on that day with the close, and the recount settles the receipt on its own day
    close_dewis_other_shifts(api, "case 2c setup")
    reopen(api, close, "case 2c")
    close3 = hq_close(api, sf, flt + on["cash"] + late["cash"], "case 2c recount")
    vs = [("pos_shift_close", close), ("pos_shift_close", close3), ("pos_sale", on["name"]), ("pos_sale", late["name"])]
    eq("case 2c: 6-1300 nets to 0 in every month after a reopen on a later day", per_month(api, vs), {})
    eq("case 2c: 1-1150 nets to 0", ledger(api, vs)["11150"], 0)
    eq("case 2c: the shift has no difference", round((api.get("pos_shift", sf) or {}).get("cash_difference", 0)), 0)


def scenario_device_late_locked_period(api):
    """G5 case 6: Tutup buku up to the last day: a late receipt of that day is refused by the lock like any other
    posting of the day (an on-time receipt is refused the same way); once head office opens the books it is accepted
    and settled."""
    if not CTX.get("dev"):
        fail("device_late_locked_period", "no paired device")
        return
    flt = CTX["dev_float"]
    b = CTX.get("late_edge") or month_edge()[0]
    t = Till(api, "Kasir tutup buku")
    sh = t.open(b - 40 * MIN)
    late = t.sale(sh, "qris", b - 10 * MIN, qty=2)
    close = t.close(sh, flt, b - 5 * MIN)
    sh2 = t.open(b - 35 * MIN)
    other = t.sale(sh2, "cash", b - 20 * MIN)
    st, pc = api.create("period_close", {"closed_until": day_of(b - 5 * MIN)})
    pc = (pc or {}).get("record", pc) or {}
    st2, r2 = api.verb("period_close", pc.get("name", ""), "submit") if st == 201 else (st, None)
    check("case 6: head office closes the books up to the last day", st == 201 and st2 == 200, (st, st2, pc, r2))
    pcn = ((r2 or {}).get("record", r2) or {}).get("name") or pc.get("name", "")
    r = t.send(late, want="")
    r_other = t.send(other, want="")
    check("case 6: the late receipt is refused by the lock", r.get("status") == "rejected" and "Buku sudah ditutup" in str(r.get("message")), r)
    check("case 6: exactly as an on-time receipt of that day", r_other.get("status") == "rejected" and "Buku sudah ditutup" in str(r_other.get("message")), r_other)
    check("case 6: nothing stored, nothing tracked", (api.get("pos_sale", late["name"]) or {}).get("docstatus") != 1 and not late_rows(api, sh), late_rows(api, sh))
    st, c = api.verb("period_close", pcn, "cancel")
    check("case 6: head office opens the books again -> 200", st == 200, (st, c))
    t.send(late, "case 6: the late receipt sent again")
    eq("case 6: settled on the close's date", settled_on(api, late["name"]), [day_of(b - 5 * MIN)])
    eq("case 6: the QRIS goes to 1-1200, 1-1150 nets to 0",
       {k: v for k, v in ledger(api, [("pos_shift_close", close), ("pos_sale", late["name"])]).items() if k in ("11150", "11200")},
       {"11150": 0, "11200": round(late["qris"])})
    hq_close(api, sh2, flt, "case 6")


def scenario_device_late_reopen(api):
    """G5 case 5: head office closes, two late receipts are settled, head office reopens the shift (a miscount): the
    shift takes them into its totals and their settlement is reversed; an on-time receipt arrives, head office voids
    one of them (an ordinary void now), and the shift is closed again: nothing settled twice, nothing reversed twice,
    6-1300 and 1-1150 net to 0."""
    if not CTX.get("dev"):
        fail("device_late_reopen", "no paired device")
        return
    flt, f = CTX["dev_float"], squeeze(50)
    close_dewis_other_shifts(api, "case 5 setup")
    now = utcnow()
    t = Till(api, "Kasir buka lagi")
    se = t.open(now - 50 * f * MIN)
    s1 = t.sale(se, "cash", now - 40 * f * MIN)
    t.send(s1, "case 5: receipt before the count")
    q1, q2 = t.sale(se, "cash", now - 30 * f * MIN, qty=2), t.sale(se, "cash", now - 20 * f * MIN, qty=3)
    close1 = hq_close(api, se, flt + s1["cash"] + q1["cash"] + q2["cash"], "case 5")
    t.send(q1, "case 5: late 1")
    t.send(q2, "case 5: late 2")
    reopen(api, close1, "case 5")
    sh = api.get("pos_shift", se) or {}
    eq("case 5: reopened, the late receipts are now the shift's own",
       (sh.get("state"), sh.get("late_count"), round(sh.get("late_cash_total", 0)), sh.get("closed_at") or "", sh.get("sales_count"), round(sh.get("cash_total", 0))),
       ("open", 0, 0, "", 3, round(s1["cash"] + q1["cash"] + q2["cash"])))
    eq("case 5: their trackers are counted", sorted(x["kind"] for x in late_rows(api, se).values()), ["counted", "counted"])
    eq("case 5: their settlement is reversed on its own date", ledger(api, [("pos_sale", q2["name"])])["61300"], 0)
    n = t.sale(se, "qris", utcnow())
    t.send(n, "case 5: an on-time receipt on the reopened shift")
    check("case 5: not late: no settlement, no tracker", not settled_on(api, n["name"]) and n["name"] not in late_rows(api, se), late_rows(api, se))
    before = api.get("pos_shift", se) or {}
    st, r = api.verb("pos_sale", q1["name"], "cancel")
    check("case 5: head office voids late 1 on the reopened shift -> 200", st == 200, (st, r))
    sh = api.get("pos_shift", se) or {}
    eq("case 5: an ordinary void of the reopened shift",
       (sh.get("sales_count"), round(sh.get("cash_total", 0)), sh.get("void_count")),
       (before.get("sales_count") - 1, round(before.get("cash_total", 0) - q1["cash"]), before.get("void_count") + 1))
    eq("case 5: late 1 nets to 0 (post, reopen reversal, void reversal)", ledger(api, [("pos_sale", q1["name"])]),
       {"61300": 0, "11150": 0, "11200": 0, "11100": 0})
    close2 = hq_close(api, se, flt + s1["cash"] + q2["cash"], "case 5 again")
    sh = api.get("pos_shift", se) or {}
    eq("case 5: closed again without a difference", round(sh.get("cash_difference", 0)), 0)
    vs = [("pos_shift_close", close1), ("pos_shift_close", close2)] + [("pos_sale", x["name"]) for x in (s1, q1, q2, n)]
    led = ledger(api, vs)
    eq("case 5: 6-1300 and 1-1150 net to 0", (led["61300"], led["11150"]), (0, 0))
    eq("case 5: late 2 settled once and reversed once", (len([r_ for r_ in rows_of(api, q2["name"]) if r_["line"] == "14"]),
                                                       len([r_ for r_ in rows_of(api, q2["name"], "reverse") if r_["line"] == "14"])), (1, 1))


SCENARIOS = [scenario_device_sale_named, scenario_device_price_drift, scenario_device_number_gap, scenario_device_offline_after_close,
             scenario_device_second_shift, scenario_device_not_a_store, scenario_audit_cross_outlet,
             scenario_audit_other_cashier_shift,
             scenario_device_late_two_cashiers, scenario_device_late_after_count, scenario_device_late_void_closed,
             scenario_device_late_busy_till, scenario_device_late_month_end, scenario_device_late_locked_period,
             scenario_device_late_reopen]
