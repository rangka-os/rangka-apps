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
| `leave_guard` | Never stored; the flows' refusals (`over_balance`, `no_balance`, `days_stale`, `overlap`, `period_closed`, `joint_locked`, `holiday_in_leave`). |

## Rules

- **Days.** The working days of the type's week between the two dates (`leave_type.week_days`: 6 = Monday to Saturday,
  the default and the week of payroll's salary / 25 divisor; 5 = Monday to Friday, salary / 21), minus public holidays on
  a working day; a type with `calendar_days` counts every day. The week is kept on the request (`week_days`), so the
  attendance summary counts it the same way. The working-day count is a closed form (whole weeks times `week_days` plus
  the working days of the rest, from Monday 3 Jan 2000), the holidays are counted by flow `leave_request_prepare_*` when
  the draft is saved and checked again at approval (a holiday added since makes the request `days_stale`: save it again).
  Keep the leave types' week equal to the payroll run's `workdays_per_week`. Half days are out of scope.
- **Outlet.** A request belongs to one of the employee's own outlets (rule `own_outlet`; head office may file for anyone).
  The outlet decides who approves it and which outlet's attendance period counts it, so each leave day is counted once
  even for an employee of two outlets.
- **Approver.** The outlet supervisor of the request's outlet (row scope `outlet`), else head office. A supervisor never
  approves their own request. The submit is the approval (contract 0007). Cancelling approved leave is by the approver or
  head office, never the employee.
- **Annual grant** (flow `leave_grant_daily`, every morning 06:00 or by hand with `event.as_of`): 12 days for the year,
  once, on the later of 1 January and the first work anniversary (UU Ketenagakerjaan: the right starts after 12 months of
  continuous work). Monthly accrual is out of scope. An employee with less than 12 months has no balance: annual leave is
  refused with "Belum ada jatah cuti".
- **Cuti bersama** takes one day off every annual balance of the year (`joint_used`), once, when the day is added (flow
  `public_holiday_joint_apply`); a balance granted later counts the joint days it covers. Untick `joint_deducts` on the
  annual type to leave balances alone. The joint mark cannot be ticked or unticked after the day is added (flow
  `public_holiday_joint_lock`, `joint_locked`): the balances already counted it. A joint day added by mistake is not undone
  by a flow: no screen edits the balance numbers, so it is fixed by the platform owner (open item).
- **Holiday inside approved leave.** A public holiday added on a working day inside approved leave of a type with a
  balance is refused (`holiday_in_leave`, flow `public_holiday_in_leave_guard`): the approval already spent that day.
  Cancel the leave (its days come back), add the holiday, then request the leave again.
- **Opening days.** `leave_profile.opening_used` days taken on paper belong to `opening_year`; only that year's balance
  starts with them used.
- **Balance under lock.** The approval and the cancel read `leave_balance` before writing (contract 0025 flow read lock), so
  two approvals sent together run one after the other and the second sees the first one's days (day_one scenario
  `leave_concurrent_requests_cannot_overdraw`). The save of a draft also refuses days over the balance, for an early answer.
- **Doctor's note.** `attach` is a regular attachment field on the request form (no kernel `capture`); a type with
  `needs_note` refuses the approval without it.
- **Leave is decided before the attendance period.** Approving or cancelling leave whose days a submitted attendance
  period covers (of the request's outlet or the whole business), or whose employee already has a live summary over those
  days from any outlet's period, is refused (`period_closed`): payroll reads unpaid days from the summaries, so a later
  change would never reach the slip. Cancel the period first. Whether a cancel returns days follows the request's own
  `tracked`, not the type's current setting.

## Bridge to attendance and payroll

- `attendance_summary` gets `leave_days` (paid) and `unpaid_leave_days`, written by flow `attendance_period_on_submit`:
  each approved request is cut to the period, working days of its week (or all days) less public holidays, less the days
  the employee has a submitted log at any outlet: a day worked is a day present, never also leave, and unpaid leave never
  cuts a day worked. A person with leave and no clock-in still gets a summary in an outlet period. A day on leave is not reported missing by `attendance_missing_digest`.
- The slip flows (`payroll_run_fill`, `payroll_run_fill_on_create`, `payslip_from_attendance`, written by
  `scripts/gen_payroll_fill_flows.py`) copy `unpaid_leave_days` into `payslip.unpaid_days`. A daily worker is also paid for the
  days of paid leave at the day rate (`payslip.leave_days`, apart from `days` present), but the per-attendance allowance
  (`daily_allowance`) is paid on days present only; a monthly salary is paid in full. The slip keeps the summaries' leave
  days in its snapshot (`att_unpaid`, `att_leave`): a leave change after the fill refreshes the draft and refuses a stale
  submit (`attendance_changed`).
- **`unpaid_deduction`** = monthly salary / 25 x unpaid days (21 in a five-day week), never more than the salary, for a
  monthly salary (up to 31 unpaid days are accepted: a month has up to 27 working days), taken off
  `base_pay`; daily wage x unpaid days for a daily worker. A daily worker is paid for days present only, so their unpaid days
  are already outside `days`: the amount is printed as "sudah tidak dibayar" and never taken off `base_pay` a second time. The
  basis is stated on the slip (`unpaid_basis`, printed). Amounts come from records only: the leave requests and the profile.
- This replaces the lines of `docs/payroll.md` that say unpaid days are not filled.

## Out of scope

Monthly accrual, half days, carry-over of unused days, a calendar import of the government's SKB list, leave across a
year boundary for annual leave (split it), and notifications to the approver.
