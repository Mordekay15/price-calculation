"""Assemblies on the DXF tab (``core.assemblies``): parts sold together as
one quote line.

An assembly holds more than one item: two different ones, or one more
than once (``core.assemblies.has_several``). One item × 1 is a part.

- **From a STEP assembly.** A dropped STEP file of more than one item
  becomes an assembly: its sheet parts are the cards they are on, with the model's
  quantities, and its other bodies (pins, screws, machined parts) are bought
  parts to give a price.
- **From an assembly drawing.** A card that is only a drawing (no blank to
  cut, see ``core.items``) whose drawing calls out other part numbers,
  more than one item in all, becomes an assembly of the cards with those
  numbers, × their BOM kpl, else 1 each (the
  drawing is shown in it, not among the cards); the ones
  neither dropped yet nor added as bought parts are listed as awaited.
- **From an assembly PDF.** A PDF whose parts list, title or part numbers
  say it is an assembly drawing (``core.pdf_assembly``) does the same: on a
  drawing card it is one of that card's files, on no card it makes the
  assembly itself, its parts and kpl from its parts list. A PDF of a
  number that is a part's card stays that card's drawing.
- **Not from a part's fasteners.** The fasteners a part's drawing calls out
  (e.g. "M5-PURISTEMUTTERIT X4KPL") are the part's own Ostetut osat, on its
  card (``view.work``), and come with it into any assembly. Only an assembly
  drawing's own notes are its assembly's bought parts.

Its cards are drawn inside it, apart from the loose parts.

One assembly per part number: a STEP model and an assembly drawing of the
same number are one assembly, its kpl the model's first, then the drawing's
BOM lines, then 1 for a part only called out. A number called out that is
another assembly's makes that one a subassembly (``children``), and a part
sits in one place: a card in a subassembly is not also in its parent.

``ASSEMBLIES`` holds ``{assembly id (part number): Assembly}``
(``core.model.Assembly``): where each comes from, its bought parts and work,
and its ``parts`` (set by ``current``). A STEP member is stored by a
source id of its card (see ``core.items``), so it stays on the right card
when the card's files are regrouped."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from core.assemblies import has_several
from core.items import NO_BLANK
from core.linking import base_key
from core.model import Assembly
from view import attachments, bom, bought
from view.ui import st
from view.undo import undoable

ASSEMBLIES = "dxf_assemblies"
_SEEN = "dxf_assemblies_seen"      # STEP file ids already made into assemblies


def _store() -> dict[str, Assembly]:
    return st.session_state.setdefault(ASSEMBLIES, {})


def _drop_if_undescribed(aid: str) -> None:
    """A source of an assembly is gone (its STEP file, or its drawing no
    longer an assembly drawing): the assembly goes too when nothing else
    describes it."""
    if not _store()[aid].described:
        _store().pop(aid)
        bought.reset(_widget(aid))


def sync_from_models() -> None:
    """Make an assembly of every STEP assembly dropped since the last time,
    and drop the ones whose STEP file was removed. One assembly per part
    number: a STEP model with the number of an assembly drawing's assembly
    joins it (its parts and quantities come first)."""
    store, seen = _store(), st.session_state.setdefault(_SEEN, set())
    models = bom.models()
    for aid, a in list(store.items()):
        if a.step_file and a.step_file not in models:
            a.bought = [b for b in a.bought if b.name not in a.step_bought]
            bought.reset(_widget(aid))
            a.step_file, a.members, a.step_bought = None, {}, []
            _drop_if_undescribed(aid)
    seen &= set(models)
    for file_id, m in models.items():
        if file_id in seen:
            continue
        seen.add(file_id)
        if not bom.is_assembly(file_id):
            continue
        members, bodies = {}, []
        for p in m["model"].parts:
            flat = m["flats"].get(p.key)
            if flat is not None and flat.is_sheet:
                members[bom.card_id(file_id, p.key)] = p.qty
            else:
                bodies.append(bought.body_part(p.name, p.qty, m["name"]))
        name = m["name"].rsplit(".", 1)[0]
        aid = part_number(name)
        a = store.setdefault(aid, Assembly(aid, name))
        a.step_file, a.members, a.step_bought = file_id, members, [b.name for b in bodies]
        _add_bought(a, bodies)


def part_number(name: str) -> str:
    """An assembly's id: its part number (a file's name without revision)."""
    return base_key(name.rsplit(".", 1)[0] if "." in name else name)


def sync_from_drawings(items: dict, facts: Callable[[str], list],
                       pdfs: dict[str, tuple[str, list]] | None = None) -> None:
    """Make an assembly of every assembly drawing among the cards: ``items``
    are the cards (``core.model.Part`` by card id), ``facts(card id)`` what
    the readers read from its drawings and their PDFs (``core.model.Fact``:
    the part numbers it calls out, its BOM lines). Each part number it calls
    out is a card in it, or a subassembly when that number is another
    assembly's; × the kpl its BOM lines give, else 1.

    ``pdfs`` are the PDFs on no card, ``{doc id: (file name, facts)}``: one
    the PDF reader found to be an assembly drawing (its ``is_assembly`` fact,
    see ``core.pdf_assembly``) makes an assembly too. A card's drawing and its
    PDF are one source; a PDF whose number is a card's makes none.

    One assembly per part number, however many files describe it: a drawing
    of a STEP assembly's number joins it."""
    store = _store()
    keys = {cid: {base_key(n) for n in item.names.values()} for cid, item in items.items()}
    drawings = {}
    for cid, item in items.items():
        scores = item.scores.values()
        if any(c.valid for c in scores) or not any(c.note == NO_BLANK for c in scores):
            continue
        pn = part_number(item.names[cid])
        said = facts(cid)
        if found := _called(said, keys[cid], store.get(pn)):
            drawings[cid] = (pn, *found, _notes(said))
    on_cards = {k for ks in keys.values() for k in ks}
    from_pdfs = {}
    for doc, (name, said) in (pdfs or {}).items():
        pn = part_number(name)
        yes = any(f.value["yes"] for f in said if f.kind == "is_assembly")
        if yes and pn not in on_cards and (found := _called(said, {pn}, store.get(pn))):
            from_pdfs[doc] = (pn, *found, _notes(said))
    for aid, a in list(store.items()):
        gone = a.drawing and a.drawing not in drawings
        gone_pdf = a.drawing_pdf and a.drawing_pdf not in from_pdfs
        if gone:
            a.drawing = None
        if gone_pdf:
            a.drawing_pdf = None
        if (gone or gone_pdf) and not (a.drawing or a.drawing_pdf):
            a.drawn, a.children, a.awaited, a.notes, a.fasteners_read = {}, {}, [], [], False
            _drop_if_undescribed(aid)
    # The part numbers that are assemblies.
    numbers = {v[0] for v in [*drawings.values(), *from_pdfs.values()]} | set(store)
    for cid, (pn, expects, kpl, notes) in drawings.items():
        a = store.setdefault(pn, Assembly(pn, pn.upper()))
        a.drawing, a.notes = cid, notes
        _fill(a, expects, kpl, keys, numbers)
    for doc, (pn, expects, kpl, notes) in from_pdfs.items():
        a = store.setdefault(pn, Assembly(pn, pn.upper()))
        a.drawing_pdf, a.notes = doc, notes
        _fill(a, expects, kpl, keys, numbers)


def _called(said: list, own: set[str], same: Assembly | None
            ) -> tuple[list[str], dict[str, int]] | None:
    """The part numbers a drawing calls out (``own`` left out) and the kpl
    its BOM gives each, or None when they are no assembly: one item × 1,
    unless the drawing is of a STEP assembly (``same``, the one of its
    number)."""
    expects = list(dict.fromkeys(f.value for f in said if f.kind == "called_out"
                                 and f.value not in own))
    kpl: dict[str, int] = {}
    for f in said:
        if f.kind == "bom_qty":
            kpl.setdefault(f.value["part_key"], f.value["kpl"])
    several = has_several(kpl.get(k, 1) for k in expects)
    return (expects, kpl) if expects and (several or (same and same.step_file)) else None


def _notes(said: list) -> list[str]:
    """The notes a reviewer wrote on its drawing ("Toimitetaan vain …")."""
    return list(dict.fromkeys(f.value for f in said if f.kind == "note"))


def _fill(a: Assembly, expects: list[str], kpl: dict[str, int],
          keys: dict[str, set[str]], numbers: set[str]) -> None:
    """An assembly drawing's parts: every card of a number it calls out (not
    only one of them), the subassemblies, and the numbers not dropped yet
    (``awaited``)."""
    found = {other: k for k in expects if k not in numbers
             for other, ks in keys.items() if k in ks}
    a.children = {k: kpl.get(k, 1) for k in expects if k in numbers and k != a.id}
    a.drawn = {c: kpl.get(k, 1) for c, k in found.items()}
    named = {base_key(b.name) for b in a.bought}
    a.awaited = [k.upper() for k in expects
                 if k not in found.values() and k not in a.children and k not in named]


def _widget(aid: str) -> str:
    return f"asm_bought_{aid}"


def _add_bought(a: Assembly, parts: list) -> None:
    """Bought parts read from a file, added to an assembly's Ostetut osat
    (the ones typed in kept); its table starts again from them."""
    if parts:
        a.bought = [*a.bought, *parts]
        bought.reset(_widget(a.id))


def sync_drawing_fasteners(lines: dict[str, list[tuple[str, int]]],
                           material: Callable[[str], str | None] = lambda cid: None) -> None:
    """An assembly drawing's fastener notes (``lines`` by drawing card) are
    its assembly's bought parts, added once. A part's own fasteners are not
    here: they stay on its card (``view.work``), wherever the part goes."""
    for a in _store().values():
        cid = a.drawing or a.drawing_pdf
        if cid and lines.get(cid) and not a.fasteners_read:
            a.fasteners_read = True
            _add_bought(a, bought.fastener_parts(lines[cid], material(cid), "piirustus"))


def drawings() -> dict[str, str]:
    """``{assembly id: card id}`` of the assemblies made from a drawing: that
    card is the assembly's drawing, not one of its parts."""
    return {aid: a.drawing for aid, a in _store().items() if a.drawing}


def pdf_drawings() -> dict[str, str]:
    """``{assembly id: PDF id}`` of the assemblies whose drawing is a PDF on
    no card."""
    return {aid: a.drawing_pdf for aid, a in _store().items()
            if a.drawing_pdf and not a.drawing}


def _cards_of(a: Assembly, card_of: dict[str, str]) -> dict[str, int]:
    """An assembly's own cards with their kpl (members whose card is gone
    left out): the STEP model's first, then the ones its
    drawing calls out that the model doesn't have."""
    out: dict[str, int] = {}
    for sid, n in a.members.items():
        cid = card_of.get(sid)
        if cid is not None and n > 0:
            out[cid] = max(out.get(cid, 0), int(n))
    for cid, n in a.drawn.items():
        if cid in card_of.values() and n > 0:
            out.setdefault(cid, int(n))
    return out


def _tree_cards(card_of: dict[str, str]) -> dict[str, dict[str, int]]:
    """Every assembly's cards, a card in one of its subassemblies (at any
    depth) left out of it: a part sits in one place."""
    store = _store()
    own = {aid: _cards_of(a, card_of) for aid, a in store.items()}

    def below(aid: str, seen: set[str]) -> set[str]:
        out: set[str] = set()
        for c in store[aid].children:
            if c in store and c not in seen:
                out |= set(own[c]) | below(c, seen | {c})
        return out
    return {aid: {c: n for c, n in cards.items() if c not in below(aid, {aid})}
            for aid, cards in own.items()}


def current(card_of: dict[str, str]) -> list[Assembly]:
    """The assemblies, each with its ``parts`` (cards × kpl) as the cards now
    stand."""
    cards = _tree_cards(card_of)
    for aid, a in _store().items():
        a.parts = cards[aid]
    return list(_store().values())


# ── The panel ─────────────────────────────────────────────────────────────────

_WORK_LABELS = {
    "fit_min": ("Kokoonpanotyö (min/kok.)", 1.0, "Osien kokoaminen yhdeksi kokoonpanoksi."),
    "setup_min": ("Asetus (min/erä)", 5.0, "Kokoamisen asetus kerran erää kohden, jaetaan erän "
                  "kokoonpanoille. Osien omat asetukset (laser, särmäys) ovat korteilla."),
    "eur_per_h": ("Työ (€/h)", 5.0, "Kokoonpanotyön ja asetuksen tuntihinta."),
    "other_eur": ("Muut (€/kok.)", 0.5, "Esim. pakkaus tai koko kokoonpanon maalaus."),
    "weld_m": ("Hitsaus (m/kok.)", 0.1, "Osien hitsaus yhteen."),
    "weld_m_per_h": ("Hitsausnopeus (m/h)", 0.1, "Montako metriä hitsataan tunnissa."),
    "weld_eur_per_h": ("Hitsaus (€/h)", 5.0, "Hitsauksen tuntihinta."),
}


def render(card_of: dict[str, str], draw_cards: Callable[[str, dict[str, int]], None],
           remove_card: Callable[[str], None]) -> None:
    """The assemblies, apart from the loose parts: each one's cards (drawn by
    ``draw_cards(assembly id, {card id: kpl / kokoonpano})``), bought parts and
    assembly work. Removing an assembly removes its cards and drawing
    (``remove_card``) and its STEP file."""
    store = _store()
    if not store:
        return
    st.divider()
    st.markdown(f"**Kokoonpanot ({len(store)})**",
                help="Kokoonpano on yksi tarjousrivi: sen osat (kortit), ostetut osat ja "
                     "kokoamistyö. Eräkoko tarkoittaa kokoonpanojen määrää, ja jokainen osa "
                     "hinnoitellaan määrällä eräkoko × kpl / kokoonpano. STEP-kokoonpano "
                     "tehdään tänne automaattisesti.")
    cards = _tree_cards(card_of)
    parents = {c: (b.name, n) for b in store.values()
               for c, n in b.children.items() if c in store}
    for aid in list(store):
        _render_one(aid, store[aid], cards[aid], draw_cards, remove_card, card_of,
                    parents.get(aid))


def _origin(a: Assembly) -> str | None:
    if a.step_file:
        return "Tehty STEP-mallista: osat ja määrät mallin rakenteesta."
    if a.drawing:
        return ("Tehty kokoonpanopiirustuksesta: osat ovat piirustuksessa mainitut "
                "osanumerot, 1 kpl / kokoonpano kukin. Tarkista määrät piirustuksesta.")
    if a.drawing_pdf:
        return ("Tehty kokoonpanopiirustuksen PDF:stä: osat ja määrät sen osaluettelosta "
                "tai mainituista osanumeroista. Tarkista määrät piirustuksesta.")
    return None


def _render_one(aid: str, a: Assembly, cards: dict[str, int],
                draw_cards: Callable[[str, dict[str, int]], None],
                remove_card: Callable[[str], None], card_of: dict[str, str],
                parent: tuple[str, int] | None) -> None:
    with st.container(border=True):
        c1, c2 = st.columns([6, 1], vertical_alignment="bottom")
        a.name = c1.text_input("Kokoonpano", value=a.name, key=f"asm_name_{aid}",
                               help=_origin(a))
        c2.button("Poista", key=f"asm_del_{aid}",
                  on_click=undoable(_remove, f"kokoonpano {a.name}"),
                  args=(aid, card_of, remove_card),
                  help="Poistaa kokoonpanon ja sen osat (kortit, piirustuksen ja STEP-mallin).")
        for note in a.notes:
            st.info(note, icon="📝")
        if a.awaited:
            st.warning("Puuttuvat osat: " + ", ".join(a.awaited)
                       + ". Lataa niiden tiedostot tai lisää ne ostettuina osina.")
        if parent is not None:
            st.caption(f"Alikokoonpano: {parent[1]} kpl kokoonpanossa {parent[0]}, "
                       "hinnoitellaan siinä.")
        store = _store()
        if kids := {c: n for c, n in a.children.items() if c in store}:
            st.caption("Alikokoonpanot: " + " · ".join(
                f"🧩 {store[c].name} × {n}" for c, n in kids.items()))
        draw_cards(aid, cards)
        _render_work(aid, a)


def _remove(aid: str, card_of: dict[str, str], remove_card: Callable[[str], None]) -> None:
    """The assembly's "Poista": it goes with its parts' cards (a card in
    another assembly too stays), its drawing (card or PDF) and its STEP file."""
    store = _store()
    a = store.pop(aid, None)
    bought.reset(_widget(aid))
    if a is None:
        return
    others = {c for b in store.values() for c in _cards_of(b, card_of)}
    for cid in [*_cards_of(a, card_of), *filter(None, [a.drawing])]:
        if cid not in others:
            remove_card(cid)
    if a.drawing_pdf:
        attachments.remove_doc(a.drawing_pdf)
    if a.step_file:
        bom.remove_model(a.step_file)


def _render_work(aid: str, a: Assembly) -> None:
    """The bought parts and the assembly work, written back to the Assembly."""
    st.markdown("Ostetut osat", help=bought.HELP + " Kpl on kokoonpanoa kohden.")
    a.bought = bought.editor(a.bought, _widget(aid), "Kpl / kokoonpano")

    # Four to a row: the fitting work, then the welding.
    cols = [c for _ in range(0, len(_WORK_LABELS), 4) for c in st.columns(4)]
    work = {}
    for col, (f, (label, step, help_)) in zip(cols, _WORK_LABELS.items()):
        work[f] = col.number_input(label, min_value=0.0, step=step, help=help_,
                                   value=float(getattr(a.work, f)), key=f"asm_{f}_{aid}")
    a.work = replace(a.work, **work)
