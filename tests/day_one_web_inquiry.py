"""Day-one scenarios of the contact page `kontak` (module pipeline, rangka-os contract 0109 open portal pages, intake) on kopi-senja.

Loaded by tests/day_one.py: `python3 tests/day_one.py --site kopi-senja --only web_inquiry`.
"""
import json
import sys

from open_portal import FORM_KEY, HONEYPOT_KEY, INTAKE_SUBMIT, Visitor, err, fresh_form, header, trust_local_proxy

H = {}
ORG = "kopi-senja"
PAGE = f"/p/{ORG}/kontak"
RUDI = {"name": "Rudi", "phone": "0813 0000 9001"}


def bind(m):
    for k in ("ok", "fail", "check", "eq", "CTX", "Api"):
        H[k] = getattr(m, k)
    globals().update(H)
    auto = sys.modules["day_one_automation"]
    globals().update(inbox=auto.inbox, room_for_notices=auto.room_for_notices, rec_link=auto.rec_link)
    m.MATRIX.update({
        "web_inquiry": {"sales_manager": {"read", "write", "export"}, "sales_rep": {"read"}, "head_office": {"read"}},
    })
    trust_local_proxy(m, ORG)


def send(v, base, visitor=None, honeypot=False, wait=True, key=None, **fields):
    """POST the intake submit of `base` as visitor `v` with a form token (a fresh one unless wait=False). Keyword arguments are
    form fields as given (a test can try to push a status or a link). Returns (status, json)."""
    form = fresh_form(v, base) if wait else v.call("GET", base + "/data")[1][FORM_KEY]
    body = {FORM_KEY: form, "fields": fields}
    if visitor is not None:
        body["visitor"] = visitor
    if honeypot:
        body[HONEYPOT_KEY] = "http://spam.example"
    st, r, _ = v.call("POST", INTAKE_SUBMIT.format(base=base), body, key=key)
    return st, r


def inquiries(api):
    return api.list("web_inquiry", limit=200)


def scenario_web_inquiry_page(api):
    sm, sr = CTX.get("sm"), CTX.get("sr")
    if not (sm and sr):
        fail("web_inquiry: members signed in", CTX.get("login_error"))
        return
    base = PAGE
    v, v2, v3 = (Visitor(CTX["kernel"].base, f"10.8.0.{i}") for i in (1, 2, 3))
    eq("before switching on -> 404", v.call("GET", base + "/data")[0], 404)
    eq("a sales rep cannot switch the form on -> 403", sr.call("POST", "/api/v1/portal/kontak/open", {})[0], 403)
    st, link = sm.call("POST", "/api/v1/portal/kontak/open", {})
    if not check("the sales manager switches it on -> one address, no slug", st in (200, 201) and link.get("url", "").endswith(PAGE), (st, link)):
        return
    st, html, h = v.html(base)
    check("shell loads intake.js and stays noindex", st == 200 and "/portal/intake.js" in html and "noindex" in header(h, "X-Robots-Tag"), (st, h))
    st, d, _ = v.call("GET", base + "/data")
    eq("page data -> 200, fields in order", (st, [f["name"] for f in d["fields"]]), (200, ["subject", "message", "company_name", "city"]))
    eq("visitor asks name (required), phone and email", {k: x["required"] for k, x in d["visitor"].items()}, {"name": True, "phone": False, "email": False})
    eq("prefill offers the subject only", d["prefill"], ["subject"])

    n = len(inquiries(api))
    # the request's status, lead and an undeclared field are ignored
    st, r = send(v, base, visitor=RUDI, subject="Katering kantor", message="Untuk 40 orang", status="spam", lead="LEAD-00031", received_at="2001-01-01T00:00:00Z")
    eq("submit -> 201 with the thanks only (no name, no link)", (st, sorted(r)), (201, ["thanks"]))
    rows = inquiries(api)
    eq("one inquiry written", len(rows), n + 1)
    q = max(rows, key=lambda x: x["name"])
    eq("stored: open-link actor, normalised phone, status new, the lead from the flow (not the pushed one), extra fields ignored",
       (q["created_by"].startswith("portal:open:"), q["phone"], q["status"], q.get("lead") not in (None, "", "LEAD-00031"), q["received_at"].startswith("2001")),
       (True, "+6281300009001", "new", True, False))
    lead0 = api.get("lead", q["lead"]) if q.get("lead") else {}
    eq("the stored lead is the visitor's (normalised phone, source website), not the pushed LEAD-00031",
       (q.get("lead") != "LEAD-00031", lead0.get("phone"), lead0.get("source")), (True, "+6281300009001", "website"))
    eq("stored: subject and message as typed", (q["visitor_name"], q["subject"], q["message"]), ("Rudi", "Katering kantor", "Untuk 40 orang"))
    mine_audit = [e for e in api.audit("portal.open.create") if q["name"] in json.dumps(e)]
    check("the audit has an entry for the inquiry and it carries no phone", len(mine_audit) > 0 and "9001" not in json.dumps(mine_audit), mine_audit)

    st, r = send(v2, base, visitor={"name": "Rudi"}, subject="Tanya", message="Halo")
    check("no phone and no email -> 409 intake_refused with the rule's message, nothing stored",
          st == 409 and err(r) == "intake_refused" and "Isi nomor WhatsApp atau email" in json.dumps(r) and len(inquiries(api)) == n + 1, (st, r))
    st, r = send(v2, base, visitor={"name": "Rudi", "email": "rudi@example.com"}, subject="Tanya", message="Halo lewat email")
    eq("an email alone is enough -> 201", st, 201)
    n2 = len(inquiries(api))
    eq("one more inquiry", n2, n + 2)
    eq("email 'rudi@' -> 400 visitor_email", err(send(v2, base, visitor={"name": "Rudi", "email": "rudi@"}, subject="a", message="b")[1]), "visitor_email")
    eq("message over 1000 characters -> 400 portal_text", err(send(v2, base, visitor=RUDI, subject="a", message="x" * 1001)[1]), "portal_text")
    eq("body over 8 KB -> 413", send(v2, base, visitor=RUDI, subject="a", message="b", company_name="x" * 9000)[0], 413)
    st, r = send(v2, base, visitor=RUDI, subject="a")
    eq("missing required message -> 400 portal_required, nothing stored", (st, err(r), len(inquiries(api))), (400, "portal_required", n2))
    st, r = send(v3, base, visitor=RUDI, subject="a", message="b", honeypot=True)
    eq("honeypot -> 201, nothing stored", (st, len(inquiries(api))), (201, n2))
    st, r = send(v3, base, visitor=RUDI, subject="a", message="b", wait=False)
    eq("send sooner than 2 s after the form token -> 400 portal_form_stale", (st, err(r)), (400, "portal_form_stale"))
    eq("no refused request wrote an inquiry", len(inquiries(api)), n2)


def latest_inquiry(api):
    return max(inquiries(api), key=lambda x: x["name"])


def count_leads_with(api, phone):
    return len([x for x in api.list("lead", limit=500) if x.get("phone") == phone])


def count_leads_named(api, name):
    return len([x for x in api.list("lead", limit=500) if x.get("lead_name") == name])


def scenario_web_inquiry_lead(api):
    """Review Focus 2: an inquiry from a number already known makes no second lead and leaks nothing to the visitor."""
    sm = CTX.get("sm")
    if not sm:
        fail("web_inquiry_lead: members signed in", CTX.get("login_error"))
        return
    room_for_notices(api, need=4)
    base = PAGE
    st, link = sm.call("POST", "/api/v1/portal/kontak/open", {})
    if not check("the contact page is on", st in (200, 201), (st, link)):
        return
    mk = lambda i: Visitor(CTX["kernel"].base, f"10.8.1.{i}")
    send(mk(1), base, visitor={"name": "Rudi", "phone": "0813 0000 9101"}, subject="Katering kantor", message="Untuk 40 orang")
    q = latest_inquiry(api)
    lead = api.get("lead", q["lead"]) if q.get("lead") else {}
    eq("a new number makes a lead from the website", (lead.get("phone"), lead.get("source"), lead.get("lead_name")), ("+6281300009101", "website", "Rudi"))
    act = api.get("activity", q["activity"]) if q.get("activity") else {}
    eq("an open web_form activity on that lead", (act.get("activity_type"), act.get("lead"), act.get("done")), ("web_form", lead.get("name"), False))
    notes = inbox(sm, "app.pipeline.web_inquiry_new", rec_link("web_inquiry", q["name"]))
    eq("the sales manager gets one web_inquiry_new notice", len(notes), 1)
    check("the notice carries no phone", "9101" not in json.dumps(notes), notes)
    send(mk(2), base, visitor={"name": "Rudi", "phone": "+62 813-0000-9101"}, subject="Susulan", message="Jadi 50 orang")
    q2 = latest_inquiry(api)
    eq("the same number again: one lead, a second activity on it", (count_leads_with(api, "+6281300009101"), q2["lead"], q2["activity"] != q["activity"]), (1, lead.get("name"), True))
    # a WhatsApp lead stored without '+'
    api.create("lead", {"lead_name": "Wati", "phone": "6281300009102", "source": "whatsapp"})
    st, r = send(mk(3), base, visitor={"name": "Wati", "phone": "081300009102"}, subject="Harga", message="Minta daftar harga")
    q3 = latest_inquiry(api)
    eq("a WhatsApp lead's number -> 201, attached to that lead, no new lead",
       (st, api.get("lead", q3["lead"])["lead_name"] if q3.get("lead") else None, count_leads_named(api, "Wati")), (201, "Wati", 1))
    cust = api.list("customer", limit=1)[0]
    if not cust.get("phone"):
        api.patch("customer", cust["name"], {"phone": "+6281300009103"})
        cust = api.get("customer", cust["name"])
    st, _ = send(mk(4), base, visitor={"name": "Pelanggan", "phone": cust["phone"]}, subject="Pesan ulang", message="Seperti bulan lalu")
    q4 = latest_inquiry(api)
    eq("a customer's number -> customer set, no lead", (st, q4["customer"], q4.get("lead") or ""), (201, cust["name"], ""))
    eq("a customer's inquiry has no activity (an activity needs a lead or deal) but still tells the sales manager",
       (q4.get("activity") or "", len(inbox(sm, "app.pipeline.web_inquiry_new", rec_link("web_inquiry", q4["name"])))), ("", 1))
    # a lead that staff typed in local form
    api.create("lead", {"lead_name": "Lokal", "phone": "081300009104", "source": "referral"})
    st, r = send(mk(5), base, visitor={"name": "Lokal", "phone": "0813 0000 9104"}, subject="Harga", message="Minta daftar harga")
    q5 = latest_inquiry(api)
    eq("a lead stored as 08... -> 201, attached to it, no new lead",
       (st, api.get("lead", q5["lead"])["lead_name"] if q5.get("lead") else None, count_leads_named(api, "Lokal")), (201, "Lokal", 1))
    # a web lead (stored with '+') then the same person on WhatsApp (from without '+'): no second lead
    ev = {"message_id": "wamid.WEBLEAD0001", "from": "6281300009101", "text": "Halo, soal katering", "profile_name": "Rudi", "kind": "text"}
    st, _ = api.call("POST", "/api/v1/flows/whatsapp_to_lead/run", {"event": ev})
    eq("a WhatsApp message from a web lead's number (no '+') attaches to that lead",
       (st in (200, 201), count_leads_with(api, "+6281300009101"), count_leads_with(api, "6281300009101"), len(api.find("activity", f"lead == '{lead['name']}' && activity_type == 'whatsapp'"))), (True, 1, 0, 1))
    # not made through the page: the flow must not run
    st, own = api.create("web_inquiry", {"visitor_name": "Uji", "phone": "+6281300009109", "subject": "a", "message": "b"})
    if st in (200, 201):
        r = api.get("web_inquiry", own["name"])
        eq("an inquiry not made through the page starts nothing (no lead, no notice)",
           (r.get("lead") or "", len(inbox(sm, "app.pipeline.web_inquiry_new", rec_link("web_inquiry", own["name"])))), ("", 0))
    else:
        before = count_leads_with(api, "+6281300009109")
        st, _ = api.call("POST", "/api/v1/flows/web_inquiry_on_create/run", {"event": {"name": "INQ-X", "created_by": "owner@contoh.test", "visitor_name": "Uji", "phone": "+6281300009109", "email": "", "subject": "a", "message": "b"}})
        eq("owner cannot create an inquiry; a hand-made event from a member starts no lead", count_leads_with(api, "+6281300009109"), before)


SCENARIOS = {"kopi-senja": [scenario_web_inquiry_page, scenario_web_inquiry_lead]}
