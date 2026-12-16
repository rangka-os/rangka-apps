#!/usr/bin/env python3
"""Writes modules/payroll/flows/payroll_run_fill.rk, payroll_run_fill_on_create.rk and payslip_from_attendance.rk (one
fill, three triggers) and payslip_attendance_guard.rk (the submit check of what the fill counted).

    python3 scripts/gen_payroll_fill_flows.py

payroll_run_fill and payroll_run_fill_on_create run when finance saves an internal payroll run with "Isi slip dari
absen" ticked (on an update or at create); they run as that person. payslip_from_attendance runs every morning as the
system for each open internal run (new slips on its first fill only, auto_filled; drafts refreshed on later
mornings), when the period is over, no staff attendance period over it is still
a draft and, with the attendance module, the submitted summaries reach the period's first and last day.

The fill of one run (rangka-apps#101 slice b):
- a new draft payslip (from_fill) per active worker with pay data whose employee record (worker.employee) has a
  non-cancelled attendance_summary inside the run's period (of the run's outlet when it names one); a daily worker needs
  at least one day present (a 0-day slip would leave the employee's BPJS share as a negative net pay, refused, and the
  whole fill with it). On a run of every outlet also each monthly worker without a summary (an owner or manager who does
  not clock in), except on a site with the projects module, where monthly workers may be outsourced staff paid by
  client runs. A worker with a live slip in the tax month (this run or another) gets no new one.
- a draft the fill made earlier in this run whose summary link is empty or no longer valid (the attendance period was
  cancelled, or the slip was filled before the attendance was submitted) is refreshed from the current summaries. A
  draft finance made by hand, or one linked to a valid summary, is never rewritten.
- fill_note: new, refreshed, workers skipped because they already have a slip in another run of the tax month (days at
  a second outlet are then not paid by this run), and summaries left out because they straddle the period's start or end.
Do not edit the generated flows by hand: change this script and run it again.
"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
out = os.path.join(ROOT, "modules", "payroll", "flows")

# Leave days (module leave, rangka-apps#114, audit 114 r2), counted here from the approved requests' dates and never
# from the summaries: payroll matches leave to the employee, not to the request's outlet, so an outlet run cuts or pays
# a leave day exactly once, in the run that makes the employee's slip (one slip per worker per tax month). A leave day
# is a working day of the RUN's week (workdays_per_week, the one source of the week for money: flows
# payroll_run_leave_week_* refuse a run whose week differs from the leave types'), inside the run's period, not a
# public holiday, and not a day worked at any outlet: a live attendance_day row of the employee (written when a log is
# submitted or its approval goes through, so a log approved late after the fill refuses the slip at submit whatever
# order the outlet periods come in: audit 114 r2 finding 2, r4 finding 2), or a date in the worked_dates of a live
# attendance summary that has no such row (logs from before attendance_day). Payroll never reads the logs, so finance
# sees no position or selfie (audit 114 r3 finding 3). A type counting calendar days
# (maternity) is paid on working days too (r2 finding 6). `leaves`, `lhols` and `wsums` are read by LEAVE_READS; the
# employee is an expression.
W = "(run.workdays_per_week == 5 ? 5 : 6)"
LO = "(r.date_from > run.period_from ? r.date_from : run.period_from)"
HI = "(r.date_to < run.period_to ? r.date_to : run.period_to)"
N = f"(days_between({LO}, {HI}) + 1)"
SD = f"(days_between('2000-01-03', {LO}) % 7)"
WDAYS = f"(int({W} * (({N} - {N} % 7) / 7)) + max(0, min({SD} + {N} % 7, {W}) - {SD}) + max(0, min({SD} + {N} % 7, 7 + {W}) - 7))"
HOLS = f"lhols.filter(h, h.holiday_date >= {LO} && h.holiday_date <= {HI} && days_between('2000-01-03', h.holiday_date) % 7 < {W}).size()"


def leave_days(emp, unpaid):
    day = f"days_between('2000-01-03', d) % 7 < {W} && !lhols.exists(h, h.holiday_date == d)"
    worked = (f"(adays.filter(a, a.employee == {emp}).map(a, a.work_date).filter(d, d >= {LO} && d <= {HI} && {day}).size()"
              f" + wsums.filter(s, s.employee == {emp}).map(s, s.worked_dates.split(',').filter(d, d != '' && d >= {LO} && d <= {HI}"
              f" && {day} && !adays.exists(a, a.employee == {emp} && a.work_date == d)).size()).sum())")
    kind = "r.is_unpaid" if unpaid else "!r.is_unpaid"
    return f"leaves.filter(r, r.employee == {emp} && {kind}).map(r, max(0, {WDAYS} - {HOLS} - {worked})).sum()"


# HAS(p): the worker of profile p has attendance that pays: a summary in the run (monthly) and, for a daily worker, at
# least one day present or of paid leave
HAS = ("w.employee != '' && (p.pay_basis == 'monthly' ? sums.exists(s, s.employee == w.employee)"
       " : sums.exists(s, s.employee == w.employee) && sums.filter(s, s.employee == w.employee).map(s, s.days_present).sum()"
       f" + {leave_days('w.employee', False)} > 0)")
FALLBACK = "(run.outlet == '' && p.pay_basis == 'monthly' && !app_installed('projects'))"
ONE_PROFILE = "profs.filter(q, q.worker == p.worker)[0].name == p.name"
NEW = (f"workers.exists(w, w.name == p.worker && (({HAS}) || {FALLBACK}))"
       f" && !taken.exists(t, t.worker == p.worker) && {ONE_PROFILE}")
EMP0 = "workers.filter(w, w.name == p.worker)[0].employee"
MINE0 = f"sums.filter(s, s.employee == {EMP0})"
SUMD, SUML, SUMO = (f"{MINE0}.map(s, s.days_present).sum()", f"{MINE0}.map(s, s.late_min_total).sum()",
                    f"{MINE0}.map(s, s.overtime_hours).sum()")
# leave days (module leave, audit 114 F2, r2): part of the snapshot, so a leave or a log changed after the fill refreshes
SUMU, SUMLV = leave_days(EMP0, True), leave_days(EMP0, False)
# a draft the fill made whose snapshot (att_*) no longer equals the worker's current summaries, or whose link is not one
# of them; only while the worker still has attendance that pays (a daily worker left with 0 days keeps the draft, which
# payslip_attendance_guard then refuses at submit)
REFRESH = (f"workers.exists(w, w.name == p.worker && ({HAS}))"
           f" && own.exists(d, d.worker == p.worker && (d.att_days != {SUMD} || d.att_late != {SUML} || d.att_ot != {SUMO}"
           f" || d.att_unpaid != {SUMU} || d.att_leave != {SUMLV}"
           " || !sums.exists(s, s.name == d.attendance_summary)))")
SKIPPED = (f"workers.exists(w, w.name == p.worker && ({HAS}))"
           " && taken.exists(t, t.worker == p.worker && t.payroll_run != run.name)")
EMP, MINE = EMP0, MINE0
# morning flow only: the run's attendance is complete (no draft attendance period over it; with the attendance module the
# submitted summaries reach the period's first and last day). It gates the first fill (new slips), not the refresh.
GATE = ("size(open_periods) == 0 && (!app_installed('attendance') || (sums.exists(s, s.period_from == run.period_from)"
        " && sums.exists(s, s.period_to == run.period_to)))")
# The worker's open kasbon with an installment plan (rangka-apps#117; at most one open, cash_advance_open_guard): the
# new slip deducts min(installment, what is left), read from its cash_advance_balance (`bal`). The worker's open
# employee loan (payroll 2.11, rangka-apps#173; at most one open, employee_loan_open_guard): the new slip deducts the
# balance's next installment (`loans`), the last month taking the remainder.
KASBON = '''cash_advance: "size(bal) > 0 ? bal[0].cash_advance : ''"
other_deduction: "size(bal) > 0 ? (bal[0].installment < bal[0].remaining ? bal[0].installment : bal[0].remaining) : 0"
employee_loan: "size(loans) > 0 ? loans[0].employee_loan : ''"
loan_deduction: "size(loans) > 0 ? loans[0].next_installment : 0"
reimbursement: "claims.map(c, c.amount).sum()"
piece_income: "comm.map(c, c.total).sum() > 0 ? comm.map(c, c.total).sum() : 0"'''
# Leave (module leave, rangka-apps#114): the days of approved unpaid leave become the slip's unpaid days (a monthly
# salary is cut by them, a daily worker's are informational); a daily worker is also paid for the days of paid leave
# (the slip's leave_days, paid at the day rate but not counted for the per-attendance allowance, audit 114 F5), a
# monthly one is paid in full whatever the leave. Counted by leave_days() above.
LEAVE_PAID = f"(p.pay_basis == 'daily' ? {SUMLV} : 0)"
ATTENDANCE = f'''attendance_summary: "size({MINE}) > 0 ? {MINE}[size({MINE}) - 1].name : ''"
days: "{MINE}.map(s, s.days_present).sum()"
leave_days: "{LEAVE_PAID}"
unpaid_days: "{SUMU}"
late_min_total: "{MINE}.map(s, s.late_min_total).sum()"
overtime_hours: "{MINE}.map(s, s.overtime_hours).sum()"
att_days: "{MINE}.map(s, s.days_present).sum()"
att_late: "{MINE}.map(s, s.late_min_total).sum()"
att_ot: "{MINE}.map(s, s.overtime_hours).sum()"
att_unpaid: "{SUMU}"
att_leave: "{SUMLV}"'''


# What leave_days() reads: the live summaries over the period at every outlet (their worked_dates) and the days present
# (attendance_day), then the public
# holidays and the approved leave in it (the order of attendance_period_on_submit, contract 0025 lock order).
LEAVE_READS = '''- if: "app_installed('attendance')"
  then:
    - find_all: attendance_summary
      where: "!cancelled && period_from <= run.period_to && period_to >= run.period_from"
      as: wsums
    - find_all: attendance_day
      where: "!cancelled && work_date >= run.period_from && work_date <= run.period_to"
      as: adays
  else:
    - find_all: payslip
      where: "name == ''"
      as: wsums
    - find_all: payslip
      where: "name == ''"
      as: adays
- if: "app_installed('leave')"
  then:
    - find_all: public_holiday
      where: "holiday_date >= run.period_from && holiday_date <= run.period_to"
      as: lhols
    - find_all: leave_request
      where: "docstatus == 1 && date_from <= run.period_to && date_to >= run.period_from"
      as: leaves
  else:
    - find_all: payslip
      where: "name == ''"
      as: lhols
    - find_all: payslip
      where: "name == ''"
      as: leaves
'''


def indent(text, n):
    return "".join((" " * n + ln if ln else ln) + "\n" for ln in text.splitlines())


def reads():
    """The period's summaries (inside it, and the ones straddling an end) or empty lists without the module."""
    return '''- if: "app_installed('attendance')"
  then:
    - find_all: attendance_summary
      where: "!cancelled && period_from >= run.period_from && period_to <= run.period_to && (run.outlet == '' || outlet == run.outlet)"
      sort: period_from
      as: sums
    - find_all: attendance_summary
      where: >-
        !cancelled && period_from <= run.period_to && period_to >= run.period_from && (run.outlet == '' || outlet == run.outlet)
        && (period_from < run.period_from || period_to > run.period_to)
      as: straddle
  else:
    # no attendance module: empty lists (a find on a model that is not installed fails)
    - find_all: payslip
      where: "name == ''"
      as: sums
    - find_all: payslip
      where: "name == ''"
      as: straddle
''' + LEAVE_READS


def fill(auto):
    """The fill of one internal run `run` (a variable), then the run's note (and auto_filled for the morning flow). The
    morning flow makes new slips only on its first fill of a run (auto_filled), and refreshes drafts on every later
    morning while the run is open: attendance of another outlet submitted after the first fill still reaches the slips
    (audit 101b RF1), while drafts finance deleted are not made again (F3)."""
    first = f"!run.auto_filled && {GATE}"
    new = f"{first} && {NEW}" if auto else NEW
    done = f"\n    auto_filled: \"run.auto_filled || ({GATE})\"" if auto else ""
    note_if = (f"- if: \"({first}) || size(profs.filter(p, {REFRESH})) > 0\"\n  then:\n" if auto else "")
    upd = f'''- update: run
  set:
    fill_from_attendance: 'false'{done}
    fill_note: >-
      string(size(profs.filter(p, {new}))) + ' slip baru, '
      + string(size(profs.filter(p, {REFRESH}))) + ' slip diperbarui, '
      + string(size(profs.filter(p, {SKIPPED}))) + ' karyawan sudah punya slip di periode lain bulan pajak ini, '
      + string(size(sums)) + ' rekap absen dibaca, ' + string(size(straddle)) + ' rekap melewati awal atau akhir periode tidak dibaca, '
      + ('as_of' in event ? event.as_of : today())
'''
    tail = (note_if + indent(upd, 4)) if auto else upd
    return f'''- find_all: payroll_profile
  where: active
  sort: name
  as: profs
- find_all: worker
  where: active
  as: workers
# every live slip of the tax month: one slip per worker per tax month (the slip's key), so a worker who has one, in
# this run or another, gets no new one
- find_all: payslip
  where: "tax_year == run.tax_year && tax_month == run.tax_month && docstatus != 2"
  as: taken
# the drafts this fill made earlier in this run (from_fill): refreshed when their summary is gone or was never there
- find_all: payslip
  where: "payroll_run == run.name && docstatus == 0 && from_fill"
  as: own
- for_each: profs
  as: p
  do:
    - if: "{new}"
      then:
        - find_all: cash_advance
          where: worker == p.worker && docstatus == 1
          sort: advance_date
          as: kas
        # Year to date as payslip_from_recap and payslip_ytd_on_create read it (a flow's writes start no flows): a
        # permanent employment that ended earlier this year and was followed by casual months starts a new period.
        - find_all: payslip
          where: worker == p.worker && tax_year == run.tax_year && tax_month < run.tax_month && docstatus == 1 && employment == 'casual' && pay_basis == 'daily'
          sort: -tax_month
          limit: 1
          as: lastcas
        - find_all: payslip
          where: >-
            worker == p.worker && tax_year == run.tax_year && tax_month < run.tax_month && docstatus == 1 && last_month && !(employment == 'casual' && pay_basis == 'daily')
            && tax_month < (size(lastcas) > 0 ? lastcas[0].tax_month : 0)
          sort: -tax_month
          limit: 1
          as: ended
        - find_all: payslip
          where: >-
            worker == p.worker && tax_year == run.tax_year && tax_month < run.tax_month && docstatus == 1 && !(employment == 'casual' && pay_basis == 'daily')
            && tax_month > (size(ended) > 0 ? ended[0].tax_month : 0)
          as: prev
        # Earlier income of the year kept outside these slips (payroll_opening, audit 2026-12-08 F1), not after an ended period of work.
        - find_all: payroll_opening
          where: worker == p.worker && tax_year == run.tax_year && source == 'this_business' && month_to < run.tax_month && docstatus == 1 && size(ended) == 0
          as: opn
        - find_all: payroll_opening
          where: worker == p.worker && tax_year == run.tax_year && source == 'previous_employer' && month_to < run.tax_month && docstatus == 1 && size(ended) == 0
          as: pre
        - find_all: payslip
          where: worker == p.worker && cash_advance != '' && docstatus == 1
          as: repaid
        - find_all: cash_advance_balance
          where: worker == p.worker && !cancelled && installment > 0 && repaid_total < amount
          sort: advance_date
          as: bal
        - find_all: employee_loan_balance
          where: worker == p.worker && !cancelled && repaid_total < amount
          sort: loan_date
          as: loans
        # Expense claims of the employee to be paid with salary and not paid yet (module reimbursement, rangka-apps#117).
        - if: "app_installed('reimbursement') && {EMP} != ''"
          then:
            - find_all: claim_settlement
              where: "employee == {EMP} && pay_with == 'payroll' && !paid && !cancelled"
              as: claims
          else:
            - find_all: payslip
              where: "name == ''"
              as: claims
        # Commission (module commission, rangka-apps#110): the employee's submitted statements of the slip's tax month,
        # a taxed income outside the BPJS wage. Net of corrections, never below 0 (a negative total pays 0 and is not carried to a later slip).
        - if: "app_installed('commission') && {EMP} != ''"
          then:
            - find_all: commission_statement
              where: "employee == {EMP} && locked && !cancelled && tax_year == run.tax_year && tax_month == run.tax_month"
              as: comm
          else:
            - find_all: payslip
              where: "name == ''"
              as: comm
        # Days present, minutes late and overtime hours are the sums of the worker's summaries in the period; leave days
        # come from leave_days() (absence without leave is not unpaid leave: only approved unpaid leave counts) and the days with
        # overtime stay 0: a summary has no count of them, so without a weighted overtime rate every hour is paid 2x
        # (PP 35/2021, never less than due) until finance enters them on the draft.
        - create: payslip
          set:
            payroll_run: run.name
            profile: p.name
            from_fill: 'true'
{indent(ATTENDANCE, 12)}            ytd_gross: "prev.map(x, x.gross_taxable).sum()"
            ytd_pph21: "prev.map(x, x.pph21).sum()"
            ytd_pension: "prev.map(x, x.jht_employee + x.jp_employee).sum()"
            ytd_months: "size(prev)"
            opening_gross: "opn.map(o, o.gross).sum()"
            opening_pph21: "opn.map(o, o.pph21).sum()"
            opening_pension: "opn.map(o, o.pension).sum()"
            opening_months: "opn.map(o, o.months).sum()"
            prior_net: "pre.map(o, o.net_income).sum()"
            prior_pph21: "pre.map(o, o.pph21).sum()"
            open_advance: "kas.exists(k, repaid.map(x, x.cash_advance == k.name ? x.other_deduction : 0).sum() < k.amount) ? kas.filter(k, repaid.map(x, x.cash_advance == k.name ? x.other_deduction : 0).sum() < k.amount)[0].name : ''"
{indent(KASBON, 12)}    - if: "{REFRESH}"
      then:
        - find: payslip
          where: payroll_run == run.name && worker == p.worker && docstatus == 0 && from_fill
          as: d
        - update: d
          set:
{indent(ATTENDANCE, 12)}{tail}'''


HDR = "# yaml-language-server: $schema=https://rangka-os.github.io/rangka-os/schema/0.5/flow.json\n"
MANUAL_DOC = '''# Finance saves an internal payroll run with "Isi slip dari absen" ticked: draft payslips from the staff attendance
# summaries of the period, as described in scripts/gen_payroll_fill_flows.py, which writes this file (edit the script,
# not this file). The tick is cleared and fill_note says what was done. Runs as the person saving (finance_manager or
# the owner) and only makes or refreshes drafts: finance checks and submits them. The same fill runs once by itself the
# morning after the period's attendance is complete (payslip_from_attendance).
'''
DESC = "description: {id: 'Saat periode gaji karyawan sendiri disimpan dengan centang \"Isi slip dari absen\", slip gaji draft dibuat dari rekap absen karyawan periode itu, juga untuk karyawan bulanan yang tidak absen. Slip yang diketik sendiri tidak diubah.'}\n"
STEPS = '''steps:
  - find: payroll_run
    where: name == event.name
    as: run
''' + indent(reads() + fill(False), 2)

manual = HDR + MANUAL_DOC + '''name: payroll_run_fill
label: {id: Isi slip gaji dari absen, en: Fill payslips from attendance}
''' + DESC + '''on: payroll_run.updated
if: "event.fill_from_attendance && event.run_kind == 'internal' && !event.closed"
''' + STEPS

on_create = HDR + MANUAL_DOC + '''# This one is the same fill for a run saved with the tick when it is created (a flow has one trigger).
name: payroll_run_fill_on_create
label: {id: Isi slip gaji dari absen saat periode dibuat, en: Fill payslips from attendance on create}
''' + DESC + '''on: payroll_run.created
if: "event.fill_from_attendance && event.run_kind == 'internal' && !event.closed"
''' + STEPS

auto = HDR + '''# Every morning at 07:00 (before payroll_reminder at 07:15, which then sees the slips), and by the owner or finance from
# the flow list, for each open internal payroll run whose period is over (newest first, at most 100), the fill described
# in scripts/gen_payroll_fill_flows.py (which writes this file):
# - new slips once, on the first morning the run's attendance is complete: no draft staff attendance period overlaps it
#   (its outlet's or the whole business's) and, with the attendance module, the submitted summaries reach the period's
#   first and last day. auto_filled is then set, so drafts deleted or slips cancelled afterwards are not made again;
# - on every morning, drafts the fill made whose summaries changed since (another outlet submitted late, a period
#   cancelled) are refreshed; the note is written only when something was done.
# Runs as the system; it makes or refreshes drafts only and never submits, closes or pays. The day is today, or
# event.as_of (YYYY-MM-DD) when run by hand.
name: payslip_from_attendance
label: {id: Slip gaji dari rekap absen karyawan, en: Payslips from staff attendance}
description: {id: 'Tiap pagi, periode gaji karyawan sendiri yang sudah lewat dan rekap absennya sudah lengkap diisi slip gaji draft dari rekap absen, sekali per periode. Slip tidak pernah diajukan atau dibayar otomatis.'}
schedule: '0 7 * * *'
steps:
  - find_all: payroll_run
    where: "run_kind == 'internal' && !closed && period_to < ('as_of' in event ? event.as_of : today())"
    sort: -period_to
    limit: 100
    as: runs
  - for_each: runs
    as: run
    do:
''' + indent('''- if: "app_installed('attendance')"
  then:
    - find_all: attendance_period
      where: "docstatus == 0 && period_from <= run.period_to && period_to >= run.period_from && (run.outlet == '' || only_outlet == '' || only_outlet == run.outlet)"
      as: open_periods
  else:
    - find_all: payslip
      where: "name == ''"
      as: open_periods
''' + reads() + fill(True), 6)

# The submit guard compares the slip's snapshot with the same counts, so a period, a leave or a log changed since the
# fill (a log approved late at another outlet included) refuses the submit until the draft is refreshed.
GEMP = "(w != null ? w.employee : '')"
guard = HDR + '''name: payslip_attendance_guard
label: {id: Slip dari absen hanya diajukan bila rekap absennya masih sama}
# Written by scripts/gen_payroll_fill_flows.py (edit the script, not this file). A slip made by an attendance fill
# (from_fill) stores what the fill counted (att_days, att_late, att_ot from the summaries; att_unpaid, att_leave from the
# approved leave less the days present in attendance_day and the summaries, audit 114 F2, r2, r4). At submit the
# worker's current non-cancelled summaries inside the run's period (of the run's outlet when it names one), leave and
# days present must still give that snapshot: a period cancelled or submitted again with other days, a leave cancelled
# or approved, a log approved late on a leave day at any outlet since the fill (its period submitted or not) is
# refused, and ticking "Isi slip dari absen" again refreshes the draft. The fields finance may edit (days, late
# minutes, overtime hours) are not compared, so a correction typed on the draft stays. Audit 101b RF2. Runs as the
# submitter (finance reads the summaries and attendance_day, never the logs).
on: payslip.submitted
if: "event.from_fill && app_installed('attendance')"
steps:
  - find: payroll_run
    where: name == event.payroll_run
    as: run
  - find: worker
    where: name == event.worker
    as: w
  - find_all: attendance_summary
    where: >-
      !cancelled && employee == (w != null ? w.employee : '') && w != null && w.employee != ''
      && period_from >= run.period_from && period_to <= run.period_to && (run.outlet == '' || outlet == run.outlet)
    as: sums
''' + indent(LEAVE_READS, 2) + f'''  - if: >-
      sums.map(s, s.days_present).sum() != event.att_days || sums.map(s, s.late_min_total).sum() != event.att_late
      || sums.map(s, s.overtime_hours).sum() != event.att_ot
      || {leave_days(GEMP, True)} != event.att_unpaid
      || {leave_days(GEMP, False)} != event.att_leave
    create: payroll_guard
    set:
      reason: "'attendance_changed'"
      document: event.name
'''

for name, text in (("payroll_run_fill", manual), ("payroll_run_fill_on_create", on_create), ("payslip_from_attendance", auto),
                   ("payslip_attendance_guard", guard)):
    with open(os.path.join(out, name + ".rk"), "w") as f:
        f.write(text)
