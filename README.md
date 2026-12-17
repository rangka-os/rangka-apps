# Rangka Apps

**Ready-to-use business apps for [Rangka OS](https://github.com/rangka-os/rangka-os)**, written entirely as `.rk`
metadata: models, rules, dashboards, flows and roles. No application code — the Rangka kernel turns these files into a
database, an API and screens.

> **Status: v0 (November 2026).** 46 modules, 24 apps and 16 example sites, laid out per
> [contract 0001](https://github.com/rangka-os/rangka-os/blob/main/docs/contracts/0001-modules-and-apps.md).
> All files pass both validators with 0 errors.

Part of the Rangka family: [rangka-os](https://github.com/rangka-os/rangka-os) (kernel, schemas, Console) ·
**rangka-apps** · [rangka-connectors](https://github.com/rangka-os/rangka-connectors) ·
[rangka-ai](https://github.com/rangka-os/rangka-ai)

## What's inside

A **module** holds models, rules, flows and roles. An **app** is what a customer installs: it picks modules and adds
the menu, dashboards, home and onboarding. Apps define no models.

Every module requires `users`, which holds all roles (`sales_manager`, `sales_rep`, `finance_manager`, `purchasing_manager`,
`project_admin`, `head_office`, `outlet_staff`), so a permission never names a role a site lacks. Who may do what is in
[docs/permissions.md](docs/permissions.md).

| Module | Requires (besides `users`) | Models |
| --- | --- | --- |
| `users` | none (optional: outlets, invoicing, payments, outlet_sales, pos, stock) | `user`; every role; the owner's summaries: `business_summary`, `summary_setting`, flows `summary_daily`, `summary_weekly`, `summary_monthly` ([docs/automation.md](docs/automation.md)) |
| `contacts` | none | `customer`, `vendor` (`pkp`), `contact_person`; imports `customer_list` and `vendor_list` |
| `catalogue` | contacts | `item` (barcode, category, variants as items sharing `variant_group` (optional `variant_title`; the counter shows one tile per group with a variant sheet), consignor and consignment cost), `item_category`, `uom`, `uom_conversion`, `price_list` (+ `price_list_item`); import `item_master`; import `item_list` (opening item list, units matched by name) |
| `outlets` | none | `outlet` |
| `invoicing` | contacts, catalogue (optional: outlets, tax_id, currency, orders, projects) | `sales_invoice` (+ `sales_invoice_item`): PPN from config, PPh 23 on the lines not marked `pph23_exclude` (wages and reimbursed costs can stay out; a down payment's base is deducted), down payment, retention (no PPN again, bounded by the origin), header discount; print format; finance approval above Rp 100.000.000; foreign-currency `*_fx` totals; numbering series `invoice`; `invoice_reminder` (who was reminded, when, how); flow `invoice_due_digest` (morning list of due invoices); print *Pesan tagihan WA* (reminder text and a `wa.me` link with the text filled in); `bank_account` (rekening and static QRIS of the business: account number digits only, QRIS text checked as EMVCo with CRC, static, rupiah, no fixed amount, no fee (55=02/03, 56, 57), NMID and merchant name read from it; one active default per org); `payment_instruction` (copy of the default account and the payment reference = invoice number, made by flow `payment_instruction_on_submit` when an invoice is submitted, so changing the account never changes an old invoice) |
| `tax_id` | none | `tax_code` |
| `currency` | none | `currency` (named by ISO code), `exchange_rate` |
| `quotation` | contacts, catalogue (optional: tax_id, currency) | `quotation` (+ `quotation_item`): line discounts only (no header discount), revisions, outcome, manager approval, numbering series `quotation`, foreign-currency `*_fx` totals, print *Surat penawaran harga* |
| `orders` | contacts, catalogue (optional: quotation) | `customer_order` (+ `customer_order_item`): customer PO, action `make_invoice`; refuses a foreign quotation |
| `workforce` | none | `worker` (selling rate apart from pay: `cost_day_rate`, overtime rates), `certification` (expiry flag); import `worker_list` (pay columns optional) |
| `projects` | contacts, workforce (optional: orders) | 1.5: `project_task` (the plan: a tree of tasks with planned dates, the tasks each waits for (`depends_on`, enforced finish to start), progress, worker and cost center; opens as a Gantt; timesheets book on a started task; notices when a task can start or is late; see [docs/project-tasks.md](docs/project-tasks.md)). `project`, `assignment`, `timesheet` (Absensi: one day, or a monthly recap with `period_to` and overtime hours; `cost_missing` when no pay), `acceptance` (berita acara); import `attendance_recap` (one row per worker per project per cut-off period); field attendance: `work_site` (point and radius), `attendance_log` (clock in/out with position and photo, held for the `site_supervisor` when outside the radius, late or with overtime), `attendance_close` (period's logs to recap timesheets); roles `field_worker`, `site_supervisor` |
| `attendance` | outlets | Outlet staff attendance: `staff_attendance` (clock in/out from the phone at an outlet with position and selfie, geofence per outlet, lateness and early leave against the outlet hours in its own zone, held for `outlet_supervisor` or head office when outside, late-entered or with overtime), `attendance_period` and `attendance_summary` (monthly summary per employee), screen `absen_outlet` (clock), flow `attendance_missing_digest`; adds point, radius, zone and hours to `outlet`, `attendance_exempt` to `user`; see `docs/attendance.md` |
| `payroll` | users, workforce (optional: projects, invoicing, contacts, catalogue, outlets, attendance) | 2.0: `payroll_profile`, `payroll_run` (`run_kind` client: one client contract, margin row and client invoice at the close; internal: own staff, no project or invoice, optional outlet), `payslip` (BPJS, PPh 21 TER and Pasal 17; unpaid days and lateness deductions), `payroll_close`, `cash_advance`; imports `payroll_profile_list` and the `Email karyawan` column of `worker_list`; flow `payroll_reminder`; see `docs/payroll.md`; 2.11: `employee_loan` (Pinjaman karyawan: interest-free over 1 to 60 months, the last month takes the remainder, Dr 1-1350) and `employee_loan_balance`, the installment filled on every new slip (`payslip.loan_deduction`), a slip cancel gives it back ([docs/hr-lifecycle.md](docs/hr-lifecycle.md)) |
| `recruitment` | users, workforce (optional: onboarding) | `job_opening` (closes by `active`, flow `job_opening_close_daily`), `job_applicant` (personal fields, stages, interviewer, rating), portal page `lamaran` (rangka-os contracts 0109 and 0129: one public address per opening, CV attachments, consent, rate limits, notice to head office); hiring makes the `worker` and the onboarding checklist (flow `job_applicant_hired`); see [docs/hr-lifecycle.md](docs/hr-lifecycle.md) |
| `onboarding` | users, workforce | `onboarding_template` (+ task), `employee_onboarding` (+ task: tasks copied from the template, late tasks computed, submit = done when every task is ticked) |
| `appraisal` | users, workforce | `appraisal_cycle` (+ shared goals with weights; opening it drafts one `appraisal` per active worker), `appraisal` (+ goals scored 1 to 5, weighted final score and rating, one per worker per cycle), `appraisal_guard` |
| `payments` | contacts, invoicing, procurement (optional: currency) | `payment` (+ `payment_allocation`), `withholding` (PPh 23 certificate); foreign-currency `amount_fx`; methods QRIS, VA, e-wallet and `gateway_ref` held by one live payment at a time (`gateway_ref_claim`, released on cancel so the payment can be amended); hooks `payments.allocate` and `payments.unallocate`; flows `payment_from_xendit_va`, `_qr`, `_invoice` (ready, not active until the kernel runs connectors: a completed Xendit callback drafts one payment allocated to the invoice named by `external_id`, never twice for one gateway id; a cancelled or unknown invoice records nothing and tells the owner), `payment_from_doku` (DOKU Checkout notification, signature checked by the kernel: SUCCESS drafts one payment, gateway `doku`, method from the channel), `payment_from_midtrans` (Midtrans notification, `signature_key` checked by the kernel: status code 200 with settlement or an accepted capture drafts one payment, gateway `midtrans`, keyed on the signed order id, method from the payment type) and `payment_refund_from_doku`, `payment_refund_from_midtrans` (a refund tells the owner; nothing is booked); `gateway_entry` (1.8: the gateway ledger, append-only, one signed row per movement of the business's balance at a gateway: capture, refund, fee, chargeback, payout, payout returned, adjustment; unique `entry_key`; the sum is what the gateway still holds); `pay_link` (1.8: a QRIS payment page for a submitted invoice, flow `pay_link_doku` with the owner's own DOKU keys; the page's address cannot be stored yet, see the model); print *Statement* |
| `payments_hosted` ◆ | contacts, invoicing, payments 1.8 (optional: pos) | no models; with host connector `doku_hosted` (Rangka Cloud, rangka-os contract 0063 §5): flow `gateway_entry_from_doku_hosted` posts each signed `entry_posted` event as one `gateway_entry`; `payment_from_doku_hosted` drafts the payment of a capture for a submitted invoice (gateway `doku`, `gateway_ref_claim` guard, as `payment_from_doku`); a capture for a cashier receipt is ledger only for now and tells the owner; `payment_refund_from_doku_hosted` tells the owner of a refund (nothing cancelled); `pay_link_doku_hosted` asks `doku_hosted.create_payment` for a `pay_link`. No refund, statement or balance action in phase 1 (contract 0063 Open 2) |
| `bank_statement` | contacts, invoicing, payments | `bank_transaction` (one statement line; money in positive): import `bank_statement_csv` (Tanggal, Urutan, Keterangan, Masuk, Keluar, Saldo, Rekening; duplicates by file and by row, the key is Rekening, Tanggal, Urutan, Keterangan, Masuk, Keluar, Saldo, and Saldo may be empty); flow `bank_transaction_suggest` (invoice number in the note, compared without case, spaces, dashes, slashes and dots, when the line is no more than that invoice still owes; else exactly one open invoice of that amount); confirming a line drafts a payment into `draft_payment` (flow `bank_transaction_confirm`), submitting a payment that names the line (`payment.bank_transaction`) sets `payment` and marks the line matched, cancelling it unmatched; only those flows set Cocok. `bank_transaction_claim` allows one live payment per line (unique, checked on submit), whatever path made the payment. A statement line never settles an invoice by itself. 1.1: lines pulled from BCA's SNAP statement (connector `bca`, flow `bank_transaction_from_bca`: `source` bca, `bank_ref` the line key, as many lines per key and day as BCA reports, money in suggested through `bank_transaction_match`, a fraction of a rupiah told to the owner); see `docs/payouts.md`; 1.3: `qris_settlement` (Pencairan QRIS: the acquirer's credit of a cashier's QRIS, net of its fee, names the shift closes it brings in; the fee is booked and the statement line is booked against it; [docs/qris-settlement.md](docs/qris-settlement.md)); 1.4: late device receipts (sent after their shift was closed) join their close's settlement while it is a draft, else the next one of their outlet, claimed once; one paid after the count moves its QRIS from 1-1150 to Bank there |
| `payouts` | users (optional: contacts, procurement, payments, payroll, workforce, accounting) | `payout_batch` (+ `payout_batch_row`; workflow draft, submitted, approved, sent, reconciled, rejected; a payroll batch fills itself from the run's submitted payslips with an account), `payout_line` (one Flip transfer, named `<batch>-<nn>`, the idempotency key; Flip's account check: `bank_holder`, `inquiry_status`, `holder_mismatch`; button Cek rekening, flow `payout_line_check`), `payout_guard`; flows `payout_batch_send` (one line per row, every account checked with `flip.bank_account_inquiry` waiting for the answer, the owner's approval, then one `flip.create_disbursement` per line; Flip's refused accounts held), `payout_line_done` (Flip's callback closes the line, drafts a supplier line's payment, reconciles the batch), `payout_batch_rejected`; journal `gl_payout_line_post` (module accounting); see `docs/payouts.md` |
| `procurement` | contacts, catalogue (optional: outlets, currency, stock) | `purchase_request`, `purchase_order`, `goods_receipt`, `vendor_bill` (+ line models); 1.7: `supplier_rfq` (permintaan penawaran to several suppliers: WhatsApp links per supplier and the portal page `permintaan_penawaran`, print), `supplier_quotation` (stages by workflow; Pilih penawaran ini drafts the purchase order, marks the others not chosen and closes the RFQ, flow `supplier_quotation_awarded`), query report `perbandingan_penawaran` (per item and supplier, ranked per stock unit), `purchase_return` (goods back to the supplier of a goods receipt: stock out with reason `return_out`, FIFO layers taken and put back on cancel, the nota retur with its PPN off the bill it names and the supplier's payable, print `nota_retur`; see [docs/purchasing.md](docs/purchasing.md)): no approval in the module (a site adds its own threshold in `custom/purchase_order.rk`, contract 0007 §1), foreign-currency `*_fx` totals, print *Pesanan pembelian*, actions `make_po` and `receive`; import `opening_stock` (valued opening stock per outlet as a goods receipt from "Saldo awal"); flow `reorder_draft_po` (one draft purchase order per supplier and outlet for items below their reorder level, never submitted by the flow); 1.9: PPh 4(2) final withheld on a vendor bill (`pph42_amount`, rent 10%, object 28-403-01) on 2-1340, deposited with Kas dan bank lain-lain, query report `pph_dipotong` ([docs/taxes.md](docs/taxes.md)) |
| `stock` | contacts, catalogue, outlets | `recipe` (+ line), `stock_move`, `stock_balance`, `stock_transfer` (two steps), `stock_transfer_receipt`, `stock_count`, `stock_adjustment` (+ line models): moving-average cost, or FIFO per business or per item (`stock_setting`, `item_valuation`; layers `stock_layer` + `stock_layer_use` and the FIFO value of each move `stock_valuation`, kept by flow `stock_fifo_move`; the journals follow FIFO; see [docs/stock-valuation.md](docs/stock-valuation.md)), recipes, negative stock allowed and flagged; 1.8: move reason `return_out` (purchase returns); flows `stock_negative_alert` (notice to owner and head office, in the bell) and `stock_low_alert` (`stock_reorder`: one open row per balance below `item.reorder_level`, head office told once per episode) |
| `outlet_sales` | outlets, catalogue, stock | `outlet_sales` (+ line): daily sales per outlet, submit posts stock through the recipes (an item without one takes itself out), one sales source per outlet, PPN-in-sales and 0,5% final PPh per record; `outlet_takings` (+ line): daily takings per payment method against the POS; imports `moka_item_details`, `daily_form`, `pos_sales_file` (Juragan's template for any POS; `scripts/pos_export_to_template.py` turns the export of a POS without an import of its own, such as ESB, into it from a mapping file in `examples/pos-mappings`), `loyverse_receipts` (guessed headers), `takings_file`; Moka API (connector `moka`, poll per outlet): `moka_transaction` + `moka_sale_line` staged per transaction (outlet by `outlet.moka_outlet_id` or Moka name, item by SKU or name, unmapped lines mapped by head office), flow `moka_daily_sales` hourly makes one draft `outlet_sales` per outlet and past day |
| `consignment` | contacts, catalogue, outlets, stock, procurement | `consignment_settlement` (+ item): one live settlement per consignor and month (all outlets); flow `consignment_bill` keeps one `vendor_bill` per consignor and month (draft on submit, refilled from an amended settlement), `consignment_bill_cancelled` refuses to cancel a settlement whose bill is submitted. Goods come in through `goods_receipt`, go back through `stock_adjustment` reason `consignment_return` |
| `pipeline` | contacts (optional: invoicing) | `lead`, `deal`, `activity`, `web_inquiry` (what a visitor sends from the open page `kontak`, kernel contract 0109; flow `web_inquiry_on_create` matches a lead or customer by phone or makes a lead, adds an activity and tells the sales manager; a number that matches only a customer gets the customer link and the notice but no activity), flows `whatsapp_to_lead` and `morning_follow_up`. Needs rangka-os v0.5.0-alpha.37 or later |
| `online_order` | users, catalogue, outlets | `web_order` (+ `web_order_item`, `web_order_guard`): a buyer opens the outlet's public catalogue link without an account and sends an order for pickup or delivery; one flat delivery fee per outlet; prices from the item records; flows `web_order_on_create` and `web_order_on_update`. Needs rangka-os v0.5.0-alpha.37 or later. See [modules/online_order/README.md](modules/online_order/README.md) |
| `distribution` | contacts, catalogue, orders, invoicing, payments, procurement | `giro` (register of giro received); switches on salesman, route, price tier and credit fields of `customer`, `item`, `customer_order`, `sales_invoice`, `payment`; approvals on `customer_order` (credit hold, overdue, over the limit); flows for tier pricing, the customer's credit figures and giro; role `field_sales` |
| `delivery` | contacts, catalogue, outlets, stock, orders, invoicing | `delivery_note` and `sales_return` (+ lines; declared `stock:` blocks of contract 0021), `order_fulfilment` (ordered, delivered, returned, invoiced per order); invoices bill what was delivered; payment method "Potong retur" (`sales_return`), which a site that installs delivery adds in `custom/payment.rk` (see `examples/sites/demo-grosir`); 1.3: `ship_by`, courier, service, parcel weight, destination postal code and recipient phone on `delivery_note`, shown when module `shipping` is installed; 1.4: pick lists and packing (`pick_bin`, `pick_list` with lots by FEFO and lines by bin, button Susun daftar ambil, submit drafts one note per order with the picked lots; `packing_slip` with packages and weights onto the note and checked at its submit; prints `pick_list`, `packing_slip`; see [docs/pick-and-pack.md](docs/pick-and-pack.md)) |
| `shipping` | users, contacts, outlets, delivery 1.4 | `shipment` (one Biteship booking per submitted note sent by courier; its name is Biteship's `reference_id`), `shipping_origin` (sender per location), `shipment_guard`, `shipment_rate` (Pilihan kurir rows); print `shipment_label` (A5, waybill barcode); with connector `biteship`: flow `shipment_on_delivery_submitted` makes the shipment on submit, `shipment_on_create` one by hand (both Belum dipesan), buttons Cek ongkir (`shipment_rates_biteship`: `get_rates`, the rates as rows) and Pesan kurir (`shipment_book_biteship`: the pick must be one of the rates, `create_order` waiting for the answer: order id, waybill, price, status and `quoted_price` written back; rangka-os contract 0139), `shipment_courier_locked`, `shipment_cancel` (Minta batal, `cancel_order`), `shipment_on_delivery_cancelled` (a note with a live or delivered shipment cannot be cancelled), and `shipment_from_biteship_status` / `_price` / `_waybill` move the shipment from Biteship's confirmed webhooks (`shipment_apply_biteship`). 1.2: a note with a packing slip goes to Biteship as its packages (`shipment_parcels`). See [docs/shipping.md](docs/shipping.md) |
| `production` | catalogue, outlets, stock, workforce (optional: orders) | `bom` (multi-level, rolled-up standard cost, by-products), `work_order` (SPK), `production_batch` (expiry, yield, actual HPP; declared `stock:` with `cost: {consumed}`), `production_stage` (piece rates), `wage_sheet`; 1.4: `workstation` (hourly rate, capacity), `routing` (operations with setup and per-unit minutes) on the BOM and SPK, job cards on the batch (planned and actual minutes, operator, start and finish) whose cost at the workstation rates is in the HPP and booked on 5-1500 against 6-1990 (accounting 1.26), query report `beban_stasiun_kerja` ([docs/production-routing.md](docs/production-routing.md)) |
| `subscriptions` | contacts, catalogue, invoicing, payments, procurement | `subscription_plan`, `service_area`, `subscription` (own cycle: monthly, 3 months, yearly or N months prepaid; billed from the start date or on the 1st with a pro-rated first month; price and cycle change from the next period; status Aktif, Telat, Ditangguhkan, Berhenti computed from the oldest unpaid invoice), `subscription_extra` (once or every period), `subscription_bill` (one per period, made only by the scheduled flow `subscription_billing` with a draft sales invoice), `subscription_status_log`, `subscription_month` (collection rate, MRR), `field_collection` and `collector_deposit` (a collector's cash into draft cash payments, oldest invoices first); role `collector` (row scope). See [docs/subscriptions.md](docs/subscriptions.md) |
| `promotions` | catalogue (optional: outlets, pos, invoicing) | `promotion` (item promos: percent, rupiah off per unit, buy X get Y, by item or category; bill promos: percent with a cap, rupiah off, free gift, minimum spend; dates, days, hours, one outlet or all, priority; shared voucher code with a use limit or single-use coupons), `promo_code_batch` (makes coupons with `random_code()`), `promo_code`, `promotion_ledger` (append-only promo cost per sale, voucher and coupon uses), `promo_guard`; flows `promotion_apply` (every 5 minutes and on save or delete: live promos onto `item.promo*` for all outlets and `item.promo_o*` for one outlet), `promotion_on_sale` (window, code, voucher limit per promo, coupon use and gift checked again under the ledger lock, also for device sales; ledger rows), `promotion_on_sale_cancel`; with `pos` a sale takes item promos by itself and a bill promo at the counter's checkout (rangka-os contract 0069), with `invoicing` a percent promo is the default line discount; `scripts/gen_promotion_flows.py` writes the apply flows |
| `loyalty` | users, contacts (optional: outlets, pos, payments, accounting) | `member_tier` (Member, Silver, Gold: points per rupiah, multiplier, point value, redeem cap, member discount, expiry months; one base tier at Rp 0), `loyalty_account` (a member, one per WhatsApp number per org, linked to its customer; points, deposit, year's spend, tier figures, all flow-written), `loyalty_entry` and `deposit_entry` (append-only ledgers), `deposit_topup` (counter shift or desk), `deposit_refund` (approval above Rp 1.000.000), `points_adjustment`, `loyalty_mismatch`, `loyalty_guard`; flows `loyalty_on_sale` (member, points and deposit checked again under the member's lock, ledgers, tier up), `loyalty_on_sale_cancel`, `deposit_on_payment` (an invoice paid from the deposit), `points_expiry` (02:00, inactivity), `loyalty_yearly` (1 January review), `loyalty_check` (03:00, balances against the ledgers); with `pos` the counter's checkout takes a member, points and a deposit part (rangka-os contract 0069) and prints `pos_receipt_whatsapp` (wa.me link); accounting books the deposit as 2-1400 Uang muka pelanggan, points stay off the books |
| `accounting` | users (optional: every module that posts) | 1.25: accounts 3-1400 Surplus revaluasi aset tetap and 6-1960 Rugi revaluasi aset tetap, journals of asset movements and revaluations ([docs/fixed-assets.md](docs/fixed-assets.md)). 1.24: month-end foreign currency and deferrals: `fx_revaluation` (Revaluasi valas: open foreign invoices, bills and money held at the month-end Kurs against 4-9500, reversed on the 1st), an invoice or bill line's `defer_months` (2-1700 Pendapatan diterima di muka, 1-1600 Biaya dibayar di muka, one `deferral_schedule` per line) and `deferral_run` (Pengakuan bulanan, drafted on the 1st by `deferral_run_monthly`); see [docs/fx-and-deferrals.md](docs/fx-and-deferrals.md). 1.18: without Pengaturan pajak, cashier receipts and outlet sales book PPh final 0,5% and invoices do not, as before 1.15. 1.13: `tax_setting` (Pengaturan pajak: PPh final 0,5% of PP 55 on or off, booked on cashier receipts, outlet sales and regular invoices alike) and query report `pph_final_pp55`; see [docs/taxes.md](docs/taxes.md). 1.10: purchase returns (`gl_purchase_return_post`: stock out, Utang usaha and PPN masukan or Utang belum ditagih, the price difference on 5-1200; [docs/purchasing.md](docs/purchasing.md)). 1.9: the stock documents' journals book items valued FIFO at their FIFO value (`stock_valuation`, [docs/stock-valuation.md](docs/stock-valuation.md)). 1.8: `gl_entry` (append-only journal lines written by the posting flows of `scripts/gen_accounting_flows.py` when a document is submitted or cancelled; each line carries outlet, project, party and cost center), `opening_balance` (+ import `opening_balance_sheet`), `period_close` (Tutup buku), `financial_report` (laba rugi, neraca, arus kas; the profit and loss narrowed to an outlet, a project or a cost center with its subtree), `cost_center` (Pusat biaya, a tree of groups and leaves: the document's own, an invoice or bill line's, a worker's, else the cost center of the line's outlet (`cost_center.outlet`); query report `laba_rugi_pusat_biaya` whose totals are the company's profit and loss); see [docs/cost-centers.md](docs/cost-centers.md) |
| `fixed_assets` | users, accounting (optional: procurement, rental, outlets, projects) | `fixed_asset` (register document by source: vendor bill, old asset brought in, bought without a bill), `asset_book` (live register row written by flows: accumulated depreciation, month depreciated, state), `depreciation_run` (+ `depreciation_line`; straight-line per month with residual value, catch-up of missed months, last month takes the remainder), `asset_disposal` (sold or written off, gain or loss on one signed 4-9300), `asset_category` (useful life, residual percent, PMK 72/2023 fiscal group), `fixed_asset_setting` (capitalisation threshold, default Rp 1.000.000), `asset_bill_line` (the cost each bill line put in 1-2100, written by the bill's flow only), `asset_guard`; flows `fixed_assets_setup`, `depreciation_run_monthly` (drafts last month's run on the 1st, a person submits), `asset_from_vendor_bill` (a bill posted as Aset tetap drafts one asset per line); import `asset_list`, print `fixed_asset_register`; journals 6-1950 Beban penyusutan and 4-9300 in `scripts/gen_accounting_flows.py`. 1.2: declining balance (saldo menurun, PMK 72/2023 rates, per category or asset; the run flows written by `scripts/gen_depreciation_flows.py`), `asset_movement` (Pindah aset: to another outlet or cost center at book value, later depreciation booked there), `asset_revaluation` (Revaluasi aset: fair value, 3-1400 Surplus revaluasi aset tetap, 6-1960 Rugi revaluasi aset tetap); see [docs/fixed-assets.md](docs/fixed-assets.md) |
| `whatsapp_order` | contacts, catalogue, whatsapp (optional: outlets, pos, whatsapp_receipt) | `whatsapp_order` (+ `whatsapp_order_line`): an order a customer wrote on WhatsApp, as a draft priced from the items (Rangka Cloud reads the text, flow `whatsapp_order_intake` matches the lines in CEL: same name, part of the name, spelling skeleton; several candidates are a choice, none an unknown line kept as a note), confirmed by a person (work screen `pesanan_wa`; flow `whatsapp_order_on_update`: the customer, a draft `pos_sale` on the cashier's open shift, the reply `pesanan_diterima`); `whatsapp_inbound` (each message once by Meta's id), `whatsapp_order_guard` |

| App | Modules | Also |
| --- | --- | --- |
| `crm` | contacts, catalogue, pipeline, invoicing, outlets, users | Menu, dashboards `crm_overview` and `sales_overview`, process `lead_to_cash`, WhatsApp connector, home, onboarding |
| `fnb_cabang` | contacts, catalogue, outlets, users, stock, outlet_sales, procurement, payments, invoicing (no menu entry) | Multi-branch F&B back office: menu groups Penjualan outlet, Stok, Pembelian, Data induk; dashboards `fnb_overview` (home: net sales today and over the period, margin, net by outlet and by day, the "Stok minus" list for head office) and `stock_recap` (stock value by outlet, moves by reason, monthly sales and cost per outlet and in total); roles `head_office` and `outlet_staff`; onboarding (outlets, Moka outlets, raw-material unit) |
| `ritel_cabang` | contacts, catalogue, outlets, users, stock, outlet_sales, procurement, payments, consignment, invoicing (no menu entry), bank_statement (menu Bank) | Retail back office for a shop that keeps its POS (Jalur A): menu groups Penjualan toko, Stok, Pembelian, Titipan, Data induk; dashboards `ritel_overview` (home: net sales today and over the period, gross margin and net sales per branch, returns per day, short takings, negative stock), `ritel_stock` (stock value own vs consigned, best sellers, slow movers from `stock_balance.last_sale_date`, consigned goods sold) and `ritel_tax` (monthly turnover, 0,5% final PPh, PPN Digunggung); roles `head_office` and `outlet_staff`; onboarding (branches, Moka branches, other POS, PKP) |
| `grosir_distribusi` | contacts, catalogue, outlets, users, stock, orders, invoicing, payments, procurement, distribution, delivery, shipping, bank_statement | Sub-distributor back office: menu groups Penjualan, Pengiriman (pick lists, packing slips, courier shipments through Biteship), Gudang, Pembelian, Data induk; dashboards `grosir_overview` (home: sales, AR, overdue AR, orders waiting, sales and AR per salesman, giro not yet cleared, late customers) and `grosir_ar`; roles `sales_manager`, `finance_manager`, `head_office`, `field_sales`; site `demo-grosir` (three salesmen) |
| `produksi_pabrik` | contacts, catalogue, outlets, users, stock, workforce, production, procurement, payments, invoicing (no menu entry) | Small-factory back office: menu groups Produksi, Resep dan tarif, Stok, Pembelian, Data induk; dashboards `produksi_overview` (home: batches, good output, HPP, reject, HPP per product, recent batches against the standard, expiring batches, open SPK) and `produksi_upah` (weekly piece-rate wages per worker); roles `head_office`, `outlet_staff`; site `demo-produksi` (frozen food) |
| `langganan_jasa` | users, contacts, catalogue, invoicing, payments, procurement, subscriptions, bank_statement (menu Bank) | Subscription businesses (agency retainers, RT/RW net, licence resellers): menu groups Langganan, Penagihan lapangan, Pengaturan langganan; dashboards `langganan_ringkas` (home: MRR, billed this month, collection rate, arrears by age, isolir list) and `penagihan_saya` (collector); roles `finance_manager`, `collector`; site `demo-langganan` (RT/RW net) |
| `jasa_proyek` | contacts, catalogue, users, outlets, tax_id, currency, invoicing, quotation, orders, workforce, projects, payments, bank_statement, procurement, payroll, payouts, accounting, fixed_assets, coretax | Project-services quote-to-cash: menu groups Penjualan, Proyek, Tenaga kerja, Keuangan, Pembelian, Data induk; process `quote_to_cash`; dashboards `jasa_overview` (home: open, won and lost quotations, invoices issued, outstanding AR, overdue invoices, active projects) and `ar_aging` (outstanding by age bucket, by customer, overdue list); roles `sales_manager`, `finance_manager`, `purchasing_manager`, `project_admin`; onboarding (PKP, business line, number of PTs) |
| `karyawan_gaji` | users, workforce, outlets, attendance, payroll, reimbursement, leave, payouts (optional: shifts) | Staff and payroll for a business paying its own employees (no project, no client invoice): internal payroll runs, draft payslips from submitted attendance periods, expense claims and kasbon from the phone, salary transfer list (dashboard `transfer_gaji`), employee page `saya`; see `docs/payroll.md` and `docs/reimbursement.md` |
| `sdm_karyawan` | users, workforce, recruitment, onboarding, appraisal | Hiring and performance next to karyawan_gaji (rangka-apps#173): job openings with the public application form, applicant stages and hiring, onboarding checklists, appraisal cycles with weighted goals; dashboard `rekrutmen_ringkas` |
| `pesanan_whatsapp` | users, contacts, catalogue, outlets, pos, whatsapp, whatsapp_order | On top of kasir: work screen Pesanan dari WhatsApp (cashier, head office), menu Pesanan WhatsApp; needs connector `rangka_whatsapp` |
| `pesan_online` | users, catalogue, outlets, online_order | On top of kasir: menu Pesanan online (cashier, head office) with the orders from the public catalogue link; needs rangka-os v0.5.0-alpha.37 or later |

```
modules/<m>/module.rk               manifest: name, version, title, requires, optional, hooks
modules/<m>/models|roles|flows/     the module's metadata (roles only in modules/users/roles/)
modules/<m>/print/                  print formats (contract 0008; rendered by the kernel)
modules/<m>/imports/                spreadsheet imports (kind import, contract 0012); sample files in examples/fixtures/imports/
apps/<a>/app.rk, dashboards/        what a customer installs: modules, menu, dashboards, connectors, roles, home, onboarding
apps/<a>/processes/                 named stages for the process canvas (kind process, contract 0014; found by folder, not listed in app.rk)
examples/sites/<site>/              example installations: system.rk, features.rk, config.rk (+ letterhead.rk, letterheads/<org>.rk, themes/, layouts/)
examples/fixtures/<dir>/            their demo data (`demo-jasa` seeds the first PT, `demo-jasa-pelatihan` the second; see below)
scripts/                            validate.sh (both validators over every site), lib.sh (finds rangka-os and the kernel binary)
tests/day_one.py                    integration test against a live kernel (`python3 tests/day_one.py --site kopi-senja|demo-jasa|demo-fnb|demo-ritel`)
tests/month_one.py                  one business through a whole month, opening to period close (demo-sembako; kernel serve --today)
docs/kernel-hooks.md                what each hook the modules declare does in the kernel, and the table of kernel gaps
docs/permissions.md                 the permission matrix every model declares
docs/pick-and-pack.md               pick lists for several orders (lots by FEFO, lines by bin) and packing slips to Biteship
docs/qris-settlement.md             QRIS from the cashier's shift close to the bank statement (Pencairan QRIS)
docs/taxes.md                       PPh final (PP 55), withholding, PPN masukan and the monthly tax figures in the books
```

The kernel and both validators read `apps/` and the `modules/` folder next to it, so there is nothing to build. A
site's `config.apps` lists apps only; the kernel installs the modules each app names, and their `requires`.

### PPN

No rate is written in a module. `tax` in `config.rk` (`ppn_rate`, `dpp_ratio`, `pkp`; an org's `orgs.<id>.tax` is deep-merged
over the site's) reaches the models as the CEL global `tax` (`ppn_rate`, `dpp_num`, `dpp_den`, `pkp`). Every taxed document
(`quotation`, `sales_invoice`, `purchase_order`, `vendor_bill`) stores `tax_rate`, `dpp_num` and `dpp_den` at creation (no `dpp_ratio` text field: `string()` is not in the CEL function set of either validator; prints join `dpp_num`/`dpp_den`), so a
submitted document keeps its rate when the config changes later. Sales side `tax_rate` is `tax.pkp ? tax.ppn_rate : 0`; purchase side
`vendor.pkp ? tax.ppn_rate : 0` (`vendor.pkp`; `supplier_quotation` too, and the purchase order drafted from it copies its rate and factor). `ppn = round(dpp * dpp_num / dpp_den * tax_rate / 100)`; `tax_rate` 0 means no PPN. A `purchase_return` takes the rate and factor of the bill it reduces, and 0 without one (goods not billed carry no input PPN).

### The demo sites

- `kopi-senja`: the CRM demo (one org).
- `demo-kasir`: the cashier demo. Restaurant charges (rangka-apps#121): outlet `OUT-05` (Restoran Contoh Braga) charges 5% service
  on dine-in orders and 10% PBJT (a regional tax outside the price, so PPN is 0) and rounds the bill to the nearest Rp 100,
  so Rp 100.000 dine-in is Rp 115.500; `OUT-06` (Kafe Contoh Setiabudi) has none. Service books to 4-1300, PBJT to 2-1330,
  rounding to 4-9400; in a PKP shop (no PBJT) service and rounding are booked net of their share of the PPN inside the price. A bill can be split between people (`parties`, one `party` per payment; "Bayar terpisah" on the counter).
- `demo-jasa`: project services under one owner with **two fictional PTs** (`orgs:` in `config.rk`, contract 0010):
  `pt_contoh_inspeksi` (code `CIN`, PKP, numbers like `INV/CIN/26/0001`) and `cv_contoh_pelatihan` (code `CPL`, non-PKP,
  numbers like `KW-CPL-2611-001`). Each has its own `letterheads/<org>.rk`; `letterhead.rk` is the fallback. Seed each org
  with its own fixtures: `rangka seed --org pt_contoh_inspeksi --fixtures examples/fixtures/demo-jasa` and
  `rangka seed --org cv_contoh_pelatihan --fixtures examples/fixtures/demo-jasa-pelatihan`, then serve with `--org pt_contoh_inspeksi`
  (the owner switches orgs with `POST /auth/org`).
- `demo-fnb`: Tahu Contoh, one org (`tahu_contoh`, code `TCN`) with three outlets (head office, Dago, Braga), a letterhead
  and PO numbers like `PO/TCN/2611/001`. Outlet staff are members with `--outlets` (`tests/day_one.py` adds them with `rangka user add`).
- `demo-ritel`: Toko Contoh, a grocery shop with two branches (org `toko_contoh`, code `TKC`, non-PKP): Cibiru imports Moka and is the
  head office, Cileunyi sends Juragan's POS file template. 200 items (192 own with barcodes, 8 consigned from three home businesses),
  11 categories, carton packings, four suppliers. `examples/fixtures/demo-ritel/generate.py` writes the seed file and, for any end date,
  40 days of POS exports, opening stock, daily takings and a new item list (`python3 generate.py --out /tmp/ritel`); the test builds them
  for today, so the 30-day dashboards and the slow-mover list have data. `python3 tests/day_one.py --site demo-ritel --keep` leaves the
  server running with that month of data for a walkthrough.

- `demo-sembako`: CV Contoh Sembako Makmur (org `sembako_contoh`, code `CSM`, PKP), a grocery wholesaler with a warehouse and a shop:
  grosir_distribusi, kasir, karyawan_gaji, absen_karyawan and pembukuan on one site. Its fixtures hold masters only;
  `tests/month_one.py` runs November 2026 through it (rangka-os#330), a month of about Rp 390 juta turnover at a modest profit
  (Rp 3.577.010): opening balances (stock from "Saldo awal", an opening invoice and bill, the van with its depreciation,
  October's taxes owed, PP 55 set in Pengaturan pajak), purchases received and billed, four customer orders delivered (one by the
  salesman) and invoiced by finance from the order, the shop's cashier every working day in cash and QRIS (each day's QRIS
  settled net of its fee and matched on the statement), a transfer, a stock count and a write-off, the rent with PPh 4(2)
  withheld and deposited, electricity, a fixed asset on a bill, an expense claim, taxes and BPJS deposited (Kas dan bank
  lain-lain), attendance every working day (warehouse staff and the salesman too), the payroll from it, depreciation, the bank
  statement reconciled, the PPN recap and Coretax files, the trial balance, P&L and balance sheet, stock and aging against the
  books, then Tutup buku; in December November's PPh final is deposited. The kernel is restarted on each day with `serve --dev-open --today`, so every document carries its own date; every
  figure is worked out in the test from the documents. A kernel without `--today` skips it.

`python3 tests/day_one.py --site demo-jasa|demo-fnb|demo-ritel|kopi-senja` runs the integration test; `--only <text>` runs the
scenarios whose function name contains the text. `python3 tests/month_one.py [--keep]` runs the month (about a minute).

## Try it

Clone next to rangka-os and rangka-connectors, then run the kernel on it with a Postgres 16
database (`$URL`):

```bash
git clone git@github.com:rangka-os/rangka-os.git
git clone git@github.com:rangka-os/rangka-apps.git
git clone git@github.com:rangka-os/rangka-connectors.git
cd rangka-apps
K=../rangka-os/kernel/bin/rangka     # make -C ../rangka-os/kernel build
A="--apps apps --site examples/sites/kopi-senja --db $URL"
$K migrate $A && $K seed $A --fixtures examples/fixtures/kopi-senja && $K serve $A --addr 127.0.0.1:8080 --dev-open
```

Validate after any change (Python 3 with `pyyaml` and `jsonschema` for the reference validator, plus the Go binary;
`RANGKA_OS` points at the rangka-os checkout, found next to this repo by default; `PYTHON` picks the interpreter that has those packages):

```bash
scripts/validate.sh                      # both validators, every site in examples/sites; prints "0 errors"
scripts/validate.sh examples/sites/kopi-senja
```

Each problem prints as `file:line:col  level  code  path  message`, e.g.
`pipeline/models/deal.rk:15:9  error  unknown_model  fields/1/to  "custommer" … did you mean "customer"?`.

## Tests

`tests/day_one.py` starts a throwaway Postgres, migrates, seeds and serves one site on a free port, then walks its day-one scenarios over
the REST API (documents, hooks, approvals, prints, dashboards, roles, imports). It needs the same `RANGKA_OS` and Python as the validators.

```bash
RANGKA_OS=../rangka-os PYTHON=python3 scripts/validate.sh
python3 tests/day_one.py --site kopi-senja      # or demo-jasa, demo-fnb, demo-ritel; add --only <text> for one scenario, --strict to fail on gaps
```

Each check prints `OK`, `FAIL` or `GAP`; the last line reads `N ok · M gaps · K failed`. A `GAP` is a genuine kernel limitation no merged stream covers
(named with its owning stream in [docs/kernel-hooks.md](docs/kernel-hooks.md#kernel-gaps)); it does not fail the run.
Last run on rangka-os main 9c206b4: `kopi-senja` 70 ok, `demo-jasa` 595 ok · 3 gaps, `demo-fnb` 332 ok · 2 gaps, 0 failed.

## Kernel version

The modules need rangka-os `main` at 9c206b4 or later, which has merged S2 approvals, S3 prints, S7 imports, S8a money, S8c business hooks
([#15](https://github.com/rangka-os/rangka-os/pull/15)), S8d `org` and `tax` CEL globals ([#20](https://github.com/rangka-os/rangka-os/pull/20))
and S8e two-step stock transfers with `dpp`/`down_payment` ledger reads ([#24](https://github.com/rangka-os/rangka-os/pull/24)). Pending kernel
keys no longer live in sidecars: every model is one file. `bank_account` (invoicing) needs the CEL text methods `emvcoValid()`, `emvcoTag()`
and `replace()` (rangka-os#67, main at faa7262 or later): on an older kernel those rules cannot be evaluated and do not block, so an invalid QRIS
would be accepted. Hook behaviour: [docs/kernel-hooks.md](docs/kernel-hooks.md).
The open portal pages `katalog` (module `online_order`) and `kontak` (module `pipeline`) need rangka-os v0.5.0-alpha.37 or later (contract 0109); an older kernel refuses the page types at validate (`portal_type_unbuilt`).
Module `calendar_sync` 1.0.1 reads `settings.calendar_sync_setting` in its flows, which needs rangka-os main at abd6f336 or later (contract 0112 §6 at run time); an older kernel fails those flows, and with them the appointment submit and cancel.
CI (`.github/workflows/day-one.yml`) runs `scripts/validate.sh` and the three `day_one` sites against rangka-os `main` on every push and pull request.

## Data

Everything here is fictional: Kopi Senja, PT Contoh Inspeksi, CV Contoh Pelatihan, Tahu Contoh and Toko Contoh are made up, and the fixtures hold no real customer data.
Do not commit real customer, NPWP, bank or personal data to this repo.

## Writing an app

Files are `.rk`: strict YAML whose first line names its schema, so VS Code (Red Hat YAML extension) completes and
checks as you type — `.vscode/settings.json` in this repo sets that up.

```yaml
# yaml-language-server: $schema=https://rangka-os.github.io/rangka-os/schema/0.5/dashboard.json
name: crm_overview
label: {id: Ringkasan CRM, en: CRM overview}
cache: 5m
widgets:
  - name: pipeline
    type: number
    model: deal
    aggregate: sum
    field: value
    filter: stage != 'won' && stage != 'lost'   # CEL
    compact: true                               # Rp 51,1 jt
    span: 3
```

Rules worth knowing:

- **Quote what YAML could misread**: `"yes"`, `"no"`, `"on"`, phone numbers and codes with a leading zero, times like
  `"08:30"`, and `'${ENV}'` inside `{ }`. Unquoted, the validator refuses them.
- **Dependencies point one way**: a unit may link to its own models and to units it `requires`; models from an
  `optional` unit need `if: app_installed('<name>')`. `contacts` never links to `pipeline`.
- **Names are forever**: model and field names are `snake_case` and never renamed after release; companies add their
  own fields as `x_…` in a site's `custom/<model>.rk` overlay, never in these files.
- **Labels are Bahasa Indonesia first** (`label: {id: …, en: …}`); money is rupiah without decimals.
- **Backend needs are one line**: `realtime: true` on a model, `schedule:` on a flow, `queue:` on an action, `cache:` on
  a dashboard. The site's `system.rk` decides how they run.

The full format, CEL dialect and lifecycle are in
[rangka-os/docs/contracts.md](https://github.com/rangka-os/rangka-os/blob/main/docs/contracts.md) and the schemas in
[rangka-os/schema/0.5](https://github.com/rangka-os/rangka-os/tree/main/schema/0.5).

## Roadmap

POS (cashier, shifts, offline sales, QRIS), a general ledger (journals; receivables and payables are tracked on the parties today),
warehouses beyond outlets, HR basics; industry packs for F&B, clinics and services on top of the core apps.

## Contributing

New apps and fixes are welcome. A pull request must keep `rangka_validate.py` at 0 errors and include fixtures that
exercise new models. Write UI labels in Bahasa Indonesia (English optional) and keep money and stock logic in rules
and hooks, never in flows driven by an LLM.

## Licence

Elastic License 2.0 (ELv2), see `LICENSE`. Copyright 2026 Saga Tekno Studio. The code is public and free to
self-host, change and use in your own business. You may not offer it to others as a hosted or managed service;
partners who want to host Rangka for clients need a partner agreement with Saga. Rangka Cloud is the only
closed part. Contributions need a contributor agreement (to be published).
