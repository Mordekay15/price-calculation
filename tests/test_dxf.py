"""The DXF reader: what is the part, and when is a file refused."""

import math

import pytest

from core.dxf import NOT_READ, read_dxf
from core.geometry import min_area_angle, point_in_polygon, rotate_translate
from tests.conftest import dxf_bytes, rect


def part_of(doc, layers=None):
    return read_dxf(dxf_bytes(doc), "part.dxf").part(layers)


# ── Clean drawings ────────────────────────────────────────────────────────────

def test_plate_with_a_hole(drawing):
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    msp.add_circle((150, 100), 40)
    report = part_of(doc)
    assert report.problems == []
    assert (round(report.outline.width_mm, 3), round(report.outline.height_mm, 3)) == (300, 200)
    assert len(report.holes) == 1
    # curves are flattened to segments within 0.2 mm, so a Ø80 hole comes out
    # about 0.5 % smaller than πr²
    assert math.isclose(report.holes[0].area_mm2, math.pi * 40 ** 2, rel_tol=1e-2)


def test_windows_line_ends_and_a_broken_file_read_the_same(drawing):
    """CRLF files (Pro/ENGINEER) and files only ``recover`` can read give the
    same part as a clean one."""
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    clean = dxf_bytes(doc)
    crlf = clean.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    broken = clean.replace(b"EOF", b"")          # no end marker
    for data in (crlf, broken):
        report = read_dxf(data, "part.dxf").part()
        assert report.problems == []
        assert (round(report.outline.width_mm), round(report.outline.height_mm)) == (300, 200)


def test_outline_drawn_as_separate_lines_is_chained(drawing):
    doc, msp = drawing()
    for a, b in [((0, 0), (400, 0)), ((400, 0), (400, 100)), ((400, 100), (100, 100)),
                 ((100, 100), (100, 300)), ((100, 300), (0, 300)), ((0, 300), (0, 0))]:
        msp.add_line(a, b)
    report = part_of(doc)
    assert report.problems == []
    assert math.isclose(report.outline.area_mm2, 60_000)


@pytest.mark.parametrize("layer", ["FRAME", "INFO", "Title_Block", "DIM", "BEND_UP"])
def test_furniture_layers_are_left_out_by_name(drawing, layer):
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    doc.layers.add(layer)
    rect(msp, -50, -50, 400, 300, layer=layer)
    dxf = read_dxf(dxf_bytes(doc), "part.dxf")
    assert layer not in dxf.suggested_layers()
    report = dxf.part()
    assert report.problems == [] and round(report.outline.width_mm) == 300


def test_the_layer_choice_can_be_changed(drawing):
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200, layer="CUT")
    rect(msp, 400, 0, 100, 100, layer="EXTRA")
    dxf = read_dxf(dxf_bytes(doc), "part.dxf")
    assert round(dxf.part({"EXTRA"}).outline.width_mm) == 100


def test_a_drawing_sheets_many_outside_shapes_are_counted_not_all_kept(drawing):
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    for i in range(400):                       # dimension ticks, text strokes…
        msp.add_lwpolyline([(400 + i, 0), (400 + i, 5), (401 + i, 5)] * 5)
    report = part_of(doc)
    assert report.dropped_count == 400
    assert sum(map(len, report.dropped)) <= 5000 < 400 * 15


def test_detail_views_outside_the_part_are_dropped(drawing):
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    msp.add_circle((450, 100), 30)          # a detail view next to the part
    msp.add_line((400, 300), (500, 300))    # a stray line
    report = part_of(doc)
    assert report.problems == [] and len(report.dropped) == 2
    assert round(report.outline.width_mm) == 300


def test_dashed_and_bend_lines_are_drawn_not_cut(drawing):
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    msp.add_line((0, 100), (300, 100), dxfattribs={"linetype": "DASHED"})
    doc.layers.add("BEND")
    msp.add_line((150, 0), (150, 200), dxfattribs={"layer": "BEND"})
    report = part_of(doc)
    assert report.problems == [] and len(report.reference_lines) == 2


def test_part_inside_a_block_is_read(drawing):
    doc, msp = drawing()
    block = doc.blocks.new("PART")
    rect(block, 0, 0, 300, 200)
    msp.add_blockref("PART", (10, 10))
    report = part_of(doc)
    assert report.problems == [] and round(report.outline.width_mm) == 300


def test_countersink_and_thread_symbol_are_marks_of_their_hole(drawing):
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    msp.add_circle((100, 100), 5.25)              # countersink Ø10.5 …
    msp.add_circle((100, 100), 2.75)              # … around the Ø5.5 through hole
    msp.add_circle((200, 100), 1.65)              # M4 tap hole Ø3.3
    msp.add_arc((200, 100), 2.0, 255, 195)        # ISO thread symbol: ¾ circle Ø4
    report = part_of(doc)
    assert report.problems == []
    assert len(report.holes) == 2                  # Ø10.5 and Ø3.3
    assert len(report.reference_lines) == 2        # inner Ø5.5 + the thread arc


def test_thread_drawn_as_circle_plus_symbol_as_in_pro_engineer(drawing):
    # Pro/ENGINEER draws an M4 thread as a full Ø4 circle, the ¾-circle symbol
    # of the same Ø4, and the Ø3.3 tap hole inside — all concentric. After
    # flattening, the arc can come out a hair smaller than the circle.
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    msp.add_circle((200, 100), 2.0)
    msp.add_arc((200, 100), 1.995, 255, 195)
    msp.add_circle((200, 100), 1.65)
    report = part_of(doc)
    assert report.problems == []
    assert len(report.holes) == 1 and len(report.reference_lines) == 2


# ── Units ─────────────────────────────────────────────────────────────────────

def test_unit_from_the_header_is_applied(drawing):
    doc, msp = drawing(units=1)                    # inches
    rect(msp, 0, 0, 10, 5)
    report = part_of(doc)
    assert math.isclose(report.outline.width_mm, 254) and report.unit_label == "tuuma"


def test_unit_from_a_text_label(drawing):
    doc, msp = drawing(units=0)
    rect(msp, 0, 0, 12, 8)
    msp.add_text('Un="inch"')
    dxf = read_dxf(dxf_bytes(doc), "part.dxf")
    assert dxf.problems == [] and not dxf.unit_guessed
    assert math.isclose(dxf.part().outline.width_mm, 12 * 25.4)


def test_unit_from_an_iso_sheet_size(drawing):
    doc, msp = drawing(units=0)
    doc.layers.add("FORMAT")
    rect(msp, 0, 0, 840, 594, layer="FORMAT")      # an A1 drawing sheet
    rect(msp, 100, 100, 300, 200)
    dxf = read_dxf(dxf_bytes(doc), "part.dxf")
    assert dxf.problems == [] and not dxf.unit_guessed and dxf.unit_label == "mm"
    assert round(dxf.part().outline.width_mm) == 300


def test_no_unit_anywhere_is_guessed_as_mm(drawing):
    doc, msp = drawing(units=0)
    rect(msp, 0, 0, 300, 200)
    dxf = read_dxf(dxf_bytes(doc), "part.dxf")
    assert dxf.unit_guessed and dxf.unit_label == "mm" and dxf.problems == []
    assert round(dxf.part().outline.width_mm) == 300


def test_no_unit_in_an_imperial_drawing_is_guessed_as_inch(drawing):
    doc, msp = drawing(units=0)
    doc.header["$MEASUREMENT"] = 0
    rect(msp, 0, 0, 10, 5)
    dxf = read_dxf(dxf_bytes(doc), "part.dxf")
    assert dxf.unit_guessed and dxf.unit_label == "tuuma"
    assert math.isclose(dxf.part().outline.width_mm, 254)


# ── CAD export noise (from real Inventor flat patterns) ──────────────────────

def test_zero_length_stubs_in_the_outline_are_chained_through(drawing):
    # Inventor leaves 0.004 mm lines between outline segments; each one used to
    # be read as a closed loop and, the outline broken there, picked as a
    # zero-area outline.
    doc, msp = drawing()
    for a, b in [((0, 0), (300, 0)), ((300, 0), (300, 200)), ((300, 200), (150.0264, 200)),
                 ((150.0264, 200), (150.022, 200)), ((150.022, 200), (0, 200)), ((0, 200), (0, 0))]:
        msp.add_line(a, b)
    report = part_of(doc)
    assert report.problems == []
    assert math.isclose(report.outline.area_mm2, 60_000, rel_tol=1e-6)


def test_ends_a_hair_apart_across_a_grid_border_still_meet(drawing):
    # 1578.023 and 1578.047 are 0.024 mm apart but round to different 0.05 mm cells.
    doc, msp = drawing()
    rect(msp, 1500, 0, 200, 100)
    for a, b in [((1578.023, 57.267), (1578.023, 59.767)), ((1578.023, 59.767), (1556.036, 59.765)),
                 ((1556.036, 59.765), (1556.036, 57.265)), ((1556.036, 57.265), (1578.047, 57.267))]:
        msp.add_line(a, b)
    report = part_of(doc)
    assert report.problems == []
    assert len(report.holes) == 1


def test_a_hole_edge_overshooting_its_corner_is_not_a_self_crossing(drawing):
    # The bottom edge runs 0.023 mm past the right edge: snapped onto the corner.
    doc, msp = drawing()
    rect(msp, 0, 0, 400, 100)
    for a, b in [((305.13070048986242, 57.2667633604561317), (305.1305034145744912, 59.7667633527499618)),
                 ((305.1305034145744912, 59.7667633527499618), (283.1429760329447731, 59.7650273349572032)),
                 ((283.1429760329447731, 59.7650273349572032), (283.143173088236324, 57.2650273426273628)),
                 ((305.153761142550195, 57.2667764654256288), (283.1345494911570881, 57.2650404462652602))]:
        msp.add_line(a, b)
    report = part_of(doc)
    assert report.problems == []
    assert len(report.holes) == 1


def test_collinear_edges_of_a_long_outline_do_not_cross(drawing):
    # Two top edges on the same line, a picometre apart in y, 2 m long.
    doc, msp = drawing()
    msp.add_lwpolyline([(2251.25, 206.2746068139259), (2251.25, 0.96), (0.09, 0.96),
                        (0.09, 206.2746068139328), (287.13, 206.2746068139281),
                        (288.63, 207.77), (295.63, 207.77),
                        (297.13, 206.2746068139281)], close=True)
    assert part_of(doc).problems == []


def test_a_nearly_straight_tiny_arc_does_not_cross_itself(drawing):
    # An Inventor bulge of 1e-5 over a 0.065 mm chord flattens into four
    # 0.016 mm segments on almost one line; non-neighbours touch that line
    # but cannot cross (ITM-072574).
    doc, msp = drawing()
    msp.add_lwpolyline([(1358.1120566320319, 41.6609813251880, 1.21656677019e-05),
                        (1358.1109486234379, 41.5956124246452, 0),
                        (1378.1138565258350, 41.5956124246448, 0),
                        (1378.1138565258350, 300, 0),
                        (1358.1120566320319, 300, 0)], format="xyb", close=True)
    assert part_of(doc).problems == []


def test_a_part_drawn_diagonally_is_laid_along_its_length(drawing):
    # A 2900 × 80 bar with a hole, drawn at 45°: 2108 × 2108 as drawn
    doc, msp = drawing()
    bar = rotate_translate([(0, 0), (2900, 0), (2900, 80), (0, 80)], 45, (0, 0))
    msp.add_lwpolyline(bar, close=True)
    msp.add_circle(rotate_translate([(1450, 40)], 45, (0, 0))[0], 20)
    report = part_of(doc)
    assert report.problems == []
    assert (round(report.outline.width_mm), round(report.outline.height_mm)) == (2900, 80)
    assert point_in_polygon(report.holes[0].points[0], report.outline.points)


def test_a_lying_part_is_left_as_drawn(drawing):
    doc, msp = drawing()
    rect(msp, 10, 20, 300, 80)
    report = part_of(doc)
    assert report.outline.points[0] == (10, 20)
    assert (report.outline.width_mm, report.outline.height_mm) == (300, 80)


def test_a_standing_part_is_laid_down_exactly(drawing):
    doc, msp = drawing()
    rect(msp, 10, 20, 80, 300)
    report = part_of(doc)
    assert (report.outline.width_mm, report.outline.height_mm) == (300, 80)   # no round-off


def test_min_area_angle_lays_the_long_side_horizontal():
    for angle in (0, 30, 45, 120):
        bar = rotate_translate([(0, 0), (500, 0), (500, 40), (0, 40)], angle, (0, 0))
        turned = rotate_translate(bar, min_area_angle(bar), (0, 0))
        xs, ys = [p[0] for p in turned], [p[1] for p in turned]
        assert math.isclose(max(xs) - min(xs), 500, abs_tol=1e-6)
        assert math.isclose(max(ys) - min(ys), 40, abs_tol=1e-6)


# ── Refused, with a reason ────────────────────────────────────────────────────

def refused(doc) -> str:
    report = part_of(doc)
    assert report.problems, "expected the part to be refused"
    return " ".join(report.problems)




def test_gap_in_the_outline(drawing):
    doc, msp = drawing()
    for a, b in [((0, 0), (300, 0)), ((300, 0), (300, 200)), ((300, 200), (0, 200)), ((0, 200), (0, 2))]:
        msp.add_line(a, b)
    assert "ääriviivaa ei löytynyt" in refused(doc)


def test_gap_in_a_hole(drawing):
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    for a, b in [((100, 50), (200, 50)), ((200, 50), (200, 150)), ((200, 150), (100, 150)), ((100, 150), (100, 55))]:
        msp.add_line(a, b)
    assert "ei sulkeudu" in refused(doc)


def test_straight_slits_inside_the_part_are_cut_not_refused(drawing):
    # A louvred flat pattern (3axd50000036018_3.dxf): rows of single lines.
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    for y in (50, 70, 90):
        msp.add_line((100, y), (200, y))
    report = part_of(doc)
    assert report.problems == []
    assert len(report.open_lines) == 3
    assert round(report.cut_length_mm) == 1000 + 300


def test_self_crossing_outline(drawing):
    doc, msp = drawing()
    msp.add_lwpolyline([(0, 0), (300, 200), (300, 0), (0, 200)], close=True)
    assert "leikkaa itseään" in refused(doc)


def test_not_a_dxf_file():
    report = read_dxf(b"this is not a dxf file", "x.dxf").part()
    assert report.problems == [NOT_READ]


def test_a_file_keeps_its_part_after_forgetting_its_lines(drawing):
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    f = read_dxf(dxf_bytes(doc), "part.dxf")
    report = f.part()
    f.forget_lines()
    assert f.pieces == [] and f.part() is report


def test_a_v_shaped_cut_modelled_as_a_hairline_hole_is_cut_once(drawing):
    # A STEP flat's lance: both sides of a V cut 0.003 mm apart, crossing by
    # round-off (FA26023_SUUN.14). It is a cut line, not a broken part.
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    msp.add_lwpolyline([(163.8583, 129.16), (163.86, 129.1617), (145.1217, 110.4233),
                        (126.385, 129.16), (126.385, 129.16), (145.1217, 110.42)], close=True)
    report = part_of(doc)
    assert report.problems == [] and len(report.holes) == 1
    v = 2 * math.hypot(163.86 - 145.1217, 129.16 - 110.42)
    assert math.isclose(report.cut_length_mm, 1000 + v, rel_tol=1e-3)
    from core.dxf import is_sliver   # also with the tip's doubled point merged
    assert is_sliver([(163.8583, 129.16), (163.86, 129.1617), (145.1217, 110.4233),
                      (126.385, 129.16), (145.1217, 110.42)])
    assert not is_sliver([(0, 0), (300, 200), (300, 0), (0, 200)])   # a real crossing


def test_a_drawing_sheet_is_priced_from_its_flat_pattern_view(drawing):
    # M3440809-00.dwg: the customer's whole sheet at 2:1 (frame, side views,
    # title block); the flat pattern is the view with the bend note.
    doc, msp = drawing()
    rect(msp, 0, 0, 386, 286)                          # the frame
    rect(msp, 30, 70, 40, 100)                         # a side view
    rect(msp, 300, 5, 80, 40)                          # the title block
    msp.add_text("2:1", dxfattribs={"insert": (320, 20)})
    rect(msp, 240, 70, 100, 104)                       # the flat pattern, 50 × 52
    msp.add_circle((266, 160), 3.3)                    # Ø3.3 at 2:1
    msp.add_circle((310, 160), 3.3)
    rect(msp, 252, 126, 76, 17)                        # a cut-out along the bend
    msp.add_line((290, 120), (290, 126))               # the bend line, on from it
    msp.add_text("UP 90° R 1.5", dxfattribs={"insert": (270, 132)})
    report = part_of(doc)
    assert report.problems == [] and report.open_lines == []
    assert sorted((round(report.outline.width_mm, 1), round(report.outline.height_mm, 1))) == [50, 52]
    # The note is written in the cut-out: it is a hole all the same.
    assert sorted(round(max(h.width_mm, h.height_mm), 1) for h in report.holes) == [3.3, 3.3, 38]
    assert report.bends == 1
    assert math.isclose(report.cut_length_mm,
                        2 * (50 + 52) + 2 * math.pi * 3.3 + 2 * (38 + 8.5), rel_tol=0.01)


def test_centre_mark_blocks_are_drawn_not_cut(drawing):
    # WC-valaisimen asennuslevy (SolidWorks): a centre-mark block on each hole,
    # with lines joining the holes across the part.
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 100)
    msp.add_circle((50, 20), 3)
    msp.add_circle((50, 80), 3)
    mark = doc.blocks.new("SW_CENTERMARKSYMBOL_3")
    mark.add_line((0, 10), (0, 50))     # stops short of both holes
    mark.add_line((-5, 0), (5, 0))
    mark.add_line((-5, 60), (5, 60))
    msp.add_blockref("SW_CENTERMARKSYMBOL_3", (50, 20))
    report = part_of(doc)
    assert report.problems == [] and report.open_lines == []
    assert len(report.holes) == 2


def test_dimension_arrowheads_and_doubled_lines_are_not_cuts(drawing):
    # Exploded dimension arrowheads (SOLID) and every line drawn twice, on
    # SLD-0 and SLD-0_0: the cut is the plate and its hole, once.
    doc, msp = drawing()
    for layer in ("SLD-0", "SLD-0_0"):
        rect(msp, 0, 0, 200, 100, layer=layer)
        msp.add_circle((100, 50), 10, dxfattribs={"layer": layer})
    msp.add_solid([(50, 50), (55, 52), (55, 48)])
    report = part_of(doc)
    assert report.problems == [] and len(report.holes) == 1
    assert math.isclose(report.cut_length_mm, 600 + 2 * math.pi * 10, rel_tol=0.01)


def test_a_line_from_hole_to_hole_is_drawn_not_cut(drawing):
    # WC-valaisimen holder: a construction line joining two holes.
    doc, msp = drawing()
    rect(msp, 0, 0, 100, 60)
    msp.add_circle((20, 20), 3)
    msp.add_circle((80, 40), 3)
    msp.add_line((22, 21), (78, 39))
    report = part_of(doc)
    assert report.problems == [] and report.open_lines == []


def test_a_pressed_forms_edges_from_edge_to_edge_are_drawn_not_cut(drawing):
    # 68877644 (cable clamp): a rib pressed in the strip, its edges drawn
    # solid from the long edge into the part and back.
    doc, msp = drawing()
    rect(msp, 0, 0, 64, 14)
    msp.add_circle((6, 7), 3)
    msp.add_circle((58, 7), 3)
    msp.add_lwpolyline([(10, 14), (20, 10), (32, 8), (44, 10), (54, 14)])
    msp.add_lwpolyline([(10, 0), (20, 4), (32, 6), (44, 4), (54, 0)])
    report = part_of(doc)
    assert report.problems == [] and report.open_lines == []
    assert len(report.holes) == 2 and len(report.reference_lines) == 2


def test_a_plate_with_holes_and_a_solid_bend_line_is_not_a_sheet(drawing):
    # A line from edge to edge is not a title block, even with holes drawn
    # inside the plate: the plate stays the part.
    doc, msp = drawing()
    rect(msp, 0, 0, 64, 14)
    msp.add_circle((6, 7), 3)
    msp.add_circle((58, 7), 3)
    msp.add_line((32, 0), (32, 14))
    report = part_of(doc)
    assert report.problems == [] and report.open_lines == []
    assert len(report.holes) == 2


def test_bend_notes_written_just_outside_the_part_count(drawing):
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 100)
    msp.add_line((0, 30), (300, 30), dxfattribs={"linetype": "PHANTOM"})
    msp.add_line((0, 70), (300, 70), dxfattribs={"linetype": "PHANTOM"})
    msp.add_text("UP 90° R 1", dxfattribs={"insert": (150, 35)})
    msp.add_text("UP 90° R 1", dxfattribs={"insert": (150, -15)})   # under the edge
    msp.add_text("UP 90° R 1", dxfattribs={"insert": (150, 400)})   # far away
    assert part_of(doc).bends == 2


def _u_section(msp, x, y, width, height, t):
    """A U-profile's cross-section, ``t`` thick, square bends: 2 bends."""
    msp.add_lwpolyline([(x, y + height), (x, y), (x + width, y), (x + width, y + height),
                        (x + width - t, y + height), (x + width - t, y + t),
                        (x + t, y + t), (x + t, y + height)], close=True)


def test_a_profile_drawing_is_priced_from_its_blank_at_its_dimensions_scale(drawing):
    # TSK14515020.dxf: a sheet with the profile's cross-section at 1:1 and its
    # blank at 1:10, dimensioned in real size (2500 on a 250 line).
    doc, msp = drawing()
    rect(msp, 0, 0, 570, 390)                              # the frame
    _u_section(msp, 300, 50, 200, 150, 2)
    rect(msp, 20, 100, 250, 49.6)                          # the blank at 1:10
    for p1, p2 in (((20, 149.6), (270, 149.6)), ((20, 100), (20, 149.6))):
        msp.add_aligned_dim(p1, p2, distance=10, override={"dimlfac": 10}).render()
    msp.add_image(doc.add_image_def("scan.tif", (200, 150)), (20, 250), (100, 75))
    report = part_of(doc)
    assert report.problems == [] and report.open_lines == []
    assert (round(report.outline.width_mm), round(report.outline.height_mm)) == (2500, 496)
    assert report.bends == 2


def test_a_plate_with_one_slot_is_not_a_profile_drawing(drawing):
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    rect(msp, 50, 50, 100, 2)          # a slot as thin as sheet
    msp.add_circle((200, 100), 10)
    report = part_of(doc)
    assert round(report.outline.width_mm) == 300 and len(report.holes) == 2


def test_a_solid_linetype_under_another_name_is_cut(drawing):
    # Vertex writes "Continuous" in Finnish: a linetype with no dashes.
    doc, msp = drawing()
    doc.linetypes.add("Yhtenäinen", pattern=[0.0])
    rect(msp, 0, 0, 300, 200)
    for e in msp:
        e.dxf.linetype = "Yhtenäinen"
    report = part_of(doc)
    assert report.problems == [] and round(report.outline.width_mm) == 300


def test_a_2007_file_is_read_as_utf8_whatever_its_code_page(drawing):
    doc, msp = drawing()
    doc.header["$DWGCODEPAGE"] = "ANSI_1252"
    rect(msp, 0, 0, 300, 200, layer="Leikkausmerkinnät")
    f = read_dxf(dxf_bytes(doc), "part.dxf")
    assert f.available_layers() == ["Leikkausmerkinnät"]


def test_a_blank_that_doesnt_fit_its_profile_is_unfolded_from_the_section(drawing):
    # TSK14515020.dxf: the blank is drawn 557 wide for a profile that unfolds
    # to about 537; a blank that fits its section is left as drawn.
    from core.step import DEFAULT_K_FACTOR

    def sheet(blank_w):
        doc, msp = drawing()
        rect(msp, 0, 0, 570, 390)
        _u_section(msp, 300, 50, 30, 20, 2)                 # 66 through the middle
        rect(msp, 20, 100, 250, blank_w)
        return part_of(doc)

    unfolded = 66 - math.pi * (0.5 - DEFAULT_K_FACTOR) * 2    # two 90° bends
    report = sheet(80)
    assert math.isclose(report.outline.height_mm, unfolded, abs_tol=0.1)
    assert round(report.outline.width_mm) == 250 and round(report.drawn_blank_mm) == 80
    report = sheet(65.8)
    assert round(report.outline.height_mm, 1) == 65.8 and report.drawn_blank_mm == 0


def test_dashed_lines_from_edge_to_edge_are_bends(drawing):
    # A flat with its bend lines dashed on the part's own layer, and no notes.
    doc, msp = drawing()
    rect(msp, 0, 0, 900, 120)
    for y in (20, 100):
        msp.add_line((0, y), (900, y), dxfattribs={"linetype": "DASHED"})
    msp.add_line((50, 60), (850, 60), dxfattribs={"linetype": "DASHED"})   # stops short
    report = part_of(doc)
    assert report.problems == [] and report.bends == 2


def test_a_profiles_broken_blank_is_its_dimensioned_length_by_its_unfolded_width(drawing):
    # TSKD145150.dxf: the 2500 long blank is drawn shortened, in two halves
    # either side of its break lines, so it is no one outline.
    from core.step import DEFAULT_K_FACTOR

    doc, msp = drawing()
    rect(msp, 0, 0, 570, 390)
    _u_section(msp, 300, 50, 30, 20, 1)                  # 68 through the middle
    msp.add_lwpolyline([(70, 100), (20, 100), (20, 106.7), (70, 106.7)])
    msp.add_lwpolyline([(76, 100), (126, 100), (126, 106.7), (76, 106.7)])
    msp.add_line((73, 95), (73, 112), dxfattribs={"linetype": "DASHDOT"})   # the break
    msp.add_aligned_dim((20, 106.7), (126, 106.7), distance=10,
                        override={"dimlfac": 2500 / 106, "dimdec": 0}).render()
    report = part_of(doc)
    assert report.problems == []
    assert round(report.outline.width_mm) == 2500
    assert math.isclose(report.outline.height_mm, 68 - math.pi * (0.5 - DEFAULT_K_FACTOR),
                        abs_tol=0.1)
    assert report.bends == 2


def test_a_part_drawn_at_another_scale_is_sized_by_its_own_dimensions(drawing):
    # M58581.dxf: the flat drawn at 7:5 on a sheet that says 1:7; its
    # dimensions show the real 1089 and 334.
    doc, msp = drawing()
    rect(msp, 0, 0, 1524.6, 467.6)
    msp.add_aligned_dim((0, 467.6), (1524.6, 467.6), distance=20,
                        override={"dimlfac": 5 / 7}).render()
    msp.add_aligned_dim((0, 0), (0, 467.6), distance=20, override={"dimlfac": 5 / 7}).render()
    report = part_of(doc)
    assert (round(report.outline.width_mm), round(report.outline.height_mm)) == (1089, 334)


def test_one_odd_dimension_does_not_rescale_a_part(drawing):
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    msp.add_aligned_dim((0, 200), (300, 200), distance=20, override={"dimlfac": 2}).render()
    assert round(part_of(doc).outline.width_mm) == 300


def _sheet(msp):
    """An A3 frame with a title block joined to it (M3440659-00.dwg's
    layout) and a projected side view whose outline goes on into its other
    edges."""
    rect(msp, 0, 0, 420, 297)                                # the frame
    msp.add_line((220, 0), (220, 50))                        # the title block
    msp.add_line((220, 50), (420, 50))
    msp.add_line((320, 0), (320, 50))
    msp.add_circle((370, 25), 4)                             # its projection symbol
    msp.add_text("1:1", dxfattribs={"insert": (330, 20)})
    rect(msp, 60, 150, 25, 30)                               # the side view
    msp.add_lwpolyline([(60, 150), (60, 100), (85, 100), (85, 150)])


def _flat(msp, x=240, y=200):
    rect(msp, x, y, 100, 25)
    msp.add_circle((x + 10, y + 12.5), 2.25)
    msp.add_circle((x + 90, y + 12.5), 2.25)


def test_a_sheet_with_one_view_is_priced_from_that_view(drawing):
    doc, msp = drawing()
    rect(msp, 0, 0, 420, 297)
    msp.add_line((220, 0), (220, 50))
    msp.add_line((220, 50), (420, 50))
    _flat(msp)
    report = part_of(doc)
    assert report.problems == [] and len(report.holes) == 2
    assert (round(report.outline.width_mm), round(report.outline.height_mm)) == (100, 25)


def test_on_a_sheet_the_bend_note_picks_the_view(drawing):
    doc, msp = drawing()
    _sheet(msp)
    _flat(msp)
    msp.add_text("UP 90° R 2", dxfattribs={"insert": (280, 210)})
    report = part_of(doc)
    assert round(report.outline.width_mm) == 100 and report.bends == 1


def test_on_a_sheet_dashed_bend_lines_pick_the_view(drawing):
    doc, msp = drawing()
    _sheet(msp)
    _flat(msp)
    msp.add_line((290, 200), (290, 225), dxfattribs={"linetype": "DASHED"})
    report = part_of(doc)
    assert report.problems == [] and round(report.outline.width_mm) == 100
    assert report.bends == 1 and len(report.reference_lines) == 1


def test_on_a_sheet_without_bends_the_outline_that_stands_alone_is_the_part(drawing):
    # The frame used to be taken as the part here, with the views as holes.
    doc, msp = drawing()
    _sheet(msp)
    _flat(msp)
    report = part_of(doc)
    assert report.problems == [] and len(report.holes) == 2
    assert (round(report.outline.width_mm), round(report.outline.height_mm)) == (100, 25)


def test_a_sheet_whose_part_cant_be_told_is_never_priced_as_its_frame(drawing):
    doc, msp = drawing()
    _sheet(msp)
    _flat(msp)
    _flat(msp, 240, 100)                # a second part just like it
    msp.add_circle((150, 250), 3)       # a symbol drawn apart: no part
    report = part_of(doc)
    assert report.outline is None and "Valitse osa" in report.problems[0]
    # The part built from each whole view, biggest first, for the user to
    # choose from on the card; where each lies on the sheet.
    assert "Valitse osa kuvasta" in report.problems[0]
    assert [(round(o.outline.width_mm), round(o.outline.height_mm), len(o.holes), o.problems)
            for o in report.view_options] == [(100, 25, 2, []), (100, 25, 2, []),
                                              (80, 25, 0, [])]      # and the side view
    assert sorted(min(y for _, y in o.on_sheet) for o in report.view_options) \
        == [100, 100, 200]


def test_a_view_drawn_in_open_lines_is_not_offered_as_the_part(drawing):
    # A strip drawn broken: its only closed outlines are its holes.
    doc, msp = drawing()
    _sheet(msp)
    for y in (100, 200):
        msp.add_line((240, y), (340, y))
        msp.add_line((240, y + 6), (340, y + 6))
        msp.add_circle((250, y + 3), 2.25)
    report = part_of(doc)
    # Only the side view is offered: the strips enclose nothing.
    assert report.outline is None
    assert [round(o.outline.width_mm) for o in report.view_options] == [80]


def test_a_view_whose_outline_other_lines_run_into_is_offered_whole(drawing):
    # A plate whose outline other lines run into (the edges of its pads), so
    # that it closes into no single ring: its holes are not the part.
    doc, msp = drawing()
    _sheet(msp)
    xs = (240, 255, 325, 340)
    for y in (200, 225):
        for a, b in zip(xs, xs[1:]):
            msp.add_line((a, y), (b, y))
    for x in xs:
        msp.add_line((x, 200), (x, 225))
    msp.add_circle((247, 212.5), 3)
    msp.add_circle((333, 212.5), 3)
    rect(msp, 240, 100, 100, 25)        # another view
    report = part_of(doc)
    assert report.outline is None
    plate = next(o for o in report.view_options if o.holes)
    assert (round(plate.outline.width_mm), round(plate.outline.height_mm)) == (100, 25)
    assert round(plate.outline.area_mm2) == 2500 and len(plate.holes) == 2
    assert plate.problems == [] and plate.open_lines == []
    assert len(plate.reference_lines) >= 2                   # the pads' edges: drawn
    assert [(round(o.outline.width_mm), len(o.holes)) for o in report.view_options] \
        == [(100, 0), (100, 2), (80, 0)]


def test_a_plate_with_holes_is_not_taken_for_a_frame(drawing):
    doc, msp = drawing()
    rect(msp, 0, 0, 400, 280)
    for x in (50, 150, 250, 350):
        msp.add_circle((x, 140), 10)
    report = part_of(doc)
    assert report.problems == [] and len(report.holes) == 4


def test_the_title_blocks_projection_symbol_is_never_the_part(drawing):
    # Re91931A.dwg: a plain 440 × 162 PVC plate and its 1.5 mm edge, on a
    # sheet. The projection symbol (two circles in a box) sits in the title
    # block between its lines; it had a "hole", so it was taken for the part.
    doc, msp = drawing()
    rect(msp, 0, 0, 800, 550)                                # the frame
    msp.add_line((420, 0), (420, 100))                       # the title block, its lines
    msp.add_line((420, 80), (800, 80))                       # meeting in Ts, not end to end
    msp.add_line((520, 0), (520, 80))
    msp.add_circle((505, 15), 5.7)                           # the projection symbol
    msp.add_circle((505, 15), 3.9)
    msp.add_line((498, 15), (512, 15))
    msp.add_line((505, 8), (505, 22))
    rect(msp, 140, 200, 440, 162)                            # the plate
    msp.add_line((580, 281), (580, 362))                     # part of its edge, drawn twice
    msp.add_lwpolyline([(140, 140), (580, 140), (580, 141.5), (140, 141.5)])   # its edge
    report = part_of(doc)
    assert report.problems == [] and report.holes == []
    assert (round(report.outline.width_mm), round(report.outline.height_mm)) == (440, 162)


def _frame_with(msp, title_block):
    """An A3 frame, its title block drawn by ``title_block(msp)``, a side
    view and the flat pattern with its bend note."""
    rect(msp, 0, 0, 420, 297)
    title_block(msp)
    rect(msp, 60, 150, 25, 30)                               # the side view
    msp.add_lwpolyline([(60, 150), (60, 100), (85, 100), (85, 150)])
    _flat(msp)
    msp.add_text("UP 90° R 2", dxfattribs={"insert": (280, 210)})


def _title_block(d=0.0, **kw):
    def draw(msp):
        msp.add_line((d, 50), (420 - d, 50), dxfattribs=kw)
        for x in (150, 250, 340):
            msp.add_line((x, d), (x, 50), dxfattribs=kw)
    return draw


@pytest.mark.parametrize("title_block", [
    _title_block(1.0),                     # its lines stop 1 mm short of the frame
    _title_block(-1.5),                    # … or run 1.5 mm past it
    _title_block(layer="TITLE"),           # on a layer of its own, not cut
    lambda msp: None,                      # no title block at all
], ids=["gap", "past", "own-layer", "none"])
def test_a_frame_is_never_the_part_however_its_title_block_is_drawn(drawing, title_block):
    doc, msp = drawing()
    _frame_with(msp, title_block)
    report = part_of(doc)
    assert report.problems == [] and report.bends == 1
    assert (round(report.outline.width_mm), round(report.outline.height_mm)) == (100, 25)


def test_a_plate_of_a_sheets_proportions_with_edge_to_edge_lines_is_still_a_plate(drawing):
    doc, msp = drawing()
    rect(msp, 0, 0, 420, 297)
    msp.add_line((0, 150), (420, 150), dxfattribs={"linetype": "DASHED"})   # a bend line
    msp.add_line((100, 0), (100, 297), dxfattribs={"layer": "TEXT"})
    for x in (50, 150, 250, 350):
        msp.add_circle((x, 60), 10)
    report = part_of(doc)
    assert report.problems == [] and len(report.holes) == 4
    assert round(report.outline.width_mm) == 420


def test_a_sheet_with_two_borders_is_read_from_the_inner_frame(drawing):
    # 30300044 SH2280.DXF: the paper's edge, and inside it the frame the
    # title block is joined to, with zone ticks between them. The inner
    # frame used to be taken for the sheet's only view, so it was the part.
    doc, msp = drawing()
    rect(msp, 0, 0, 420, 297)                                # the paper's edge
    for x in (100, 200, 300):                                # zone ticks
        msp.add_line((x, 0), (x, 5))
    rect(msp, 5, 5, 410, 287)                                # the frame
    msp.add_line((5, 55), (415, 55))                         # its title block
    for x in (150, 250, 340):
        msp.add_line((x, 5), (x, 55))
    rect(msp, 60, 150, 25, 30)                               # the side view
    msp.add_lwpolyline([(60, 150), (60, 100), (85, 100), (85, 150)])
    _flat(msp)
    msp.add_text("UP 90° R 2", dxfattribs={"insert": (280, 210)})
    report = part_of(doc)
    assert report.problems == [] and report.bends == 1
    assert (round(report.outline.width_mm), round(report.outline.height_mm)) == (100, 25)


def test_a_plate_with_part_of_its_edge_drawn_twice_is_still_a_plate(drawing):
    # A line on the outline's own edge is a duplicate, not a title block: the
    # plate was turned down as a sheet with no views.
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    msp.add_line((0, 0), (150, 0))
    report = part_of(doc)
    assert report.problems == [] and round(report.outline.width_mm) == 300
