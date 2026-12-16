"""Hand-written fixed asset oracle (module fixed_assets, rangka-apps#113 and #174): the expected depreciation of one
asset, run by run (straight line, or declining balance under PMK 72/2023), the gain or loss of a disposal, and a
revaluation.

Written from the issue's acceptance cases and the accounting rule (garis lurus: (cost - residual) / useful life per
month, rounded half up to the rupiah, the last month takes what is left so the total is exactly cost - residual), not
from the .rk files. Declining balance (saldo menurun, rangka-apps#174) is written from PMK 72/2023 Pasal 2 ayat (2) and
(3) and Pasal 5 ayat (1) (docs/fixed-assets.md): the rate is twice the straight-line rate (Kelompok 1 50%, 2 25%, 3
12,5%, 4 10%), applied each calendar year to the book value at its start, pro rata by month in the first year (from the
month of acquisition), and the book value left is depreciated in full in the year the useful life ends. Months are
counted on the calendar here; the module counts them from days (flow
depreciation_run_fill), and months_formula() mirrors that so the self-test can prove the two agree.

    python3 tests/fixed_assets_oracle.py      # self-test: the issue's cases and the month count over 1990-2100
"""
import datetime
from decimal import Decimal, ROUND_HALF_UP


def rnd(x):
    return int(Decimal(x).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def monthly(cost, residual, life):
    return rnd(Decimal(cost - residual) / Decimal(life))


def month_index(d):
    return d.year * 12 + d.month - 1


def add_months(d, n):
    i = month_index(d) + n
    return datetime.date(i // 12, i % 12 + 1, 1)


def months_formula(a, b):
    """The module's count of months from first-of-month a to first-of-month b (flow depreciation_run_fill)."""
    return int((float((b - a).days) + 15.0) / 30.436875)


def declining_years(cost, life, start, last_year=None):
    """The PMK table of a declining-balance asset: [(year, depreciation, book value after)] for an asset of `cost`
    with a useful life of `life` months whose depreciation starts in month `start` (a first of month). Each year takes
    rate x book value at its start x its months / 12 (rate = 24 / life a year, so 12 months at most), rounded half up to
    the rupiah; the year in which the useful life ends takes the whole book value left (Pasal 2 ayat (2))."""
    end = add_months(start, life - 1)
    out, bv, first = [], cost, start
    while True:
        dec = datetime.date(first.year, 12, 1)
        if end <= dec:
            out.append((first.year, bv, 0))
            return out
        n = month_index(dec) - month_index(first) + 1
        amt = rnd(Decimal(bv) * 2 * n / Decimal(life))
        bv -= amt
        out.append((first.year, amt, bv))
        first = datetime.date(first.year + 1, 1, 1)


def _declining_line(asset, period, nxt, left):
    """(months, amount, through) of a declining-balance asset: the line runs from nxt to the run's month, never past
    December of nxt's year (a year's basis is the book value at its start) nor past the last month of the useful
    life, which takes all that is left. Within a year the depreciation through its k-th month is rate x basis x k / 12
    rounded, so the months of a year add up to the year of declining_years()."""
    end = asset["end"]
    if nxt >= end:
        t = nxt
    else:
        t = min(period, datetime.date(nxt.year, 12, 1), end)
    if asset["yfrom"].year == nxt.year:
        basis, frm = asset["ybasis"], asset["yfrom"]
    else:
        basis, frm = left, nxt
    asset["_year"] = (basis, frm)
    months = month_index(t) - month_index(nxt) + 1
    if t >= end:
        return months, left, t

    def cum(k):
        return rnd(Decimal(basis) * 2 * k / Decimal(asset["life_rate"]))
    k0, k1 = month_index(nxt) - month_index(frm), month_index(t) - month_index(frm) + 1
    return months, min(cum(k1) - cum(k0), left), t


def declining(asset):
    """Make an oracle asset declining balance: its year basis starts at the cost less the depreciation before the
    books, its useful life ends life months after the month its life started (`life_start`, the start unless given)."""
    asset["method"] = "declining"
    asset["life_rate"] = asset["life"]
    asset["end"] = add_months(asset.get("life_start", asset["start"]), asset["life"] - 1)
    asset["ybasis"], asset["yfrom"] = asset["cost"] - asset.get("opening", 0) - asset["residual"], asset["start"]
    return asset


def run_line(asset, period):
    """What the run of `period` (a first of month) owes `asset`, a dict with cost, residual, life, start (first of
    month), opening (depreciation before the books) and through (last month depreciated or None, updated by apply()).
    Returns (months, amount) or None when the asset is not in the run."""
    nxt = asset["start"] if asset.get("through") is None else add_months(asset["through"], 1)
    left = asset["cost"] - asset.get("opening", 0) - asset.get("acc", 0) - asset["residual"]
    if nxt > period or left <= 0:
        return None
    if asset.get("method") == "declining":
        months, amount, _ = _declining_line(asset, period, nxt, left)
        return months, amount
    months = month_index(period) - month_index(nxt) + 1
    due = monthly(asset["cost"], asset["residual"], asset["life"]) * months
    # the last month takes what is left: also when the monthly amount was rounded down and a few rupiah would remain
    # (the drift of rounding down is at most half a rupiah per month of life, a true last month at least half a month)
    return months, left if 2 * (left - due) < monthly(asset["cost"], asset["residual"], asset["life"]) else due


def apply(asset, period):
    line = run_line(asset, period)
    if line:
        asset["acc"] = asset.get("acc", 0) + line[1]
        if asset.get("method") == "declining":
            nxt = asset["start"] if asset.get("through") is None else add_months(asset["through"], 1)
            asset["through"] = add_months(nxt, line[0] - 1)
            asset["ybasis"], asset["yfrom"] = asset.pop("_year")
        else:
            asset["through"] = period
    return line


def revalue(asset, new_value, remaining):
    """Revalue the asset at new_value (rangka-apps#174, the revaluation model of SAK/PSAK 16): its depreciation is
    eliminated against its cost, the cost becomes new_value, and it is depreciated from its next month over `remaining`
    months (straight line: (new_value - residual) / remaining a month; declining: the same rate on new_value, the
    useful life ending after `remaining` months). An increase is revaluation surplus (equity, 3-1400); a decrease
    first uses up this asset's surplus, the rest is a loss (6-1960). Returns the journal by account."""
    acc = asset.get("opening", 0) + asset.get("acc", 0)
    bv = asset["cost"] - acc
    change = new_value - bv
    surplus = asset.get("surplus", 0)
    sc = change if change >= 0 else max(change, -surplus)
    nxt = asset["start"] if asset.get("through") is None else add_months(asset["through"], 1)
    asset.update(cost=new_value, opening=0, acc=0, surplus=surplus + sc, start=nxt, through=None)
    if asset.get("method") == "declining":
        asset["end"] = add_months(nxt, remaining - 1)
        asset["ybasis"], asset["yfrom"] = new_value - asset["residual"], nxt
    else:
        asset["life"] = remaining
    return {"12900": acc, "12100": new_value - (bv + acc), "31400": -sc, "61960": sc - change}


def book_value(asset):
    return asset["cost"] - asset.get("opening", 0) - asset.get("acc", 0)


def disposal(asset, proceeds):
    """(debit 12900, debit cash, credit 12100, signed 49300) of selling or writing off the asset; 49300 < 0 is a gain."""
    acc = asset.get("opening", 0) + asset.get("acc", 0)
    bv = asset["cost"] - acc
    return {"12900": acc, "cash": proceeds, "12100": -asset["cost"], "49300": -(proceeds - bv)}


def _self_test():
    # month count: the module's day formula equals the calendar for every pair of firsts of month 1990-2100, span <= 600
    firsts = [datetime.date(y, m, 1) for y in range(1990, 2101) for m in range(1, 13)]
    for i, a in enumerate(firsts):
        for b in firsts[i:i + 601]:
            assert months_formula(a, b) == month_index(b) - month_index(a), (a, b)
    # camera bought 1 Jan 2026, Rp 24.000.000, residual 0, 24 months, depreciation from February
    cam = {"cost": 24_000_000, "residual": 0, "life": 24, "start": datetime.date(2026, 2, 1)}
    assert run_line(cam, datetime.date(2026, 1, 1)) is None
    lines = [apply(cam, add_months(datetime.date(2026, 2, 1), k)) for k in range(25)]
    assert lines[0] == (1, 1_000_000) and all(x == (1, 1_000_000) for x in lines[:24]) and lines[24] is None
    assert book_value(cam) == 0
    # rounding: Rp 10.000.000 over 36 months: 35 x 277.778 and a last month of 277.770
    r = {"cost": 10_000_000, "residual": 0, "life": 36, "start": datetime.date(2026, 1, 1)}
    amts = [apply(r, add_months(r["start"], k))[1] for k in range(36)]
    assert amts[:35] == [277_778] * 35 and amts[35] == 277_770 and sum(amts) == 10_000_000
    # rounded down: Rp 10.000.000 over 48 months is 208.333 a month; month 48 takes 208.349, no month 49
    q = {"cost": 10_000_000, "residual": 0, "life": 48, "start": datetime.date(2026, 1, 1)}
    amts = [apply(q, add_months(q["start"], k)) for k in range(49)]
    assert [a[1] for a in amts[:47]] == [208_333] * 47 and amts[47][1] == 208_349 and amts[48] is None and book_value(q) == 0
    # catch-up: an asset from January whose first run is March takes three months at once
    c = {"cost": 12_000_000, "residual": 0, "life": 12, "start": datetime.date(2026, 1, 1)}
    assert apply(c, datetime.date(2026, 3, 1)) == (3, 3_000_000)
    # sold at month 12 for 15.000.000 with book value 12.000.000: gain 3.000.000 credited to 49300
    s = {"cost": 24_000_000, "residual": 0, "life": 24, "start": datetime.date(2026, 2, 1)}
    for k in range(12):
        apply(s, add_months(s["start"], k))
    d = disposal(s, 15_000_000)
    assert book_value(s) == 12_000_000 and d["49300"] == -3_000_000 and sum(d.values()) == 0
    # written off with book value 2.000.000: a 2.000.000 debit to 49300
    w = {"cost": 24_000_000, "residual": 0, "life": 24, "start": datetime.date(2026, 2, 1), "acc": 22_000_000}
    assert disposal(w, 0)["49300"] == 2_000_000
    _self_test_declining()
    print("fixed_assets_oracle: ok")


# The acceptance fixture of rangka-apps#174: a Kelompok 2 machine (8 years, saldo menurun 25%) of Rp 100.000.000
# depreciated from January 2026, worked by hand from Pasal 2 ayat (2) and (3): 25% of the book value at the start of
# each year, rounded to the rupiah, the eighth year takes the book value left.
PMK_K2_JANUARY = [(2026, 25_000_000, 75_000_000), (2027, 18_750_000, 56_250_000), (2028, 14_062_500, 42_187_500),
                  (2029, 10_546_875, 31_640_625), (2030, 7_910_156, 23_730_469), (2031, 5_932_617, 17_797_852),
                  (2032, 4_449_463, 13_348_389), (2033, 13_348_389, 0)]
# The same machine from October 2026: the first year is 3/12 of a year and the useful life ends in September 2034,
# whose year takes what is left (the 3/12 ... 9/12 years of the Lampiran's example S, Kelompok 2 from October 2023).
PMK_K2_OCTOBER = [(2026, 6_250_000, 93_750_000), (2027, 23_437_500, 70_312_500), (2028, 17_578_125, 52_734_375),
                  (2029, 13_183_594, 39_550_781), (2030, 9_887_695, 29_663_086), (2031, 7_415_772, 22_247_314),
                  (2032, 5_561_829, 16_685_485), (2033, 4_171_371, 12_514_114), (2034, 12_514_114, 0)]


def _self_test_declining():
    D = datetime.date
    assert declining_years(100_000_000, 96, D(2026, 1, 1)) == PMK_K2_JANUARY
    assert declining_years(100_000_000, 96, D(2026, 10, 1)) == PMK_K2_OCTOBER
    # the four groups' rates: twice the straight-line rate, 12 months a year at most
    for life, rate in ((48, 50), (96, 25), (192, Decimal("12.5")), (240, 10)):
        assert declining_years(1_000_000_000, life, D(2026, 1, 1))[0][1] == 1_000_000_000 * rate / 100
    # the example of the explanation of Pasal 11 ayat (2) UU PPh (as widely quoted): Rp 150.000.000 from January 2009,
    # 4 years at 50%
    assert declining_years(150_000_000, 48, D(2009, 1, 1)) == [(2009, 75_000_000, 75_000_000), (2010, 37_500_000, 37_500_000),
                                                               (2011, 18_750_000, 18_750_000), (2012, 18_750_000, 0)]
    # PMK 72/2023 Lampiran huruf U example 1 (saldo menurun at 10% on Rp 590.490.000 from 2022, 20 years): the
    # Lampiran rounds an unrounded chain for display, this module rounds each year on the book value it holds; the
    # two never differ by more than Rp 2 in any year, and the last year takes what is left either way
    lamp_u = [59_049_000, 53_144_100, 47_829_690, 43_046_721, 38_742_049, 34_867_844, 31_381_060, 28_242_954, 25_418_658,
              22_876_792, 20_589_113, 18_530_202, 16_677_182, 15_009_464, 13_508_517, 12_157_665, 10_941_899, 9_847_709,
              8_862_938, 7_976_644]
    ours = [a for _, a, _ in declining_years(590_490_000, 240, D(2022, 1, 1))]
    assert len(ours) == 20 and all(abs(a - b) <= 2 for a, b in zip(ours[:19], lamp_u[:19])), list(zip(ours, lamp_u))
    # month by month, run by run: the months of each year add up to the PMK table, the last month takes the rest
    for start, table in ((D(2026, 1, 1), PMK_K2_JANUARY), (D(2026, 10, 1), PMK_K2_OCTOBER)):
        a = declining({"cost": 100_000_000, "residual": 0, "life": 96, "start": start})
        per_year, p = {}, start
        while run_line(a, p):
            y = p.year
            per_year[y] = per_year.get(y, 0) + apply(a, p)[1]
            p = add_months(p, 1)
        assert sorted(per_year.items()) == [(y, x) for y, x, _ in table], per_year
        assert book_value(a) == 0 and a["through"] == add_months(start, 95)
    # catch-up never crosses a year end: a run in March for an asset due since November takes November and
    # December; the next run takes January to April
    c = declining({"cost": 48_000_000, "residual": 0, "life": 48, "start": D(2025, 11, 1)})
    assert apply(c, D(2026, 3, 1)) == (2, 4_000_000) and c["through"] == D(2025, 12, 1)
    assert apply(c, D(2026, 4, 1)) == (4, 7_333_333) and c["through"] == D(2026, 4, 1)
    # a revaluation of a straight-line asset: Rp 24.000.000 over 24 months, 12 run, revalued at 18.000.000 over the
    # 12 months left: surplus 6.000.000, then 1.500.000 a month
    r = {"cost": 24_000_000, "residual": 0, "life": 24, "start": D(2026, 1, 1)}
    for k in range(12):
        apply(r, add_months(r["start"], k))
    j = revalue(r, 18_000_000, 12)
    assert j == {"12900": 12_000_000, "12100": -6_000_000, "31400": -6_000_000, "61960": 0} and sum(j.values()) == 0
    assert apply(r, D(2027, 1, 1)) == (1, 1_500_000)
    # a decrease uses the surplus first, the rest is a loss
    j = revalue(r, 10_000_000, 11)
    assert j == {"12900": 1_500_000, "12100": -8_000_000, "31400": 6_000_000, "61960": 500_000} and sum(j.values()) == 0


if __name__ == "__main__":
    _self_test()
