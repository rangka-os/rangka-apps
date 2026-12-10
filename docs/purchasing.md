# Supplier RFQs, quotation comparison and purchase returns (module procurement)

rangka-apps#170 (part of #163). Purchasing had no step between a purchase request and a purchase order, and no
document for goods sent back to a supplier. Module `procurement` 1.7.0 adds both, in `.rk` alone (no rangka-os
contract): a request for quotation to several suppliers, their quotations side by side, the winner turned into a
purchase order, and a purchase return that takes the goods out of stock and reduces what is owed to the supplier.

## Records

| Model | What | Who |
| --- | --- | --- |
| `supplier_rfq` (Permintaan penawaran, `RFQ-YYYY-#####`) | Subject, the goods wanted (`items`: item, qty, unit or packing, specification), the suppliers asked (`vendors`), the date quotations are due (`reply_by`), when the goods are needed, terms for the suppliers; optional purchase request and delivery outlet | purchasing and head office; finance reads |
| `supplier_quotation` (Penawaran pemasok, `SQ-YYYY-#####`) | One supplier's answer to one RFQ: price per item (`rate`, and `unit_cost` per stock unit), PPN, total, validity, delivery time, payment terms | purchasing and head office; finance reads |
| `purchase_order.supplier_quotation` | The chosen quotation an order was drafted from | written by the award flow |
| `purchase_return` (Retur pembelian, `RB-YYYY-#####`) | Goods sent back from one goods receipt: items in stock units, the location they leave from, a reason, and the bill it reduces when the goods were billed | purchasing and head office; finance reads and exports; warehouse staff read and print |
| `procurement_guard` | Never stored: a flow's refusal (as `delivery_guard`) | |

Both new documents with stages use a workflow (rangka-os contract 0107), so the form shows the stage and its buttons:

| Document | Stages | Buttons |
| --- | --- | --- |
| `supplier_rfq` | Draft → Menunggu penawaran → Sudah dipilih, or Ditutup tanpa pemenang; Dibatalkan | Kirim ke pemasok (submits), Tutup tanpa pemenang, Batalkan. Sudah dipilih is set by the award flow only |
| `supplier_quotation` | Draft → Diterima → Dipilih or Tidak dipilih; Dibatalkan | Terima penawaran (submits), Pilih penawaran ini, Batalkan. Tidak dipilih is set by the award flow only |

## Asking several suppliers

1. Purchasing drafts the RFQ: the goods (one row per item) and the suppliers to ask (each once), then presses **Kirim
   ke pemasok**. Nothing is sent by the system; the RFQ is now fixed and waits for quotations.
2. **WhatsApp:** the form shows *Kirim lewat WhatsApp*, one link per supplier with a mobile number. Tapping it opens
   WhatsApp to that supplier with the request already written: the business, the date, the subject, every item with
   its quantity, unit and specification, the reply date and the terms. The number is read from the supplier's phone
   in the form `customer.wa_number` uses (62812…, from 0812…, +62 812… and the like); a supplier without one is listed
   without a link. The RFQ's number is not in the message: the computes that write it run before submit gives the
   number, so the supplier answers with the date and subject (the number is on the portal page and the print).
3. **Portal:** *Bagikan* on the RFQ makes a token link to the page `permintaan_penawaran` (rangka-os contract 0073)
   that purchasing sends to the suppliers. A supplier opens it without signing in and sees the subject, the dates, the
   terms and the goods (description, quantity, unit, specification), and can open the printable RFQ. Never the other
   suppliers asked, their numbers, prices or internal notes. One link serves every supplier: the page shows nothing
   that differs between them. Links last 30 days; a draft RFQ has none.
4. The print **Permintaan penawaran** carries the same content for email or paper.

## Recording and comparing quotations

Each reply (WhatsApp, email, the supplier's own paper) is recorded as a quotation of the RFQ and accepted with
**Terima penawaran**. The rules: the RFQ is sent and still waiting for quotations (`rfq_open`); only items the RFQ asked
for (`items_on_rfq`), each once; validity not before the quote date; prices and quantities as on a purchase order. PPN
follows the purchase order's rules: the rate is stored on the quotation (the business's `tax.ppn_rate` when the
supplier is PKP, else 0), with the DPP factor, so a quotation keeps its rate.

**Perbandingan penawaran** (`reports/perbandingan_penawaran.rk`, a query report of rangka-os contract 0120, opened in
Laporan with the RFQ as its parameter) lists one row per item and supplier, cheapest first. Prices compare per stock
unit (`unit_cost`), so an offer per karung and one per kg line up. *Peringkat* 1 is the cheapest for the item (ties
share a rank), *Selisih dari termurah* is how much more per stock unit. Each row also carries the quotation's total
with PPN, validity and delivery time, so price can be weighed against the rest. Received, chosen and not chosen
quotations count; drafts and cancelled ones do not. Purchasing, head office and finance may open it.

## Choosing the winner

**Pilih penawaran ini** on a received quotation (purchasing or head office; only while the RFQ waits for quotations
and the quotation is still valid). Flow `supplier_quotation_awarded`, inside the same transaction:

1. every other received quotation of the RFQ becomes Tidak dipilih;
2. the RFQ moves to Sudah dipilih. A second choice on the same RFQ, also one made at the same moment, finds it moved and
   is refused (409 `state_changed`), so one RFQ has one winner;
3. a **draft** purchase order is made from the quotation: supplier, prices per line (with unit, packing and
   description), PPN rate and DPP factor, payment terms, the RFQ's outlet and purchase request, delivery on the RFQ's
   needed-by date when that is not past, and `supplier_quotation`. It is never submitted by the flow: the site's own
   PO approval applies as for any purchase order (rule `quotation_matches`: the order's quotation is a chosen one of
   the same supplier);
4. purchasing, head office and the owner get the notice *Draft pesanan pembelian dari penawaran terpilih* with a link
   to the draft.

## Purchase returns

A return is made from a submitted goods receipt, by purchasing or head office, only where the stock module keeps stock
(rule `needs_stock`). The supplier and order come from the receipt; the location defaults to where the goods came in
and may be changed (goods moved since). Quantities are in the item's stock unit. Rules: only items of the receipt
(`items_on_receipt`), no more of an item than the receipt brought in (`within_receipt`); across returns of one
receipt, flow `purchase_return_guard` refuses a submit that would send back more than came in (flow reads are
serialised per business, so two submits at once cannot both pass).

**Value.** The return is valued at the receipt's purchase price: per item, the receipt's amount for it over its stock
quantity, times the quantity returned (`return_value`, the DPP of the nota retur). PPN only when a bill is named
(`vendor_bill`), at that bill's rate and DPP factor; goods not yet billed carry no input PPN to give back.
`return_total` = value + PPN.

**Stock.** The goods leave the location with move reason `return_out` (stock 1.8, a declared `stock:` block of rangka-os
contract 0021), valued by the kernel at the location's moving average (`stock_value`, and `cost` per line). An item
valued FIFO takes its oldest layers through flow `stock_fifo_move`, like every other outgoing move; the return does not
look for the layer of its own receipt (FIFO is the order goods are taken, and that layer may be sold already).
Cancelling the return puts the same units back into the layers they left.

**Payable (debit note).** When the goods were billed, the return names the bill and the nota retur is applied to it:
the bill's outstanding and the supplier's payable drop by `return_total` (the bill's *Sudah dibayar* includes it). The
kernel's `payments.allocate` and `payments.unallocate` do this from one allocation row that flow
`purchase_return_allocation` keeps equal to the return total on every save of the draft
([kernel-hooks.md](kernel-hooks.md#purchase_return-stockpost_moves--paymentsallocate-on-submit-stockreverse_moves--paymentsunallocate-on-cancel-procurement-17-rangka-apps170)).
The bill must be submitted, of the same supplier, for this receipt or its purchase order, in rupiah, and owe at least
the return total. When the goods were not billed yet, nothing is applied: the supplier bills the rest.

The print **Nota retur** is the debit note handed to the supplier: both parties with their NPWP, the bill it refers
to, the goods and quantities, DPP, PPN and the total in words, with a line saying whether it reduces the bill or the
goods are not billed yet.

**Guards.** A bill a return reduces cannot be cancelled (`409 has_payments`, as with a payment); a goods receipt a
live return names cannot be cancelled (`receipt_returned`). Cancel the return first.

## Journals (module accounting 1.10)

`gl_purchase_return_post` (and its reversal on cancel), from `scripts/gen_accounting_flows.py`:

| Line | Account | Amount |
| --- | --- | --- |
| 1 | 1-1400 Persediaan | the stock that left: `Σ move value + Σ FIFO difference` (negative) |
| 2 | 2-1100 Utang usaha | what is applied to the bill (`amount` = `return_total` with a bill, else 0) |
| 3 | 1-1500 PPN masukan (not PKP: 5-1100, where the bill booked it) | minus the PPN given back |
| 4 | 2-1150 Utang belum ditagih | `return_total − amount`: the value of goods not billed yet |
| 5 | 5-1200 Selisih dan susut persediaan | the purchase price returned less the stock value (credit when the supplier takes the goods back for more than they stand in stock at) |

Each line carries the vendor as party, the location as outlet, and the return's cost center (by default the bill's),
else the location's (docs/cost-centers.md). Example (`tests/day_one_purchasing.py`, a FIFO item): receipts 10 @ 1.000
and 10 @ 1.300, the second billed with PPN 12% on DPP 11/12; returning 4 of the second takes the oldest layer (4.000)
while the kernel's average is 1.150 (4.600). Nota retur 5.200 + PPN 572 = 5.772. Journal: 1-1400 −4.000,
2-1100 +5.772, 1-1500 −572, 5-1200 −1.200.

## Decisions

- **Workflows for the stages** (contract 0107) instead of hook-written state fields: the award must happen on a
  submitted quotation and must close a submitted RFQ, which only Go hooks or a workflow transition can do, and the
  apps repository writes no Go. The RFQ's auto transition is also the one-winner lock.
- **One winner per RFQ.** Buying different items from different suppliers is one RFQ per group of items. Splitting one
  RFQ by item would need a per-item award and per-item PO lines; not in this issue.
- **Quotations in rupiah only**, as the comparison and the PO's PPN are in rupiah; a foreign offer is converted by
  the person recording it.
- **Nothing is sent automatically.** WhatsApp messages to customers go through Rangka Cloud's relay with approved
  templates (module whatsapp); suppliers are not customers and have no template, so the RFQ gives click-to-chat links
  the person opens, and the portal link the person shares. As with `reorder_draft_po`, no flow contacts a supplier.
- **The supplier's reply is recorded by purchasing.** A portal form for suppliers to type their prices would need a
  page type with editable lines per record (the `intake` type of contract 0109 has no tables and is open to anyone);
  left for a rangka-os contract.
- **The purchase request keeps its state** when an RFQ or its PO names it: the state is written by the kernel's
  `procurement.make_po` hook only.
- **Returns per goods receipt**, valued at that receipt's price, so the nota retur matches what the supplier delivered.
- **The payable through the payments hooks**, not a payment document: the acceptance asks the return itself to reduce
  the payable, and a flow cannot submit a payment or write a submitted bill. One bill per return; a return of goods on
  two bills is two returns.
- **PPN only on billed returns**: before the bill the business holds no input PPN for the goods, and the supplier's
  faktur then covers only what was kept.
- **The price difference on 5-1200** (stock variances), as stock adjustments and counts book theirs: the stock leaves at
  its stock value, the payable drops at the purchase price.
- **Returns need the stock module.** Without it the receipt booked nothing (the goods were expensed on the bill); a
  supplier's credit for expensed goods is an amended bill.

## Limits

- A bill already paid in full cannot take a return (it owes less than the return): record the return without the bill
  and the supplier's refund as money received outside these documents.
- Returns of a foreign-currency bill are refused (`bill_in_rupiah`).
- Return quantities are in the stock unit, not the packing of the receipt.

## Tests

`tests/day_one_purchasing.py` on demo-grosir: the RFQ to three suppliers (rules, WhatsApp links and message, the
portal page and what it hides, the print), quotations with PPN, the comparison's ranks and differences and who may
open it, the award (PO, other quotations, the RFQ, the notice, a second choice and a closed RFQ refused); the purchase
return of billed and unbilled goods of a FIFO item and of an item at moving average (stock, layers, FIFO rows, the
bill and the payable, each journal line and its cost center, the nota retur, the guards, the cancel). The books of the
site (`tests/day_one_accounting.py`) count the returns.
