#!/usr/bin/env python3
"""Writes modules/stock/flows/stock_fifo_move.rk, the FIFO valuation of a stock move (rangka-apps#168).

    python3 scripts/gen_stock_fifo_flow.py

The flow's expressions repeat a few building blocks (the 6-decimal quantity rounding of the kernel, the cancelled
move a reversal undoes, the FIFO cost of an incoming move), so they are written once here; edit this file, not the
flow. The rules are in docs/stock-valuation.md.
"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "modules", "stock", "flows", "stock_fifo_move.rk")


def q(s):
    """A YAML double-quoted scalar."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def r6(x):
    """round(x, 6 decimals) half away from zero, as the kernel rounds every quantity (roundQty)."""
    return f"(double(int(({x}) * 1000000.0 + (({x}) < 0.0 ? -0.5 : 0.5))) / 1000000.0)"


TINY = "0.0000005"   # below half the kernel's quantity step: a quantity this small is zero

# ---- the move
# the item's own method (item_valuation), else the business's (stock_setting; none = moving average)
FIFO = "(iv != null ? iv.valuation_method == 'fifo' : (cfg != null && cfg.valuation_method == 'fifo'))"
PQ = r6("event.balance_qty - event.qty")            # stock before the move
PV = "(event.balance_value - event.value)"           # value before the move
PRIOR = f"({PQ} > {TINY} || {PQ} < -{TINY} || {PV} != 0)"
ABS_V = "(event.value < 0 ? 0 - event.value : event.value)"

# ---- a cancellation: the move it undoes (the first move of the same document, item and location with the opposite
# quantity that no reversal row names yet)
ORIGS = (f"(event.reason == 'reversal' ? vv.filter(o, o.reason != 'reversal' && o.qty == 0.0 - event.qty"
         f" && !(o.name in vv.map(r, r.reverses))) : [])")
PAIRED = f"({ORIGS}.size() > 0)"
ORIG = f"{ORIGS}[0]"
FIXED = f"(event.reason == 'reversal' && !{PAIRED})"   # a cancellation of a move from before the item was FIFO

# ---- outgoing: take from the oldest layers
Q_OUT = "(0.0 - event.qty)"
OUT_PLAN = (
    "outs.map(l, {'n': l.name, 'q': l.qty, 'v': l.value, 'b': " + r6("outs.filter(x, x.name < l.name).map(x, x.qty).sum()") + "})"
    ".map(p, {'n': p.n, 'q': p.q, 'v': p.v, 'b': p.b, 't': p.q > 0.0 ? " + r6(f"min(p.q, max(0.0, {Q_OUT} - p.b))") + " : 0.0})"
    ".filter(p, p.q > 0.0 ? p.t > 0.0 : p.b < " + Q_OUT + ")")
# value taken from a layer: all of it when the layer is emptied (or holds value without quantity), else its share
TAKE_V = "(p.q > 0.0 ? (p.t >= p.q ? p.v : round(p.v * p.t / p.q)) : p.v)"
SHORT = r6(f"{Q_OUT} - outs.map(x, x.qty).sum()")
TAKEN = "(0 - taken.map(u, u.value).sum())"
ADJUST = f"({FIXED} && {SHORT} <= {TINY} && taken.size() > 0 && {TAKEN} != {ABS_V})"
SHORT_V = f"({FIXED} ? {ABS_V} - {TAKEN} : ({SHORT} >= {Q_OUT} ? {ABS_V} : round({ABS_V} * {SHORT} / {Q_OUT})))"

# ---- incoming: its FIFO value
K_TR_RCPT = "(event.reason == 'transfer_in' && event.voucher_type == 'stock_transfer_receipt')"
K_TR_ONE = "(event.reason == 'transfer_in' && event.voucher_type == 'stock_transfer')"
K_SR = "(event.reason == 'return_in' && event.voucher_type == 'sales_return')"
K_OR = "(event.reason == 'return_in' && event.voucher_type == 'outlet_return')"
K_PROD = "(event.reason == 'production_in' && event.voucher_type == 'production_batch')"
SRCDOC = (f"(event.qty <= 0.0 ? '' : ({K_TR_RCPT} ? (trc != null ? trc.stock_transfer : '') : ({K_TR_ONE} ? event.voucher"
          f" : ({K_SR} ? (srt != null ? srt.delivery_note : '') : ({K_OR} ? (ort != null ? ort.sales : '') : '')))))")
SRCTYPE = f"({K_TR_RCPT} || {K_TR_ONE} ? 'stock_transfer' : ({K_SR} ? 'delivery_note' : 'outlet_sales'))"
SRCREASON = f"({K_TR_RCPT} || {K_TR_ONE} ? 'transfer_out' : ({K_SR} ? 'delivery' : 'sale'))"
QO = r6("0.0 - src.map(s, s.qty).sum()")
FO = "(0 - src.map(s, s.fifo_value).sum())"
QI = r6("prior.map(s, s.qty).sum()")
FI = "prior.map(s, s.fifo_value).sum()"
CUM = r6(f"{QI} + event.qty")
V_SRC = f"({CUM} >= {QO} ? {FO} - {FI} : round({FO} * {CUM} / {QO}) - {FI})"
SRC_OK = f"({SRCDOC} != '' && src.size() > 0 && {QO} > {TINY})"
PD = "pout.map(f, f.difference).sum()"
PK = "(0 - mout.map(m, m.value).sum())"
PCUM = "pin.map(m, m.value).sum()"


def pshare(x):
    return f"({PK} != 0 ? round({PD} * ({x}) / {PK}) : 0)"


V_PROD = f"(event.value - ({pshare(PCUM)} - {pshare(PCUM + ' - event.value')}))"
V_IN = f"({K_PROD} ? {V_PROD} : ({SRC_OK} ? {V_SRC} : event.value))"
Q_IN = "event.qty"
NEED = r6("negs.map(x, 0.0 - x.qty).sum()")
IN_PLAN = (
    "negs.map(l, {'n': l.name, 'q': 0.0 - l.qty, 'v': l.value, 'b': " + r6("negs.filter(x, x.name < l.name).map(x, 0.0 - x.qty).sum()")
    + ", 'bv': negs.filter(x, x.name < l.name).map(x, x.value).sum()})"
    ".map(p, {'n': p.n, 'q': p.q, 'v': p.v, 'b': p.b, 'bv': p.bv, 's': " + r6(f"min(p.q, max(0.0, {Q_IN} - p.b))") + "})"
    ".filter(p, p.s > 0.0)")
# the layer where the incoming quantity runs out takes what is left of its value; layers it passes are closed at 0
LAST = f"({NEED} >= {Q_IN} && p.b < {Q_IN} && {Q_IN} <= " + r6("p.b + p.q") + ")"
SETTLE_V = f"({LAST} ? {V_IN} + p.bv : 0 - p.v)"
NEW_Q = r6(f"{Q_IN} - {NEED}")


def use(kind, layer, qty, value, move="event.name", indent="        "):
    out = [f"{indent}- create: stock_layer_use", f"{indent}  set:",
           f"{indent}    layer: {q(layer)}"]
    if move:
        out.append(f"{indent}    stock_move: {q(move)}")
    out += [f"{indent}    kind: \"'{kind}'\"", f"{indent}    outlet: event.outlet", f"{indent}    item: event.item",
            f"{indent}    posting_date: event.posting_date", f"{indent}    qty: {q(qty)}", f"{indent}    value: {q(value)}"]
    return out


def layer_update(var, qty, value, indent):
    return [f"{indent}- update: {var}", f"{indent}  set:", f"{indent}    qty: {q(r6(f'{var}.qty + ({qty})'))}",
            f"{indent}    value: {q(f'{var}.value + ({value})')}"]


def flow():
    L = [
        "# yaml-language-server: $schema=https://rangka-os.github.io/rangka-os/schema/0.5/flow.json",
        "# Generated by scripts/gen_stock_fifo_flow.py; edit it there, not here. Rules: docs/stock-valuation.md.",
        "# FIFO valuation of each stock move of an item valued FIFO (rangka-apps#168), inside the document that writes the",
        "# move, as the person submitting or cancelling it. The kernel values every move at the moving average; this flow",
        "# keeps the FIFO layers beside it (stock_layer, each change a stock_layer_use row) and writes one stock_valuation",
        "# row per move with both values. The journals of the stock documents add the differences (accounting).",
        "# - The item's first FIFO move at a location opens a layer with the stock it had, at its moving-average value.",
        "# - Out: oldest layers first; an emptied layer gives all its value, a partly taken one round(value x qty / layer",
        "#   qty) (half away from zero); what no layer holds becomes a negative layer at the move's own unit cost.",
        "# - In: its value fills negative layers first (oldest first), the rest opens a new layer. A receipt, a count and",
        "#   the like come in at the kernel's value; a transfer receipt at the FIFO cost the transfer took out, a sales",
        "#   return at the FIFO cost of its delivery note, a return to stock at the cost of its sales, each by cumulative",
        "#   quantity so the last part takes the exact remainder; a production output at its value plus its share of the",
        "#   batch's FIFO difference of materials (cumulative by value).",
        "# - A cancellation puts back exactly what its move did, layer by layer. A cancelled move from before the item was",
        "#   FIFO comes in as a layer, or goes out of the oldest layers at the kernel's value.",
        "name: stock_fifo_move",
        "label: {id: Nilai FIFO mutasi stok}",
        "description: {id: 'Untuk barang yang dinilai FIFO, setiap mutasi stok mengambil atau menambah lapisan FIFO, dan nilai FIFO-nya dicatat di samping nilai rata-rata.'}",
        "on: stock_move.created",
        "steps:",
        "  - {find: stock_setting, as: cfg}",
        "  - {find: item_valuation, where: item == event.item, as: iv}",
        f"  - if: {q(FIFO)}",
        "    then:",
        "      - find: stock_layer",
        "        where: outlet == event.outlet && item == event.item",
        "        as: seen",
        # the stock from before FIFO, as the first layer
        "      - create: stock_layer",
        f"        if: {q('seen == null && ' + PRIOR)}",
        "        set:",
        "          outlet: event.outlet",
        "          item: event.item",
        "          posting_date: event.posting_date",
        "          origin: \"'opening'\"",
        "          opened_by: event.name",
        f"          in_qty: {q(PQ)}",
        f"          in_value: {q(PV)}",
        f"          qty: {q(PQ)}",
        f"          value: {q(PV)}",
        "        as: opening",
        "      - create: stock_layer_use",
        f"        if: {q('seen == null && ' + PRIOR)}",
        "        set:",
        "          layer: opening.name",
        "          kind: \"'opening'\"",
        "          outlet: event.outlet",
        "          item: event.item",
        "          posting_date: event.posting_date",
        f"          qty: {q(PQ)}",
        f"          value: {q(PV)}",
        # a cancellation: the rows of the document, item and location
        "      - find_all: stock_valuation",
        "        if: event.reason == 'reversal'",
        "        where: voucher_type == event.voucher_type && voucher == event.voucher && item == event.item && outlet == event.outlet",
        "        sort: name",
        "        as: vv",
        # ---- a cancellation of a FIFO move: the exact opposite of each of its layer changes
        f"      - if: {q(PAIRED)}",
        "        then:",
        "          - find_all: stock_layer_use",
        f"            where: {q('stock_move == ' + ORIG + '.stock_move')}",
        "            sort: name",
        "            as: ou",
        "          - for_each: ou",
        "            as: u",
        "            do:",
        "              - find: stock_layer",
        "                where: name == u.layer",
        "                as: ly",
        *layer_update("ly", "0.0 - u.qty", "0 - u.value", "              "),
        *use("restore", "u.layer", r6("0.0 - u.qty"), "0 - u.value", indent="              "),
        # ---- out
        f"      - if: {q('event.qty < 0.0 && !' + PAIRED)}",
        "        then:",
        "          - find_all: stock_layer",
        "            where: outlet == event.outlet && item == event.item && (qty > 0 || (qty == 0 && value != 0))",
        "            sort: name",
        "            as: outs",
        f"          - for_each: {q(OUT_PLAN)}",
        "            as: p",
        "            do:",
        "              - find: stock_layer",
        "                where: name == p.n",
        "                as: ly",
        *layer_update("ly", "0.0 - p.t", "0 - " + TAKE_V, "              "),
        *use("take", "p.n", "0.0 - p.t", "0 - " + TAKE_V, indent="              "),
        "          - find_all: stock_layer_use",
        "            where: stock_move == event.name",
        "            sort: layer",
        "            as: taken",
        # what no layer holds: a negative layer
        "          - create: stock_layer",
        f"            if: {q(SHORT + ' > ' + TINY)}",
        "            set:",
        "              outlet: event.outlet",
        "              item: event.item",
        "              posting_date: event.posting_date",
        "              origin: \"'shortfall'\"",
        "              opened_by: event.name",
        f"              in_qty: {q('0.0 - ' + SHORT)}",
        f"              in_value: {q('0 - ' + SHORT_V)}",
        f"              qty: {q('0.0 - ' + SHORT)}",
        f"              value: {q('0 - ' + SHORT_V)}",
        "            as: neg",
        "          - create: stock_layer_use",
        f"            if: {q(SHORT + ' > ' + TINY)}",
        "            set:",
        "              layer: neg.name",
        "              stock_move: event.name",
        "              kind: \"'open'\"",
        "              outlet: event.outlet",
        "              item: event.item",
        "              posting_date: event.posting_date",
        f"              qty: {q('0.0 - ' + SHORT)}",
        f"              value: {q('0 - ' + SHORT_V)}",
        # a cancelled move from before FIFO goes out at the kernel's value: the last layer taken carries the rest
        "          - find: stock_layer",
        f"            if: {q(ADJUST)}",
        "            where: name == taken[taken.size() - 1].layer",
        "            as: last",
        f"          - if: {q(ADJUST + ' && last != null')}",
        "            then:",
        *layer_update("last", "0.0", f"0 - ({ABS_V} - {TAKEN})", "              "),
        *use("adjust", "last.name", "0.0", f"0 - ({ABS_V} - {TAKEN})", indent="              "),
        # ---- in
        f"      - if: {q('event.qty > 0.0 && !' + PAIRED)}",
        "        then:",
        "          - find: stock_transfer_receipt",
        f"            if: {q(K_TR_RCPT)}",
        "            where: name == event.voucher",
        "            as: trc",
        "          - find: sales_return",
        f"            if: {q(K_SR)}",
        "            where: name == event.voucher",
        "            as: srt",
        "          - find: outlet_return",
        f"            if: {q(K_OR)}",
        "            where: name == event.voucher",
        "            as: ort",
        "          - find_all: stock_valuation",
        f"            where: {q(SRCDOC + ' != ' + chr(39) * 2 + ' && voucher_type == ' + SRCTYPE + ' && voucher == ' + SRCDOC + ' && item == event.item && reason == ' + SRCREASON)}",
        "            as: src",
        "          - find_all: stock_valuation",
        f"            where: {q(SRCDOC + ' != ' + chr(39) * 2 + ' && source == ' + SRCDOC + ' && item == event.item')}",
        "            as: prior",
        "          - find_all: stock_valuation",
        f"            if: {q(K_PROD)}",
        "            where: voucher_type == event.voucher_type && voucher == event.voucher && reason == 'production_out'",
        "            as: pout",
        "          - find_all: stock_move",
        f"            if: {q(K_PROD)}",
        "            where: voucher_type == event.voucher_type && voucher == event.voucher && reason == 'production_out'",
        "            as: mout",
        "          - find_all: stock_move",
        f"            if: {q(K_PROD)}",
        "            where: voucher_type == event.voucher_type && voucher == event.voucher && reason == 'production_in'",
        "            as: pin",
        "          - find_all: stock_layer",
        "            where: outlet == event.outlet && item == event.item && qty < 0",
        "            sort: name",
        "            as: negs",
        f"          - for_each: {q(IN_PLAN)}",
        "            as: p",
        "            do:",
        "              - find: stock_layer",
        "                where: name == p.n",
        "                as: ly",
        *layer_update("ly", "p.s", SETTLE_V, "              "),
        *use("settle", "p.n", "p.s", SETTLE_V, indent="              "),
        "          - create: stock_layer",
        f"            if: {q(NEW_Q + ' > ' + TINY)}",
        "            set:",
        "              outlet: event.outlet",
        "              item: event.item",
        "              posting_date: event.posting_date",
        "              origin: \"'in'\"",
        "              opened_by: event.name",
        f"              in_qty: {q(NEW_Q)}",
        f"              in_value: {q(V_IN + ' + negs.map(x, x.value).sum()')}",
        f"              qty: {q(NEW_Q)}",
        f"              value: {q(V_IN + ' + negs.map(x, x.value).sum()')}",
        "            as: fresh",
        "          - create: stock_layer_use",
        f"            if: {q(NEW_Q + ' > ' + TINY)}",
        "            set:",
        "              layer: fresh.name",
        "              stock_move: event.name",
        "              kind: \"'open'\"",
        "              outlet: event.outlet",
        "              item: event.item",
        "              posting_date: event.posting_date",
        f"              qty: {q(NEW_Q)}",
        f"              value: {q(V_IN + ' + negs.map(x, x.value).sum()')}",
        # ---- the move's row: its FIFO value is the sum of its layer changes
        "      - find_all: stock_layer_use",
        "        where: stock_move == event.name",
        "        as: mine",
        "      - find: stock_transfer",
        "        if: event.reason == 'transfer_out' && event.voucher_type == 'stock_transfer'",
        "        where: name == event.voucher",
        "        as: tro",
        "      - create: stock_valuation",
        "        set:",
        "          stock_move: event.name",
        "          posting_date: event.posting_date",
        "          outlet: event.outlet",
        f"          to_outlet: {q('event.reason == ' + chr(39) + 'transfer_out' + chr(39) + ' && event.voucher_type == ' + chr(39) + 'stock_transfer' + chr(39) + ' && tro != null ? tro.to_outlet : ' + chr(39) * 2)}",
        "          item: event.item",
        "          voucher_type: event.voucher_type",
        "          voucher: event.voucher",
        "          reason: event.reason",
        "          qty: event.qty",
        "          move_value: event.value",
        "          fifo_value: mine.map(u, u.value).sum()",
        f"          source: {q(PAIRED + ' ? ' + ORIG + '.source : ' + SRCDOC_ANY)}",
        f"          reverses: {q(PAIRED + ' ? ' + ORIG + '.name : ' + chr(39) * 2)}",
        "          via: \"iv != null ? 'item' : 'business'\"",
    ]
    return "\n".join(L) + "\n"


# the source of an incoming move that is not a cancellation (trc/srt/ort exist only inside the incoming branch, so the
# row reads them only for incoming moves of their kind; elsewhere the kinds are false and the names are never read)
SRCDOC_ANY = SRCDOC


def main():
    with open(OUT, "w") as fh:
        fh.write(flow())
    print(f"wrote {os.path.relpath(OUT, ROOT)}")


if __name__ == "__main__":
    main()
