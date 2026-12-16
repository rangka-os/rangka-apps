# Courier shipping through Biteship (module `shipping`)

A delivery note can go by courier instead of the business's own driver. Submitting it makes a shipment; on the
shipment, Cek ongkir shows Biteship's rates and Pesan kurir books the courier you pick, with Biteship's answer written
back at once; Biteship's webhooks then follow the parcel to delivered. The connector is `biteship` in
rangka-connectors. Installed with the app `grosir_distribusi` (1.2); any site with module `delivery` 1.3 can add it.
Module `shipping` 1.1 needs a kernel with action calls (rangka-os contract 0139).

## Setup (once)

1. **Keys.** Pengaturan › Penghubung › Biteship: the API key (Dashboard Biteship › Integrasi › API Key; a
   `biteship_test.` key for test mode) and a webhook secret (generated).
2. **Webhooks.** In Dashboard Biteship › Integrasi › Webhook, add three webhooks, one per event, each with the
   trigger's URL from Pengaturan › Penghubung › Biteship and the header signature pair `x-biteship-secret` = the
   secret above:

   | Biteship event | Trigger | What it does |
   | --- | --- | --- |
   | `order.status` | `order_status` | moves the shipment (booked, picking up, on the way, delivered, returned, failed, cancelled) |
   | `order.price` | `order_price` | the courier re-weighed the parcel: the new cost, head office is told |
   | `order.waybill_id` | `order_waybill` | the waybill (resi) for the label |

   Biteship tests a webhook when it is saved with an empty POST; the trigger answers it with 200. Turn on retries (3)
   for each webhook: a webhook that cannot be confirmed with Biteship at that moment is answered 502 and comes again.
3. **Sender address.** Pengiriman › Alamat pengirim kurir: one per warehouse, canvas van or store that ships by
   courier (contact name, phone, pickup address, postal code, optionally Biteship's area id; picked up or dropped at
   the courier's agent). A note by courier from a location without one is refused at submit.

## Sending a note by courier

On the delivery note (section Kirim lewat kurir): Cara kirim **Kurir lewat Biteship**, the courier and service codes
(`jne` + `reg`, `sicepat` + `reg`, `anteraja` + `reg`, `gojek` + `instant`, …), the parcel weight in grams, the
destination postal code and the recipient's phone (from the customer), and whether to insure it (the note's value with
VAT). Submit takes the stock out as always and, in the same submit, makes the shipment (Pengiriman kurir, `KRM-…`),
Belum dipesan, with the note's courier and service as the first pick and the sender copied from the location. Nothing
goes to Biteship yet. The parcel goes as one package of that weight, or, when the note was packed with a packing slip
(delivery 1.4), as the slip's packages, whose total weight is the note's weight ([docs/pick-and-pack.md](pick-and-pack.md)).

## Cek ongkir, then Pesan kurir

Both are buttons in the shipment's ⋯ menu while it is Belum dipesan and has no Biteship order (flow actions, rangka-os
contract 0139: you wait for Biteship's answer and the shipment shows it when the press returns).

1. **Cek ongkir** (flow `shipment_rates_biteship`) asks `biteship.get_rates` for this parcel: the sender's Biteship area
   id or postal code, the destination postal code, the couriers of the connector's setting, the insured value and one
   package of the note's weight and value. Biteship's answer lands in **Pilihan kurir**, one row per courier service:
   courier code and name, service code and name, how long it takes, and Biteship's final price (insurance included).
   Pressing again replaces the rows. A refused call (no key, Biteship's 4xx such as a route no courier serves, its last
   retry) writes "Cek ongkir gagal: …" into Hasil cek ongkir and empties the rows; an answer without couriers says so.
2. **Pick**: type the courier and service codes of one row into Kurir and Layanan (`sicepat` + `reg`). They are
   editable until Biteship has the order.
3. **Pesan kurir** (flow `shipment_book_biteship`) is refused when the pick is not one of the rows
   (`rate_not_offered`: press Cek ongkir and copy a row) or the location lost its sender address (`no_origin`).
   Otherwise it asks `biteship.create_order` with the shipment's name as `reference_id` and waits: Biteship's order id,
   tracking id, waybill (instant couriers at once, others later by webhook), price and status (confirmed → Dipesan)
   are written onto the shipment, with **Ongkir saat dipesan** (`quoted_price`), the picked row's price. A booking
   Biteship refuses writes "Pesan kurir gagal: …" into Pesan kurir gagal and the shipment stays Belum dipesan; pressing
   again sends the same reference (Biteship keeps none for a refused order). A Minta batal ticked while the answer was
   on its way cancels the new order at Biteship at once.
4. **Locked**: once the shipment has Biteship's order id, a save that changes the courier or service is refused
   (`courier_locked`): a booking is never changed, it is cancelled and booked again as a new shipment.

Afterwards the shipment shows, as Biteship confirms them: the state, Biteship's own status word, the order id, the waybill, the
driver and plate (instant couriers), the tracking link, the cost (Ongkir) and when it was delivered. The delivery note
lists its shipments under Terkait. **Label paket** (A5) prints courier and service, the waybill barcode, recipient and
sender, weight and the note number; before the waybill arrives it says so instead of printing a barcode.

| Biteship status | Shipment state |
| --- | --- |
| `confirmed`, `scheduled` | Dipesan |
| `allocated`, `picking_up` | Kurir menjemput |
| `picked`, `dropping_off` | Dalam perjalanan |
| `delivered` | Terkirim (with *Terkirim pada*) |
| `on_hold` | Ditahan kurir |
| `return_in_transit` | Dikembalikan |
| `returned` | Sudah kembali |
| `courier_not_found`, `rejected`, `disposed` | Gagal |
| `cancelled` | Dibatalkan |

A shipment that reached Terkirim, Sudah kembali or Dibatalkan never moves back to an earlier state.

## Trust

No Biteship webhook carries our reference, and the header secret is one static value. The connector therefore confirms
every webhook with Biteship (`confirm: get_order`) before any flow runs: the reference, the status and the cost come
from Biteship's own answer, so a resent or edited webhook cannot mark a parcel delivered. An order whose reference is
no shipment (made in Biteship's dashboard) is left alone.

## Shipments booked before 1.1

Module `shipping` 1.0 queued `create_order` at the submit and waited for Biteship's first webhook (state Menunggu
Biteship, `request_job`). Such shipments keep their state and go on with the webhooks; new ones start Belum dipesan.

## Decisions (shipping 1.1)

- **Booking is a person's press, not the submit.** With Biteship's answer available (contract 0139), the courier can be
  chosen from real rates; booking inside the submit would have to wait for Biteship inside the note's transaction, and
  the kernel never calls a vendor there. The webhooks keep updating the shipment afterwards.
- **The note's courier is the first pick**, so a note whose courier is already right needs only Cek ongkir and Pesan
  kurir, and older habits (typing the courier on the note) still work.
- **A refused call writes its reason instead of failing the press** (`on_fail` on both buttons): the person sees why
  on the shipment, and the error log stays for real faults.

## Booking again, cancelling

- **Failed, returned or cancelled:** make a new Pengiriman kurir for the same note, then Cek ongkir and Pesan kurir on
  it; it is booked under its own name. Only one live shipment per note (a shipment Belum dipesan counts as live).
- **Minta batal** (tick and save) before the courier picks the parcel up: Biteship's `cancel_order` is queued and its
  confirmed `cancelled` closes the shipment. Before Biteship confirmed the booking at all, the shipment is cancelled at
  once; should Biteship confirm it later, it is cancelled at Biteship then. From Dalam perjalanan on, cancel with
  Biteship directly.
- **The delivery note** cannot be cancelled while its shipment is not booked yet (Minta batal cancels such a shipment at
  once), booked, with the courier or coming back, nor once it
  was delivered (make a sales return). When every shipment of the note failed, came back or was cancelled, the note
  cancels as before and its stock comes back.

## Notices

- `app.shipping.shipment_problem` (high): courier not found, rejected or disposed, on hold, coming back, or cancelled
  by Biteship, to the sales manager and head office, once per shipment and state.
- `app.shipping.shipment_price_changed` (warn): the courier re-weighed the parcel, to head office, once per new cost.

## Limits

- **The pick is typed, not chosen from a list.** The kernel has no field whose options come from a child table; the
  courier and service codes are copied from a Pilihan kurir row, and Pesan kurir refuses any other.
- **Rates are not re-checked at booking.** Pesan kurir books at Biteship's price of the moment (Ongkir) and keeps the
  rate it was picked from (Ongkir saat dipesan); a difference shows on the shipment, nothing is refused.
- No cash on delivery: the money a courier collects would need its own settlement and journal.
- One package per note unless the note has a packing slip (shipping 1.2): then one Biteship item per package with its
  weight and size, the note's value split by weight ([docs/pick-and-pack.md](pick-and-pack.md)). Per-line weights are not
  sent.
- The cost is recorded on the shipment only; it is not posted to the books.

Tests: `tests/day_one_shipping.py` (in `tests/day_one.py --site demo-grosir`: no Biteship key, webhooks fed to the
flows), `tests/day_one_action_calls.py` (Cek ongkir and Pesan kurir against a local Biteship, `tests/biteship_mock.py`,
with the real connector: exact rates rows, a pick outside the rates, the booking written back, the courier locked, a
route without couriers and a refused booking) and `modules/shipping/tests/` (`rangka test`, sandbox: no rates).
