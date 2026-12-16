# Pick lists and packing (modules delivery 1.4 and shipping 1.2)

rangka-apps#169 (part of #163). A warehouse that sends many orders a day walked the aisles once per delivery note and
had nothing to pack against. Module `delivery` 1.4 adds a pick list for several orders at once, grouped by bin, whose
lots follow FEFO as the delivery note takes them, and a packing slip whose packages and weights feed the delivery note
and Biteship (module `shipping` 1.2). In `.rk` alone: no rangka-os change and no new kernel contract; the lot rules are
rangka-os contract 0070's. Installed with the app `grosir_distribusi` 1.3 (menu Pengiriman).

## Records

| Model | What | Who |
| --- | --- | --- |
| `pick_bin` (Rak barang, `RAK-#####`) | The bin code of an item at a location (`A-01-2`: aisle, rack, level), one per location and item | head office and warehouse staff write; sales manager reads |
| `pick_list` (Daftar ambil barang, `PL-YYYY-#####`, submittable) | The location, the date, the picker, the orders (`orders`) and the lines to pick (`items`: bin, item, order, lot, its expiry, qty asked, qty picked, short) | warehouse staff, head office and sales manager; only the last two cancel; salesmen read |
| `packing_slip` (Slip kemas, `PK-YYYY-#####`) | One draft delivery note's packages (`packages`: number, weight in grams, length, width, height in cm) and what went into each (`items`: package, item, lot, qty); package count, total weight, whether everything is packed | warehouse staff, head office and sales manager; salesmen read |
| `delivery_note.pick_list` | The pick list a note was made from (read-only) | written by the pick list's submit |
| `delivery_guard` `packing_mismatch` | Never stored: the refusal of a note whose packing slip does not match it | warehouse staff and salesmen may now create it, as their submit runs the check |

Prints: **Daftar ambil barang** (A4: the lines in bin order with lot, expiry, order and a column for what was taken)
and **Slip kemas** (A4: one block per package with weight, size and contents). No prices on either.

## Picking

1. The warehouse records once where items sit: **Rak barang**, one code per location and item. Items without one are
   listed last.
2. A new **Daftar ambil barang**: the location (warehouse, canvas van or store; never a damaged-goods or production
   room) and the submitted orders to pick, each once.
3. **Susun daftar ambil** (button, flow `pick_list_build`) fills the lines from scratch on each press:
   - for each order, in list order, what it still has open per item: ordered minus delivered (`order_fulfilment`);
   - lots as a delivery note takes them (contract 0070 §5): the location's lots with stock, earliest expiry first, no
     expiry last, then the oldest lot; **lots expired on the pick date are skipped**. The orders draw one after the
     other on the same lots, so two orders never get the same unit;
   - what no fresh lot covers is a line without a lot: for a lot item it is marked **Lot tidak cukup** (short), for an
     untracked item it is simply its line;
   - one line per order, item and lot, sorted by bin, then item, then FEFO, then order.
   The message says how many lines, how many are short, and which expired lots were skipped.
4. The picker walks the list and types **Qty diambil** (it starts at the qty asked; 0 to the qty asked). A lot may be
   swapped for another lot of the same item, never another item's (`lot_of_item`) and never one expired on the pick
   date (`lot_not_expired`).
5. **Submit** (Selesai diambil; at least one line taken) makes one draft delivery note per order that had something
   taken (flow `pick_list_on_submit`): from the pick list's location, naming the pick list, one line per picked line
   with its lot and quantity. Nothing leaves stock until a note is submitted.

## The note from a pick list

A note with `pick_list` keeps to what was picked for its order: each item and lot no more than its picked quantity,
and no other lot (`picked_lots`); the pick list is not cancelled (`pick_list_live`); and a lot has not expired by the
delivery date (`picked_lot_fresh`). The stock block takes a picked lot even when it is expired (contract 0070 §5), so
the last check is the note's. Its submit takes the stock from exactly those lots, so the delivery note takes the
picked lots. Courier details, the driver or a packing slip are added on the draft as for any note.

A cancelled pick list leaves its draft notes unsubmittable: delete them and pick again.

## Packing

1. A new **Slip kemas** for a draft delivery note (one per note): the packages, each with its number (from 1, each
   once) and weight in grams (1 to 150.000), optionally its size; then the contents, each line an item and lot of the
   note into a package that exists. **Isi dari surat jalan** (button, flow `packing_slip_fill`) puts every line of
   the note into package 1, to be moved by changing the package number.
2. Saving the slip writes its total weight onto the note's parcel weight (flows `packing_slip_weight_on_create` and
   `_on_update`): the weight a note by courier sends to Biteship.
3. At the note's submit (flow `packing_on_delivery_submitted`) the slip must match the note: every item and lot packed
   in exactly the note's quantity and nothing else, and for a note by courier the parcel weight is the packages'
   weight. Otherwise the submit is refused with `packing_mismatch` and nothing leaves stock. **Semua barang surat
   jalan sudah dikemas** on the slip shows the first part while packing.
4. Once the note is submitted the slip cannot be changed (`note_draft`). It follows the note's number.

## Packages to Biteship (shipping 1.2)

**Cek ongkir** and **Pesan kurir** (docs/shipping.md) send Biteship one item per package of the note's slip (shared
flow `shipment_parcels`), in the slip's order: `Paket n/N surat jalan <note>`, quantity 1, the package's weight and,
when length, width and height are all given, its size. The note's value (with PPN, as before) is split by weight:
package n takes `round(value × weight up to and with n / total weight)` minus what the packages before it took, so the
parts add up to the value exactly. A note without a slip goes as one package of its weight, as in shipping 1.1.

## Decisions

- **In module delivery, not a new module or stock.** The pick list reads orders and their fulfilment, makes delivery
  notes and is named by them; shipping already requires delivery. A separate module would need a link from
  `delivery_note` to a model of a module the site may not have; stock cannot know orders. The bin is a model
  (`pick_bin`), not an item field: `item` is a model of the pos parity fixture (stock 1.7's note).
- **FEFO proposed by a flow that mirrors the kernel's order** (expiry ascending, none last, then the lot's creation by
  its number) and the same expired rule (`expiry_date < date`), so what is picked is what the note would have taken.
  The kernel's FEFO runs only inside a stock post; the pick list has to show it before.
- **Expired lots are refused, not allowed with a warning.** Contract 0070 ships `expired: refuse` as an option for
  documents to customers; a pick list is the warehouse's instruction, and the acceptance asks it to respect FEFO.
  The note from a pick list refuses an expired lot by its delivery date for the same reason. Notes made by hand keep
  `skip` and their picked-lot behaviour (non-breaking).
- **Submit drafts the notes, it does not submit them.** A flow never submits (credit approvals, courier details and
  packing come on the draft); the person submits each note.
- **One packing slip per note, packed before the submit.** The packages feed the note's weight and, after the submit,
  the shipment; a slip after the submit could not change what the stock and the shipment already took.
- **The value per package by weight with cumulative rounding.** Biteship insures and prices by item value; by weight
  is the closest to what is in each box without per-line prices on a note, and the cumulative rounding makes the
  parts add up to the rupiah.
- **Batch picking by order lines, not merged lines.** One line per order and lot lets the picker sort into orders while
  walking and lets the submit make the notes without guessing who gets which lot.

## Limits

- **Nothing is reserved.** A pick list proposes from the lot balances when Susun daftar ambil is pressed; another pick
  list or a note submitted in between may take the same lots. Press again before picking. A swapped lot is not checked
  against its balance (stock is never refused for quantity, contract 0021 §5); the note takes the rest from the no-lot
  bucket as usual.
- **A short line has no lot to take.** Taking it anyway sends the quantity from the no-lot bucket (it may go negative,
  flagged as today); usually the picker takes 0 and the order stays open for a later pick list.
- At most 2000 order lines and 2000 pick lines per pick list (one flow run, `for_each`'s limit); split larger waves.
- Serial items are picked by quantity; their serial numbers are typed on the note as before.
- Bins are one code per location and item; an item spread over several bins lists its first code only.
- One label per shipment (Label paket); the packages are not labelled one by one.

## Tests

`tests/day_one_pick_pack.py` on demo-grosir, standalone with the local Biteship (`tests/biteship_mock.py`) and, without
the Biteship part, inside `tests/day_one.py --site demo-grosir`: two lot items with known lots (one expired), bins, two
orders batch-picked (the exact seven lines, the skipped lot and the short line in the message, a rebuild), the pick
list's refusals (expired lot, another item's lot, more than asked, an order not submitted or twice), the two draft notes
with the picked lots and the note's refusals (another lot, more than picked), a slip of two packages (2500 g with size,
1200 g), the weight onto the note, an incomplete slip and a changed weight refused at submit, the lot balances after
both notes, the slip locked, a lot expired by the delivery date refused, a cancelled pick list's note refused, a note by hand unchanged, both prints, and Cek ongkir
and Pesan kurir sending the two packages with the value split by weight.
