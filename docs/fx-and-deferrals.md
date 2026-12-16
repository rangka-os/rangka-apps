# Foreign currency revaluation and deferrals (module accounting)

rangka-apps#167 (part of #163). Two month-end jobs of an Indonesian bookkeeper that Rangka did not do: foreign-currency
balances were never revalued, and a contract billed for a year was revenue on the day of the invoice. Module
`accounting` 1.24.0 does both; the line fields are in invoicing 1.17.0 and procurement 1.10.0. The journals come from
`scripts/gen_accounting_flows.py` like every other, the month-end flows from `scripts/gen_accounting_period_flows.py`
(edit the scripts, never the generated flows).

## Accounts

| Account | What |
| --- | --- |
| 1-1600 Biaya dibayar di muka | the part of a bill line paid for months to come; Laporan keuangan `prepaid_expenses` |
| 2-1700 Pendapatan diterima di muka | the part of an invoice line billed for months to come; inside `other_liabilities` |
| 4-9500 Laba (rugi) selisih kurs belum terealisasi | the month-end revaluation, signed like 4-9300 (gain a credit, loss a debit); inside `other_income` |

The unrealised exchange result sits with the other non-operating results under 4-9 rather than on a new 7- class: the
chart, Laporan keuangan and the Accurate and Jurnal export classify by these prefixes (4-9 is `OTHER_INCOME` /
Pendapatan Lainnya), and a 7- account would fall outside all of them.

## Records

| Model | What | Who |
| --- | --- | --- |
| `fx_revaluation` | Revaluasi valas, `RVL-YYYY-MM-##`, one per month (`period` = the 1st), submittable; journal on `posting_date` (the last day), reversed on `reversal_date` (the 1st of the next month) | finance |
| `fx_revaluation_line` | one balance: an open invoice (`receivable`), an open bill (`payable`) or foreign money held (`bank`, in Bank or Kas) | filled by `fx_revaluation_fill` |
| `sales_invoice_item.defer_months`, `defer_start` / `vendor_bill_item.*` | months the line covers (0 = at once, the default) and its first month (empty: the document's) | whoever writes the document |
| `deferral_schedule` | Jadwal, `JDM-YYYY-#####`, one per deferred line: total, months, first month, months done, recognised, state | written by the document's journal flow, moved by the runs |
| `deferral_run` | Pengakuan pendapatan dan biaya di muka, `PDM-YYYY-MM-##`, one per month, submittable | finance and head office |
| `accounting_guard` | never stored: a flow's refusal (`deferral_recognized`, `deferral_run_exists`, `deferral_run_not_latest`, `deferral_run_stale`, `reval_exists`, `reval_stale`) | |

## Revaluasi valas

Foreign-currency documents are booked in rupiah at their own rate (contract 0013; `docs/kernel-hooks.md`: receivables
are tracked in IDR, a payment allocates rupiah). At month end the draft lists, with `exchange_rate > 1` and a currency
other than IDR:

- every submitted invoice dated on or before the last day still open that day: its value at month end is
  `outstanding` plus what payments dated after the month took from it (allocation `amount + withheld`), so a
  revaluation made on the 3rd still sees the balance of the 30th. Its foreign amount is that value at the invoice's
  rate. Every kind books 1-1300 with `amount_due`, so every kind is listed;
- every submitted bill likewise (2-1100). Purchase returns cannot touch a foreign bill (rule of `purchase_return`);
- the foreign money held: per currency and account, what the foreign-currency payments that moved Kas or Bank brought
  in less what they paid out (a deposit payment, a Potong retur and DOKU from Rangka Cloud move no money there), at
  the rate the books carry it (their rupiah over their foreign amount). Money changed into rupiah has no document,
  so finance corrects `amount_fx` to the statement's balance; the line's book value follows at its `book_rate`.

Each line takes the latest Kurs (`exchange_rate`, module currency) of its currency on or before the last day. The
rate's `currency` is the currency record, named by its code from fixtures and `CUR-nnn` when added in the app, so
both are matched. Without module currency, or without a rate, the line shows 0 and finance types it (submit refuses a
line without a month-end rate, `closing_rate_set`).

Per line: `revalued = round(book_value x closing_rate / book_rate)`, `adjustment = revalued - book_value`, `gain` =
adjustment (a payable: its opposite, a liability that grows is a loss). The journal (`gl_fx_revaluation_post`, per line):

| Line | Date | Account | Amount |
| --- | --- | --- | --- |
| `1-<row>` | last day | 1-1300 / 2-1100 / 1-1200 or 1-1100 | + adjustment (a payable: - adjustment) |
| `2-<row>` | last day | 4-9500 | the opposite |
| `3-<row>` | the 1st of the next month | the line's account | the opposite of line 1 |
| `4-<row>` | the 1st of the next month | 4-9500 | line 1 |

So the month's balance sheet shows the documents at the month-end rate and the next month starts again from their own
rate: a payment settles them as before, and a revaluation never piles on the last one. Each revaluation stands alone,
so any month's can be cancelled (all its lines reversed on their own dates, while both dates are open) and made again.
The submit (`fx_revaluation_on_submit`) refuses a second live revaluation of the month and a draft whose invoices or
bills changed since it was made (one submitted, paid or cancelled with a date in the month): delete it and draft
again. Bank lines are finance's figures and are not compared.

## Deferrals

A line with `defer_months` 1 to 120 (rule `defer_months_range`):

- on a regular invoice (rule `defer_where_it_applies`: not a down payment, retention or opening invoice) takes its
  share of the revenue net of the header discount (line 5's share, the same `row_share` as the cost-center split: in
  proportion of the line's amount, its foreign amount on a foreign invoice) out of 4-1100 into 2-1700, lines `9-<row>`
  and `10-<row>`, on the invoice's cost center or the line's own;
- on a bill booked as an expense (`posting == 'expense'`) takes its share of the cost before PPN (line 1) out of the
  expense account into 1-1600, lines `6-<row>` and `7-<row>`. A business that is not PKP still expenses the PPN of the
  line at once (line 2);
- writes its `deferral_schedule` in the same flow, with that share as `total` and the first of `defer_start`'s month
  (else the document's) as `start`. A share of 0 or less defers nothing.

Pengakuan bulanan (`deferral_run`) lists every running schedule that started on or before its month with months not
recognised up to it: `months_due` = the months from `start` to the run's month, never past `months`; amount =
`round(total x months_due / months)` less what was recognised, the last month all that is left. So a 10.000.000
contract over 12 months is 833.333 or 833.334 a month and exactly 10.000.000 in all, and a month without a run is
caught up by the next. Its journal (`gl_deferral_run_post`, on the last day): revenue Dr 2-1700 / Cr 4-1100, an
expense Dr the expense account / Cr 1-1600, with the schedule's party, outlet, project and cost center. Its submit
moves the schedules (Selesai diakui after the last month) and refuses a run for a month already done or older than one
submitted, and a draft whose schedules moved since (`deferral_run_stale`); only the latest run cancels, giving the
months back. The month must be over (`period_over`). On the 1st at 06:00 `deferral_run_monthly` drafts last month's
run when a schedule is due and tells finance (notice `deferral_ready`); a person submits it, as Penyusutan bulanan.

Cancelling the invoice or bill cancels its schedules (`deferral_on_sales_invoice_cancel`, `..._vendor_bill_cancel`),
refused once a month of one was recognised: cancel the runs first, the latest first. A document without deferred lines
reads nothing.

## Decisions

- **Auto-reversing journal, one document.** The revaluation's submit writes the month-end lines and their reversal on
  the 1st of the next month in the same voucher, rather than a second document on the 1st: the acceptance (reverses at
  the next period start) holds by construction, every revaluation stands alone (no chain, any month cancels), and a
  payment keeps settling a document at its own rate.
- **4-9500, not a 7- class**, for the unrealised result (see Accounts).
- **Month-end value from today's outstanding plus later payments**, so the draft can be made after the month ends
  (rates arrive late) and still see the month-end balance.
- **Rates from Kurs (module currency)**, the latest on or before the last day, editable on the draft; module currency
  becomes an optional dependency of accounting. Without it finance types the rate.
- **Foreign money held proposed from payments** (there is no foreign-currency bank account in the chart), corrected by
  finance: it is the only place the business's foreign cash appears.
- **Revaluation is finance's only**: it reads receipts and payments, and head office reads paying payments only.
- **Deferral on the line, recognition by a monthly run** like Penyusutan bulanan (a person submits; a scheduled flow
  drafts it on the 1st), rather than journal lines dated in future months: nothing is booked ahead of its month, a
  wrong schedule can be fixed before the books move, and the cumulative rounding makes a schedule add up exactly.
- **The schedule is written by the journal flow itself**, with the share the journal moved, so the two can never
  disagree; its fields are read-only to people.
- **Only revenue and expenses defer**: regular invoices and bills posted as an expense (goods, fixed assets, projects,
  down payments, retention and opening documents keep their own accounting).

## Non-breaking

A line saved before invoicing 1.17 / procurement 1.10 reads `defer_months` 0, so its document posts the lines it always
did; the deferral steps and the schedule step write nothing. A site with no foreign-currency document lists nothing to
revalue. The three new accounts carry no line until a site uses the feature, so reports, the trial balance and the
export of an existing site are unchanged (the new accounts show with a zero balance in Ekspor bagan akun).

## Limits

- Realised exchange differences are not booked: a foreign payment allocates rupiah at the document's book value
  (`payments.allocate` converts nothing), as before this module version. The revaluation reverses, so it never
  double-counts with one.
- Retention receivables (1-1320) and PPh 23 prepaid (1-1510) of a foreign invoice are not revalued: they are fixed in
  rupiah once withheld.
- Foreign money held is proposed from payments, not from a foreign-currency bank account (Rangka has one Bank account);
  finance confirms it against the statement.
- At most 1000 foreign invoices and 1000 foreign bills per revaluation, 900 schedules per run (the rest are caught up
  by the next run).

## Tests

`tests/day_one_fx_deferrals.py` on demo-jasa (`python3 tests/day_one.py --site demo-jasa --only fx_revaluation`, `--only deferrals`), numbers worked
out in `tests/fx_deferrals_oracle.py`: October and November revaluations in euro (a currency added in the app), each
line's value, the journal on the last day and its reversal on the 1st, an invoice paid on 3 December still open on
30 November, the Kurs after month end ignored, stale and twin refusals, a cancel; a 12-month contract and a year's rent
recognised from December 2025 to November 2026 (a month caught up, a stale draft, the latest-only cancel, the
scheduled draft), the document rules and cancels. `tests/day_one_accounting.py` reconciles Laporan keuangan of every
site with both features from the documents.
