"""The DXF tab's nesting: the run row (nesting angle, search time, the
buttons), Sparrow behind a progress bar, and every group's result, cached
until an input changes. A result is kept by what decides the nesting (the
parts and the sheet sizes) and priced again when only the prices change."""

import hashlib
import json
import threading
from dataclasses import dataclass, field, replace

from core.model import FlatShape, Product
from core.pricing import parse_thickness_mm
from core.quote import CleanPart
from core.sheet_cost import (
    group_products,
    is_ready,
    price_by_size,
    reprice,
    scales_evenly,
    sheet_eur,
)
from core.suppliers import monitor_stock
from core.sparrow import (
    NESTING_ANGLES,
    Cancelled,
    PARALLEL_RUNS,
    find_executable,
    part_from_shape,
    run_sparrow,
    sparrow_options,
)
from view import assemblies
from view.common import NESTING_LABELS, SheetSettings, render_groups
from view.drawing import draw_sparrow_layout, orientation_svg
from view.dxf_files import source_cards
from view.quote import render_batch_prices
from view.sheet_usage import render_group
from view.sparrow_progress import (
    NestingJob,
    Task,
    job_for,
    render_group_bar,
    render_status,
    seen,
)
from view.ui import headless, is_headless, st

_CACHE = "dxf_sparrow_cache"    # {signature: computed group}
_RUNS = "dxf_sparrow_runs"      # {instance key: SparrowResult}, every Sparrow run so far
_RUNS_MAX = 2000                # the oldest runs are forgotten past this
_RENEST = "dxf_sparrow_renest"  # {signature} of groups to re-nest on this run
_RUNNING = "dxf_sparrow_running"  # {instance key: Event}, the Sparrow runs going on
_RUNS_LOCK = "dxf_sparrow_runs_lock"


@dataclass(frozen=True)
class _Settings:
    """Every input besides the parts that changes a Sparrow result, the
    price list (``lookup``) included."""

    nest_mode: str
    sheet: SheetSettings
    time_limit: int
    margin_pct: float
    lookup: dict = field(default_factory=dict)

    def nesting(self) -> dict:
        """The Sparrow settings a result is saved with. Changing one keeps the
        saved results (marked as made with other settings) instead of
        dropping them, so each group can be re-nested on its own."""
        return {**self.sheet.values(), "time_limit": self.time_limit}


@dataclass(frozen=True)
class NestState:
    """Where the nesting is, for the status strip: groups in all, with no
    result yet, and with a result made with other Sparrow settings."""

    groups: int = 0
    new: int = 0
    stale: int = 0
    ready: bool = True      # False: Sparrow is missing, or no nesting angle
    running: int = 0        # groups being nested now, or queued for it
    seen: int | None = None  # the nesting's finished groups when they were read


def render_nesting(products: list[Product], n_parts: int, lookup: dict, nest_mode: str,
                   sheet: SheetSettings, margin_pct: float, *, nesting: bool = True,
                   prices: bool = False):
    """The run row and every group's result (drawn when ``nesting``), then
    the prices (drawn when ``prices``); both run either way, and Sparrow
    runs only from the buttons. ``products`` are what the part cards return.
    Returns ``(quote.Totals or None, NestState)``."""
    with headless(not nesting):
        priced, state = _render_nesting(products, n_parts, lookup, nest_mode, sheet,
                                        margin_pct)
    with headless(not prices):
        totals = _render_prices(products, priced, margin_pct)
    return totals, state


def _render_nesting(products, n_parts, lookup, nest_mode, sheet, margin_pct):
    """The run row and the groups; returns what ``_show`` priced (or None)
    and the ``NestState``."""
    exe = find_executable()
    if exe is None:
        st.error("Levylaskenta ei ole käytössä tällä palvelimella.")
        return None, NestState(ready=False)

    st.divider()
    # Two rows above the button they apply to: the nesting angle, then the
    # search time with the buttons.
    shared = _render_angle_controls(n_parts, products)
    if shared == () or shared is None and any(p.angles == () for p in products):
        return None, NestState(ready=False)  # no direction chosen: the warning says so
    c_time, c_run, c_update = st.columns([1, 2, 2], vertical_alignment="bottom")
    time_limit = c_time.number_input(
        "Sijoittelun hakuaika (s)", min_value=1, value=4, step=1, key="dxf_sparrow_t",
        help="Aikaraja yhdelle sijoitteluyritykselle (levyä kohden tehdään "
             "yksi tai useampi). Pidempi aika voi löytää tiiviimmän sijoittelun, "
             "mutta laskenta kestää kauemmin.")
    if shared is not None:
        products = [replace(p, angles=shared) for p in products]
    groups = group_products(products, nest_mode)
    settings = _Settings(nest_mode, sheet, int(time_limit), margin_pct, lookup)
    cache: dict = st.session_state.setdefault(_CACHE, {})
    job = job_for(cache)
    done_seen = seen()          # before the results are read (see render_status)
    pending = job.pending()
    n_new, n_stale = _count_pending(groups, settings, cache, pending)
    running = sum(_sig(key, prods, settings) in pending for key, prods in groups.items())
    run, update = _render_run_buttons(c_run, c_update, n_new, n_stale, len(groups), running)
    if not is_headless():
        render_status(done_seen, stop=True)     # Keskeytä laskenta, by the button
    st.divider()  # the run buttons above, the results below
    renest = st.session_state.pop(_RENEST, set())
    replanned, priced = _show(groups, settings, cache, _nester(lookup, settings, exe),
                              lambda s: _nester(lookup, s, exe, remembered_only=True),
                              run=run, update=update, renest=renest, job=job)
    if run or update or renest or replanned:
        # The button's count was drawn before these groups were queued:
        # redraw it with the new count (e.g. "kaikki laskettu").
        st.rerun()
    return priced, NestState(len(groups), n_new, n_stale, running=running, seen=done_seen)


_NESTING_LABELS = {
    **NESTING_LABELS,
    "time_limit":   lambda v: f"hakuaika {v} s",
}


def _nesting_diff(saved: dict, current: dict) -> str:
    """Each setting that differs, as e.g. ``hakuaika 4 s (nyt 10 s)``."""
    return ", ".join(
        f"{label(saved[k])} (nyt {label(current[k]).split(' ', 1)[1]})"
        for k, label in _NESTING_LABELS.items() if saved[k] != current[k]
    )


def _count_pending(groups, settings: _Settings, cache: dict,
                   pending: set = frozenset()) -> tuple[int, int]:
    """``(n_new, n_stale)``: groups with no result yet (and a readable
    thickness), and results made with other Sparrow settings; neither counts
    a group being nested now or queued for it (``pending``)."""
    n_new = n_stale = 0
    for key, prods in groups.items():
        sig = _sig(key, prods, settings)
        if sig in pending:
            continue
        entry = cache.get(sig)
        if entry is None:
            n_new += parse_thickness_mm(key[1]) is not None
        else:
            n_stale += _is_stale(entry, settings)
    return n_new, n_stale


def _render_run_buttons(c_run, c_update, n_new: int, n_stale: int,
                        n_groups: int, running: int = 0) -> tuple[bool, bool]:
    """The two buttons, which never overlap: the first nests only groups with
    no result, the second (shown only when needed) only results made with
    other Sparrow settings. A group's own button re-nests just that group.
    Groups already being nested are not counted: a click while the nesting
    runs queues only the others.
    Returns ``(run, update)`` — whether each was clicked."""
    run = c_run.button(_run_label(n_new, n_stale, n_groups, running), key="dxf_sparrow_run",
                       type="primary", disabled=n_new == 0,
                       help="Laskee vain osat, joilla ei vielä ole tulosta. Jo "
                            "laskettuihin ei kosketa.")
    update = n_stale > 0 and c_update.button(
        f"Päivitä eri asetuksilla lasketut ({n_stale})", key="dxf_sparrow_update",
        help="Laskee nykyisillä asetuksilla uudelleen kaikki tulokset, jotka on "
             "laskettu eri asetuksilla. Yksittäisen osan voi päivittää sen omasta "
             "painikkeesta.")
    return run, update


def _is_stale(entry: dict, settings: _Settings) -> bool:
    """True when a saved result was nested with other Sparrow settings."""
    return entry.get("nesting", settings.nesting()) != settings.nesting()


def _request_renest(sig: str) -> None:
    """A group's "Laske uudelleen" button: re-nest it on this run."""
    st.session_state.setdefault(_RENEST, set()).add(sig)


def _run_label(n_new: int, n_stale: int, n_groups: int, running: int = 0) -> str:
    """The run button's label: how many new groups a click would nest."""
    base = "Laske levykäyttö"
    if n_new == 0 and running:
        return f"{base} — lasketaan"
    if n_new == 0:
        return f"{base} — " + ("ei uusia osia" if n_stale else "kaikki laskettu")
    if n_new == n_groups:
        return base
    return f"{base} — " + (f"{n_new} uusi" if n_new == 1 else f"{n_new} uutta")


def _sig(key: tuple, products: list[Product], settings: _Settings) -> str:
    """Stable cache key: what decides the nesting — the parts (quantity,
    nesting angles) and the sheet sizes they are nested on (those with a price
    for the material and thickness).

    What only prices it is left out — material, thickness, margin, the €/tn —
    so changing one keeps the result: ``_priced`` prices it again, or plans
    it again from the remembered Sparrow runs, without the calculate button.
    The nesting mode is left out too: a part nested alone is the same nesting
    in either mode. The Sparrow settings are saved with the result
    (``entry["nesting"]``), so changing one doesn't drop every result.
    """
    prod_sig = ",".join(f"{p.id}:{p.source or p.id}:{p.qty}:"
                        f"{'/'.join(map(str, p.angles))}" for p in products)
    sizes = sorted(price_by_size(settings.lookup, key[0], key[1]))
    return f"{prod_sig}|{sizes}"


def _pricing(lookup: dict, key: tuple, margin_pct: float) -> dict:
    """What a result was priced with: material, thickness, €/tn by size,
    margin, and the sheets in stock by size (Monitor's: they cap the plan)."""
    return {"material": key[0], "thickness_mm": parse_thickness_mm(key[1]),
            "prices": price_by_size(lookup, key[0], key[1]),
            "margin_pct": margin_pct,
            "stock": monitor_stock(key[0], key[1])}


def _sheet_eur(pricing: dict) -> dict:
    """One sheet's price by size, as ``pricing`` prices it."""
    return {(w, h): sheet_eur(w, h, p, pricing["thickness_mm"], pricing["material"],
                              pricing["margin_pct"])
            for (w, h), p in pricing["prices"].items()}


def _priced(entry: dict, now: dict):
    """The entry's result at today's prices ``now``: as it is, re-priced when
    every sheet's price changed by one factor (the same plans stay cheapest),
    or None when they changed unevenly (then it must be planned again)."""
    was = entry.get("pricing")
    if was == now or entry["result"] is None:
        return entry["result"]
    if (was is None or was.get("stock") != now.get("stock")
            or not scales_evenly(_sheet_eur(was), _sheet_eur(now))):
        return None             # other prices or stock: another plan may be best
    return reprice(entry["result"], material=now["material"], thickness_mm=now["thickness_mm"],
                   base_ppt=now["prices"], margin_pct=now["margin_pct"])


def _group_label(key: tuple, prods: list[Product]) -> str:
    """The group's heading, e.g. ``S235 · 2 mm``, plus the part's name when it
    is nested on its own."""
    label = f"{key[0]} · {key[1]} mm"
    if len(key) > 2:
        label += " · " + ", ".join(p.name for p in prods)
    return label


class _NotRemembered(Exception):
    """A Sparrow question with no remembered answer, in remembered-only mode."""


def _nester(lookup: dict, settings: _Settings, exe, *, remembered_only: bool = False):
    """``nest(key, prods, progress=None, cancel=None)``: one group nested
    with Sparrow, returned as a cache entry (None when its thickness can't
    be read). It runs in the nesting job's worker thread
    (``view.sparrow_progress``), so it touches no Streamlit: ``progress``
    (a ``SparrowProgress``) follows it, and ``cancel`` stops it
    (``Cancelled``).

    Every successful Sparrow run is remembered for the session: the same
    question (parts, strip, cut gap, search time) gets the same answer without
    running again. ``remembered_only``: plan from remembered runs alone — no
    progress bar; None as soon as a question has no remembered answer (then
    the calculate button is needed). Only a planned sheet nested again
    (``renest_fn``) may still run Sparrow: which sheets those are depends on
    the prices."""
    # Taken here: the nesting runs in a worker thread, which has no session.
    runs: dict = st.session_state.setdefault(_RUNS, {})
    # Kept for the session, not this page run: the nesting job's worker and
    # the page's planning from remembered runs share them, so a question
    # already running is waited for, not run twice.
    lock: threading.Lock = st.session_state.setdefault(_RUNS_LOCK, threading.Lock())
    running: dict[str, threading.Event] = st.session_state.setdefault(_RUNNING, {})

    def key_of(instance, separation) -> str:
        return hashlib.sha1(json.dumps([instance, separation, settings.time_limit],
                                       sort_keys=True).encode()).hexdigest()

    # Sheet sizes are nested at once (``PARALLEL_RUNS``), and sizes with the
    # same short side often ask the same question (all the parts on the same
    # strip): a question already running is waited for, not run twice.
    # ``cancel`` is set by the stop button (see ``view.sparrow_progress``).
    def runner(progress, cancel: threading.Event):
        return lambda instance, *, separation: run_fn(instance, separation=separation,
                                                      progress=progress, cancel=cancel)

    def run_fn(instance, *, separation, progress, cancel):
        key = key_of(instance, separation)
        while True:
            if cancel.is_set():
                raise Cancelled
            with lock:
                if key in runs:
                    return runs[key]
                other = running.get(key)
                if other is None:
                    running[key] = threading.Event()
                    break
            other.wait(0.5)             # then remembered, or failed: run it here
        try:
            if progress is not None:
                progress.run_started()
            result = run_sparrow(instance, executable=exe, time_limit_sec=settings.time_limit,
                                 min_item_separation=separation, cancel=cancel)
            if result.ok:               # a failed run (say a timeout) is tried again
                with lock:
                    runs[key] = result
                    while len(runs) > _RUNS_MAX:
                        runs.pop(next(iter(runs)))
            return result
        finally:
            with lock:
                running.pop(key).set()

    def remembered(instance, *, separation):
        key = key_of(instance, separation)
        if key not in runs:
            raise _NotRemembered
        return runs[key]

    def nest(key: tuple, prods: list[Product], progress=None,
             cancel: threading.Event | None = None) -> dict | None:
        cancel = cancel or threading.Event()
        material, thickness = key[0], key[1]
        thickness_mm = parse_thickness_mm(thickness)
        if thickness_mm is None:
            return None
        parts, areas = _parts_for_group(prods)
        args = (lookup, material, thickness, thickness_mm, parts)
        kwargs = dict(margin_pct=settings.margin_pct, edges=settings.sheet.gaps(),
                      rankavali_mm=settings.sheet.rankavali_mm,
                      stock=monitor_stock(material, thickness) or None)
        if remembered_only:
            try:
                result = sparrow_options(*args, run_fn=remembered,
                                         renest_fn=runner(progress, cancel),
                                         parallel=PARALLEL_RUNS, **kwargs)
            except _NotRemembered:
                return None
        else:
            result = sparrow_options(*args, run_fn=runner(progress, cancel),
                                     parallel=PARALLEL_RUNS,
                                     on_progress=progress.event if progress else None,
                                     **kwargs)
        return {"result": result, "parts": parts, "areas": areas,
                "nesting": settings.nesting(),
                "pricing": _pricing(lookup, key, settings.margin_pct)}

    return nest


def _show(groups, settings: _Settings, cache: dict, nest, replan,
          *, run: bool = False, update: bool = False,
          renest: set = frozenset(), job: NestingJob | None = None) -> tuple[bool, tuple]:
    """Render every group's result. Returns whether a group was planned from
    remembered Sparrow runs (the run button's count is then out of date), and
    what the prices take: ``(groups, areas, render_groups' result)``.

    A group is queued for nesting in ``job`` (the session's, by default; see
    ``view.sparrow_progress``) when ``run`` and it has no result, when
    ``update`` and its result is outdated, or when its signature is in
    ``renest``. It is nested in the background, so the page doesn't wait:
    the group says it is being nested, and its result shows when it is
    ready. A result is shown at today's prices (``_priced``); when they
    changed unevenly, or a group has no result yet (and none is being
    nested), ``replan(settings)`` plans it from the remembered runs without
    the button, if it can.
    """
    areas: dict[str, float] = {}
    current = settings.nesting()
    replanned = []
    job = job or job_for(cache)
    queue = []
    for key, prods in groups.items():
        sig = _sig(key, prods, settings)
        entry = cache.get(sig)
        if parse_thickness_mm(key[1]) is not None and (
                sig in renest or (run and entry is None)
                or (update and entry is not None and _is_stale(entry, settings))):
            queue.append(Task(sig, _group_label(key, prods),
                              lambda progress, cancel, key=key, prods=prods:
                              nest(key, prods, progress, cancel)))
    if queue:
        if job.stopped():
            job = job_for(cache, adding=True)
        job.add(queue)
    pending = job.pending()

    def render_one(key, prods):
        sig = _sig(key, prods, settings)
        entry = cache.get(sig)
        if sig in pending and entry is None:
            st.markdown(f"**{_group_label(key, prods)}**")
            if not is_headless():
                render_group_bar(job, sig)      # its progress bar, or "Jonossa"
            return None
        if sig in job.errors and entry is None:
            st.markdown(f"**{_group_label(key, prods)}**")
            st.error(f"Levylaskenta epäonnistui: {job.errors[sig]}")
            return None
        now = _pricing(settings.lookup, key, settings.margin_pct)
        result = None if entry is None else _priced(entry, now)
        if sig in pending:
            st.caption("Lasketaan uudelleen… Uusi tulos korvaa tämän, kun se on valmis.")
        if entry is None or (result is None and entry["result"] is not None):
            # No result yet, or the prices changed unevenly (another plan may
            # be cheapest now): plan it again from the remembered runs.
            with st.spinner("Lasketaan muistetuista sijoitteluista…"):
                new = replan(settings if entry is None else _settings_of(entry, settings))(
                    key, prods)
            if new is not None:
                cache[sig] = entry = new
                result = entry["result"]
                replanned.append(sig)
            elif entry is not None:
                cache.pop(sig)          # can't be planned again without Sparrow
                entry = None
        if entry is None:
            st.markdown(f"**{_group_label(key, prods)}**")
            st.caption("Odottaa laskentaa.")
            return None
        areas.update(entry["areas"])
        diff = _nesting_diff(entry.get("nesting", current), current)

        def note():
            # Made with other Sparrow settings: kept as is, re-nested on request.
            if diff:
                c1, c2 = st.columns([3, 2])
                c1.caption(f"Laskettu eri asetuksilla: {diff}.")
                c2.button("Laske uudelleen nykyisillä asetuksilla",
                          key=f"dxf_renest::{sig}", on_click=_request_renest, args=(sig,))

        return render_group(
            key[0], key[1], now["thickness_mm"], result,
            margin_pct=settings.margin_pct, key=f"dxf_su_select::{sig}",
            draw_layout=lambda active: draw_sparrow_layout(active, entry["parts"]),
            note=note,
        )

    out = render_groups(groups, render_one)
    _, grand_total, missing, _, _ = out
    if pending:
        pass                    # being nested: each such group says so
    elif missing and grand_total is None:
        st.info("Paina **Laske levykäyttö** laskeaksesi levytarpeen ja hinnan.")
    elif missing:
        st.warning("Osa ryhmistä on laskematta. Paina **Laske levykäyttö**.")
    return bool(replanned), (groups, areas, out)


def _render_prices(products: list[Product], priced: tuple | None, margin_pct: float):
    """The batch prices, from what ``_show`` priced; returns their totals
    (``quote.Totals``), or None."""
    if priced is None:
        st.info("Levylaskenta ei ole valmis: katso 2 · Nestaus.")
        return None
    groups, areas, (prices, grand_total, missing, sheets, totals) = priced
    if missing and grand_total is None:
        st.info("Paina **Laske levykäyttö** kohdassa 2 · Nestaus.")
        return None
    # Some groups not nested yet: the total's note says it is an estimate.
    ready = [p for p in products if is_ready(p)]
    return render_batch_prices(ready, prices, groups, sheets, totals, lead="Osa", key="dxf",
                               areas_mm2=areas, clean_parts=[_clean_part(p) for p in ready],
                               assemblies=assemblies.current(source_cards()), table=False,
                               margin_pct=margin_pct, missing=bool(missing))


def _clean_part(product: Product) -> CleanPart:
    """A part's cut geometry for the clean-DXF export, as the card shows it."""
    shape: FlatShape = product.shape
    return CleanPart(product.name, product.material or "", product.thickness or "",
                     shape.outline, list(shape.holes), list(shape.open_cuts),
                     list(shape.markings))


def _settings_of(entry: dict, settings: _Settings) -> _Settings:
    """``settings`` with the Sparrow settings the entry was nested with, so
    planning it again asks the questions whose answers are remembered."""
    nesting = entry.get("nesting", settings.nesting())
    sheet = SheetSettings(nesting["rankavali_mm"], tuple(nesting["edges_mm"]))
    return _Settings(settings.nest_mode, sheet, nesting["time_limit"], settings.margin_pct,
                     settings.lookup)


def _parts_for_group(products: list[Product]) -> tuple[list, dict[str, float]]:
    """Sparrow parts for a group, plus each product's real area (mm²/piece).

    The parts come from the same read result the card showed; the area is the
    outline minus its holes.
    """
    parts = [
        part_from_shape(p.shape, int(p.qty), p.angles) for p in products
    ]
    areas = {p.id: p.shape.net_area_mm2 for p in products}
    return parts, areas


# A part's nesting-angle choice (see ``core.sparrow.NESTING_ANGLES``): along
# the rolling direction (0/180), across it (90/270), or both (free).
_TURN_LABELS = {0: "0/180", 90: "90/270"}
_ANGLE_HELP = (
    "Kuvan viivat ja nuoli näyttävät valssaussuunnan (levyn pitkä sivu). "
    "0/180: osa levyssä niin kuin kuva sen näyttää, 90/270: käännettynä "
    "poikittain. Molemmat valittuina osa saa kääntyä vapaasti."
)


ANGLE_MODE = "dxf_angle_per_part"   # the switch: each part its own angle


def turn_key(fid: str = "") -> str:
    """The widget key of a part's nesting-angle choice; without ``fid``,
    the shared one."""
    return f"dxf_turn_{fid}" if fid else "dxf_turn"


def render_nesting_angles(fid: str = "", shape: FlatShape | None = None,
                          label: str = "Nestauskulma", px: int = 96,
                          picture: bool = True) -> tuple[int, ...]:
    """Allowed nesting angles (see ``core.sparrow.NESTING_ANGLES``), both by
    default; () with a warning when none is. A picture of the part
    (``shape``'s, else a sample) as it would lie on the sheet, turned
    across when only that is chosen, and the two choices beside it, under
    ``label`` (without ``picture``, the choices alone). ``fid`` keys a part's
    own choice; without it, the shared one."""
    key = turn_key(fid)
    choice = st.container()
    if picture:
        drawn, choice = st.columns([1, 2], vertical_alignment="center")
    if picture and not is_headless():
        rings = ([shape.outline, *shape.holes] if shape is not None and shape.outline
                 else None)
        turned = st.session_state.get(key) == [90]
        drawn.markdown(orientation_svg(rings, 90 if turned else 0, True, px),
                         unsafe_allow_html=True)
    chosen = choice.pills(label, NESTING_ANGLES, selection_mode="multi",
                          default=list(NESTING_ANGLES), key=key, format_func=_TURN_LABELS.get,
                          help=_ANGLE_HELP if not fid else None)
    if not chosen:
        choice.warning("Valitse suunta.")
    return tuple(a for a in NESTING_ANGLES if a in (chosen or ()))


_PER_ROW = 3
_ROWS_SHOWN = 4   # more parts than this many rows scroll in their own box


def _render_angle_controls(n_parts: int, products: list[Product]) -> tuple[int, ...] | None:
    """The nesting-angle row above the run button: the angles every part gets,
    or None when each part has its own (a switch offered only for several
    parts, before the shared choice); then every part's choice is drawn here, a
    compact grid under the switch (scrolling when long), so they are chosen
    where they are used. One part is drawn beside its choices."""
    if n_parts == 1:
        with st.columns([1, 2])[0]:
            return render_nesting_angles(shape=products[0].shape if products else None)
    # The switch first, so it stays put when the shared choice goes.
    switch, shared, _ = st.columns([1, 1, 2], vertical_alignment="bottom")
    if not switch.toggle("Osakohtainen", key=ANGLE_MODE,
                         help="Valitse nestauskulma jokaiselle osalle erikseen."):
        with shared:
            return render_nesting_angles(picture=False)
    rows = -(-len(products) // _PER_ROW)
    box = st.container(height=_ROWS_SHOWN * 90 if rows > _ROWS_SHOWN else "content",
                       border=rows > _ROWS_SHOWN)
    for start in range(0, len(products), _PER_ROW):
        for p, col in zip(products[start:start + _PER_ROW], box.columns(_PER_ROW)):
            with col:
                render_nesting_angles(p.id, p.shape, p.name, px=64)
    return None
