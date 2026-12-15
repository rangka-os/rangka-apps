"""Upgrade check for external_ref (contacts 1.5, pipeline 1.2, appointments 1.1):

    python3 tests/upgrade.py --site demo-jasa --check external_ref --from origin/main

Customers written before the field existed keep working: their external_ref is empty, many empty refs live side by
side, a ref can be set afterwards, and the same ref on a second customer is refused.
"""


def before(api):
    names = [c["name"] for c in api.list("customer", limit=2)]
    assert len(names) == 2, names
    return {"customers": names}


def after(api, s, d1):
    check, eq = d1.check, d1.eq
    a, b = s["customers"]
    eq("after migrate: old customers have no external_ref", [api.get("customer", n).get("external_ref") or "" for n in (a, b)], ["", ""])
    st, resp = api.patch("customer", a, {"phone": api.get("customer", a).get("phone")})
    check("an old customer still saves with external_ref empty -> 200", st == 200, (st, resp))
    st, resp = api.patch("customer", a, {"external_ref": "hubspot:upgrade-1"})
    check("external_ref can be set on an old customer -> 200", st == 200, (st, resp))
    st, resp = api.patch("customer", b, {"external_ref": "hubspot:upgrade-1"})
    check("the same external_ref on a second customer is refused", st >= 400, (st, resp))
