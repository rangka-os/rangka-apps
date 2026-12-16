# Cost centers (module accounting)

rangka-apps#166 (part of #163). The books had two analytic dimensions, outlet and project. Cost centers (*pusat
biaya*) add a third that the business draws itself: departments, lines of business, regions. Module `accounting`
1.8.0 holds the tree; the documents that carry one are in the modules that own them (invoicing, procurement,
reimbursement, payroll, projects, fixed_assets). Built on rangka-os contracts 0112 (tree models) and 0120
(query reports).

## Records

| Model | What | Who |
| --- | --- | --- |
| `cost_center` | Pusat biaya, `PB-####`: name, code (unique, optional), parent, Kelompok (`is_group`), and the outlet it is the cost center of (`outlet`, unique: one per outlet; a leaf only, rule `outlet_on_leaf`). A tree (`tree: {parent: parent_cost_center, leaf_field: is_group}`) | finance and head office keep it; every role that posts or fills a document reads it |
| `gl_entry.cost_center` | the cost center of each journal line (see below) | written by the posting flows |
| `project.cost_center` | the default for the documents of that project | whoever edits the project |

The outlet's cost center is kept on the cost center (`cost_center.outlet`), not on the outlet: a paired cashier device
computes a sale with the outlet's fields and the kernel checks that the outlet model matches its parity fixture
(rangka-os contract 0058 §10, CI step "POS parity fixture in step"), so a field on `outlet` would need a rangka-os
change first. One leaf per outlet is the natural shape anyway (Toko › Braga, Toko › Dago).

A **group** holds other cost centers and takes no postings: the kernel refuses a group on any document or journal line
(`tree_group_posting`), a cost center under a leaf (`tree_parent_not_group`), a loop (`tree_cycle`), turning a used
leaf into a group (`tree_leaf_has_postings`) and a group with children into a leaf. The list opens as a tree
(Pohon): Tambah anak, drag or Pindahkan to move a branch.

## Which cost center a journal line carries

The posting flow (`scripts/gen_accounting_flows.py`) sets `gl_entry.cost_center` on every line it writes:

1. a reverse line (a cancel) copies the cost center of the line it reverses, so a cancelled document nets to 0 in every
   cost center even if the outlet's cost center changed in between;
2. else the document's own cost center (for the share lines below, the row's);
3. else the cost center whose `outlet` is the document's outlet (one `find` right after the period lock, so every
   posting flow takes its locks in the same order: period_close, then cost_center);
4. else none.

Documents with their own field (defaulted from the project when the document is created, editable; empty means the
outlet's):

| Document | Field | Default |
| --- | --- | --- |
| `sales_invoice` | `cost_center`; each line `sales_invoice_item.cost_center` (empty = the invoice's) | project's |
| `vendor_bill` | `cost_center`; each line `vendor_bill_item.cost_center` | project's |
| `purchase_return` (rangka-apps#170) | `cost_center` | the bill's it reduces, else empty |
| `expense_claim` | `cost_center` | project's |
| `payroll_run` (`payroll_close` copies it; the close's outlet is the run's) | `cost_center`; `payroll_profile.cost_center` per worker, copied to `payslip.cost_center` | project's (client run) |
| `timesheet` | `cost_center` (hidden, computed) | its project task's (`project_task.cost_center`, itself defaulted from the project; [docs/project-tasks.md](project-tasks.md)), else the project's |
| `project_expense` | `cost_center` (hidden, computed) | the project's |
| `fixed_asset` | `cost_center`; the register row (`asset_book`) keeps it, else its outlet's, and passes it to `depreciation_line`, `asset_disposal` and `asset_revaluation`; an `asset_movement` changes it (fixed_assets 1.2, [fixed-assets.md](fixed-assets.md)) | project's |

Every other posting document (cashier receipts and shift closes, outlet sales and takings, stock documents, goods
receipts, delivery notes, returns, production, payments, deposits, rentals, kasbon, claim payments, opening balance)
has no field: its lines take the outlet's cost center (step 3), or none.

### Lines with their own cost center (splits)

A posted line keeps its whole amount on the document's cost center, and for each row with a cost center of its own the
flow writes two more lines on the same account: the row's share out of the document's cost center (`<line>-<row>-out`)
and into the row's (`<line>-<row>-in`). The two cancel out, so the voucher still adds up to 0, the line numbers other
flows read (a project expense reads the bill's line 1) do not move, and rounding a share can never unbalance anything.

| Document | Line that moves | A row's share |
| --- | --- | --- |
| `sales_invoice` | 5 (revenue, net of the header discount) | `round(line × row amount / sum of row amounts)`; foreign-currency invoices weigh the rows by `amount_fx` |
| `vendor_bill` | 1 (an expense or a project cost; goods and fixed assets are balance-sheet lines and stay whole) | as the invoice |
| `payroll_close` | 1 (5-1300, the employer cost the attendance did not book) | the slip's `employer_cost − timesheet_cost` (fee only: `− timesheet_cost`); the slips add up to the line exactly |

Only lines on a profit and loss account (4, 5, 6) move. A down payment or retention invoice books no revenue, so
nothing moves. PPN that a business that is not PKP adds to a bill's cost (line 2) stays on the bill's cost center.
A project expense on a vendor bill moves the cost out of the cost center of the bill's line 1.

## Reports

- **Laporan keuangan** (`financial_report.cost_center`, `allow_group: true`): the profit and loss of the lines of that
  cost center and of every cost center below it (`descendant_of`, contract 0112 §4). The balance sheet and the cash
  summary stay the whole business, as with the outlet and project filters.
- **Laba rugi per pusat biaya** (query report `laba_rugi_pusat_biaya`, menu Laporan; finance and head office): one row
  per leaf with its group, net revenue, cost of revenue, gross profit, operating expenses, other income, tax expense and
  net profit for the dates chosen, plus a row *Tanpa pusat biaya* for the lines that carry none. Every profit and loss
  line of the period is in exactly one row, so **the totals line equals the company's profit and loss** (the same
  numbers as Laporan keuangan without a filter). Downloads as Excel, CSV or PDF.
- **Jurnal** grouped by Pusat biaya (Kelompok view) rolls the totals up the tree (`rollup=1`, contract 0112 §4); the
  list filters by cost center.

## Limits and decisions

- No hand-typed journal entry exists (the books are kept from the documents, contract 0026): "journal entry lines" are
  the `gl_entry` lines the posting flows write, and each carries a cost center.
- Lines written before accounting 1.8 carry none and land in *Tanpa pusat biaya*; nothing is backfilled (the journal
  is append-only).
- One cost center per document header and per invoice or bill line; a line is not spread over several cost centers
  (split the line instead). Payroll splits per worker, not per day or per outlet of the worker.
- Reversing an invoice or bill runs one step per journal line, at most 2,000 (the kernel's loop limit): an invoice with
  more than about 990 lines on their own cost centers cannot be cancelled in one go.
- The report rolls nothing up by group itself: the group totals are Laporan keuangan narrowed to the group and the
  Jurnal roll-up, so the report's totals never count a line twice.
- The tree lives in module `accounting`, not a module of its own: a cost center means nothing without the books, and
  the documents that carry one list accounting as optional (their field shows only where it is installed).
- A row's share moves by two cancelling lines instead of splitting the posted line: other flows and grants read lines
  by number (a project expense reads a bill's line 1; project admins read a bill's lines 1 and 2), and a rounded share
  can never unbalance a voucher.
- A document's cost center defaults from its project in the form; the outlet's is applied by the posting flow when the
  document names none (a form default cannot look a cost center up by its outlet).
- No dashboard widget: Laporan keuangan, the report and the Jurnal roll-up already answer the question, and a widget
  summing journal lines would show revenue with a minus sign.

## Tests

`tests/day_one_accounting.py` `scenario_cost_centers`, on every site that installs accounting: the tree and its
refusals, an outlet's cost center, an invoice and a bill split by line (and their cancel), a project expense, head office's
expense claim and a payroll close with a worker on another cost center (demo-karyawan), a fixed asset, then the report's
totals against Laporan keuangan, each row against the journal lines summed by hand, each leaf and group against
Laporan keuangan narrowed to it, and the Jurnal roll-up.
