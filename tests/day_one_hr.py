"""Day-one scenarios of the employee lifecycle on demo-karyawan (rangka-apps#173): employee loans repaid from the slips
(payroll 2.11), job openings and applicants with the public application form (module recruitment), onboarding
checklists (module onboarding) and appraisal cycles with goals (module appraisal), the last three in app sdm_karyawan.

Loaded by tests/day_one.py (bind() hands over its helpers; the scenarios run after the payroll and leave ones, before
the permission matrix): `python3 tests/day_one.py --site demo-karyawan --only hr`. Every person and number is synthetic.

Members (setup of day_one_karyawan): Rina (finance_manager), Dodi (head_office, kitchen), Ayu (cashier, shop), Citra
(outlet_supervisor, shop), Bagas and Eko (employee, kitchen). Fajar (outlet_staff, shop) never signs in.
"""
import datetime
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from open_portal import FORM_KEY, HONEYPOT_KEY, Visitor, err, fresh_form, trust_local_proxy  # noqa: E402

H = {}
SITE = "demo-karyawan"
ORG = "roti_contoh"
PAGE = "lamaran"


def bind(m):
    for k in ("ok", "fail", "check", "eq", "CTX", "Api", "denied", "dashboard", "num", "kernel_today", "check_print"):
        H[k] = getattr(m, k)
    globals().update(H)
    auto = sys.modules["day_one_automation"]
    globals().update(inbox=auto.inbox, rec_link=auto.rec_link, room_for_notices=auto.room_for_notices)
    trust_local_proxy(m, SITE)
    # recruitment, onboarding and appraisal (rangka-apps#173, docs/permissions.md "Employee lifecycle"): head office
    # recruits and keeps the checklists and the appraisal cycles; an outlet supervisor reviews and ticks what is theirs
    # (permission if: on rows), finance reads the onboarding of new staff; staff read their own (MEMBER)
    _hq = {"read", "create", "write", "delete", "export"}
    _doc = {"read", "create", "write", "delete", "submit", "cancel", "amend", "export", "print"}
    m.MATRIX.update({
        "job_opening": {"head_office": _hq, "outlet_supervisor": {"read"}},
        "job_applicant": {"head_office": _hq | {"print"}, "outlet_supervisor": {"read", "write"}},
        "onboarding_template": {"head_office": _hq, "outlet_supervisor": {"read"}},
        "employee_onboarding": {"head_office": _doc, "outlet_supervisor": {"read", "write"}, "finance_manager": {"read"}},
        "appraisal_cycle": {"head_office": _hq, "outlet_supervisor": {"read"}},
        "appraisal": {"head_office": _doc, "outlet_supervisor": {"read", "write", "submit"}},
        "appraisal_guard": {"head_office": {"create"}, "outlet_supervisor": {"create"}},   # never stored (a flow's refusal)
    })
    m.MEMBER.update({"employee_onboarding": {"read"}, "appraisal": {"read"}})


def members(*keys):
    got = [CTX.get(k) for k in keys]
    if not all(got):
        fail("demo-karyawan hr: members signed in", CTX.get("login_error") or [k for k in keys if not CTX.get(k)])
        return None
    return got


def rec(resp):
    return ((resp or {}).get("record") or resp or {}) if isinstance(resp, dict) else {}


def rules_of(resp):
    return [e.get("rule") for e in (resp or {}).get("errors", [])] if isinstance(resp, dict) else []


def gen():
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "fixtures", SITE, "generate.py")
    spec = importlib.util.spec_from_file_location("karyawan_gen_hr", path)
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    return g


def month_run(fm, g, base, k):
    """The internal run of all outlets for the k-th month after `base` (a first of month): the one already open, else a new one."""
    m = base
    for _ in range(k):
        m = (m + datetime.timedelta(days=32)).replace(day=1)
    last = (m + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
    have = fm.find("payroll_run", f"run_kind == 'internal' && outlet == '' && period_from == '{m}' && !closed")
    if have:
        return have[0]["name"]
    st, run = fm.create("payroll_run", dict(g.RUN, period_from=str(m), period_to=str(last), tax_year=m.year, tax_month=m.month, pay_date=str(last)))
    return (run or {}).get("name", "") if st == 201 else ""


# ---------- employee loans (payroll 2.11)

def scenario_hr_employee_loan(api):
    """rangka-apps#173 acceptance: a loan installment deducts on the payslip and closes at zero. Finance lends Dodi (head
    office, monthly) Rp 3.000.000 over 3 months and Fajar (shop, monthly) Rp 1.000.000 over 3 months (333.333, 333.333
    and the remainder 333.334). Each month's slip fills the installment by itself and the net pay drops by exactly it
    (gross, BPJS and PPh 21 unchanged); after the third payroll both balances are 0 and closed. Cancelling Dodi's third
    slip gives its 1.000.000 back (open again), a new slip of that month takes it and closes it again; a fourth month
    deducts nothing; a deduction past the loan is refused; a repaid loan cannot be cancelled; one open loan per worker.
    The run and the close total the installments, and the books credit 1-1350 Piutang pinjaman karyawan."""
    got = members("fm", "hq", "ayu")
    if not got:
        return
    fm, hq, ayu = got
    g = gen()
    worker = {w["employee"]: w["name"] for w in fm.find("worker", "employee != ''")}
    profile = {}
    for p in fm.find("payroll_profile", "active"):
        e = next((u for u, w in worker.items() if w == p["worker"]), "")
        if e:
            profile[e] = p["name"]
    DODI, FAJAR = "USR-002", "USR-007"
    if not check("Dodi and Fajar have a worker and pay data", all(u in worker and u in profile for u in (DODI, FAJAR)), (worker, profile)):
        return

    # --- the loans
    st, resp = fm.create("employee_loan", {"worker": worker[DODI], "amount": 3_000_000, "months": 0})
    check("a loan of 0 months is refused", st == 422 and "months_range" in rules_of(resp), (st, resp))
    st, resp = fm.create("employee_loan", {"worker": worker[DODI], "amount": 3_000_000.5, "months": 3})
    check("a loan of a fraction of a rupiah is refused", st == 422 and "amount_positive" in rules_of(resp), (st, resp))
    st, resp = hq.create("employee_loan", {"worker": worker[DODI], "amount": 3_000_000, "months": 3})
    check("head office cannot give a loan (finance does) -> 403", denied(st, resp), (st, resp))
    st, l1 = fm.create("employee_loan", {"worker": worker[DODI], "amount": 3_000_000, "months": 3, "purpose": "Biaya sekolah anak"})
    if not check("finance drafts Dodi's loan: 3.000.000 over 3 months, 1.000.000 a month, the last 1.000.000",
                 st == 201 and (l1.get("installment"), l1.get("last_installment"), l1.get("employee")) == (1_000_000, 1_000_000, DODI), (st, l1)):
        return
    st, l2 = fm.create("employee_loan", {"worker": worker[FAJAR], "amount": 1_000_000, "months": 3, "method": "cash"})
    if not check("Fajar's loan: 1.000.000 over 3 months is 333.333 a month and 333.334 the last",
                 st == 201 and (l2.get("installment"), l2.get("last_installment")) == (333_333, 333_334), (st, l2)):
        return
    st, r1 = fm.verb("employee_loan", l1["name"], "submit")
    st2, r2 = fm.verb("employee_loan", l2["name"], "submit")
    if not check("finance submits both loans (pays them out)", (st, st2) == (200, 200), (st, r1, st2, r2)):
        return
    L1, L2 = rec(r1).get("name") or l1["name"], rec(r2).get("name") or l2["name"]
    bal = {L: (fm.find("employee_loan_balance", f"employee_loan == '{L}'") or [{}])[0] for L in (L1, L2)}
    eq("their balances: nothing repaid, the first installment next, open",
       [(b.get("amount"), b.get("repaid_total"), b.get("remaining"), b.get("next_installment"), b.get("state")) for b in bal.values()],
       [(3_000_000, 0, 3_000_000, 1_000_000, "open"), (1_000_000, 0, 1_000_000, 333_333, "open")])
    st, resp = hq.call("GET", f"/api/v1/r/employee_loan/{Api.q(L1)}")
    check("Dodi reads his own loan from the phone (member grant)", st == 200, (st, resp))
    eq("Ayu (cashier) reads no loan balance; Dodi reads the two as head office", (len(ayu.find("employee_loan_balance", "true")), len(hq.find("employee_loan_balance", "true"))), (0, 2))
    st, resp = ayu.call("GET", f"/api/v1/r/employee_loan/{Api.q(L1)}")
    check("Ayu cannot read Dodi's loan", st in (403, 404), (st, resp))
    st, k2 = fm.create("employee_loan", {"worker": worker[DODI], "amount": 500_000, "months": 1})
    st, resp = fm.verb("employee_loan", (k2 or {}).get("name", "x"), "submit") if st == 201 else (st, k2)
    check("a second loan while the first is open is refused (one open loan per worker)", st == 422 and "loan_open" in rules_of(resp), (st, resp))
    fm.call("DELETE", f"/api/v1/r/employee_loan/{Api.q((k2 or {}).get('name', 'x'))}")
    gl = fm.find("gl_entry", f"voucher == '{L1}'")
    eq("the books: the loan paid out from the bank is Piutang pinjaman karyawan (1-1350)",
       sorted((x["account"], x["amount"]) for x in gl), sorted([("11350", 3_000_000), ("11200", -3_000_000)]))

    # --- three monthly payrolls
    base = kernel_today().replace(day=1)
    runs = [month_run(fm, g, base, k) for k in (7, 8, 9, 10)]
    if not check("finance has four monthly internal runs ahead", all(runs), runs):
        return

    def slip(run, who):
        st, sl = fm.create("payslip", {"payroll_run": run, "profile": profile[who]})
        return st, (sl or {})

    def submit(name):
        st, resp = fm.verb("payslip", name, "submit", {"force": True})
        return st, resp, rec(resp).get("name", name)

    filled, after = [], []
    third = ""
    for i in range(3):
        st, sd = slip(runs[i], DODI)
        st2, sf = slip(runs[i], FAJAR)
        filled.append(((st, sd.get("employee_loan"), sd.get("loan_deduction")), (st2, sf.get("employee_loan"), sf.get("loan_deduction"))))
        if i == 0:
            # the same slip without the loan: only the net pay (and the deductions) move, by exactly the installment
            with_loan = fm.get("payslip", sd.get("name", "x"))
            fm.patch("payslip", sd.get("name", "x"), {"employee_loan": "", "loan_deduction": 0})
            without = fm.get("payslip", sd.get("name", "x"))
            st3, back = fm.patch("payslip", sd.get("name", "x"), {"employee_loan": L1, "loan_deduction": 1_000_000})
            same = ("cash_gross", "gross_taxable", "employee_bpjs", "employer_bpjs", "pph21", "employer_cost")
            eq("Dodi's first slip: net pay 1.000.000 lower than without the loan, gross, BPJS and PPh 21 the same",
               (without.get("net_pay") - with_loan.get("net_pay"), with_loan.get("total_deduction") - without.get("total_deduction"),
                [with_loan.get(f) == without.get(f) for f in same], st3),
               (1_000_000, 1_000_000, [True] * len(same), 200))
            eq("its net pay is gross - BPJS - PPh 21 - the installment",
               with_loan.get("net_pay"), with_loan.get("cash_gross") - with_loan.get("employee_bpjs") - with_loan.get("pph21") - with_loan.get("other_deduction", 0) - 1_000_000 + with_loan.get("reimbursement", 0))
            check_print("Dodi's first slip", fm, "payslip", sd.get("name", "x"), "", [f"Cicilan pinjaman {L1}", "1.000.000"])
        for n in (sd.get("name", "x"), sf.get("name", "x")):
            st, resp, nm = submit(n)
            check(f"month {i + 1}: slip {n} submits", st == 200, (st, resp))
            if i == 2 and n == sd.get("name"):
                third = nm
        after.append(tuple(fm.get("employee_loan_balance", bal[L].get("name", "x")).get("remaining") for L in (L1, L2)))
    eq("each month's slips fill the loan and its installment by themselves (Fajar's last one takes the remainder)",
       filled, [((201, L1, 1_000_000), (201, L2, 333_333)), ((201, L1, 1_000_000), (201, L2, 333_333)), ((201, L1, 1_000_000), (201, L2, 333_334))])
    eq("what is left after each payroll", after, [(2_000_000, 666_667), (1_000_000, 333_334), (0, 0)])
    b1, b2 = (fm.get("employee_loan_balance", bal[L].get("name", "x")) for L in (L1, L2))
    eq("after the third payroll both loans are repaid: balance 0, status closed, nothing next",
       [(b.get("repaid_total"), b.get("paid_count"), b.get("remaining"), b.get("next_installment"), b.get("state")) for b in (b1, b2)],
       [(3_000_000, 3, 0, 0, "closed"), (1_000_000, 3, 0, 0, "closed")])
    run0 = fm.get("payroll_run", runs[0])
    eq("the first run totals the loan installments of its slips", run0.get("total_loan_deduction"), 1_333_333)

    # --- a cancelled slip gives its installment back
    st, resp = fm.verb("payslip", third, "cancel")
    b1 = fm.get("employee_loan_balance", bal[L1].get("name", "x"))
    eq("cancelling Dodi's third slip gives its 1.000.000 back: open again with 1.000.000 next",
       (st, b1.get("repaid_total"), b1.get("paid_count"), b1.get("remaining"), b1.get("next_installment"), b1.get("state")),
       (200, 2_000_000, 2, 1_000_000, 1_000_000, "open"))
    st, sd = slip(runs[2], DODI)
    st2, resp, _ = submit(sd.get("name", "x"))
    b1 = fm.get("employee_loan_balance", bal[L1].get("name", "x"))
    eq("a new slip of that month deducts the 1.000.000 again and closes the loan",
       (sd.get("employee_loan"), sd.get("loan_deduction"), st2, b1.get("remaining"), b1.get("state")), (L1, 1_000_000, 200, 0, "closed"))
    st, s4 = slip(runs[3], DODI)
    eq("a fourth month deducts nothing", (st, s4.get("employee_loan") or "", s4.get("loan_deduction")), (201, "", 0))
    fm.patch("payslip", s4.get("name", "x"), {"employee_loan": L1, "loan_deduction": 100_000})
    st, resp, _ = submit(s4.get("name", "x"))
    check("a deduction past the loan is refused at submit (loan_exceeded)", st == 422 and "loan_exceeded" in rules_of(resp), (st, resp))
    st, resp = fm.patch("payslip", s4.get("name", "x"), {"employee_loan": "", "loan_deduction": 50_000})
    check("an installment without its loan is refused", st == 422 and "loan_deduction_valid" in rules_of(resp), (st, resp))
    fm.call("DELETE", f"/api/v1/r/payslip/{Api.q(s4.get('name', 'x'))}")
    st, resp = fm.verb("employee_loan", L1, "cancel")
    check("a loan repaid by submitted slips cannot be cancelled", st == 422 and "loan_repaid" in rules_of(resp), (st, resp))
    ws = dashboard(hq, "klaim_kasbon_saya", 92)
    if ws:
        eq("Dodi's own page: no loan left, one loan listed", (num(ws["loan_left"]), len((ws.get("loans") or {}).get("rows") or [])), (0, 1))

    # --- the close credits the receivable
    st, c = fm.create("payroll_close", {"payroll_run": runs[0]})
    st, resp = fm.verb("payroll_close", (c or {}).get("name", "x"), "submit") if st == 201 else (st, c)
    C = rec(resp).get("name") or (c or {}).get("name", "x")
    if check("finance closes the first run", st == 200, (st, resp)):
        eq("the close carries the run's loan installments", rec(resp).get("total_loan_deduction"), 1_333_333)
        lines = {x["account"]: x["amount"] for x in fm.find("gl_entry", f"voucher == '{C}' && entry == 'post'") if x["account"] == "11350"}
        eq("its journal credits Piutang pinjaman karyawan with them", lines, {"11350": -1_333_333})
    CTX["hr_loans"] = (L1, L2)


# ---------- recruitment: openings, the public application form, applicants, hiring (module recruitment)

PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n"


def upload(v, base, form, filename, content, ctype="application/pdf", honeypot=""):
    """POST {base}/upload as visitor `v` (multipart: form, website, file; rangka-os contract 0129 §2): (status, json)."""
    boundary = "----rk" + secrets.token_hex(8)
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="form"\r\n\r\n{form}\r\n'.encode(),
             f'--{boundary}\r\nContent-Disposition: form-data; name="website"\r\n\r\n{honeypot}\r\n'.encode(),
             f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\nContent-Type: {ctype}\r\n\r\n'.encode()
             + content + b"\r\n", f"--{boundary}--\r\n".encode()]
    req = urllib.request.Request(v.base + base + "/upload", data=b"".join(parts), method="POST",
                                 headers={"X-Forwarded-For": v.ip, "Accept": "application/json",
                                          "Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"raw": raw.decode("utf-8", "replace")[:200]}


def apply(v, base, form, visitor, fields, uploads=None, consent=True, honeypot=False):
    """POST {base}/submit as visitor `v`: (status, json)."""
    body = {FORM_KEY: form, "visitor": visitor, "fields": fields}
    if uploads is not None:
        body["uploads"] = uploads
    if consent:
        body["consent"] = True
    if honeypot:
        body[HONEYPOT_KEY] = "http://spam.example"
    st, r, _ = v.call("POST", base + "/submit", body)
    return st, r


def applicants(api, opening):
    return api.find("job_applicant", f"job_opening == '{opening}'")


def scenario_hr_recruitment(api):
    """Module recruitment (rangka-apps#173): head office opens a Barista opening and switches its application form on
    (one address per opening); the form marks the personal fields and asks for consent and a CV; a send without consent,
    without the CV or from a bot (honeypot) writes nothing; a send pushing a stage, a worker or a source is written as a
    new web application of that opening with its CV attached, and head office gets the form's notice without the
    applicant's phone. Six quick sends from one address meet the rate limit. The interviewer reads and scores only the
    application given to them and cannot hire; head office hires: the worker record and the onboarding checklist from
    the default template are made, and a hired applicant stays hired. An opening past its closing day stops taking
    applications the next morning and its form answers 404."""
    got = members("hq", "citra", "ayu")
    if not got:
        return
    hq, citra, ayu = got
    today = kernel_today()
    st, op = hq.create("job_opening", {"title": "Barista", "location": "Toko Contoh Roti", "employment": "permanent",
                                        "openings": 2, "closes_on": str(today + datetime.timedelta(days=30)),
                                        "requirements": "Suka melayani pembeli"})
    if not check("head office opens a Barista opening", st == 201 and op.get("active") is True, (st, op)):
        return
    O = op["name"]
    st, k = hq.create("job_opening", {"title": "Kurir", "closes_on": str(today - datetime.timedelta(days=1))})
    K = (k or {}).get("name", "x")
    st, resp = ayu.create("job_opening", {"title": "Kasir"})
    check("a cashier cannot open a job opening -> 403", denied(st, resp), (st, resp))
    # a default onboarding template for the hire below
    st, tpl = hq.create("onboarding_template", {"template_name": "Karyawan toko", "is_default": True, "tasks": [
        {"task": "Siapkan seragam dan kartu nama", "owner_role": "head_office", "due_day": 0},
        {"task": "Kenalkan resep dan SOP toko", "owner_role": "outlet_supervisor", "due_day": 1},
        {"task": "Kumpulkan NPWP dan nomor rekening", "owner_role": "finance_manager", "due_day": 7}]})
    check("head office keeps a default onboarding template of three tasks", st == 201 and len(tpl.get("tasks", [])) == 3, (st, tpl))
    st, resp = hq.create("onboarding_template", {"template_name": "Kosong", "tasks": []})
    check("a template without tasks is refused", st == 422 and "has_tasks" in rules_of(resp), (st, resp))

    st, resp = ayu.call("POST", f"/api/v1/portal/{PAGE}/open", {"record": O})
    check("a cashier cannot switch the application form on -> 403", st == 403, (st, resp))
    st, link = hq.call("POST", f"/api/v1/portal/{PAGE}/open", {"record": O})
    url = (link or {}).get("url", "")
    if not check("head office switches the Barista form on: one address for this opening", st in (200, 201) and f"/p/{ORG}/{PAGE}/@" in url, (st, link)):
        return
    base = url[url.index("/p/"):]
    hq.call("POST", f"/api/v1/portal/{PAGE}/open", {"record": K})
    v, v2, v3 = (Visitor(CTX["kernel"].base, f"10.9.0.{i}") for i in (1, 2, 3))
    eq("the bare form address (no opening) is 404", v.call("GET", f"/p/{ORG}/{PAGE}/data")[0], 404)
    st, d, _ = v.call("GET", base + "/data")
    if not check("the form's data -> 200 with the opening's title", st == 200 and (d.get("anchor") or {}).get("title") == "Barista", (st, d)):
        return
    eq("it asks city, education, experience, expected pay and a note, in order", [f["name"] for f in d.get("fields", [])],
       ["city", "education", "experience", "expected_salary", "message"])
    eq("the personal fields are marked (UU PDP), the expected pay is not",
       {f["name"]: bool(f.get("personal")) for f in d.get("fields", [])},
       {"city": True, "education": True, "experience": True, "expected_salary": False, "message": True})
    eq("name and phone are required and personal, email optional",
       {k_: (x.get("required"), bool(x.get("personal"))) for k_, x in (d.get("visitor") or {}).items()},
       {"name": (True, True), "phone": (True, True), "email": (False, True)})
    check("the form asks for consent and a required CV (PDF or photo, 3 files, 5 MB)",
          "dihapus" in json.dumps(d.get("consent")) and (d.get("attachments") or {}).get("required") is True
          and (d.get("attachments") or {}).get("max_files") == 3 and "application/pdf" in (d.get("attachments") or {}).get("accept", []), d)

    n0 = len(applicants(hq, O))
    # The form's notice counts against the kernel's 60 system notices a minute per organisation (contract 0066 §3), which
    # the scenarios before this one may have spent on kernel notices the audit does not list: send in a fresh minute.
    room_for_notices(api, need=5)
    time.sleep(61 - datetime.datetime.now().second)
    form = fresh_form(v, base)
    RINI = {"name": "Rini Pelamar", "phone": "0812 0000 7301", "email": "rini@example.com"}
    FIELDS = {"city": "Yogyakarta", "education": "sma", "experience": "2 tahun barista di kafe", "expected_salary": 3_200_000,
              "message": "Saya suka kopi dan roti"}
    st, r = apply(v, base, form, RINI, FIELDS, uploads=[], consent=False)
    eq("without the consent ticked -> 400 portal_consent", (st, err(r)), (400, "portal_consent"))
    st, r = apply(v, base, form, RINI, FIELDS, uploads=[])
    eq("without the CV -> 400 portal_required (attachments)", (st, err(r), ((r or {}).get("error") or {}).get("key")), (400, "portal_required", "attachments"))
    st, up = upload(v, base, form, "cv-rini.pdf", PDF)
    if not check("the CV uploads -> 201 with an upload id", st == 201 and str((up or {}).get("upload", "")).startswith("pu_"), (st, up)):
        return
    st, bad = upload(v, base, form, "cv.exe", b"MZ\x90\x00" + b"\x00" * 64, "application/pdf")
    eq("a file that is not a PDF or a photo is refused whatever its name says -> 415", (st, err(bad)), (415, "portal_file_type"))
    eq("nothing written yet", len(applicants(hq, O)), n0)
    st, r = apply(v, base, form, RINI, dict(FIELDS, stage="hired", worker="WRK-0001", source="referral", rating=5),
                  uploads=[up["upload"]])
    eq("the application -> 201 with the thanks only", (st, sorted(r or {})), (201, ["thanks"]))
    rows = applicants(hq, O)
    eq("one applicant written for the Barista opening", len(rows), n0 + 1)
    a = max(rows, key=lambda x: x["name"]) if rows else {}
    A = a.get("name", "x")
    eq("stored: the visitor's data, stage new, source web, no worker, no rating (pushed values ignored)",
       (a.get("applicant_name"), a.get("phone"), a.get("education"), a.get("expected_salary"), a.get("stage"), a.get("source"), a.get("worker") or "", a.get("rating") or 0,
        a.get("created_by", "").startswith("portal:open:")),
       ("Rini Pelamar", "+6281200007301", "sma", 3_200_000, "new", "web", "", 0, True))
    st, files = hq.call("GET", f"/api/v1/r/job_applicant/{Api.q(A)}/attachments")
    names = [f.get("filename") for f in ((files or {}).get("data") if isinstance(files, dict) else files) or []]
    eq("the CV is the application's attachment", (st, names), (200, ["cv-rini.pdf"]))
    notes = inbox(hq, "kernel.portal.submitted", rec_link("job_applicant", A))
    check("head office gets the form's notice for the application, without the applicant's phone",
          len(notes) == 1 and "7301" not in json.dumps(notes), notes)
    st, r = apply(v2, base, fresh_form(v2, base), {"name": "Bot", "phone": "0812 0000 7399"}, FIELDS, uploads=[], honeypot=True)
    eq("a bot filling the hidden field -> 201, nothing written", (st, len(applicants(hq, O))), (201, n0 + 1))
    form3 = fresh_form(v3, base)
    answers = [apply(v3, base, form3, {"name": "Cepat", "phone": "0812 0000 7302"}, FIELDS, uploads=[], consent=False)[0] for _ in range(6)]
    eq("six quick sends from one address: five answered, the sixth rate limited (429)", answers, [400] * 5 + [429])
    eq("no refused send wrote an applicant", len(applicants(hq, O)), n0 + 1)

    # --- selection
    st, resp = hq.patch("job_applicant", A, {"stage": "interview"})
    check("an interview needs its time", st == 422 and "interview_needs_time" in rules_of(resp), (st, resp))
    at = f"{today + datetime.timedelta(days=2)}T10:00:00+07:00"
    st, resp = hq.patch("job_applicant", A, {"stage": "interview", "interview_at": at, "interviewer": "USR-005"})
    check("head office sets the interview with Citra", st == 200, (st, resp))
    st, other = hq.create("job_applicant", {"job_opening": O, "applicant_name": "Sari Datang", "phone": "0812 0000 7303"})
    check("head office records a walk-in applicant (source walk_in)", st == 201 and other.get("source") == "walk_in", (st, other))
    eq("Citra reads only the application given to her", [x["name"] for x in citra.find("job_applicant", "true")], [A])
    st, resp = citra.patch("job_applicant", A, {"rating": 4, "review_notes": "Ramah, paham kopi"})
    check("Citra scores it", st == 200 and rec(resp).get("rating") == 4, (st, resp))
    st, resp = citra.patch("job_applicant", (other or {}).get("name", "x"), {"rating": 5})
    check("Citra cannot touch the walk-in she was not given", st in (403, 404), (st, resp))
    st, resp = citra.patch("job_applicant", A, {"stage": "hired"})
    check("Citra cannot hire (the worker record is head office's): refused, still interview",
          st == 422 and "hire_by_head_office" in rules_of(resp) and hq.get("job_applicant", A).get("stage") == "interview", (st, resp))
    st, resp = hq.patch("job_applicant", A, {"stage": "hired"})
    a = hq.get("job_applicant", A)
    W = a.get("worker", "")
    if not check("head office hires Rini: her worker record is linked", st == 200 and W, (st, resp, a)):
        return
    w = hq.get("worker", W)
    eq("the worker: her name, phone, the position, active", (w.get("worker_name"), w.get("phone"), w.get("role_title"), w.get("active")),
       ("Rini Pelamar", "+6281200007301", "Barista", True))
    ob = hq.find("employee_onboarding", f"worker == '{W}'")
    eq("and her onboarding checklist from the default template: three open tasks",
       [(x.get("template"), x.get("origin"), x.get("task_count"), x.get("done_count")) for x in ob],
       [(tpl.get("name"), f"Pelamar {A}", 3, 0)])
    st, resp = hq.patch("job_applicant", A, {"stage": "rejected"})
    check("a hired applicant stays hired", st == 422 and "hired_stays" in rules_of(resp), (st, resp))
    CTX["hr_hire"] = (A, W, (ob or [{}])[0].get("name", ""))

    # --- closing day
    st, resp = api.call("POST", "/api/v1/flows/job_opening_close_daily/run", {"event": {"as_of": str(today)}})
    eq("the morning after its closing day the Kurir opening stops taking applications; Barista stays open",
       (st in (200, 201), hq.get("job_opening", K).get("active"), hq.get("job_opening", O).get("active")), (True, False, True))
    kurl = next((x.get("url", "") for x in (hq.call("GET", f"/api/v1/portal/{PAGE}/links")[1] or {}).get("data", []) if "kurir" in x.get("url", "")), "")
    if kurl:
        eq("its form answers 404", v.call("GET", kurl[kurl.index("/p/"):] + "/data")[0], 404)
    else:
        fail("the Kurir form address is listed", hq.call("GET", f"/api/v1/portal/{PAGE}/links"))


# ---------- onboarding (module onboarding)

def scenario_hr_onboarding(api):
    """Module onboarding (rangka-apps#173): a checklist saved with a template takes its tasks; a task is late once its
    day has passed; ticking needs a date; it is marked done (submitted) only when every task is; the outlet supervisor
    ticks tasks, finance reads, the new employee reads their own checklist and nobody else's."""
    got = members("hq", "citra", "fm", "gita", "bagas")
    if not got:
        return
    hq, citra, fm, gita, bagas = got
    tpls = [hq.get("onboarding_template", t["name"]) for t in hq.find("onboarding_template", "is_default")]
    workers = {w["employee"]: w["name"] for w in hq.find("worker", "employee != ''")}
    if not check("a default template and Gita's worker", bool(tpls) and "USR-008" in workers, (tpls, workers)):
        return
    start = kernel_today() - datetime.timedelta(days=3)
    st, o = hq.create("employee_onboarding", {"worker": workers["USR-008"], "start_date": str(start), "template": tpls[0]["name"]})
    if not check("head office starts Gita's checklist from the template", st == 201, (st, o)):
        return
    O = o["name"]
    o = hq.get("employee_onboarding", O)
    eq("its tasks are copied from the template; started 3 days ago, tasks due on day 0 and 1 are late",
       ([t.get("task") for t in o.get("tasks", [])], o.get("done_count"), o.get("overdue_count"), o.get("progress")),
       ([t.get("task") for t in tpls[0].get("tasks", [])], 0, 2, 0))
    st, resp = hq.verb("employee_onboarding", O, "submit")
    check("not done while tasks are open", st == 422 and "all_done" in rules_of(resp), (st, resp))
    tasks = o.get("tasks", [])
    st, resp = citra.patch("employee_onboarding", O, {"tasks": [dict(tasks[0], done=True)] + tasks[1:]})
    check("ticking a task needs its date", st == 422 and "done_has_date" in rules_of(resp), (st, resp))
    today = str(kernel_today())
    st, resp = citra.patch("employee_onboarding", O, {"tasks": [dict(t, done=True, done_on=today) for t in tasks]})
    o = rec(resp)
    eq("the outlet supervisor ticks every task: 100%, none late", (st, o.get("done_count"), o.get("progress"), o.get("overdue_count")), (200, 3, 100, 0))
    st, resp = citra.verb("employee_onboarding", O, "submit")
    check("the outlet supervisor cannot mark it done -> 403", denied(st, resp), (st, resp))
    st, resp = hq.verb("employee_onboarding", O, "submit")
    check("head office marks it done", st == 200 and rec(resp).get("docstatus") == 1, (st, resp))
    O = rec(resp).get("name") or O
    eq("Gita reads her own checklist; Bagas reads none; finance reads it",
       (len(gita.find("employee_onboarding", "true")), len(bagas.find("employee_onboarding", "true")), len(fm.find("employee_onboarding", f"name == '{O}'"))),
       (1, 0, 1))
    hire = CTX.get("hr_hire")
    if hire and hire[2]:
        ob = hq.get("employee_onboarding", hire[2])
        eq("the hire's checklist made by recruitment is a draft with the template's tasks", (ob.get("docstatus"), ob.get("task_count")), (0, 3))


# ---------- appraisal (module appraisal)

def scenario_hr_appraisal(api):
    """Module appraisal (rangka-apps#173): a cycle's goal weights must make 100%; opening the cycle drafts one appraisal
    per active worker with the goals and the reviewer, once; a second appraisal of a worker in the cycle is refused; the
    reviewer reads only theirs, scores each goal 1 to 5 and submits: final score = the weighted mean (60% x 4 + 40% x 3 =
    3,6, Baik); the employee reads their own appraisal once submitted; a closed cycle takes no more submits."""
    got = members("hq", "citra", "ayu", "bagas")
    if not got:
        return
    hq, citra, ayu, bagas = got
    y = kernel_today().year
    goals = [{"goal": "Layanan pembeli", "target": "Keluhan kurang dari 2 per bulan", "weight": 60},
             {"goal": "Kerapian toko", "target": "Cek harian lengkap", "weight": 30}]
    st, resp = hq.create("appraisal_cycle", {"cycle_name": f"Semester 1 {y}", "period_from": f"{y}-01-01", "period_to": f"{y}-06-30", "goals": goals})
    check("goal weights that do not make 100% are refused", st == 422 and "weights_total" in rules_of(resp), (st, resp))
    goals[1]["weight"] = 40
    st, c = hq.create("appraisal_cycle", {"cycle_name": f"Semester 1 {y}", "period_from": f"{y}-01-01", "period_to": f"{y}-06-30",
                                          "goals": goals, "reviewer": "USR-005"})
    if not check("head office prepares the cycle (60% + 40%), Citra as reviewer", st == 201 and c.get("total_weight") == 100, (st, c)):
        return
    C = c["name"]
    eq("a cycle being prepared drafts nothing", len(hq.find("appraisal", f"cycle == '{C}'")), 0)
    st, resp = hq.patch("appraisal_cycle", C, {"status": "open"})
    active = hq.find("worker", "active")
    drafts = hq.find("appraisal", f"cycle == '{C}'")
    citra_w = next((w["name"] for w in active if w.get("employee") == "USR-005"), "")
    eq("opening it drafts one appraisal per active worker, with the two goals and Citra (but on her own, which head office reviews)",
       (st, sorted(d["worker"] for d in drafts), {(len(hq.get("appraisal", d["name"]).get("goals", [])), d["reviewer"]) for d in drafts if d["worker"] != citra_w},
        [d["reviewer"] for d in drafts if d["worker"] == citra_w]),
       (200, sorted(w["name"] for w in active), {(2, "USR-005")}, [""]))
    hq.patch("appraisal_cycle", C, {"reviewer": "USR-005"})
    eq("saving the running cycle again makes no second appraisal", len(hq.find("appraisal", f"cycle == '{C}'")), len(drafts))
    workers = {w["employee"]: w["name"] for w in hq.find("worker", "employee != ''")}
    st, resp = hq.create("appraisal", {"cycle": C, "worker": workers["USR-003"], "goals": goals})
    check("a second appraisal of Ayu in the cycle is refused", st == 422 and "duplicate" in rules_of(resp), (st, resp))
    mine = lambda who: next((d["name"] for d in drafts if d["worker"] == workers[who]), "x")
    AY, BG = mine("USR-003"), mine("USR-004")
    AY0 = AY  # Ayu's draft name: submitting renames it, and the closed-cycle check below must not pick that old name
    hq.patch("appraisal", BG, {"reviewer": "USR-002"})
    eq("Citra reads the appraisals she reviews, not Bagas's (reviewed by Dodi)",
       (AY in [x["name"] for x in citra.find("appraisal", "true")], BG in [x["name"] for x in citra.find("appraisal", "true")]), (True, False))
    eq("Ayu does not read her draft appraisal", len(ayu.find("appraisal", "true")), 0)
    CI = next((d["name"] for d in drafts if d["worker"] == citra_w), "x")
    hq.patch("appraisal", CI, {"reviewer": "USR-005"})
    hq.patch("appraisal", CI, {"goals": [dict(x, score=5) for x in hq.get("appraisal", CI).get("goals", [])]})
    st, resp = citra.verb("appraisal", CI, "submit")
    check("named reviewer of her own appraisal, Citra still cannot submit it", st == 422 and "no_self_review" in rules_of(resp), (st, resp))
    hq.patch("appraisal", CI, {"reviewer": ""})
    st, resp = citra.verb("appraisal", AY, "submit")
    check("not submitted before every goal is scored", st == 422 and "all_scored" in rules_of(resp), (st, resp))
    g = hq.get("appraisal", AY).get("goals", [])
    st, resp = citra.patch("appraisal", AY, {"goals": [dict(g[0], score=4, result="Satu keluhan"), dict(g[1], score=3)],
                                             "strengths": "Ramah", "improvements": "Rak roti sore"})
    eq("Citra scores Ayu 4 and 3: final 3,6, Baik", (st, rec(resp).get("final_score"), rec(resp).get("rating")), (200, 3.6, "good"))
    st, resp = citra.verb("appraisal", AY, "submit")
    check("Citra submits Ayu's appraisal", st == 200 and rec(resp).get("docstatus") == 1, (st, resp))
    AY = rec(resp).get("name") or AY
    eq("Ayu reads her own submitted appraisal; Bagas does not", ([x["name"] for x in ayu.find("appraisal", "true")], len(bagas.find("appraisal", f"name == '{AY}'"))),
       ([AY], 0))
    hq.patch("appraisal_cycle", C, {"status": "closed"})
    other = next((d["name"] for d in drafts if d["name"] not in (AY0, AY, BG)), "x")
    og = hq.get("appraisal", other).get("goals", [])
    hq.patch("appraisal", other, {"goals": [dict(x, score=3) for x in og]})
    st, resp = hq.verb("appraisal", other, "submit")
    check("a closed cycle takes no more submits", st == 422 and "cycle_running" in rules_of(resp), (st, resp))
    ws = dashboard(hq, "rekrutmen_ringkas", 31)
    if ws:
        check("rekrutmen_ringkas counts the drafts left and the open openings", num(ws["appraisals_open"]) == len(drafts) - 1 and num(ws["openings"]) >= 1,
              {k_: num(w_) for k_, w_ in ws.items() if w_.get("type") == "number"})


SCENARIOS = [scenario_hr_employee_loan, scenario_hr_recruitment, scenario_hr_onboarding, scenario_hr_appraisal]
