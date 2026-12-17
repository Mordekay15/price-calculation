"""What the user fixes by hand: the part chosen on a drawing sheet, the
lines inside a part marked as not cut, and the outer edge of an outline that
crosses itself. The reader's shape is never changed: ``apply`` builds the
fixed one from it and the ``ShapeFix``."""

import copy

from core.fixes import apply, chosen_view, unclosed_lines
from core.items import looks_like_drawing, score_dxf
from core.model import ShapeFix
from core.readers import read_dxf_file
from tests.conftest import dxf_bytes, rect
from tests.test_dxf import _flat, _sheet


def _two_views(drawing):
    doc, msp = drawing()
    _sheet(msp)
    _flat(msp)
    rect(msp, 240, 100, 150, 40)        # another view that could be the part
    msp.add_circle((260, 120), 5)
    return read_dxf_file(dxf_bytes(doc), "f1", "DRW-1.dxf")


def test_the_view_chosen_on_the_sheet_becomes_the_files_part(drawing):
    result = _two_views(drawing)
    unread = result.shapes[0]
    assert unread.problems and not unread.outline and looks_like_drawing(unread)
    assert [tuple(round(v) for v in o.size_mm) for o in unread.views.options] \
        == [(150, 40), (100, 25), (80, 25)]                  # the last: the side view
    assert len(unread.views.sheet) > 3 and len(unread.views.outlines) == 3

    shape = apply(unread, ShapeFix(view=1))
    assert result.shapes == [unread] and not unread.outline  # the file as read stays
    assert chosen_view(unread, ShapeFix(view=1)) == 1 and shape.views is unread.views
    assert shape.problems == [] and len(shape.holes) == 2 and shape.origin == "f1"
    assert tuple(round(v) for v in shape.size_mm) == (100, 25)
    assert score_dxf(shape, [], None).valid

    # Another view, then none: as read.
    assert tuple(round(v) for v in apply(unread, ShapeFix(view=0)).size_mm) == (150, 40)
    assert apply(unread, ShapeFix()) is unread and chosen_view(unread, ShapeFix()) is None
    assert apply(unread, ShapeFix(view=7)) is unread         # no such view
    assert chosen_view(unread, ShapeFix(view=7)) is None


def test_a_file_with_its_part_has_no_views_to_choose(drawing):
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    result = read_dxf_file(dxf_bytes(doc), "f1", "plate.dxf")
    shape = result.shapes[0]
    assert shape.views is None and apply(shape, ShapeFix(view=0)) is shape


def test_lines_marked_as_not_cut_are_drawn_not_cut_and_the_part_is_priced(drawing):
    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    msp.add_lwpolyline([(50, 50), (80, 50), (80, 90)])       # two open lines:
    msp.add_lwpolyline([(150, 50), (180, 50), (180, 90)])    # marks, or holes with a gap
    read = read_dxf_file(dxf_bytes(doc), "f1", "plate.dxf").shapes[0]
    assert "2 viivaa" in read.problems[0] and len(unclosed_lines(read)) == 2
    cut = read.cut_length_mm
    as_read = copy.deepcopy(read)

    shape = apply(read, ShapeFix(not_cut=frozenset({0})))
    assert "1 viiva " in shape.problems[0] and len(shape.open_cuts) == 1
    shape = apply(read, ShapeFix(not_cut=frozenset({0, 1})))
    assert shape.problems == [] and shape.open_cuts == [] and len(shape.markings) == 2
    assert round(cut - shape.cut_length_mm) == 140           # the two lines' length
    assert score_dxf(shape, [], None).valid

    # Taken back: the file as read, which never changed.
    assert apply(read, ShapeFix()) is read and read == as_read
    assert "2 viivaa" in read.problems[0] and len(read.open_cuts) == 2
    assert read.markings == [] and round(read.cut_length_mm) == round(cut)


def _folded(drawing):
    """A plate whose outline runs back across its own edge near a corner,
    leaving a small stray loop outside the plate."""
    doc, msp = drawing()
    msp.add_lwpolyline([(0, 0), (300, 0), (300, 200), (0, 200), (0, 150), (-10, 160),
                        (10, 170)], close=True)
    msp.add_circle((150, 100), 20)
    return read_dxf_file(dxf_bytes(doc), "f1", "plate.dxf").shapes[0]


def test_the_outer_edge_of_an_outline_that_crosses_itself_can_be_used(drawing):
    from core.dxf import SELF_CROSSING
    from core.fixes import can_use_outer_edge, crossings

    read = _folded(drawing)
    assert read.problems == [SELF_CROSSING] and can_use_outer_edge(read)
    drawn = read.outline
    assert len(crossings(drawn)) == 1 and crossings(read.holes[0]) == []

    shape = apply(read, ShapeFix(outer_edge=True))
    assert shape.problems == [] and crossings(shape.outline) == []
    assert tuple(round(v) for v in shape.size_mm) == (300, 200)   # the plate; the stray loop is left out
    assert len(shape.holes) == 1 and score_dxf(shape, [], None).valid
    assert shape.fingerprint != read.fingerprint              # nested again, not reused

    # Taken back: the file as read, which never changed.
    assert apply(read, ShapeFix()) is read
    assert read.outline is drawn and read.problems == [SELF_CROSSING]


def test_a_part_that_doesnt_cross_itself_is_not_offered_its_outer_edge(drawing):
    from core.fixes import can_use_outer_edge

    doc, msp = drawing()
    rect(msp, 0, 0, 300, 200)
    shape = read_dxf_file(dxf_bytes(doc), "f1", "plate.dxf").shapes[0]
    assert not can_use_outer_edge(shape)
    assert apply(shape, ShapeFix(outer_edge=True)) is shape
