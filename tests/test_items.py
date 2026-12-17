"""One card per item: grouping a part's files and choosing its shape."""

from types import SimpleNamespace

from core.items import (
    NO_BLANK,
    STEP_CHOICE,
    Choice,
    Source,
    choose,
    confirm_unit,
    group_sources,
    score_dxf,
)


def _shape(w, h, dropped=0, problems=(), guessed=False):
    return SimpleNamespace(problems=list(problems), outside_count=dropped, unit_guessed=guessed,
                           outline=[(0, 0), (w, 0), (w, h)], size_mm=(w, h))


def test_a_parts_files_are_one_item_and_its_drawing_joins_it():
    sources = [
        Source("dwg", "DRW-023179_A.dwg", "dxf", ["Item ID: ITM-072558.A", "DRW-023179.A"]),
        Source("dxf", "ITM-072558_A.dxf", "dxf", []),
        Source("p1", "3aua0000098622_1.dxf", "dxf", []),
        Source("p2", "3aua0000098622_2.dxf", "dxf", ["3AUA0000098622"]),
        Source("other", "100325.dxf", "dxf", ["Next assembly ITM-072558"]),
        Source("s|1", "Part1.step", "step", keys={"part1", "3aua0000098622"}),
    ]
    drawings = {"dwg"}
    linked = {}
    assert group_sources(sources, lambda sid: sid in drawings, linked=linked) == [
        ["dwg", "dxf"], ["p1", "p2", "s|1"], ["other"]]
    # How each file came onto its card (PartSource.linked_by).
    assert linked == {"dwg": "text", "dxf": "part_number", "p1": "part_number",
                      "p2": "part_number", "other": "part_number", "s|1": "part_number"}


def test_a_part_that_mentions_another_part_number_keeps_its_card():
    sources = [Source("a", "ITM-072558_A.dxf", "dxf", []),
               Source("b", "100325.dxf", "dxf", ["Next assembly ITM-072558"])]
    assert group_sources(sources, lambda sid: False) == [["a"], ["b"]]
    assert group_sources(sources, lambda sid: sid == "b") == [["a", "b"]]


def test_a_clean_flat_beats_a_drawing_sheet():
    flat = score_dxf(_shape(400, 120), [], None)
    sheet = score_dxf(_shape(297, 210), ["Title", "Scale 1:2"] * 5, None)
    views = score_dxf(_shape(400, 120, dropped=4), [], None)
    assert flat.score > views.score > sheet.score
    assert "kehys" in sheet.note and flat.note == "puhdas aihio"
    assert choose({"sheet": sheet, "flat": flat}) == "flat"


def test_a_drawing_with_only_lines_beside_its_views_has_no_blank():
    # An assembly drawing: the biggest closed "part" is a 112 × 1 mm line.
    drawing = score_dxf(_shape(112.1, 1.0, dropped=232, guessed=True), [], None)
    assert not drawing.valid and drawing.note == NO_BLANK
    assert score_dxf(_shape(112.1, 1.0), [], None).valid    # a lone strip is a part
    assert choose({"d": drawing}) is None


def test_the_step_blank_confirms_a_dxf_or_wins_over_a_wrong_one():
    blank = (76.5, 40.0)
    same = score_dxf(_shape(40.0, 76.6), [], blank)
    other = score_dxf(_shape(120, 80), [], blank)
    step = STEP_CHOICE
    assert "STEP" in same.note
    assert choose({"s": step, "same": same}) == "same"
    assert choose({"other": other, "s": step}) == "s"


def test_the_users_choice_wins_while_valid():
    scores = {"a": Choice(100, ""), "b": Choice(50, ""),
              "bad": Choice(-1e9, "", valid=False)}
    assert choose(scores) == "a"
    assert choose(scores, "b") == "b"
    assert choose(scores, "bad") == "a"
    assert choose({"bad": scores["bad"]}) is None
    assert not score_dxf(_shape(10, 10, problems=["x"]), [], None).valid


def test_a_guessed_unit_is_confirmed_by_the_step_blank_or_the_pdf_dimensions():
    assert confirm_unit((516.4, 393.3), (393.5, 516.0)) == "vastaa STEP-mallin aihiota"
    # Kate's 3AUA drawing: "(516.4)" and, rotated, ")3.393(" on the flat view.
    texts = ["Weight kg 2.37\n(516.4)\n)3.393(\nSHEET 1,5MM"]
    assert confirm_unit((516.43, 393.28), None, texts) == "PDF-piirustuksen mitta 516.43 × 393.28 mm"
    assert confirm_unit((516.4, 200.0), None, ["516,4"]) == "PDF-piirustuksen mitta 516.4 mm"
    # Inches read as mm (51.64 × 39.33), a mismatching blank, no files: not confirmed.
    assert confirm_unit((51.64, 39.33), (393.3, 516.4), texts) is None
    assert confirm_unit((5.0, 1.5), None, ["5 1,5"]) is None        # too small to tell
    assert confirm_unit((516.4, 393.3)) is None


def test_a_drawing_that_names_no_part_joins_the_item_in_its_folder():
    sources = [Source("dwg", "DRW-023179_A.dwg", "dxf", ["Scale 1:2"], folder="ITM-072558"),
               Source("dxf", "ITM-072558_A.dxf", "dxf", [], folder="ITM-072558"),
               Source("other", "100325.dxf", "dxf", [], folder="100325"),
               Source("lone", "DRW-9.dwg", "dxf", [], folder="")]
    drawings = {"dwg", "lone"}
    linked = {}
    assert group_sources(sources, lambda sid: sid in drawings, linked=linked) == [
        ["dwg", "dxf"], ["other"], ["lone"]]
    assert (linked["dwg"], linked["lone"]) == ("folder", "part_number")
    # Two items in one folder: the drawing can't tell which, it stays apart.
    sources[2] = Source("other", "100325.dxf", "dxf", [], folder="ITM-072558")
    assert group_sources(sources, lambda sid: sid in drawings) == [
        ["dwg"], ["dxf"], ["other"], ["lone"]]


def test_a_drawing_joins_the_item_its_pdf_names():
    # The DWG came without its title block; its PDF reads "ITM-064555.A" and
    # "DRW-021780.A", so the DWG and the flat DXF are one item.
    sources = [Source("dwg", "DRW-021780_A.dwg", "dxf", ["Ø10 -3 SYVÄ"]),
               Source("dxf", "ITM-064555_A.dxf", "dxf", ["ITM-064555"]),
               Source("other", "ITM-064556_A.dxf", "dxf", [])]
    pdfs = {"drw-021780": "Item / Drawing ID and Revision:\nITM-064555.A\nDRW-021780.A"}
    assert group_sources(sources, lambda sid: sid == "dwg", lambda k: pdfs.get(k, "")) == [
        ["dwg", "dxf"], ["other"]]
    # Without the PDF it can't tell; a flat part isn't moved by its PDF.
    assert group_sources(sources, lambda sid: sid == "dwg") == [["dwg"], ["dxf"], ["other"]]
    assert group_sources(sources, lambda sid: False, lambda k: pdfs.get(k, "")) == [
        ["dwg"], ["dxf"], ["other"]]


def test_a_dxf_named_otherwise_joins_the_one_step_body_of_its_size():
    sources = [Source("s|1", "Levy_1.step", "step", keys={"levy_1"}),
               Source("s|2", "Levy_2.step", "step", keys={"levy_2"}),
               Source("s|3", "Kulma.step", "step", keys={"kulma"}),
               Source("a", "ITM-064555.dxf", "dxf", []),
               Source("b", "ITM-064556.dxf", "dxf", []),
               Source("c", "ITM-064557.dxf", "dxf", [])]
    sizes = {"s|1": (200, 100), "s|2": (300, 50), "s|3": (300, 50),
             "a": (101, 199), "b": (300, 50), "c": (80, 80)}
    linked = {}
    # a matches Levy_1 only; b matches two bodies, so it stays apart; c none.
    assert group_sources(sources, lambda sid: False, linked=linked, size_of=sizes.get) == [
        ["s|1", "a"], ["s|2"], ["s|3"], ["b"], ["c"]]
    assert linked["a"] == "size" and linked["b"] == "part_number"
    # Two DXFs of one body's size: neither joins.
    two = [*sources[:1], Source("a", "ITM-064555.dxf", "dxf", []),
           Source("d", "ITM-064558.dxf", "dxf", [])]
    assert group_sources(two, lambda sid: False, size_of={**sizes, "d": (200, 100)}.get) == [
        ["s|1"], ["a"], ["d"]]


def test_a_file_named_with_words_around_another_part_number_joins_it():
    sources = [Source("dwg", "FO FRONT PANEL 16x_1_2 SPLITTER SC 1U 3009569_V103.DWG", "dxf", []),
               Source("dxf", "Flat-Pattern3 - FO FRONT PANEL 16x_1_2 SPLITTER SC 1U "
                             "3009569_V103.DXF", "dxf", []),
               Source("box", "2030523.dxf", "dxf", []),
               Source("top", "2030523_02.dxf", "dxf", []),
               Source("a", "13025.dxf", "dxf", []), Source("b", "13025 cover.dxf", "dxf", []),
               Source("c", "13025 cover left.dxf", "dxf", [])]
    linked = {}
    assert group_sources(sources, lambda sid: False, linked=linked) == [
        ["dwg", "dxf"], ["box"], ["top"], ["a", "b", "c"]]
    assert linked["dxf"] == linked["b"] == linked["c"] == "name"
