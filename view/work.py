"""Work pricing in the UI: the "Työvaiheet" inputs on every part card (both
tabs), with every rate the part's work is priced at, and each product's work
cost with the per-sheet cutting minimum (a nesting setting, see
``view.common``) applied by group (see ``core.work``)."""

from core.model import BoughtPart, Part, Product
from core.pricing import parse_thickness_mm
from core.work import (
    FASTENER_INSERT_EUR,
    LASER,
    PUNCH,
    LaserSpeed,
    WorkCost,
    WorkInputs,
    WorkRates,
    apply_sheet_minimum,
    cheaper_method,
    default_setup,
    fastener_price,
    laser_family,
    laser_speed,
    work_cost,
)
from view import bought
from view.ui import st

WORK_LABEL = "Työvaiheet"

def min_cut_key(key_prefix: str) -> str:
    """The nesting settings' "Leikkaus vähintään (€/levy)" of a tab."""
    return f"{key_prefix}_min_cut"


def current_rates(key_prefix: str | None = None) -> WorkRates:
    """The rates over more than one card: the cutting minimum per sheet of
    the tab ``key_prefix`` ("dxf" or "calc", its nesting settings; the
    default without one) and the default setup by work steps."""
    d = WorkRates()
    if key_prefix is None:
        return d
    value = st.session_state.get(min_cut_key(key_prefix))
    return WorkRates(min_cut_eur_per_sheet=d.min_cut_eur_per_sheet if value is None
                     else float(value))


# ── Part card: Työvaiheet ─────────────────────────────────────────────────────

_METHODS = {LASER: "Laser", PUNCH: "Levari"}
_AUTO_HELP = ("Kentän arvo on laskettu automaattisesti. Kirjoita oma arvo "
              "korvataksesi sen; tyhjennä kenttä palataksesi automaattiseen.")


_SETUP_HELP = ("Kerran erää kohden, kappalemäärästä riippumatta. Oletus työvaiheiden "
               "mukaan: 1 vaihe {:.0f} €, 2 vaihetta {:.0f} €, 3+ vaihetta {:.0f} €. "
               "Työvaiheita ovat leikkaus, taivutus, kierteet, hitsaus ja alihankinta.")

AUTO_SHOWN = "auto_inputs_shown"   # widget key -> the automatic value it last held


def auto_input(col, label: str, key: str, auto: float | None, *, step: float,
          fmt: str = "%.2f", help: str | None = None) -> float | None:
    """A number input that holds ``auto`` until a number is typed over it;
    clearing it brings ``auto`` back. While it still holds the last ``auto``
    it was given (see ``AUTO_SHOWN``), it follows ``auto`` when that changes;
    a typed number stays."""
    ss = st.session_state
    shown = ss.setdefault(AUTO_SHOWN, {})
    auto = None if auto is None else float(auto)
    if ss.get(key) is None or ss.get(key) == shown.get(key):
        ss[key] = auto
    shown[key] = auto
    help = " ".join(filter(None, (help, _AUTO_HELP)))
    value = col.number_input(label, min_value=0.0, value=None, step=step, format=fmt,
                             placeholder="ei tiedossa", key=key, help=help)
    return auto if value is None else value


def render_work_inputs(key: str, *, material: str | None, thickness: str | None,
                       qty: int, cut_length_m: float, bends: int = 0,
                       threads: int = 0, fasteners: int = 0,
                       bought: tuple[Part, list[tuple[str, int]], str] | None = None,
                       in_assembly: bool = False) -> WorkInputs:
    """The card's "Työvaiheet": cutting, bends, threads, fasteners,
    welding, subcontracting and setup. ``cut_length_m``, ``bends``,
    ``threads`` and ``fasteners`` are what the drawing gives (the defaults,
    overwritable); the laser speed comes from the table. ``key`` makes the
    widget keys unique per card. ``bought`` (the DXF tab: the card's Part, the
    fastener lines its drawing calls out and the file they are in) makes the fasteners the
    part's own Ostetut osat, row by row, instead of a count; they stay on the
    card in an assembly too. A card ``in_assembly`` has no welding: the
    assembly welds its parts together."""
    thickness_mm = parse_thickness_mm(thickness)
    table = laser_speed(material, thickness_mm) if material else None
    rates = current_rates()

    with st.expander(WORK_LABEL):
        c = st.columns(4)
        method = c[0].selectbox("Leikkaus", list(_METHODS), format_func=_METHODS.get,
                                key=f"work_method_{key}")
        hits = 0
        laser = None
        if method == LASER:
            cut_length_m = auto_input(c[1], "Leikkuupituus (m/kpl)", f"work_len_{key}",
                                 cut_length_m, step=0.1, fmt="%.3f",
                                 help="Ulkoreuna ja kaikki reiät.")
            s_per_m = auto_input(c[2], "Leikkausaika (s/m)", f"work_spm_{key}",
                            table.s_per_m if table else None, step=1.0, fmt="%.1f",
                            help=_speed_help(material))
            eur_per_s = auto_input(c[3], "Laser (€/s)", f"work_eps_{key}",
                              table.eur_per_s if table else None, step=0.005, fmt="%.3f")
            if s_per_m is not None and eur_per_s is not None:
                laser = LaserSpeed(s_per_m, eur_per_s)
            elif material and thickness_mm is not None:
                st.warning(f"Leikkausaika puuttuu ({laser_family(material)[0]} "
                           f"{thickness} mm). Anna aika (s/m).")
            # Typed, the punch hits let the card compare the two methods.
            c = st.columns(4)
            hits = int(c[0].number_input(
                "Levarin iskut (vertailuun)", min_value=0, value=0, step=1,
                key=f"work_hits_{key}",
                help="Jos annat iskujen määrän, kortti kertoo, olisiko levari halvempi."))
            eur_per_hit = _hit_price(c[1], key)
        else:
            hits = int(c[1].number_input("Iskuja (kpl/osa)", min_value=0, value=0, step=1,
                                         key=f"work_hits_{key}"))
            eur_per_hit = _hit_price(c[2], key)
            # The laser's price for the comparison, from the table.
            if table is not None:
                laser = LaserSpeed(table.s_per_m, table.eur_per_s)

        c = st.columns(4)
        n_bends = int(auto_input(c[0], "Taivutuksia (kpl/osa)", f"work_bends_{key}", bends,
                            step=1.0, fmt="%.0f"))
        eur_per_bend = c[1].number_input("€ / taivutus", min_value=0.0, value=0.20,
                                         step=0.05, key=f"work_bend_eur_{key}")
        n_threads = int(auto_input(c[2], "Kierteitä (kpl/osa)", f"work_threads_{key}", threads,
                              step=1.0, fmt="%.0f"))
        eur_per_thread = c[3].number_input("€ / kierre", min_value=0.0, value=0.20,
                                           step=0.05, key=f"work_thread_eur_{key}")

        bought_parts = None
        if bought is None:      # the calculator tab: a count and two prices
            c = st.columns(4)
            n_fasteners = int(auto_input(
                c[0], "Kiinnikkeet (kpl/osa)", f"work_fasteners_{key}", fasteners,
                step=1.0, fmt="%.0f",
                help="Puristemutterit, -ruuvit, pultit, niitit… Luetaan piirustuksen "
                     "teksteistä, esim. \"M5-PURISTEMUTTERIT X4KPL\"."))
            eur_per_fastener = auto_input(c[1], "Kiinnikkeen hinta (€/kpl)",
                                     f"work_fastener_eur_{key}", fastener_price(material),
                                     step=0.05, help="Yhden kiinnikkeen hinta ilman asennusta.")
            eur_per_insert = c[2].number_input("Asennus (€/kiinnike)", min_value=0.0,
                                               value=FASTENER_INSERT_EUR, step=0.05,
                                               key=f"work_insert_eur_{key}",
                                               help="Yhden kiinnikkeen asennus (puristus).")
        else:                   # the DXF tab: the part's own Ostetut osat
            bought_parts = render_part_bought(*bought, material=material)
            n_fasteners = sum(b.qty for b in bought_parts)
            eur_per_fastener, eur_per_insert = 0.0, 0.0
        # A card in an assembly is welded there (the assembly's Hitsaus).
        weld_m, weld_m_per_h, weld_eur_per_h = 0.0, _WELD_M_PER_H, _WELD_EUR_PER_H
        if not in_assembly:
            c = st.columns(4)
            weld_m = c[0].number_input("Hitsaus (m/kpl)", min_value=0.0, value=0.0,
                                       step=0.1, key=f"work_weld_{key}")
            weld_m_per_h = c[1].number_input("Hitsausnopeus (m/h)", min_value=0.1,
                                             value=_WELD_M_PER_H, step=0.1,
                                             key=f"work_weld_mph_{key}")
            weld_eur_per_h = c[2].number_input("Hitsaus (€/h)", min_value=0.0,
                                               value=_WELD_EUR_PER_H, step=5.0,
                                               key=f"work_weld_eph_{key}")

        c = st.columns(4)
        subcontract = c[0].number_input("Alihankinta (€/kpl)", min_value=0.0, value=0.0,
                                        step=0.5, key=f"work_sub_{key}",
                                        help="Esim. anodisointi tai sinkitys.")
        inputs = WorkInputs(method=method, cut_length_m=cut_length_m, laser=laser, hits=hits,
                            eur_per_hit=eur_per_hit, bends=n_bends, eur_per_bend=eur_per_bend, threads=n_threads,
                            eur_per_thread=eur_per_thread, fasteners=n_fasteners,
                            eur_per_fastener=eur_per_fastener,
                            eur_per_insert=eur_per_insert, bought=bought_parts,
                            weld_m=weld_m, weld_m_per_h=weld_m_per_h,
                            weld_eur_per_h=weld_eur_per_h, subcontract_eur=subcontract)
        setup = auto_input(c[1], "Asetus (€/erä)", f"work_setup_{key}",
                      default_setup(inputs, rates), step=5.0, fmt="%.0f",
                      help=_SETUP_HELP.format(*WorkRates().setup_eur))
        inputs = WorkInputs(**{**inputs.__dict__, "setup_eur": setup})

    cheaper = cheaper_method(inputs, rates)
    if inputs.method == PUNCH:  # the laser was only there for the comparison
        inputs = WorkInputs(**{**inputs.__dict__, "laser": None})
    cost = work_cost(inputs, qty, rates)
    st.caption(_card_summary(inputs, cost))
    if cheaper is not None:
        method, saving = cheaper
        st.caption(f":green[{_METHODS[method]} olisi halvempi: "
                   f"{saving:.2f} €/kpl vähemmän leikkausta.]")
    return inputs


_DEFAULTS = WorkInputs()
_WELD_M_PER_H, _WELD_EUR_PER_H = _DEFAULTS.weld_m_per_h, _DEFAULTS.weld_eur_per_h


def _hit_price(col, key: str) -> float:
    """The card's "€ / isku": one levari hit."""
    return col.number_input("€ / isku", min_value=0.0, value=_DEFAULTS.eur_per_hit,
                            step=0.001, format="%.3f", key=f"work_hit_eur_{key}")


def render_part_bought(part, lines: list[tuple[str, int]], source: str, *,
                       material: str | None) -> tuple[BoughtPart, ...]:
    """The part's Ostetut osat (``Part.bought``): the fasteners its drawing
    calls out (``lines`` in ``source``), each with its price and putting in,
    editable; rows can be added by hand. Read again (and the edits dropped)
    only when the drawing's lines change."""
    widget = f"work_bought_{part.id}"
    read = [list(x) for x in lines]
    if part.bought_lines != read:
        part.bought_lines = read
        part.bought = bought.fastener_parts(lines, material, source)
        bought.reset(widget)
    st.markdown(f"Ostetut osat ({len(part.bought)})" if part.bought else "Ostetut osat",
                help=bought.HELP + " Luetaan piirustuksen teksteistä, ja ne pysyvät osan "
                     "mukana myös kokoonpanossa.")
    part.bought = bought.editor(part.bought, widget, "Kpl / osa")
    return tuple(part.bought)


def _speed_help(material: str | None) -> str:
    return (f"Taulukosta ({laser_family(material)[0]}): 1 metrin leikkausaika, kolmen "
            "leikkuuteknologian keskiarvo (Platino 6 kW ja Genius 6 kW).")


def _card_summary(inp: WorkInputs, cost: WorkCost) -> str:
    """One line under the card: the work and what it costs per piece."""
    bits = []
    if inp.method == PUNCH:
        bits.append(f"levari {inp.hits} iskua")
    elif inp.laser is not None:
        bits.append(f"laser {inp.cut_length_m:.2f} m × {inp.laser.s_per_m:g} s/m "
                    f"= {cost.cut_seconds:.0f} s")
    if inp.bends:
        bits.append("1 taivutus" if inp.bends == 1 else f"{inp.bends} taivutusta")
    if inp.threads:
        bits.append("1 kierre" if inp.threads == 1 else f"{inp.threads} kierrettä")
    if inp.fasteners:
        bits.append("1 kiinnike" if inp.fasteners == 1 else f"{inp.fasteners} kiinnikettä")
        if inp.bought is not None:
            bits[-1] += f" {cost.fasteners:.2f} €"
    if inp.weld_m:
        bits.append(f"hitsaus {inp.weld_m:g} m")
    bits.append(f"asetus {cost.setup:.0f} €/erä")
    if not cost.priced:
        return "Työ: " + " · ".join(bits) + " · laserin hinta puuttuu"
    return "Työ: " + " · ".join(bits) + f" → {cost.per_piece:.2f} €/kpl"


# ── Costs for the pieces summary ──────────────────────────────────────────────

def work_costs(products: list[Product], groups: dict[tuple, list[Product]],
               sheets: dict[tuple, int], key_prefix: str) -> dict[str, WorkCost]:
    """Each product's work cost by id, the cutting raised to the per-sheet
    minimum of the tab ``key_prefix`` over its group's sheets (groups not yet
    calculated get none)."""
    rates = current_rates(key_prefix)
    out = {p.id: work_cost(p.work, p.qty, rates) for p in products if p.work is not None}
    for key, prods in groups.items():
        ids = [p.id for p in prods if p.id in out]
        if key in sheets and ids:
            for pid, c in zip(ids, apply_sheet_minimum([out[i] for i in ids],
                                                       sheets[key], rates)):
                out[pid] = c
    return out
