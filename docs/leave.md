# Leave and permits (module `leave`, rangka-apps#114)

Staff ask for annual leave, sick days or an unpaid permit from the phone; the outlet supervisor (or head office) approves;
the annual balance moves by itself; unpaid leave reaches the payslip. Apps: `karyawan_gaji` 1.3 installs it (menu
"Cuti dan izin", screen `ajukan_cuti`, widgets on the `Saya` page).

## Models

| Model | What it is |
| --- | --- |
| `leave_type` | Annual leave (12 days, the only one with a balance), sick with a doctor's note, unpaid permit, maternity (90 calendar days), cuti bersama. Five rows are made when a site has none (flow `leave_grant_daily`; `demo-karyawan` seeds the same). Fields: `kind` paid or unpaid, `tracked`, `annual_days`, `calendar_days` (weekends count), `max_days`, `needs_note`, `joint_deducts` (the per-site cuti bersama setting). |
| `leave_profile` | Join date and outlet per employee (the join date is not on the employee record). Head office fills it once; `opening_used` carries days already taken when a business moves from paper. |
| `leave_balance` | One per employee, tracked type and year: `granted`, `used`, `joint_used`, `remaining`. Written only by flows. |
| `public_holiday` | National holidays and cuti bersama (`joint`). One row per date. |
| `leave_request` | The request. Draft = requested (made by the employee, who never submits it); submit = approved; cancel = cancelled; `rejected` + `decision_note` = refused. `days`, `holiday_days`, `balance_left`. The list shows the kernel's derived status (Draf, Disetujui, Dibatalkan) plus the `rejected` chip; there is no stored status field, which would go stale at submit. |
| `leave_guard` | Never stored; the flows' refusals (`over_balance`, `no_balance`, `days_stale`, `overlap`, `period_closed`, `joint_locked`, `holiday_in_leave`, `no_profile`). |

## Rules

- **Days.** The working days of the type's week between the two dates (`leave_type.week_days`: 6 = Monday to Saturday,
  the default and the week of payroll's salary / 25 divisor; 5 = Monday to Friday, salary / 21), minus public holidays on
  a working day; a type with `calendar_days` counts every day. The week is kept on the request (`week_days`), so the
  attendance summary counts it the same way. The working-day count is a closed form (whole weeks times `week_days` plus
  the working days of the rest, from Monday 3 Jan 2000), the holidays are counted by flow `leave_request_prepare_*` when
  the draft is saved and checked again at approval (a holiday added since makes the request `days_stale`: save it again).
  One week for leave and pay: an internal payroll run whose `workdays_per_week` differs from an active leave type that
  counts working days is refused (`leave_week`, flows `payroll_run_leave_week_*`); set both to the same week. Half days
  are out of scope.
- **Outlet.** A request belongs to one of the employee's own outlets (rule `own_outlet`). A request head office files for
  someone else takes the employee's outlet from their `leave_profile`, whatever outlet was typed (the filer's own outlet
  is never the default); without a profile it is refused (`no_profile`). The outlet decides who approves it and which
  outlet's attendance period lists it. Payroll matches leave to the employee, not the outlet (see the bridge below).
- **Approver.** The outlet supervisor of the request's outlet (row scope `outlet`), else head office. A supervisor never
  approves their own request. The submit is the approval (contract 0007). Cancelling approved leave is by the approver or
  head office, never the employee.
- **Annual grant** (flow `leave_grant_daily`, every morning 06:00 or by hand with `event.as_of`): 12 days for the year,
  once, on the later of 1 January and the first work anniversary (UU Ketenagakerjaan: the right starts after 12 months of
  continuous work). Monthly accrual is out of scope. An employee with less than 12 months has no balance: annual leave is
  refused with "Belum ada jatah cuti".
- **Cuti bersama** takes one day off the annual balance of every monthly-paid employee (`joint_used`), once, when the
  day is added (flow `public_holiday_joint_apply`); a balance granted later counts the joint days it covers. A daily
  worker is not paid the joint day, so it costs no balance either, decided by how the employee was paid ON THAT DAY
  (model `pay_basis_period` of module payroll, a history written when finance makes a payroll profile or changes its
  `pay_basis`, keyed by worker and read through the worker's current employee link, so linking the worker to the
  employee account later keeps it; an employee with no history falls back to the current active profile; audit 114 r4
  finding 1, r5 finding 1). A pay basis change takes effect on the day it is saved: a switch saved on 20 May "from
  1 May" judges a joint day between those dates by the old basis. Untick `joint_deducts` on the annual type to leave
  balances alone. The joint mark cannot be ticked or unticked after the day is added (flow
  `public_holiday_joint_lock`, `joint_locked`): the balances already counted it. A joint day added by mistake is not undone
  by a flow: no screen edits the balance numbers, so it is fixed by the platform owner (open item).
- **Holiday inside approved leave.** A public holiday added on a working day inside approved leave of a type with a
  balance is refused (`holiday_in_leave`, flow `public_holiday_in_leave_guard`): the approval already spent that day.
  Cancel the leave (its days come back), add the holiday, then request the leave again.
- **Balance recomputed, never moved by a difference.** `used` = `opening_days` + the days of every approved request of
  the employee, type and year, less the days of each that the employee has a submitted log on (a leave day worked is
  not spent); `joint_used` = the year's cuti bersama inside the balance's validity on which the employee was paid
  monthly. Every flow that
  writes a balance recomputes both from the records: the approval and the cancel of a request, a cancelled log
  (`staff_attendance_leave_cancelled`), a new cuti bersama (`public_holiday_joint_apply`) and every morning
  (`leave_grant_daily`, which in January also recomputes last year's balances, so a December leave day worked and
  approved late still comes back; audit 114 r4 L1). Running any of them again, or by hand, writes the same numbers
  (audit 114 r3). Balances are made only by `leave_grant_daily`; one created through the API or a form is refused
  (`leave_balance_guard_created`, r4 L4). A log submitted
  on a leave day gives the day back at the next of these (the log's submit runs as the employee, who never writes a
  balance).
- **Opening days.** `leave_profile.opening_used` days taken on paper belong to `opening_year`; only that year's balance
  starts with them used.
- **Balance under lock.** The approval and the cancel read `leave_balance` before writing (contract 0025 flow read lock), so
  two approvals sent together run one after the other and the second sees the first one's request (day_one scenario
  `leave_concurrent_requests_cannot_overdraw`). The save of a draft also refuses days over the balance, for an early answer.
- **Doctor's note.** `attach` is a regular attachment field on the request form (no kernel `capture`); a type with
  `needs_note` refuses the approval without it.
- **Leave is decided before the attendance period.** Approving or cancelling leave whose days a submitted attendance
  period covers (of the request's outlet or the whole business), or whose employee already has a live summary over those
  days from any outlet's period, is refused (`period_closed`): the summaries are the record finance checks the slips
  against. Cancel the period first. Whether a cancel returns days follows the request's own
  `tracked`, not the type's current setting.

## Bridge to attendance and payroll

- `attendance_summary` gets `leave_days` (paid) and `unpaid_leave_days` (shown to people; payroll counts its own, below),
  written by flow `attendance_period_on_submit`:
  each approved request is cut to the period, working days of its week (or all days) less public holidays, less the days
  the employee has a submitted log at any outlet: a day worked is a day present, never also leave, and unpaid leave never
  cuts a day worked. A person with leave and no clock-in still gets a summary in an outlet period. A day on leave is not reported missing by `attendance_missing_digest`.
- The slip flows (`payroll_run_fill`, `payroll_run_fill_on_create`, `payslip_from_attendance`, written by
  `scripts/gen_payroll_fill_flows.py`) count the leave days themselves, per employee from the approved requests: inside
  the run's period, working days of the RUN's week (`workdays_per_week`), less public holidays, less the days worked
  at any outlet (the live `attendance_day` rows of the employee, written when a log is submitted or its approval goes
  through, plus the `worked_dates` of live attendance summaries for older logs; payroll never reads the logs, so
  finance sees no position or selfie). Logs submitted before `attendance_day` existed have no row, so until their
  period is submitted a leave day worked on such a day is still cut. Head office backfills them by running flow
  `staff_attendance_day_submitted` by hand with `{"name": "<log>"}` for each submitted log (Flows list, or
  `POST /api/v1/flows/staff_attendance_day_submitted/run`); a log that already has its row is left alone, an empty
  body is refused (422). The unpaid ones become `payslip.unpaid_days`. Because leave is matched by employee and
  the worker has one slip per tax month, an outlet run cuts or pays a leave day once, in the run that makes the slip.
  Calendar-day leave (maternity) is paid on working days for a daily worker (UU 13/2003 Pasal 82 and 84 as amended:
  wages during maternity leave are the wages the worker would have earned), and a monthly salary is paid in full. A daily worker is also paid for the
  days of paid leave at the day rate (`payslip.leave_days`, apart from `days` present), but the per-attendance allowance
  (`daily_allowance`) is paid on days present only; a monthly salary is paid in full. The slip keeps the counted leave
  days in its snapshot (`att_unpaid`, `att_leave`): a leave change or a log approved after the fill (at any outlet,
  whether or not that outlet's period is submitted yet, audit 114 r4 finding 2) refuses a stale submit (`attendance_changed`, flow `payslip_attendance_guard`, generated by the same script) until the
  draft is filled again.
- **`unpaid_deduction`** = monthly salary / 25 x unpaid days (21 in a five-day week), never more than the salary, for a
  monthly salary (up to 31 unpaid days are accepted: a month has up to 27 working days); only when the unpaid days exceed
  the divisor (25 or 21) the cut stops where the days present stay paid (salary - salary / 25 x days present), taken off
  `base_pay`; daily wage x unpaid days for a daily worker. A daily worker is paid for days present only, so their unpaid days
  are already outside `days`: the amount is printed as "sudah tidak dibayar" and never taken off `base_pay` a second time. The
  basis is stated on the slip (`unpaid_basis`, printed). Amounts come from records only: the leave requests and the profile.

## Out of scope

Monthly accrual, half days, carry-over of unused days, a calendar import of the government's SKB list, leave across a
year boundary for annual leave (split it), and notifications to the approver.
