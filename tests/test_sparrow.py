"""The Sparrow module. A small fake solver stands in for the binary, so the
fixed-sheet search and the costing run in milliseconds; one test runs the real
executable when it is installed."""

import math
from collections import Counter

import pytest

from core.geometry import bbox, rotate_translate, signed_area
from core.readers import read_dxf_file
from core.sheet_cost import EdgeGaps
from core.sparrow import (
    SparrowPart,
    SparrowResult,
    _error_message,
    _result,
    find_executable,
    greedy_fixed_sheets,
    part_from_shape,
    run_sparrow,
    sparrow_options,
)
from tests.conftest import dxf_bytes


def square(size=100, quantity=1, name="sq") -> SparrowPart:
    return SparrowPart(part_id=name, quantity=quantity,
                       outer=[(0, 0), (size, 0), (size, size), (0, size)],
                       width_mm=size, height_mm=size)


def fake_solver(instance, *, separation):
    """Stack items in columns as high as the strip, left to right."""
    height = instance["strip_height"]
    x = y = col_w = 0.0
    placements = []
    for item in instance["items"]:
        x0, y0, x1, y1 = bbox(item["shape"]["data"])
        w, h = x1 - x0, y1 - y0
        for _ in range(item["demand"]):
            if y + h > height:
                x, y, col_w = x + col_w, 0.0, 0.0
            placements.append((item["id"], 0.0, (x - x0, y - y0)))
            y += h
            col_w = max(col_w, w)
    return SparrowResult(True, "", placements, x + col_w)


def test_part_from_shape_orients_rings_and_keeps_holes(drawing):
    doc, msp = drawing()
    msp.add_lwpolyline([(0, 0), (0, 200), (300, 200), (300, 0)], close=True)  # clockwise
    msp.add_circle((150, 100), 40)
    part = part_from_shape(read_dxf_file(dxf_bytes(doc), "f", "bracket.dxf").shapes[0], 5)
    assert part.part_id == "bracket" and part.quantity == 5
    assert signed_area(part.outer) > 0                  # counter-clockwise
    assert signed_area(part.holes[0]) < 0               # clockwise
    assert part.shape_dict()["type"] == "polygon"


def test_result_needs_every_requested_item_placed():
    instance = {"items": [{"id": 0, "demand": 2}]}
    placed = lambda n: {"solution": {"strip_width": 50.0, "layout": {"placed_items": [
        {"item_id": 0, "transformation": {"rotation": 90.0, "translation": [1.0, 2.0]}}] * n}}}
    ok = _result(instance, placed(2))
    assert ok.ok and ok.strip_width == 50.0 and ok.placements[0] == (0, 90.0, (1.0, 2.0))
    assert not _result(instance, placed(1)).ok
    assert not _result(instance, placed(0)).ok


def test_error_message_skips_the_backtrace():
    stderr = "Error: Simple polygon must have at least 3 points\n\nStack backtrace:\n   0: foo\n      at src/x.rs"
    assert _error_message(stderr) == "Simple polygon must have at least 3 points"


def test_greedy_fills_a_sheet_then_repeats_the_layout():
    # 100 mm squares on a 250 × 250 sheet: two columns of two fit → 4 per sheet
    pack = greedy_fixed_sheets([square(quantity=10)], 250, 250, run_fn=fake_solver)
    assert pack.ok
    assert [(len(s.placements), s.count) for s in pack.sheets] == [(4, 2), (2, 1)]
    assert pack.sheets_needed == 3
    assert math.isclose(sum(s.used_area * s.count for s in pack.sheets), 10 * 100 * 100)


def made(packing):
    """Pieces of each part a packing cuts."""
    out = Counter()
    for sheet in packing.sheets:
        for pl in sheet.placements:
            out[pl.part_id] += sheet.count
    return dict(out)


def test_mixed_parts_get_a_one_program_plan_next_to_the_fewest_sheets():
    # 4 squares per 250 × 250 sheet. Greedy: 4 sheets over 3 layouts; the
    # fewest sheets in 2 programs (3 a + 1 b ×3, 1 a + 2 b); one program of
    # 2 a + 1 b, cut 5 times, needs a sheet more.
    result = sparrow_options({("2", "S235 | 250x250"): 900.0}, "S235", "2", 2.0,
                             [square(quantity=10, name="a"), square(quantity=5, name="b")],
                             run_fn=fake_solver)
    fewest, kit = result.options
    assert (fewest.sheets_needed, fewest.programs) == (4, 2)
    assert (kit.sheets_needed, kit.programs) == (5, 1)
    assert made(fewest.packing) == made(kit.packing) == {"a": 10, "b": 5}


def test_a_kit_plan_as_good_in_sheets_replaces_the_greedy_one():
    # Greedy: 3 sheets, 3 layouts. Kit 3 a + 1 b ×2 and the rest on one sheet:
    # 3 sheets, 2 programs.
    result = sparrow_options({("2", "S235 | 250x250"): 900.0}, "S235", "2", 2.0,
                             [square(quantity=7, name="a"), square(quantity=3, name="b")],
                             run_fn=fake_solver)
    [option] = result.options
    assert (option.sheets_needed, option.programs) == (3, 2)
    assert made(option.packing) == {"a": 7, "b": 3}


def test_a_long_part_drawn_diagonally_fits_once_laid_along_its_length(drawing):
    # 2900 × 80 at 45° is 2108 × 2108 as drawn: too big for 1500 × 3000 until
    # the reader lays it flat
    doc, msp = drawing()
    msp.add_lwpolyline(rotate_translate([(0, 0), (2900, 0), (2900, 80), (0, 80)], 45, (0, 0)),
                       close=True)
    part = part_from_shape(read_dxf_file(dxf_bytes(doc), "f", "strip.dxf").shapes[0], 3)
    pack = greedy_fixed_sheets([part], 3000, 1500, run_fn=fake_solver)
    assert pack.ok and pack.sheets_needed == 1


def turning_solver(instance, *, separation):
    """Like ``fake_solver``, but each item takes its first allowed rotation."""
    height = instance["strip_height"]
    x = y = col_w = 0.0
    placements = []
    for item in instance["items"]:
        rot = item["allowed_orientations"][0]
        x0, y0, x1, y1 = bbox(rotate_translate(item["shape"]["data"], rot, (0, 0)))
        w, h = x1 - x0, y1 - y0
        for _ in range(item["demand"]):
            if y + h > height:
                x, y, col_w = x + col_w, 0.0, 0.0
            placements.append((item["id"], rot, (x - x0, y - y0)))
            y += h
            col_w = max(col_w, w)
    return SparrowResult(True, "", placements, x + col_w)


def bar_part(drawing, angle, angles, w=2900, h=80):
    """A w × h bar drawn turned by ``angle``, read like an uploaded DXF."""
    doc, msp = drawing()
    msp.add_lwpolyline(rotate_translate([(0, 0), (w, 0), (w, h), (0, h)], angle, (0, 0)),
                       close=True)
    return part_from_shape(read_dxf_file(dxf_bytes(doc), "f", "bar.dxf").shapes[0], 2, angles)


def test_both_nesting_angles_keep_every_quarter_turn(drawing):
    assert bar_part(drawing, 45, (0, 90)).orientations == (0.0, 90.0, 180.0, 270.0)


def test_a_fixed_angle_is_counted_from_the_part_as_its_card_shows_it(drawing):
    # A bar drawn at 30°: the reader lays it along its length, and 0/180 keeps
    # that length along the sheet's long side (the rolling direction).
    part = bar_part(drawing, 30, (0,), w=1000)
    assert part.orientations == (0.0, 180.0)
    pack = greedy_fixed_sheets([part], 3000, 1500, run_fn=turning_solver)
    assert pack.ok
    for pl in pack.sheets[0].placements:
        edges = list(zip(pl.outer, pl.outer[1:] + pl.outer[:1]))
        (x1, y1), (x2, y2) = max(edges, key=lambda e: math.dist(*e))   # a long side
        assert math.isclose(math.degrees(math.atan2(y2 - y1, x2 - x1)) % 180, 0, abs_tol=1e-6)


def test_a_fixed_angle_may_not_turn_a_part_to_fit(drawing):
    # 400 × 1600 drawn standing lies down as 1600 × 400: along the rolling
    # direction it fits; across it would be 1600 high, which it may not turn
    # out of
    standing = lambda angles: bar_part(drawing, 0, angles, w=400, h=1600)  # noqa: E731
    assert greedy_fixed_sheets([standing((0,))], 3000, 1500, run_fn=turning_solver).ok
    pack = greedy_fixed_sheets([standing((90,))], 3000, 1500, run_fn=turning_solver)
    assert not pack.ok and pack.reason == "bar (400 × 1600 mm) ei mahdu"


def test_greedy_reports_a_part_too_big_for_the_sheet():
    pack = greedy_fixed_sheets([square(size=300, name="big")], 250, 250, run_fn=fake_solver)
    assert not pack.ok and pack.reason == "big (300 mm) ei mahdu"


def test_sparrow_options_prices_with_the_given_solver():
    lookup = {("2", "S235 | 1000x2000"): 900.0}
    events = []
    result = sparrow_options(lookup, "S235", "2", 2.0, [square(quantity=10)], run_fn=fake_solver,
                             on_progress=lambda kind, **kw: events.append(kind))
    option = result.options[0]
    assert option.sheets_needed == 1 and option.last_share < 1
    # 10 × 0.01 m² of the 2 m² sheet, of which the share charged
    assert math.isclose(option.utilization, 0.05 / option.last_share)
    assert math.isclose(option.total_eur, 28.8 * option.last_share)    # 32 kg × 900 €/tn
    assert events[0] == "size" and "sheet" in events


def test_the_sheet_is_nested_once_with_the_short_side_as_strip_height():
    nested = set()
    result = sparrow_options({("2", "S235 | 1000x2000"): 900.0}, "S235", "2", 2.0,
                             [square(quantity=6)], run_fn=fake_solver,
                             on_progress=lambda kind, **kw: kind == "sheet" and nested.add(
                                 (kw["w"], kw["h"])))
    packing = result.options[0].packing
    assert (packing.draw_w, packing.draw_h) == (2000, 1000)
    assert nested == {(2000, 1000)}


def test_edge_gaps_shrink_the_strip_sparrow_fills():
    result = sparrow_options({("2", "S235 | 1000x2000"): 900.0}, "S235", "2", 2.0,
                             [square(quantity=6)], run_fn=fake_solver,
                             edges=EdgeGaps(top=10, bottom=20, left=30, right=40))
    packing = result.options[0].packing
    assert (packing.x0, packing.y0, packing.eff_w, packing.eff_h) == (30, 10, 1930, 970)


def test_the_strip_is_padded_by_the_gap_and_parts_moved_back():
    seen = {}

    def solver(instance, *, separation):
        seen["strip_height"] = instance["strip_height"]
        return fake_solver(instance, separation=separation)

    # the fake solver ignores the gap and places at the strip's corner (0, 0);
    # moved back by the 10 mm pad, that lands outside the sheet and is dropped
    pack = greedy_fixed_sheets([square(quantity=1)], 1000, 500, run_fn=solver,
                               separation=10.0)
    assert seen["strip_height"] == 520
    assert not pack.ok


@pytest.mark.sparrow
def test_real_sparrow_lets_parts_touch_the_sheet_edge():
    exe = find_executable()
    if exe is None:
        pytest.skip("Sparrow executable not found")

    def run_fn(instance, *, separation):
        return run_sparrow(instance, executable=exe, time_limit_sec=2,
                           min_item_separation=separation)

    # Two 100 mm squares with a 10 mm gap need 210 × 100; with the gap at the
    # sheet edges too they would need 230 × 120. The 212 × 102 sheet (2 mm of
    # slack for the solver) holds both only without the edge gap.
    pack = greedy_fixed_sheets([square(quantity=2)], 212, 102, run_fn=run_fn, separation=10.0)
    assert pack.ok and pack.sheets_needed == 1
    boxes = sorted(bbox(p.outer) for p in pack.sheets[0].placements)
    gap = boxes[1][0] - boxes[0][2]
    assert 10 - 0.5 <= gap and boxes[1][2] <= 212 + 0.5


@pytest.mark.sparrow
def test_real_sparrow_binary():
    exe = find_executable()
    if exe is None:
        pytest.skip("Sparrow executable not found")
    instance = {"name": "t", "strip_height": 1000.0, "items": [
        {"id": 0, "demand": 3, "shape": {"type": "simple_polygon",
                                         "data": [[0, 0], [300, 0], [300, 200], [0, 200]]}}]}
    result = run_sparrow(instance, executable=exe, time_limit_sec=2, seed=0)
    assert result.ok and len(result.placements) == 3
    assert 199 < result.strip_width < 301
    bad = {**instance, "items": [{**instance["items"][0], "shape": {"type": "simple_polygon", "data": [[0, 0], [1, 0]]}}]}
    assert "at least 3 points" in run_sparrow(bad, executable=exe, time_limit_sec=2).message


def test_a_ring_that_crosses_itself_is_made_simple_for_sparrow():
    from core.geometry import area, first_crossing, untangle
    from core.sparrow import SparrowPart

    square = [(0, 0), (100, 0), (100, 50), (0, 50)]
    assert untangle(square + [(0, 0)]) == square                  # simple: unchanged
    # A line drawn twice (out to x=120 and back) and a small twist on the
    # top edge: Sparrow said "Simple polygon contains intersecting edges".
    spike = [(0, 0), (100, 0), (120, 0), (100, 0), (100, 50), (60, 50),
             (55, 55), (55, 45), (50, 50), (0, 50)]
    assert first_crossing(spike) is not None
    fixed = untangle(spike)
    assert first_crossing(fixed) is None
    assert abs(area(fixed) - 5000) < 30
    shape = SparrowPart("p", 1, spike, holes=[[(10, 10), (20, 20), (20, 10), (10, 20)]]
                        ).shape_dict()
    outer, (hole,) = shape["data"]["outer"], shape["data"]["inner"]
    assert first_crossing([tuple(p) for p in outer]) is None
    assert first_crossing([tuple(p) for p in hole]) is None


def _summary(result):
    return [(o.sw, o.sh, o.sheets_needed, round(o.total_eur, 6), o.programs, len(o.mix))
            for o in result.options]


def test_sizes_nested_at_once_give_the_same_options_in_the_same_order():
    import threading
    import time

    sizes = ["1000x2000", "1250x2500", "1500x3000", "1000x3000", "1250x3000"]
    lookup = {("2", f"S235 | {s}"): 900.0 + i for i, s in enumerate(sizes)}
    parts = [square(size=230, quantity=17, name="a"), square(size=410, quantity=9, name="b")]
    at_once, most = [0], [0]
    lock = threading.Lock()

    def slow_solver(instance, *, separation):
        with lock:
            at_once[0] += 1
            most[0] = max(most[0], at_once[0])
        time.sleep(0.002)               # long enough for the sizes to overlap
        try:
            return fake_solver(instance, separation=separation)
        finally:
            with lock:
                at_once[0] -= 1

    one = sparrow_options(lookup, "S235", "2", 2.0, parts, run_fn=fake_solver)
    events = []
    three = sparrow_options(lookup, "S235", "2", 2.0, parts, run_fn=slow_solver, parallel=3,
                            on_progress=lambda kind, **kw: events.append((kind, kw.get("index"))))
    assert _summary(three) == _summary(one)
    assert most[0] > 1
    assert sorted(i for k, i in events if k == "size_done") == list(range(len(sizes)))


def test_an_error_in_one_size_stops_the_parallel_nesting():
    sizes = ["1000x2000", "1250x2500", "1500x3000"]
    lookup = {("2", f"S235 | {s}"): 900.0 for s in sizes}

    def failing(instance, *, separation):
        raise RuntimeError("no answer")

    with pytest.raises(RuntimeError):
        sparrow_options(lookup, "S235", "2", 2.0, [square(quantity=4)], run_fn=failing,
                        parallel=2)


def test_run_sparrow_passes_the_thread_count(monkeypatch, tmp_path):
    import core.sparrow as sp

    seen = {}

    def fake_popen(args, **kw):
        seen["args"] = args
        raise OSError("not started")

    monkeypatch.setattr(sp.subprocess, "Popen", fake_popen)
    run_sparrow({"items": []}, executable="sparrow", threads=2)
    assert seen["args"][-2:] == ["--workers", "2"]
    run_sparrow({"items": []}, executable="sparrow", threads=None)
    assert "--workers" not in seen["args"]


def test_a_stopped_run_kills_sparrow(tmp_path):
    """The stop button sets ``cancel``: the running Sparrow is killed at once
    and the run raises ``Cancelled``; a run asked after that never starts."""
    import os
    import sys
    import threading
    import time

    from core.sparrow import Cancelled

    if os.name == "nt":
        pytest.skip("uses a shell script as Sparrow")
    slow = tmp_path / "slow_sparrow"
    slow.write_text(f"#!/bin/sh\nexec {sys.executable} -c 'import time; time.sleep(60)'\n")
    slow.chmod(0o755)
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()
    start = time.monotonic()
    with pytest.raises(Cancelled):
        run_sparrow({"items": []}, executable=str(slow), time_limit_sec=60, cancel=cancel)
    assert time.monotonic() - start < 5
    with pytest.raises(Cancelled):
        run_sparrow({"items": []}, executable=str(slow), cancel=cancel)
