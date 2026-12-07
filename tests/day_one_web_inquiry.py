"""Day-one scenarios of the contact page `kontak` (module pipeline, rangka-os contract 0109 open portal pages, intake) on kopi-senja.

Loaded by tests/day_one.py: `python3 tests/day_one.py --site kopi-senja --only web_inquiry`.
"""
import json

from open_portal import FORM_KEY, HONEYPOT_KEY, INTAKE_SUBMIT, Visitor, err, fresh_form, header, trust_local_proxy

H = {}
ORG = "kopi-senja"
PAGE = f"/p/{ORG}/kontak"
RUDI = {"name": "Rudi", "phone": "0813 0000 9001"}


def bind(m):
    for k in ("ok", "fail", "check", "eq", "CTX", "Api"):
        H[k] = getattr(m, k)
    globals().update(H)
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
    eq("stored: open-link actor, normalised phone, status new, no lead, extra fields ignored",
       (q["created_by"].startswith("portal:open:"), q["phone"], q["status"], q.get("lead") or "", q["received_at"].startswith("2001")),
       (True, "+6281300009001", "new", "", False))
    eq("stored: subject and message as typed", (q["visitor_name"], q["subject"], q["message"]), ("Rudi", "Katering kantor", "Untuk 40 orang"))
    check("the audit entry carries no phone", "9001" not in json.dumps([e for e in api.audit("portal.open.create") if q["name"] in json.dumps(e)]), "phone in audit")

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


SCENARIOS = {"kopi-senja": [scenario_web_inquiry_page]}
