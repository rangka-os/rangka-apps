# Fixed assets: declining balance, movements and revaluation (module fixed_assets 1.2)

rangka-apps#174 (part of #163). Module `fixed_assets` 1.1 depreciates every asset straight line. 1.2 adds three
things, in `.rk` alone:

1. **Declining balance** (saldo menurun), the second method Indonesian tax law allows for non-building assets.
2. **Pindah aset** (`asset_movement`): an asset moves to another outlet or cost center.
3. **Revaluasi aset** (`asset_revaluation`): an asset is restated at its fair value.

**Straight line stays the default.** A category or asset without a method is straight line, and so is every register row
made before 1.2. Straight-line assets are listed, depreciated and journaled exactly as in 1.1: the straight-line
expression in the run flows is unchanged (`scripts/gen_depreciation_flows.py` writes it as it was). Accounting 1.24 adds
the two accounts and the two journals below.

## Source

What the module implements comes from the regulation itself: Peraturan Menteri Keuangan Nomor 72 Tahun 2023 tentang
Penyusutan Harta Berwujud dan/atau Amortisasi Harta Tak Berwujud untuk Keperluan Perpajakan, downloaded from JDIH
Kemenkeu (`https://jdih.kemenkeu.go.id/api/download/46cededa-86ae-4cc9-93e5-b6bef8892074/2023pmkeuangan072.pdf`, read
2026-12-16). It implements Pasal 11 of the Income Tax Law (UU PPh) as amended by UU HPP; we did not fetch the Law
separately, and the PMK repeats its table word for word.

- **Pasal 2 ayat (1)**: straight line, "dalam bagian-bagian yang sama besar selama masa manfaat".
- **Pasal 2 ayat (2)**: non-building assets may instead be depreciated "dalam bagian-bagian yang menurun selama masa
  manfaat, yang dihitung dengan cara menerapkan tarif penyusutan atas nilai sisa buku, dan pada akhir masa manfaat
  nilai sisa buku disusutkan sekaligus", provided the business applies it consistently (taat asas).
- **Pasal 2 ayat (3)**, the table:

  | Group | Useful life | Straight line (ayat 1) | Declining balance (ayat 2) |
  | --- | --- | --- | --- |
  | Kelompok 1 | 4 years | 25% | 50% |
  | Kelompok 2 | 8 years | 12,5% | 25% |
  | Kelompok 3 | 16 years | 6,25% | 12,5% |
  | Kelompok 4 | 20 years | 5% | 10% |
  | Bangunan permanen | 20 years | 5% | none |
  | Bangunan tidak permanen | 10 years | 10% | none |

- **Pasal 5 ayat (1)**: depreciation starts in the month of the expenditure ("dimulai pada bulan dilakukannya
  pengeluaran"). Exceptions are an asset still being built (the month it is finished) and, with DJP approval, the month
  the asset is first used or produces income.
- **Pasal 6 ayat (1)**: buildings are depreciated straight line only.
- **Lampiran, example S** (a Kelompok 2 boat from October 2023): the first tax year counts 3/12 of a year, and the year
  the useful life ends counts the remaining 9/12. **Lampiran, example U** (amortisation at 10% declining balance): the
  rate applies to the book value each year, and the last year takes the whole remainder.

## Declining balance

| Where | Field | Values |
| --- | --- | --- |
| Category (`asset_category`) | `depreciation_method` | `straight` (default), `declining` |
| Asset (`fixed_asset`) | `depreciation_method` | defaults to the category's; empty means straight |
| Register (`asset_book`) | `depreciation_method`, `useful_life_months`, `life_end`, `year_basis`, `year_from` | written by the flows only |

**The rate is twice the straight-line rate**, 24 / useful life in months a year. With the group lives this gives the
PMK's 50%, 25%, 12,5% and 10%. The asset's own useful life sets the rate. Nobody types a rate, so the rate and the life
can never disagree.

**Calendar years.** The rate applies to the book value at the start of each calendar year (the tax year, January to
December). In the first year that is the cost, or the cost less any depreciation recorded before the books started. The
first year is pro rata by month from the month depreciation starts. For a Kelompok 2 asset bought in October, the first
year is 3/12 x 25%.

**Starting month.** A declining-balance asset starts in the month it was bought, by default and as Pasal 5 says. It may
also start later, for example when it is first used. Straight line keeps its 1.1 default, the month after purchase. An
asset drafted from a vendor bill starts the month after the bill, because it has no method when the draft is made;
finance sets *Mulai disusutkan* to the bill's month when it picks declining balance.

**The last year.** The useful life ends `useful_life_months` after the start (`life_end`, the first day of its last
month). In that month the whole book value left is depreciated at once (*disusutkan sekaligus*), so that year's total
is the remainder, as in the PMK's tables. An old asset (source `opening`) counts its life from the month it was bought.

**Monthly accrual.** The books close every month, so a run books each month's share. Within a year, the depreciation
through month *k* (counted from the year's first month) is round(basis x 2k / life), rounded half up to the rupiah.
That is a twelfth of the yearly rate per month. A month books the difference between its total and the previous
month's, so the months of a year add up to exactly that year's PMK amount. Every month of the last year except the
final one uses the same formula, and the final month takes the rest. The arithmetic is integer only:
round_half_up(x / y) = (2x + y) / (2y).

**Catch-up.** As with straight line, a run catches up months that never had a run. A declining-balance line stops at
December of its first month's year, because the next year needs a new basis. An asset more than a year behind therefore
catches up one calendar year per run. The line records the last month it covers (`depreciation_line.through`) and the
basis it used (`basis`, `basis_from`). Cancelling the run puts back the register's previous basis (`prev_basis`,
`prev_basis_from`).

**Rules.**
- `declining_not_building`: no building category or asset uses declining balance (Pasal 6).
- `declining_no_residual`: declining balance has no residual value, because the last year takes the book value left.
- `declining_life`: declining balance needs a useful life of at least 24 months, so the yearly rate is at most 100%.

### Fixture: Kelompok 2, Rp 100.000.000

The acceptance case is a Kelompok 2 machine (8 years, 25%) of Rp 100.000.000, depreciated from January. The table was
worked by hand from Pasal 2 and checked by `tests/fixed_assets_oracle.py` (`PMK_K2_JANUARY`):

| Year | Basis (book value 1 Jan) | Rate | Depreciation | Book value 31 Dec |
| --- | --- | --- | --- | --- |
| 1 | 100.000.000 | 25% | 25.000.000 | 75.000.000 |
| 2 | 75.000.000 | 25% | 18.750.000 | 56.250.000 |
| 3 | 56.250.000 | 25% | 14.062.500 | 42.187.500 |
| 4 | 42.187.500 | 25% | 10.546.875 | 31.640.625 |
| 5 | 31.640.625 | 25% | 7.910.156 | 23.730.469 |
| 6 | 23.730.469 | 25% | 5.932.617 | 17.797.852 |
| 7 | 17.797.852 | 25% | 4.449.463 | 13.348.389 |
| 8 | 13.348.389 | all at once | 13.348.389 | 0 |

Bought in October instead (`PMK_K2_OCTOBER`), the first year is 3/12 (6.250.000). The useful life then ends in
September of the ninth calendar year, and that year takes the remaining 12.514.114. The oracle also checks the example
of the explanation of Pasal 11 ayat (2) of the UU PPh (Rp 150.000.000 at 50%: 75.000.000, 37.500.000, 18.750.000 and
18.750.000 at once; taken from the widely quoted explanation, not re-read from the Law for this change). It checks the Lampiran's example U too. That table rounds an unrounded chain for display, while
this module rounds each year on the book value it actually holds, so a few years differ by Rp 1 to Rp 2; the oracle
allows Rp 2 and the last year takes the remainder either way.

`tests/day_one_fixed_assets.py` (demo-sewa) runs the module month by month against the oracle:
- the Rp 100.000.000 Kelompok 2 machine from October 2023: 6.250.000 in 2023, 23.437.500 in 2024, 17.578.125 in 2025;
- a Rp 40.000.000 Kelompok 1 laptop from October 2022, its whole life: 5.000.000, 17.500.000, 8.750.000 and 4.375.000,
  then 4.375.000 in 2026, with September 2026 taking all that is left;
- the catch-up of 2022 in a 2023 run.

## Pindah aset (asset_movement)

An asset moves to another outlet (`to_outlet`, by default where it is) or cost center (`to_cost_center`; empty means the
new outlet's cost center, as when an asset is submitted). The values are read from the register while the document is
a draft and frozen at submit: where the asset was, its cost, its depreciation, the last month depreciated and its last
move.

- **Submit** (`asset_movement_on_submit`): the register row takes the new outlet and cost center, and `last_movement`
  points at the document. Every run after that books the asset's depreciation there. The submit is refused
  (`move_stale`) when the register changed since the draft.
- **Journal** (`gl_asset_movement_post`, accounting 1.25): the cost (1-2100) and the accumulated depreciation (1-2900)
  leave the old outlet and cost center and enter the new ones at the same amounts. The voucher nets to 0 per account, so
  there is **no gain or loss**, and each outlet's balance sheet carries the assets that are there.
- **From the move date.** Depreciation is booked by month. The run of a month books the asset where it is when the run
  is made, so the month of the move belongs to the new outlet. A move is therefore dated on or after the last day of
  the asset's last depreciated month (`after_last_run`, as a disposal is), and never in the future (`not_future`). It
  must change something (`moves_somewhere`).
- **Cancel** (`asset_movement_on_cancel`): only the asset's latest event cancels. The cancel is refused
  (`move_not_latest`) once a run has depreciated the asset at its new place, or it was moved again, revalued, sold or
  written off. Otherwise the asset goes back where it came from and the journal is reversed.

A run line also checks the asset's cost center when it is submitted, beside its outlet and project. A draft made before
a move is therefore refused as stale (`run_stale`) rather than booked at the old place.

## Revaluasi aset (asset_revaluation)

An asset is restated at its fair value (`new_value`, with the appraiser in `appraiser`), using the revaluation model of
SAK (PSAK 16) and the elimination method.

| Account | Amount |
| --- | --- |
| 1-2900 Akumulasi penyusutan | + the accumulated depreciation (eliminated) |
| 1-2100 Aset tetap | new value - cost |
| 3-1400 Surplus revaluasi aset tetap (new, equity) | - surplus change |
| 6-1960 Rugi revaluasi aset tetap (new, expense) | + loss |

**Increases and decreases.** An increase goes to the surplus. A decrease first takes back this asset's own surplus
(`asset_book.revaluation_surplus`), and the rest is a loss (PSAK 16 ¶39-40). The surplus stays in equity when the asset
is later sold; PSAK 16 ¶41 allows, but does not require, moving it to retained earnings, and the chart has no retained
earnings account to move it to.

**The new basis.** From the asset's next month not yet depreciated (`next_month`), the register row starts again. Its
cost is the new value and its depreciation is 0. It is depreciated over `remaining_months`, which defaults to what was
left: for straight line, the months its book value still needed; for declining balance, the months up to `life_end`.
- Straight line: (new value - residual) / remaining_months a month (`new_monthly`).
- Declining balance: the same rate on the new value for the rest of that year, a new basis each year after, the useful
  life ending remaining_months later.

**Rules.** A revaluation is dated like a disposal, on or after the end of the last depreciated month and never in the
future. The new value must be above the residual and different from the book value, and must leave a monthly amount
above 0. The submit is refused (`revaluation_stale`) when the register changed since the draft.

**Cancel.** Only the asset's latest event cancels (`revaluation_not_latest`). The cancel puts back every value the
revaluation changed: cost, depreciation, monthly amount, life end, year basis and surplus. While a revaluation stands,
the runs up to the month before it cannot be cancelled (`run_revalued`, through `asset_book.revalued_after`), because
their depreciation was eliminated. A revalued or moved asset cannot be cancelled either (`fixed_asset_on_cancel`).

## Decisions

- **Book declining balance in the books, not only for tax.** A business that chooses saldo menurun for tax usually wants
  its books to match, so the fiscal correction disappears. The method is per category (the default) and per asset.
- **Rate = 2 / useful life in years**, not a free percent. It reproduces the PMK table for the four groups and keeps
  the life and the rate consistent.
- **Calendar years and monthly accrual.** The PMK's figures are per tax year. The module books a twelfth of the yearly
  rate a month, rounded on the running total, so every year matches the table and no month carries a large catch-up.
  The whole remainder lands in the final month of the useful life ("disusutkan sekaligus"), and the final year's total
  equals the table.
- **Per-year rounding on the real book value.** The rate applies to the rupiah the books hold at the start of the year,
  as a tax return does, rather than to an unrounded chain.
- **A move is a document at book value with a journal**, not an edit of the asset. The register row changes only through
  a submitted, cancellable document, and the outlet balance sheets stay right.
- **Monthly granularity for moves.** A run books a month in one place, the place at the run. A move dated mid-month
  gives the whole month to the new outlet.
- **Revaluation decreases go to profit and loss beyond the surplus** (PSAK 16), instead of refusing a decrease.
- **Only the latest event of an asset cancels** (run, move, revaluation, disposal). Each one rewrites the register
  row, and the previous values are frozen on the document itself.

## Limits

- An old asset brought in mid-year with declining balance uses its book value when brought in as the basis for the
  rest of that year. Bring declining-balance assets in at a year end.
- A declining-balance asset more than a year behind catches up one calendar year per run.
- Fiscal revaluation (PMK 79/2021, a different regime with its own final tax) is not modelled. The revaluation here is
  the commercial one.
