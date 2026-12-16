"""Upgrade check for the deferrals of accounting 1.24 (tests/upgrade.py --site demo-jasa --check deferrals): an invoice
and a bill submitted before sales_invoice_item.defer_months and vendor_bill_item.defer_months existed (their lines read
NULL after migrate) still cancel, their journals reversed line by line and no schedule touched; a draft invoice made
before the upgrade submits with exactly the journal lines it always had (no deferral lines, no schedule)."""


def before(api):
    svc = [i for i in api.list("item") if i.get("kind") == "service"][0]["name"]
    body = {"customer": "CUST-0001", "posting_date": "2031-03-10", "items": [{"item": svc, "qty": 1, "rate": 12_000_000}]}
    st, inv = api.create("sales_invoice", body)
    st, resp = api.verb("sales_invoice", inv["name"], "submit", {"force": True})
    st, bill = api.create("vendor_bill", {"vendor": "VND-0001", "bill_no": "UPG-DEF-1", "bill_date": "2031-03-11", "posting": "expense",
                                          "expense_account": "61400", "items": [{"item": "BRG-0004", "qty": 1, "rate": 6_000_000}]})
    st, bresp = api.verb("vendor_bill", bill["name"], "submit", {"force": True})
    st, draft = api.create("sales_invoice", dict(body, posting_date="2031-03-12"))
    return {"invoice": resp.get("name", inv["name"]), "bill": bresp.get("name", bill["name"]), "draft": draft["name"]}


def after(api, s, d1):
    def lines(model, name, entry):
        return api.find("gl_entry", f"voucher_type == '{model}' && voucher == '{name}' && entry == '{entry}'")

    for model, key in (("sales_invoice", "invoice"), ("vendor_bill", "bill")):
        posted = lines(model, s[key], "post")
        st, resp = api.verb(model, s[key], "cancel")
        back = lines(model, s[key], "reverse")
        d1.check(f"an old submitted {model} (defer_months NULL) cancels after the upgrade, every line reversed",
                 st == 200 and len(posted) > 0 and len(back) == len(posted) and sum(x["amount"] for x in posted + back) == 0, (st, resp, len(posted), len(back)))
    st, resp = api.verb("sales_invoice", s["draft"], "submit", {"force": True})
    name = (resp or {}).get("name", s["draft"])
    keys = sorted(x["line"] for x in lines("sales_invoice", name, "post"))
    d1.check("a draft from before the upgrade submits with its usual lines only (no 9-/10- deferral lines)",
             st == 200 and keys and all("-" not in k for k in keys), (st, resp, keys))
    d1.eq("no schedule written for documents without deferred lines",
          api.find("deferral_schedule", f"source in ['{s['invoice']}', '{s['bill']}', '{name}']"), [])
