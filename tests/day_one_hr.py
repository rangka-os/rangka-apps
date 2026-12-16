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
import sys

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
        "hr_guard": {"head_office": {"create"}, "outlet_supervisor": {"create"}},   # never stored (a flow's refusal)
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


SCENARIOS = [scenario_hr_employee_loan]
