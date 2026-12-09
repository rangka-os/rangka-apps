"""Day-one scenarios of module leave on demo-karyawan (rangka-apps#114): leave and permits with balances.

Loaded by tests/day_one.py (bind() hands over its helpers; the scenarios are appended to the demo-karyawan list, after the
payroll ones): `python3 tests/day_one.py --site demo-karyawan`. The leave dates sit in March of last year and in a month
four months back, away from the attendance periods the payroll scenarios submit. Every person and number is synthetic.

Members: Ayu (cashier, shop), Citra (outlet supervisor, shop), Bagas and Eko (employee, kitchen), Gita (employee, kitchen,
less than 12 months of service), Dodi (head office), Rina (finance). Scenarios:
  leave_request_within_balance, leave_public_holiday_not_counted, leave_over_balance_rejected, leave_cancel_returns_days,
  leave_concurrent_requests_cannot_overdraw, leave_unpaid_deducts_on_slip, leave_employee_sees_only_own,
  leave_no_balance_and_doctor_note, leave_worked_day_not_leave, leave_cancel_after_fill_refused,
  leave_outlet_and_rules, leave_two_outlets_month_boundary, leave_holiday_inside_and_untracked_cancel (audit 114 fixes),
  leave_r2_* (audit 114 r2 findings 1-6), leave_r3_* (audit 114 r3 findings 1-3), leave_r4_* (audit 114 r4), leave_r5_* (audit 114 r5).
"""
import calendar
import datetime
import json
import re
import secrets
import threading

H = {}
S = {}   # state shared by the scenarios, in order


def bind(m):
    for k in ("ok", "fail", "check", "eq", "CTX", "kernel_today", "check_print", "Api"):
        H[k] = getattr(m, k)
    globals().update(H)


def members(*keys):
    got = [CTX.get(k) for k in keys]
    if not all(got):
        fail("demo-karyawan leave: members signed in", CTX.get("login_error") or [k for k in keys if not CTX.get(k)])
        return None
    return got


def rec(resp):
    return ((resp or {}).get("record") or resp or {}) if isinstance(resp, dict) else {}


def said(resp, needle):
    return needle.lower() in json.dumps(resp, ensure_ascii=False).lower()


def monday_on_or_after(d):
    return d + datetime.timedelta(days=(7 - d.weekday()) % 7)


def week(n, start):
    """Monday of week n (0 based) from `start`, and the dates of its Friday."""
    mon = start + datetime.timedelta(days=7 * n)
    return mon, mon + datetime.timedelta(days=4)


def ltype(hq, code):
    rows = hq.find("leave_type", f"code == '{code}'")
    return rows[0]["name"] if rows else ""


def balance(hq, user, year):
    rows = hq.find("leave_balance", f"employee == '{user}' && year == {year}")
    return rows[0] if rows else {}


def request(cl, user, typ, d1, d2, **extra):
    return cl.create("leave_request", dict({"employee": user, "leave_type": typ, "date_from": str(d1), "date_to": str(d2)}, **extra))


def setup_state(hq):
    """Last year's March (the leave dates) and the grant day inside it."""
    if "Y" in S:
        return
    S["Y"] = kernel_today().year - 1
    S["start"] = monday_on_or_after(datetime.date(S["Y"], 3, 3))


def grant(api, as_of):
    return api.call("POST", "/api/v1/flows/leave_grant_daily/run", {"event": {"as_of": str(as_of)}})


def scenario_leave_request_within_balance(api):
    """The daily grant flow makes the five standard types (the site has them), gives the five employees with more than 12
    months of service 12 days for the year once (a second run adds none), a request within the balance is a draft the
    employee cannot approve, and the shop supervisor's approval spends its days from the balance."""
    got = members("hq", "ayu", "citra")
    if not got:
        return
    hq, ayu, citra = got
    setup_state(hq)
    Y, start = S["Y"], S["start"]
    st, _ = grant(api, f"{Y}-12-31")
    eq("the grant flow runs", st, 200)
    types = hq.find("leave_type", "name != ''")
    eq("the five standard leave types", sorted(t["code"] for t in types), ["annual", "joint", "maternity", "sick", "unpaid"])
    bals = hq.find("leave_balance", f"year == {Y}")
    eq("five employees get 12 annual days for last year", sorted((b["employee"], b["granted"], b["used"]) for b in bals),
       [("USR-002", 12, 0), ("USR-003", 12, 0), ("USR-004", 12, 0), ("USR-005", 12, 0), ("USR-006", 12, 0)])
    grant(api, f"{Y}-12-31")
    eq("a second grant run adds no second balance", len(hq.find("leave_balance", f"year == {Y}")), 5)
    S["annual"] = ltype(hq, "annual")
    mon, fri = week(0, start)
    st, r1 = request(ayu, "USR-003", S["annual"], mon, fri, reason="Pulang kampung")
    r1 = rec(r1)
    if not check("Ayu requests annual leave for one working week: a draft of 5 days waiting for approval",
                 st == 201 and r1.get("days") == 5 and r1.get("docstatus") == 0 and not r1.get("rejected") and r1.get("outlet") == "OUT-02", (st, r1)):
        return
    eq("the draft notes the balance left (12) and moves nothing", (r1.get("balance_left"), balance(hq, "USR-003", Y).get("used")), (12, 0))
    S["ayu_w1"] = r1["name"]
    st, resp = ayu.verb("leave_request", r1["name"], "submit")
    check("Ayu cannot approve her own request", st == 403, (st, resp))
    st, resp = citra.verb("leave_request", r1["name"], "submit")
    check("Citra (shop supervisor) approves it", st == 200 and rec(resp).get("docstatus") == 1, (st, resp))
    S["ayu_w1"] = rec(resp).get("name", r1["name"])   # a submitted request gets its number
    b = balance(hq, "USR-003", Y)
    eq("the approval spent 5 days: used 5, remaining 7", (b.get("used"), b.get("remaining")), (5, 7))


def scenario_leave_public_holiday_not_counted(api):
    """A public holiday on a weekday is not a day of leave; a cuti bersama day also takes one day off every annual balance
    (the default of the annual type) once; a request over weekend days only has no days and is refused."""
    got = members("hq", "ayu", "citra")
    if not got or "ayu_w1" not in S:
        return
    hq, ayu, citra = got
    Y, start = S["Y"], S["start"]
    mon, fri = week(1, start)
    wed, fri_day = mon + datetime.timedelta(days=2), fri
    st, h1 = hq.create("public_holiday", {"holiday_date": str(wed), "holiday_name": "Hari libur contoh"})
    check("head office adds a public holiday on the Wednesday", st == 201, (st, h1))
    st, h2 = hq.create("public_holiday", {"holiday_date": str(fri_day), "holiday_name": "Cuti bersama contoh", "joint": True})
    check("head office adds a cuti bersama on the Friday", st == 201, (st, h2))
    st, dup = hq.create("public_holiday", {"holiday_date": str(wed), "holiday_name": "Dobel"})
    check("a second holiday on the same day is refused", st in (409, 422), (st, dup))
    joint = sorted((b["employee"], b["joint_used"], b["remaining"]) for b in hq.find("leave_balance", f"year == {Y}"))
    eq("the cuti bersama took one day off each monthly employee's annual balance (Ayu 12 - 5 - 1 = 6), none off the daily "
       "workers Bagas and Eko, who are not paid the day (audit 114 r2 finding 4)", joint,
       [("USR-002", 1, 11), ("USR-003", 1, 6), ("USR-004", 0, 12), ("USR-005", 1, 11), ("USR-006", 0, 12)])
    st, r2 = request(ayu, "USR-003", S["annual"], mon, fri)
    r2 = rec(r2)
    check("Monday to Friday with a holiday on Wednesday and a cuti bersama on Friday is 3 days (2 holidays not counted)",
          st == 201 and r2.get("days") == 3 and r2.get("holiday_days") == 2 and r2.get("workdays") == 5, (st, r2))
    sat = mon + datetime.timedelta(days=5)
    st, bad = request(ayu, "USR-003", S["annual"], sat + datetime.timedelta(days=1), sat + datetime.timedelta(days=1))
    check("only a Sunday is refused (no day of leave)", st == 422 and said(bad, "akhir pekan"), (st, bad))
    st, satr = request(ayu, "USR-003", S["annual"], sat, sat + datetime.timedelta(days=1))
    check("Saturday and Sunday on the default six-day week is 1 day (audit 114 F4)", st == 201 and rec(satr).get("days") == 1, (st, satr))
    if st == 201:
        ayu.call("DELETE", f"/api/v1/r/leave_request/{rec(satr)['name']}")
    mat = ltype(hq, "maternity")
    st, mm = request(ayu, "USR-003", mat, mon, mon + datetime.timedelta(days=6))
    check("a type counting calendar days counts weekends and holidays (7 days) and has no balance", st == 201 and rec(mm).get("days") == 7, (st, mm))
    if st == 201:
        ayu.call("DELETE", f"/api/v1/r/leave_request/{rec(mm)['name']}")
    if st != 201 or not r2:
        return
    S["ayu_w2"] = r2["name"]
    st, resp = citra.verb("leave_request", r2["name"], "submit")
    check("Citra approves the 3 days", st == 200, (st, resp))
    S["ayu_w2"] = rec(resp).get("name", r2["name"])
    b = balance(hq, "USR-003", Y)
    eq("used 5 + 3 = 8, joint 1, remaining 3", (b.get("used"), b.get("joint_used"), b.get("remaining")), (8, 1, 3))
    unp = ltype(hq, "unpaid")
    st, o = request(ayu, "USR-003", unp, mon, mon)
    if st == 201:
        st2, resp = citra.verb("leave_request", rec(o)["name"], "submit")
        check("leave that overlaps approved leave is refused at approval", st2 == 422 and said(resp, "sudah punya cuti"), (st2, resp))
        ayu.call("DELETE", f"/api/v1/r/leave_request/{rec(o)['name']}")
    else:
        fail("Ayu drafts an overlapping permit", (st, o))


def scenario_leave_over_balance_rejected(api):
    """A request for more days than the balance has is refused when it is saved, with a message the employee can act on; the
    approval reads the live balance again, and a request using the last days empties it."""
    got = members("hq", "ayu", "citra")
    if not got or "ayu_w2" not in S:
        return
    hq, ayu, citra = got
    Y, start = S["Y"], S["start"]
    mon, fri = week(2, start)
    st, bad = request(ayu, "USR-003", S["annual"], mon, fri)
    check("5 days against 3 left is refused when saved", st == 422 and said(bad, "jatah cuti tidak cukup"), (st, bad))
    st, ok3 = request(ayu, "USR-003", S["annual"], mon, mon + datetime.timedelta(days=2))
    ok3 = rec(ok3)
    if not check("3 days against 3 left is accepted", st == 201 and ok3.get("days") == 3 and ok3.get("balance_left") == 3, (st, ok3)):
        return
    st, resp = citra.verb("leave_request", ok3["name"], "submit")
    check("the approval spends the last 3 days", st == 200, (st, resp))
    S["ayu_w3"] = rec(resp).get("name", ok3["name"])
    b = balance(hq, "USR-003", Y)
    eq("remaining 0", (b.get("used"), b.get("remaining")), (11, 0))
    tue = mon + datetime.timedelta(days=7)
    st, bad = request(ayu, "USR-003", S["annual"], tue, tue)
    check("one more day with nothing left is refused", st == 422 and said(bad, "jatah cuti tidak cukup"), (st, bad))


def scenario_leave_cancel_returns_days(api):
    """Cancelling approved leave returns its days to the balance (by the approver, never the employee); the freed days can
    be requested again."""
    got = members("hq", "ayu", "citra")
    if not got or "ayu_w1" not in S or "ayu_w3" not in S:
        return
    hq, ayu, citra = got
    Y, start = S["Y"], S["start"]
    st, resp = ayu.verb("leave_request", S["ayu_w1"], "cancel")
    check("Ayu cannot cancel approved leave herself", st == 403, (st, resp))
    st, resp = citra.verb("leave_request", S["ayu_w1"], "cancel")
    check("Citra cancels the approved week", st == 200 and rec(resp).get("docstatus") == 2, (st, resp))
    b = balance(hq, "USR-003", Y)
    eq("its 5 days came back: used 6, remaining 5", (b.get("used"), b.get("remaining")), (6, 5))
    tue = week(2, start)[0] + datetime.timedelta(days=7)
    st, again = request(ayu, "USR-003", S["annual"], tue, tue)
    check("a day can be requested again", st == 201, (st, again))
    if st == 201:
        ayu.call("DELETE", f"/api/v1/r/leave_request/{rec(again)['name']}")


def scenario_leave_concurrent_requests_cannot_overdraw(api):
    """Eko has 12 days (a daily worker loses none to the cuti bersama) and two drafts of 7 days each, both fine on their own. Head office
    approves both at the same moment: the flow read lock of contract 0025 serialises the approvals, exactly one succeeds and
    the balance is never overdrawn."""
    got = members("hq", "eko")
    if not got or "annual" not in S:
        return
    hq, eko = got
    Y, start = S["Y"], S["start"]
    names = []
    for n in (4, 6):
        mon, _ = week(n, start)
        st, r = request(eko, "USR-006", S["annual"], mon, mon + datetime.timedelta(days=7))   # Monday to the next Monday, six-day week: 7 days
        r = rec(r)
        if not check(f"Eko drafts 7 days from week {n}", st == 201 and r.get("days") == 7, (st, r)):
            return
        names.append(r["name"])
    results = []

    def go(n):
        results.append(hq.verb("leave_request", n, "submit"))

    th = [threading.Thread(target=go, args=(n,)) for n in names]
    for t in th:
        t.start()
    for t in th:
        t.join()
    codes = sorted(st for st, _ in results)
    check("exactly one of the two approvals went through, the other was refused", codes[0] == 200 and codes[1] != 200, results)
    loser = [resp for st, resp in results if st != 200]
    check("the refused one says the balance is not enough", bool(loser) and said(loser[0], "jatah cuti tidak cukup"), loser)
    b = balance(hq, "USR-006", Y)
    eq("used 7, remaining 5: never overdrawn", (b.get("used"), b.get("remaining")), (7, 5))


def month_back(today, n):
    y, mth = today.year, today.month - n
    while mth < 1:
        y, mth = y - 1, mth + 12
    return datetime.date(y, mth, 1)


def scenario_leave_unpaid_deducts_on_slip(api):
    """Approved unpaid leave reaches the payslip: Ayu (3.000.000 a month) takes 2 unpaid days and her slip is cut by
    salary / 25 per day; Bagas (120.000 a day) takes 1 unpaid day and 1 paid annual day and is paid for the paid day, the
    unpaid day shown with its basis and never taken off twice. Leave is decided before the attendance period; after the
    period is submitted its days can no longer be approved or cancelled."""
    got = members("fm", "hq", "ayu", "bagas", "citra")
    if not got:
        return
    fm, hq, ayu, bagas, citra = got
    t = kernel_today()
    st, _ = grant(api, t)   # this year's balances (the month four months back may be in it)
    eq("this year's grant runs", st, 200)
    pf = month_back(t, 4)
    pt = pf.replace(day=calendar.monthrange(pf.year, pf.month)[1])
    mon = monday_on_or_after(pf)
    unp, annual = ltype(hq, "unpaid"), ltype(hq, "annual")
    st, a = request(ayu, "USR-003", unp, mon + datetime.timedelta(days=1), mon + datetime.timedelta(days=2), reason="Urusan keluarga")
    a = rec(a)
    if not check("Ayu requests 2 unpaid days", st == 201 and a.get("days") == 2 and a.get("is_unpaid") is True, (st, a)):
        return
    st, resp = citra.verb("leave_request", a["name"], "submit")
    check("Citra approves the unpaid days (no balance moves)", st == 200, (st, resp))
    a_name = rec(resp).get("name", a["name"])
    st, b1 = request(bagas, "USR-004", unp, mon + datetime.timedelta(days=3), mon + datetime.timedelta(days=3))
    st2, b2 = request(bagas, "USR-004", annual, mon + datetime.timedelta(days=4), mon + datetime.timedelta(days=4))
    if not check("Bagas requests 1 unpaid day and 1 annual day", st == 201 and st2 == 201, (st, b1, st2, b2)):
        return
    for n in (rec(b1)["name"], rec(b2)["name"]):
        st, resp = hq.verb("leave_request", n, "submit")
        check("head office approves Bagas's request", st == 200, (st, resp))
    st, per = hq.create("attendance_period", {"period_from": str(pf), "period_to": str(pt)})
    if not check(f"head office drafts the attendance period {pf}..{pt}", st == 201, (st, per)):
        return
    st, resp = hq.verb("attendance_period", per["name"], "submit")
    if not check("head office submits it: the leave is in the summaries", st == 200, (st, resp)):
        return
    per_name = rec(resp).get("name", per["name"])
    sums = {x["employee"]: x for x in hq.find("attendance_summary", f"attendance_period == '{per_name}'")}
    eq("Ayu's summary: 2 unpaid leave days, no paid leave", (sums.get("USR-003", {}).get("leave_days"), sums.get("USR-003", {}).get("unpaid_leave_days")), (0, 2))
    eq("Bagas's summary: 1 paid leave day, 1 unpaid leave day", (sums.get("USR-004", {}).get("leave_days"), sums.get("USR-004", {}).get("unpaid_leave_days")), (1, 1))
    eq("Citra's summary has no leave", (sums.get("USR-005", {}).get("leave_days"), sums.get("USR-005", {}).get("unpaid_leave_days")), (0, 0))
    st, resp = citra.verb("leave_request", a_name, "cancel")
    check("cancelling leave inside a summarised period is refused", st == 422 and said(resp, "sudah direkap"), (st, resp))
    st, late = request(ayu, "USR-003", unp, mon + datetime.timedelta(days=7), mon + datetime.timedelta(days=7))
    if st == 201:
        st2, resp = citra.verb("leave_request", rec(late)["name"], "submit")
        check("approving leave inside a summarised period is refused", st2 == 422 and said(resp, "sudah direkap"), (st2, resp))
        ayu.call("DELETE", f"/api/v1/r/leave_request/{rec(late)['name']}")
    # finance opens the run and ticks the fill
    g = H_gen()
    run_body = dict(g.RUN, period_from=str(pf), period_to=str(pt), tax_year=pt.year, tax_month=pt.month, pay_date=str(pt))
    st, run = fm.create("payroll_run", run_body)
    if not check(f"finance opens the internal run {pf}..{pt}", st == 201, (st, run)):
        return
    st, resp = fm.patch("payroll_run", run["name"], {"fill_from_attendance": True})
    check("finance ticks the fill", st == 200, (st, resp))
    slips = {s["employee"]: s for s in fm.find("payslip", f"payroll_run == '{run['name']}'")}
    ayu_s, bagas_s, citra_s = slips.get("USR-003", {}), slips.get("USR-004", {}), slips.get("USR-005", {})
    eq("Ayu's slip: 2 unpaid days, deduction 3.000.000 x 2 / 25 = 240.000, base pay 2.760.000",
       (ayu_s.get("unpaid_days"), ayu_s.get("unpaid_deduction"), ayu_s.get("base_pay")), (2, 240000, 2760000))
    check("Ayu's slip states the basis", bool(re.search(r"Gaji pokok bulanan / 25 x 2\D*hari", ayu_s.get("unpaid_basis", ""))), ayu_s.get("unpaid_basis"))
    eq("Bagas's slip: paid for the paid leave day only (1 x 120.000, as leave, not a day present), the unpaid day listed as 120.000 not paid",
       (bagas_s.get("days"), bagas_s.get("leave_days"), bagas_s.get("unpaid_days"), bagas_s.get("unpaid_deduction"), bagas_s.get("base_pay")), (0, 1, 1, 120000, 120000))
    eq("Bagas's per-attendance allowance is not paid on a leave day (audit 114 F5)", bagas_s.get("allowance_pay"), 0)
    check("Bagas's slip states the daily basis", bagas_s.get("unpaid_basis", "").startswith("Upah harian x"), bagas_s.get("unpaid_basis"))
    eq("Citra's slip has no unpaid days and no basis", (citra_s.get("unpaid_days"), citra_s.get("unpaid_deduction"), citra_s.get("unpaid_basis")), (0, 0, ""))
    if ayu_s.get("name"):
        check_print("Ayu's draft payslip", fm, "payslip", ayu_s["name"], "", ["Tidak dibayar 2 hari", "Gaji pokok bulanan / 25"])


def H_gen():
    import day_one_karyawan
    return day_one_karyawan.gen()


def scenario_leave_employee_sees_only_own(api):
    """An employee reads only their own requests and balances; a supervisor reads the requests of their outlet only; head
    office reads all."""
    got = members("hq", "ayu", "bagas", "citra")
    if not got:
        return
    hq, ayu, bagas, citra = got
    mine = bagas.find("leave_request", "name != ''")
    check("Bagas sees his requests and only his", bool(mine) and all(x["employee"] == "USR-004" for x in mine), [(x["name"], x["employee"]) for x in mine])
    st, resp = bagas.call("GET", f"/api/v1/r/leave_request/{S.get('ayu_w2', 'x')}")
    check("Bagas cannot open Ayu's request", st in (403, 404), (st, resp))
    bb = bagas.find("leave_balance", "name != ''")
    check("Bagas sees his own balances only", bool(bb) and all(x["employee"] == "USR-004" for x in bb), [(x["name"], x["employee"]) for x in bb])
    cr = citra.find("leave_request", "name != ''")
    check("Citra (shop) sees the shop's requests (Ayu's) and none of the kitchen's",
          bool(cr) and all(x["outlet"] == "OUT-02" for x in cr) and any(x["employee"] == "USR-003" for x in cr), [(x["employee"], x["outlet"]) for x in cr])
    allr = hq.find("leave_request", "name != ''")
    check("head office sees both outlets", {x["outlet"] for x in allr} >= {"OUT-01", "OUT-02"}, sorted({x["outlet"] for x in allr}))
    st, resp = bagas.create("leave_request", {"employee": "USR-003", "leave_type": ltype(hq, "unpaid"), "date_from": str(S["start"]), "date_to": str(S["start"])})
    check("Bagas cannot request leave for Ayu", st in (403, 422), (st, resp))


def scenario_leave_no_balance_and_doctor_note(api):
    """Less than 12 months of service has no annual balance (UU Ketenagakerjaan), so annual leave is refused with a message;
    sick leave needs the doctor's note attached before it is approved."""
    got = members("hq", "gita")
    if not got or "annual" not in S:
        return
    hq, gita = got
    t = kernel_today()
    st, prof = hq.create("leave_profile", {"employee": "USR-008", "outlet": "OUT-01", "join_date": str(t - datetime.timedelta(days=100))})
    check("head office gives Gita (100 days of service) a leave profile", st == 201, (st, prof))
    grant(api, t)
    eq("Gita has no annual balance this year", len(hq.find("leave_balance", f"employee == 'USR-008' && year == {t.year}")), 0)
    mon = monday_on_or_after(datetime.date(t.year, 1, 5))
    st, bad = request(gita, "USR-008", S["annual"], mon, mon)
    check("annual leave for Gita is refused: no balance yet", st == 422 and said(bad, "belum ada jatah cuti"), (st, bad))
    sick = ltype(hq, "sick")
    st, s1 = request(gita, "USR-008", sick, S["start"] + datetime.timedelta(days=56), S["start"] + datetime.timedelta(days=57))
    s1 = rec(s1)
    if not check("Gita requests 2 sick days (no balance needed)", st == 201 and s1.get("days") == 2, (st, s1)):
        return
    st, resp = hq.verb("leave_request", s1["name"], "submit")
    check("approving sick leave without the doctor's note is refused", st == 422 and said(resp, "surat dokter"), (st, resp))
    jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"\x00" * 64 + b"\xff\xd9"
    st, up = gita.upload(f"/api/v1/r/leave_request/{s1['name']}/attachments", {}, "surat-dokter.jpg", jpeg)
    att = (up or {}).get("id", "") if st == 201 else ""
    if check("Gita attaches the doctor's note", bool(att), (st, up)):
        st, resp = gita.patch("leave_request", s1["name"], {"attach": att})
        check("the note is saved on the request", st == 200, (st, resp))
        st, resp = hq.verb("leave_request", s1["name"], "submit")
        check("with the note, head office approves", st == 200 and rec(resp).get("docstatus") == 1, (st, resp))


def K():
    import day_one_karyawan
    return day_one_karyawan


def log_day(hq, cl, day, outlet, clock_in, clock_out):
    """A submitted log on a past day: entered late, held for approval, approved by head office. True when submitted."""
    st, resp, _ = K().full_day(cl, day, outlet, clock_in, clock_out, reason="Absen susulan")
    if st == 200:
        return True
    pend = [a for a in (resp or {}).get("approvals", []) if a.get("state") == "pending"] if isinstance(resp, dict) else []
    if st == 202 and pend:
        st, resp = K().decide(hq, pend[0]["id"])
        return st == 200 and rec(resp).get("docstatus") == 1
    fail("a past log is entered", (st, resp))
    return False


def fill_run(fm, pf, pt):
    g = H_gen()
    st, run = fm.create("payroll_run", dict(g.RUN, period_from=str(pf), period_to=str(pt), tax_year=pt.year, tax_month=pt.month, pay_date=str(pt)))
    if st != 201:
        fail(f"finance opens the run {pf}..{pt}", (st, run))
        return "", {}
    fm.patch("payroll_run", run["name"], {"fill_from_attendance": True})
    return run["name"], {x["employee"]: x for x in fm.find("payslip", f"payroll_run == '{run['name']}'")}


def scenario_leave_worked_day_not_leave(api):
    """Audit 114 F1, F4, F5, F7. Five months back. Repro A: Bagas (daily 120.000, allowance 15.000 a day) has paid annual
    leave on a Wednesday and clocks in that Wednesday: one calendar day is paid once, as a day present (1 day / 120.000 /
    allowance 15.000), never also as leave. Repro F: Ayu (monthly 3.000.000) takes unpaid leave Monday to Saturday of the
    first week (six working days on the six-day week, cut 6/25 = 720.000) and unpaid Thursday of the second week, which she
    works (not cut). A month of 27 unpaid days is accepted and the cut never exceeds the salary (F7)."""
    got = members("fm", "hq", "ayu", "bagas", "citra")
    if not got:
        return
    fm, hq, ayu, bagas, citra = got
    t = kernel_today()
    pf = month_back(t, 5)
    pt = pf.replace(day=calendar.monthrange(pf.year, pf.month)[1])
    grant(api, pt)
    mon = monday_on_or_after(pf)
    wed, sat, thu2 = mon + datetime.timedelta(days=2), mon + datetime.timedelta(days=5), mon + datetime.timedelta(days=10)
    annual, unp = ltype(hq, "annual"), ltype(hq, "unpaid")
    made = []
    for cl, user, typ, d1, d2 in ((bagas, "USR-004", annual, wed, wed), (ayu, "USR-003", unp, mon, sat), (ayu, "USR-003", unp, thu2, thu2)):
        st, r = request(cl, user, typ, d1, d2)
        if not check(f"{user} drafts leave {d1}..{d2}", st == 201, (st, r)):
            return
        made.append(rec(r))
    eq("Ayu's unpaid Monday to Saturday is 6 days on the six-day week (audit 114 F4)", (made[1].get("days"), made[1].get("week_days")), (6, 6))
    for r in made:
        st, resp = hq.verb("leave_request", r["name"], "submit")
        check("head office approves it", st == 200, (st, resp))
    bal_before = balance(hq, "USR-004", pf.year).get("used")
    check("Bagas clocks in on his leave Wednesday", log_day(hq, bagas, wed, "OUT-01", "06:00", "14:00"), wed)
    grant(api, pt)   # the morning refresh
    eq("the worked leave day comes back to Bagas's balance on the morning refresh (audit 114 r2 finding 5)",
       balance(hq, "USR-004", pf.year).get("used"), bal_before - 1)
    check("Ayu clocks in on her unpaid Thursday", log_day(hq, ayu, thu2, "OUT-02", "08:00", "17:00"), thu2)
    st, per = hq.create("attendance_period", {"period_from": str(pf), "period_to": str(pt)})
    st, resp = hq.verb("attendance_period", per.get("name", ""), "submit") if st == 201 else (st, per)
    if not check(f"head office submits the attendance period {pf}..{pt}", st == 200, (st, resp)):
        return
    pname = rec(resp).get("name", per.get("name"))
    sums = {x["employee"]: x for x in hq.find("attendance_summary", f"attendance_period == '{pname}'")}
    b, a = sums.get("USR-004", {}), sums.get("USR-003", {})
    eq("Bagas's summary: 1 present, 0 leave (the worked Wednesday is not leave, audit 114 F1)", (b.get("days_present"), b.get("leave_days")), (1, 0))
    eq("Ayu's summary: 1 present, 6 unpaid (the worked Thursday is not cut)", (a.get("days_present"), a.get("unpaid_leave_days")), (1, 6))
    _, slips = fill_run(fm, pf, pt)
    bs, ays = slips.get("USR-004", {}), slips.get("USR-003", {})
    eq("repro A, Bagas's slip: 1 day, 0 leave days, base 120.000, allowance 15.000 (was 2 / 240.000 / 30.000)",
       (bs.get("days"), bs.get("leave_days"), bs.get("base_pay"), bs.get("allowance_pay")), (1, 0, 120000, 15000))
    eq("repro F, Ayu's slip: 6 unpaid days, cut 3.000.000 x 6 / 25 = 720.000, base pay 2.280.000 (was 5 days / 600.000)",
       (ays.get("unpaid_days"), ays.get("unpaid_deduction"), ays.get("base_pay")), (6, 720000, 2280000))
    if ays.get("name"):
        st, resp = fm.patch("payslip", ays["name"], {"unpaid_days": 27})
        check("a month of 27 unpaid days is accepted (audit 114 F7)", st == 200, (st, resp))
        eq("the cut leaves the 1 day she worked paid (audit 114 r2 L1): deduction 3.000.000 - 120.000 = 2.880.000, base pay 120.000",
           (rec(resp).get("unpaid_deduction"), rec(resp).get("base_pay")), (2880000, 120000))
        st, resp = fm.patch("payslip", ays["name"], {"unpaid_days": 25})
        eq("25 unpaid days (= the divisor) and 1 day worked: the worked day stays paid (audit 114 r4 L2): deduction 2.880.000, "
           "base pay 120.000 (was 3.000.000 / 0)", (rec(resp).get("unpaid_deduction"), rec(resp).get("base_pay")), (2880000, 120000))
        fm.patch("payslip", ays["name"], {"unpaid_days": 6})


def scenario_leave_cancel_after_fill_refused(api):
    """Audit 114 F2. Six months back in two half-month periods: Ayu's 2 unpaid days in the first half reach the slip. Head
    office cancels the first half, the leave is cancelled, the first half is submitted again: the draft slip still says 2
    unpaid days, so its submit is refused (attendance_changed) and a new fill brings it to 0."""
    got = members("fm", "hq", "ayu", "citra")
    if not got:
        return
    fm, hq, ayu, citra = got
    t = kernel_today()
    pf = month_back(t, 6)
    pt = pf.replace(day=calendar.monthrange(pf.year, pf.month)[1])
    mid = pf.replace(day=15)
    grant(api, pt)
    mon = monday_on_or_after(pf)
    st, r = request(ayu, "USR-003", ltype(hq, "unpaid"), mon, mon + datetime.timedelta(days=1))
    st, resp = citra.verb("leave_request", rec(r).get("name", ""), "submit") if st == 201 else (st, r)
    if not check("Citra approves Ayu's 2 unpaid days", st == 200, (st, resp)):
        return
    leave = rec(resp).get("name")
    names = []
    for a, b in ((pf, mid), (mid + datetime.timedelta(days=1), pt)):
        st, per = hq.create("attendance_period", {"period_from": str(a), "period_to": str(b)})
        st, resp = hq.verb("attendance_period", per.get("name", ""), "submit") if st == 201 else (st, per)
        check(f"head office submits the period {a}..{b}", st == 200, (st, resp))
        names.append(rec(resp).get("name", per.get("name")))
    run, slips = fill_run(fm, pf, pt)
    slip = slips.get("USR-003", {})
    eq("Ayu's draft: 2 unpaid days, cut 240.000", (slip.get("unpaid_days"), slip.get("unpaid_deduction")), (2, 240000))
    st, resp = hq.verb("attendance_period", names[0], "cancel")
    check("head office cancels the first half", st == 200, (st, resp))
    st, resp = citra.verb("leave_request", leave, "cancel")
    check("Citra cancels the leave once no period covers it", st == 200, (st, resp))
    st, per = hq.create("attendance_period", {"period_from": str(pf), "period_to": str(mid)})
    st, resp = hq.verb("attendance_period", per.get("name", ""), "submit") if st == 201 else (st, per)
    check("head office submits the first half again", st == 200, (st, resp))
    st, resp = fm.verb("payslip", slip.get("name", ""), "submit")
    check("the stale draft (2 unpaid days, now 0) is refused at submit", st == 422, (st, resp))
    fm.patch("payroll_run", run, {"fill_from_attendance": True})
    again = fm.find("payslip", f"payroll_run == '{run}' && employee == 'USR-003'")
    eq("a new fill refreshes the draft: 0 unpaid days, no cut", [(x.get("unpaid_days"), x.get("unpaid_deduction")) for x in again], [(0, 0)])


def scenario_leave_outlet_and_rules(api):
    """Audit 114 F3, F6, L1. A kitchen employee cannot file leave on the shop; leave filed by head office on the shop for a
    kitchen employee is refused at approval once a kitchen period has summarised him; cuti bersama cannot be ticked after
    the day is added; a refused request cannot be reopened by its employee."""
    got = members("hq", "ayu", "bagas", "citra", "eko")
    if not got:
        return
    hq, ayu, bagas, citra, eko = got
    t = kernel_today()
    unp = ltype(hq, "unpaid")
    pf = month_back(t, 7)
    pt = pf.replace(day=calendar.monthrange(pf.year, pf.month)[1])
    mon = monday_on_or_after(pf)
    st, bad = request(eko, "USR-006", unp, mon, mon, outlet="OUT-02")
    check("Eko (kitchen) cannot file leave on the shop", st == 422 and said(bad, "outlet tempat kamu bekerja"), (st, bad))
    st, okr = request(eko, "USR-006", unp, mon, mon, outlet="OUT-01")
    check("on his own kitchen it is a draft", st == 201, (st, okr))
    if st == 201:
        eko.call("DELETE", f"/api/v1/r/leave_request/{rec(okr)['name']}")
    st, hr = request(hq, "USR-004", unp, mon + datetime.timedelta(days=1), mon + datetime.timedelta(days=1), outlet="OUT-02")
    check("head office drafts unpaid leave for Bagas on the shop", st == 201, (st, hr))
    # repro B: leave tagged to an outlet that is not where the employee clocks in, approved before any period
    thu = mon + datetime.timedelta(days=3)
    st, hb = request(hq, "USR-004", unp, thu, thu, outlet="OUT-02")
    st, resp = hq.verb("leave_request", rec(hb).get("name", ""), "submit") if st == 201 else (st, hb)
    check("head office files and approves Bagas's unpaid Thursday on the shop (repro B)", st == 200, (st, resp))
    eq("a request filed for someone else takes the employee's outlet, not the one typed (audit 114 r2 finding 1)", rec(resp).get("outlet"), "OUT-01")
    hb_name = rec(resp).get("name", "")
    log_day(hq, bagas, mon, "OUT-01", "06:00", "14:00")
    st, per = hq.create("attendance_period", {"period_from": str(pf), "period_to": str(pt), "only_outlet": "OUT-01"})
    st, resp = hq.verb("attendance_period", per.get("name", ""), "submit") if st == 201 else (st, per)
    check("head office submits the kitchen's period: Bagas is summarised there", st == 200, (st, resp))
    kname = rec(resp).get("name", per.get("name"))
    if rec(hr).get("name"):
        st, resp = hq.verb("leave_request", rec(hr)["name"], "submit")
        check("approving Bagas's shop-tagged leave inside his summarised days is refused", st == 422 and said(resp, "sudah direkap"), (st, resp))
        hq.call("DELETE", f"/api/v1/r/leave_request/{rec(hr)['name']}")
    st, resp = hq.verb("leave_request", hb_name, "cancel")
    check("cancelling the shop-tagged leave once the kitchen period summarised Bagas is refused (period_closed, repro B)",
          st == 422 and said(resp, "sudah direkap"), (st, resp))
    st, sper = hq.create("attendance_period", {"period_from": str(pf), "period_to": str(pt), "only_outlet": "OUT-02"})
    st, resp = hq.verb("attendance_period", sper.get("name", ""), "submit") if st == 201 else (st, sper)
    check("head office submits the shop's period of the same month", st == 200, (st, resp))
    sname = rec(resp).get("name", sper.get("name"))
    kb = [(x["days_present"], x["unpaid_leave_days"]) for x in hq.find("attendance_summary", f"attendance_period == '{kname}' && employee == 'USR-004'")]
    sb = [(x["days_present"], x["unpaid_leave_days"]) for x in hq.find("attendance_summary", f"attendance_period == '{sname}' && employee == 'USR-004'")]
    eq("Bagas's unpaid Thursday is counted exactly once, on his own kitchen: kitchen summary (1 present, 1 unpaid), no shop summary",
       (kb, sb), ([(1, 1)], []))
    day = pt + datetime.timedelta(days=3)
    st, h = hq.create("public_holiday", {"holiday_date": str(day), "holiday_name": "Libur contoh tetap"})
    if check("head office adds a public holiday", st == 201, (st, h)):
        st, resp = hq.patch("public_holiday", h["name"], {"joint": True})
        check("ticking cuti bersama after the day is added is refused with a message", st == 422 and said(resp, "cuti bersama tidak bisa diubah"), (st, resp))
        st, back = hq.call("GET", f"/api/v1/r/public_holiday/{h['name']}")
        eq("cuti bersama cannot be ticked after the day is added (audit 114 F6)", rec(back).get("joint"), False)
    last = pt if pt.weekday() != 6 else pt - datetime.timedelta(days=1)   # a working day (not a Sunday)
    st, r = request(ayu, "USR-003", unp, last, last)
    if st == 201 and rec(r).get("name"):
        n = rec(r)["name"]
        st, resp = citra.patch("leave_request", n, {"rejected": True, "decision_note": "Jadwal penuh"})
        check("Citra marks Ayu's request refused", st == 200, (st, resp))
        st, resp = ayu.patch("leave_request", n, {"rejected": False, "decision_note": ""})
        check("Ayu cannot clear the refusal (audit 114 L1)", st in (403, 404), (st, resp))
        ayu.call("DELETE", f"/api/v1/r/leave_request/{n}")
    elif st != 201:
        fail("Ayu drafts a permit", (st, r))


def workdays6(d1, d2):
    """Monday to Saturday days between two dates, both included (the six-day week; no public holiday in these months)."""
    return sum(1 for i in range((d2 - d1).days + 1) if (d1 + datetime.timedelta(days=i)).weekday() < 6)


def scenario_leave_two_outlets_month_boundary(api):
    """Hard cases: an employee of two outlets and leave across two payroll periods and a month boundary. Fajar (monthly
    2.800.000, outlet staff of the shop and the kitchen) takes unpaid leave on the shop from three days before the end of
    month M to the third working day of month M+1, and works one day of it at the kitchen. M is summarised for the whole
    business; M+1 per outlet. Each month's slip is cut only for its own unpaid working days (salary / 25 each), the day
    worked at the other outlet is never cut, and no day is counted twice across the two outlet summaries."""
    got = members("fm", "hq")
    if not got:
        return
    fm, hq = got
    k, org = CTX.get("kernel"), CTX.get("org") or "roti_contoh"
    pw = secrets.token_urlsafe(18)   # throwaway password of a throwaway database
    code, out = k.user_add("fajar@contohroti.test", "outlet_staff", org, "Fajar Contoh", outlets="OUT-02,OUT-01", record="USR-007", password=pw)
    fajar = Api.login(k.base, "fajar@contohroti.test", pw) if code == 0 else None
    if not check("Fajar (shop and kitchen) signs in", fajar is not None, out):
        return
    S["fajar"] = fajar
    t = kernel_today()
    # audit 114 L3: days taken on paper in a year with no balance yet never land on a later year's balance
    st, prof = hq.create("leave_profile", {"employee": "USR-007", "outlet": "OUT-02", "join_date": str(t - datetime.timedelta(days=400)),
                                           "opening_used": 2, "opening_year": t.year - 1})
    check("head office gives Fajar a leave profile with 2 days taken last year", st == 201, (st, prof))
    grant(api, t)
    eq("Fajar's first balance (this year) starts with 0 used, not last year's 2 (audit 114 L3)",
       [(b.get("granted"), b.get("used")) for b in hq.find("leave_balance", f"employee == 'USR-007' && year == {t.year}")], [(12, 0)])
    m1 = month_back(t, 9)
    m1_end = m1.replace(day=calendar.monthrange(m1.year, m1.month)[1])
    m2 = month_back(t, 8)
    m2_end = m2.replace(day=calendar.monthrange(m2.year, m2.month)[1])
    d1 = m1_end - datetime.timedelta(days=2)
    d2 = m2
    while workdays6(m2, d2) < 3:
        d2 += datetime.timedelta(days=1)
    worked = d2   # the last day of the leave, worked at the kitchen
    unp = ltype(hq, "unpaid")
    st, r = request(fajar, "USR-007", unp, d1, d2, outlet="OUT-02")
    r = rec(r)
    total = workdays6(d1, d2)
    if not check(f"Fajar drafts unpaid leave {d1}..{d2} on the shop: {total} working days", st == 201 and r.get("days") == total, (st, r)):
        return
    st, resp = hq.verb("leave_request", r["name"], "submit")
    check("head office approves it", st == 200, (st, resp))
    check("Fajar clocks in at the kitchen on the last day of his leave", log_day(hq, fajar, worked, "OUT-01", "08:00", "16:00"), worked)
    st, per = hq.create("attendance_period", {"period_from": str(m1), "period_to": str(m1_end)})
    st, resp = hq.verb("attendance_period", per.get("name", ""), "submit") if st == 201 else (st, per)
    check(f"head office submits month M {m1}..{m1_end} for the whole business", st == 200, (st, resp))
    p1 = rec(resp).get("name", per.get("name"))
    names = {}
    for o in ("OUT-01", "OUT-02"):
        st, per = hq.create("attendance_period", {"period_from": str(m2), "period_to": str(m2_end), "only_outlet": o})
        st, resp = hq.verb("attendance_period", per.get("name", ""), "submit") if st == 201 else (st, per)
        check(f"head office submits month M+1 for {o}", st == 200, (st, resp))
        names[o] = rec(resp).get("name", per.get("name"))
    n1, n2 = workdays6(d1, m1_end), workdays6(m2, d2) - 1
    s1 = [(x["days_present"], x["unpaid_leave_days"]) for x in hq.find("attendance_summary", f"attendance_period == '{p1}' && employee == 'USR-007'")]
    sk = [(x["days_present"], x["unpaid_leave_days"]) for x in hq.find("attendance_summary", f"attendance_period == '{names['OUT-01']}' && employee == 'USR-007'")]
    ss = [(x["days_present"], x["unpaid_leave_days"]) for x in hq.find("attendance_summary", f"attendance_period == '{names['OUT-02']}' && employee == 'USR-007'")]
    eq(f"M: {n1} unpaid days; M+1 kitchen: 1 present, 0 unpaid; M+1 shop: 0 present, {n2} unpaid (the kitchen day is not cut)",
       (s1, sk, ss), ([(0, n1)], [(1, 0)], [(0, n2)]))
    _, sl1 = fill_run(fm, m1, m1_end)
    _, sl2 = fill_run(fm, m2, m2_end)
    f1, f2 = sl1.get("USR-007", {}), sl2.get("USR-007", {})
    eq(f"M slip: {n1} unpaid days, cut 2.800.000 x {n1} / 25 = {round(2800000 * n1 / 25)}",
       (f1.get("unpaid_days"), f1.get("unpaid_deduction"), f1.get("base_pay")), (n1, round(2800000 * n1 / 25), 2800000 - round(2800000 * n1 / 25)))
    eq(f"M+1 slip (both outlet summaries): {n2} unpaid days, cut {round(2800000 * n2 / 25)}",
       (f2.get("unpaid_days"), f2.get("unpaid_deduction"), f2.get("base_pay")), (n2, round(2800000 * n2 / 25), 2800000 - round(2800000 * n2 / 25)))


def scenario_leave_holiday_inside_and_untracked_cancel(api):
    """Hard case and audit 114 L4, on last year's balances. Citra takes 3 annual days (Monday to Wednesday): a public
    holiday added afterwards on the Tuesday is refused (the balance already paid for that day); after the annual type is
    made untracked, cancelling the approved leave still gives its 3 days back (the request's own tracked flag counts)."""
    got = members("hq", "citra")
    if not got or "annual" not in S:
        return
    hq, citra = got
    Y, start = S["Y"], S["start"]
    mon = week(12, start)[0]
    before = balance(hq, "USR-005", Y)
    st, r = request(citra, "USR-005", S["annual"], mon, mon + datetime.timedelta(days=2))
    st, resp = hq.verb("leave_request", rec(r).get("name", ""), "submit") if st == 201 else (st, r)
    if not check("head office approves Citra's 3 annual days", st == 200, (st, resp)):
        return
    name = rec(resp).get("name")
    b = balance(hq, "USR-005", Y)
    eq("3 days spent", b.get("used", 0) - before.get("used", 0), 3)
    st, h = hq.create("public_holiday", {"holiday_date": str(mon + datetime.timedelta(days=1)), "holiday_name": "Libur susulan"})
    check("a public holiday added inside approved annual leave is refused", st == 422 and said(h, "sudah disetujui"), (st, h))
    lt = S["annual"]
    st, resp = hq.patch("leave_type", lt, {"tracked": False})
    check("head office makes the annual type untracked", st == 200, (st, resp))
    st, resp = hq.verb("leave_request", name, "cancel")
    check("head office cancels Citra's leave", st == 200, (st, resp))
    hq.patch("leave_type", lt, {"tracked": True})
    b2 = balance(hq, "USR-005", Y)
    eq("the 3 days came back although the type is untracked now (audit 114 L4)", b2.get("used"), before.get("used"))


# ---- audit 114 r2 (findings 1-6), the auditor's break scenarios in months 10 to 16 back ----

def month_end(pf):
    return pf.replace(day=calendar.monthrange(pf.year, pf.month)[1])


def submit_period(hq, pf, pt, outlet=""):
    body = {"period_from": str(pf), "period_to": str(pt)}
    if outlet:
        body["only_outlet"] = outlet
    st, per = hq.create("attendance_period", body)
    st, resp = hq.verb("attendance_period", per.get("name", ""), "submit") if st == 201 else (st, per)
    return st, rec(resp).get("name", per.get("name")), resp


def open_run(fm, pf, pt, **extra):
    """An internal run with the fill ticked: (status, run name, slips by employee, response)."""
    g = H_gen()
    st, run = fm.create("payroll_run", dict(g.RUN, period_from=str(pf), period_to=str(pt), tax_year=pt.year, tax_month=pt.month,
                                            pay_date=str(pt), **extra))
    if st != 201:
        return st, "", {}, run
    fm.patch("payroll_run", run["name"], {"fill_from_attendance": True})
    return st, run["name"], {x["employee"]: x for x in fm.find("payslip", f"payroll_run == '{run['name']}'")}, run


def pay(slip, *keys):
    return tuple((slip or {}).get(k) for k in keys)


def scenario_leave_r2_balance_worked_and_joint(api):
    """Audit 114 r2 findings 4 and 5, month 10 back. Bagas (daily 120.000) has annual leave Wednesday and Thursday and
    clocks in the Wednesday: the balance keeps only the Thursday spent; cancelling the leave returns only that day. Leave
    approved on a day he already worked spends nothing. A cuti bersama on a working Thursday takes a day off Ayu's annual
    balance (monthly, paid on the day) and none off Bagas's (daily, not paid the day)."""
    got = members("hq", "ayu", "bagas")
    if not got:
        return
    hq, ayu, bagas = got
    t = kernel_today()
    pf = month_back(t, 10)
    pt = month_end(pf)
    grant(api, pt)
    Y, mon = pf.year, monday_on_or_after(pf)
    annual = ltype(hq, "annual")
    wed, thu, fri = (mon + datetime.timedelta(days=i) for i in (2, 3, 4))
    used0 = balance(hq, "USR-004", Y).get("used", 0)
    st, r = request(bagas, "USR-004", annual, wed, thu)
    st, resp = hq.verb("leave_request", rec(r).get("name", ""), "submit") if st == 201 else (st, r)
    if not check("head office approves Bagas's annual Wednesday and Thursday", st == 200, (st, resp)):
        return
    leave = rec(resp).get("name")
    eq("2 days spent", balance(hq, "USR-004", Y).get("used", 0) - used0, 2)
    check("Bagas clocks in on the Wednesday", log_day(hq, bagas, wed, "OUT-01", "06:00", "14:00"), wed)
    grant(api, pt)   # the morning refresh recomputes the balance
    eq("finding 5: the worked Wednesday comes back, 1 day spent (was 2)", balance(hq, "USR-004", Y).get("used", 0) - used0, 1)
    st, resp = hq.verb("leave_request", leave, "cancel")
    check("head office cancels the leave", st == 200, (st, resp))
    eq("the cancel returns only the day not worked: back to the start (not 1 below it)", balance(hq, "USR-004", Y).get("used", 0), used0)
    check("Bagas clocks in on the Friday", log_day(hq, bagas, fri, "OUT-01", "06:00", "14:00"), fri)
    st, r = request(bagas, "USR-004", annual, fri, fri)
    st, resp = hq.verb("leave_request", rec(r).get("name", ""), "submit") if st == 201 else (st, r)
    check("leave approved on the Friday he already worked", st == 200, (st, resp))
    eq("it spends nothing from the balance", balance(hq, "USR-004", Y).get("used", 0), used0)
    hq.verb("leave_request", rec(resp).get("name", ""), "cancel")
    eq("and its cancel gives nothing back", balance(hq, "USR-004", Y).get("used", 0), used0)
    b0, a0 = balance(hq, "USR-004", Y), balance(hq, "USR-003", Y)
    thu2 = mon + datetime.timedelta(days=10)
    st, h = hq.create("public_holiday", {"holiday_date": str(thu2), "holiday_name": "Cuti bersama contoh r2", "joint": True})
    if not check(f"head office adds a cuti bersama on Thursday {thu2}", st == 201, (st, h)):
        return
    b1, a1 = balance(hq, "USR-004", Y), balance(hq, "USR-003", Y)
    eq("finding 4: Bagas (daily) keeps his balance (joint_used and remaining unchanged, was 9 -> 8)",
       (b1.get("joint_used"), b1.get("remaining")), (b0.get("joint_used"), b0.get("remaining")))
    eq("Ayu (monthly) loses one day to the cuti bersama", (a1.get("joint_used", 0) - a0.get("joint_used", 0), a0.get("remaining", 0) - a1.get("remaining", 0)), (1, 1))


def scenario_leave_r2_head_office_outlet(api):
    """Audit 114 r2 finding 1, month 11 back. Head office (Dodi, kitchen) files Ayu's (shop) unpaid Tuesday and
    Wednesday without an outlet: the request takes Ayu's outlet, and the shop's outlet run cuts the 2 days (240.000)
    once. Filing for an employee with no leave profile is refused."""
    got = members("fm", "hq", "ayu", "bagas")
    if not got:
        return
    fm, hq, ayu, bagas = got
    t = kernel_today()
    pf = month_back(t, 11)
    pt = month_end(pf)
    mon = monday_on_or_after(pf)
    unp = ltype(hq, "unpaid")
    st, bad = request(hq, "USR-001", unp, mon, mon)
    check("filing for an employee with no leave profile is refused with a message", st == 422 and said(bad, "belum punya Data cuti"), (st, bad))
    st, a = request(hq, "USR-003", unp, mon + datetime.timedelta(days=1), mon + datetime.timedelta(days=2))
    eq("finding 1: head office's request for Ayu is on Ayu's shop (was the filer's kitchen), 2 days",
       (st, rec(a).get("outlet"), rec(a).get("days")), (201, "OUT-02", 2))
    st, resp = hq.verb("leave_request", rec(a).get("name", ""), "submit")
    check("head office approves it", st == 200, (st, resp))
    check("Ayu clocks in on the Monday at the shop", log_day(hq, ayu, mon, "OUT-02", "08:00", "17:00"), mon)
    check("Bagas clocks in on the Monday at the kitchen", log_day(hq, bagas, mon, "OUT-01", "06:00", "14:00"), mon)
    for o in ("OUT-01", "OUT-02"):
        st, _, resp = submit_period(hq, pf, pt, o)
        check(f"head office submits the {o} period", st == 200, (st, resp))
    st, _, shop, resp = open_run(fm, pf, pt, outlet="OUT-02")
    check("finance opens and fills the shop's run", st == 201, (st, resp))
    st, _, kitchen, resp = open_run(fm, pf, pt, outlet="OUT-01")
    check("finance opens and fills the kitchen's run", st == 201, (st, resp))
    eq("Ayu's slip in the shop run: 2 unpaid days, cut 3.000.000 x 2 / 25 = 240.000, base 2.760.000 (was 0 / 0 / 3.000.000)",
       pay(shop.get("USR-003"), "unpaid_days", "unpaid_deduction", "base_pay"), (2, 240000, 2760000))
    eq("no slip for Ayu in the kitchen run", "USR-003" in kitchen, False)


def scenario_leave_r2_late_log_other_outlet(api):
    """Audit 114 r2 finding 2, month 12 back. Fajar (monthly 2.800.000, shop and kitchen) has unpaid leave on a Wednesday
    on the shop; the shop period is submitted and the run filled (cut 112.000). A log of that Wednesday at the kitchen is
    approved late: the draft can no longer be submitted (attendance_changed), and the refill pays the worked day
    (0 unpaid, no cut)."""
    got = members("fm", "hq")
    fajar = S.get("fajar")
    if not got or not fajar:
        return
    fm, hq = got
    t = kernel_today()
    pf = month_back(t, 12)
    pt = month_end(pf)
    wed = monday_on_or_after(pf) + datetime.timedelta(days=2)
    st, r = request(fajar, "USR-007", ltype(hq, "unpaid"), wed, wed, outlet="OUT-02")
    st, resp = hq.verb("leave_request", rec(r).get("name", ""), "submit") if st == 201 else (st, r)
    if not check("head office approves Fajar's unpaid Wednesday on the shop", st == 200, (st, resp)):
        return
    st, _, resp = submit_period(hq, pf, pt, "OUT-02")
    check("head office submits the shop's period", st == 200, (st, resp))
    st, run, slips, resp = open_run(fm, pf, pt)
    f = slips.get("USR-007")
    eq("Fajar's draft: 1 unpaid day, cut 2.800.000 / 25 = 112.000", pay(f, "unpaid_days", "unpaid_deduction"), (1, 112000))
    check("Fajar's late kitchen log of that Wednesday is approved", log_day(hq, fajar, wed, "OUT-01", "08:00", "16:00"), wed)
    st, _, resp = submit_period(hq, pf, pt, "OUT-01")
    check("head office submits the kitchen's period", st == 200, (st, resp))
    st, resp = fm.verb("payslip", (f or {}).get("name", ""), "submit", {"force": True})
    check("finding 2: the draft that cuts a worked day is refused at submit (attendance_changed)",
          st == 422 and any(e.get("rule") == "attendance_changed" for e in (resp or {}).get("errors", [])), (st, resp))
    fm.patch("payroll_run", run, {"fill_from_attendance": True})
    again = {x["employee"]: x for x in fm.find("payslip", f"payroll_run == '{run}'")}
    eq("the refill: 1 day present, 0 unpaid, cut 0, base 2.800.000 (was 1 / 1 / 112.000 / 2.688.000)",
       pay(again.get("USR-007"), "days", "unpaid_days", "unpaid_deduction", "base_pay"), (1, 0, 0, 2800000))


def scenario_leave_r2_one_week(api):
    """Audit 114 r2 finding 3, month 13 back. While the leave types count a six-day week, a five-day run is refused with a
    message. Once head office sets the types to five days, the five-day run counts Ayu's unpaid Friday to Monday (approved
    as 3 days on the six-day week) in the run's own week: 2 days (Saturday is not a working day), cut 3.000.000 x 2 / 21 =
    285.714 (was 3 days / 428.571). The types and the run go back to six days at the end."""
    got = members("fm", "hq", "ayu", "citra")
    if not got:
        return
    fm, hq, ayu, citra = got
    t = kernel_today()
    pf = month_back(t, 13)
    pt = month_end(pf)
    mon = monday_on_or_after(pf)
    fri, mon2 = mon + datetime.timedelta(days=4), mon + datetime.timedelta(days=7)
    st, r = request(ayu, "USR-003", ltype(hq, "unpaid"), fri, mon2)
    st, resp = citra.verb("leave_request", rec(r).get("name", ""), "submit") if st == 201 else (st, r)
    if not check("Citra approves Ayu's unpaid Friday to Monday (3 days on the six-day week)", st == 200 and rec(resp).get("days") == 3, (st, resp)):
        return
    st, _, resp = submit_period(hq, pf, pt)
    check("head office submits the period", st == 200, (st, resp))
    st, _, _, resp = open_run(fm, pf, pt, workdays_per_week=5)
    check("a five-day run is refused while the leave types count six days", st == 422 and said(resp, "Hari kerja per minggu"), (st, resp))
    types = hq.find("leave_type", "active && !calendar_days")
    for x in types:
        st, resp = hq.patch("leave_type", x["name"], {"week_days": 5})
        check(f"head office sets leave type {x.get('code')} to five days", st == 200, (st, resp))
    st, run, slips, resp = open_run(fm, pf, pt, workdays_per_week=5)
    if check("with the same week on both sides the five-day run opens", st == 201, (st, resp)):
        eq("Ayu's slip on the five-day run: 2 unpaid days, cut 285.714, base 2.714.286",
           pay(slips.get("USR-003"), "unpaid_days", "unpaid_deduction", "base_pay"), (2, 285714, 2714286))
    for x in types:
        hq.patch("leave_type", x["name"], {"week_days": 6})
    if run:
        st, resp = fm.patch("payroll_run", run, {"workdays_per_week": 6})
        check("the five-day run goes back to six days with the types", st == 200, (st, resp))


def scenario_leave_r2_calendar_leave_daily(api):
    """Audit 114 r2 finding 6, month 16 back. Gita (daily 100.000) takes maternity leave from the Monday of week 2 for 14
    calendar days: the request covers 14 days, the slip pays the 12 working days of the six-day week (1.200.000, was
    14 / 1.400.000)."""
    got = members("fm", "hq")
    if not got:
        return
    fm, hq = got
    t = kernel_today()
    pf = month_back(t, 16)
    pt = month_end(pf)
    m1 = monday_on_or_after(pf) + datetime.timedelta(days=7)
    st, g = request(hq, "USR-008", ltype(hq, "maternity"), m1, m1 + datetime.timedelta(days=13), outlet="OUT-01")
    st2, resp = hq.verb("leave_request", rec(g).get("name", ""), "submit") if st == 201 else (st, g)
    if not check("head office files and approves Gita's 14 calendar days of maternity leave", st2 == 200 and rec(g).get("days") == 14, (st, g, st2, resp)):
        return
    st, _, resp = submit_period(hq, pf, pt)
    check("head office submits the period", st == 200, (st, resp))
    st, _, slips, resp = open_run(fm, pf, pt)
    eq("Gita's slip: 0 present, 12 paid leave days, base 12 x 100.000 = 1.200.000",
       pay(slips.get("USR-008"), "days", "leave_days", "base_pay"), (0, 12, 1200000))


# ---- audit 114 r3 (findings 1-3) ----

FLOW_RUNS = ("leave_request_on_submit", "leave_request_on_cancel", "staff_attendance_leave_cancelled", "public_holiday_joint_apply",
             "leave_grant_daily")


def scenario_leave_r3_hand_runs_do_not_move_balance(api):
    """Audit 114 r3 finding 1, month 28 back. Every flow that writes a balance recomputes it from the records, so running
    any of them again by hand, 3 times each as Bagas (employee), Rina (finance) and Dodi (head office), leaves Bagas's
    balance where it is. Bagas took annual Monday to Thursday (4 days), a fifth day was approved and cancelled, a sixth
    approved and worked (given back on the morning refresh): used 4. Was: his runs of leave_request_on_cancel gave the
    cancelled day back again and again (4 -> 0), head office's run of leave_request_on_submit spent 4 days again."""
    got = members("fm", "hq", "bagas")
    if not got:
        return
    fm, hq, bagas = got
    t = kernel_today()
    pf = month_back(t, 28)
    pt = month_end(pf)
    Y, mon = pf.year, monday_on_or_after(pf)
    grant(api, pt)
    annual = ltype(hq, "annual")
    used0 = balance(hq, "USR-004", Y).get("used", 0)
    st, r = request(bagas, "USR-004", annual, mon, mon + datetime.timedelta(days=3))
    st, resp = hq.verb("leave_request", rec(r).get("name", ""), "submit") if st == 201 else (st, r)
    if not check("head office approves Bagas's annual Monday to Thursday", st == 200, (st, resp)):
        return
    approved = rec(resp).get("name")
    d = mon + datetime.timedelta(days=7)
    st, r = request(bagas, "USR-004", annual, d, d)
    st, resp = hq.verb("leave_request", rec(r).get("name", ""), "submit") if st == 201 else (st, r)
    cancelled = rec(resp).get("name")
    st, resp = hq.verb("leave_request", cancelled, "cancel")
    check("a fifth day approved and cancelled by head office", st == 200, (st, resp))
    d3 = mon + datetime.timedelta(days=15)
    st, r = request(bagas, "USR-004", annual, d3, d3)
    st, resp = hq.verb("leave_request", rec(r).get("name", ""), "submit") if st == 201 else (st, r)
    check("a sixth day approved", st == 200, (st, resp))
    check("Bagas clocks in on the sixth day", log_day(hq, bagas, d3, "OUT-01", "06:00", "14:00"), d3)
    d4 = mon + datetime.timedelta(days=16)
    check("and on the day after (no leave)", log_day(hq, bagas, d4, "OUT-01", "06:00", "14:00"), d4)
    grant(api, pt)
    eq("used 4 (Monday to Thursday; the cancelled day and the worked day are not spent)", balance(hq, "USR-004", Y).get("used", 0) - used0, 4)
    logs = hq.find("staff_attendance", f"employee == 'USR-004' && work_date == '{d4}' && docstatus == 1")
    st, resp = hq.verb("staff_attendance", logs[0]["name"] if logs else "", "cancel")
    check("head office cancels the log of the day after (a cancelled log to run the log flow on)", st == 200, (st, resp))
    st, h = hq.create("public_holiday", {"holiday_date": str(mon + datetime.timedelta(days=24)), "holiday_name": "Cuti bersama r3", "joint": True})
    check("head office adds a cuti bersama (a holiday to run the joint flow on)", st == 201, (st, h))
    before = balance(hq, "USR-004", Y)
    eq("still used 4, no cuti bersama for a daily worker", (before.get("used", 0) - used0, before.get("joint_used")), (4, 0))
    bodies = {"leave_request_on_submit": {"name": approved}, "leave_request_on_cancel": {"name": cancelled},
              "staff_attendance_leave_cancelled": {"name": logs[0]["name"] if logs else ""},
              "public_holiday_joint_apply": {"name": h.get("name", "")}, "leave_grant_daily": {"event": {"as_of": str(pt)}}}
    codes = {}
    for who, cl in (("Bagas", bagas), ("Rina", fm), ("Dodi", hq)):
        for flow in FLOW_RUNS:
            for _ in range(3):
                st, _out = cl.call("POST", f"/api/v1/flows/{flow}/run", bodies[flow])
                codes.setdefault(f"{who} {flow}", set()).add(st)
    after = balance(hq, "USR-004", Y)
    eq("45 hand runs later Bagas's balance is unchanged (granted, used, joint_used, remaining)",
       tuple(after.get(k) for k in ("granted", "used", "joint_used", "remaining")),
       tuple(before.get(k) for k in ("granted", "used", "joint_used", "remaining")))
    check("head office's runs went through (they recompute, they are not refused)",
          all(codes.get(f"Dodi {f}") == {200} for f in ("leave_request_on_submit", "leave_request_on_cancel", "public_holiday_joint_apply")), codes)


def scenario_leave_r3_full_month_unpaid_cut(api):
    """Audit 114 r3 finding 2, month 17 back. Ayu (monthly 3.000.000) takes unpaid Monday and Tuesday of the second week
    and works every other working day of the month (25 or more): the cut is still salary / 25 per unpaid day, 240.000,
    base 2.760.000 (was 0 / 3.000.000 once the days present reach 25)."""
    got = members("fm", "hq", "ayu", "citra")
    if not got:
        return
    fm, hq, ayu, citra = got
    t = kernel_today()
    pf = month_back(t, 17)
    pt = month_end(pf)
    mon2 = monday_on_or_after(pf) + datetime.timedelta(days=7)
    st, r = request(ayu, "USR-003", ltype(hq, "unpaid"), mon2, mon2 + datetime.timedelta(days=1))
    st, resp = citra.verb("leave_request", rec(r).get("name", ""), "submit") if st == 201 else (st, r)
    if not check("Citra approves Ayu's 2 unpaid days", st == 200, (st, resp)):
        return
    work = [pf + datetime.timedelta(days=i) for i in range((pt - pf).days + 1)]
    work = [d for d in work if d.weekday() < 6 and d not in (mon2, mon2 + datetime.timedelta(days=1))]
    ok_logs = sum(1 for d in work if log_day(hq, ayu, d, "OUT-02", "08:00", "17:00"))
    eq(f"Ayu clocks in on the other {len(work)} working days", ok_logs, len(work))
    st, _, resp = submit_period(hq, pf, pt)
    check("head office submits the period", st == 200, (st, resp))
    st, _, slips, resp = open_run(fm, pf, pt)
    eq(f"Ayu's slip: {len(work)} days present, 2 unpaid, cut 3.000.000 x 2 / 25 = 240.000, base 2.760.000",
       pay(slips.get("USR-003"), "days", "unpaid_days", "unpaid_deduction", "base_pay"), (len(work), 2, 240000, 2760000))


def scenario_leave_r3_finance_sees_no_logs(api):
    """Audit 114 r3 finding 3 (UU PDP). Finance fills payslips from the attendance summaries and never reads the staff
    logs: another person's log, its attachments (selfies), its history and the export are refused, and the list shows
    none, so no position or photo reaches finance."""
    got = members("fm", "hq")
    if not got:
        return
    fm, hq = got
    logs = hq.find("staff_attendance", "docstatus == 1")
    if not check("there are submitted logs", bool(logs), len(logs)):
        return
    n = logs[0]["name"]
    for what, path in (("list", "/api/v1/r/staff_attendance?limit=3"), ("record", f"/api/v1/r/staff_attendance/{n}"),
                       ("attachments", f"/api/v1/r/staff_attendance/{n}/attachments"), ("export", "/api/v1/export/r/staff_attendance"),
                       ("history", f"/api/v1/r/staff_attendance/{n}/versions")):
        st, out = fm.call("GET", path)
        rows = (out or {}).get("data") if isinstance(out, dict) else None
        # Rina is also a member, whose own logs (none: she does not clock in) a member reads: an empty list is fine
        check(f"finance cannot read other people's logs ({what}): {st}",
              st in (403, 404) or (what == "list" and st == 200 and not rows), (st, json.dumps(out, ensure_ascii=False)[:160]))
    sums = fm.find("attendance_summary", "!cancelled")
    check("finance reads the summaries with their worked dates", bool(sums) and "worked_dates" in sums[0], sums[:1])


# ---- audit 114 r4 (findings 1-2, L1), in the auditor's order ----

def profile_of(fm, user):
    ws = fm.find("worker", f"employee == '{user}'")
    ps = fm.find("payroll_profile", f"worker == '{ws[0]['name']}'") if ws else []
    return ps[0] if ps else {}


def scenario_leave_r4_joint_by_pay_basis_on_the_day(api):
    """Audit 114 r4 finding 1, month 31 back. A cuti bersama counts on the annual balance by how the employee was paid ON
    THAT DAY. Ayu (monthly) keeps her joint days when finance switches her to daily (was: all given back, 2 -> 0);
    Bagas (daily) is not charged the joint days from before his switch to monthly (was: 0 -> 2), only one after it."""
    got = members("fm", "hq")
    if not got:
        return
    fm, hq = got
    t = kernel_today()
    pf = month_back(t, 31)
    pt = month_end(pf)
    Y = pf.year
    grant(api, pt)
    d = monday_on_or_after(pf) + datetime.timedelta(days=10)   # a Thursday
    st, h = hq.create("public_holiday", {"holiday_date": str(d), "holiday_name": "Cuti bersama r4", "joint": True})
    if not check(f"head office adds a cuti bersama on {d}", st == 201, (st, h)):
        return
    ayu0, bagas0 = balance(hq, "USR-003", Y), balance(hq, "USR-004", Y)
    key = lambda b: tuple(b.get(k) for k in ("granted", "used", "joint_used", "remaining"))
    check("Ayu (monthly) has the joint day on her balance, Bagas (daily) has none", ayu0.get("joint_used", 0) >= 1 and bagas0.get("joint_used") == 0,
          (key(ayu0), key(bagas0)))
    pa, pb = profile_of(fm, "USR-003"), profile_of(fm, "USR-004")
    st, resp = fm.patch("payroll_profile", pa.get("name", ""), {"pay_basis": "daily"})
    check("finance switches Ayu from monthly to daily", st == 200, (st, resp))
    grant(api, pt)
    eq(f"finding 1: Ayu keeps her joint days {key(ayu0)} after the morning run (was all given back)", key(balance(hq, "USR-003", Y)), key(ayu0))
    st, resp = fm.patch("payroll_profile", pa.get("name", ""), {"pay_basis": "monthly", "monthly_salary": pa.get("monthly_salary") or 3000000})
    check("finance switches Ayu back to monthly", st == 200, (st, resp))
    st, resp = fm.patch("payroll_profile", pb.get("name", ""), {"pay_basis": "monthly", "monthly_salary": 3000000})
    check("finance switches Bagas from daily to monthly", st == 200, (st, resp))
    grant(api, pt)
    eq(f"Bagas is not charged the joint days from before his switch {key(bagas0)} (was charged 2)", key(balance(hq, "USR-004", Y)), key(bagas0))
    later = [t + datetime.timedelta(days=i) for i in range(1, (datetime.date(t.year, 12, 31) - t).days + 1)]
    later = [x for x in later if x.weekday() < 6 and not hq.find("public_holiday", f"holiday_date == '{x}'")]
    if later:
        now0 = balance(hq, "USR-004", t.year)
        st, h2 = hq.create("public_holiday", {"holiday_date": str(later[0]), "holiday_name": "Cuti bersama r4 sesudah", "joint": True})
        check(f"a cuti bersama after his switch ({later[0]})", st == 201, (st, h2))
        eq("Bagas (now monthly) is charged that one: joint_used + 1", balance(hq, "USR-004", t.year).get("joint_used", 0) - now0.get("joint_used", 0), 1)
    st, resp = fm.patch("payroll_profile", pb.get("name", ""), {"pay_basis": "daily", "monthly_salary": pb.get("monthly_salary") or 0})
    check("finance switches Bagas back to daily", st == 200, (st, resp))
    grant(api, pt)
    eq("Bagas's balance of that year is unchanged", key(balance(hq, "USR-004", Y)), key(bagas0))
    st, bad = fm.create("pay_basis_period", {"worker": pb.get("worker"), "pay_basis": "monthly"})
    check("a pay basis history row made by hand is refused", st == 422, (st, bad))


def scenario_leave_r4_late_log_before_the_other_period(api):
    """Audit 114 r4 finding 2, month 30 back, the auditor's order. Fajar's unpaid Wednesday (shop) is cut 112.000 on the
    draft; his kitchen log of that Wednesday is approved late and the kitchen has no period yet: finance's submit is
    refused (attendance_changed, was 200), and the refill gives 0 cut (finance still reads no log)."""
    got = members("fm", "hq")
    fajar = S.get("fajar")
    if not got or not fajar:
        return
    fm, hq = got
    t = kernel_today()
    pf = month_back(t, 30)
    pt = month_end(pf)
    wed = monday_on_or_after(pf) + datetime.timedelta(days=2)
    st, r = request(fajar, "USR-007", ltype(hq, "unpaid"), wed, wed, outlet="OUT-02")
    st, resp = hq.verb("leave_request", rec(r).get("name", ""), "submit") if st == 201 else (st, r)
    if not check("head office approves Fajar's unpaid Wednesday on the shop", st == 200, (st, resp)):
        return
    st, _, resp = submit_period(hq, pf, pt, "OUT-02")
    check("head office submits the shop's period", st == 200, (st, resp))
    st, run, slips, resp = open_run(fm, pf, pt)
    f = slips.get("USR-007")
    eq("Fajar's draft: 1 unpaid day, cut 112.000, base 2.688.000", pay(f, "unpaid_days", "unpaid_deduction", "base_pay"), (1, 112000, 2688000))
    check("Fajar's late kitchen log of that Wednesday is approved", log_day(hq, fajar, wed, "OUT-01", "08:00", "16:00"), wed)
    st, resp = fm.verb("payslip", (f or {}).get("name", ""), "submit", {"force": True})
    check("finding 2: with no kitchen period yet, the slip that cuts the worked day is refused (attendance_changed, was 200)",
          st == 422 and any(e.get("rule") == "attendance_changed" for e in (resp or {}).get("errors", [])), (st, resp))
    fm.patch("payroll_run", run, {"fill_from_attendance": True})
    again = {x["employee"]: x for x in fm.find("payslip", f"payroll_run == '{run}'")}
    eq("the refill: 0 unpaid, cut 0, base 2.800.000", pay(again.get("USR-007"), "unpaid_days", "unpaid_deduction", "base_pay"), (0, 0, 2800000))
    st, bad = hq.create("attendance_day", {"employee": "USR-007", "work_date": str(wed)})
    check("a day present made by hand is refused", st == 422, (st, bad))


def scenario_leave_r4_year_end_log(api):
    """Audit 114 r4 L1, December 36 months back. Bagas's annual Monday and Tuesday in late December; his log of the
    Monday is approved in January: the January morning run gives the day back on the December balance (was: only a run
    dated in December did)."""
    got = members("hq", "bagas")
    if not got:
        return
    hq, bagas = got
    Y = month_back(kernel_today(), 36).year
    grant(api, datetime.date(Y, 12, 31))
    m = monday_on_or_after(datetime.date(Y, 12, 20))
    st, r = request(bagas, "USR-004", ltype(hq, "annual"), m, m + datetime.timedelta(days=1))
    st, resp = hq.verb("leave_request", rec(r).get("name", ""), "submit") if st == 201 else (st, r)
    if not check(f"head office approves Bagas's annual {m} and the day after", st == 200, (st, resp)):
        return
    u0 = balance(hq, "USR-004", Y).get("used", 0)
    check("Bagas's log of the Monday is approved late", log_day(hq, bagas, m, "OUT-01", "06:00", "14:00"), m)
    grant(api, datetime.date(Y + 1, 1, 4))
    eq("the January morning run gives the worked day back on the December balance", balance(hq, "USR-004", Y).get("used", 0), u0 - 1)


def scenario_leave_r5_worker_linked_after_profile(api):
    """Audit 114 r5 finding 1, the usual karyawan_gaji order. Finance makes Hana's worker with no employee link and a
    daily payroll profile; head office links the worker to her account later (Tim); finance then switches her to
    monthly. The year-31-months-back cuti bersama days, when she was paid by the day, stay uncharged: (12, 0, 0, 12)
    (was (12, 0, 4, 8): the history copied an empty employee and was not found)."""
    got = members("fm", "hq")
    if not got:
        return
    fm, hq = got
    st, u = api.create("user", {"full_name": "Hana Contoh", "email": "hana@contohroti.test"})
    hana = rec(u).get("name", "")
    if not check("the owner adds Hana's employee record (Tim)", st == 201 and hana, (st, u)):
        return
    Y = month_back(kernel_today(), 31).year
    st, lp = hq.create("leave_profile", {"employee": hana, "outlet": "OUT-01", "join_date": "2020-01-06"})
    check("head office gives Hana a leave profile from 2020", st == 201, (st, lp))
    st, w = fm.create("worker", {"worker_name": "Hana Contoh"})
    wn = rec(w).get("name", "")
    st2, p = fm.create("payroll_profile", {"worker": wn, "pay_basis": "daily", "ptkp_status": "tk0"})
    pn = rec(p).get("name", "")
    if not check("finance makes Hana's worker (no account yet) and a daily payroll profile", st == 201 and st2 == 201, (st, w, st2, p)):
        return
    st, resp = hq.patch("worker", wn, {"employee": hana})
    check("head office links the worker to Hana's account afterwards", st == 200, (st, resp))
    joints = hq.find("public_holiday", f"joint && holiday_date >= '{Y}-01-01' && holiday_date <= '{Y}-12-31'")
    check(f"{Y} has cuti bersama days", len(joints) >= 1, joints)
    grant(api, datetime.date(Y, 12, 31))
    key = lambda b: tuple(b.get(k) for k in ("granted", "used", "joint_used", "remaining"))
    eq(f"Hana (daily) is charged none of the {Y} joint days", key(balance(hq, hana, Y)), (12, 0, 0, 12))
    st, resp = fm.patch("payroll_profile", pn, {"pay_basis": "monthly", "monthly_salary": 3000000})
    check("finance switches Hana from daily to monthly", st == 200, (st, resp))
    hist = fm.find("pay_basis_period", f"worker == '{wn}'")
    eq("her history is kept by worker: daily from 1900, monthly from today",
       sorted((h.get("pay_basis"), h.get("valid_from") == "1900-01-01") for h in hist), [("daily", True), ("monthly", False)])
    grant(api, datetime.date(Y, 12, 31))
    eq(f"finding 1 (r5): after the switch Hana's {Y} joint days stay uncharged (was (12, 0, 4, 8))",
       key(balance(hq, hana, Y)), (12, 0, 0, 12))
    st, resp = hq.call("POST", "/api/v1/flows/staff_attendance_day_submitted/run", {})
    check("an empty hand run of staff_attendance_day_submitted is refused with 4xx, not 500 (audit 114 r5 L2)", 400 <= st < 500, (st, resp))


SCENARIOS = [scenario_leave_request_within_balance, scenario_leave_public_holiday_not_counted, scenario_leave_over_balance_rejected,
             scenario_leave_cancel_returns_days, scenario_leave_concurrent_requests_cannot_overdraw, scenario_leave_unpaid_deducts_on_slip,
             scenario_leave_employee_sees_only_own, scenario_leave_no_balance_and_doctor_note,
             scenario_leave_worked_day_not_leave, scenario_leave_cancel_after_fill_refused, scenario_leave_outlet_and_rules,
             scenario_leave_two_outlets_month_boundary, scenario_leave_holiday_inside_and_untracked_cancel,
             scenario_leave_r2_balance_worked_and_joint, scenario_leave_r2_head_office_outlet, scenario_leave_r2_late_log_other_outlet,
             scenario_leave_r2_one_week, scenario_leave_r2_calendar_leave_daily,
             scenario_leave_r3_hand_runs_do_not_move_balance, scenario_leave_r3_full_month_unpaid_cut, scenario_leave_r3_finance_sees_no_logs,
             scenario_leave_r4_joint_by_pay_basis_on_the_day, scenario_leave_r4_late_log_before_the_other_period, scenario_leave_r4_year_end_log,
             scenario_leave_r5_worker_linked_after_profile]
