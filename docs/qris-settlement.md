# QRIS from the cashier on the bank statement (Pencairan QRIS)

A cashier receipt paid with QRIS (module pos) is money the acquirer holds until it credits the business's bank, usually
the next working day, less its fee (MDR: 0,3% for a micro business, 0,7% for the others under Bank Indonesia's QRIS
rules). The books follow the money in two steps (bank_statement 1.3, accounting 1.17):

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

Rules: received is more than 0 and at most gross; every close is submitted and has QRIS; a close appears once in a
settlement and is settled by one live settlement only (`qris_settlement_claim`, the unique index pattern of
`gateway_ref_claim`); a settlement is not dated before its closes. Cancelling a settlement reverses its fee journal,
gives its closes back (they can be settled again) and sends its statement line back to Belum cocok.

Limits: a late device receipt settled by its own journal after head office closed the shift (rangka-os contract 0058
§10) books its QRIS to Bank on the close's date but is not part of the close's `qris_total`, so a settlement does not
count it: book its credit on the statement against the difference by hand. Outlets on daily outlet sales (Jalur A)
record QRIS and EDC settlements with their fees on Setoran harian (`outlet_takings`) instead.
