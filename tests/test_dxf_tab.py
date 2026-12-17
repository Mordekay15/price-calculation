"""The DXF tab's result cache: Sparrow settings are saved with a result, not
part of its key, so changing one keeps every result for per-group re-nesting."""

from dataclasses import replace

from core.model import Product
from view.common import SheetSettings
from view.dxf_nesting import _nesting_diff, _run_label, _Settings, _sig


def settings(**kw) -> _Settings:
    base = dict(nest_mode="separate", sheet=SheetSettings(), time_limit=4, margin_pct=15.0)
    return _Settings(**{**base, **kw})


PRODS = [Product(id="a", qty=2, angles=(0, 90))]
KEY = ("S235", "2", "a")


def test_sparrow_settings_do_not_change_the_cache_key():
    assert _sig(KEY, PRODS, settings()) == _sig(KEY, PRODS, settings(
        time_limit=10, sheet=SheetSettings(rankavali_mm=5, edges_mm=(10, 0, 0, 0))))


def test_a_single_part_keeps_its_result_when_the_nesting_mode_changes():
    combined, separate = ("S235", "2"), ("S235", "2", "a")
    assert _sig(combined, PRODS, settings()) == _sig(separate, PRODS, settings())
    two = PRODS + [Product(id="b", qty=1, angles=(0, 90))]
    assert _sig(combined, two, settings()) != _sig(separate, PRODS, settings())


def test_a_quantity_changes_the_cache_key_the_margin_does_not():
    # The margin only prices a nesting: the result is kept and priced again.
    assert _sig(KEY, PRODS, settings()) == _sig(KEY, PRODS, settings(margin_pct=20.0))
    assert _sig(KEY, PRODS, settings()) != _sig(KEY, [replace(PRODS[0], qty=3)], settings())


def test_a_nesting_angle_change_re_nests_the_group():
    fixed = [replace(PRODS[0], angles=(0,))]
    assert _sig(KEY, PRODS, settings()) != _sig(KEY, fixed, settings())


def test_a_shape_changed_by_hand_re_nests_the_group():
    # The same file, its outline changed (e.g. the outer edge used): nested again.
    from core.model import FlatShape

    drawn = FlatShape("f", [(0, 0), (300, 0), (300, 200), (0, 200)])
    edge = replace(drawn, outline=[(0, 0), (300, 0), (300, 180), (0, 200)])
    a, b = (replace(PRODS[0], shape=s, source="f") for s in (drawn, edge))
    assert _sig(KEY, [a], settings()) != _sig(KEY, [b], settings())
    assert _sig(KEY, [a], settings()) == _sig(KEY, [replace(a, shape=replace(drawn))], settings())


def test_a_price_set_later_nests_a_changed_price_only_prices():
    # Copper first unpriced has no sheet size to nest on: priced later, it is
    # nested. A changed €/kg keeps the nesting (it is priced again), as does a
    # price for another material.
    from core.pricing import (
        COPPER_MATERIAL,
        COPPER_THICKNESSES,
        build_copper_section,
        build_lookup,
    )

    def copper(price_kg, **other):
        return settings(lookup=build_lookup({**build_copper_section(price_kg), **other}))

    key, thickness = (COPPER_MATERIAL, COPPER_THICKNESSES[0]), COPPER_THICKNESSES[0]
    unpriced, priced = _sig(key, PRODS, copper(None)), _sig(key, PRODS, copper(15.5))
    assert unpriced != priced                              # set later: nest it
    assert priced == _sig(key, PRODS, copper(15.9))       # changed: price it again
    steel = {"tata": [{"Paksuus (mm)": thickness, "S235 | 1000x2000": 900.0}]}
    assert priced == _sig(key, PRODS, copper(15.5, **steel))   # other material: kept


def test_a_thickness_or_material_with_the_same_sheet_sizes_keeps_the_nesting():
    lookup = {(t, f"{m} | 1000x2000"): 900.0 for t in ("2", "3") for m in ("S235", "S355")}
    keep = settings(lookup=lookup)
    assert _sig(("S235", "2"), PRODS, keep) == _sig(("S235", "3"), PRODS, keep)
    assert _sig(("S235", "2"), PRODS, keep) == _sig(("S355", "2"), PRODS, keep)


def test_nesting_diff_names_only_the_changed_settings():
    old, new = settings().nesting(), settings(time_limit=10).nesting()
    assert _nesting_diff(old, new) == "hakuaika 4 s (nyt 10 s)"
    assert _nesting_diff(new, new) == ""


def test_edge_gaps_read_as_one_value_or_per_edge():
    old = settings().nesting()
    same = settings(sheet=SheetSettings(edges_mm=(10, 10, 10, 10))).nesting()
    mixed = settings(sheet=SheetSettings(edges_mm=(10, 0, 5, 5))).nesting()
    assert _nesting_diff(old, same) == "reunavara 0 mm (nyt 10 mm)"
    assert _nesting_diff(old, mixed) == (
        "reunavara 0 mm (nyt ylä 10, ala 0, vasen 5, oikea 5 mm)")


def test_edges_map_to_the_packers_gaps_in_order():
    gaps = SheetSettings(edges_mm=(1, 2, 3, 4)).gaps()
    assert (gaps.top, gaps.bottom, gaps.left, gaps.right) == (1, 2, 3, 4)


def test_run_label_counts_only_new_groups():
    assert _run_label(3, 0, 3) == "Laske levykäyttö"
    assert _run_label(2, 0, 3) == "Laske levykäyttö — 2 uutta"
    assert _run_label(1, 2, 4) == "Laske levykäyttö — 1 uusi"
    assert _run_label(0, 1, 2) == "Laske levykäyttö — ei uusia osia"
    assert _run_label(0, 0, 2) == "Laske levykäyttö — kaikki laskettu"


def test_dropped_files_become_cards_and_poista_removes_one():
    from streamlit.testing.v1 import AppTest

    def page():
        from types import SimpleNamespace

        import ezdxf
        import streamlit as st

        from tests.conftest import dxf_bytes
        from view.dxf_files import cards, evict, ingest

        doc = ezdxf.new()
        doc.modelspace().add_lwpolyline([(0, 0), (100, 0), (100, 50), (0, 50)], close=True)
        data = dxf_bytes(doc)
        drop = st.session_state.pop("drop", [])
        files = [SimpleNamespace(file_id=i, name=f"{i}.dxf", getvalue=lambda: data) for i in drop]
        if st.session_state.get("remove"):
            evict(st.session_state.pop("remove"))
        st.session_state["new"] = ingest(files)
        st.session_state["shown"] = list(cards())

    at = AppTest.from_function(page)
    at.session_state["drop"] = ["a", "b"]
    at.run()
    assert at.session_state["new"] and at.session_state["shown"] == ["a", "b"]
    assert at.session_state["dxf_inbox"] == 1                # the drop area starts over
    at.session_state["remove"] = "a"
    at.run()
    assert at.session_state["shown"] == ["b"]
    assert not at.session_state["new"]
    at.session_state["drop"] = ["a2"]                        # dropped again
    at.run()
    assert at.session_state["shown"] == ["b", "a2"]


def test_a_file_dropped_again_is_warned_about_and_not_added():
    from streamlit.testing.v1 import AppTest

    def page():
        from types import SimpleNamespace
        from unittest import mock

        import ezdxf
        import streamlit as st

        from tests.conftest import dxf_bytes
        from view.dxf_files import evict, render_drop_area

        doc = ezdxf.new()
        doc.modelspace().add_lwpolyline([(0, 0), (100, 0), (100, 50), (0, 50)], close=True)
        data = dxf_bytes(doc)
        drop = st.session_state.pop("drop", [])
        files = [SimpleNamespace(file_id=i, name=n, getvalue=lambda: data) for i, n in drop]
        if st.session_state.get("remove"):
            evict(st.session_state.pop("remove"))
        with mock.patch.object(st, "file_uploader", return_value=files):
            st.session_state["shown"] = [d.name for _, d in render_drop_area()]

    at = AppTest.from_function(page)
    at.session_state["drop"] = [("a", "x.dxf"), ("b", "y.dxf"), ("c", "x.dxf")]
    at.run()
    assert at.session_state["shown"] == ["x.dxf", "y.dxf"]   # the second x.dxf skipped
    assert "x.dxf" in at.warning[0].value and "osa #1" in at.warning[0].value
    at.session_state["drop"] = [("d", "y.dxf"), ("e", "z.dxf")]
    at.run()
    assert at.session_state["shown"] == ["x.dxf", "y.dxf", "z.dxf"]
    assert "y.dxf" in at.warning[0].value and "osa #2" in at.warning[0].value
    at.run()
    assert "y.dxf" in at.warning[0].value                     # still there on a click
    names, _until = at.session_state["dxf_dupes"]
    at.session_state["dxf_dupes"] = (names, 0.0)               # 15 s later
    at.run()
    assert not at.warning
    at.session_state["remove"] = "a"
    at.session_state["drop"] = [("f", "x.dxf")]               # removed, then dropped again
    at.run()
    assert at.session_state["shown"] == ["y.dxf", "z.dxf", "x.dxf"] and not at.warning


def dxf_page(n):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file("dxf_page.py")
    at.session_state["quote_batches"] = True    # Eräkoot on
    at.session_state["n"] = n
    return at.run()


def test_one_part_takes_its_nesting_angle_from_the_run_row():
    at = dxf_page(1)
    assert [p.key for p in at.pills if p.key.startswith("dxf_turn")] == ["dxf_turn"]   # none on the card
    assert at.session_state["angles"] == [(0, 90)]   # both: free, by default
    at.pills(key="dxf_turn").set_value([0]).run()
    assert at.session_state["angles"] == [(0,)]
    at.pills(key="dxf_turn").set_value([]).run()
    assert at.session_state["angles"] == [()] and at.warning


def test_several_parts_share_one_angle_or_choose_per_part():
    at = dxf_page(2)
    assert not at.toggle(key="dxf_angle_per_part").value
    at.pills(key="dxf_turn").set_value([90]).run()
    assert at.session_state["angles"] == [(90,), (90,)]
    at.toggle(key="dxf_angle_per_part").set_value(True).run()
    assert {p.key for p in at.pills if p.key.startswith("dxf_turn_")} == {"dxf_turn_f0", "dxf_turn_f1"}
    at.pills(key="dxf_turn_f1").set_value([0]).run()
    assert at.session_state["angles"] == [(0, 90), (0,)]


def fill_first_card(at):
    at.selectbox(key="dxf_mat_f0").set_value("S235").run()
    return at.selectbox(key="dxf_th_f0").set_value("2").run()


def test_the_first_material_can_be_given_to_the_other_parts(caplog):
    import logging

    import streamlit.elements.lib.policies as policies

    at = fill_first_card(dxf_page(3))
    assert any("samaa materiaalia" in m.value for m in at.markdown)
    policies._LOGGER.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.WARNING):
            at.button(key="dxf_fill_yes_f1").click().run()
    finally:
        policies._LOGGER.removeHandler(caplog.handler)
    assert at.session_state["materials"] == [("S235", "2")] * 3
    assert not any("samaa materiaalia" in m.value for m in at.markdown)   # gone
    # the other cards' selectboxes are rebuilt, not set: no Streamlit warning
    assert not [r for r in caplog.records if "Session State" in r.getMessage()]


def test_no_keeps_the_others_empty_and_stops_asking():
    at = fill_first_card(dxf_page(2))
    at.button(key="dxf_fill_no_f1").click().run()
    assert at.session_state["materials"] == [("S235", "2"), (None, None)]
    at.selectbox(key="dxf_mat_f1").set_value("S235").run()
    assert not any("samaa materiaalia" in m.value for m in at.markdown)


def fill_questions(at):
    return [b.key for b in at.button if b.key.startswith("dxf_fill_yes_")]


def page_order(at) -> list[str]:
    """The cards (``#1``…) and the question (``?``) from the top of the page."""
    order = []
    for m in at.markdown:
        if "samaa materiaalia" in m.value:
            order.append("?")
        elif m.value.startswith("**#"):
            order.append(m.value[2:].split("**")[0])
    return order


def test_the_question_is_asked_once_between_the_filled_and_the_next_card():
    at = fill_first_card(dxf_page(3))
    assert fill_questions(at) == ["dxf_fill_yes_f1"]
    assert page_order(at) == ["#1", "?", "#2", "#3"]
    assert any("osille (2 kpl)" in m.value and "osalla #1" in m.value for m in at.markdown)


def test_new_files_are_asked_about_on_the_first_new_card_only():
    at = fill_first_card(dxf_page(2))
    at.button(key="dxf_fill_yes_f1").click().run()
    at.session_state["add"] = 2
    at.run()
    assert at.session_state["materials"][2:] == [(None, None)] * 2
    assert fill_questions(at) == ["dxf_fill_yes_f2"]          # once, not per filled card
    assert page_order(at) == ["#1", "#2", "?", "#3", "#4"]    # before the new cards
    at.button(key="dxf_fill_yes_f2").click().run()
    assert at.session_state["materials"] == [("S235", "2")] * 4
    assert not fill_questions(at)


def test_one_part_is_never_asked():
    at = fill_first_card(dxf_page(1))
    assert not any("samaa materiaalia" in m.value for m in at.markdown)


def test_a_margin_change_reprices_without_running_sparrow_again():
    # The same group nested twice, at 15 % and 20 % margin: the second time
    # every Sparrow question is answered from the session, and only the price
    # changes. A new search time asks Sparrow again.
    from streamlit.testing.v1 import AppTest

    def page():
        import ezdxf
        import streamlit as st

        import view.dxf_nesting as tab
        from core.model import Product
        from core.readers import read_dxf_file
        from tests.conftest import dxf_bytes
        from tests.test_sparrow import fake_solver
        from view.common import SheetSettings

        runs = st.session_state.setdefault("runs", [])

        def counting(instance, *, executable, time_limit_sec, min_item_separation, **_):
            runs.append(time_limit_sec)
            return fake_solver(instance, separation=min_item_separation)

        doc = ezdxf.new()
        doc.header["$INSUNITS"] = 4
        doc.modelspace().add_lwpolyline([(0, 0), (100, 0), (100, 50), (0, 50)], close=True)
        shape = read_dxf_file(dxf_bytes(doc), "p", "p.dxf").shapes[0]
        prods = [Product(id="p", name="p.dxf", shape=shape, qty=30, angles=(0, 90))]
        lookup = {("2", "S235 | 1000x2000"): 900.0}
        totals = st.session_state.setdefault("totals", [])
        real, tab.run_sparrow = tab.run_sparrow, counting
        try:
            for margin, time_limit in ((15.0, 4), (20.0, 4), (20.0, 8)):
                settings = tab._Settings("combined", SheetSettings(), time_limit, margin, lookup)
                entry = tab._nester(lookup, settings, "sparrow")(("S235", "2"), prods)
                totals.append((len(runs), round(entry["result"].options[0].total_eur, 2)))
        finally:
            tab.run_sparrow = real

    at = AppTest.from_function(page).run()
    assert not at.exception
    (n15, eur15), (n20, eur20), (n8s, _) = at.session_state["totals"]
    assert n15 > 0 and n20 == n15                     # margin change: no new runs
    assert eur20 > eur15                              # but the new price
    assert n8s > n20                                  # a new search time runs again


def test_price_only_changes_update_without_the_calculate_button():
    # Calculated once; then the margin, the thickness and one sheet size's
    # €/tn change — each shows at once (re-priced, or planned again from the
    # remembered runs), never running Sparrow. A new quantity waits.
    from streamlit.testing.v1 import AppTest

    def page():
        import ezdxf
        import streamlit as st

        import view.dxf_nesting as tab
        from core.model import Product
        from core.readers import read_dxf_file
        from core.sheet_cost import group_products
        from tests.conftest import dxf_bytes
        from tests.test_sparrow import fake_solver
        from view.common import SheetSettings

        runs = st.session_state.setdefault("runs", [0])

        def counting(instance, *, executable, time_limit_sec, min_item_separation, **_):
            runs[0] += 1
            return fake_solver(instance, separation=min_item_separation)

        step = st.session_state.get("step", {})
        doc = ezdxf.new()
        doc.header["$INSUNITS"] = 4
        doc.modelspace().add_lwpolyline([(0, 0), (300, 0), (300, 200), (0, 200)], close=True)
        shape = read_dxf_file(dxf_bytes(doc), "p", "p.dxf").shapes[0]
        lookup = {}
        for t in ("2", "3"):
            lookup[(t, "S235 | 1000x2000")] = 900.0
            lookup[(t, "S235 | 1250x2500")] = step.get("price", 870.0)
        prods = [Product(id="p", name="p.dxf", material="S235",
                         thickness=step.get("thickness", "2"), width=300, height=200,
                         qty=step.get("qty", 40), angles=(0, 90), shape=shape)]
        settings = tab._Settings("combined", SheetSettings(), 4, step.get("margin", 15.0), lookup)
        cache = st.session_state.setdefault(tab._CACHE, {})
        real, tab.run_sparrow = tab.run_sparrow, counting
        try:
            st.session_state["replanned"] = tab._show(
                group_products(prods, "combined"), settings, cache,
                tab._nester(lookup, settings, "sparrow"),
                lambda s: tab._nester(lookup, s, "sparrow", remembered_only=True),
                run=step.get("run", False))[0]
            # Nested in the background: wait for it here, while the fake
            # solver is in place; the next run draws the result.
            assert tab.job_for(cache).wait(60)
        finally:
            tab.run_sparrow = real

    def show(at, **step):
        at.session_state["step"] = step
        at.run()
        assert not at.exception
        total = [m.value for m in at.metric if m.label == "Yhteensä €"]
        waiting = any("Odottaa laskentaa" in c.value for c in at.caption)
        return at.session_state["runs"][0], (total[0] if total else None), waiting

    at = AppTest.from_function(page, default_timeout=60)
    runs, first, waiting = show(at, run=True)
    assert runs > 0 and not first and not waiting     # nested in the background
    assert any("Jonossa" in c.value for c in at.caption) or at.get("progress")
    runs, first, _ = show(at)                         # then the result shows
    assert first
    assert show(at, margin=20.0)[:2] != (runs, first) and show(at, margin=20.0)[0] == runs
    assert not at.session_state["replanned"]                      # just re-priced
    assert show(at, thickness="3")[0] == runs                     # thickness: re-priced
    after, total, waiting = show(at, price=500.0)                 # uneven: planned again
    assert after == runs and total and not waiting and at.session_state["replanned"]
    assert show(at, qty=41)[2]                                    # new quantity: the button


def test_a_pdf_links_to_its_part_and_fills_its_material():
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file("dxf_docs_page.py", default_timeout=30).run()
    assert not at.exception
    assert any("100325-revA.pdf" in e.label for e in at.expander)     # on card #1
    assert at.session_state["materials"] == [("S355MC", "3"), (None, None)]
    assert not any("Materiaaliehdotukset" in e.label for e in at.expander)


def test_a_parts_numbered_files_and_drawing_make_one_card():
    from streamlit.testing.v1 import AppTest

    def page():
        import io
        from types import SimpleNamespace

        import ezdxf
        from reportlab.pdfgen import canvas

        from tests.conftest import dxf_bytes
        from view.dxf_files import cards, ingest
        from view.dxf_tab import _render_part_cards

        doc = ezdxf.new()
        doc.header["$INSUNITS"] = 4
        doc.modelspace().add_lwpolyline([(0, 0), (100, 0), (100, 50), (0, 50)], close=True)
        data = dxf_bytes(doc)
        buf = io.BytesIO()
        pdf = canvas.Canvas(buf)
        pdf.drawString(72, 720, "3AUA0000098622")
        pdf.save()
        if not cards():
            ingest([SimpleNamespace(file_id=f"f{i}", name=f"3aua0000098622_{i}.dxf",
                                    getvalue=lambda: data) for i in (1, 2)]
                   + [SimpleNamespace(file_id="d", name="3AUA0000098622.pdf",
                                      getvalue=lambda: buf.getvalue())])
        _render_part_cards(list(cards().items()), ["S235"],
                           {("2", "S235 | 1000x2000"): 900.0}, False)

    at = AppTest.from_function(page, default_timeout=30).run()
    assert not at.exception
    assert list(at.session_state["dxf_parts"]) == ["f1"]
    assert sum("3AUA0000098622.pdf" in e.label for e in at.expander) == 1
    files = " ".join(m.proto.help for m in at.markdown if m.value.startswith("**#1**"))
    assert "✓ 3aua0000098622_1.dxf" in files and "3aua0000098622_2.dxf" in files


def test_a_unitless_dxf_is_confirmed_by_its_pdf_drawing():
    from streamlit.testing.v1 import AppTest

    def page():
        import io
        from types import SimpleNamespace

        import ezdxf
        from reportlab.pdfgen import canvas

        from tests.conftest import dxf_bytes
        from view.dxf_files import cards, ingest
        from view.dxf_tab import _render_part_cards

        doc = ezdxf.new()
        doc.header["$INSUNITS"] = 0
        doc.modelspace().add_lwpolyline([(0, 0), (516.4, 0), (516.4, 393.3), (0, 393.3)],
                                        close=True)
        data = dxf_bytes(doc)
        buf = io.BytesIO()
        pdf = canvas.Canvas(buf)
        pdf.drawString(72, 720, "3AUA0000098622 (516.4)")
        pdf.save()
        if not cards():
            ingest([SimpleNamespace(file_id="f", name="3aua0000098622_2.dxf",
                                    getvalue=lambda: data),
                    SimpleNamespace(file_id="d", name="3AUA0000098622.pdf",
                                    getvalue=lambda: buf.getvalue())])
        _render_part_cards(list(cards().items()), ["S235"],
                           {("2", "S235 | 1000x2000"): 900.0}, False)

    at = AppTest.from_function(page, default_timeout=30).run()
    assert not at.exception
    assert "dxf_unit_ok_f" not in [c.key for c in at.checkbox]
    assert any("vahvistettu: PDF-piirustuksen mitta 516.4 mm" in m.proto.help
               for m in at.markdown)   # on the size in the header


def test_empty_cards_get_their_drawings_material_once_and_conflicts_wait():
    from streamlit.testing.v1 import AppTest

    def page():
        import streamlit as st

        from core.items import STEP_CHOICE
        from core.model import Fact, Part, PartSource
        from core.readers import _material_facts
        from view import material_agent

        facts = {"a": _material_facts("MAT=S355MC\nt=3 mm", "a"),
                 "b": _material_facts("MAT=S355MC\nMAT=AISI 304", "b"),
                 "c": [Fact("thickness", 2.0, "c", "t = 2 mm", strength="measured")]}
        cards = st.session_state.setdefault("cards", {
            cid: Part(cid, [PartSource(cid, f"{cid}.dxf", "part_number", STEP_CHOICE)], cid)
            for cid in facts})
        material_agent.auto_fill(cards, facts.get, lambda fid: f"{fid}.dxf",
                                 ["S355MC", "RST 304"], lambda m: ["2", "3"])

    at = AppTest.from_function(page, default_timeout=30).run()
    assert not at.exception
    cards = at.session_state["cards"]
    assert (cards["a"].material.value, cards["a"].thickness.value) == ("S355MC", "3")
    assert "a.dxf (DXF)" in cards["a"].material.source
    assert cards["b"].material.value is None and cards["b"].material.conflict
    assert not cards["c"].material.value
    cards["a"].material.set(None)         # the user cleared card a: it stays clear
    at.run()
    assert at.session_state["cards"]["a"].material.value is None


def test_files_the_app_cant_use_are_skipped_and_named():
    from streamlit.testing.v1 import AppTest

    def page():
        from types import SimpleNamespace

        import ezdxf
        import streamlit as st

        from tests.conftest import dxf_bytes
        from view.dxf_files import cards, ingest

        doc = ezdxf.new()
        doc.modelspace().add_lwpolyline([(0, 0), (100, 0), (100, 50), (0, 50)], close=True)
        data = dxf_bytes(doc)
        if "done" not in st.session_state:
            st.session_state["done"] = True
            ingest([SimpleNamespace(file_id=i, name=n, getvalue=lambda: data) for i, n in
                    [("a", "3aua0000098622.prt.1"), ("b", "a4_v_abb_form.frm.1"),
                     ("c", "3aua0000098622_2.dxf")]])
        st.session_state["shown"] = list(cards())
        st.session_state["skipped"] = st.session_state.get("dxf_skipped")

    at = AppTest.from_function(page).run()
    assert not at.exception
    assert at.session_state["shown"] == ["c"]
    assert at.session_state["skipped"] == ["3aua0000098622.prt.1", "a4_v_abb_form.frm.1"]


def test_a_zip_of_item_folders_becomes_one_card_per_folder():
    from streamlit.testing.v1 import AppTest

    def page():
        import io
        import zipfile
        from types import SimpleNamespace

        import ezdxf
        import streamlit as st
        from reportlab.pdfgen import canvas

        from tests.conftest import dxf_bytes
        from view.dxf_files import card_docs, ingest, parts, sync

        def part(w, h, frame=False):
            doc = ezdxf.new()
            doc.header["$INSUNITS"] = 4
            msp = doc.modelspace()
            if frame:                                  # a drawing sheet, naming nothing
                msp.add_lwpolyline([(0, 0), (297, 0), (297, 210), (0, 210)], close=True)
                msp.add_lwpolyline([(20, 20), (70, 20), (70, 60), (20, 60)], close=True)
            else:
                msp.add_lwpolyline([(0, 0), (w, 0), (w, h), (0, h)], close=True)
            return dxf_bytes(doc)

        pdf = io.BytesIO()
        c = canvas.Canvas(pdf)
        c.drawString(72, 720, "Drawing sheet")
        c.save()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("tilaus/ITM-072558/ITM-072558_A.dxf", part(100, 50))
            zf.writestr("tilaus/ITM-072558/DRW-023179_A.dxf", part(0, 0, frame=True))
            zf.writestr("tilaus/ITM-072558/DRW-023179_A.pdf", pdf.getvalue())
            zf.writestr("tilaus/ITM-072558/ITM-072558.prt.1", b"creo")
            zf.writestr("tilaus/100325/100325.dxf", part(80, 40))
            zf.writestr("tilaus/100325/100325.dxf.bak", b"old")
        if "done" not in st.session_state:
            st.session_state["done"] = True
            ingest([SimpleNamespace(file_id="z", name="tilaus.zip",
                                    getvalue=lambda: buf.getvalue())])
        cards = sync()
        items = parts()
        st.session_state["cards"] = [sorted(items[cid].names.values()) for cid, _ in cards]
        st.session_state["links"] = {items[c].names[c]: len(ids)
                                     for c, ids in card_docs().items()}
        st.session_state["skipped"] = st.session_state.get("dxf_skipped")
        st.session_state["sources"] = sorted(
            (s.name, s.linked_by, s.choice.valid) for item in items.values() for s in item.sources)

    at = AppTest.from_function(page, default_timeout=30).run()
    assert not at.exception
    assert at.session_state["cards"] == [["100325.dxf"],
                                         ["DRW-023179_A.dxf", "ITM-072558_A.dxf"]]
    # Each file on a card is a PartSource, with how it came there.
    assert at.session_state["sources"] == [
        ("100325.dxf", "part_number", True), ("DRW-023179_A.dxf", "folder", True),
        ("ITM-072558_A.dxf", "part_number", True)]
    # The PDF names no part: it goes to the card of its folder.
    assert at.session_state["links"] == {"DRW-023179_A.dxf": 1}
    assert sorted(at.session_state["skipped"]) == ["100325.dxf.bak", "ITM-072558.prt.1"]


def test_the_same_file_in_two_folders_is_kept_once():
    import pytest
    from streamlit.testing.v1 import AppTest

    pytest.importorskip("OCP")

    def page():
        import io
        import zipfile
        from types import SimpleNamespace

        import ezdxf
        import streamlit as st
        from reportlab.pdfgen import canvas

        from tests.conftest import dxf_bytes
        from tests.step_models import l_bracket, part_step
        from view import bom, files
        from view.dxf_files import card_docs, ingest, parts, sync

        doc = ezdxf.new()
        doc.header["$INSUNITS"] = 4
        doc.modelspace().add_lwpolyline([(0, 0), (100, 0), (100, 50), (0, 50)], close=True)
        pdf = io.BytesIO()
        c = canvas.Canvas(pdf)
        c.drawString(72, 720, "Drawing sheet")
        c.save()
        other = io.BytesIO()
        c = canvas.Canvas(other)
        c.drawString(72, 720, "Another revision")
        c.save()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            dxf = dxf_bytes(doc)
            zf.writestr("RFQ/100325.dxf", dxf)
            zf.writestr("RFQ/kopio/100325.dxf", dxf)                # no second card
            zf.writestr("RFQ/100325.pdf", pdf.getvalue())
            zf.writestr("RFQ/kopio/100325.pdf", pdf.getvalue())     # the same file again
            zf.writestr("RFQ/vanha/100325.pdf", other.getvalue())   # same name, not the same
            model = part_step(l_bracket(), "100325")
            zf.writestr("RFQ/100325.stp", model)
            zf.writestr("RFQ/kopio/100325.stp", model)
        if "done" not in st.session_state:
            st.session_state["done"] = True
            ingest([SimpleNamespace(file_id="z", name="RFQ.zip", getvalue=lambda: buf.getvalue())])
            # The same PDF dropped loose as well.
            ingest([SimpleNamespace(file_id="p", name="100325.pdf", getvalue=lambda: pdf.getvalue())])
        st.session_state["cards"] = len(sync())
        st.session_state["dxfs"] = len(files.of_kind("dxf"))
        st.session_state["links"] = {c: [files.get(d).folder for d in ids]
                                     for c, ids in card_docs().items()}
        st.session_state["models"] = len(bom.models())
        st.session_state["steps"] = [[m for m in p.members if bom.is_source(m)]
                                     for p in parts().values()]

    at = AppTest.from_function(page, default_timeout=60).run()
    assert not at.exception
    (folders,) = at.session_state["links"].values()
    assert sorted(folders) == ["RFQ", "RFQ/vanha"]
    assert at.session_state["models"] == 1
    assert at.session_state["dxfs"] == 1 and at.session_state["cards"] == 1
    assert [len(s) for s in at.session_state["steps"]] == [1]
    assert at.session_state["dxf_dupes"][0] == ["100325.pdf"]   # the loose one, warned about


def test_a_drop_reads_its_pdfs_at_once():
    # The PDFs are read in the drop (under its progress bar), not on the
    # next run with nothing on the screen.
    from streamlit.testing.v1 import AppTest

    def page():
        import io
        import zipfile
        from types import SimpleNamespace

        import streamlit as st
        from reportlab.pdfgen import canvas

        from view import files
        from view.dxf_files import ingest

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for i in range(7):
                pdf = io.BytesIO()
                c = canvas.Canvas(pdf)
                c.drawString(72, 720, f"Material: S235JR  drawing {i}")
                c.save()
                zf.writestr(f"RFQ/10032{i}.pdf", pdf.getvalue())
        if "done" not in st.session_state:
            st.session_state["done"] = True
            ingest([SimpleNamespace(file_id="z", name="RFQ.zip", getvalue=lambda: buf.getvalue())])
            st.session_state["read"] = sorted(files.get(f).name for f in files.results())

    at = AppTest.from_function(page, default_timeout=60).run()
    assert not at.exception
    assert at.session_state["read"] == [f"10032{i}.pdf" for i in range(7)]


def test_a_big_step_model_of_a_large_drop_is_read_when_asked(tmp_path):
    import io
    import zipfile

    import ezdxf
    import pytest
    from streamlit.testing.v1 import AppTest

    pytest.importorskip("OCP")
    from tests.conftest import dxf_bytes
    from tests.step_models import l_bracket, part_step

    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 4
    doc.modelspace().add_lwpolyline([(0, 0), (100, 0), (100, 40), (0, 40)], close=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for n in ("100325", "200400", "300500"):
            zf.writestr(f"RFQ/{n}/{n}.dxf", dxf_bytes(doc))
            zf.writestr(f"RFQ/{n}/{n}_2.dxf", dxf_bytes(doc))
        zf.writestr("RFQ/100325/100325.stp", part_step(l_bracket(), "100325"))
    path = tmp_path / "RFQ.zip"
    path.write_bytes(buf.getvalue())

    def page(path):
        from types import SimpleNamespace
        from unittest import mock

        import streamlit as st

        import view.dxf_files as files
        from view import bom

        files._BIG_STEP_BYTES = 1000     # the test model counts as big
        drop = [SimpleNamespace(file_id="z", name="RFQ.zip", getvalue=path.read_bytes)]
        with mock.patch.object(st, "file_uploader",
                               return_value=drop if "dropped" not in st.session_state else []):
            st.session_state["dropped"] = True
            files.render_drop_area()
        st.session_state["models"] = sorted(bom.models())

    at = AppTest.from_function(page, default_timeout=60, args=(path,)).run()
    assert not at.exception
    assert at.session_state["models"] == []                 # waits
    at.button(key="dxf_read_waiting").click().run()
    assert not at.exception
    assert len(at.session_state["models"]) == 1
    assert not [b for b in at.button if b.key == "dxf_read_waiting"]


def test_many_parts_are_drawn_a_page_at_a_time_and_all_priced():
    at = dxf_page(22)
    assert len([m for m in at.markdown if m.value.startswith("**#")]) == 20
    assert at.selectbox(key="dxf_card_page").options == ["#1–20", "#21–22"]
    at.selectbox(key="dxf_card_page").set_value(1).run()
    assert [m.value.split(" ·")[0] for m in at.markdown if m.value.startswith("**#")] == [
        "**#21**", "**#22**"]
    at.selectbox(key="dxf_mat_f21").set_value("S235").run()
    at.selectbox(key="dxf_th_f21").set_value("2").run()
    at.selectbox(key="dxf_card_page").set_value(0).run()      # card #22 not drawn…
    at.run()
    assert not at.exception
    assert at.session_state["materials"][21] == ("S235", "2")  # …but priced as set
    assert at.session_state["qtys"][21] == 10                  # the largest batch
    at.selectbox(key="dxf_card_page").set_value(1).run()      # and shown as set
    assert at.selectbox(key="dxf_mat_f21").value == "S235"


def test_nesting_angle_tiles_show_the_part_turned_and_greyed_when_off():
    from view.drawing import orientation_svg

    strip = [[(0, 0), (100, 0), (100, 10), (0, 10)]]
    along, across = orientation_svg(strip, 0, True), orientation_svg(strip, 90, False)
    assert "#2563eb" in along and "dashed" in across
    assert along != across
    assert orientation_svg(None, 0, True)   # the run row's sample part


def test_the_part_is_chosen_on_a_sheet_and_stray_lines_are_marked_on_the_card():
    from streamlit.testing.v1 import AppTest

    def page():
        from types import SimpleNamespace

        import ezdxf
        import streamlit as st

        from tests.conftest import dxf_bytes, rect
        from tests.test_dxf import _flat, _sheet
        from view.dxf_files import cards, ingest
        from view.dxf_tab import _render_part_cards

        if not cards():
            doc = ezdxf.new(setup=True)                  # a sheet, two possible parts
            doc.header["$INSUNITS"] = 4
            _sheet(doc.modelspace())
            _flat(doc.modelspace())
            _flat(doc.modelspace(), 240, 100)
            sheet = dxf_bytes(doc)
            doc = ezdxf.new(setup=True)                  # a plate with a stray line
            doc.header["$INSUNITS"] = 4
            rect(doc.modelspace(), 0, 0, 300, 200)
            doc.modelspace().add_lwpolyline([(50, 50), (80, 50), (80, 90)])
            plate = dxf_bytes(doc)
            ingest([SimpleNamespace(file_id="s", name="DRW-1.dxf", getvalue=lambda: sheet),
                    SimpleNamespace(file_id="p", name="plate.dxf", getvalue=lambda: plate)])
        products = _render_part_cards(list(cards().items()), ["S235"],
                                      {("2", "S235 | 1000x2000"): 900.0}, False)
        st.session_state["priced"] = [(p.id, round(max(p.shape.size_mm)), p.source) for p in products]
        st.session_state["states"] = [r["Tila"] for r in st.session_state["dxf_rows"].values()]

    at = AppTest.from_function(page, default_timeout=30).run()
    assert not at.exception
    assert at.session_state["priced"] == []
    assert at.session_state["states"] == ["⚠ valitse osa piirustuksesta",
                                          "⛔ ei hinnoiteltavissa"]
    assert not at.error or all("näkymää" not in e.value for e in at.error)

    at.button(key="dxf_view_pick_s_1").click().run()         # the second view is the part
    assert not at.exception
    assert at.session_state["priced"] == [("s", 100, "s")]

    at.pills(key="dxf_notcut_p").set_value([0]).run()        # the line is a drawing mark
    assert not at.exception
    assert at.session_state["priced"] == [("s", 100, "s"), ("p", 300, "p")]

    at.button(key="dxf_view_pick_s_none").click().run()      # the choice taken back
    assert at.session_state["priced"] == [("p", 300, "p")]


def test_the_outer_edge_of_a_self_crossing_outline_is_used_from_the_card():
    from streamlit.testing.v1 import AppTest

    def page():
        from types import SimpleNamespace

        import ezdxf
        import streamlit as st

        from tests.conftest import dxf_bytes
        from view.dxf_files import cards, ingest
        from view.dxf_tab import _render_part_cards

        if not cards():
            doc = ezdxf.new(setup=True)
            doc.header["$INSUNITS"] = 4
            doc.modelspace().add_lwpolyline(
                [(0, 0), (300, 0), (300, 200), (0, 200), (0, 150), (-10, 160), (10, 170)],
                close=True)
            data = dxf_bytes(doc)
            ingest([SimpleNamespace(file_id="p", name="plate.dxf", getvalue=lambda: data)])
        products = _render_part_cards(list(cards().items()), ["S235"],
                                      {("2", "S235 | 1000x2000"): 900.0}, False)
        st.session_state["priced"] = [(p.id, round(p.width), p.source) for p in products]

    at = AppTest.from_function(page, default_timeout=30).run()
    assert not at.exception and at.session_state["priced"] == []
    assert any("leikkaa itseään" in e.value for e in at.error)

    at.button(key="dxf_view_edge_on_p").click().run()
    assert not at.exception and not at.error
    assert at.session_state["priced"] == [("p", 300, "p")]

    at.button(key="dxf_view_edge_off_p").click().run()       # taken back
    assert at.session_state["priced"] == [] and at.error
