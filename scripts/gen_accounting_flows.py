#!/usr/bin/env python3
"""Writes modules/accounting/flows/gl_*.rk and the account options of modules/accounting/models/gl_entry.rk.

    python3 scripts/gen_accounting_flows.py

One table (POSTINGS) says which lines a submitted document writes into gl_entry: an account and a signed amount
(+ debit, - credit) per line, each a CEL expression over the submitted record (`event`). Every document gets two
flows: gl_<model>_post on submit (one create step per line, skipped when the amount is 0) and gl_<model>_reverse on
cancel (the opposite of each post line the document wrote, on the same date). A flow has no loop, so the reverse flow
holds REVERSE_SLOTS create steps over the post lines it found. The lines of one document always add up to 0: the
amounts below are written so that they do (the test tests/day_one_accounting.py checks every voucher).
Cost centers (rangka-apps#166, docs/cost-centers.md): every line carries gl_entry.cost_center, the document's own
(`cc`) when it names one, else the cost center whose `outlet` is the document's outlet (`cc_outlet`, by default the
posting's `outlet`; found right after the period lock, so every posting flow takes its locks in the same order); a
reverse line copies the line it reverses. `splits` move the share of one posted line that belongs to a row with a
cost center of its own (an invoice or bill line, a worker's payslip): two lines on the same account per such row, out
of the document's cost center and into the row's, so the voucher still adds up to 0 and the line numbers above stay.
Do not edit the generated flows by hand: change this table and run the script again.
"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FLOWS = os.path.join(ROOT, "modules", "accounting", "flows")
MODEL = os.path.join(ROOT, "modules", "accounting", "models", "gl_entry.rk")
TRIAL = os.path.join(ROOT, "modules", "accounting", "reports", "neraca_saldo.rk")
# rangka-connectors#27: the month's export for Accurate and Jurnal reads the same chart
EXPORT_ACCOUNTS = os.path.join(ROOT, "modules", "accounting", "reports", "ekspor_akun.rk")
EXPORT_JOURNAL = os.path.join(ROOT, "modules", "accounting", "reports", "ekspor_jurnal_umum.rk")

# Bagan akun (SAK EMKM, codes in the style of Jurnal.id and Kledo). The stored value is the code without its dash
# (option values are [a-z0-9_]), 1-1100 -> '11100'. Reports sum by prefix: 1 aset (111/112 kas dan bank), 2
# liabilitas, 3 ekuitas, 4 pendapatan, 5 beban pokok, 61 beban operasional, 69 beban pajak.
ACCOUNTS = [
    ("1-1100", "Kas"), ("1-1150", "Kas outlet belum disetor"), ("1-1200", "Bank"),
    # QRIS and payment links through Rangka Cloud (module payments_hosted): what DOKU holds for the business, driven by
    # the gateway ledger only (gl_gateway_entry_post), so it always equals the ledger
    ("1-1250", "Saldo DOKU (belum cair)"),
    ("1-1300", "Piutang usaha"), ("1-1320", "Piutang retensi"), ("1-1330", "Piutang karyawan"), ("1-1340", "Piutang dana gaji klien"),
    # employee loans over a term, repaid from the slips (payroll 2.11, rangka-apps#173), apart from the kasbon on 1-1330
    ("1-1350", "Piutang pinjaman karyawan"),
    ("1-1400", "Persediaan"), ("1-1410", "Persediaan dalam perjalanan"), ("1-1420", "Barang dalam proses"),
    ("1-1500", "PPN masukan"), ("1-1510", "PPh 23 dibayar dimuka"),
    # rangka-apps#167: the part of a bill line paid for months to come (a year's rent or insurance), moved into the
    # expense month by month by Pengakuan bulanan (deferral_run)
    ("1-1600", "Biaya dibayar di muka"),
    ("1-2100", "Aset tetap"), ("1-2900", "Akumulasi penyusutan"),
    ("2-1100", "Utang usaha"), ("2-1150", "Utang belum ditagih"), ("2-1200", "PPN keluaran"),
    ("2-1300", "Utang PPh 23"), ("2-1310", "Utang PPh final"), ("2-1320", "Utang PPh 21"), ("2-1330", "Utang pajak restoran (PBJT)"),
    # PPh 4(2) final the business withheld from a vendor (rent of land or a building) and deposits by the 15th
    ("2-1340", "Utang PPh 4(2)"), ("2-1400", "Uang muka pelanggan"),
    # clearing account: money DOKU took for the business (a capture booked from the ledger) not yet matched to a sales
    # document; the capture's payment (gateway doku_hosted) debits it, a refund credits it back
    ("2-1450", "Dana DOKU belum dicocokkan"),
    ("2-1500", "Utang upah"),
    # expense claims of employees approved and not paid back yet (module reimbursement, rangka-apps#117)
    ("2-1510", "Utang reimburse karyawan"), ("2-1600", "Utang BPJS"),
    # rangka-apps#167: the part of an invoice line billed for months to come (a 12-month contract), moved into revenue
    # month by month by Pengakuan bulanan (deferral_run)
    ("2-1700", "Pendapatan diterima di muka"),
    ("2-1900", "Utang lain-lain"), ("2-2100", "Utang bank"),
    ("3-1100", "Modal disetor"),
    # the revaluation model of SAK (PSAK 16, module fixed_assets 1.2): an asset restated above its book value
    ("3-1400", "Surplus revaluasi aset tetap"), ("3-1900", "Ekuitas saldo awal"),
    ("4-1100", "Pendapatan usaha"), ("4-1200", "Retur penjualan"), ("4-1300", "Pendapatan service charge"), ("4-9100", "Pendapatan lain-lain"),
    ("4-9200", "Pendapatan denda dan ganti rugi sewa"),
    # signed: a gain on selling a fixed asset is a credit, a loss (or a write-off) a debit (module fixed_assets)
    ("4-9300", "Laba (rugi) pelepasan aset tetap"), ("4-9400", "Selisih pembulatan"),
    # rangka-apps#167: signed like 4-9300: the month-end revaluation of foreign-currency receivables, payables and money
    # (Revaluasi valas, fx_revaluation), a gain a credit and a loss a debit, reversed on the 1st of the next month
    ("4-9500", "Laba (rugi) selisih kurs belum terealisasi"),
    ("5-1100", "Harga pokok penjualan"), ("5-1200", "Selisih dan susut persediaan"), ("5-1300", "Upah langsung"),
    ("5-1400", "Biaya proyek"),
    # rangka-apps#171: operations of a production batch at the workstations' hourly rates (job cards), charged into cost
    # of revenue; the same amount leaves operating expenses through 6-1990 (applied, a credit), where the station's
    # electricity, rent, depreciation and upkeep were booked
    ("5-1500", "Biaya overhead pabrik"),
    ("6-1100", "Beban gaji kantor"), ("6-1200", "Biaya admin pembayaran"), ("6-1300", "Selisih kas"),
    ("6-1400", "Beban sewa"), ("6-1500", "Beban listrik, air, internet"), ("6-1600", "Beban transport dan kirim"),
    ("6-1700", "Beban pemasaran"), ("6-1800", "Beban perlengkapan dan perawatan"), ("6-1900", "Beban operasional lain"),
    ("6-1950", "Beban penyusutan"), ("6-1990", "Biaya overhead pabrik dibebankan"),
    # a revaluation below the book value beyond the asset's own surplus (module fixed_assets 1.2)
    ("6-1960", "Rugi revaluasi aset tetap"),
    ("6-9100", "Beban pajak"),
]



def vendor_types(code):
    """(Accurate accountType, Jurnal category) of an account, for the export (rangka-connectors#27): Accurate's enum is
    read from its OpenAPI spec (glaccount/save.do), Jurnal's categories are the ones Jurnal shows (jurnal/README.md)."""
    if code in ("1-1100", "1-1150", "1-1200"):
        return "CASH_BANK", "Kas & Bank"
    if code.startswith("1-13"):
        return "ACCOUNT_RECEIVABLE", "Akun Piutang"
    if code.startswith("1-14"):
        return "INVENTORY", "Persediaan"
    if code.startswith("1-1"):
        return "OTHER_CURRENT_ASSET", "Aktiva Lancar Lainnya"
    if code == "1-2900":
        return "ACCUMULATED_DEPRECIATION", "Depresiasi & Amortisasi"
    if code.startswith("1-2"):
        return "FIXED_ASSET", "Aktiva Tetap"
    if code in ("2-1100", "2-1150"):
        return "ACCOUNT_PAYABLE", "Akun Hutang"
    if code.startswith("2-1"):
        return "OTHER_CURRENT_LIABILITY", "Kewajiban Lancar Lainnya"
    if code.startswith("2-"):
        return "LONG_TERM_LIABILITY", "Kewajiban Jangka Panjang"
    if code.startswith("3-"):
        return "EQUITY", "Ekuitas"
    if code.startswith("4-9"):
        return "OTHER_INCOME", "Pendapatan Lainnya"
    if code.startswith("4-"):
        return "REVENUE", "Pendapatan"
    if code.startswith("5-"):
        return "COGS", "Harga Pokok Penjualan"
    if code.startswith("6-9"):
        return "OTHER_EXPENSE", "Beban Lainnya"
    return "EXPENSE", "Beban"


def write_values_line(path, prefix, line):
    """Replace the query line that starts with prefix (the chart a report reads) with line."""
    rep = open(path).read().split("\n")
    i = next(n for n, x in enumerate(rep) if x.startswith(prefix))
    rep[i] = line
    open(path, "w").write("\n".join(rep))


# the cost center an asset movement moves to: the one chosen, else the new outlet's (occ, found by cc_steps)
MOVE_TO_CC = "event.to_cost_center != null && event.to_cost_center != '' ? event.to_cost_center : (occ != null ? occ.name : '')"

LOCK = [
    "  - find_all: period_close",
    "    where: docstatus == 1",
    "    sort: -closed_until",
    "    limit: 1",
    "    as: locks",
]
LOCK_DATE = "locks.size() > 0 ? locks[0].closed_until : null"


def q(s):
    """A YAML double-quoted scalar."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


# Sum of the stock moves the document wrote (+ in, - out): the value the kernel took at the moving average.
MOVES = [
    "  - find_all: stock_move",
    "    where: voucher_type == event.model && voucher == event.name",
    "    as: moves",
]
NET = "moves.map(m, m.value).sum()"
MOVE_DATE = "moves.size() > 0 ? moves[0].posting_date : today()"
# rangka-apps#168: the moves of items valued FIFO have a stock_valuation row each (written by the stock module's flow
# stock_fifo_move inside the same submit or cancel), whose difference is the FIFO value minus the moving-average value.
# Adding the differences of the document's rows makes its stock lines FIFO for those items; a document without such
# items finds no rows and posts what it always did. A cancellation's rows undo the post's exactly, as its reversal
# journal does.
FIFO = [
    "  - find_all: stock_valuation",
    "    where: voucher_type == event.model && voucher == event.name",
    "    as: fifo",
]
FDIFF = "fifo.map(f, f.difference).sum()"
NET_F = f"({NET} + {FDIFF})"
# rangka-os contract 0141 (stock 1.9 declares valuation: on stock_valuation): the kernel writes cogs and cogs_total
# from those rows, so a sale's or delivery's cogs_total is already its FIFO cost and is booked as it is.
COGS_F = "event.cogs_total"

# A payment from a member's deposit (module loyalty) takes the money out of 2-1400 Uang muka pelanggan.
CASH = "event.method == 'cash' ? '11100' : (event.method == 'sales_return' ? '41200' : (event.method == 'deposit' ? '21400' : '11200'))"
# A payment through DOKU from Rangka Cloud (gateway doku_hosted) clears 2-1450 Dana DOKU belum dicocokkan, where the
# ledger booked its capture (gl_gateway_entry_post); the money itself is on 1-1250 until DOKU pays it out. The owner's
# own DOKU keys (gateway doku) settle to the bank account and stay on CASH.
DOKU_CASH = "event.gateway == 'doku_hosted' ? '21450' : (" + CASH + ")"
# The gateway ledger (gateway_entry, module payments_hosted): the day of a movement is DOKU's occurred_at in WIB (UTC+7,
# 25200 s), on purpose and whatever the site's time zone: DOKU closes its settlement day at midnight WIB, and a
# Pencairan DOKU's covers_until is that day as DOKU's settlement email names it, so the books use the same day boundary
# and a payout's expected (the ledger's sum for its WIB days) is exactly what 1-1250 holds for them. epoch() reads the
# stored time whatever its offset, timestamp() writes it back in UTC, so the shifted text starts with the WIB date. A row whose day is already closed (Tutup buku) is still DOKU's money, so its journal is
# dated the day after the lock instead of refused (an ISO date is midnight UTC to epoch(), + 86400 s is the next day).
GW_DAY = "g != null ? timestamp(epoch(g.occurred_at) + 25200).substring(0, 10) : today()"
# The gateway_entry kinds with a line on 1-1250 Saldo DOKU (gl_gateway_entry_post below). Flows gateway_payout_expected
# and gateway_payout_submit_guard (module payments_hosted) sum exactly these kinds for a payout's expected, and
# gateway_journal_backfill books exactly these, written as the same CEL list; check_gw_held() refuses to generate when
# one of them differs.
GW_HELD = ["capture", "refund", "fee", "chargeback", "adjustment"]
GW_HELD_CEL = "[" + ", ".join(f"'{k}'" for k in GW_HELD) + "]"
AFTER_LOCK = ("locks.size() > 0 && {d} <= locks[0].closed_until"
              " ? timestamp(epoch(locks[0].closed_until) + 86400).substring(0, 10) : {d}")
# What a vendor bill pays for (vendor_bill.posting, defaulted from its links; old bills without it follow the same
# order): a project's cost, goods already received into stock (only where the stock module is installed), a fixed
# asset (module fixed_assets: Aset tetap, one draft asset per line made by its flow asset_from_vendor_bill), else the
# expense account chosen.
BILL_KIND = ("(event.posting != null ? event.posting : (event.project != '' ? 'project'"
             " : ((event.goods_receipt != '' || event.purchase_order != '') && app_installed('stock') ? 'stock' : 'expense')))")
# An opening bill (month one, rangka-os#330: the balance of a bill of the old books) is owed against Ekuitas saldo awal.
BILL_DEBIT = ("(" + BILL_KIND + ") == 'project' ? '51400' : ((" + BILL_KIND + ") == 'stock' ? '21150'"
              " : ((" + BILL_KIND + ") == 'asset' ? '12100'"
              " : ((" + BILL_KIND + ") == 'opening' ? '31900'"
              " : (event.expense_account != null ? event.expense_account : '61900'))))")
# A business that is not PKP cannot credit input PPN: it is part of the cost (goods: HPP, as the receipt valued the
# stock without it; a fixed asset: its cost, shared over the assets of the bill by flow asset_from_vendor_bill).
BILL_PPN = "tax.pkp ? '11500' : ((" + BILL_KIND + ") == 'stock' ? '51100' : (" + BILL_DEBIT + "))"
# Potong retur: the credit note covers the return value plus its PPN; only the value is retur penjualan, the PPN
# reduces PPN keluaran, in the proportion of what this payment credits.
RETURN_VALUE = "round(event.amount * 1.0 * ret.return_value / ret.return_total)"
# A project expense on a vendor bill moves that bill's cost (its debit line 1, plus line 2 when that is the same
# account: PPN of a business that is not PKP) into the project, always at its full amount; the live expenses on one
# bill may not move more than the bill's cost (gl_entry rule bill_cost_left on BILL_LEFT, computed from the lines of the
# other expenses on the bill, whose reversals give their part back), so the result never depends on their order.
BILL_COST = "bl.amount + (bl2 != null && bl2.account == bl.account ? bl2.amount : 0)"
BILL_LEFT = "(" + BILL_COST + ") + prior.map(r, r.amount).sum() - event.amount"
MOVED = "event.vendor_bill != '' && bl != null ? event.amount : 0"
SALES_RETURN = "event.direction == 'receive' && event.method == 'sales_return' && event.sales_return != '' && ret != null && ret.return_total > 0"
CASH_TAKEN = "event.lines.filter(l, l.method == 'cash').map(l, l.received).sum()"
# The PPN inside a receipt's service charge and inside its rounding (pos_sale lines 2, 9 and 11): the same share of
# ppn_in_sales as the part's share of grand_total, rounded to the rupiah; 0 when the receipt carries no PPN.
PPN_OF_SERVICE = "(event.grand_total != 0 ? round(event.ppn_in_sales * event.service_charge * 1.0 / event.grand_total) : 0)"
PPN_OF_ROUNDING = "(event.grand_total != 0 ? round(event.ppn_in_sales * event.rounding * 1.0 / event.grand_total) : 0)"
# A device receipt on a shift head office already closed, paid before the drawer was counted (gl_pos_sale_post lines
# 12 to 14): settled on the close's date.
LATE = "(device.event && late != null && late.closed_at != null && event.sold_at <= late.closed_at)"
LATE_DATE = "late.close_date != null ? late.close_date : event.date"

# PPh final 0,5% of PP 55 (month one, rangka-os#330): the business's tax_setting says whether it pays it; when it does,
# every sale that books revenue books it (a cashier receipt, a day of outlet sales, a regular invoice), and when it
# says it does not, none does. A business without the record books as before accounting 1.15 (PP55_RETAIL): its
# cashier receipts and days of outlet sales book PPh final, its invoices do not, so an upgrade changes no live site's
# books until it saves Pengaturan pajak. The setting is read first (before the period lock), as the person who submits
# the sale (tax_setting grants read to every role that submits sales).
PP55_FIND = ["  - find: tax_setting", "    where: key == 'usaha'", "    as: pp55"]
PP55 = "(pp55 != null && pp55.pph_final_pp55)"
PP55_RETAIL = "(pp55 == null || pp55.pph_final_pp55)"
PPH_FINAL_INVOICE = "(" + PP55 + " && event.kind == 'regular' ? round((event.subtotal - event.discount_amount) * 5.0 / 1000) : 0)"
# A sales return (module delivery) gives back the PPh final its goods booked, on the return's own date (accounting
# 1.19): 0,5% of its value before PPN (return_value, the revenue the return takes back, so the share of the original
# sale's PPh final in proportion to the goods returned). It applies when the original sale booked PPh final: a live
# regular invoice of the return's order booked it (gl_sales_invoice_post line 8). An order not invoiced yet will be
# invoiced for everything delivered, the returned goods too (the Potong retur credits them), so then the business's
# setting decides, as it will for that invoice. An order invoiced without PPh final gives none back.
PPH_RETURN_FIND = [
    "  - find_all: sales_invoice",
    "    where: event.customer_order != '' && customer_order == event.customer_order && docstatus == 1 && kind == 'regular'",
    "    as: oinv",
    "  - find_all: gl_entry",
    "    where: voucher_type == 'sales_invoice' && entry == 'post' && line == '8' && voucher in oinv.map(i, i.name)",
    "    as: opph",
]
PPH_RETURN = "((opph.size() > 0 || (oinv.size() == 0 && " + PP55 + ")) ? round(event.return_value * 5.0 / 1000) : 0)"

# The share of an invoice's or bill's posted line that belongs to one of its rows: the line's amount in the proportion
# of the row's amount (the foreign-currency amount on a foreign-currency document, whose rupiah row amounts are not
# kept). Rounded per row; the two lines of a row cancel out, so the rounding never unbalances the voucher.
ROW_WEIGHT = "(event.currency != null && event.currency != '' && event.currency != 'IDR' ? {v}.amount_fx : {v}.amount)"


def row_share(amount, rows, v):
    w, total = ROW_WEIGHT.format(v=v), ROW_WEIGHT.format(v="y")
    W = f"{rows}.map(y, {total}).sum()"
    return f"(({W}) != 0 ? round(({amount}) * 1.0 * ({w}) / ({W})) : 0)"


def own_cc(e):
    """A row's own cost center, when it has one."""
    return f"{e} != null && {e} != ''"


PL = "({a}).startsWith('4') || ({a}).startsWith('5') || ({a}).startsWith('6')"
# rangka-apps#167: the signed change of a revaluation line's account: the rupiah value grows by adjustment on an asset
# (receivable, money) and on a liability (payable), which is a credit there
FX_ADJ = "l.kind == 'payable' ? 0 - l.adjustment : l.adjustment"
# the deferral account's side of a recognition line: revenue leaves 2-1700 (a debit), an expense leaves 1-1600 (a credit)
DEFER_RUN = "l.kind == 'revenue' ? l.amount : 0 - l.amount"

# model: label, date, outlet, project, party, cc (the document's cost center), cc_outlet (the outlet whose cost center
# applies when the document names none; default: outlet), extra steps (before the lock), after_lock
# steps, if, lines [(account, amount, {per-line overrides: outlet, project, party, cc, against, bill_left, date})],
# splits [dict(line: the posted line whose share moves, over: the rows, var, cc: the row's cost center, share: the
# row's part of the line's amount (default: by row amount), key: a row key for the line number, cond: when the line
# may move at all)].
# A posting started by a connector event instead of a submit (rangka-connectors#23: a Flip transfer reported done) sets
# on (the event), idempotency, voucher_type and voucher (CEL: the record the lines belong to, found by its extra steps),
# guard (CEL that every line also needs: the record found, not posted yet) and reverse=False (no cancel to reverse).
# on=None writes a flow without on:, run by another flow's run_flow step (contract 0117 §4). date_after_lock=True keeps
# the posting date in a variable `posting_on` set right after the period lock: `date`, or the day after the lock when
# `date` is on or before it (a record the business cannot refuse, such as a gateway's movement, is never lost to a lock).
POSTINGS = {
    "sales_invoice": dict(
        label="Jurnal faktur penjualan", date="event.posting_date", outlet="event.outlet", project="event.project",
        party="event.customer", cc="event.cost_center", extra=PP55_FIND,
        # Piutang (net bill), retensi and PPh 23 held by the customer, down payment taken back; against revenue
        # (a DP invoice: uang muka pelanggan, a retention invoice: piutang retensi, an opening invoice: Ekuitas saldo
        # awal, month one rangka-os#330) and PPN.
        lines=[("'11300'", "event.amount_due"),
               ("'11320'", "event.retention_amount"),
               ("'11510'", "event.pph23_amount"),
               ("'21400'", "event.down_payment"),
               ("event.kind == 'down_payment' ? '21400' : (event.kind == 'retention' ? '11320' : (event.kind == 'opening' ? '31900' : '41100'))",
                "0 - (event.subtotal - event.discount_amount)"),
               ("'21200'", "0 - event.ppn"),
               # PPh final 0,5% of PP 55 on the revenue of a regular invoice, when the business pays it (lines 7 and 8)
               ("'69100'", PPH_FINAL_INVOICE),
               ("'21310'", "0 - " + PPH_FINAL_INVOICE)],
        # rangka-apps#166: a line with its own cost center takes its share of the revenue (line 5, net of the header
        # discount); a down payment or retention invoice books no revenue, so nothing moves
        splits=[dict(line=5, over="event.items", var="l", cc="l.cost_center")],
        # rangka-apps#167: a line of a regular invoice billed for months to come (defer_months) takes its share of the
        # revenue (line 5's, net of the header discount) back out of 4-1100 into 2-1700 Pendapatan diterima di muka
        # (lines 9 and 10 per row), and gets its schedule; Pengakuan bulanan recognises it month by month.
        deferrals=dict(over="event.items", var="d", cond="event.kind == 'regular'", kind="revenue",
                       share="0 - " + row_share("0 - (event.subtotal - event.discount_amount)", "event.items", "d"),
                       account="'41100'", deferral_account="'21700'", keys=(9, 10), lines=(("'41100'", 1), ("'21700'", -1)))),
    "payment": dict(
        label="Jurnal pembayaran", date="event.payment_date", party="event.direction == 'receive' ? event.customer : event.vendor",
        extra=["  - find: sales_return", "    if: event.method == 'sales_return' && event.sales_return != ''",
               "    where: name == event.sales_return", "    as: ret"],
        # Receive: cash or bank (Potong retur: retur penjualan, its PPN off PPN keluaran) and the PPh 23 the customer
        # withheld, against piutang. Pay: utang usaha against cash or bank.
        lines=[("event.direction == 'receive' ? (" + DOKU_CASH + ") : '21100'",
                "event.direction == 'receive' ? (" + SALES_RETURN + " ? " + RETURN_VALUE + " : event.amount) : event.amount + event.withheld_total"),
               ("'21200'", SALES_RETURN + " ? event.amount - " + RETURN_VALUE + " : 0"),
               ("event.direction == 'receive' ? '11510' : '21300'",
                "event.direction == 'receive' ? event.withheld_total : 0 - event.withheld_total"),
               ("event.direction == 'receive' ? '11300' : (" + DOKU_CASH + ")",
                "0 - event.amount - event.withheld_total")]),
    "goods_receipt": dict(
        label="Jurnal terima barang", date="event.received_on",
        description="Saat penerimaan barang diajukan, nilainya otomatis masuk pembukuan: persediaan bertambah, dan utang belum ditagih ke pemasok tercatat.", outlet="event.outlet", party="event.vendor",
        cond="app_installed('stock')",
        # Stock in at the receipt value; payable not yet billed, or opening equity for the "Saldo awal" vendor.
        extra=["  - find: vendor", "    where: name == event.vendor", "    as: v"],
        lines=[("'11400'", "event.total_value"),
               ("v != null && v.vendor_name == 'Saldo awal' ? '31900' : '21150'", "0 - event.total_value")]),
    "vendor_bill": dict(
        label="Jurnal tagihan pemasok", date="event.bill_date", project="event.project", party="event.vendor",
        cc="event.cost_center",
        # Goods (received before): utang belum ditagih; a project's cost; else the expense account chosen.
        lines=[(BILL_DEBIT, "event.dpp"),
               (BILL_PPN, "event.ppn"),
               ("'21100'", "0 - event.amount_due"),
               ("'21300'", "0 - event.pph23_amount"),
               # PPh 4(2) withheld from the vendor (rent), owed to the state (line 5, procurement 1.9)
               ("'21340'", "0 - event.pph42_amount")],
        # rangka-apps#166: a line with its own cost center takes its share of an expense or project cost (line 1);
        # goods and fixed assets are balance-sheet lines and stay whole. Line 1 itself keeps the bill's whole cost, as a
        # project expense on the bill reads it.
        splits=[dict(line=1, over="event.items", var="l", cc="l.cost_center")],
        # rangka-apps#167: a line of a bill booked as an expense and paid for months to come (defer_months: a year's
        # rent or insurance) takes its share of the cost before PPN (line 1's) back out of the expense account into
        # 1-1600 Biaya dibayar di muka (lines 6 and 7 per row), and gets its schedule; Pengakuan bulanan expenses it
        # month by month. Line 1 itself keeps the bill's whole cost, as a project expense on the bill reads it.
        deferrals=dict(over="event.items", var="d", cond="(" + BILL_KIND + ") == 'expense'", kind="expense",
                       share=row_share("event.dpp", "event.items", "d"),
                       account=BILL_DEBIT, deferral_account="'11600'", keys=(6, 7), lines=(("'11600'", 1), (BILL_DEBIT, -1)))),
    "outlet_sales": dict(
        label="Jurnal penjualan outlet", date="event.date", outlet="event.outlet", extra=PP55_FIND,
        # Takings held at the outlet, revenue net of PPN, final PPh as tax expense, HPP out of stock.
        lines=[("'11150'", "event.net_total"),
               ("'41100'", "0 - (event.net_total - event.ppn_in_sales)"),
               ("'21200'", "0 - event.ppn_in_sales"),
               ("'69100'", PP55_RETAIL + " ? event.pph_final : 0"),
               ("'21310'", PP55_RETAIL + " ? 0 - event.pph_final : 0"),
               ("'51100'", COGS_F),
               ("'11400'", "0 - " + COGS_F)]),
    "pos_sale": dict(
        label="Jurnal transaksi kasir", date="event.date", outlet="event.outlet", extra=PP55_FIND,
        # module pos: one receipt, booked like a day of outlet_sales. Cash and QRIS both wait in Kas outlet belum
        # disetor until the takings (outlet_takings) move them to Kas or Bank; revenue net of PPN, final PPh, HPP.
        # The part paid from a member's deposit (module loyalty) comes out of 2-1400 Uang muka pelanggan (line 8, last,
        # so the earlier lines keep their numbers); PPN is on the whole sale, also the deposit part.
        # Restaurant charges (rangka-apps#121), lines 9 to 11 so the earlier lines keep their numbers: service charge is
        # revenue (4-1300), PBJT is owed to the region (2-1330), the rounding is 4-9400 (4-9300 is taken by asset disposals) (a gain when positive, a loss
        # when negative). Revenue 4-1100 is the net before charges, so the voucher still sums to 0:
        # grand_total = net + service + pbjt + rounding.
        # PPN of a PKP shop is inside every rupiah the customer pays, the rounding and a service charge included
        # (ppn_in_sales is on grand_total; a PBJT sale carries no PPN). Each revenue line is booked net of its own PPN
        # share (audit 2026-12-01 pos-rounding-up F1): 4-1300 and 4-9400 give up round(ppn_in_sales x their part of the
        # total) and 4-1100 takes the rest of the PPN, so 4-1100 + 4-1300 + 4-9400 = the sale's price net of PPN (Harga Jual) and 2-1200 is the
        # receipt's PPN. Without PPN (non-PKP, or PBJT) both shares are 0 and the lines are as before.
        lines=[("'11150'", "event.grand_total - event.deposit_used"),
               ("'41100'", "0 - (event.net_before_charges - (event.ppn_in_sales - " + PPN_OF_SERVICE + " - " + PPN_OF_ROUNDING + "))"),
               ("'21200'", "0 - event.ppn_in_sales"),
               ("'69100'", PP55_RETAIL + " ? event.pph_final : 0"),
               ("'21310'", PP55_RETAIL + " ? 0 - event.pph_final : 0"),
               ("'51100'", COGS_F),
               ("'11400'", "0 - " + COGS_F),
               ("'21400'", "event.deposit_used", {"party": "event.member"}),
               ("'41300'", "0 - (event.service_charge - " + PPN_OF_SERVICE + ")"),
               ("'21330'", "0 - event.pbjt"),
               ("'49400'", "0 - (event.rounding - " + PPN_OF_ROUNDING + ")"),
               # A late receipt (rangka-os contract 0058 §10, t_d7335f28): a paired device's sale that reaches the kernel
               # after head office closed its shift. The close never read it (flow pos_sale_on_submit leaves a closed
               # shift's sales totals as counted), so its cash and QRIS sit in 1-1150. When the sale was paid before the
               # count (sold_at <= the shift's closed_at, written by pos_shift_close_on_submit), the counted drawer held
               # its cash and the close booked it as a surplus in 6-1300: lines 12 to 14 post the settlement the close
               # would have made (the cash takes that surplus back, the QRIS goes to Bank, 1-1150 is cleared), dated on
               # the close's own date so the surplus and its take-back fall in the same day and month. A sale paid after
               # the count was not in the counted drawer: it posts no settlement, its money stays in 1-1150 and head
               # office gets an exception (pos_sale rule sold_after_count). A shift closed before closed_at existed
               # (closed_at null) settles nothing, as before. A void reverses these lines with the rest
               # (gl_pos_sale_reverse), on the same date. A shift head office reopened is open again, so a sale on it is
               # not late. The find runs after the period lock (lock order period_close, then pos_shift, as the close
               # and flow pos_sale_on_submit take them) and has no `if`: a skipped find leaves its name undeclared.
               ("'61300'", LATE + " ? event.cash_amount : 0", {"date": LATE_DATE}),
               ("'11200'", LATE + " ? event.qris_amount : 0", {"date": LATE_DATE}),
               ("'11150'", LATE + " ? 0 - (event.cash_amount + event.qris_amount) : 0", {"date": LATE_DATE})],
        after_lock=["  - find: pos_shift", "    where: name == event.shift && state != 'open'", "    as: late"],
        # a reopen of the shift reverses lines 12 to 14 of its settled late receipts (gl_pos_shift_close_reverse), so
        # a void afterwards reverses only the lines still standing
        partial_reverse=True),
    "pos_shift_close": dict(
        label="Jurnal tutup sesi kasir", date="event.close_date", outlet="event.outlet",
        # Closing the shift settles what its receipts held in Kas outlet belum disetor: the cash counted (less the float,
        # which stays in the drawer) goes to Kas, the QRIS to Bank (settled by the provider; a QRIS MDR is not taken
        # here), and the counted difference is Selisih kas (more cash a gain, less a loss). Outlets on the cashier take
        # no outlet_takings (rule there), so the difference is booked once (audit kasir H1).
        # Deposit top-ups taken on the shift (module loyalty) waited in 11150 like the receipts and settle with them.
        lines=[("'11100'", "event.counted_cash - event.opening_cash"),
               ("'11200'", "event.qris_total + event.topup_qris_total"),
               ("'11150'", "0 - (event.cash_total + event.qris_total + event.topup_cash_total + event.topup_qris_total)"),
               ("'61300'", "0 - event.cash_difference")],
        # Head office cancels the close to reopen the shift (t_d7335f28): the late receipts the close's count held were
        # settled by their own journal on the close's date (gl_pos_sale_post lines 12 to 14). The reopened shift takes
        # them into its sales totals (flow pos_shift_close_on_cancel), so the next close settles them with the rest on
        # its own date; their settlement lines are reversed here, on the date they were posted, next to the reversal of
        # the close's surplus they took back. Without this a re-close on a later day would leave the take-back on the
        # first close's day and the surplus on the second's.
        # The shift is read first so the locks run period_close, pos_shift, pos_late_sale, as a void takes them.
        reverse_extra=[
            "  - find: pos_shift",
            "    where: name == event.shift",
            "    as: reopened",
            "  - find_all: pos_late_sale",
            "    where: shift == event.shift && kind == 'settled' && !voided",
            "    as: lates",
            "  - find_all: gl_entry",
            "    where: voucher_type == 'pos_sale' && entry == 'post' && (line == '12' || line == '13' || line == '14') && voucher in lates.map(x, x.sale)",
            "    as: settled",
            "  - for_each: settled",
            "    as: p",
            "    do:",
            "      - create: gl_entry",
            "        set:",
            "          posting_date: p.posting_date",
            "          account: p.account",
            "          amount: 0 - p.amount",
            "          voucher_type: p.voucher_type",
            "          voucher: p.voucher",
            "          entry: \"'reverse'\"",
            "          line: p.line",
            "          reverses: p.name",
            "          outlet: p.outlet",
            "          project: p.project",
            "          party: p.party",
            "          against: p.against",
            "          cost_center: p.cost_center",
            "          lock_date: " + q(LOCK_DATE)]),
    "outlet_takings": dict(
        label="Jurnal setoran outlet", date="event.date", outlet="event.outlet",
        # Cash and non-cash received, the payment fees, against the takings held; the difference is selisih kas.
        lines=[("'11100'", CASH_TAKEN),
               ("'11200'", "event.received_total - (" + CASH_TAKEN + ")"),
               ("'61200'", "event.fee_total"),
               ("'11150'", "0 - event.expected_total"),
               ("'61300'", "0 - event.difference_total")]),
    "qris_settlement": dict(
        label="Jurnal pencairan QRIS", date="event.settlement_date",
        # module bank_statement 1.3: the acquirer credits a cashier's QRIS net of its fee (MDR); the shift close booked the
        # QRIS to Bank at its full amount, so the settlement books the fee out of Bank (Biaya admin pembayaran).
        lines=[("'61200'", "event.mdr"), ("'11200'", "0 - event.mdr")],
        # bank_statement 1.4: a late device receipt paid after its shift's count (pos_late_sale kind after_count) left
        # its QRIS in 1-1150 Kas outlet belum disetor; the acquirer credited it with this settlement, so it moves to
        # Bank here, per receipt and on its outlet (lines '3-<row>' and '4-<row>'). A late receipt paid before the
        # count booked its QRIS to Bank itself (gl_pos_sale_post line 13): only its fee is in mdr.
        row_lines=dict(over="event.late_sales", var="l",
                       lines=[("'11200'", "l.kind == 'after_count' ? l.qris_total : 0", {"outlet": "l.outlet"}),
                              ("'11150'", "l.kind == 'after_count' ? 0 - l.qris_total : 0", {"outlet": "l.outlet"})])),
    "timesheet": dict(
        label="Jurnal upah proyek", date="event.work_date", project="event.project", cc="event.cost_center",
        lines=[("'51300'", "event.cost_amount"), ("'21500'", "0 - event.cost_amount")]),
    "project_expense": dict(
        label="Jurnal biaya proyek", date="event.expense_date", project="event.project", party="event.vendor",
        cc="event.cost_center",
        # Paid from cash. When it points at a vendor bill (always one without a project), the project_ledger counts the
        # expense at its full amount, so the cost moves into the project: out of the account the bill debited (without a
        # project tag), never more than what is left of the bill's cost (BILL_LEFT, refused above it). A bill from before
        # the accounting module has no journal: the whole expense counts as paid in cash.
        extra=["  - find: gl_entry", "    if: event.vendor_bill != ''",
               "    where: voucher_type == 'vendor_bill' && voucher == event.vendor_bill && entry == 'post' && line == '1'",
               "    as: bl",
               "  - find: gl_entry", "    if: event.vendor_bill != ''",
               "    where: voucher_type == 'vendor_bill' && voucher == event.vendor_bill && entry == 'post' && line == '2'",
               "    as: bl2",
               "  - find_all: gl_entry", "    if: event.vendor_bill != ''",
               "    where: against == event.vendor_bill && voucher_type == 'project_expense'",
               "    as: prior"],
        lines=[("'51400'", "event.amount"),
               ("bl != null ? bl.account : '61900'", "0 - (" + MOVED + ")", {"project": "''", "cc": "bl != null ? bl.cost_center : ''", "against": "event.vendor_bill", "bill_left": BILL_LEFT}),
               ("'11100'", "0 - (event.amount - (" + MOVED + "))")]),
    "delivery_note": dict(
        label="Jurnal surat jalan", date="event.delivery_date", outlet="event.outlet", party="event.customer",
        lines=[("'51100'", COGS_F), ("'11400'", "0 - " + COGS_F)]),
    "sales_return": dict(
        label="Jurnal retur penjualan (stok)", date=MOVE_DATE, outlet="event.outlet", party="event.customer",
        extra=PP55_FIND + PPH_RETURN_FIND + MOVES + FIFO,
        # The goods come back into stock at the cost they left at; the PPh final of PP 55 their sale booked comes back
        # (lines 3 and 4, accounting 1.19). The revenue and PPN come back with the Potong retur payment.
        lines=[("'11400'", NET_F), ("'51100'", "0 - " + NET_F),
               ("'21310'", PPH_RETURN), ("'69100'", "0 - " + PPH_RETURN)]),
    "purchase_return": dict(
        label="Jurnal retur pembelian", date="event.return_date", outlet="event.outlet", party="event.vendor",
        cc="event.cost_center", extra=MOVES + FIFO,
        description="Saat retur pembelian diajukan, barangnya keluar dari persediaan dan utang ke pemasok berkurang: utang usaha bila sudah ditagih, utang belum ditagih bila belum.",
        # module procurement (rangka-apps#170): the goods leave Persediaan at their stock value (FIFO for items valued
        # FIFO). What the nota retur applies to a bill (amount, value and PPN) comes off Utang usaha and its PPN off PPN
        # masukan (a business that is not PKP booked that PPN into HPP, as the bill did); goods not yet billed come off
        # Utang belum ditagih at their value (no PPN). The purchase price returned less the stock value is Selisih
        # persediaan 5-1200 (a gain when the supplier takes them back for more than they stand in stock at).
        lines=[("'11400'", NET_F),
               ("'21100'", "event.amount"),
               ("tax.pkp ? '11500' : '51100'", "0 - event.ppn"),
               ("'21150'", "event.return_total - event.amount"),
               ("'51200'", "0 - (" + NET_F + " + event.return_total - event.ppn)")]),
    "outlet_return": dict(
        label="Jurnal retur ke stok", date=MOVE_DATE, outlet="event.outlet", extra=MOVES + FIFO,
        # Goods a cashier refund put back on the shelf (contract 0022): the cost the sale's journal took out of stock
        # into HPP comes back, at the value of the return's stock moves (the sale's cost), so the books keep Persediaan
        # equal to the stock value and HPP counts a unit sold again only once (audit stock-returns r2 F1).
        lines=[("'11400'", NET_F), ("'51100'", "0 - " + NET_F)]),
    "stock_adjustment": dict(
        label="Jurnal penyesuaian stok", date=MOVE_DATE, outlet="event.outlet", extra=MOVES + FIFO,
        lines=[("'11400'", NET_F), ("event.reason == 'consignment_return' ? '21150' : '51200'", "0 - " + NET_F)]),
    "stock_count": dict(
        label="Jurnal opname", date=MOVE_DATE, outlet="event.outlet", extra=MOVES + FIFO,
        lines=[("'11400'", NET_F), ("'51200'", "0 - " + NET_F)]),
    "stock_transfer": dict(
        label="Jurnal transfer keluar", date=MOVE_DATE, outlet="event.from_outlet", extra=MOVES + FIFO,
        lines=[("'11400'", NET_F), ("'11410'", "0 - " + NET_F)]),
    "stock_transfer_receipt": dict(
        label="Jurnal transfer masuk", date=MOVE_DATE, outlet="event.outlet", extra=MOVES + FIFO,
        lines=[("'11400'", NET_F), ("'11410'", "0 - " + NET_F)]),
    "production_batch": dict(
        label="Jurnal produksi", date="event.production_date", outlet="event.outlet", extra=MOVES + FIFO,
        # Outputs take in what the materials took out (contract 0021 consumed), so stock nets to 0 unless nothing
        # came out. Piece-rate wages are labour owed. rangka-apps#171: the job cards' operation cost (actual hours x the
        # workstation's rate) is applied factory overhead: into cost of revenue (5-1500), out of the operating expenses
        # that carried the stations' running costs (6-1990); 0 for a batch without job cards, so no line.
        lines=[("'11400'", NET_F), ("'51200'", "0 - " + NET_F),
               ("'51300'", "event.labour_cost"), ("'21500'", "0 - event.labour_cost"),
               ("'51500'", "event.operation_cost"), ("'61990'", "0 - event.operation_cost")]),
    "payroll_close": dict(
        label="Jurnal gaji periode", date="event.period_to", project="event.project", party="event.customer",
        cc="event.cost_center", cc_outlet="event.outlet",
        extra=["  - find_all: payslip", "    where: payroll_run == event.payroll_run && docstatus == 1", "    sort: name",
               "    as: slips"],
        # The attendance (timesheet) already booked its cost to Upah langsung against Utang upah. Closing the payroll
        # adds the rest of the employer's cost (extra_cost: BPJS of the employer, allowances, THR; negative in fee_only,
        # where the client funds the wages and the attendance cost leaves the project), turns the accrued wages into
        # net pay owed, and books PPh 21, BPJS of both sides and deductions (kasbon) repaid. In fee_only the client owes
        # the whole employer cost. Balances because employer cost = cash gross + employer BPJS and net pay = cash gross -
        # employee BPJS - PPh 21 - other deductions (plans/akuntansi-dasar.md, payroll session 7 Nov). Expense claims paid
        # with the salary (rangka-apps#117) are inside net pay but are no wage: they settle Utang reimburse karyawan,
        # which the approved claim credited (expense_claim below), so the extra net pay is debited there.
        # month one (rangka-os#330): the run's wage_account: a business's own staff are Beban gaji kantor (6-1100);
        # workers for a client, and closes from before the field, Upah langsung (5-1300).
        lines=[("event.wage_account == '61100' ? '61100' : '51300'", "event.extra_cost"),
               ("'21500'", "event.total_timesheet_cost - event.total_net_pay"),
               ("'21320'", "0 - event.total_pph21"),
               ("'21600'", "0 - (event.total_employer_bpjs + event.total_employee_bpjs)"),
               ("'11330'", "0 - event.total_other_deduction"),
               ("'11340'", "event.billing_mode == 'fee_only' ? event.total_employer_cost : 0"),
               ("'21510'", "event.total_reimbursement"),
               # payroll 2.11 (rangka-apps#173): employee loan installments repaid from the wages, inside the deductions
               # of net pay like the kasbon; a close of before 2.11 has none
               ("'11350'", "0 - event.total_loan_deduction")],
        # rangka-apps#166: a worker whose payroll profile names a cost center takes their slip's part of line 1 there:
        # the employer cost the attendance did not book (fee only: the attendance cost taken back). The parts of the
        # submitted slips add up to line 1 exactly.
        splits=[dict(line=1, over="slips", var="s", cc="s.cost_center", key="s.name",
                     share="event.billing_mode == 'fee_only' ? 0 - s.timesheet_cost : s.employer_cost - s.timesheet_cost")]),
    "cash_advance": dict(
        label="Jurnal kasbon", date="event.advance_date",
        # Kasbon given to a worker: a receivable, repaid from wages by the payroll close (Cr 11330 there).
        lines=[("'11330'", "event.amount"),
               ("event.method == 'cash' ? '11100' : '11200'", "0 - event.amount")]),
    "employee_loan": dict(
        label="Jurnal pinjaman karyawan", date="event.loan_date",
        description="Saat pinjaman karyawan diajukan, uangnya keluar dari kas atau bank dan menjadi piutang pinjaman karyawan sampai lunas dipotong dari gaji.",
        # payroll 2.11 (rangka-apps#173): a loan paid out is a receivable, repaid from wages by the payroll close (Cr
        # 11350 there).
        lines=[("'11350'", "event.amount"),
               ("event.method == 'cash' ? '11100' : '11200'", "0 - event.amount")]),
    "expense_claim": dict(
        label="Jurnal klaim biaya", date="event.claim_date", outlet="event.outlet", project="event.project",
        cc="event.cost_center",
        description="Saat klaim biaya karyawan disetujui, biayanya masuk beban dan perusahaan berutang ke karyawan sampai dibayar.",
        # module reimbursement (rangka-apps#117): an approved claim is the business's expense, on the account of its
        # category, owed to the employee until it is paid back in cash or bank (claim_payment) or with the salary
        # (payroll close, Dr 21510 above).
        lines=[("event.expense_account", "event.amount"),
               ("'21510'", "0 - event.amount")]),
    "claim_payment": dict(
        label="Jurnal pembayaran klaim", date="event.payment_date", outlet="event.outlet",
        # module reimbursement: an approved claim paid back from cash or bank settles what was owed to the employee.
        lines=[("'21510'", "event.amount"),
               ("event.method == 'cash' ? '11100' : '11200'", "0 - event.amount")]),
    "payout_line": dict(
        label="Jurnal transfer keluar Flip", on="flip.disbursement_done", cond="event.paid_out == true",
        idempotency="string(event.payout_ref) + ':gl'",
        description="Saat Flip mengabarkan transfer gaji atau pemasok diterima, uangnya keluar dari bank di pembukuan: utang gaji berkurang, dan biaya transfer Flip masuk beban.",
        extra=["  - find: payout_line", "    where: \"event.external_id != null && name == event.external_id\"", "    as: l",
               "  - find_all: gl_entry",
               "    where: \"l != null && voucher_type == 'payout_line' && voucher == l.name && entry == 'post'\"", "    as: booked"],
        voucher_type="'payout_line'", voucher="l.name", guard="l != null && size(booked) == 0",
        date=("event.done_at != null && event.done_at.matches('^[0-9]{4}-[0-9]{2}-[0-9]{2}') && !event.done_at.startsWith('0000')"
              " ? event.done_at.substring(0, 10) : today()"),
        party="l.kind == 'supplier' ? l.vendor : l.worker", cc="l.cost_center", reverse=False,
        # module payouts: Flip pays from the business's Flip deposit, kept on 1-1200 Bank (a top-up from the bank account
        # moves money within 1-1200). A payroll line pays the net pay the payroll close credited to 2-1500 Utang upah; a
        # supplier line's Utang usaha is cleared by the payment it drafts (submitted by finance, gl_payment_post), so only
        # its fee is booked here. Flip's fee for every paid line is Biaya admin pembayaran. A cancelled transfer moves no
        # money (amount and fee are back in the deposit) and books nothing.
        lines=[("'21500'", "l.kind == 'payroll' ? l.amount : 0"),
               ("'61200'", "event.fee != null ? event.fee : 0"),
               ("'11200'", "0 - ((l.kind == 'payroll' ? l.amount : 0) + (event.fee != null ? event.fee : 0))")]),
    "gateway_entry": dict(
        label="Jurnal buku besar DOKU",
        description="Saat DOKU mencatat uang masuk, refund, chargeback, biaya atau penyesuaian di buku besar gateway, saldo DOKU di pembukuan ikut berubah: uang masuk menunggu dicocokkan dengan fakturnya, biaya dan penyesuaian masuk beban. Pencairan ke rekening dibukukan dari Pencairan DOKU.",
        # module payments_hosted (rangka-os contract 0063 §5): 1-1250 Saldo DOKU is driven by the gateway ledger only,
        # so it always equals the ledger, whatever happens to the documents (a capture's payment is a draft, none is made
        # for a cashier receipt or an unknown invoice, a refund only tells the owner). A gateway_entry is written by a
        # flow (gateway_entry_from_doku_hosted, from DOKU's signed event) and a flow's writes start no record flows, so
        # this one has no on: that flow runs it (run_flow) right after the row, in the same transaction; its event is
        # the row's name and the row itself is read back, so a run by hand can only book a real row, once.
        # A capture: Dr 1-1250, Cr 2-1450 Dana DOKU belum dicocokkan (cleared by the payment, DOKU_CASH). A refund or a
        # chargeback: the other way (the money left the DOKU balance; 2-1450 waits for the owner to record the return,
        # both tell the owner). A fee: Dr 6-1200 Biaya admin pembayaran, Cr 1-1250. An adjustment, either sign: 1-1250
        # against 6-1200 (a positive one, DOKU giving money back, reduces the fee expense; the owner is told the note).
        # payout and payout_returned post nothing, deliberately: the money moving to the bank is booked by the
        # Pencairan DOKU document (gateway_payout, below), which the owner confirms, since DOKU sends no payout
        # notification; posting a payout row too would take it off 1-1250 twice. GW_HELD (the kinds with a line on
        # 1-1250) is what a payout's expected sums, checked against the payments_hosted flows by check_gw_held().
        # Dated on DOKU's day in WIB, after the lock when it is closed. The guard holds g != null first, so the lines
        # read g only when the row was found.
        on=None, reverse=False,
        extra=["  - find: gateway_entry", "    where: name == event.name", "    as: g",
               "  - find_all: gl_entry",
               "    where: \"g != null && voucher_type == 'gateway_entry' && voucher == g.name && entry == 'post'\"", "    as: booked"],
        voucher_type="'gateway_entry'", voucher="g.name", guard="g != null && g.gateway == 'doku_hosted' && size(booked) == 0",
        date=GW_DAY, date_after_lock=True, party="g.external_id",
        date_note=["DOKU's day in WIB (+25200 s), not the site's time zone: DOKU settles by the WIB day and a payout's",
                   "covers_until is that day, so 1-1250 must hold each row on the same day the payout counts it."],
        lines=[("'11250'", f"g.kind in {GW_HELD_CEL} ? g.amount : 0"),
               ("'21450'", "g.kind in ['capture', 'refund', 'chargeback'] ? 0 - g.amount : 0"),
               ("'61200'", "g.kind in ['fee', 'adjustment'] ? 0 - g.amount : 0")]),
    "gateway_payout": dict(
        label="Jurnal pencairan DOKU", date="event.received_on", cond="app_installed('payments_hosted')",
        description="Saat pemilik mengonfirmasi pencairan DOKU yang masuk ke rekening, saldo DOKU pindah ke bank, dan selisih dengan perkiraan masuk biaya admin pembayaran.",
        # module payments_hosted (Pencairan DOKU): the owner confirms the money DOKU paid into the bank. expected is the
        # ledger's sum for the days the payout covers (flow gateway_payout_expected), which is what 1-1250 holds for
        # them, so it leaves 1-1250 whole; received is Bank; the difference is DOKU's real fee against Rangka Cloud's
        # estimate on 6-1200 (a debit when DOKU paid less). Overlapping or stale payouts are refused before this runs
        # (gateway_payout_submit_guard, same submit). Cancel reverses.
        lines=[("'11200'", "event.received"),
               ("'11250'", "0 - event.expected"),
               ("'61200'", "event.expected - event.received")]),
    "rental_booking": dict(
        label="Jurnal deposit sewa", date="event.booking_date", party="event.customer",
        # The deposit received when the booking is made is the customer's money held (uang muka pelanggan), not revenue.
        lines=[("event.deposit_method == 'cash' ? '11100' : '11200'", "event.deposit"),
               ("'21400'", "0 - event.deposit")]),
    "rental_return": dict(
        label="Jurnal pengembalian deposit sewa", date="event.return_date", party="event.customer",
        # The deposit held comes out: the late fee and damage it covers are other income, the rest is paid back.
        # What it does not cover is a draft invoice (flow rental_return_on_submit), journaled when it is submitted.
        lines=[("'21400'", "event.deposit"),
               ("'49200'", "0 - (event.covered_late + event.covered_damage)"),
               ("event.refund_method == 'cash' ? '11100' : '11200'", "0 - event.deposit_refund")]),
    "deposit_topup": dict(
        label="Jurnal isi deposit", date="event.date", outlet="event.outlet", party="event.account",
        # module loyalty: a customer advance, not revenue (no PPN or PPh at top-up; due on the sale that spends it). At
        # the counter the money waits in Kas outlet belum disetor until the shift closes; at the desk Kas or Bank.
        lines=[("event.posting_method == 'outlet' ? '11150' : (event.posting_method == 'cash' ? '11100' : '11200')", "event.amount"),
               ("'21400'", "0 - event.amount")]),
    "deposit_refund": dict(
        label="Jurnal pengembalian deposit", date="event.date", party="event.account",
        lines=[("'21400'", "event.amount"),
               ("event.method == 'cash' ? '11100' : '11200'", "0 - event.amount")]),
    "fixed_asset": dict(
        label="Jurnal aset tetap", date="event.book_date", outlet="event.outlet", project="event.project",
        cc="event.cost_center",
        # module fixed_assets. An asset bought on a vendor bill posts nothing: the bill already debited Aset tetap
        # (posting asset). An old asset brought in (opening): its cost against the depreciation it already had and
        # Ekuitas saldo awal, like the opening balance. Bought without a bill (other): cost against Kas or Bank.
        cond="event.source != 'vendor_bill'",
        lines=[("'12100'", "event.cost"),
               ("'12900'", "0 - event.opening_accumulated"),
               ("event.source == 'opening' ? '31900' : (event.paid_from == 'bank' ? '11200' : '11100')",
                "0 - (event.cost - event.opening_accumulated)")]),
    "depreciation_run": dict(
        label="Jurnal penyusutan bulanan", date="event.posting_date",
        description="Saat penyusutan bulanan diajukan, beban penyusutan tiap aset masuk pembukuan di akhir bulan, per cabang.",
        # module fixed_assets: per asset line, Beban penyusutan against Akumulasi penyusutan on the last day of the
        # month, with the asset's outlet and project so the profit and loss of each outlet carries its own assets.
        rows=dict(over="event.lines", var="l",
                  lines=[("'61950'", "l.amount", {"outlet": "l.outlet", "project": "l.project", "party": "l.asset", "cc": "l.cost_center"}),
                         ("'12900'", "0 - l.amount", {"outlet": "l.outlet", "project": "l.project", "party": "l.asset", "cc": "l.cost_center"})])),
    # rangka-apps#167: Revaluasi valas. Per line (an open foreign-currency invoice or bill, or foreign money held), the
    # change of its rupiah value at the month-end rate (adjustment: revalued - book value) on its account (1-1300, 2-1100
    # with the opposite sign as a liability, 1-1100/1-1200) against 4-9500, on the last day of the month (lines 1 and 2),
    # and the same lines the other way on the 1st of the next month (lines 3 and 4), so the books carry the documents at
    # their own rate again and a payment settles them as before. A cancel reverses all four on their own dates.
    "fx_revaluation": dict(
        label="Jurnal revaluasi valas", date="event.posting_date",
        description="Saat revaluasi valas diajukan, piutang, utang dan uang valas yang masih terbuka dinilai ulang dengan kurs akhir bulan, dan selisihnya dibalik lagi tanggal 1 bulan berikutnya.",
        rows=dict(over="event.lines", var="l",
                  lines=[("l.account", FX_ADJ, {"party": "l.party"}),
                         ("'49500'", "0 - (" + FX_ADJ + ")", {"party": "l.party"}),
                         ("l.account", "0 - (" + FX_ADJ + ")", {"party": "l.party", "date": "event.reversal_date"}),
                         ("'49500'", FX_ADJ, {"party": "l.party", "date": "event.reversal_date"})])),
    # rangka-apps#167: Pengakuan bulanan. Per schedule due, the month's part moves out of the deferral account into the
    # revenue (Dr 2-1700, Cr 4-1100) or the expense (Dr the bill's expense account, Cr 1-1600), on the last day of the
    # month, with the schedule's party, outlet, project and cost center.
    "deferral_run": dict(
        label="Jurnal pengakuan pendapatan dan biaya di muka", date="event.posting_date",
        description="Saat pengakuan bulanan diajukan, bagian bulan itu dari pendapatan diterima di muka dan biaya dibayar di muka masuk ke laba rugi di akhir bulan.",
        rows=dict(over="event.lines", var="l",
                  lines=[("l.deferral_account", DEFER_RUN, {"outlet": "l.outlet", "project": "l.project", "party": "l.party", "cc": "l.cost_center"}),
                         ("l.account", "0 - (" + DEFER_RUN + ")", {"outlet": "l.outlet", "project": "l.project", "party": "l.party", "cc": "l.cost_center"})])),
    "asset_disposal": dict(
        label="Jurnal pelepasan aset tetap", date="event.disposal_date",
        description="Saat aset dijual atau dihapus, harga dan penyusutannya keluar dari buku, dan laba atau ruginya tercatat.", outlet="event.outlet", project="event.project",
        party="event.asset", cc="event.cost_center",
        # module fixed_assets: the asset's cost and all its depreciation leave the books; what was received (sold) comes
        # in; the difference to the book value is a gain (credit) or a loss (debit) on one signed account 4-9300.
        lines=[("'12900'", "event.accumulated_total"),
               ("event.received_in == 'bank' ? '11200' : (event.received_in == 'receivable' ? '11300' : '11100')",
                "event.proceeds"),
               ("'12100'", "0 - event.cost"),
               ("'49300'", "0 - (event.proceeds - event.book_value)")]),
    "asset_movement": dict(
        label="Jurnal pindah aset tetap", date="event.move_date", project="event.project", party="event.asset",
        cc_outlet="event.to_outlet",
        description="Saat aset dipindah ke cabang atau pusat biaya lain, harga dan akumulasi penyusutannya ikut pindah tanpa laba atau rugi.",
        # module fixed_assets 1.2 (rangka-apps#174): the asset's cost and its depreciation leave the outlet and cost
        # center it was in and enter the new ones at the same amounts, so the balance sheet of each outlet carries it and
        # nothing is gained or lost. The new cost center is the one chosen, else the new outlet's (as the register's).
        lines=[("'12100'", "event.cost", {"outlet": "event.to_outlet", "cc": MOVE_TO_CC}),
               ("'12100'", "0 - event.cost", {"outlet": "event.from_outlet", "cc": "event.from_cost_center"}),
               ("'12900'", "event.accumulated_total", {"outlet": "event.from_outlet", "cc": "event.from_cost_center"}),
               ("'12900'", "0 - event.accumulated_total", {"outlet": "event.to_outlet", "cc": MOVE_TO_CC})]),
    "asset_revaluation": dict(
        label="Jurnal revaluasi aset tetap", date="event.revaluation_date", outlet="event.outlet", project="event.project",
        party="event.asset", cc="event.cost_center",
        description="Saat aset direvaluasi, akumulasi penyusutannya dihapus, harganya menjadi nilai wajar baru, kenaikannya masuk surplus revaluasi dan penurunannya mengurangi surplus itu lalu menjadi rugi.",
        # module fixed_assets 1.2 (rangka-apps#174, PSAK 16 elimination method): the depreciation is eliminated against
        # the cost, the cost becomes the new value; an increase is credited to 3-1400 Surplus revaluasi aset tetap, a
        # decrease is debited to it up to this asset's surplus (surplus_change) and the rest to 6-1960 (loss).
        lines=[("'12900'", "event.accumulated_total"),
               ("'12100'", "event.new_value - event.cost"),
               ("'31400'", "0 - event.surplus_change"),
               ("'61960'", "event.loss")]),
    "cash_entry": dict(
        label="Jurnal kas dan bank lain-lain", date="event.entry_date",
        description="Saat setoran pajak, BPJS, transfer gaji, biaya bank, bunga, modal atau pindah kas ke bank diajukan, uangnya keluar atau masuk Kas atau Bank lawan satu akun yang tetap untuk keperluannya.",
        # month one (rangka-os#330): money with no invoice or bill behind it. Out: the purpose's account (a tax, BPJS or
        # wages owed, the bank fee, a loan, the other cash account) against Kas or Bank; in: Kas or Bank against capital,
        # a loan or other income. Setor PPN also moves the PPN masukan credited in the SPT (ppn_input) from 1-1500 to
        # 2-1200, so only the kurang bayar leaves the bank.
        lines=[("event.account", "event.direction == 'out' ? event.amount + event.ppn_input : 0 - event.amount"),
               ("'11500'", "0 - event.ppn_input"),
               ("event.cash_account", "event.direction == 'out' ? 0 - event.amount : event.amount")]),
    "opening_balance": dict(
        label="Jurnal saldo awal", date="event.opening_date",
        lines=[("'11100'", "event.cash"), ("'11200'", "event.bank"), ("'11300'", "event.receivable"),
               ("'11400'", "event.inventory"),
               ("'12100'", "event.fixed_assets"), ("'12900'", "0 - event.accumulated_depreciation"),
               ("'21100'", "0 - event.payable"), ("'22100'", "0 - event.bank_loan"),
               ("'21900'", "0 - event.other_liabilities"), ("'31100'", "0 - event.paid_in_capital"),
               ("'31900'", "0 - (event.cash + event.bank + event.receivable + event.inventory + event.fixed_assets"
                            " - event.accumulated_depreciation - event.payable - event.bank_loan"
                            " - event.other_liabilities - event.paid_in_capital"
                            " - event.ppn_payable - event.pph21_payable - event.pph_final_payable - event.bpjs_payable)"),
               # month one (rangka-os#330): the last month's taxes and BPJS of the old books, lines 12 to 15 so the
               # earlier lines keep their numbers
               ("'21200'", "0 - event.ppn_payable"), ("'21320'", "0 - event.pph21_payable"),
               ("'21310'", "0 - event.pph_final_payable"), ("'21600'", "0 - event.bpjs_payable")]),
}
REVERSE_SLOTS = max(len(p.get("lines", [])) for p in POSTINGS.values())


def cc_steps(p):
    """The find of the outlet's cost center, when the posting has an outlet."""
    o = p.get("cc_outlet", p.get("outlet"))
    if not o:
        return []
    return ["  - find: cost_center",
            f"    where: {q(o + ' != null && ' + o + ' != ' + chr(39) * 2 + ' && outlet == ' + o)}",
            "    as: occ"]


def doc_cc(p):
    """The cost center of the document's lines: its own, else its outlet's (None: neither can apply)."""
    out = "occ != null ? occ.name : ''" if p.get("cc_outlet", p.get("outlet")) else None
    if p.get("cc"):
        return f"{own_cc(p['cc'])} ? {p['cc']} : ({out or chr(39) * 2})"
    return out


def post_flow(model, p):
    out = ["# yaml-language-server: $schema=https://rangka-os.github.io/rangka-os/schema/0.5/flow.json",
           "# Generated by scripts/gen_accounting_flows.py; edit POSTINGS there, not this file.",
           f"name: gl_{model}_post",
           f"label: {{id: {p['label']}}}"]
    if p.get("description"):   # the owner's sentence in Proses bisnis (contract 0060)
        out.append(f"description: {{id: '{p['description']}'}}")
    on = p.get("on", model + ".submitted")
    if on:
        out += [f"on: {on}"]
    if p.get("cond"):
        out.append(f"if: {q(p['cond'])}")
    if p.get("idempotency"):
        out.append(f"idempotency: {q(p['idempotency'])}")
    out.append("steps:")
    out += p.get("extra", [])
    out += LOCK
    if p.get("date_after_lock"):
        out += [f"  # {line}" for line in p.get("date_note", [])]
        out += ["  - set:", f"      posting_day: {q(p['date'])}",
                "  - set:", f"      posting_on: {q(AFTER_LOCK.format(d='posting_day'))}"]
    out += p.get("after_lock", [])
    out += cc_steps(p)
    if p.get("rows"):
        return "\n".join(out + row_steps(p)) + "\n"
    for i, ln in enumerate(p["lines"], 1):
        acct, amt = ln[0], ln[1]
        own = ln[2] if len(ln) > 2 else {}       # per-line overrides of outlet/project/party ('' = none)
        guard = f"{p['guard']} && " if p.get("guard") else ""
        out += ["  - create: gl_entry",
                f"    if: {q(guard + '(' + amt + ') != 0')}",
                "    set:",
                f"      posting_date: {q(own.get('date', 'posting_on' if p.get('date_after_lock') else p['date']))}",
                f"      account: {q(acct)}",
                f"      amount: {q(amt)}",
                f"      voucher_type: {q(p['voucher_type']) if p.get('voucher_type') else 'event.model'}",
                f"      voucher: {q(p['voucher']) if p.get('voucher') else 'event.name'}",
                "      entry: \"'post'\"",
                f"      line: \"'{i}'\""]
        for f in ("outlet", "project", "party", "against", "bill_left"):
            v = own.get(f, p.get(f))
            if v:
                out.append(f"      {f}: {q(v)}")
        v = own.get("cc", doc_cc(p))
        if v:
            out.append(f"      cost_center: {q(v)}")
        out.append(f"      lock_date: {q(LOCK_DATE)}")
    for sp in p.get("splits", []):
        out += split_steps(p, sp)
    if p.get("deferrals"):
        out += deferral_steps(p, p["deferrals"])
    if p.get("row_lines"):
        out += extra_row_steps(p, len(p["lines"]))
    return "\n".join(out) + "\n"


def extra_row_steps(p, after):
    """Lines per row of a table, after the document's own lines (row_lines=dict(over, var, lines)): a for_each over the
    rows, one create step per line and row, keyed '<line>-<row idx>' with the line numbers going on from the
    document's, so its own lines keep theirs."""
    r = p["row_lines"]
    out = [f"  - for_each: {q(r['over'])}",
           f"    as: {r['var']}",
           "    do:"]
    for i, ln in enumerate(r["lines"], after + 1):
        acct, amt = ln[0], ln[1]
        own = ln[2] if len(ln) > 2 else {}
        out += ["      - create: gl_entry",
                f"        if: {q('(' + amt + ') != 0')}",
                "        set:",
                f"          posting_date: {q(p['date'])}",
                f"          account: {q(acct)}",
                f"          amount: {q(amt)}",
                "          voucher_type: event.model",
                "          voucher: event.name",
                "          entry: \"'post'\"",
                f"          line: {q(chr(39) + str(i) + '-' + chr(39) + ' + string(' + r['var'] + '.idx)')}"]
        for f in ("outlet", "project", "party"):
            v = own.get(f, p.get(f))
            if v:
                out.append(f"          {f}: {q(v)}")
        v = own.get("cc", doc_cc(p))
        if v:
            out.append(f"          cost_center: {q(v)}")
        out.append(f"          lock_date: {q(LOCK_DATE)}")
    return out


def split_steps(p, sp):
    """Moves the share of posted line sp['line'] that belongs to each row with its own cost center: a for_each over the
    rows, per such row a line out of the document's cost center and one into the row's, on the same account, keyed
    '<line>-<row>-out' and '<line>-<row>-in'. Only lines on a profit and loss account move."""
    base = p["lines"][sp["line"] - 1]
    acct, amt = base[0], base[1]
    own = base[2] if len(base) > 2 else {}
    v = sp["var"]
    share = sp.get("share") or row_share(amt, sp["over"], v)
    key = sp.get("key", f"string({v}.idx)")
    dcc = "(" + (own.get("cc", doc_cc(p)) or "''") + ")"
    cond = f"({own_cc(sp['cc'])} && {sp['cc']} != {dcc} && ({PL.format(a=acct)}) && ({share}) != 0)"
    out = [f"  - for_each: {q(sp['over'])}",
           f"    as: {v}",
           "    do:"]
    for side, sign, cc in (("out", "0 - ", dcc), ("in", "", sp["cc"])):
        out += ["      - create: gl_entry",
                f"        if: {q(cond)}",
                "        set:",
                f"          posting_date: {q(own.get('date', p['date']))}",
                f"          account: {q(acct)}",
                f"          amount: {q(sign + '(' + share + ')')}",
                "          voucher_type: event.model",
                "          voucher: event.name",
                "          entry: \"'post'\"",
                f"          line: {q(chr(39) + str(sp['line']) + '-' + chr(39) + ' + ' + key + ' + ' + chr(39) + '-' + side + chr(39))}"]
        for f in ("outlet", "project", "party"):
            val = own.get(f, p.get(f))
            if val:
                out.append(f"          {f}: {q(val)}")
        out.append(f"          cost_center: {q(cc)}")
        out.append(f"          lock_date: {q(LOCK_DATE)}")
    return out


def row_steps(p):
    """A document whose lines follow a table (rows=dict(over, var, lines)): a for_each over the table, one create step
    per posting line and table row, keyed '<posting line>-<row idx>' so every gl_entry stays unique."""
    r = p["rows"]
    out = [f"  - for_each: {q(r['over'])}",
           f"    as: {r['var']}",
           "    do:"]
    for i, ln in enumerate(r["lines"], 1):
        acct, amt = ln[0], ln[1]
        own = ln[2] if len(ln) > 2 else {}
        out += ["      - create: gl_entry",
                f"        if: {q('(' + amt + ') != 0')}",
                "        set:",
                f"          posting_date: {q(own.get('date', p['date']))}",
                f"          account: {q(acct)}",
                f"          amount: {q(amt)}",
                "          voucher_type: event.model",
                "          voucher: event.name",
                "          entry: \"'post'\"",
                f"          line: {q(chr(39) + str(i) + '-' + chr(39) + ' + string(' + r['var'] + '.idx)')}"]
        for f in ("outlet", "project", "party"):
            v = own.get(f, p.get(f))
            if v:
                out.append(f"          {f}: {q(v)}")
        v = own.get("cc", doc_cc(p))
        if v:
            out.append(f"          cost_center: {q(v)}")
        out.append(f"          lock_date: {q(LOCK_DATE)}")
    return out


def deferral_steps(p, df):
    """rangka-apps#167: the rows deferred over months to come (defer_months > 0): per such row the row's share of the
    revenue or expense moves to the deferral account (two lines keyed '<n>-<row idx>', numbered after the document's
    own lines), and its schedule (deferral_schedule) is written, which Pengakuan bulanan (deferral_run) recognises
    month by month. The share is the one the cost-center split moves (row_share), so a row's revenue or cost leaves
    the period exactly once; on a row with its own cost center the lines carry it, else the document's."""
    v = df["var"]
    share = df["share"]
    cond = f"({df['cond']}) && {v}.defer_months != null && {v}.defer_months > 0 && ({share}) > 0"
    dcc = "(" + (doc_cc(p) or "''") + ")"
    rcc = f"{own_cc(v + '.cost_center')} ? {v}.cost_center : {dcc}"
    out = [f"  - for_each: {q(df['over'])}",
           f"    as: {v}",
           "    do:"]
    for n, (acct, sign) in zip(df["keys"], df["lines"]):
        out += ["      - create: gl_entry",
                f"        if: {q(cond)}",
                "        set:",
                f"          posting_date: {q(p['date'])}",
                f"          account: {q(acct)}",
                f"          amount: {q(('' if sign > 0 else '0 - ') + '(' + share + ')')}",
                "          voucher_type: event.model",
                "          voucher: event.name",
                "          entry: \"'post'\"",
                f"          line: {q(chr(39) + str(n) + '-' + chr(39) + ' + string(' + v + '.idx)')}"]
        for f in ("outlet", "project", "party"):
            if p.get(f):
                out.append(f"          {f}: {q(p[f])}")
        out.append(f"          cost_center: {q(rcc)}")
        out.append(f"          lock_date: {q(LOCK_DATE)}")
    start = f"truncate(string({v}.defer_start != '' ? {v}.defer_start : {p['date']}), 7) + '-01'"
    out += ["      - create: deferral_schedule",
            f"        if: {q(cond)}",
            "        set:",
            "          source_type: event.model",
            "          source: event.name",
            f"          row: {v}.idx",
            f"          kind: \"'{df['kind']}'\"",
            f"          account: {q(df['account'])}",
            f"          deferral_account: \"{df['deferral_account']}\"",
            f"          description: {q(v + '.description')}",
            f"          party: {q(p['party'])}"]
    for f in ("outlet", "project"):
        if p.get(f):
            out.append(f"          {f}: {q(p[f])}")
    out += [f"          cost_center: {q(rcc)}",
            f"          total: {q(share)}",
            f"          months: {v}.defer_months",
            f"          start: {q(start)}",
            f"          document_date: {q(p['date'])}"]
    return out


def reverse_flow(model, p):
    out = ["# yaml-language-server: $schema=https://rangka-os.github.io/rangka-os/schema/0.5/flow.json",
           "# Generated by scripts/gen_accounting_flows.py; edit POSTINGS there, not this file.",
           "# The opposite of every line the document posted, on the post's own date, so a cancelled document nets to 0",
           "# in its period. A document submitted before the accounting module was installed posted nothing and is not",
           "# reversed. Amending posts the new document again.",
           f"name: gl_{model}_reverse",
           f"label: {{id: {p['label']} dibatalkan}}",
           f"on: {model}.cancelled",
           "steps:"]
    if p.get("partial_reverse"):
        # lines already reversed on their own (see the model's POSTINGS entry) are left out
        out += ["  - find_all: gl_entry",
                "    where: voucher_type == event.model && voucher == event.name && entry == 'reverse'",
                "    as: done",
                "  - find_all: gl_entry",
                "    where: voucher_type == event.model && voucher == event.name && entry == 'post' && !(name in done.map(d, d.reverses))",
                "    sort: line",
                "    as: posts"]
    else:
        out += ["  - find_all: gl_entry",
                "    where: voucher_type == event.model && voucher == event.name && entry == 'post'",
                "    sort: line",
                "    as: posts"]
    out += LOCK
    if p.get("rows") or p.get("splits") or p.get("row_lines") or p.get("deferrals"):
        # one reverse line per post line, however many rows the document had
        out += ["  - for_each: posts",
                "    as: p",
                "    do:",
                "      - create: gl_entry",
                "        set:"]
        for f in ("posting_date", "account"):
            out.append(f"          {f}: p.{f}")
        out += ["          amount: 0 - p.amount", "          voucher_type: p.voucher_type", "          voucher: p.voucher",
                "          entry: \"'reverse'\"", "          line: p.line", "          reverses: p.name",
                "          outlet: p.outlet", "          project: p.project", "          party: p.party",
                "          against: p.against", "          cost_center: p.cost_center", f"          lock_date: {q(LOCK_DATE)}"]
        return "\n".join(out) + "\n"
    for i in range(REVERSE_SLOTS):
        r = f"posts[{i}]"
        out += ["  - create: gl_entry",
                f"    if: posts.size() > {i}",
                "    set:",
                f"      posting_date: {r}.posting_date",
                f"      account: {r}.account",
                f"      amount: 0 - {r}.amount",
                f"      voucher_type: {r}.voucher_type",
                f"      voucher: {r}.voucher",
                "      entry: \"'reverse'\"",
                f"      line: {r}.line",
                f"      reverses: {r}.name",
                f"      outlet: {r}.outlet",
                f"      project: {r}.project",
                f"      party: {r}.party",
                f"      against: {r}.against",
                f"      cost_center: {r}.cost_center",
                f"      lock_date: {q(LOCK_DATE)}"]
    out += p.get("reverse_extra", [])
    return "\n".join(out) + "\n"


def account_options():
    return "\n".join(f"      - {{value: '{c.replace('-', '')}', label: {{id: '{c} {n}'}}}}" for c, n in ACCOUNTS)


def check_accounts():
    """Every account code written in this file is in ACCOUNTS (a typo such as 15400 for 5-1400 would post to a code
    gl_entry refuses only at submit time)."""
    import re
    known = {c.replace("-", "") for c, _ in ACCOUNTS}
    used = set(re.findall(r"'(\d{5})'", open(__file__).read()))
    unknown = sorted(used - known)
    if unknown:
        raise SystemExit(f"unknown account codes: {unknown}")


def check_gw_held():
    """The payments_hosted flows that compute a payout's expected, and the one that books rows recorded without a
    journal, read the same kinds 1-1250 holds (GW_HELD)."""
    hosted = os.path.join(ROOT, "modules", "payments_hosted", "flows")
    want = f"kind in {GW_HELD_CEL}"
    for f in ("gateway_payout_expected.rk", "gateway_payout_submit_guard.rk", "gateway_journal_backfill.rk"):
        path = os.path.join(hosted, f)
        if os.path.exists(path) and want not in open(path).read():
            raise SystemExit(f"{f}: must sum `{want}` (GW_HELD, the kinds gl_gateway_entry_post puts on 1-1250)")


def main():
    check_accounts()
    check_gw_held()
    os.makedirs(FLOWS, exist_ok=True)
    for f in os.listdir(FLOWS):
        if f.startswith("gl_") and f.endswith(".rk"):
            os.remove(os.path.join(FLOWS, f))
    for model, p in POSTINGS.items():
        with open(os.path.join(FLOWS, f"gl_{model}_post.rk"), "w") as fh:
            fh.write(post_flow(model, p))
        if p.get("reverse", True):
            with open(os.path.join(FLOWS, f"gl_{model}_reverse.rk"), "w") as fh:
                fh.write(reverse_flow(model, p))
    src = open(MODEL).read()
    start, end = "    # accounts:begin\n", "    # accounts:end\n"
    a, b = src.index(start) + len(start), src.index(end)
    open(MODEL, "w").write(src[:a] + account_options() + "\n" + src[b:])
    # the account names of the trial balance (report neraca_saldo): the first line of its query
    names = ", ".join(f"('{c.replace('-', '')}', '{c} {n}')" for c, n in ACCOUNTS)
    write_values_line(TRIAL, "  with a(akun, nama) as (values ", f"  with a(akun, nama) as (values {names}),")
    # the export's chart: stored value, code, name, Accurate type, Jurnal category; the journal export's account names
    chart = ", ".join(f"('{c.replace('-', '')}', '{c}', '{n}', '{vendor_types(c)[0]}', '{vendor_types(c)[1]}')" for c, n in ACCOUNTS)
    write_values_line(EXPORT_ACCOUNTS, "  with a(akun, kode, nama, jenis_accurate, kategori_jurnal) as (values ",
                      f"  with a(akun, kode, nama, jenis_accurate, kategori_jurnal) as (values {chart}),")
    plain = ", ".join(f"('{c.replace('-', '')}', '{c}', '{n}')" for c, n in ACCOUNTS)
    write_values_line(EXPORT_JOURNAL, "  with a(akun, kode, nama) as (values ", f"  with a(akun, kode, nama) as (values {plain}),")
    print(f"{sum(2 if p.get('reverse', True) else 1 for p in POSTINGS.values())} flows, {len(ACCOUNTS)} accounts")


if __name__ == "__main__":
    main()
