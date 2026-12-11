# QRIS from the cashier on the bank statement (Pencairan QRIS)

A cashier receipt paid with QRIS (module pos) is money the acquirer holds until it credits the business's bank, usually
the next working day, less its fee (MDR: 0,3% for a micro business, 0,7% for the others under Bank Indonesia's QRIS
rules). The books follow the money in two steps (bank_statement 1.3, accounting 1.17; late device receipts 1.4 and 1.20):

1. **The shift close** (`pos_shift_close`, `gl_pos_shift_close_post`) takes the QRIS of its receipts (and QRIS deposit
   top-ups) out of 1-1150 Kas outlet belum disetor into 1-1200 Bank at the full amount, on the close's date.
2. **Pencairan QRIS** (`qris_settlement`, menu Penjualan of grosir_distribusi and the mutasi_bank app): finance names
   the shift closes one bank credit brings in (`closes`, their QRIS read from each close: `gross`) and the amount the
   bank credited (`received`). The fee is `mdr = gross - received` (`mdr_permille` shows the rate). Submitting it books
   the fee on its settlement date: 6-1200 Biaya admin pembayaran against 1-1200 Bank (`gl_qris_settlement_post`). Bank
   in the books has now moved by exactly the bank's credit.

The statement line of the credit is booked against the settlement (`bank_transaction.booked_qris`, rule
`booked_qris_fits`: the settlement is submitted and the line is exactly `received`), like a payment or a Kas dan bank
lain-lain entry. The reconciliation (`rekonsiliasi_bank`) then counts the settlement's fee journal and the QRIS
journals of the closes it names as cleared by that line; a close not settled yet shows under "Dicatat, belum ada di
mutasi" until its credit arrives.

## Late device receipts (bank_statement 1.4)

A paired cashier device (rangka-os contract 0058) sends the receipts in its queue when it is online again. One that
arrives after its shift was closed is a **late receipt** (`pos_late_sale`, module pos): the close's `qris_total` never
held it, but the customer paid the acquirer at the counter, so its QRIS comes in the same bank credit as the day's
other QRIS. A settlement therefore also names late receipts (`late_sales`, child `qris_settlement_late`):

- **Which ones.** Saving a draft settlement (flows `qris_settlement_late_fill` on create and
  `qris_settlement_late_fill_on_update` on every later save) adds every late receipt of the outlets of its closes
  that has QRIS, is not voided, was paid on a closed shift (kind `settled` or `after_count`), whose shift was closed
  on or before the settlement date, that no live settlement holds, and that belongs to the settlements' run: its
  shift was closed on or after the earliest close the draft names, or on or after the earliest close of the first
  live settlement (`closes_from`). So a late receipt that arrived **before its close's settlement was submitted** goes into that
  settlement (saved again, it picks up what arrived meanwhile), and one that arrived **after** goes into the **next
  settlement** of its outlet. A late receipt of a shift closed before the business settled QRIS here is not swept into
  a new one; finance can still name it by hand. Rows already on the draft
  stay.
- **Once.** At submit each late receipt is claimed in `qris_settlement_claim` under its own name (`TLMB-...`), as a
  close is, so a second live settlement holding it is refused; a cancel gives it back. A receipt a reopened shift
  counted (kind `counted`) is that shift's next close's, and a voided one is not money the bank receives: rule
  `late_sales_usable` refuses both. `gross` is the closes' QRIS plus the late receipts'.
- **The books.** A late receipt paid before the drawer was counted (`settled`) booked its QRIS to Bank itself on the
  close's date (`gl_pos_sale_post` line 13), so the settlement books only the fee on it. One paid after the count
  (`after_count`) left its QRIS in 1-1150 Kas outlet belum disetor; the settlement moves it to Bank, per receipt and on
  its outlet (`gl_qris_settlement_post` lines `3-<row>` and `4-<row>`, `late_outlet_qris` on the form). Either way
  Bank in the books moves by exactly the bank's credit, and the reconciliation counts the late receipts' own Bank lines
  as cleared by the settlement's statement line.
- `received <= gross` is checked at submit (before 1.4 at every save): the bank's credit can be typed on a new draft
  before the flow adds the late receipts that make it fit.

Rules: received is more than 0 and at most gross; every close is submitted and has QRIS; a close appears once in a
settlement and is settled by one live settlement only (`qris_settlement_claim`, the unique index pattern of
`gateway_ref_claim`); a settlement is not dated before its closes. Cancelling a settlement reverses its fee journal,
gives its closes back (they can be settled again) and sends its statement line back to Belum cocok.

Limits: reopening a shift (cancelling its close) whose close or late receipts a submitted settlement holds would let
the next close count them again, and voiding a late receipt a submitted settlement holds would take back QRIS the bank
already credited: cancel the settlement first in both cases. An eligible late receipt cannot be left out of its
outlet's next draft (a save adds it back): the bank credited it, so the credit is only right with it. Outlets on daily outlet sales (Jalur A)
record QRIS and EDC settlements with their fees on Setoran harian (`outlet_takings`) instead.
