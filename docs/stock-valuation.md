# Stock valuation: moving average and FIFO (module stock)

rangka-apps#168 (part of #163). The kernel values stock at the moving average (`stock.post_moves`,
[kernel-hooks.md](kernel-hooks.md#stock)). Some businesses must report FIFO instead. Module `stock` 1.7.0 adds FIFO as
an option, per business and per item. It is built in `.rk` alone, beside the kernel's average: the kernel still writes
every `stock_move` and `stock_balance` at the moving average, and a flow keeps FIFO layers next to them. **Moving
average stays the default.** A business without a stock setting, and every item set to moving average, works and
posts exactly as before.

## Choosing the method

| Where | Field | Values |
| --- | --- | --- |
| The business | `stock_setting.valuation_method` (Pengaturan stok, one record, key `usaha`; head office or finance) | `moving_average` (default, also when there is no record), `fifo` |
| An item | `item_valuation` (Metode nilai stok per barang, one record per item; head office or finance) | `moving_average`, `fifo`; no record = follow the business |

An item is valued FIFO when its own record says `fifo`, or it has none and the business is `fifo`. The item's method is a
record of its own, not a field on `item`: `item` is one of the models a paired cashier device computes with (the pos
parity fixture, rangka-os contract 0058 §10), and a new field on it would need a rangka-os change first.

- **Switching to FIFO** is allowed at any time, for the business or an item. Nothing runs at the switch. On the item's
  next move at a location, the stock it holds there becomes its first layer (`origin: opening`) at the kernel's balance
  before the move (quantity and value), so the switch itself changes no value and posts no journal line.
- **Switching back** is refused once a move was valued FIFO: an item with `stock_valuation` rows cannot be left at an
  effective moving average by creating, changing (method or item) or deleting its `item_valuation` (flows
  `item_valuation_lock`, `item_valuation_update_lock`, `item_valuation_delete_lock`, rule `valuation_locked`), and the business setting cannot go
  back to moving average or be deleted once a move was valued FIFO through it (`via: business`; flows
  `stock_setting_lock`, `stock_setting_delete_lock`, rule `business_valuation_locked`). An item that never moved as
  FIFO may still choose moving average for itself.

## Records

| Model | What | Written by |
| --- | --- | --- |
| `stock_setting`, `item_valuation` | The business's method and an item's own (above) | head office, finance |
| `stock_layer` (Lapisan stok FIFO, `SL-########`) | One batch of an item at a location: `in_qty`/`in_value` when it opened, `qty`/`value` left, `origin` (opening, in, shortfall), the move that opened it | flow `stock_fifo_move`; every field read_only |
| `stock_layer_use` (append-only, `SLU-########`) | One change of one layer, signed: opening, open, take, settle, restore, adjust. A layer's `qty` and `value` are always the sum of its uses | flow `stock_fifo_move` |
| `stock_valuation` (append-only, `SV-########`) | One row per stock move of a FIFO item: `qty`, `move_value` (the kernel's moving-average value), `fifo_value` (the sum of the move's layer uses), `difference = fifo_value − move_value`, `source`, `reverses`, `via` | flow `stock_fifo_move` |

The flow runs on `stock_move.created`, inside the document's submit or cancel and as the person doing it, so every role
whose documents move stock (head office, purchasing, sales manager, outlet staff, warehouse staff, cashier) reads the
setting and the item's method and writes the three FIFO models; values are hidden from outlet staff, warehouse staff and cashiers as on
`stock_move`. Finance reads and exports them. The models carry `outlet`, so a member limited to some outlets sees the
layers of those outlets only; a transfer's rows also carry `to_outlet`, so the receiving store reads the cost the goods
left at.

## Rules

Quantities are rounded to 6 decimals half away from zero, as the kernel rounds them. Money is whole rupiah.

**Order.** Layers are consumed in the order they were opened (their name, a counter), not by date: the kernel also
posts moves in the order documents are submitted, and a back-dated receipt does not reorder stock already taken.

**Out** (every move with `qty < 0` that is not the cancellation of a FIFO move, a purchase return's `return_out`
included): take from the oldest layers holding stock. A layer emptied by the move gives **all** its remaining value; a layer partly taken gives
`round(value × qty taken / layer qty)`, half away from zero (the kernel's decimal arithmetic, four decimals, then
rounded to the rupiah). A layer holding value but no quantity (a rounding remainder) goes out whole with the next
outgoing move. What no layer holds (negative stock) opens a **negative layer** valued at the move's own unit cost:
`round(|move value| × qty short / move qty)`, or the whole move value when nothing was in stock.

**In** (every move with `qty > 0` that is not the cancellation of a FIFO move): its FIFO value `V` first fills the
negative layers, oldest first: each layer it passes is closed at 0, and the layer where the incoming quantity runs out
takes what is left of `V`. The rest of the quantity opens a new layer with the rest of `V`. So the cost of goods that
went out before they came in is settled inside the layers, the incoming move's FIFO value is always `V`, and no
correction is booked. `V` is:

| Incoming move | `V` |
| --- | --- |
| goods receipt, stock count gain, the cancellation of a move made before the item was FIFO, anything else | the kernel's value (a receipt: the line amount) |
| transfer receipt (`transfer_in`) | the FIFO cost the transfer took out of the sending location: with `Qo`, `Fo` the transfer's FIFO out quantity and value for the item and `Qi`, `Fi` what earlier receipts of it already took, `V = round(Fo × (Qi + qty) / Qo) − Fi`, and the receipt that completes the quantity takes `Fo − Fi`, so the receipts add up to the value that left to the rupiah |
| sales return (`return_in` of a `sales_return`) | the same rule against the FIFO cost of its delivery note's moves of the item |
| return to stock (`return_in` of an `outlet_return`) | the same rule against the FIFO cost of its `outlet_sales` (each recipe material on its own); when that sale took none of it, the kernel's value (the outlet average, as the kernel does) |
| production output (`production_in`) | its kernel value less its share of `D`, the batch's FIFO difference of materials: `round(D × K_i / K) − round(D × K_{i−1} / K)` with `K` the batch's consumed value and `K_i` the outputs' kernel values so far, so FIFO outputs together take `D` exactly |

**Cancellation.** The kernel reverses each move at its own value. When the cancelled move has a `stock_valuation` row,
the flow writes the exact opposite of each of its layer uses (`restore`): a cancelled sale puts the units back into the
layers they came from, a cancelled receipt takes its layer's units back out (a layer already partly sold goes below
zero, filled by the next incoming move). Its FIFO value is minus the original's, so its difference is minus the
original's. A cancelled move made **before** the item was FIFO has no row: it comes in as a new layer at the kernel's
value, or goes out of the oldest layers at the kernel's value (the last layer it takes carries the rest, `adjust`), so
its difference is 0 and the document's reversal journal, which mirrors the original journal, stays right.

Example (the acceptance fixture, `tests/day_one_fifo.py`): receive 10 @ 1.000 and 10 @ 1.300, deliver 15. Moving
average takes 15 × 1.150 = 17.250; FIFO takes 10.000 + round(13.000 × 5 / 10) = 16.500 and leaves (5, 6.500).

## Journals (module accounting 1.9)

The journal of each stock document adds the differences of its `stock_valuation` rows to the moving-average amounts:

| Document | Lines that change |
| --- | --- |
| `outlet_sales`, `pos_sale`, `delivery_note` | HPP 5-1100 and Persediaan 1-1400: `cogs_total`, which the kernel already writes at the FIFO cost (accounting 1.22, stock 1.9, below); before accounting 1.22 the journal took `cogs_total − Σ difference` from a moving-average `cogs_total` |
| `sales_return`, `outlet_return`, `stock_adjustment`, `stock_count`, `stock_transfer`, `stock_transfer_receipt`, `production_batch` | 1-1400 and its counter account: `Σ move value + Σ difference` |
| `purchase_return` (rangka-apps#170) | 1-1400 `Σ move value + Σ difference`; the counter is 5-1200, the purchase price returned less that stock value ([purchasing.md](purchasing.md)) |
| `goods_receipt` | none (a receipt's difference is always 0) |

A document without FIFO items finds no rows and posts what it always did. A cancellation's reversal journal mirrors the
post, and the cancellation's FIFO rows undo the post's, so the two agree. With accounting, **Persediaan is the FIFO value
of FIFO items** (the sum of their open layers) plus the kernel value of the others, and HPP is their FIFO cost.

## Documents (stock 1.9, rangka-os contract 0141)

`stock_valuation` declares `valuation: {move: stock_move, value: fifo_value}`. The kernel's stock hook reads, for each
move it takes out for a line with `cogs`, the row the flow wrote while the move was created, and writes the line's
`cogs` and the document's `cogs_total` at `-fifo_value` instead of the move's moving-average value. So delivery notes,
cashier receipts and days of outlet sales show the FIFO cost of FIFO items, and their margins (computes on
`cogs_total`) follow; items at moving average have no row and keep the kernel's value. Documents submitted before
stock 1.9 keep the cost they were submitted with, and their cancellations reverse the journal they posted. Needs a
kernel with contract 0141 (deploy the kernel first: an older one refuses the `valuation:` key).

What stays at moving average for every item: `stock_move.value`, `stock_balance.value` and `avg_cost`, the transfer
line's `unit_cost`, a production batch's output cost (the kernel's consumed value; its journal adds the FIFO
difference), and every dashboard that reads the moves or balances. The FIFO figures are in Lapisan stok FIFO (open
layers per location and item, with their value and unit cost) and Nilai FIFO mutasi (per move, with its difference),
menu Stok of the stock apps.

## Limits and decisions

- **The kernel keeps the average.** FIFO lives in the apps repository: the kernel's moving average keeps running
  underneath (moves, balances, averages). The one kernel change, contract 0141, lets the documents' cost fields take
  the FIFO rows, rather than having the kernel value FIFO itself.
- **Per location and item.** Layers are kept per `outlet` and item, the same unit as `stock_balance`. Lots and serials
  (contract 0070) decide which units leave, not their value: an item tracked by lot is still valued FIFO across its
  lots at a location (per-lot cost is specific identification, left out as the kernel left it out, 0070 Limits).
- **One way only.** FIFO cannot go back to moving average once used (above): the books would hold the FIFO value while
  the kernel's average restarted from its own value, and a later switch to FIFO again would start without the stock.
- **Incoming adjustments at the kernel's value.** A count gain comes in at the kernel's moving average (or standard
  cost), as the kernel values it, rather than at the newest layer's cost: its journal then needs no FIFO correction.
- **Returns open a new layer** at the cost they left at, rather than reopening the layer they came from: FIFO order is
  the order goods come back in, and the old layer may have been refilled or emptied since.
- **A negative layer settles inside the layers.** The difference between the cost the shortfall was taken at (the move's
  own unit cost) and the cost of the goods that fill it stays in the remaining layer's value and reaches HPP when those
  goods go out; nothing is booked when the receipt arrives.
- **Production with moving-average outputs.** When a batch's materials are FIFO but its output is not, the output comes
  in at the kernel's value and the materials' difference goes to the batch's counter account (5-1200), so Persediaan
  stays the FIFO value of the materials plus the kernel value of the output.
- **Serialised per business.** Every stock move reads the stock setting and the item's method, and a FIFO move its
  layers, through flow reads, which the kernel serialises per business (contract 0025) until the document's
  transaction ends. A business on moving average pays two reads per move and writes nothing. Measured on demo-ritel's
  Moka day (20.147 rows, both runs side by side): submitting took 189 s against 173 s before (about 9%).
- **A member limited to outlets** can move a FIFO item only into outlets that are theirs (the layer and row of the
  other outlet are written as them). Head office and warehouse staff have no such limit.
- **Unchanged numbers.** A site that never sets FIFO gets no rows and the same journals, line for line (the existing
  day-one scenarios and their totals are unchanged).

## Tests

`tests/day_one_fifo.py`:

- **demo-grosir**: the fixture sequence (receipts, delivery note, waste adjustment, sales return, cancelled adjustment,
  count, two-step transfer and receipt, negative stock at the van filled by a receipt, cancelled sales return) on an
  item at moving average and on a FIFO item, with the known balances, FIFO values per move, layers, the journals of
  both, Persediaan against the layers, the layer invariants, and the lock on switching back.
- **demo-fnb**: daily outlet sales through a recipe, the return to stock of refunded portions at the sale's FIFO cost,
  both cancelled; then, after the books, the business switched to FIFO (opening layer, `via: business`, an item kept at
  moving average, the switch back and the delete refused).
- **demo-kasir**: a cashier receipt and its void (approval).
- **demo-produksi**: a batch whose output takes the materials' FIFO cost, and its cancellation.
- `tests/day_one_accounting.py` checks every site's books against the documents with FIFO items at their FIFO value.
