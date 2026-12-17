"""Linking PDFs and STEP files to parts by part number."""

from core.linking import base_key, callouts, link_files, part_key


def test_revisions_are_ignored():
    assert part_key("100326-revA.dxf") == part_key("100326.pdf") == "100326"
    assert part_key("100325_A.PDF") == "100325"
    assert part_key("20250922-6.dxf") == "20250922-6"   # a number, not a revision


def test_files_go_to_their_parts():
    parts = {"a": "bracket_L.dxf", "b": "bracket_R.dxf", "c": "100326-revA.dxf"}
    files = {"x": "bracket_L.pdf", "y": "100326.pdf", "z": "other.pdf"}
    links = link_files(parts, files)
    assert links == {"a": ["x"], "c": ["y"]}    # bracket_L.pdf stays off bracket_R


def test_a_drawing_named_otherwise_links_by_the_part_number_in_its_text():
    from core.linking import link_by_text

    parts = {"a": "ITM-072558_A.dxf", "b": "ITM-072560_A.dxf", "c": "12.dxf"}
    texts = {
        "pdf1": "Item / Drawing ID and Revision:\nITM-072558.A\nDRW-023179.A",
        "pdf2": "ITM 072560 rev A",                     # spaced
        "pdf3": "Assembly: ITM-072558, ITM-072560",     # names two: by hand
        "pdf4": "ITM-0725581 and 12 mm",                # longer number; "12" too short
    }
    assert link_by_text(parts, texts) == {"a": ["pdf1"], "b": ["pdf2"]}


def test_a_page_links_a_pdf_by_its_text():
    from streamlit.testing.v1 import AppTest

    def page():
        import io

        import streamlit as st
        from reportlab.pdfgen import canvas

        from core.model import InputFile
        from view import attachments

        buf = io.BytesIO()
        pdf = canvas.Canvas(buf)
        pdf.drawString(72, 720, "Item / Drawing ID and Revision: ITM-072558.A")
        pdf.drawString(72, 700, "DRW-023179.A")
        pdf.save()
        if not attachments.docs():
            attachments.add_doc(InputFile("d1", "DRW-023179.A.pdf", "pdf", None), buf.getvalue())
        st.session_state["links"] = attachments.links(
            {"f1": "ITM-072558_A.dxf", "f2": "ITM-072560_A.dxf"})

    at = AppTest.from_function(page).run()
    assert not at.exception
    assert at.session_state["links"] == {"f1": ["d1"]}


def test_a_drawing_links_to_the_numbered_pieces_of_its_part():
    parts = {"a": "3aua0000098622_1.dxf", "b": "3aua0000098622_2.dxf", "c": "100325.dxf"}
    files = {"pdf": "3AUA0000098622.pdf", "stp": "3AUA0000098622.stp", "x": "100325_2.pdf"}
    assert link_files(parts, files) == {"a": ["pdf", "stp"], "b": ["pdf", "stp"]}


def test_a_drawing_names_the_numbered_pieces_in_its_text():
    from core.linking import link_by_text

    parts = {"a": "3aua0000098622_1.dxf", "b": "3aua0000098622_2.dxf"}
    texts = {"pdf": "Doc. No. Sheet 1\n3AUA0000098622\nDMS Number 3AXD10000037291"}
    assert link_by_text(parts, texts) == {"a": ["pdf"], "b": ["pdf"]}


def test_an_assembly_drawing_calls_out_its_items():
    # As an ABB assembly drawing's PDF reads: the callouts stand alone (or
    # after a scale and a dimension); the title block's numbers are among words.
    text = ("3AXD50001139896 A.2+ We reserve all rights\n"
            "3AXD50000040570 (ASSEM) E.3+ © ABB Oy.\n"
            "1:2 12 3AXD50000018805\n5x25 mm\nL=225 mm\n"
            "3AXD50000026889\n5x12 mm\n3AXD50001016005\n"
            "ASSEMBLY KIT: 3AXD50001107246\n"
            "DMS Number 3AXD10002100550 Weight kg Total 1\n328\n26-Feb-24")
    assert callouts(text) == ["3axd50000018805", "3axd50000026889", "3axd50001016005"]


def test_a_bom_row_gives_its_parts_quantity():
    from core.linking import bom_quantities as by_rows
    from core.readers import _bom_facts

    def bom_quantities(cards, texts):     # the PDF reader's BOM rows, then the cards
        rows = {d: [(f.value["part_key"], f.value["kpl"]) for f in _bom_facts(t, d, 1, "")]
                for d, t in texts.items()}
        return by_rows(cards, rows)

    bom = ("Pos ID.Rev Thumbnail Name and Description EN Qty Unit QRCode\n"
           "PH-002620.1 031 - Subcontractor Laser cutting Stencil 1\n"
           "1 ITM-064555.A Plate Installation guide, sofa, Plate_02 2 pcs\n"
           "2 ITM-064556.A Plate, sofa 4 kpl")
    drawing = "Material: S355MC\nEverything is possible ITM-064555.A\nDRW-021780.A"
    cards = {"c1": ["DRW-021780_A.dwg", "ITM-064555_A.dxf"], "c2": ["ITM-064556_A.dxf"],
             "c3": ["100325.dxf"]}
    assert bom_quantities(cards, {"PH-002620_1_BOM.pdf": bom, "DRW-021780_A.pdf": drawing}) == {
        "c1": (2, ["PH-002620_1_BOM.pdf"]), "c2": (4, ["PH-002620_1_BOM.pdf"])}
    # Two BOMs that both need the part: their quantities add up.
    other = "10 ITM-064555 Plate 3 pcs"
    assert bom_quantities(cards, {"a.pdf": bom, "b.pdf": other})["c1"] == (5, ["a.pdf", "b.pdf"])


def test_names_with_the_same_letters_written_two_ways_link():
    # "ö" as one character (Windows) and as "o" + its dots (macOS, some ZIPs).
    import unicodedata

    dxf = unicodedata.normalize("NFC", "30300044 Pöydän kiinnityslevy SH2280.DXF")
    pdf = unicodedata.normalize("NFD", "30300044 Pöydän kiinnityslevy SH2280.pdf")
    assert dxf != pdf.replace(".pdf", ".DXF")
    assert link_files({"c": dxf}, {"d": pdf}) == {"c": ["d"]}


def test_a_flat_pattern_export_links_to_its_part_numbers_pdf():
    # SolidWorks names the exported flat "<part> - Flat pattern.DXF".
    for dxf in ("13025 - Flat pattern.DXF", "13025-FlatPattern.dxf", "13025_flat.dxf",
                "13025-Sheet1.dxf", "13025_A - Flat pattern.dxf"):
        assert part_key(dxf) == "13025", dxf
        assert link_files({"c": dxf}, {"d": "13025.pdf"}) == {"c": ["d"]}
    assert part_key("flat.dxf") == "flat"               # nothing else to go by


def test_a_name_with_a_description_links_by_its_leading_number():
    assert link_files({"c": "30300044 Pöydän kiinnityslevy SH2280.DXF"},
                      {"d": "30300044.pdf"}) == {"c": ["d"]}
    assert link_files({"c": "30300044 Pöydän kiinnityslevy.DXF"},
                      {"d": "30300045 Pöydän kiinnityslevy.pdf"}) == {}


def test_a_name_holding_another_part_number_with_words_added_contains_it():
    from core.linking import contains_key

    flat = base_key("Flat-Pattern3 - FO FRONT PANEL 16x_1_2 SPLITTER SC 1U 3009569_V103.DXF")
    drawing = base_key("FO FRONT PANEL 16x_1_2 SPLITTER SC 1U 3009569_V103.DWG")
    assert contains_key(flat, drawing) and not contains_key(drawing, flat)
    assert contains_key("13025 cover plate", "13025")
    assert contains_key("view 2 - 13025", "13025")
    # Only figures added: another part; no part number: no sure match.
    assert not contains_key("2030523_02", "2030523")
    assert not contains_key("bracket left", "bracket")
    assert not contains_key("1302567", "13025")


def test_a_version_after_the_part_number_is_not_part_of_it():
    # ORBIS: "<number>_<version>(<name>)"; a zero-padded _02 is its own part.
    assert base_key("2030523_02_0.1.3(OP140 Top).dxf") == "2030523_02"
    assert base_key("2030523_0.1.6Optical Panel OP140 Box 1mm 1U.pdf") == "2030523"
    assert base_key("20245130131_0.1.5(OP140 Rack Mounting Angle).dxf") == "20245130131"
    assert base_key("3aua0000098622_2.dxf") == "3aua0000098622"
