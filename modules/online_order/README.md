# online_order: orders from the public catalogue link (rangka-os contract 0109)

A buyer opens a link without an account, picks items, and sends one order for pickup or delivery. The order reaches the
outlet's cashiers, head office and the owner. Needs rangka-os v0.5.0-alpha.37 or later (the open-link and receipt routes).

- **Outlet address** `/p/<org>/katalog/@<outlet-slug>`: one per outlet; the page has an anchor, so there is no bare
  address. Head office switches it on in Pengaturan › Halaman publik (page `katalog`, pick the outlet), or with
  `POST /api/v1/portal/katalog/open {record}` (record = the outlet). Opening again returns the same link.
  The menu lists the items ticked "Dijual di pesanan online" (`item.sell_online`; not material,
  active), grouped by category, with `item.web_description` (at most 280 letters shown).
- **Visitor** gives name and phone (WhatsApp; a foreign number is kept in E.164), chooses Ambil sendiri or Diantar (an
  address is asked for delivery), may leave a note, and sees the estimate before sending.
- **Prices** come from the records, never from the request: the line rate is `item.rate`, the delivery fee is the
  outlet's field `online_delivery_fee`. Both are defaults set when the order is made, so changing an item's rate or the
  outlet's fee later never reprices an order already sent.
- **Delivery fee** is one flat amount per outlet (Ongkir pesanan online on the outlet), charged only for Diantar; Ambil sendiri has no fee (0). With 0 the order says "Ongkir
  dikabari penjual lewat WhatsApp" (`fee_note`) and the total has no fee; the seller tells it on WhatsApp.
- **Receipt link**: the order answers a private receipt link; it is the buyer's only way back. It shows the order and its
  status, and the buyer can cancel from it while the status is Baru (`cancelled`, "Dibatalkan pembeli").
- **Staff**: flow `web_order_on_create` sends the notice `online_order_new` to the cashiers of the order's outlet,
  head office and the owner (other outlets' cashiers get nothing and cannot read the order). The notice body carries the
  buyer's phone, so it goes only to those roles. The piece `pesan_online` puts Pesanan online in
  their menu.

Statuses: `new` Baru, `accepted` Diproses, `ready` Siap diambil/diantar, `done` Selesai, `rejected` Ditolak (from Baru;
`reject_reason` is optional, for staff only, and is not shown on the buyer's receipt), `cancelled` Dibatalkan pembeli. Staff move one step at a time (flow `web_order_on_update`; a
wrong step makes a `web_order_guard`, never stored, whose rule refuses the write). What the buyer sent is locked: change
nothing, reject the order and ask the buyer to order again. Moving away from Baru records `handled_by` and `handled_at`.

**v1 has no menu options.** An item with option groups (`item.option_groups`) is sold without choices; the buyer writes
them in the line note.

Not in this version (follow-ups): item options, payment (rangka-os#264 `pay`), stock reservation, delivery zones and
couriers (rangka-apps#116), turning an order into a `pos_sale`. Test: `python3 tests/day_one.py --site demo-kasir`
(`tests/day_one_online_order.py`) and `python3 tests/e2e_open_portal.py --site demo-kasir`.
