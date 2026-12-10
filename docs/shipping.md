# Courier shipping through Biteship (module `shipping`)

A delivery note can go by courier instead of the business's own driver. Submitting it books the courier with
Biteship; Biteship's webhooks then follow the parcel to delivered. The connector is `biteship` in rangka-connectors.
Installed with the app `grosir_distribusi` (1.2); any site with module `delivery` 1.3 can add it.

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
VAT). Submit takes the stock out as always and, in the same submit, makes the shipment (Pengiriman kurir, `KRM-…`) and
queues Biteship's `create_order` with the shipment's name as `reference_id`. The parcel goes as one package of that
weight.

The shipment shows, as Biteship confirms them: the state, Biteship's own status word, the order id, the waybill, the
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

## Booking again, cancelling

- **Failed, returned or cancelled:** make a new Pengiriman kurir for the same note; it is booked under its own name.
  Only one live shipment per note.
- **Minta batal** (tick and save) before the courier picks the parcel up: Biteship's `cancel_order` is queued and its
  confirmed `cancelled` closes the shipment. Before Biteship confirmed the booking at all, the shipment is cancelled at
  once; should Biteship confirm it later, it is cancelled at Biteship then. From Dalam perjalanan on, cancel with
  Biteship directly.
- **The delivery note** cannot be cancelled while its parcel is booked, with the courier or coming back, nor once it
  was delivered (make a sales return). When every shipment of the note failed, came back or was cancelled, the note
  cancels as before and its stock comes back.

## Notices

- `app.shipping.shipment_problem` (high): courier not found, rejected or disposed, on hold, coming back, or cancelled
  by Biteship, to the sales manager and head office, once per shipment and state.
- `app.shipping.shipment_price_changed` (warn): the courier re-weighed the parcel, to head office, once per new cost.

## Limits

- **No rate comparison before booking.** The courier and service are typed on the note, and the cost arrives with
  Biteship's confirmation of the booked order. A "Cek ongkir" button that shows Biteship's rates needs a connector
  answer on screen, which the kernel gives only with action calls (rangka-os contract 0110, proposed): a flow's
  connector call is a queued job whose answer never reaches a record. The connector's `get_rates` is ready for it.
- No cash on delivery: the money a courier collects would need its own settlement and journal.
- One package per note; per-line weights and box sizes are not sent.
- The cost is recorded on the shipment only; it is not posted to the books.

Tests: `tests/day_one_shipping.py` (in `tests/day_one.py --site demo-grosir`) and `modules/shipping/tests/`.
