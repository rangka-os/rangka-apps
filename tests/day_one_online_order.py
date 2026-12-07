"""Day-one scenarios of the pesan_online piece (module online_order, rangka-os contract 0109 open portal pages) on demo-kasir.

Loaded by tests/day_one.py after day_one_self_order (its member Sari): `python3 tests/day_one.py --site demo-kasir --only online_order`.
"""
import json
import uuid
from urllib.parse import urlparse

from day_one_automation import inbox, rec_link, room_for_notices
from open_portal import Visitor, create, err, field_names, fresh_form, header, trust_local_proxy

H = {}
RIU, DGO = "OUT-03", "OUT-02"
NOTICE = "app.online_order.online_order_new"  # app.<module>.<notice> (contract 0066)
KHT, ROTI, KSA = "BRG-0022", "BRG-0015", "BRG-0021"
PAGE = "/p/warung_contoh/katalog"
BUDI = {"name": "Budi", "phone": "0812-3456-7801"}
SITI = {"name": "Siti", "phone": "0813 1111 2222"}


def bind(m):
    for k in ("ok", "fail", "check", "eq", "CTX", "Api"):
        H[k] = getattr(m, k)
    globals().update(H)
    m.MATRIX.update({
        "web_order": {"head_office": {"read", "write", "export"}, "cashier": {"read", "write"}, "outlet_staff": {"read", "write"}},
        "web_order_guard": {"head_office": {"create"}, "cashier": {"create"}, "outlet_staff": {"create"}},
    })
    trust_local_proxy(m, "demo-kasir")


def scenario_online_order_model(api):
    m = api.call("GET", "/api/v1/meta")[1]["models"]
    check("web_order and its lines are installed on demo-kasir", "web_order" in m and "web_order_item" in m, list(m)[:5])
    eq("item has sell_online and web_description", {"sell_online", "web_description"} <= set(field_names(m["item"])), True)
    eq("outlet has online_delivery_fee", "online_delivery_fee" in field_names(m["outlet"]), True)
    st, r = CTX["sari"].create("web_order", {"outlet": RIU, "customer_name": "Budi", "customer_phone": "081234567801", "items": [{"item": KHT, "qty": 1}]})
    check("no role creates a web order directly -> 403", st == 403, (st, r))


def kernel_base():
    return CTX["kernel"].base


def visitor(ip):
    return Visitor(kernel_base(), ip)


def count_orders(api):
    return len(api.list("web_order", limit=200))


def scenario_online_order_links(api):
    v = visitor("10.9.0.1")
    st, pages = api.call("GET", "/api/v1/portal")
    check("katalog is listed with type catalogue", any(p["name"] == "katalog" and p.get("type") == "catalogue" for p in pages.get("data", [])), pages)
    eq("before switching on, the outlet address -> 404", v.call("GET", f"{PAGE}/@kedai-contoh-riau/data")[0], 404)
    st, r = CTX["sari"].call("POST", "/api/v1/portal/katalog/open", {"record": RIU})
    eq("a cashier cannot switch the page on (share: head_office) -> 403", st, 403)
    st, link = api.call("POST", "/api/v1/portal/katalog/open", {"record": RIU})
    if not check("head office switches Kedai Riau on -> 201, slug from the outlet name", st == 201 and link.get("slug") == "kedai-contoh-riau", (st, link)):
        return
    CTX["oo_link"] = link["id"]
    CTX["oo_base"] = f"{PAGE}/@{link['slug']}"
    CTX["oo_receipts"] = []
    eq("an anchored page has no bare address -> 404", v.call("GET", f"{PAGE}/data")[0], 404)
    st, html, h = v.html(CTX["oo_base"])
    check("shell loads catalogue.js, indexable, og:title written",
          st == 200 and "/portal/catalogue.js" in html and "noindex" not in header(h, "X-Robots-Tag") and 'property="og:title"' in html, (st, h))
    check("the shell names the outlet's org in the title", "Pesan online" in html and "CV Contoh Warung Rasa" in html, html[:300])


def scenario_online_order_visitor(api):
    base = CTX.get("oo_base")
    if not base:
        fail("online_order: link from scenario_online_order_links", "missing")
        return
    v, v2, v3, v4 = visitor("10.9.0.2"), visitor("10.9.0.3"), visitor("10.9.0.4"), visitor("10.9.0.5")
    L1 = [{"item": KHT, "qty": 1}]
    st, d, _ = v.call("GET", base + "/data")
    if not check("page data -> 200", st == 200 and isinstance(d, dict), (st, d)):
        return
    menu = {r["name"]: r for r in d["menu"]}
    eq("page type and anchor title", (d["page"]["type"], d["anchor"]["title"]), ("catalogue", "Kedai Contoh Riau"))
    eq("menu = items ticked sell_online only", sorted(menu), sorted([ROTI, KHT]))
    eq("the roti carries its web description", menu[ROTI].get("description"), "Roti tebal, selai cokelat lumer.")
    eq("the menu shows title and price", (menu[KHT]["title"], menu[KHT]["price"]), ("Kopi hitam", 15000))
    eq("fulfilment offers pickup then delivery, delivery asks the address",
       ([f["value"] for f in d["fulfilment"]["values"]], [f["label"] for f in d["fulfilment"]["values"]], d["fulfilment"]["address"]["when"]),
       (["pickup", "delivery"], ["Ambil sendiri", "Diantar"], "delivery"))
    eq("visitor asks name and phone, both required", {k: x["required"] for k, x in d["visitor"].items()}, {"name": True, "phone": True})
    eq("the page says it can estimate", d["fields"]["estimate"], True)

    def estimate(fulfilment):
        r = v.call("POST", base + "/estimate", {"lines": [{"item": KHT, "qty": 2}], "fulfilment": fulfilment})[1]
        return {e["name"]: e["value"] for e in r["estimate"]}
    est = estimate("delivery")
    eq("delivery estimate = 2 x 15000 + the outlet's flat fee 10000", (est["subtotal"], est["delivery_fee"], est["total"]), (30000, 10000, 40000))
    eq("pickup estimate has no fee", (estimate("pickup")["delivery_fee"], estimate("pickup")["total"]), (0, 30000))

    n0 = count_orders(api)
    # a pickup order; the request's price, fee and status are ignored
    st, r, _ = create(v, base, lines=[{"item": KHT, "qty": 2, "rate": 1}], visitor=BUDI, fulfilment="pickup", delivery_fee=1, status="done", subtotal=1)
    if not check("order -> 201 {name, url}", st == 201 and urlparse(r["url"]).path.startswith(f"{PAGE}/") and "@" not in r["url"], (st, r)):
        return
    CTX["oo_receipts"].append(r["url"])
    o = api.get("web_order", r["name"])
    eq("stored: outlet, normalised phone, open-link actor, prices from the item, status new",
       (o["outlet"], o["customer_name"], o["customer_phone"], o["created_by"].startswith("portal:open:"), o["subtotal"], o["delivery_fee"], o["total"], o["status"]),
       (RIU, "Budi", "+6281234567801", True, 30000, 0, 30000, "new"))
    eq("one order written", count_orders(api), n0 + 1)

    st, r, _ = create(v2, base, lines=L1, visitor=BUDI, fulfilment="delivery")
    eq("delivery without address -> 400 fulfilment_address", (st, err(r)), (400, "fulfilment_address"))
    st, r, _ = create(v2, base, lines=L1, visitor=BUDI, fulfilment="delivery", address="Jl. Contoh 1, Bandung")
    if check("delivery with address -> 201", st == 201, (st, r)):
        CTX["oo_receipts"].append(r["url"])
        o = api.get("web_order", r["name"])
        eq("delivery with address -> fee 10000, total 25000, address kept", (o["delivery_fee"], o["total"], o["delivery_address"]), (10000, 25000, "Jl. Contoh 1, Bandung"))
    # Review Focus 1: a foreign number stays in E.164 and the phone field takes it
    st, r, _ = create(v2, base, lines=[{"item": ROTI, "qty": 1}], visitor={"name": "Tom", "phone": "+44 20 7946 0958"}, fulfilment="pickup")
    if check("a foreign number -> 201", st == 201, (st, r)):
        CTX["oo_receipts"].append(r["url"])
        eq("a foreign number is kept as typed in E.164", api.get("web_order", r["name"])["customer_phone"], "+442079460958")
    n1 = count_orders(api)
    eq("three orders so far", n1, n0 + 3)

    # refusals, each with nothing written
    eq("missing phone -> visitor_required", err(create(v3, base, lines=L1, visitor={"name": "Budi"})[1]), "visitor_required")
    eq("phone '12' -> visitor_phone", err(create(v3, base, lines=L1, visitor={"name": "Budi", "phone": "12"})[1]), "visitor_phone")
    eq("name 'A' -> visitor_name", err(create(v3, base, lines=L1, visitor={"name": "A", "phone": "081200000001"})[1]), "visitor_name")
    st, r, _ = create(v3, base, lines=[{"item": KSA, "qty": 1}], visitor=BUDI, fulfilment="pickup")
    eq("unticked item -> 409 order_item_unavailable", (st, err(r)), (409, "order_item_unavailable"))
    st, r, _ = create(v4, base, lines=L1, visitor=BUDI, honeypot=True)
    eq("honeypot filled -> 201, nothing created", (st, count_orders(api)), (201, n1))
    st, r, _ = create(v4, base, lines=L1, visitor=BUDI, fulfilment="pickup", wait=False)
    eq("create sooner than 2 s after the form token -> 400 portal_form_stale", (st, err(r)), (400, "portal_form_stale"))
    eq("an order with no line -> 400 order_empty", err(create(v4, base, lines=[], visitor=BUDI, fulfilment="pickup", wait=False, form=fresh_form(v4, base))[1]), "order_empty")
    eq("no refused request wrote an order", count_orders(api), n1)


def scenario_online_order_limits(api):
    base = CTX.get("oo_base")
    if not base:
        fail("online_order: link from scenario_online_order_links", "missing")
        return
    L1 = [{"item": KHT, "qty": 1}]
    # 3 open orders per visitor phone on the link (from 3 addresses), the 4th refused
    for i in (1, 2, 3):
        st, r, _ = create(visitor(f"10.9.1.{i}"), base, lines=L1, visitor=SITI, fulfilment="pickup")
        check(f"open order {i} of one phone -> 201", st == 201, (st, r))
        if st == 201:
            CTX["oo_receipts"].append(r["url"])
    n = count_orders(api)
    st, r, _ = create(visitor("10.9.1.4"), base, lines=L1, visitor=SITI, fulfilment="pickup")
    eq("4th open order of one phone -> 409 order_too_many_open", (st, err(r)), (409, "order_too_many_open"))
    eq("the refused 4th wrote nothing", count_orders(api), n)
    # an idempotent resend answers the first order
    v = visitor("10.9.1.5")
    dewi = {"name": "Dewi", "phone": "0814 2222 3333"}
    key = "oo-" + uuid.uuid4().hex
    st1, r1, _ = create(v, base, lines=L1, visitor=dewi, fulfilment="pickup", key=key)
    st2, r2, _ = create(v, base, lines=L1, visitor=dewi, fulfilment="pickup", key=key)
    eq("a resend with the same Idempotency-Key answers the first order, no second one", (st1, st2, r2.get("name") == r1.get("name"), count_orders(api)), (201, 201, True, n + 1))
    if st1 == 201:
        CTX["oo_receipts"].append(r1["url"])
    # one fresh address: 5 creates pass, the 6th -> 429 with Retry-After (a honeypot create costs a token and writes nothing)
    f = visitor("10.9.1.6")
    sts = [create(f, base, lines=L1, visitor=SITI, honeypot=True, wait=False)[0] for _ in range(5)]
    eq("one address: 5 creates pass", sts, [201] * 5)
    st, r, h = create(f, base, lines=L1, visitor=SITI, honeypot=True, wait=False)
    check("6th create from one address -> 429 rate_limited, Retry-After", st == 429 and err(r) == "rate_limited" and header(h, "Retry-After"), (st, r, h))
    eq("the honeypot creates wrote nothing", count_orders(api), n + 1)

    # Review Focus 4: the item or the outlet changes while the visitor's page is open
    m = visitor("10.9.1.7")
    n = count_orders(api)
    mina = {"name": "Mina", "phone": "0815 4444 5555"}
    form = fresh_form(m, base)
    api.patch("item", KHT, {"sell_online": False})
    try:
        st, r, _ = create(m, base, lines=L1, visitor=mina, fulfilment="pickup", form=form)
        eq("an item unticked while the basket holds it -> 409 order_item_unavailable, nothing written", (st, err(r), count_orders(api)), (409, "order_item_unavailable", n))
        menu = m.call("GET", base + "/data")[1]["menu"]
        eq("the unticked item is off the menu", [x["name"] for x in menu], [ROTI])
    finally:
        api.patch("item", KHT, {"sell_online": True})
    m2 = visitor("10.9.1.8")
    form = fresh_form(m2, base)
    api.patch("outlet", RIU, {"active": False})
    try:
        eq("a switched-off outlet -> 404 on data", m2.call("GET", base + "/data")[0], 404)
        st, r, _ = create(m2, base, lines=L1, visitor=mina, fulfilment="pickup", form=form)
        eq("a switched-off outlet -> 404 on the order, nothing written", (st, count_orders(api)), (404, n))
    finally:
        api.patch("outlet", RIU, {"active": True})
    eq("switched on again, the page answers", m2.call("GET", base + "/data")[0], 200)


def scenario_online_order_receipt(api):
    base, link_id = CTX.get("oo_base"), CTX.get("oo_link")
    if not base:
        fail("online_order: link from scenario_online_order_links", "missing")
        return
    v = visitor("10.9.2.1")
    st, r, _ = create(v, base, lines=[{"item": KHT, "qty": 1}], visitor={"name": "Rina", "phone": "0816 6666 7777"}, fulfilment="pickup", note="tanpa gula")
    if not check("a pickup order for the receipt -> 201", st == 201, (st, r)):
        return
    receipt = urlparse(r["url"]).path
    name = r["name"]
    CTX["oo_receipts"].append(r["url"])
    st, d, _ = v.call("GET", receipt + "/data")
    if not check("the receipt opens -> 200", st == 200 and isinstance(d, dict), (st, d)):
        return
    doc = d["receipt"]
    eq("the receipt shows status, lines and the declared fields only",
       (doc["status"], doc["label"], [x["title"] for x in doc["lines"]], sorted(f["name"] for f in doc["fields"])),
       ("new", "Baru", ["Kopi hitam"], sorted(["fulfilment", "delivery_address", "subtotal", "delivery_fee", "total", "fee_note"])))
    flat = json.dumps(d)
    check("the receipt carries no phone, name or note of the visitor", not any(x in flat for x in ("6281666677", "0816", "Rina", "tanpa gula")), flat[:300])
    eq("the receipt names the outlet", d["anchor"]["title"], "Kedai Contoh Riau")
    eq("the receipt can still be cancelled", doc["can_cancel"], True)
    eq("a receipt has no menu or form token", ("menu" in d, "form" in d), (False, False))
    eq("another visitor's order name is no receipt address", visitor("10.9.2.2").call("GET", f"{PAGE}/{name}/data")[0], 404)
    st, c, _ = v.call("POST", receipt + "/cancel")
    o = api.get("web_order", name)
    eq("cancel through the receipt within 2 minutes -> 200, cancelled", (st, o["status"], c["order"]["status"]), (200, "cancelled", "cancelled"))
    eq("a buyer's cancel records no handler (nobody handled it)", (o.get("handled_by") or "", o.get("handled_at") or ""), ("", ""))
    aud = [e for e in api.call("GET", "/api/v1/system/audit?kind=portal.order.cancel&limit=200")[1]["data"] if e.get("target") == f"web_order/{name}"]
    actor = aud[0]["actor"] if len(aud) == 1 else ""
    eq("the cancel is audited once, by the receipt's own actor (not the open link's)",
       (len(aud), actor.startswith("portal:") and not actor.startswith("portal:open:"), aud[0]["data"].get("link") == actor[len("portal:"):] if aud else None), (1, True, True))
    eq("the receipt now shows the cancelled order", v.call("GET", receipt + "/data")[1]["receipt"]["status"], "cancelled")
    eq("cancelling twice -> 409 order_not_cancellable", (lambda x: (x[0], err(x[1])))(v.call("POST", receipt + "/cancel")), (409, "order_not_cancellable"))

    st, out = api.call("POST", "/api/v1/portal/katalog/open/close", {"id": link_id})
    eq("head office closes the link -> 200", st, 200)
    st, r, _ = v.call("GET", base + "/data")
    check("a closed link -> 410 portal_link_expired naming the org", st == 410 and err(r) == "portal_link_expired" and r["org"]["name"] == "CV Contoh Warung Rasa", (st, r))
    eq("a closed link takes no order", create(v, base, lines=[{"item": KHT, "qty": 1}], visitor=SITI, wait=False, form="x.y")[0], 410)
    eq("a receipt still opens after the shop's link is closed", v.call("GET", receipt + "/data")[0], 200)
    st, again = api.call("POST", "/api/v1/portal/katalog/open", {"record": RIU})
    eq("switching on again reopens the same link -> 200 (id, slug)", (st, again.get("id"), again.get("slug")), (200, link_id, "kedai-contoh-riau"))
    eq("the reopened link answers", visitor("10.9.2.3").call("GET", base + "/data")[0], 200)
    audit = api.call("GET", "/api/v1/system/audit?kind=portal.open.create&limit=200")[1]["data"]
    flat = json.dumps(audit)
    check("audit portal.open.create written for the orders", len(audit) >= 5, len(audit))
    check("audit portal.open.create carries no phone and no address", not any(x in flat for x in ("6281234567801", "442079460958", "0812", "10.9.", "Jl. Contoh 1")), audit[:1])


def scenario_online_order_notice(api):
    base = CTX.get("oo_base")
    if not base:
        fail("online_order: link from scenario_online_order_links", "missing")
        return
    sari, hq, dika = CTX.get("sari"), CTX.get("hq") or api, CTX.get("dika")
    if not (sari and dika):
        fail("online_order: members sari and dika", CTX.get("login_error", "members missing"))
        return
    room_for_notices(api, need=4)
    st, r, _ = create(visitor("10.9.3.1"), base, lines=[{"item": KHT, "qty": 1}], visitor={"name": "Lila", "phone": "0817 8888 9999"}, fulfilment="pickup")
    if not check("an order for the notice -> 201", st == 201, (st, r)):
        return
    CTX["oo_receipts"].append(r["url"])
    link = rec_link("web_order", r["name"])
    mine = inbox(sari, NOTICE, link)
    eq("Sari (cashier at Kedai Riau) gets one online_order_new notice for it", len(mine), 1)
    eq("head office gets it too", len(inbox(hq, NOTICE, link)), 1)
    eq("Dika (cashier at Toko Dago) gets none of this order's notices", len(inbox(dika, None, link)), 0)  # Review Focus 5
    eq("Dika cannot read the order", dika.call("GET", f"/api/v1/r/web_order/{r['name']}")[0] in (403, 404), True)
    if mine:
        eq("the notice names the order and the outlet, the phone only in the body",
           (r["name"] in mine[0].get("title", ""), "Kedai Contoh Riau" in mine[0].get("title", ""), "6281788889999" in json.dumps(mine[0].get("id", ""))), (True, True, False))


def scenario_online_order_staff(api):
    base = CTX.get("oo_base")
    sari = CTX.get("sari")
    if not (base and sari):
        fail("online_order: link and member sari", "missing")
        return
    def make(ip, name, **extra):
        st, r, _ = create(visitor(ip), base, lines=[{"item": KHT, "qty": 2}], visitor={"name": name, "phone": "0818 1000 2000"}, **({"fulfilment": "pickup"} | extra))
        if not check(f"an order for {name} -> 201", st == 201, (st, r)):
            return None, None
        CTX["oo_receipts"].append(r["url"])
        return r["name"], urlparse(r["url"]).path
    o, receipt = make("10.9.4.1", "Wulan")
    if not o:
        return
    st, r = sari.patch("web_order", o, {"items": [{"item": KHT, "qty": 5}]})
    check("editing the visitor's lines is refused (locked)", st >= 400 and "tidak bisa diubah" in json.dumps(r), (st, r))
    st, r = sari.patch("web_order", o, {"customer_phone": "081200000099"})
    check("editing the phone is refused (locked)", st >= 400 and "tidak bisa diubah" in json.dumps(r), (st, r))
    st, r = sari.patch("web_order", o, {"status": "done"})
    check("new -> done in one jump is refused (bad_step)", st >= 400 and "maju satu langkah" in json.dumps(r), (st, r))
    st, r = sari.patch("web_order", o, {"status": "cancelled"})
    check("staff cannot set Dibatalkan pembeli", st >= 400, (st, r))
    eq("nothing changed by the refusals", api.get("web_order", o)["status"], "new")
    # Review Focus 3: prices change after the order; the order keeps what the visitor saw. A delivery order proves the fee.
    od, _ = make("10.9.4.4", "Dewi", fulfilment="delivery", address="Jl. Contoh 7, Bandung")
    if not od:
        return
    before = api.get("web_order", od)
    eq("the delivery order starts with fee 10000, total 40000", (before["delivery_fee"], before["total"]), (10000, 40000))
    api.patch("item", KHT, {"rate": 18000})
    api.patch("outlet", RIU, {"online_delivery_fee": 15000})
    try:
        for s_ in ("accepted", "ready", "done"):
            eq(f"Sari moves the delivery order to {s_}", sari.patch("web_order", od, {"status": s_})[0], 200)
        w = api.get("web_order", od)
        eq("subtotal, fee, line rate and handler kept after the owner changed prices",
           (w["subtotal"], w["delivery_fee"], w["total"], w["items"][0]["rate"], w["handled_by"] != "", bool(w["handled_at"])),
           (30000, 10000, 40000, 15000, True, True))
        st, r = sari.patch("web_order", od, {"status": "ready"})
        check("done -> ready (backwards) is refused", st >= 400, (st, r))
        for fld, val in (("delivery_address", "Jl. Lain 9"), ("note", "ganti"), ("fulfilment", "pickup")):
            st, r = sari.patch("web_order", od, {fld: val})
            check(f"editing {fld} is refused (locked)", st >= 400 and "tidak bisa diubah" in json.dumps(r), (st, r))
    finally:
        api.patch("item", KHT, {"rate": 15000})
        api.patch("outlet", RIU, {"online_delivery_fee": 10000})
    o2, receipt2 = make("10.9.4.2", "Yoga")
    if not o2:
        return
    eq("staff reject a new order", sari.patch("web_order", o2, {"status": "rejected"})[0], 200)
    eq("a rejected order moves no further", sari.patch("web_order", o2, {"status": "accepted"})[0] >= 400, True)
    o3, receipt3 = make("10.9.4.3", "Zara")
    if not o3:
        return
    eq("Sari accepts it", sari.patch("web_order", o3, {"status": "accepted"})[0], 200)
    st, r, _ = visitor("10.9.4.3").call("POST", receipt3 + "/cancel")
    eq("a receipt cannot cancel an accepted order -> 409 order_not_cancellable", (st, err(r)), (409, "order_not_cancellable"))


SCENARIOS = [scenario_online_order_model, scenario_online_order_links, scenario_online_order_visitor, scenario_online_order_limits, scenario_online_order_receipt, scenario_online_order_notice, scenario_online_order_staff]
