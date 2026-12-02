"""Monitor stock value CSV (made-up prices, same layout as Monitor's export)."""

import pytest

from core.pricing import build_lookup
from core.sheet_cost import sheet_eur
from core.suppliers.monitor import material_label, parse_monitor_report

CSV = """Tuotekoodi,Nimi ,Tuotenumero,Tuotenimi,Hinta,Saldo,Yksikkö,Arvo,V-piste
,,900100100200,"KUPARI CW008A, CU-OF  1 x 1000 x 2000","180,00","4,00",kpl,"720,00",WH2
,,960200125205,PC-LEVY KIRKAS  2 x 1250 x 2050,"40,00","10,00",kpl,"400,00",WH2
2000,Kylmävalssatut,200100100200,DC01 AmO  1 x 1000 x 2000,"16,00","10,00",kpl,"160,00",WH2
2000,Kylmävalssatut,200100125250,DC01 AmO  1 x 1250 x 2500,"25,00","10,00",kpl,"250,00",WH2
2000,Kylmävalssatut,200150125250,"DC01 AmO  1,5 x 1250 x 2500","37,50","10,00",kpl,"375,00",WH2
2000,Kylmävalssatut,200250100200,"DC01 AmO  2,5 x 1000 x 2000","400,00","10,00",kpl,"4000,00",WH2
2000,Kylmävalssatut,200300100200,"DC01 AmO  3,0 x 1000 x 2000","48,00","10,00",kpl,"480,00",WH2
7000,Alumiinit,800100100200,EN AW-5754  1 x 1000 x 2000,"25,00","10,00",kpl,"250,00",WH2
7000,Alumiinit,800150100200,"EN-AW 5754  1,5 x 1000 x 2000","38,00","10,00",kpl,"380,00",WH2
7000,Alumiinit,800150125250,"EN AW-5754  1,5 x 1250 x 2500","4,50","10,00",kpl,"45,00",WH2
7000,Alumiinit,800200100200,EN AW-5754  2 x 1000 x 2000,"50,00","10,00",kpl,"500,00",WH2
4000,Ruostumattomat,600100100200,EN 1.4301/07 2B  1 x 1000 x 2000,"50,00","10,00",kpl,"500,00",WH2
"""


@pytest.fixture
def report():
    return parse_monitor_report(CSV.encode("utf-8"))


def test_sheet_price_comes_back_unchanged(report):
    lookup = build_lookup(report["data"])
    ppt = lookup[("1", "DC01 AmO | 1250x2500")]
    assert sheet_eur(1250, 2500, ppt, 1.0, "DC01 AmO", 0) == pytest.approx(25.00)
    ppt = lookup[("1", "Alumiini EN AW-5754 | 1000x2000")]
    assert sheet_eur(1000, 2000, ppt, 1.0, "Alumiini EN AW-5754", 0) == pytest.approx(25.00)


def test_thickness_size_and_material_labels(report):
    lookup = build_lookup(report["data"])
    assert ("3", "DC01 AmO | 1000x2000") in lookup              # "3,0" -> "3"
    assert ("1.5", "Alumiini EN AW-5754 | 1000x2000") in lookup  # "EN-AW 5754" spelt the same
    assert ("1", "RST EN 1.4301/07 2B | 1000x2000") in lookup    # stainless gets "RST"
    assert ("1", "KUPARI CW008A CU-OF | 1000x2000") in lookup


def test_odd_prices_are_left_out_and_reported(report):
    lookup = build_lookup(report["data"])
    assert ("2.5", "DC01 AmO | 1000x2000") not in lookup
    assert ("1.5", "Alumiini EN AW-5754 | 1250x2500") not in lookup
    assert [line.split()[0] for line in report["flagged"]] == ["200250100200", "800150125250"]


def test_stock_is_kept_per_sheet(report):
    assert report["stock"]["DC01 AmO | 1.5 | 1250x2500"] == 10.0
    assert report["stock"]["KUPARI CW008A CU-OF | 1 | 1000x2000"] == 4.0


def test_plastics_are_skipped(report):
    assert report["skipped"] == ["PC-LEVY KIRKAS  2 x 1250 x 2050: ei metallilevy"]


def test_semicolon_cp1252_export():
    text = ("Tuotekoodi;Nimi;Tuotenumero;Tuotenimi;Hinta;Saldo;Yksikkö;Arvo;V-piste\n"
            "2000;Kylmävalssatut;200100125250;DC01 AmO  1 x 1250 x 2500;25,00;10;kpl;250;WH2\n")
    lookup = build_lookup(parse_monitor_report(text.encode("cp1252"))["data"])
    assert ("1", "DC01 AmO | 1250x2500") in lookup


@pytest.mark.parametrize("grade, rest, code, label", [
    ("DX51D+Z275MAC", "", "1000", "DX51D + Z275 MAC"),
    ("EN-AW 5754", " kyynellevy", "7000", "Alumiini EN AW-5754 kyynellevy"),
    ("EN-AW AlMg4,5MN0,7", "", "7000", "Alumiini EN-AW AlMg4,5MN0,7"),
    ("EN 1.4835 TULENKESTÄVÄ RST", "", "4000", "RST EN 1.4835 TULENKESTÄVÄ"),
    ("KROMI 1.4016 2R", "", "4000", "RST KROMI 1.4016 2R"),
    ("AZ, DX51D+AZ150NAC", "", "1000", "AZ DX51D + AZ150NAC"),
])
def test_material_label(grade, rest, code, label):
    assert material_label(grade, rest, code) == label
