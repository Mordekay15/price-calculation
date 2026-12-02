"""Sheets in stock (Monitor's Saldo) cap each size; the rest comes from another size."""

from core.model import Product
from core.pricing import build_lookup
from core.rect_nesting import rect_options
from core.sheet_cost import cheapest_index

LOOKUP = build_lookup({"t": [{"Paksuus (mm)": "2",
                              "S235 | 1500x3000": 1000.0, "S235 | 1000x2000": 1000.0}]})
# Three fit a 1500 × 3000 sheet, one a 1000 × 2000: six take 2 big sheets.
PARTS = [Product(id="a", width=1400, height=900, qty=6, index=0)]


def _best(stock=None):
    result = rect_options(LOOKUP, "S235", "2", 2.0, PARTS, stock=stock)
    return result.options[cheapest_index(result.options)]


def test_without_stock_the_big_sheet_wins():
    best = _best()
    assert (best.sw, best.sh, best.sheets_needed, best.mix) == (1500, 3000, 2, [])


def test_the_sheets_a_size_lacks_come_from_another_size():
    best = _best({(1500, 3000): 1, (1000, 2000): 10})
    assert not best.short
    assert sorted((m.sw, m.sh, m.sheets_needed) for m in best.mix) == [
        (1000, 2000, 3), (1500, 3000, 1)]


def test_not_enough_stock_anywhere_still_prices_but_marks_short():
    result = rect_options(LOOKUP, "S235", "2", 2.0, PARTS,
                          stock={(1500, 3000): 1, (1000, 2000): 1})
    best = result.options[cheapest_index(result.options)]
    assert best.short


def test_a_last_sheet_charged_in_part_may_come_from_monitors_piece():
    # Monitor counts a partly used sheet as its share (1.56 kpl: one sheet and
    # a piece), as the app charges the last sheet: 1 + 50 % fits in 1.56.
    from dataclasses import replace

    from core.sheet_cost import short_of_stock

    big = next(o for o in rect_options(LOOKUP, "S235", "2", 2.0, PARTS).options
               if (o.sw, o.sh) == (1500, 3000) and not o.mix)
    half = replace(big, last_share=0.5)
    assert half.sheets_needed == 2 and half.sheets_charged == 1.5
    assert short_of_stock(half, {(1500, 3000): 1.56}) == []
    assert short_of_stock(half, {(1500, 3000): 1.4}) == [half]
    assert short_of_stock(big, {(1500, 3000): 1.56}) == [big]     # whole last sheet
