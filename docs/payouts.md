# Bank statements from BCA and payouts through Flip

rangka-connectors#23 ("Bank statements and payouts"): statement lines pulled from one bank over SNAP BI into
`bank_transaction`, and supplier and payroll payouts through a disbursement connector with the owner's approval, so a
payroll payout batch reconciles by itself. The connectors are rangka-connectors `bca` and `flip` (their READMEs hold the
vendor rules, the mocks and the open questions); this page is the rangka-apps side.

## Statement lines from BCA (module `bank_statement` 1.1)

Connector `bca` polls the statement of one KlikBCA Bisnis account every 15 minutes and emits one `bca.statement_line`
per line (`account`, `date`, `description`, `credit`, `debit`, `amount`, `occurrences`, `line_key`, ...). Flow
`bank_transaction_from_bca` turns it into a `bank_transaction`:

- `source` is `bca` (typed and imported lines are `import`; people cannot set it) and `bank_ref` is the connector's
  `line_key`, a hash of the line's time, type, amount and remark.
- **Equal lines.** SNAP lines have no id, and the kernel drops an event it has seen, so two equal lines of one day come
  as one event with `occurrences: 2`, and a third one later comes again with `occurrences: 3`. The flow keeps
  `occurrences` lines per `bank_ref` and day: it adds only the missing ones (idempotency `line_key:occurrences`, so a
  repeat adds nothing). `seq` is that day's lines of the account so far + 1, in the order they reached Rangka (SNAP has no
  line number). At most 50 equal lines per event; more tells the owner.
- **Matching.** Money in goes through the same suggestion as an imported line: the steps of the old
  `bank_transaction_suggest` are now `bank_transaction_match` (a flow without a trigger), which both
  `bank_transaction_suggest` (a line typed or imported) and the BCA flow run. A line a flow creates starts no record
  flow, so the BCA flow runs it itself. Confirming, payments and claims are unchanged.
- **Not booked:** a line with a fraction of a rupiah (the connector emits `amount: null`, never rounded), a line whose
  account the connector could not read, or more than 50 equal lines: the owner is told (notice `bca_unbooked`) and
  records it by hand in Mutasi bank.
- Do not also import BCA's CSV for the same account: the CSV import does not know the BCA lines (its key is the file's
  columns), so a transfer would be there twice.

## Payout batches (module `payouts` 1.1)

| Model | What it is |
| --- | --- |
| `payout_batch` (+ `payout_batch_row`) | One payroll run's salary transfers, or supplier bills to pay. Workflow `draft` → `submitted` (Ajukan ke pemilik) → `approved` → `sent` → `reconciled`; `rejected` (Tolak) before the owner approves. `total` and `line_count` from the rows. |
| `payout_line` | One Flip transfer: batch, name `<batch>-<nn>`, payee, worker/payslip or vendor/bill, `bank_code`, `account_number`, `account_holder`, `amount`, `remark`, `cost_center`, `status` (pending, sent, paid, failed, cancelled, held), Flip's account check (`bank_holder`, `inquiry_status`, `inquiry_payable`, `holder_mismatch`, `inquiry_error`, `inquired_at`), `gateway_ref`, `fee`, `failure_reason`, `done_at`, `receipt`, `payment` (supplier). Only flows write it; its button Cek rekening asks Flip again. |
| `payout_guard` | Never stored: a flow's refusal of a submit that would pay a slip or bill twice. |

The apps `karyawan_gaji` (Gaji menu) and `jasa_proyek` (Keuangan menu) install it; the dashboard `transfer_gaji` lists the
payroll transfers and what Flip answered.

### Payroll batch

1. Finance makes a batch of kind Gaji karyawan for a payroll run. With "Isi dari slip gaji" ticked (the default), flow
   `payout_batch_fill` fills one row per submitted payslip of the run with an account number and net pay above 0 (the
   rows `transfer_gaji` lists): the net pay, the account frozen on the slip (spaces, dashes and dots taken out), its
   holder (the worker's name), the transfer note (`Gaji <yyyy-mm>`) and the worker's cost center. The Flip bank code is
   read from the slip's bank name (BCA → `bca`, BNI, BRI, Mandiri, BSI → `bsm`, CIMB, Permata, Danamon); any other bank
   stays empty for finance to type. A slip already in a live line of another batch (waiting, sent or paid) is left out,
   so a second batch of the same run pays only what is still unpaid (a failed transfer, a slip submitted later). Ticking
   again and saving refills the rows.
2. Finance submits ("Ajukan ke pemilik"). The rules: at least one row, whole rupiah above 0, every row with a payee, a
   Flip bank code (`^[a-z0-9_]{2,30}$`) and an account of digits; a payroll row comes from a slip and a slip is in one row
   only; at most 200 rows. The submit gives the batch its number (`TRF-2026-00012`) and flow `payout_batch_send`:
   - refuses the submit when a slip is already in a live line of another batch (`payout_guard`);
   - makes one `payout_line` per row, `TRF-2026-00012-01`, `-02`, ...: the name is Flip's idempotency key;
   - after the submit commits, checks every line's account with Flip, one call after the other (see Account check);
   - tells the owner when a name differs, Flip refused an account or a check failed (`payout_accounts_checked`), and
     asks the owner to approve (an `approve` step: the request is in Persetujuan, the owner gets
     `kernel.approval.requested`). Nothing is sent before. A batch rejected while Flip was being asked gets no request.
3. The owner approves: the batch is Disetujui. A line Flip refused at the check (`INVALID_ACCOUNT_NUMBER`,
   `BLACK_LISTED`, `CLOSED`) is Ditahan (`held`, `failure_reason` "Rekening ditolak Flip saat dicek: …", finance is told:
   `payout_held`) and never sent; every other waiting line goes out as one `flip.create_disbursement` (`payout_ref` =
   the line's name, the whole rupiah amount, account, bank code, note) and is Dikirim ke Flip, and the batch is Dikirim
   ke Flip (Selesai at once when every line was held). If the batch was rejected while the request waited, approving it
   afterwards sends nothing.
4. Flip calls back (`flip.disbursement_done`, verified by the kernel with the validation token). Flow `payout_line_done`:
   DONE → the line is Diterima with Flip's id, fee, time and receipt; CANCELLED → Gagal with Flip's reason (a paid line
   stays paid), finance is told (`payout_failed`) and the money and fee are back in the deposit. When no line of the
   batch is waiting or sent any more, the batch is Selesai and finance is told (`payout_reconciled`). A callback for a
   transfer no batch made (sent from Flip's dashboard) tells the owner (`payout_unknown`) and changes nothing.

### Account check (Flip's bank account inquiry)

rangka-os contract 0139 (action calls): a flow's `call` with `answer:` waits for the connector's declared output.

- **On submit**, `payout_batch_send` loops over the batch's lines (a top-level `for_each`) and asks
  `flip.bank_account_inquiry` for each (inquiry key `INQ-<line>`), one call after the other in the queue's jobs. Shared
  steps `payout_line_inquiry_apply` write onto the line:

  | Field | From |
  | --- | --- |
  | `bank_holder` (Nama di bank) | Flip's `account_holder`: the holder's name as the bank knows it |
  | `inquiry_status` (Hasil cek rekening) | Flip's `status`: `SUCCESS`, `SUSPECTED_ACCOUNT`, `INVALID_ACCOUNT_NUMBER`, `BLACK_LISTED`, `CLOSED`, `FAILED`, `PENDING` |
  | `inquiry_payable` | the connector's `payable` (`SUCCESS` or `SUSPECTED_ACCOUNT`) |
  | `holder_mismatch` (Nama berbeda) | `bank_holder` differs from the expected `account_holder` (the slip's or the row's), compared without case, spaces, dots and commas; never set when either is empty |
  | `inquiry_error` (Cek rekening gagal) | a call that failed for good (keys missing, Flip refused the request, its last retry): "Cek rekening gagal: …" with the reason; the answer fields are cleared |
  | `inquired_at` | when |

  A failed call (`on_fail`) ends only its own line: the loop goes on with the next one.
- **Cek rekening**, a button on a waiting line (flow action `cek_rekening`, flow `payout_line_check`): finance waits
  for Flip's answer and the same fields are written; the message says the bank's name and whether it differs. For a
  check that failed or answered `FAILED` or `PENDING` (the same inquiry key, so Flip can give the pending result).
- **What holds a line:** only Flip's definite refusals (`INVALID_ACCOUNT_NUMBER`, `BLACK_LISTED`, `CLOSED`), at send.
  A different name or a failed check does not: the owner saw it before approving (the notice and the lines' Nama
  berbeda filter), and Flip's own transfer cancels and refunds an account that cannot take money.

### Supplier batch

Rows name the supplier, optionally the bill (the amount defaults to what it still owes), the bank code and account.
At submit a row may not pay more than its bill still owes, a bill is in one row, and a bill already in a waiting or sent
line of another batch, or paid through Flip with its payment still a draft, refuses the submit. Approval and sending are
the payroll batch's. When Flip reports a supplier transfer done, the flow drafts the payment of the bill (direction pay,
method transfer, reference the line, allocated to the bill up to what it still owes) and links it on the line; finance
submits it, which settles the bill and clears Utang usaha like every payment.

### Journals (module `accounting` 1.11, `gl_payout_line_post`)

Booked when Flip reports a transfer done (the connector event, not a submit), dated the day Flip finished it, voucher
`payout_line` / the line's name, every line with the line's cost center and the worker or supplier as party:

| Line | Payroll transfer | Supplier transfer |
| --- | --- | --- |
| 2-1500 Utang upah (debit) | net pay | |
| 6-1200 Biaya admin pembayaran (debit) | Flip's fee | Flip's fee |
| 1-1200 Bank (credit) | net pay + fee | fee |

The payroll close credited the net pay to Utang upah, so a paid payroll batch clears it. A cancelled transfer books
nothing. A redelivered callback books nothing more (the flow's idempotency key and the journal's unique line key).

## Decisions (made while building; the owner was not available)

1. **The Flip deposit is part of 1-1200 Bank.** Topping it up from the bank account moves money within 1-1200, so no
   journal is needed for the top-up and a transfer is "bank out". A separate deposit account would need every top-up
   journaled by hand.
2. **A supplier transfer settles its bill through a drafted payment**, not by its own journal: a payment is the only
   thing that settles a bill (as in `bank_statement`), and a journal alone would leave the bill open in the books' aging.
   The transfer's own journal books only Flip's fee.
3. **The owner approves with a flow `approve` step**, as the issue and the connector's sketch ask, instead of a workflow
   transition with a role. Rejecting is the batch's own Tolak (finance or the owner) before approval; a rejected
   approval request leaves the batch waiting for Tolak.
4. **Lines are made at submit, not while the batch is a draft**: the line's name carries the batch's number, which a
   draft does not have yet (`DRAFT-…`). The rows are the draft's editable copy.
5. **Line names are `<batch>-<nn>` with two digits at least** (`{batch}-{##}`, the kernel's shortest counter). Flip's
   `batch_ref` (the key up to its last hyphen) is still the batch.
6. **Batch numbers are `TRF-YYYY-#####`**: `PAY-…` is already the payroll run's series.
7. **Flip's holder goes beside the expected one, never over it** (payouts 1.1, rangka-os contract 0139). `bank_holder`
   is the bank's name and `account_holder` stays the slip's or row's, so the difference is visible (`holder_mismatch`).
   The check runs by itself on submit, before the approval request, so the owner approves with the names in front of
   them; it is not a batch button because the form offers flow actions on drafts and non-submittable records only,
   and lines exist only once the batch is submitted. Cek rekening on a line asks again.
8. **A failed transfer is paid again through a new batch**, not resent from the old line: the new batch's line has its
   own key and its own approval. A payroll batch of the same run fills only the unpaid slips.
9. **The Flip bank code is guessed from the slip's bank name for eight banks only**: a wrong code would send money to
   another bank's account number, so anything not clearly one of them stays empty and blocks the submit until typed.
10. **No minimum amount rule.** Flip's per-bank minimums are not in its documents the connector was written from, and a
   warning on submit cannot be confirmed through a workflow transition.
11. **BCA lines are numbered in arrival order**: SNAP gives no line number; `bank_ref` and the count per day are what
   keep equal lines apart.
12. **Hold only on Flip's definite refusals.** `INVALID_ACCOUNT_NUMBER`, `BLACK_LISTED` and `CLOSED` cannot take money,
   so the line is held (status `held`, not open: the batch reconciles without it, and its slip or bill can go into a new
   batch). A name that differs is often spelling (titles, abbreviations) and a failed check is often Flip being
   unreachable or keys missing: holding those would stop payroll on a hiccup, so they are flagged and the owner
   decides by approving or rejecting.
13. **At most 200 rows per batch**: the kernel keeps at most 200 items in a loop whose calls wait for an answer.

## Tests

- `tests/day_one_payouts.py` on `demo-manpower`: BCA lines through `bank_transaction_from_bca` (credit suggested to its
  invoice and confirmed, equal lines, repeat, third equal line, fraction and unreadable account told to the owner);
  a payroll batch end to end with Flip's callbacks posted to the kernel's webhook as Flip sends them (fixtures of
  rangka-connectors `flip`; Flip's secret and private keys are never set, so nothing can be sent and every account check
  fails with its reason on the line); a supplier batch with its drafted payment.
- `tests/day_one_action_calls.py` on `demo-manpower`, against rangka-connectors `flip/mock` over TLS: six lines checked
  on submit with Flip's dummy accounts (SUCCESS, SUSPECTED_ACCOUNT with a different name, BLACK_LISTED,
  INVALID_ACCOUNT_NUMBER, a refused call, a made-up holder), each line asserted exactly, Cek rekening again, the refused
  accounts held, four signed transfers, DONE callbacks reconcile the batch.
- `modules/payouts/tests/batch_transfer.rk` and `modules/bank_statement/tests/usulan_mutasi.rk` (`rangka test`, in CI on
  demo-jasa): the payroll fill, lines, account check (simulated: empty results) and approval request at submit, Cek
  rekening on a waiting line only, refusals, Tolak; a typed line's suggestion.
- `tests/day_one_accounting.py` counts Flip's fees in the operating expenses it recomputes from the documents.
