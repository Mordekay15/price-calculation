"""The quote's files: PDF, Excel and the clean DXFs."""

import io
import zipfile

import ezdxf
import openpyxl

from core.batches import BatchPrice
from core.work import WorkCost
from core.quote import (
    CleanPart,
    QuoteLine,
    clean_dxf,
    clean_dxf_zip,
    dxf_file_name,
    fmt_eur,
    quote_pdf,
    quote_xlsx,
)

SQUARE = [(0, 0), (100, 0), (100, 50), (0, 50)]
HOLE = [(10, 10), (20, 10), (20, 20), (10, 20)]


def _lines():
    prices = (BatchPrice(1, 10.0, WorkCost(1, cutting=20.0), 1),
              BatchPrice(10, 5.0, WorkCost(10, cutting=2.0, setup=10.0), 1))
    return [QuoteLine("osa_1", "S355MC", "2", prices),
            QuoteLine("osa_2", "RST 2B", "1.5", (BatchPrice(1, None, WorkCost(1), 0),
                                                  BatchPrice(10, None, WorkCost(10), 0)))]


def test_fmt_eur_is_finnish():
    assert fmt_eur(1234.5) == "1 234,50 €"
    assert fmt_eur(None) == ""


def test_line_prices():
    a, b = _lines()[0].prices
    assert a.unit == 30.0
    assert b.unit == 8.0 and b.total == 80.0
    assert _lines()[1].prices[0].unit is None


def test_quote_pdf_is_a_pdf():
    data = quote_pdf(_lines(), [1, 10], [30.0, None])
    assert data.startswith(b"%PDF")
    assert quote_pdf(_lines(), [1, 10], [30.0, None],
                     show_material=False).startswith(b"%PDF")


def test_quote_xlsx_opens_with_both_sheets():
    wb = openpyxl.load_workbook(io.BytesIO(quote_xlsx(_lines(), [1, 10])))
    assert wb.sheetnames == ["Tarjous", "Erittely"]
    values = [c.value for row in wb["Tarjous"].iter_rows() for c in row]
    assert "osa_1" in values
    assert [c.value for c in wb["Tarjous"][1]][0] == "Nimike"      # no header fields


def test_a_name_that_looks_like_a_formula_stays_text():
    lines = [QuoteLine("=HYPERLINK(\"x\")", "=1+1", "2",
                       (BatchPrice(1, 5.0, WorkCost(1, cutting=2.0), 1),))]
    wb = openpyxl.load_workbook(io.BytesIO(quote_xlsx(lines, [1])))
    for sheet in wb:
        for row in sheet.iter_rows():
            assert all(c.data_type != "f" for c in row)
    assert wb["Tarjous"]["A2"].value == '=HYPERLINK("x")'


def test_a_quote_priced_per_card_says_maara_not_erakoko():
    # Määrät: Määrä: one row per part, at its own quantity, and one total.
    lines = [QuoteLine("osa_1", "S355MC", "2", (BatchPrice(7, 5.0, WorkCost(7, cutting=2.0), 1),))]
    wb = openpyxl.load_workbook(io.BytesIO(quote_xlsx(lines, [1], per_card=True)))
    assert [c.value for c in wb["Tarjous"][1]][3] == "Määrä (kpl)"
    assert [c.value for c in wb["Tarjous"][2]][3] == 7
    assert quote_pdf(lines, [1], [49.0], per_card=True).startswith(b"%PDF")


def test_dxf_file_name_template():
    p = CleanPart("bracket/L.dxf", "S355MC", "2", SQUARE)
    assert dxf_file_name("{part}_{material}_{thickness}mm", p, 1) == "bracket_L_S355MC_2mm.dxf"
    assert dxf_file_name("{index}-{part}", p, 7) == "7-bracket_L.dxf"
    assert dxf_file_name("", p, 1) == "bracket_L_S355MC_2mm.dxf"


def test_clean_dxf_layers():
    p = CleanPart("a", "S355MC", "2", SQUARE, holes=[HOLE],
                  markings=[[(0, 25), (100, 25)]])
    doc = ezdxf.read(io.StringIO(clean_dxf(p).decode()))
    layers = [e.dxf.layer for e in doc.modelspace()]
    assert layers == ["CUT", "CUT"]
    doc = ezdxf.read(io.StringIO(clean_dxf(p, markings=True).decode()))
    assert [e.dxf.layer for e in doc.modelspace()] == ["CUT", "CUT", "MARKING"]
    assert doc.header["$INSUNITS"] == 4


def test_clean_dxf_zip_deduplicates_names():
    parts = [CleanPart("a.dxf", "S355MC", "2", SQUARE)] * 2 + [
        CleanPart("b.dxf", "S355MC", "2", SQUARE)]
    with zipfile.ZipFile(io.BytesIO(clean_dxf_zip(parts))) as zf:
        assert zf.namelist() == ["a_S355MC_2mm.dxf", "a_S355MC_2mm_2.dxf", "b_S355MC_2mm.dxf"]
