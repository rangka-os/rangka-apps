"""Day-one scenario of earlier income (payroll_opening, audit 2026-12-08 F1), run on demo-manpower after the payroll scenarios.

A business that starts its payroll here in July 2033 (internal runs July to December). Five permanent monthly workers
with BPJS off, so every amount is salary only and the expected numbers below are worked by hand from PMK 168/2023 (TER
of PP 58/2023 for July to November; December: Pasal 17 on the year, biaya jabatan 5% capped at 500.000 a month,
PTKP of UU PPh Pasal 7, PKP rounded down to thousands):

(a) Ani, TK/0, 10.000.000 a month, paid by this business since January; January to June were in the old payroll
    (gross 60.000.000, PPh 21 1.200.000 = 6 x 2% TER). December: year gross 120.000.000, biaya jabatan 6.000.000,
    net 114.000.000, PKP 60.000.000, tax 3.000.000, minus 1.200.000 and July to November 5 x 200.000 = 800.000.
    Without the opening it would be a refund of 850.000.
(d) Budi, the same pay as K/2 (PTKP 67.500.000, TER B 1,5%): opening tax 900.000, July to November 750.000, PKP
    46.500.000, tax 2.325.000, December 675.000.
(b) Citra, TK/0, hired in July, no earlier income: year gross 60.000.000, biaya jabatan 3.000.000 (6 months), PKP
    3.000.000, tax 150.000, December -850.000 (over-withheld, paid back on the slip). Not annualised: the tax subject
    existed since January (PMK 168/2023 Lampiran contoh I.2.1.1).
(c) Dodi, TK/0, hired in July, hands over the 1721-A1 of his earlier employer (January to June: net 57.000.000, tax
    150.000; PMK 168/2023 Lampiran contoh I.2.2.2): net here 57.000.000 (biaya jabatan 3.000.000 on this employer's
    6 months only, Pasal 10 ayat 3) + 57.000.000 = 114.000.000, PKP 60.000.000, tax 3.000.000, minus 150.000 and
    1.000.000: December 1.850.000.
(e) Eka, TK/0, 5.600.000 a month (the site's UMK; TER A 0,25% = 14.000), January to June in the old payroll (gross
    33.600.000) with 900.000 withheld, more than the year tax: year gross 67.200.000, biaya jabatan 3.360.000 (5%),
    net 63.840.000, PKP 9.840.000, tax 492.000, December 492.000 - 900.000 - 70.000 = -478.000, so the December net pay
    is 6.078.000 (PMK 168/2023 Lampiran: the employer returns the excess with the last bukti potong).
"""
import os
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import day_one_payroll as dp  # noqa: E402

YEAR = 2033
PERIOD_END = {7: 31, 8: 31, 9: 30, 10: 31, 11: 30, 12: 31, 6: 30}


def bind(m):
    dp.bind(m)
    globals().update(dp.H)


def scenario_payroll_opening(api):
    fm, pa = CTX.get("fm"), CTX.get("pa")
    if not (fm and pa):
        fail("payroll opening: members", CTX.get("login_error", "members missing"))
        return
    g = dp.gen()
    runs = {}
    for m in (7, 8, 9, 10, 11, 12):
        st, runs[m] = fm.create("payroll_run", {"run_kind": "internal", "period_from": f"{YEAR}-{m:02d}-01", "period_to": f"{YEAR}-{m:02d}-{PERIOD_END[m]}",
                                                "tax_year": YEAR, "tax_month": m, "pay_date": f"{YEAR}-{m:02d}-{PERIOD_END[m]}", "umk": g.UMK, "jkk_rate": 0.24,
                                                "jp_wage_cap": 11_086_300, "kes_wage_cap": 12_000_000, "workdays_per_week": 6})
        if not check(f"opening: internal run {YEAR}-{m:02d}", st == 201, (st, runs[m])):
            return
    people = {}
    for key, no, ptkp, salary in (("ani", "OP-01", "tk0", 10_000_000), ("budi", "OP-02", "k2", 10_000_000), ("citra", "OP-03", "tk0", 10_000_000),
                                  ("dodi", "OP-04", "tk0", 10_000_000), ("eka", "OP-05", "tk0", 5_600_000)):
        st, w = fm.create("worker", {"worker_name": f"Awal {key.title()}", "employee_no": no, "active": True})
        st2, prof = fm.create("payroll_profile", {"worker": (w or {}).get("name", ""), "ptkp_status": ptkp, "pay_basis": "monthly", "monthly_salary": salary,
                                                  "bpjs_tk": False, "bpjs_jp": False, "bpjs_kes": False, "nik": f"99990000000330{no[-2:]}"})
        if not check(f"opening: {no} {ptkp} {salary:,} a month, BPJS off", st == 201 and st2 == 201, (st, w, st2, prof)):
            return
        people[key] = (w["name"], prof["name"])

    def opening(key, **body):
        st, o = fm.create("payroll_opening", dict({"worker": people[key][0], "tax_year": YEAR, "month_from": 1, "month_to": 6}, **body))
        if st != 201:
            return st, o
        st, resp = fm.verb("payroll_opening", o["name"], "submit")
        return st, ((resp or {}).get("record", resp) if st == 200 else resp)

    def slip(key, m):
        st, s = fm.create("payslip", {"payroll_run": runs[m]["name"], "profile": people[key][1]})
        if st != 201:
            return st, s
        st, resp = fm.verb("payslip", s["name"], "submit")
        return st, ((resp or {}).get("record", resp) if st == 200 else resp)

    # rules of the record
    st, r = fm.create("payroll_opening", {"worker": people["ani"][0], "tax_year": YEAR, "month_from": 1, "month_to": 12, "gross_salary": 1})
    check("opening: December cannot be an opening month (the last month is always a slip here)", st == 422, (st, r))
    st, r = fm.create("payroll_opening", {"worker": people["ani"][0], "tax_year": YEAR, "month_from": 1, "month_to": 6, "gross_salary": 1_000_000.5})
    check("opening: amounts are whole rupiah", st == 422, (st, r))
    st, r = fm.create("payroll_opening", {"worker": people["dodi"][0], "tax_year": YEAR, "month_to": 6, "source": "previous_employer", "gross_salary": 60_000_000})
    check("opening: a previous employer's record takes the 1721-A1 lines, not this business's gross", st == 422, (st, r))
    st, r = opening("dodi", source="previous_employer", net_income=57_000_000, pph21=150_000)
    check("opening: a previous employer's record without the 1721-A1 number is refused at submit", st == 422 and "1721-A1" in str(r), (st, r))
    for d in fm.find("payroll_opening", f"worker == '{people['dodi'][0]}' && docstatus == 0"):
        fm.call("DELETE", f"/api/v1/r/payroll_opening/{d['name']}")

    # the earlier income of (a), (d), (c), (e)
    st, oa = opening("ani", gross_salary=60_000_000, pph21=1_200_000)
    check("opening: (a) Ani, January to June in the old payroll: 60.000.000 gross, 1.200.000 withheld", st == 200 and oa.get("gross") == 60_000_000 and oa.get("months") == 6, (st, oa))
    st, r = opening("ani", gross_salary=1_000_000, pph21=0)
    check("opening: a second record of the same worker, year and source is refused", st >= 400 and "sudah punya" in str(r).lower(), (st, r))
    for d in fm.find("payroll_opening", f"worker == '{people['ani'][0]}' && docstatus == 0"):
        fm.call("DELETE", f"/api/v1/r/payroll_opening/{d['name']}")
    st, ob = opening("budi", gross_salary=54_000_000, other_benefit=6_000_000, pph21=900_000)
    check("opening: (d) Budi K/2, 54.000.000 salary + 6.000.000 allowances, 900.000 withheld", st == 200 and ob.get("gross") == 60_000_000, (st, ob))
    st, od = opening("dodi", source="previous_employer", a1_number="2300000001", employer_name="PT Contoh Lama", net_income=57_000_000, pph21=150_000)
    check("opening: (c) Dodi's earlier employer's 1721-A1: net 57.000.000, tax 150.000", st == 200, (st, od))

    # a slip here for a month the opening covers (before any later slip exists)
    st, june = fm.create("payroll_run", {"run_kind": "internal", "period_from": f"{YEAR}-06-01", "period_to": f"{YEAR}-06-30", "tax_year": YEAR, "tax_month": 6,
                                         "pay_date": f"{YEAR}-06-30", "umk": g.UMK, "jkk_rate": 0.24, "jp_wage_cap": 11_086_300, "kes_wage_cap": 12_000_000,
                                         "workdays_per_week": 6})
    st, s6 = fm.create("payslip", {"payroll_run": (june or {}).get("name", ""), "profile": people["ani"][1]})
    st2, r = fm.verb("payslip", (s6 or {}).get("name", "x"), "submit")
    check("opening: a slip for June, which Ani's opening covers, is refused at submit", st == 201 and st2 >= 400 and "tidak boleh" in str(r).lower(), (st, s6, st2, r))
    fm.call("DELETE", f"/api/v1/r/payslip/{(s6 or {}).get('name', 'x')}")
    # July to November: monthly TER, untouched by the opening
    want_ter = {"ani": 200_000, "budi": 150_000, "citra": 200_000, "dodi": 200_000, "eka": 14_000}
    bad = []
    for m in (7, 8, 9, 10, 11):
        for key in ("ani", "budi", "citra", "dodi", "eka"):
            st, s = slip(key, m)
            if st != 200 or s.get("pph21") != want_ter[key]:
                bad.append((key, m, st, s.get("pph21") if st == 200 else s))
    check("opening: July to November slips withhold TER (A 2% / B 1,5% of 10.000.000, A 0,25% of 5.600.000)", not bad, bad[:4])
    # the opening of a business month that already has a slip here
    st, r = opening("citra", month_to=7, gross_salary=10_000_000, pph21=200_000)
    check("opening: earlier income of this business cannot cover a month already on a slip here", st >= 400 and "tidak boleh" in str(r).lower(), (st, r))
    for d in fm.find("payroll_opening", f"worker == '{people['citra'][0]}' && docstatus == 0"):
        fm.call("DELETE", f"/api/v1/r/payroll_opening/{d['name']}")

    # (e) Eka: the December draft is made first, the opening submitted after it: the draft is stale
    st, dec_e = fm.create("payslip", {"payroll_run": runs[12]["name"], "profile": people["eka"][1]})
    check("opening: Eka's December draft reads no earlier income yet", st == 201 and dec_e.get("opening_gross") == 0, (st, dec_e))
    st, oe = opening("eka", gross_salary=33_600_000, pph21=900_000)
    check("opening: (e) Eka, January to June in the old payroll: 33.600.000 gross, 900.000 withheld", st == 200, (st, oe))
    st, r = fm.verb("payslip", dec_e.get("name", "x"), "submit")
    check("opening: the December draft made before the opening is refused at submit (make it again)", st >= 400 and "buat lagi" in str(r).lower(), (st, r))
    fm.call("DELETE", f"/api/v1/r/payslip/{dec_e.get('name', 'x')}")

    # December
    dec = {}
    for key in ("ani", "budi", "citra", "dodi", "eka"):
        st, dec[key] = slip(key, 12)
        check(f"opening: {key}'s December slip submits", st == 200, (st, dec[key]))
    F = ("opening_gross", "opening_pph21", "opening_months", "prior_net", "prior_pph21", "ytd_gross", "ytd_pph21", "ytd_months",
         "year_gross", "job_cost", "year_net", "ptkp", "year_pkp", "year_pph21", "pph21", "net_pay")

    def row(key):
        return {f: dec[key].get(f) for f in F}

    eq("(a) migrated business, January to June entered: December 800.000", row("ani"),
       dict(opening_gross=60_000_000, opening_pph21=1_200_000, opening_months=6, prior_net=0, prior_pph21=0, ytd_gross=50_000_000, ytd_pph21=1_000_000,
            ytd_months=5, year_gross=120_000_000, job_cost=6_000_000, year_net=114_000_000, ptkp=54_000_000, year_pkp=60_000_000, year_pph21=3_000_000,
            pph21=800_000, net_pay=9_200_000))
    eq("(d) the same as K/2: PTKP 67.500.000, December 675.000", row("budi"),
       dict(opening_gross=60_000_000, opening_pph21=900_000, opening_months=6, prior_net=0, prior_pph21=0, ytd_gross=50_000_000, ytd_pph21=750_000,
            ytd_months=5, year_gross=120_000_000, job_cost=6_000_000, year_net=114_000_000, ptkp=67_500_000, year_pkp=46_500_000, year_pph21=2_325_000,
            pph21=675_000, net_pay=9_325_000))
    eq("(b) hired in July, no earlier income: not annualised, December pays back 850.000", row("citra"),
       dict(opening_gross=0, opening_pph21=0, opening_months=0, prior_net=0, prior_pph21=0, ytd_gross=50_000_000, ytd_pph21=1_000_000,
            ytd_months=5, year_gross=60_000_000, job_cost=3_000_000, year_net=57_000_000, ptkp=54_000_000, year_pkp=3_000_000, year_pph21=150_000,
            pph21=-850_000, net_pay=10_850_000))
    eq("(c) hired in July with the earlier employer's 1721-A1: biaya jabatan on 6 months here, December 1.850.000", row("dodi"),
       dict(opening_gross=0, opening_pph21=0, opening_months=0, prior_net=57_000_000, prior_pph21=150_000, ytd_gross=50_000_000, ytd_pph21=1_000_000,
            ytd_months=5, year_gross=60_000_000, job_cost=3_000_000, year_net=114_000_000, ptkp=54_000_000, year_pkp=60_000_000, year_pph21=3_000_000,
            pph21=1_850_000, net_pay=8_150_000))
    eq("(e) the opening tax is above the year tax: December -478.000, paid back with the salary", row("eka"),
       dict(opening_gross=33_600_000, opening_pph21=900_000, opening_months=6, prior_net=0, prior_pph21=0, ytd_gross=28_000_000, ytd_pph21=70_000,
            ytd_months=5, year_gross=67_200_000, job_cost=3_360_000, year_net=63_840_000, ptkp=54_000_000, year_pkp=9_840_000, year_pph21=492_000,
            pph21=-478_000, net_pay=6_078_000))

    # the 1721-A1 summaries
    ann = {a["worker"]: fm.get("pph21_annual", a["name"]) for a in fm.find("pph21_annual", f"tax_year == {YEAR} && !voided")}
    A = ("month_start", "month_end", "months", "withholding_status", "gross_salary", "other_benefit", "year_gross", "job_cost", "year_net", "prior_a1_number",
         "prior_net", "total_net", "year_pph21", "withheld_before", "prior_pph21", "last_withheld")

    def a1(key):
        x = ann.get(people[key][0]) or {}
        return {f: x.get(f) for f in A}

    eq("A1 (a): January to December, full year, the old payroll's months in the income and the tax withheld", a1("ani"),
       dict(month_start=1, month_end=12, months=12, withholding_status="full_year", gross_salary=120_000_000, other_benefit=0, year_gross=120_000_000,
            job_cost=6_000_000, year_net=114_000_000, prior_a1_number="", prior_net=0, total_net=114_000_000, year_pph21=3_000_000,
            withheld_before=2_200_000, prior_pph21=0, last_withheld=800_000))
    eq("A1 (d): salary and allowances of the old payroll on their own lines", (a1("budi")["gross_salary"], a1("budi")["other_benefit"]), (114_000_000, 6_000_000))
    eq("A1 (c): July to December, the earlier 1721-A1 on its own lines", a1("dodi"),
       dict(month_start=7, month_end=12, months=6, withholding_status="partial_year", gross_salary=60_000_000, other_benefit=0, year_gross=60_000_000,
            job_cost=3_000_000, year_net=57_000_000, prior_a1_number="2300000001", prior_net=57_000_000, total_net=114_000_000, year_pph21=3_000_000,
            withheld_before=1_000_000, prior_pph21=150_000, last_withheld=1_850_000))
    eq("A1 (b): July to December, partial year", (a1("citra")["month_start"], a1("citra")["withholding_status"], a1("citra")["last_withheld"]), (7, "partial_year", -850_000))
    # Coretax BPA1 of December
    st, p12 = fm.create("pph21_period", {"year": YEAR, "month": 12, "seller_tin": "0000000000000001", "seller_nitku": "0000000000000001000000",
                                         "withholding_date": f"{YEAR}-12-31"})
    st, body, ct = fm.html(f"/api/v1/r/pph21_period/{dp.Api.q((p12 or {}).get('name', 'x'))}/print?format=coretax_bpa1")
    if check("opening: BPA1 December downloads", st == 200, (st, body[:300])):
        rows = {x.findtext("CounterpartTin"): x for x in ET.fromstring(body.encode()).findall("ListOfA1/A1")}
        ani, dodi = rows.get("9999000000033001"), rows.get("9999000000033004")
        check("BPA1 (a): FullYear from January, salary 120.000.000, not a second employer",
              ani is not None and (ani.findtext("StatusOfWithholding"), ani.findtext("TaxPeriodMonthStart"), ani.findtext("SalaryPensionJhtTht"), ani.findtext("WorkForSecondEmployer"))
              == ("FullYear", "1", "120000000", "No"), body[:1500])
        check("BPA1 (c): second employer Yes with the earlier slip's number, income here only",
              dodi is not None and (dodi.findtext("WorkForSecondEmployer"), dodi.findtext("PrevWhTaxSlip"), dodi.findtext("TaxPeriodMonthStart"), dodi.findtext("SalaryPensionJhtTht"))
              == ("Yes", "2300000001", "7", "60000000"), body[:1500])
    x = ann.get(people["dodi"][0])
    if x:
        check_print("A1 print (c) with the earlier slip", fm, "pph21_annual", x["name"], "bukti_potong_a1",
                    ["2300000001", "PT Contoh Lama", "Rp 57.000.000", "Rp 114.000.000", "Rp 150.000", "Rp 1.850.000"])
    # an opening counted by a submitted December slip cannot be cancelled
    st, r = fm.verb("payroll_opening", oa.get("name", "x"), "cancel")
    check("opening: Ani's opening cannot be cancelled while her December slip counts it", st >= 400 and "batalkan slip" in str(r).lower(), (st, r))
    print("opening: December PPh 21 " + ", ".join(f"{k} {dec[k].get('pph21')}" for k in dec))


SCENARIOS = [scenario_payroll_opening]
