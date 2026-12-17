"""Assemblies: parts priced at batch × kpl/kokoonpano, bought parts and
assembly work, one quote line."""

import pytest

from core.assemblies import assembly_prices, per_unit, work_eur
from core.batches import BatchPart, GroupSheets, batch_prices
from core.model import Assembly, AssemblyWork, BoughtPart
from core.work import LaserSpeed, WorkInputs, WorkRates

RATES = WorkRates()          # welding (on the work) 1.5 m/h at 60 €/h: 40 €/m



def _facts(text: str) -> list:
    """What the PDF reader reads from a drawing's text: the part numbers it
    calls out and its BOM lines."""
    from core.readers import _bom_facts, _callout_facts

    return _callout_facts(text, "", "x") + _bom_facts(text, "x", 1, "")

def test_a_part_in_an_assembly_is_priced_at_batch_times_its_count():
    work = WorkInputs(cut_length_m=1.0, laser=LaserSpeed(10, 0.05), setup_eur=40.0)
    group = {("S235", "2"): GroupSheets(total_eur=80.0, sheets=1, pieces_kg=40.0)}
    alone = batch_prices([BatchPart("a", ("S235", "2"), 1.0, work)], group, [10], RATES)
    two = batch_prices([BatchPart("a", ("S235", "2"), 1.0, work, per_unit=2)], group, [5],
                       RATES)
    # 5 assemblies of 2 are the same 10 pieces as 10 parts on their own.
    assert two["a"][0].qty == 10
    assert two["a"][0].unit == pytest.approx(alone["a"][0].unit)


def test_an_assembly_adds_its_parts_bought_parts_and_work():
    a = Assembly("x", "Runko", {"p1": 1, "p2": 2},
                 [BoughtPart("Tappi", 6, 0.5)],
                 AssemblyWork(fit_min=30, weld_m=0.5, setup_min=60, eur_per_h=60,
                              other_eur=2.0))
    assert per_unit([a, Assembly("y", "Toinen", {"p2": 1})]) == {"p1": 1, "p2": 3}
    # Batch 1: setup 60 + fitting 30 min = 90 €, welding 0.5 m = 20 €, other 2 €.
    assert work_eur(a.work, 1) == pytest.approx(112.0)
    assert work_eur(a.work, 10) == pytest.approx(6 + 30 + 20 + 2)
    one, ten = assembly_prices(a, {"p1": [10.0, 8.0], "p2": [4.0, 3.0]}, [1, 10])
    assert one.parts == pytest.approx(18.0) and one.bought == pytest.approx(3.0)
    assert one.unit == pytest.approx(18 + 3 + 112)
    assert ten.unit == pytest.approx(14 + 3 + 58) and ten.total == pytest.approx(750)
    # Putting a bought part in is priced with it.
    pem = Assembly("z", "Levy", {}, [BoughtPart("PEM", 4, 0.10, 0.20)])
    assert assembly_prices(pem, {}, [1])[0].bought == pytest.approx(1.2)
    # A part without a price leaves the assembly unpriced.
    assert assembly_prices(a, {"p1": [None]}, [1])[0].unit is None


def test_the_quote_table_shows_an_assembly_line_with_its_parts():
    from streamlit.testing.v1 import AppTest

    def page():
        from core.model import Assembly, BoughtPart, Product
        from core.work import LaserSpeed, WorkInputs
        from view.quote import render_batch_prices

        work = WorkInputs(cut_length_m=1.0, laser=LaserSpeed(10, 0.05), setup_eur=0.0)
        products = [Product(id=i, name=f"{i}.dxf", material="S235", thickness="2", width=100.0,
                            height=50.0, qty=q, work=work)
                    for i, q in (("a", 2), ("b", 4), ("c", 1))]
        group = ("S235", "2")
        render_batch_prices(
            products, {p.id: 1000.0 for p in products}, {group: products},
            {group: 1}, {group: 50.0}, lead="Osa", key="t",
            assemblies=[Assembly("x", "Runko", {"a": 1, "b": 2},
                                 [BoughtPart("Tappi", 6, 0.5)])])

    at = AppTest.from_function(page, default_timeout=30)
    at.session_state["quote_batches"] = True    # Eräkoot on
    at.run()
    assert not at.exception
    rows = at.dataframe[0].value
    assert list(rows["Osa"]) == ["c.dxf", "🧩 Runko", " └ a.dxf × 1",
                                 " └ b.dxf × 2", " └ Tappi × 6 (ostettu)"]
    assert all(v != "" for v in rows.iloc[1, 4:])                   # the assembly is priced
    # Quantities per batch, and the rows add up to the assembly's €/kpl.
    assert list(rows["Määrä"])[1:] == ["1 · 5 · 10", "1 · 5 · 10", "2 · 10 · 20",
                                       "6 · 30 · 60"]
    for col in [c for c in rows.columns if c.endswith("€/kpl")]:
        assert rows[col][1] == pytest.approx(sum(rows[col][2:]), abs=0.02)
    assert rows[rows.columns[-1]][4] == pytest.approx(3.0)            # 6 × 0.5 €
    # The breakdown (batch 1): each part's pieces, and the assembly's steps.
    parts = at.dataframe[1].value
    assert list(parts["Kpl erässä"]) == [1, 2, 1]                  # a, b × 2, c
    steps = at.dataframe[2].value
    assert steps["Vaihe"].iloc[-2] == "6. Kokoonpanon kpl-hinta"
    assert float(steps["Arvo €"].iloc[-2]) == pytest.approx(rows["1 kpl, €/kpl"][1], abs=0.01)


def test_a_part_sold_loose_as_well_is_also_a_line_of_its_own():
    from streamlit.testing.v1 import AppTest

    def page():
        from core.model import Assembly, Product
        from core.work import LaserSpeed, WorkInputs
        from view.quote import render_batch_prices

        work = WorkInputs(cut_length_m=1.0, laser=LaserSpeed(10, 0.05), setup_eur=0.0)
        products = [Product(id=i, name=f"{i}.dxf", material="S235", thickness="2", width=100.0,
                            height=50.0, qty=1, work=work, sold_loose=n)
                    for i, n in (("a", 1), ("b", 0))]
        group = ("S235", "2")
        render_batch_prices(
            products, {p.id: 1000.0 for p in products}, {group: products},
            {group: 1}, {group: 50.0}, lead="Osa", key="t",
            assemblies=[Assembly("x", "Runko", {"a": 2, "b": 1})])

    at = AppTest.from_function(page, default_timeout=30)
    at.session_state["quote_batches"] = True    # Eräkoot on
    at.run()
    assert not at.exception
    rows = at.dataframe[0].value
    assert list(rows["Osa"]) == ["a.dxf", "🧩 Runko", "\u2003└ a.dxf × 2", "\u2003└ b.dxf × 1"]
    # Its own line is 1 per batch; it is priced at 2 + 1 per batch.
    assert list(rows["Määrä"])[0] == "1 · 5 · 10"
    assert list(at.dataframe[1].value["Kpl erässä"]) == [3, 1]
    assert rows["1 kpl, €/kpl"][0] == pytest.approx(rows["1 kpl, €/kpl"][2] / 2, abs=0.01)


def test_the_quote_table_shows_a_subassembly_inside_its_parent_only():
    from streamlit.testing.v1 import AppTest

    def page():
        from core.model import Assembly, BoughtPart, Product
        from core.work import LaserSpeed, WorkInputs
        from view.quote import render_batch_prices

        work = WorkInputs(cut_length_m=1.0, laser=LaserSpeed(10, 0.05), setup_eur=0.0)
        products = [Product(id=i, name=f"{i}.dxf", material="S235", thickness="2", width=100.0,
                            height=50.0, qty=1, work=work) for i in "ab"]
        group = ("S235", "2")
        render_batch_prices(
            products, {p.id: 1000.0 for p in products}, {group: products},
            {group: 1}, {group: 50.0}, lead="Osa", key="t",
            assemblies=[Assembly("s", "Kehys", {"a": 2}, [BoughtPart("Tappi", 1, 0.5)]),
                        Assembly("t", "Runko", {"b": 1}, children={"s": 3})])

    at = AppTest.from_function(page, default_timeout=30)
    at.session_state["quote_batches"] = True    # Eräkoot on
    at.run()
    assert not at.exception
    rows = at.dataframe[0].value
    assert list(rows["Osa"]) == ["🧩 Runko", "\u2003└ b.dxf × 1", "\u2003└ 🧩 Kehys × 3",
                                 "\u2003\u2003└ a.dxf × 2", "\u2003\u2003└ Tappi × 1 (ostettu)"]
    # Per batch: 3 Kehys and 6 a.dxf in each Runko.
    assert list(rows["Määrä"])[2:4] == ["3 · 15 · 30", "6 · 30 · 60"]
    col = rows.columns[-1]
    assert rows[col][0] == pytest.approx(rows[col][1] + rows[col][2], abs=0.02)
    assert rows[col][2] == pytest.approx(rows[col][3] + rows[col][4], abs=0.02)


def test_an_assembly_drawing_becomes_an_assembly_awaiting_its_missing_items():
    from streamlit.testing.v1 import AppTest

    def page():
        from types import SimpleNamespace

        import streamlit as st

        from core.items import NO_BLANK, Choice
        from tests.test_assemblies import _facts as facts
        from view import assemblies

        drawing = SimpleNamespace(names={"d": "3axd50001139896.dxf"},
                                  scores={"d": Choice(-1e9, NO_BLANK, valid=False)})
        plate = SimpleNamespace(names={"p": "3AXD50001016005.dxf"},
                                scores={"p": Choice(100, "puhdas aihio")})
        text = "3AXD50001016005\n3AXD50000026889\nTitle 3AXD50001139896"
        assemblies.sync_from_drawings({"d": drawing, "p": plate}, lambda cid: facts(text))
        a = st.session_state[assemblies.ASSEMBLIES]["3axd50001139896"]
        st.session_state["got"] = (a.name, a.drawn, a.awaited)
        # A loose plate's own drawing is no assembly.
        assemblies.sync_from_drawings({"p": plate}, lambda cid: facts(text))
        st.session_state["left"] = list(st.session_state[assemblies.ASSEMBLIES])

    at = AppTest.from_function(page).run()
    assert not at.exception
    assert at.session_state["got"] == ("3AXD50001139896", {"p": 1}, ["3AXD50000026889"])
    assert at.session_state["left"] == []


def test_an_assembly_holds_more_than_one_item():
    from core.assemblies import has_several

    assert has_several([1, 1]) and has_several([4])
    assert not has_several([1]) and not has_several([]) and not has_several([0, 1])


def test_a_drawing_of_one_item_once_is_no_assembly():
    from streamlit.testing.v1 import AppTest

    def page():
        from types import SimpleNamespace

        import streamlit as st

        from core.items import NO_BLANK, Choice
        from core.model import Assembly
        from tests.test_assemblies import _facts as facts
        from view import assemblies

        def drawing(cid, name):
            return SimpleNamespace(names={cid: name},
                                   scores={cid: Choice(-1e9, NO_BLANK, valid=False)})

        plate = SimpleNamespace(names={"p": "ITM-064555.dxf"},
                                scores={"p": Choice(100, "puhdas aihio")})
        items = {"one": drawing("one", "ASM-070000.dxf"), "four": drawing("four", "ASM-070001.dxf"),
                 "step": drawing("step", "ASM-070002.dxf"), "p": plate}
        texts = {"one": "ITM-064555", "four": "ITM-064555\n1 ITM-064555 Levy 4 pcs",
                 "step": "ITM-064555"}
        # A STEP assembly of the same number: its drawing joins it.
        store = st.session_state.setdefault(assemblies.ASSEMBLIES, {})
        store["asm-070002"] = Assembly("asm-070002", "ASM-070002", members={"p": 2},
                                       step_file="s1")
        assemblies.sync_from_drawings(items, lambda cid: facts(texts.get(cid, "")))
        st.session_state["got"] = {aid: a.drawing for aid, a in store.items()}

    at = AppTest.from_function(page).run()
    assert not at.exception
    assert at.session_state["got"] == {"asm-070001": "four", "asm-070002": "step"}


def test_every_card_of_a_number_called_out_is_in_the_assembly():
    from streamlit.testing.v1 import AppTest

    def page():
        from types import SimpleNamespace

        import streamlit as st

        from core.items import NO_BLANK, Choice
        from tests.test_assemblies import _facts as facts
        from view import assemblies

        def card(cid, *names, valid=True):
            return SimpleNamespace(names={cid if i == 0 else f"{cid}{i}": n
                                          for i, n in enumerate(names)},
                                   scores={cid: Choice(100, "puhdas aihio") if valid
                                           else Choice(-1e9, NO_BLANK, valid=False)})

        # Two cards go by 064555: b's other file is of that number too.
        items = {"d": card("d", "ASM-070000.dxf", valid=False),
                 "a": card("a", "ITM-064555.dxf"), "b": card("b", "ITM-064559.dxf", "ITM-064555.pdf"),
                 "c": card("c", "ITM-064556.dxf")}
        text = "ITM-064555\nITM-064556"
        assemblies.sync_from_drawings(items, lambda cid: facts(text))
        a = st.session_state[assemblies.ASSEMBLIES]["asm-070000"]
        st.session_state["got"] = (a.drawn, a.awaited)

    at = AppTest.from_function(page).run()
    assert not at.exception
    assert at.session_state["got"] == ({"a": 1, "b": 1, "c": 1}, [])


def test_one_assembly_per_part_number_with_its_subassemblies():
    from streamlit.testing.v1 import AppTest

    def page():
        from types import SimpleNamespace

        import streamlit as st

        from core.items import NO_BLANK, Choice
        from core.model import Assembly
        from tests.test_assemblies import _facts as facts
        from view import assemblies

        def drawing(cid, name):
            return SimpleNamespace(names={cid: name},
                                   scores={cid: Choice(-1e9, NO_BLANK, valid=False)})

        def plate(cid, name):
            return SimpleNamespace(names={cid: name}, scores={cid: Choice(100, "puhdas aihio")})

        items = {"top": drawing("top", "ASM-070000.pdf"), "sub": drawing("sub", "ASM-070100.dxf"),
                 "a": plate("a", "ITM-064555.dxf"), "b": plate("b", "ITM-064556.dxf"),
                 "c": plate("c", "ITM-064557.dxf")}
        texts = {  # the top: the subassembly × 2 (BOM) and a plate; the sub: two plates
            "top": "1 ASM-070100 Kehys 2 pcs\nASM-070100\nITM-064555\n2 ITM-064555 Levy 3 pcs",
            "sub": "ITM-064556\nITM-064557\nITM-064555"}
        # The STEP model of the sub has the same part number: one assembly.
        store = st.session_state.setdefault(assemblies.ASSEMBLIES, {})
        store["asm-070100"] = Assembly("asm-070100", "ASM-070100", members={"b": 4},
                                       step_file="s1")
        for _ in range(2):
            assemblies.sync_from_drawings(items, lambda cid: facts(texts.get(cid, "")))
        cards = {c: c for c in items}
        got = {a.id: (a.parts, a.children) for a in assemblies.current(cards)}
        st.session_state["got"] = (sorted(store), got)

    at = AppTest.from_function(page).run()
    assert not at.exception
    ids, got = at.session_state["got"]
    assert ids == ["asm-070000", "asm-070100"]
    # The STEP's kpl (4) beats the drawing's callout (1); the top's plate
    # 064555 is also called out on the sub's drawing, but sits in the sub only.
    assert got["asm-070100"] == ({"b": 4, "c": 1, "a": 1}, {})
    assert got["asm-070000"] == ({}, {"asm-070100": 2})


def test_a_subassembly_is_priced_inside_its_parent():
    from core.assemblies import counts, tops, tree_prices

    sub = Assembly("s", "Kehys", {"p": 2}, [BoughtPart("Tappi", 1, 1.0)])
    top = Assembly("t", "Runko", {"q": 1}, children={"s": 3})
    assert [a.id for a in tops([sub, top])] == ["t"]
    assert counts([sub, top]) == {"t": 1, "s": 3}
    assert per_unit([sub, top]) == {"p": 6, "q": 1}
    prices = tree_prices([sub, top], {"p": [2.0], "q": [5.0]}, [10])
    assert prices["s"][0].qty == 30 and prices["s"][0].unit == pytest.approx(5.0)
    assert prices["t"][0].parts == pytest.approx(5.0 + 3 * 5.0)
    # A loop is cut: neither is the other's subassembly.
    loop = Assembly("s", "Kehys", children={"t": 1})
    assert sorted(a.id for a in tops([loop, top])) == ["s", "t"]


def test_the_drawing_notes_give_each_fastener_line():
    from core.dxf import fastener_lines

    texts = ["M5-PURISTEMUTTERIT X4KPL", "HUOM: M4-PURISTEMUTTERIT 5KPL"]
    assert fastener_lines(texts) == [("M5-PURISTEMUTTERIT", 4), ("M4-PURISTEMUTTERIT", 5)]


def test_a_drawing_pdf_gives_each_fastener_with_its_pcs_count():
    from core.fasteners import page_fasteners
    from core.materials import pdf_pages
    from tests.fastener_pdf import drawing_pdf

    assert sorted(page_fasteners(pdf_pages(drawing_pdf()))) == [
        ("M5 KALEI NUT", 4), ("M6 KALEI NUT", 6), ("PEM-FH-M4-12", 25),
        ("PEM-FH-M4-8", 2), ("PEM-FH-M6-12", 2)]


def test_only_an_assembly_drawings_own_notes_are_its_bought_parts():
    from streamlit.testing.v1 import AppTest

    def page():
        import streamlit as st

        from core.model import Assembly
        from view import assemblies

        store = st.session_state.setdefault(assemblies.ASSEMBLIES, {})
        store["drawing:d"] = Assembly("drawing:d", "Runko", members={"p": 1}, drawing="d")
        lines = {"d": [("M6-RUUVIT", 4)], "p": [("M5-PURISTEMUTTERIT", 4)]}
        assemblies.sync_drawing_fasteners(lines, lambda cid: "RST 1.4301")
        assemblies.sync_drawing_fasteners(lines)                    # only once
        st.session_state["drawn"] = [(b.name, b.qty, b.eur) for b in store["drawing:d"].bought]

    at = AppTest.from_function(page).run()
    assert not at.exception
    assert at.session_state["drawn"] == [("M6-RUUVIT", 4, 0.80)]


def test_on_the_page_a_parts_fasteners_are_its_own_bought_parts_wherever_it_goes():
    from streamlit.testing.v1 import AppTest

    from view.assemblies import ASSEMBLIES
    from view.dxf_files import PARTS

    at = AppTest.from_file("fastener_page.py", default_timeout=60).run()
    assert not at.exception
    assert at.session_state[ASSEMBLIES] == {}          # fasteners make no assembly
    own = at.session_state[PARTS]
    assert [(b.name, b.qty, b.source) for b in own["f0"].bought] \
        == [("M5-PURISTEMUTTERIT", 4, "levy.dxf")]
    assert sorted((b.name, b.qty) for b in own["f3"].bought) == [
        ("M5 KALEI NUT", 4), ("M6 KALEI NUT", 6), ("PEM-FH-M4-12", 25),
        ("PEM-FH-M4-8", 2), ("PEM-FH-M6-12", 2)]
    assert {b.source for b in own["f3"].bought} == {"kotelo.pdf"}
    assert own["f1"].bought == []
    # Priced on the card: 4 × (0.05 + 0.20) per piece, the count gone.
    work = at.session_state["work"]
    assert work["f0"].fasteners == 4
    assert sum(b.unit * b.qty for b in work["f0"].bought) == pytest.approx(1.00)
    keys = {n.key for n in at.number_input}
    assert not {f"work_{k}_f0" for k in ("fasteners", "fastener_eur", "insert_eur")} & keys
    assert "work_weld_f0" in keys
    # A removed card leaves no Ostetut osat behind.
    at.button(key="dxf_del_f0").click().run()
    assert not at.exception
    seeds = at.session_state["bought_seeds"]
    assert "f0" not in at.session_state[PARTS] and "work_bought_f0" not in seeds
    assert "work_bought_f3" in seeds


def test_a_parts_own_bought_parts_are_rows_under_it_in_the_price_table():
    from core.model import BoughtPart
    from view.quote import _bought_rows

    work = WorkInputs(fasteners=4, bought=(BoughtPart("M5-PURISTEMUTTERIT", 4, 0.05, 0.20),))
    assert _bought_rows(work, 2, 2, 3) == [
        {"name": "  └ M5-PURISTEMUTTERIT × 4 (ostettu)", "per": 8,
         "units": [2.0, 2.0, 2.0]}]
    assert _bought_rows(WorkInputs(fasteners=4), 1, 1, 3) == []
    assert _bought_rows(None, 1, 1, 3) == []
