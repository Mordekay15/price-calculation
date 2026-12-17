"""The file tab's three numbered steps: 1 · Osat ja tiedostot (the drop area
and the part cards with their work, ``view.dxf_files``, or the same parts as
one table), 2 · Nestaus (the settings, the nesting and every group's sheets,
``view.dxf_nesting``) and 3 · Hinnoittelu (the totals, the breakdown by
batch size and the downloads). Above each, a status strip says what is still
missing and where, and leads to the next step. A card shows a part's preview, measured size,
material, thickness, quantity and work, and returns the ``Product`` the
pricing uses, or None (with the reasons shown) when the part cannot be
priced. The card and the pricing share the same FlatShape, so what the card
shows is exactly what Sparrow nests.

Only the open screen is drawn, but every screen runs the cards, the
nesting and the prices (headless where not drawn, see ``view.ui``), so the
quote bar above the tabs shows the live total on each."""

from dataclasses import dataclass

from core.assemblies import per_unit
from core.dxf import is_slit
from core.items import LINKED_BY, NO_BLANK, confirm_unit
from core.model import FlatShape, Part, Product
from core.pricing import build_lookup
from core.sheet_cost import is_ready
from view import assemblies, attachments, bom, fixes
from view.common import (
    materials_with_copper,
    render_material_thickness,
    render_page_picker,
    render_settings,
)
from view.drawing import preview_svg
from view.dxf_files import (
    FILL_ASKED,
    apply_material,
    auto_fill_materials,
    bom_quantities,
    card_bends,
    card_docs,
    card_fastener_lines,
    card_forms,
    card_texts,
    empty_cards,
    evict,
    fill_material,
    folder_of,
    material_keys,
    model_bends,
    render_drop_area,
    render_waiting,
    shape_of,
    source_cards,
    sync,
    sync_assemblies,
)
from view.dxf_files import (
    part as card_part,
)
from view.dxf_nesting import (
    ANGLE_MODE,
    NestState,
    render_nesting,
    render_nesting_angles,
)
from view.quote import BATCHES_KEY, current_sizes, per_card
from view.sparrow_progress import render_status
from view.ui import headless, is_headless, keep, st
from view.undo import render_undo, undoable
from view.work import auto_input, render_work_inputs

BOM, NESTING, PRICING = "1 · Osat ja tiedostot", "2 · Nestaus", "3 · Hinnoittelu"
SCREENS = (BOM, NESTING, PRICING)
MENU = "dxf_menu"   # the screens' menu, under the file tab

_ISSUES = "dxf_issues"      # {card id: what it still needs}, as of the last run
_ROWS = "dxf_rows"          # {card id: its row in the parts table}, this run
_VIEW, CARDS, TABLE = "dxf_view", "Kortit", "Taulukko"
_TABLE = "dxf_parts_table"

def keep_inputs() -> None:
    """Keep every input of the page, on every run, until "Tyhjennä kaikki"
    (``clear_all``): a screen or tab not open draws none of its inputs, and
    one opened again draws them anew in the browser, from their defaults
    unless set through the session (see ``view.ui.keep``). Every key is kept
    but the menus' (which screen is open), so a new input needs no listing
    here. Run first on the page, before anything is drawn."""
    keep(lambda key: key not in (MENU, "menu"))


def render(data: dict, screen: str | None):
    """One of ``SCREENS``; None when another tab is open (then only the
    inputs are kept). Returns the quote's totals for the bar
    (``quote.Totals``), or None."""
    if screen is None:
        keep(lambda key: key == MENU)   # back on the same screen
        return None
    lookup = build_lookup(data)
    strip = st.container()
    if screen == BOM:
        render_undo()
        parts = render_drop_area()
    else:
        parts = sync()
        sync_assemblies()
    if not parts:
        if screen == BOM:
            _render_start()
        else:
            st.info(f"Ei vielä osia. Lataa tiedostot kohdassa {BOM}.")
            st.button(f"← {BOM}", key="ui_go_start", on_click=_go, args=(BOM,))
        return None

    materials = materials_with_copper(lookup)
    if screen == BOM:
        auto_fill_materials(materials, lookup)
    # Per-part angles are chosen on the Nestaus step, by its switch.
    per_part = len(parts) > 1 and bool(st.session_state.get(ANGLE_MODE))
    with headless(screen != BOM):
        products = _render_part_cards(parts, materials, lookup, per_part)
    with headless(screen != NESTING):
        margin_pct, nest_mode, sheet = render_settings(
            key_prefix="dxf", separate_label="Laske jokainen osa erikseen")
    totals, nest = None, NestState()
    if any(is_ready(p) for p in products):
        # Priced from what is nested on every step, so the bar is live;
        # Sparrow runs only from the Nestaus buttons.
        totals, nest = render_nesting(products, len(parts), lookup, nest_mode, sheet,
                                      margin_pct, nesting=screen == NESTING,
                                      prices=screen == PRICING)
    elif screen != BOM:
        st.info(f"Valitse materiaali ja paksuus vähintään yhdelle osalle ({BOM}).")
    with strip:
        _render_status(screen, nest, totals is not None)
        if screen != NESTING:
            # Sparrow works in the background: the page is drawn again as
            # its groups finish (Nestaus does it beside its stop button).
            render_status(nest.seen)
    _render_next(screen)
    return totals


def _render_next(screen: str) -> None:
    """The previous and next step's buttons, at the end of the step: where
    the work on it ends."""
    at = SCREENS.index(screen)
    st.divider()
    back, _, nxt = st.columns([1, 2, 1])
    if at > 0:
        back.button(f"← {SCREENS[at - 1]}", key="ui_go_back", on_click=_go,
                    args=(SCREENS[at - 1],), width="stretch")
    if at + 1 < len(SCREENS):
        nxt.button(f"Seuraava: {SCREENS[at + 1]} →", key="ui_go_next", type="primary",
                   on_click=_go, args=(SCREENS[at + 1],), width="stretch")


# Kept by "Tyhjennä kaikki": the sidebar (price lists, copper),
# the open menu, the Eräkoot switch, and the drop area's counter (its old files must not return).
_KEPT = ("upload_", "copper_", "manual_route", "menu", "dxf_inbox", BATCHES_KEY)


def clear_all() -> None:
    """Everything of the quote at once: the files, the cards, the nesting, the
    batch sizes and the calculator (and any "Kumoa" still offered)."""
    from view.sparrow_progress import stop_background

    stop_background()       # a nesting left running would nest the old parts
    ss = st.session_state
    for key in [k for k in ss.keys() if isinstance(k, str)]:
        if not key.startswith(_KEPT):
            del ss[key]
    ss["dxf_inbox"] = ss.get("dxf_inbox", 0) + 1      # a fresh, empty drop area
    ss[MENU] = BOM


def _go(screen: str) -> None:
    """A step button: open ``screen``."""
    st.session_state[MENU] = screen


def _render_start() -> None:
    """The empty step 1: what happens, in three steps."""
    steps = (
        ("1 · Pudota tiedostot", "DXF, DWG, STEP, PDF tai ZIP.",
         "Saman osanumeron tiedostot kootaan yhdeksi osaksi, ja kokoonpanot tunnistetaan "
         "STEP-malleista ja kokoonpanopiirustuksista."),
        ("2 · Tarkista osat", "Materiaali ja määrä.",
         "Materiaali ja paksuus täytetään piirustuksista, kun ne löytyvät. Yläreunan tila "
         "kertoo, mitä vielä puuttuu."),
        ("3 · Nestaus ja hinta", "Laske levykäyttö, lataa PDF.",
         "Nestaus lasketaan painikkeesta, ja summa näkyy sivun ylälaidassa. Tarjous-PDF "
         "ladataan kohdasta 3 · Hinnoittelu."),
    )
    for col, (title, text, more) in zip(st.columns(3), steps):
        with col.container(border=True):
            st.markdown(f"**{title}**", help=more)
            st.caption(text)


_PROBLEM = "⛔"
_OPEN = "⚠"


def _render_status(screen: str, nest: NestState, priced: bool) -> None:
    """The strip above the step: what was read, the three steps with their
    state and what is still missing (with a button to those cards). The next
    step's button is at the end of the step (``_render_next``)."""
    ss = st.session_state
    rows = ss.get(_ROWS, {})
    issues = ss.get(_ISSUES, {})
    n_drawings = sum(r["Tila"] == _DRAWING for r in rows.values())
    n_asm = len(assemblies.current(source_cards()))
    n_pdf = sum(d.kind == "pdf" for d in attachments.docs().values())
    n_step = len(bom.models())
    read = [f"{len(rows) - n_drawings} osaa"] + [
        text for n, text in ((n_asm, f"{n_asm} kokoonpanoa"), (n_pdf, f"{n_pdf} PDF"),
                             (n_step, f"{n_step} STEP-mallia"),
                             (n_drawings, f"{n_drawings} piirustusta")) if n]

    def state(step: str) -> str:
        if step == BOM:
            return f":orange[{len(issues)} kesken]" if issues else ":green[valmis]"
        if step == NESTING:
            if not nest.ready:
                return ":red[ei voi laskea]"
            if nest.running:
                return f":blue[lasketaan {nest.running} ryhmää]"
            if nest.new:
                return f":orange[{nest.new} ryhmää laskematta]"
            if nest.stale:
                return f":orange[{nest.stale} eri asetuksilla]"
            return ":green[valmis]" if nest.groups else ":gray[odottaa osia]"
        # Ready only when every group is nested: until then the total is
        # an estimate (its note says so).
        ready = priced and not nest.new and not nest.running
        return ":green[hinta valmis]" if ready else ":gray[odottaa nestausta]"

    flow = st.container(border=True, key="dxf_flow")
    with flow:
        flow.markdown("  →  ".join(
            (f"**{s}**" if s == screen else s) + " " + state(s) for s in SCREENS),
            help="Luettu: " + " · ".join(read))
        what = {}
        for reason in issues.values():
            what[reason] = what.get(reason, 0) + 1
        if what:
            flow.caption("Kesken: " + " · ".join(f"{r} ({n})" for r, n in what.items()))


def _render_part_cards(parts, materials: list[str], lookup: dict,
                       per_part_angles: bool = False) -> list[Product]:
    """One card per uploaded part; returns the configured Products. The
    loose parts come first, then each assembly with its cards in it. The
    nesting angle is on the cards only when it is chosen per part. A card
    draws its material and work on BOM."""
    ss = st.session_state
    rows: dict[str, dict] = {}
    ss[_ROWS] = rows                            # filled by the cards below
    title, view_col, _gap = st.columns([3, 2, 5], vertical_alignment="center")
    title.markdown("**Osat**")
    view = view_col.segmented_control("Näkymä", (CARDS, TABLE), default=CARDS, key=_VIEW,
                                      label_visibility="collapsed") or CARDS
    table_slot = st.container() if view == TABLE else None
    drawing_of = assemblies.drawings()          # assembly id: its drawing's card
    pdf_of = assemblies.pdf_drawings()          # assembly id: its PDF on no card
    card_of = source_cards()
    index = {fid: idx for idx, (fid, _) in enumerate(parts)}
    in_tree = assemblies.current(card_of)
    per_assembly = per_unit(in_tree)            # card id: kpl in its assemblies

    def sold_loose(fid: str) -> bool:
        """In an assembly and ticked to be sold on its own too (the tick as
        just clicked, before its card writes it to the Part)."""
        p = card_part(fid)
        return (fid in per_assembly and p is not None
                and bool(ss.get(f"dxf_loose_{fid}", p.sold_loose > 0)))

    doc_links = card_docs()
    in_boms = bom_quantities()                  # card id: (kpl, BOMs)
    products: dict[int, Product | None] = {}
    fill = _FillOffer()

    # The table lists every card, the loose ones first, then each
    # assembly's under its name; a card picked in it opens below it,
    # several get the bulk edit.
    rank = {c: n for n, a in reversed(list(enumerate(in_tree)))
            for c in (*a.parts, *filter(None, [drawing_of.get(a.id)]))}
    home = {c: in_tree[n].name + (" · myös erikseen" if sold_loose(c) else "")
            for c, n in rank.items()}
    listed = sorted(range(len(parts)), key=lambda i: (
        -1 if sold_loose(parts[i][0]) else rank.get(parts[i][0], -1), i))
    picked = [listed[r] for r in (ss.get(_TABLE) or {}).get("selection", {}).get("rows", [])
              if r < len(listed)] if view == TABLE else []

    def draw(idxs: list[int], page_key: str) -> None:
        if view == TABLE:
            shown = set(picked[:1]) if len(picked) == 1 else set()
        else:
            shown = {idxs[i] for i in _render_page_picker(len(idxs), page_key)}
        for idx in idxs:
            fid, part = parts[idx]
            offer = idx in shown
            if offer:
                fill.slot = st.empty()  # above the card: where the question goes if it asks
            with headless(idx not in shown):  # hidden: priced, not drawn
                products[idx] = _render_part_config(fid, part, idx, materials, lookup,
                                                    per_part_angles, fill if offer else None,
                                                    doc_links.get(fid, []),
                                                    per_assembly.get(fid, 0), in_boms.get(fid))

    loose = [idx for idx, (fid, _) in enumerate(parts)
             if (fid not in per_assembly or sold_loose(fid)) and fid not in drawing_of.values()]
    if not loose:
        st.caption("Kaikki osat ovat kokoonpanoissa.")
    draw(loose, _PAGE)

    def draw_assembly(aid: str, cids: dict[str, int]) -> None:
        if aid in drawing_of and not is_headless():   # its drawing, not a card
            attachments.render_card_docs(drawing_of[aid], doc_links.get(drawing_of[aid], []))
        elif aid in pdf_of and not is_headless():     # a PDF on no card
            attachments.render_card_docs(f"asm_{aid}", [pdf_of[aid]])
        # A card in two assemblies is drawn in the first one only.
        mine = sorted(index[c] for c in cids if c in index)
        if mine:
            st.caption("Osat: " + " · ".join(
                f"#{i + 1} {parts[i][1].name} × {cids[parts[i][0]]}" for i in mine))
        elsewhere = [i for i in mine if i in products]
        for i in elsewhere:
            where = "osissa (myydään myös erikseen)" if sold_loose(parts[i][0]) \
                else "toisessa kokoonpanossa"
            st.caption(f"#{i + 1} · {parts[i][1].name}: kortti on {where}.")
        draw([i for i in mine if i not in products], f"{_PAGE}_{aid}")

    assemblies.render(card_of, draw_assembly, evict)
    for idx, (fid, shape) in enumerate(parts):
        rows.setdefault(fid, {"#": idx + 1, "Osa": shape.name, "Tila": _DRAWING})
    ss[_ISSUES] = {fid: r["Tila"] for fid, r in rows.items()
                   if r["Tila"].startswith((_PROBLEM, _OPEN))}
    if table_slot is not None and not is_headless():
        with table_slot:
            _render_table([parts[i][0] for i in listed], rows, materials, lookup,
                          [parts[i][0] for i in picked], home)
    return [products[i] for i in sorted(products) if products[i] is not None]


_DRAWING = "piirustus"


def _row(fid: str, idx: int, shape: FlatShape, status: str, **cells) -> None:
    """The card's row in the parts table (and its state for the strip)."""
    st.session_state.setdefault(_ROWS, {})[fid] = {
        "#": idx + 1, "Osa": shape.name, "Tila": status, **cells}


def _render_table(fids: list[str], rows: dict[str, dict], materials: list[str],
                  lookup: dict, picked: list[str], home: dict[str, str]) -> None:
    """The parts as one table: pick one to open its card below, or several
    to give them a material and thickness at once. A part in an assembly
    (``home``: card id → assembly name) is listed under it, not as loose."""
    columns = ("#", "Osa", "Tila", "Materiaali", "Paksuus", "Määrä", "Koko (mm)")
    st.dataframe([{"Kokoonpano": f"🧩 {home[f]}" if f in home else "",
                   **{c: rows[f].get(c) for c in columns}} for f in fids if f in rows],
                 key=_TABLE, on_select="rerun", selection_mode="multi-row",
                 hide_index=True, width="stretch")
    if not picked:
        st.caption("Valitse rivi", help="Yksi rivi avaa osan kortin alle; useille riveille "
                                        "voi antaa saman materiaalin kerralla.")
        return
    with st.container(border=True):
        st.markdown(f"**Aseta valituille ({len(picked)} osaa)**")
        cols = st.columns([2, 2, 1], vertical_alignment="bottom")
        material, thickness = render_material_thickness(
            materials, lookup, mat_key="dxf_bulk_mat", thick_key="dxf_bulk_th",
            cols=cols[:2])
        cols[2].button("Aseta", key="ui_go_bulk", type="primary",
                       disabled=not (material and thickness), on_click=_apply_bulk,
                       args=(picked, material, thickness), width="stretch")


def _apply_bulk(fids: list[str], material: str, thickness: str) -> None:
    for fid in fids:
        apply_material(fid, material, thickness)


_PAGE = "dxf_card_page"
_PAGE_SIZE = 20     # cards drawn at once: hundreds would take minutes and the memory


def _render_page_picker(n: int, key: str = _PAGE) -> range:
    """Which cards are drawn: all of a few, else one page of ``_PAGE_SIZE``.
    Every card is priced either way (see ``view.ui``)."""
    return render_page_picker(
        n, _PAGE_SIZE, key=key, label="Näytettävät osat", prefix="#",
        help=f"Osia näytetään {_PAGE_SIZE} kerrallaan, jotta sivu pysyy nopeana. Kaikki "
             f"{n} osaa hinnoitellaan silti, myös piilossa olevat.")


def _file_lines(item: Part) -> list[str]:
    """The card's files: which one is priced (✓) and why, and what put each
    on the card (its part number, the part number in its text, its folder)."""
    return [f"{'✓ ' if s.source_id == item.chosen else ''}{s.name} ({s.choice.note}; "
            f"kortilla: {LINKED_BY[s.linked_by]})" for s in item.sources]


def _render_item_files(fid: str, item: Part) -> None:
    """A choice to price another of the card's files, when it has several."""
    valid = [sid for sid in item.members if item.scores[sid].valid]
    if len(valid) < 2:
        return
    options = ["", *valid]
    current = item.chosen_by_user if item.chosen_by_user in valid else ""
    choice = st.selectbox(
        "Muoto tiedostosta", options, index=options.index(current), key=f"dxf_src_{fid}",
        label_visibility="collapsed",
        format_func=lambda sid: "Muoto: " + (f"automaattinen ({item.names[item.chosen]})"
                                             if not sid else item.names[sid]))
    if (choice or None) != item.chosen_by_user:
        item.chosen_by_user = choice or None
        st.rerun()


def _render_part_config(
    fid: str,
    shape: FlatShape,
    idx: int,
    materials: list[str],
    lookup: dict,
    per_part_angles: bool = False,
    fill: "_FillOffer | None" = None,
    doc_ids: list[str] = (),
    per_assembly: int = 0,
    in_bom: tuple[int, list[str]] | None = None,
) -> Product | None:
    """Draw one part's card, preview left and inputs right; return its product
    dict, or None if not priceable. Its ``angles`` are None (set later from the
    run row) unless ``per_part_angles`` (then its own, chosen on the run
    row). ``fill`` carries the "same material?"
    question from card to card (see ``_offer_same_material``). ``doc_ids``
    are the supporting files linked to it (see ``view.attachments``). A card in
    an assembly (``per_assembly`` kpl in one) takes its quantity from the batch
    sizes and leaves its welding to the assembly (its fasteners, the Ostetut
    osat in Työvaiheet, stay on the card); a loose card
    listed in a BOM (``in_bom``: kpl, BOM names) takes the BOM's quantity."""
    in_assembly = per_assembly > 0
    with st.container(border=True):
        hdr = st.columns([5, 3, 1], vertical_alignment="center")
        item = card_part(fid)
        folders = sorted({f for f in map(folder_of, item.members if item else [fid]) if f})
        # Where it came from, and the text in the drawing (Mat=…, Thk=…) to
        # cross-check the material: behind the name's tooltip.
        about = (["📁 " + " · ".join(folders)] if folders else []) + (
            ["Tiedostot (hinnoiteltava muoto valitaan automaattisesti: puhdas tasoaihio "
             "ennen piirustusta, ja STEP-mallin kanssa samankokoinen DXF ennen muita):",
             *_file_lines(item)] if item is not None and len(item.members) > 1 else []) + (
            ["Piirustuksen tekstit: " + " · ".join(texts)] if (texts := card_texts(fid)) else [])
        hdr[0].markdown(f"**#{idx + 1}** · {shape.name}", help="  \n".join(about) or None)
        hdr[2].button("Poista", key=f"dxf_del_{fid}", args=(fid,),
                      on_click=undoable(evict, f"#{idx + 1} {shape.name}"))
        src_col, docs_col, model_col = st.columns(3)
        if item is not None and len(item.members) > 1:
            with src_col:
                _render_item_files(fid, item)
        if not is_headless():   # only drawn: nothing here changes the price
            with docs_col:
                attachments.render_card_docs(fid, list(doc_ids))
            if item is not None:
                with model_col:
                    bom.render_card_model(fid, [s for s in item.members if bom.is_source(s)])
            render_waiting(list(doc_ids))

        # A drawing the reader couldn't read on its own, fixed by hand: the
        # part chosen on its sheet, lines inside the part marked as not cut.
        if fixes.apply_not_cut(shape) and not is_headless():
            st.rerun()          # scored and drawn again without the lines
        sheet = fixes.view_source(shape, item, shape_of)
        if sheet is not None:
            fixes.render_view_picker(sheet)
        preview_col, input_col = st.columns([1, 3])
        if item is not None and not any(c.valid for c in item.scores.values()) and any(
                c.note == NO_BLANK for c in item.scores.values()):
            input_col.warning(
                "Piirustus ilman osan aihiota (esim. kokoonpanopiirustus): ei hinnoitella. "
                "Jos siinä on osanumeroita, niistä tehdään kokoonpano (Kokoonpanot); "
                "lataa osien omat DXF- tai STEP-tiedostot, niin niistä tulee kortit.")
            if not is_headless():
                with preview_col:
                    _render_preview(shape)
            _row(fid, idx, shape, _DRAWING)
            return None
        with input_col:
            size = _checked_size(fid, shape, hdr[1], _unit_reason(shape, item, doc_ids),
                                 choose=sheet is not None and sheet.views.picked is None)
            fixes.render_not_cut(shape)
            fixes.render_outer_edge(shape)
        if not is_headless():
            with preview_col:
                _render_preview(shape, model_bends(fid, shape, item))
                if forms := card_forms(item):
                    st.caption(f"{forms} painomuotoa",
                               help="Painomuodot (esim. kidukset) STEP-mallissa: niitä ei "
                                    "lasketa taivutuksiksi.")
        if size is None:
            _row(fid, idx, shape,
                 f"{_OPEN} valitse osa piirustuksesta" if sheet is not None
                 and sheet.views.picked is None
                 else f"{_PROBLEM} ei hinnoiteltavissa" if shape.problems
                 else f"{_OPEN} vahvista mittayksikkö")
            return None
        with input_col:
            material, thickness, qty = _render_part_inputs(fid, materials, lookup, per_assembly,
                                                             in_bom)
            if fill is not None:
                _offer_same_material(fid, idx, material, thickness, fill)
            work = render_work_inputs(fid, material=material, thickness=thickness, qty=qty,
                                      cut_length_m=shape.cut_length_mm / 1000,
                                      bends=card_bends(shape, item), threads=shape.threads,
                                      bought=(item, *card_fastener_lines(fid, item,
                                                                         list(doc_ids))),
                                      in_assembly=in_assembly)
            item.work = work
        # Chosen on the Nestaus step, next to the run button (see
        # ``dxf_nesting._render_angle_controls``); read here for the product.
        with headless():
            angles = render_nesting_angles(fid) if per_part_angles else None
        status = ("✓ valmis" if material and thickness
                  else f"{_OPEN} valitse paksuus" if material
                  else f"{_OPEN} valitse materiaali")
        _row(fid, idx, shape, status, Materiaali=material or "", Paksuus=thickness or "", Määrä=qty,
             **{"Koko (mm)": f"{size[0]:g} × {size[1]:g}"})

    return Product(fid, item.material.value, item.thickness.value, size[0], size[1],
                   item.qty.value, item.work, name=shape.name, shape=shape, angles=angles,
                   sold_loose=item.sold_loose if in_assembly else 0,
                   # What was fixed by hand is part of what is nested.
                   source=item.chosen
                   + (f"#{shape.views.picked}" if shape.views is not None else "")
                   + ("#edge" if shape.drawn_rings is not None else ""))


def _render_preview(shape: FlatShape, bends: list | None = None) -> None:
    """The part as it will be cut, alone (shapes outside it are left out).
    ``bends`` are the STEP model's bend lines placed on it."""
    preview = preview_svg(shape, bends=bends)
    if preview:
        st.markdown(preview, unsafe_allow_html=True)
    if bends:
        st.caption("Taivutuslinjat STEP-mallista: :green[ylös] · :orange[alas]")
    slits = sum(map(is_slit, shape.open_cuts))
    if slits:
        st.caption(f"{slits} rakoa", help="Suorat leikkaukset osan sisällä ovat mukana "
                                         "leikkuupituudessa.")
    if shape.drawn_blank_mm:
        st.caption(f":orange[Aihion leveys avattu profiilista "
                   f"(piirustuksessa {shape.drawn_blank_mm:.1f} mm)]",
                   help="Piirustuksen aihio ei vastaa sen profiilia, joten leveys on "
                        "laskettu profiilin poikkileikkauksesta (K = 0,44).")


def _unit_reason(shape: FlatShape, item: Part | None, doc_ids) -> str | None:
    """Why the guessed unit of a card's DXF is right: its STEP model or PDF
    drawing agrees with the size (see ``core.items.confirm_unit``)."""
    if not shape.unit_guessed or not shape.outline:
        return None
    return confirm_unit(shape.size_mm,
                        item.blank if item is not None else None,
                        [attachments.text(d) for d in doc_ids])


def _checked_size(fid: str, shape: FlatShape, badge,
                  confirmed: str | None = None, choose: bool = False) -> tuple | None:
    """The part's ``(width, height)`` in mm, or None (with the reason shown)
    while it can't be priced. ``badge`` is the card header's status slot;
    ``confirmed`` why a guessed unit is right (see ``core.items.confirm_unit``);
    ``choose``: the part is still to be chosen on the drawing sheet (said
    above, with the sheet)."""
    if choose:
        badge.markdown(":orange[valitse osa]")
        return None
    if shape.problems:
        badge.markdown(":red[ei hinnoiteltavissa]")
        st.error("\n\n".join(shape.problems))
        return None

    width, height = (round(v, 1) for v in shape.size_mm)

    # No unit in the file: the part's other files (the STEP model, the PDF
    # drawing's dimensions) confirm the guess; else show the size the guess
    # gives and price only once the user confirms it. The warning goes above
    # the checkbox and only while it is unticked.
    if shape.unit_guessed and confirmed:
        pass   # said on the size in the header, below
    elif shape.unit_guessed:
        note = st.empty()
        if not st.checkbox(f"Koko {width:g} × {height:g} mm on oikein",
                           key=f"dxf_unit_ok_{fid}"):
            note.warning("Mittayksikkö puuttuu. Tarkista, että koko on oikein.")
            badge.markdown(":orange[vahvista yksikkö]")
            return None

    # The drawing's own unit only when it isn't mm ("… mm · mm" said nothing).
    drawn = "" if shape.unit_label == "mm" else f" · piirretty: {shape.unit_label}"
    badge.markdown(f":gray[{width:g} × {height:g} mm{drawn}]",
                   help=f"Yksikkö {shape.unit_label} vahvistettu: {confirmed}. "
                        "Mittayksikkö puuttuu tiedostosta." if shape.unit_guessed and confirmed
                   else None)
    return width, height


def _render_part_inputs(fid: str, materials: list[str], lookup: dict,
                        per_assembly: int = 0,
                        in_bom: tuple[int, list[str]] | None = None) -> tuple:
    """Material, thickness and quantity; returns ``(material, thickness, qty)``.
    A part is nested for the quantity its BOM asks for, else for the largest
    batch size (in an assembly, ``per_assembly`` kpl in each), unless another
    quantity is typed.

    Material and thickness are the card's ``Part`` values: the selectboxes
    start from them, and what they hold is written back (``Value.set``).
    """
    p = card_part(fid)
    mat_key, thick_key, _ = material_keys(p)
    # Filled in automatically: said in the material box's tooltip, while the
    # boxes (as they now stand) still hold what was filled in.
    ss = st.session_state
    auto = (p.material.auto, p.thickness.auto)
    note = (p.material.source if p.material.source and auto[0]
            and (ss.get(mat_key, p.material.value), ss.get(thick_key, p.thickness.value)) == auto
            else None)
    material, thickness = render_material_thickness(
        materials, lookup,
        mat_key=mat_key, thick_key=thick_key,
        mat_default=p.material.value, thick_default=p.thickness.value,
        help=f"Täytetty automaattisesti: {note}" if note else None,
    )
    p.material.set(material)
    p.thickness.set(thickness)
    if not note and not material and (check := p.material.conflict):
        st.warning(f"Piirustuksissa on eri materiaaleja ({check}). Valitse materiaali.")
    batch = max(current_sizes())
    # Nested for the assembly and, sold on its own too, for its own line.
    loose = _render_sold_loose(fid, p) if per_assembly else 0
    per = per_assembly + loose
    each = (f"{per_assembly} kpl / kokoonpano" + (f" + {loose} erikseen" if loose else "")
            if per_assembly else "")
    if in_bom and not per_assembly:
        auto, why = in_bom[0], f"BOM: {in_bom[0]} kpl ({', '.join(in_bom[1])})"
    elif per_card():
        auto = max(per, 1)
        why = each or "1 kpl"
    else:
        auto = max(per, 1) * batch
        why = ((f"({each}) × " if loose else f"{each} × " if each else "")
               + f"suurin eräkoko {batch} (Eräkoot, sivun ylälaidassa)")
    if per_card():
        # The card's Määrä is what is priced (the Eräkoot switch off).
        col = st.columns(2)[0]
        qty = max(int(auto_input(col, "Määrä (kpl)", f"dxf_q_{fid}", auto, step=1.0,
                                 fmt="%.0f", help="Osa hinnoitellaan ja levyt nestataan "
                                                  "tälle määrälle. Oletus: " + why + ".")), 1)
    else:
        # Eräkoot at the top: no Määrä on the card, the parts are nested at
        # the largest batch size (or the BOM's quantity).
        qty = max(int(auto), 1)
    p.qty.auto, p.qty.source = int(auto), why
    p.qty.set(qty)
    return material, thickness, qty


def _render_sold_loose(fid: str, p: Part) -> int:
    """A card in an assembly can be sold on its own as well (spare parts):
    ticked, it is also a line of its own on the quote and drawn with the
    loose parts. Returns its kpl per order besides the assembly's."""
    ticked = st.checkbox("Myydään myös erikseen", value=p.sold_loose > 0, key=f"dxf_loose_{fid}",
                         help="Osa on kokoonpanossa, mutta sitä myydään myös omana "
                              "tarjousrivinään (esim. varaosina). Se näkyy silloin myös "
                              "irto-osissa.")
    n = 0
    if ticked:
        n = 1
        if per_card():
            n = max(int(st.number_input("Erikseen (kpl)", min_value=1, step=1,
                                        value=max(p.sold_loose, 1), key=f"dxf_loose_q_{fid}")), 1)
    p.sold_loose = n
    return n


@dataclass
class _FillOffer:
    """The "same material?" question for one run of the cards: the last card
    so far with a material and thickness, whether the question is out, and
    the place above the card being drawn."""

    source: tuple[int, str, str] | None = None   # (card index, material, thickness)
    shown: bool = False
    slot: object = None                          # st.empty() above the current card


def _offer_same_material(fid: str, idx: int, material: str | None,
                         thickness: str | None, fill: _FillOffer) -> None:
    """Ask once, between a filled card and the first empty card below it,
    whether the empty cards get that card's material and thickness. Answered,
    it isn't asked again until new files are dropped — then between the last
    old card and the first new one."""
    if material and thickness:
        fill.source = (idx, material, thickness)
        return
    if fill.shown or fill.source is None or st.session_state.get(FILL_ASKED):
        return
    fill.shown = True
    src_idx, src_mat, src_th = fill.source
    n_empty = len(empty_cards())
    with fill.slot.container(border=True):
        whom = (f"tyhjille osille ({n_empty} kpl)" if n_empty > 1
                else f"osalle #{idx + 1}")
        st.markdown(f"Käytetäänkö {whom} samaa materiaalia ja paksuutta kuin "
                    f"osalla #{src_idx + 1}: **{src_mat} · {src_th} mm**?")
        yes, no, _ = st.columns([1, 1, 4])
        yes.button("Kyllä", key=f"dxf_fill_yes_{fid}", type="primary",
                   on_click=fill_material, args=(src_mat, src_th))
        no.button("Ei", key=f"dxf_fill_no_{fid}", on_click=fill_material, args=(None, None))
