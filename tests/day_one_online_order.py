"""Day-one scenarios of the pesan_online piece (module online_order, rangka-os contract 0109 open portal pages) on demo-kasir.

Loaded by tests/day_one.py after day_one_self_order (its member Sari): `python3 tests/day_one.py --site demo-kasir --only online_order`.
"""
from open_portal import field_names, trust_local_proxy

H = {}
RIU, DGO = "OUT-03", "OUT-02"
KHT, ROTI, KSA = "BRG-0022", "BRG-0015", "BRG-0021"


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


SCENARIOS = [scenario_online_order_model]
