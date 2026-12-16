# Employee lifecycle: recruitment, onboarding, appraisal and employee loans (rangka-apps#173)

Payroll, attendance and leave (docs/payroll.md, docs/attendance.md, docs/leave.md) cover an employee's month. This adds
the rest of the employee's life at the business: hiring through a public application form, the first days'
checklist, appraisals against goals, and loans repaid from the payslip.

| Piece | Where | Installed by |
| --- | --- | --- |
| Employee loans | module `payroll` 2.11 (`employee_loan`, `employee_loan_balance`, `payslip.loan_deduction`), journals in `accounting` 1.27 | `karyawan_gaji` 1.7 and `jasa_proyek` 1.4 (menu Gaji) |
| Job openings, applicants, form `lamaran` | module `recruitment` 1.0 | app `sdm_karyawan` 1.0 |
| Onboarding checklists | module `onboarding` 1.0 | app `sdm_karyawan` 1.0 |
| Appraisal cycles and goals | module `appraisal` 1.0 | app `sdm_karyawan` 1.0 |

`sdm_karyawan` is a piece next to `karyawan_gaji` (as `absen_karyawan` is): `demo-karyawan` installs it. Who may do what
is in docs/permissions.md, "Employee lifecycle".

## Employee loans

- **Loan.** Finance drafts `employee_loan`: worker, date, amount (whole rupiah), months (1 to 60), paid from cash or
  bank, purpose. `installment` = amount / months rounded down; `last_installment` = amount - installment x (months - 1).
  Rp 3.000.000 over 3 months is 1.000.000 three times; Rp 1.000.000 over 3 months is 333.333, 333.333 and 333.334.
  Submitting it is paying it out: Dr 1-1350 Piutang pinjaman karyawan / Cr Kas or Bank (`gl_employee_loan_post`,
  reversed on cancel). Interest-free, so the worker repays exactly the amount and it stays a receivable.
- **Balance.** `employee_loan_balance` is made at submit and never typed: `repaid_total` and `paid_count` are recomputed
  from the submitted slips that link the loan on every slip submit and cancel; `remaining` = amount - repaid_total;
  `next_installment` = the installment, or all that is left once months - 1 installments are repaid or less than one
  installment is left; `state` open, closed (Lunas, remaining 0) or cancelled.
- **Payslip.** Every slip-making flow (by hand: `payslip_ytd_on_create`, only when finance typed neither field; a client
  recap: `payslip_from_recap`; the attendance fills: `scripts/gen_payroll_fill_flows.py`) puts `employee_loan` = the
  worker's open loan and `loan_deduction` = its `next_installment`. `total_deduction` and `net_pay` include it; it is
  not income, so `cash_gross`, BPJS and PPh 21 do not change. The printed slip shows "Cicilan pinjaman <loan>". The run
  and its close total it (`total_loan_deduction`) and the close credits 1-1350 with it (`gl_payroll_close_post` line
  8), so the receivable reaches 0 with the last slip.
- **Cancel.** A cancelled slip gives its installment back: the balance is recomputed from the slips left, opens again,
  and the next slip of that month takes the installment.
- **Guards.** One open loan per worker (`loan_open`); the live slips never deduct more than the loan (`loan_exceeded`,
  checked at the slip's submit under the flow read locks, so two slips at once cannot pass it); a loan repaid by a
  submitted slip cannot be cancelled (`loan_repaid`); an installment names a submitted loan of the slip's own worker
  (`loan_deduction_valid`, `loan_of_worker`).
- **Non-breaking.** A slip without a loan has `loan_deduction` 0 and every amount computes as before payroll 2.11; a
  payroll close of before 2.11 books no 1-1350 line.

## Recruitment

- **Opening.** Head office writes a `job_opening`: position, location, employment (permanent, contract, daily,
  internship), openings, description, requirements, closing day, `active` (taking applications).
- **Public form `lamaran`.** In Halaman publik head office switches the form on per opening: one address per opening,
  `/p/<org>/lamaran/@<opening-slug>` (rangka-os contract 0109, intake anchored on `job_opening`). The visitor gives name
  and WhatsApp (required), email, city, education, experience, expected pay and a note, attaches the CV (required: 1 to
  3 files, PDF or photo, 5 MB each, contract 0129 §2) and ticks the consent. The kernel writes one `job_applicant` with
  the opening, the visitor fields and those fields only: a pushed stage, worker, source or rating is ignored. Head
  office gets the kernel notice "Formulir masuk: Lamar kerja" (`notify`), which carries no name or phone. Flow
  `job_applicant_from_web` marks the source "Formulir lamaran online".
- **Abuse limits** (the kernel's, contracts 0109 §5 and 0129 §2): per address 5 sends then one every 30 s, 10 uploads
  then one every 6 s; 100 applications per opening per day (`daily_max`); a hidden honeypot field (a bot's send answers
  201 and writes nothing); a signed form token refused sooner than 2 s or later than 10 min; 8 KB per send, 1.000
  characters per text field; file types sniffed from the bytes. No third-party captcha.
- **Closing.** An opening with `active` unticked answers 404 on its form. Flow `job_opening_close_daily` (01:00, or run
  by hand with `as_of`) unticks the openings whose closing day has passed.
- **Stages.** Baru, Diseleksi, Wawancara (needs its time), Ditawari kerja, Diterima, Tidak dilanjutkan, Mengundurkan diri;
  `interviewer`, `rating` (1 to 5), `review_notes`. The interviewer (an outlet supervisor) reads and writes only the
  applications naming them.
- **Hiring.** Head office sets the stage Diterima: flow `job_applicant_hired` makes the `worker` (name, phone, the
  opening's position, active) and links it on the applicant, and with module onboarding one `employee_onboarding` from
  the default template. A hired applicant stays hired (rule `hired_stays`). Pay data (`payroll_profile`), the employee
  account and the leave profile are added by finance and head office as for any new worker.

### Personal data (UU PDP)

Applicant data is personal data of people who are not members. The fields about the person (`applicant_name`,
`phone`, `email`, `city`, `education`, `experience`, `message`, `review_notes`) are `personal: true` (rangka-os
contract 0128): the form marks them "Data pribadi", and an applicant's request to see, correct or erase their data is
handled by the owner in Permintaan data pribadi (an erasure clears those fields and the CV attachments; the expected
pay, stage and dates stay as the business's own records). The form asks for consent to keeping and using the
application for recruitment only, and says the data can be seen, corrected or erased; the kernel keeps the hash of
the wording in the audit entry of each send (contract 0129 §3). Nobody but head office, the owner and the named
interviewer reads an application.

## Onboarding

- **Templates.** `onboarding_template`: a name, `is_default` (the one a hire from recruitment gets), `active`, and its
  tasks (task, who does it: head office, outlet supervisor, finance or the new employee, by which day counted from the
  start, notes). A template needs at least one task.
- **Checklist.** `employee_onboarding`: worker, start date, template, tasks. Saved with a template and no tasks it
  takes the template's tasks (flows `employee_onboarding_fill_created`, `_updated`; copied, so a later template change
  leaves it alone). Head office or the outlet supervisor ticks tasks (a ticked task needs its date); `progress`,
  `done_count` and `overdue_count` (not done and past its day) are computed. The submit is "done": only when every task
  is ticked (rule `all_done`), by head office. The new employee reads their own checklist from the phone.

## Appraisal

- **Cycle.** `appraisal_cycle`: name, period, status (Disiapkan, Berjalan, Selesai), default reviewer, and shared goals
  with weights adding up to 100%. Setting it Berjalan (or creating it so) drafts one `appraisal` per active worker that
  has none in it, with the goals and the reviewer copied (flows `appraisal_cycle_open`, `_on_create`); saving it again
  while it runs adds workers who joined since. Selesai takes no more submits.
- **Appraisal.** `appraisal`: cycle, worker, reviewer, goals (goal, target, weight, result, score 1 to 5), strengths,
  improvements. `final_score` = sum(weight x score) / sum(weight), two decimals; `rating` Istimewa (4,5 and up), Baik
  (3,5), Cukup (2,5), Perlu perbaikan (below), shown once every goal is scored. The submit is the final appraisal:
  weights total 100%, every goal scored 1 to 5, the cycle running. One live appraisal per worker and cycle (flow
  `appraisal_once`). The outlet supervisor reads, writes and submits only the appraisals naming them; the employee
  reads their own once submitted. Nothing here changes pay.

## Decisions

1. **Loans apart from the kasbon.** The kasbon (`cash_advance`) stays the small advance with an installment the worker
   picks; a loan is a term in months with the remainder in the last month, its own receivable account (1-1350) and its
   own payslip field, so both can run at once and payroll without loans computes exactly as before.
2. **Installment rounded down, the last month takes the remainder**, as depreciation does (fixed_assets), so every
   month but the last is the same round figure and the months add up to the amount exactly.
3. **One open loan per worker**, as for the kasbon: a slip links one loan, which keeps the guard and the balance simple.
4. **Interest-free only.** A loan with interest is a credit product with its own tax and licensing questions; out of
   scope, as decided for the kasbon (rangka-apps#117).
5. **Loans are finance's.** Staff do not request a loan from the phone (a kasbon covers the quick request); a site that
   wants an approval above an amount adds an `approvals:` policy in `custom/employee_loan.rk`.
6. **Accounting 1.27.** The account is new, so the accounting module moves; numbered 1.27 after the 1.24 to 1.26 of
   branches being integrated.
7. **Three modules and one app.** Recruitment, onboarding and appraisal are separate modules (a business may want one
   without the others), installed together by the piece `sdm_karyawan` next to `karyawan_gaji`.
8. **No new role.** Head office runs recruitment, onboarding and appraisals; outlet supervisors take part through row
   permissions (interviewer, reviewer). All roles live in module users, which this change does not touch.
9. **The form is the kernel's intake page**, anchored on the opening (one address per opening), with the kernel's rate
   limits, honeypot and form token, the CV as attachments and the consent slot (contracts 0109 and 0129). No
   third-party captcha, nothing new in the kernel.
10. **An opening closes by its `active` box**, which the kernel's anchor rule already turns into a 404, and a morning
    flow unticks it after the closing day.
11. **Hiring makes the worker only.** Pay data, the employee account and the leave profile need decisions (salary,
    PTKP, BPJS, outlet) that the applicant does not give; they are added by finance and head office.
12. **No retention purge of applicants.** A flow does not delete records; erasure is the owner's, per applicant, in
    Permintaan data pribadi (contract 0128), which the consent text names.
13. **Onboarding done = submit**, refused while a task is open; a task's due date is a day count from the start (the
    rule language has no date addition), and lateness is computed on read.
14. **Appraisal goals are copied from the cycle into each appraisal**, so a reviewer can adjust one person's goals
    without changing the others; the score scale is 1 to 5 with the weighted mean as the final score.

## Tests

- `tests/day_one_hr.py` on demo-karyawan (`python3 tests/day_one.py --site demo-karyawan --only scenario_hr_`):
  - `scenario_hr_employee_loan`: Rp 3.000.000 over 3 months (and Rp 1.000.000 over 3, the last taking 333.334): each
    month's slip fills the installment, net pay 1.000.000 lower with gross, BPJS and PPh 21 unchanged, balance 0 and
    closed after the third payroll, a slip cancel restores the installment and a new slip closes it again, a fourth
    month deducts nothing, over-deduction and cancel of a repaid loan refused, one open loan per worker, run and
    close totals, journals on 1-1350.
  - `scenario_hr_recruitment`, `scenario_hr_onboarding`, `scenario_hr_appraisal`: the form (personal marks, consent,
    CV, honeypot, rate limit, pushed fields ignored, notice without the phone), interviewer scope, hiring with the
    worker and checklist, the closing flow; template fill, late tasks, done only when all are ticked, own reads;
    weights, one appraisal per worker, the weighted score, reviewer scope, own read after submit, closed cycle.
- `tests/day_one_accounting.py` counts loans in the receivables it checks against the books.
