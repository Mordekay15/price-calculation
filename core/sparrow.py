"""Sparrow shape nesting, from a DXF part to a priced sheet size: parts, running
the solver, fixed-sheet packing (Sparrow only knows an endless strip), the
repeatable-program plan (``core.programs``) and costing. The solver is passed in as ``run_fn``, so tests need no binary."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

from core.cutting_stock import MixedSizes
from core.dxf import is_sliver
from core.geometry import (
    bbox,
    bbox_wh,
    net_area,
    rotate_translate,
    signed_area,
    untangle,
)
from core.model import FlatShape
from core.programs import choose_plans, kit_plan
from core.rect_nesting import box_candidates, box_sheet, fewest_sheets, keep_counts
from core.sheet_cost import (
    EdgeGaps,
    GroupCost,
    Packing,
    compute_options,
    size_prices,
    too_big,
    usable_area,
)

_log = logging.getLogger(__name__)

Point = tuple[float, float]


# ── 1. Parts ──────────────────────────────────────────────────────────────────

# The rotations a part may take (degrees): the four quarter turns, unless its
# nesting angle is fixed (see ``part_from_shape``).
ORIENTATIONS: tuple[float, ...] = (0.0, 90.0, 180.0, 270.0)

# The nesting angles a part card offers, counted from the part as its card
# shows it (laid along its length): 0 (0/180) keeps its length along the
# sheet's long side, which is the rolling direction; 90 (90/270) lays it across.
NESTING_ANGLES: tuple[int, ...] = (0, 90)

# Points closer than this (mm) are treated as the same vertex when cleaning a
# ring. Guards against jagua-rs bailing on duplicate vertices, including f32
# round-off once the JSON is parsed by the Rust solver.
_MIN_VERTEX_GAP_MM = 1e-4


@dataclass
class SparrowPart:
    """One part ready to become a Sparrow item (millimetres).

    ``outer`` is the placement outline; ``holes`` are kept for the drawing and
    the real part area (Sparrow places a part by its outer boundary).
    ``construction`` holds the bend / reference lines drawn on the layout.
    ``orientations`` are the rotations Sparrow may give it.
    """

    part_id: str
    quantity: int
    outer: list[Point]
    holes: list[list[Point]] = field(default_factory=list)
    width_mm: float = 0.0
    height_mm: float = 0.0
    construction: list[list[Point]] = field(default_factory=list)
    orientations: tuple[float, ...] = ORIENTATIONS

    @property
    def turns(self) -> bool:
        """May the part take any quarter turn (its nesting angle is free)?"""
        return self.orientations == ORIENTATIONS

    def sheet_size(self) -> tuple[float, float]:
        """Its bounding box at its first allowed rotation, as it lies on the
        sheet (the other allowed rotation is half a turn: the same box)."""
        return bbox_wh(rotate_translate(self.outer, self.orientations[0], (0.0, 0.0)))

    def shape_dict(self) -> dict:
        """The jagua-rs ``shape`` object for this part."""
        outer = [list(p) for p in _simple_ring(self.outer, ccw=True)]
        # A cut line modelled as a hole (``is_sliver``) has no room in it.
        inner = [[list(p) for p in ring] for ring in
                 (_simple_ring(h, ccw=False) for h in self.holes if not is_sliver(h))
                 if len(ring) >= 3]
        if not inner:
            return {"type": "simple_polygon", "data": outer}
        return {"type": "polygon", "data": {"outer": outer, "inner": inner}}


def part_from_shape(shape: FlatShape, quantity: int = 1,
                    angles: tuple[int, ...] = NESTING_ANGLES) -> SparrowPart:
    """The SparrowPart for a priceable part (its ``FlatShape``), with its
    holes attached.

    ``angles`` are the allowed nesting angles (see ``NESTING_ANGLES``), counted
    from the part as its card shows it, laid along its length. With both the
    part takes any quarter turn; with one, only that angle and half a turn
    more. Outer rings come out counter-clockwise and holes
    clockwise (standard convention; the solver re-derives winding, but this
    keeps the JSON tidy).
    """
    width, height = shape.size_mm
    orientations = ORIENTATIONS
    if set(angles) != set(NESTING_ANGLES):
        orientations = tuple(sorted({float(a + k) for a in angles for k in (0, 180)}))
    return SparrowPart(
        part_id=_stem(shape.name),
        quantity=int(quantity),
        outer=_oriented(shape.outline, ccw=True),
        holes=[_oriented(h, ccw=False) for h in shape.holes],
        width_mm=width,
        height_mm=height,
        construction=list(shape.markings),
        orientations=orientations,
    )


def _clean_ring(points: list[Point]) -> list[Point]:
    """A ring safe for jagua-rs: no repeated closing vertex, no vertex within
    ``_MIN_VERTEX_GAP_MM`` of the previous one. Order is preserved."""
    if not points:
        return []
    pts = [points[0]]
    for x, y in points[1:]:
        px, py = pts[-1]
        if abs(x - px) > _MIN_VERTEX_GAP_MM or abs(y - py) > _MIN_VERTEX_GAP_MM:
            pts.append((x, y))
    while len(pts) > 1:
        (x0, y0), (xn, yn) = pts[0], pts[-1]
        if abs(xn - x0) > _MIN_VERTEX_GAP_MM or abs(yn - y0) > _MIN_VERTEX_GAP_MM:
            break
        pts.pop()
    return pts


def _simple_ring(points: list[Point], *, ccw: bool) -> list[Point]:
    """A ring jagua-rs accepts: cleaned (``_clean_ring``), with no edges that
    cross or touch (a drawing's doubled line or small twist would make
    Sparrow refuse the whole run, see ``core.geometry.untangle``), and wound
    the standard way."""
    pts = _clean_ring(points)
    for _ in range(5):
        fixed = _clean_ring(untangle(pts))
        if fixed == pts:
            break
        pts = fixed
    return _oriented(pts, ccw=ccw)


def _oriented(points: list[Point], *, ccw: bool) -> list[Point]:
    pts = _clean_ring(points)
    wrong_way = signed_area(pts) < 0 if ccw else signed_area(pts) > 0
    return pts[::-1] if wrong_way else pts


def _stem(name: str) -> str:
    base = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    if base.lower().endswith(".dxf"):
        base = base[:-4]
    return base or "part"


# ── 2. Running the solver ─────────────────────────────────────────────────────

# On Windows only the .exe is considered: bin/ also ships the Linux build as
# `bin/sparrow`, and Windows reports any existing file as "executable".
_EXECUTABLE_NAMES = ("sparrow.exe",) if os.name == "nt" else ("sparrow", "sparrow.exe")
_ENV_VAR = "SPARROW_BIN"
_BUNDLED_DIR = Path(__file__).resolve().parent.parent / "bin"

# Extra wall-clock seconds on top of Sparrow's own time limit before the
# process is killed (startup, I/O and the compression phase after exploration).
_WALL_CLOCK_MARGIN_SEC = 30


class Cancelled(Exception):
    """The nesting was stopped (its ``cancel`` event was set): any Sparrow
    process it had running was killed."""


@dataclass
class SparrowResult:
    """Outcome of one Sparrow run."""

    ok: bool
    message: str = ""
    # (item_id, rotation_deg, (tx, ty)) for every placed item
    placements: list[tuple[int, float, tuple[float, float]]] = field(default_factory=list)
    strip_width: float | None = None     # length of the nested strip


# ── Cores ──
# A Sparrow run searches until its time limit whatever the cores, so speed comes
# from running several at once. One run keeps about two cores busy with its
# default threads, so a group nests ``PARALLEL_RUNS`` sheet sizes at once:
# the cores this process may use halved (1 on a 2-core host, as before; 2 on 4
# cores). ``SPARROW_PARALLEL`` overrides it; ``SPARROW_THREADS`` passes
# ``--workers`` to every run (unset: Sparrow's own default).


def available_cpus() -> int:
    """The cores this process may use."""
    try:
        n = len(os.sched_getaffinity(0))
    except AttributeError:          # not on Linux
        n = os.cpu_count() or 1
    return max(1, n)


def _env_int(name: str) -> int | None:
    try:
        value = int(os.environ.get(name, ""))
    except ValueError:
        return None
    return value if value >= 1 else None


THREADS_PER_RUN: int | None = _env_int("SPARROW_THREADS")
PARALLEL_RUNS: int = _env_int("SPARROW_PARALLEL") or max(1, available_cpus() // 2)

# Every Sparrow process of the app, whoever started it, takes one of these:
# two people nesting at once share the cores instead of overloading them.
_SLOTS = threading.BoundedSemaphore(PARALLEL_RUNS)


def find_executable() -> str | None:
    """The Sparrow binary: ``$SPARROW_BIN``, then bundled ``bin/``, then PATH."""
    candidates = [os.environ.get(_ENV_VAR), *(str(_BUNDLED_DIR / n) for n in _EXECUTABLE_NAMES),
                  *_EXECUTABLE_NAMES]
    for cand in filter(None, candidates):
        if Path(cand).is_file() and os.access(cand, os.X_OK):
            return cand
        if found := shutil.which(cand):
            return found
    return None


def run_sparrow(
    instance: dict,
    *,
    executable: str,
    time_limit_sec: int = 4,
    seed: int = 0,
    min_item_separation: float | None = None,
    threads: int | None = THREADS_PER_RUN,
    cancel: threading.Event | None = None,
) -> SparrowResult:
    """Run Sparrow on one strip instance in a temporary folder.

    The process gets an argument list (never a shell string), a time limit and
    a fixed seed. Sparrow writes ``output/final_<name>.json`` next to its input.
    ``threads`` is its ``--workers`` (None: Sparrow's default). At most
    ``PARALLEL_RUNS`` runs go at once in the app; a run past that waits.
    When ``cancel`` is set the run raises ``Cancelled``, its process killed.
    """
    if cancel is not None and cancel.is_set():
        raise Cancelled
    with _SLOTS:
        return _run_sparrow(instance, executable=executable, time_limit_sec=time_limit_sec,
                            seed=seed, min_item_separation=min_item_separation,
                            threads=threads, cancel=cancel)


# How often a running Sparrow is checked for its cancel event, in seconds.
_CANCEL_POLL_SEC = 0.25


def _run_sparrow(instance: dict, *, executable: str, time_limit_sec: int, seed: int,
                 min_item_separation: float | None, threads: int | None,
                 cancel: threading.Event | None = None) -> SparrowResult:
    job = Path(tempfile.mkdtemp(prefix="sparrow_job_"))
    try:
        (job / "input.json").write_text(json.dumps(instance), encoding="utf-8")
        args = [executable, "-i", str(job / "input.json"),
                "-t", str(int(time_limit_sec)), "-s", str(int(seed)), "-x"]
        if min_item_separation is not None:
            args += ["--min-item-separation", str(float(min_item_separation))]
        if threads is not None:
            args += ["--workers", str(int(threads))]
        wall_clock = int(time_limit_sec) + _WALL_CLOCK_MARGIN_SEC
        try:
            proc = subprocess.Popen(args, cwd=job, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True)
        except OSError as exc:
            return SparrowResult(False, f"Sparrowin käynnistys epäonnistui: {exc}")
        deadline = time.monotonic() + wall_clock
        while True:
            try:
                _, stderr = proc.communicate(timeout=_CANCEL_POLL_SEC)
                break
            except subprocess.TimeoutExpired:
                if cancel is not None and cancel.is_set():
                    _kill(proc)
                    raise Cancelled from None
                if time.monotonic() > deadline:
                    _kill(proc)
                    return SparrowResult(
                        False, f"Sparrow ei valmistunut {wall_clock} sekunnissa ja keskeytettiin.")
        if proc.returncode != 0:
            return SparrowResult(False, _error_message(stderr) or "Sparrow päättyi virheeseen.")
        outputs = sorted((job / "output").glob("final_*.json"))
        if not outputs:
            return SparrowResult(False, "Sparrow ei kirjoittanut final_*.json -tulostiedostoa.")
        try:
            solution = json.loads(outputs[0].read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return SparrowResult(False, f"Tulos-JSONia ei voitu lukea: {exc}")
        return _result(instance, solution)
    finally:
        shutil.rmtree(job, ignore_errors=True)


def _kill(proc: subprocess.Popen) -> None:
    proc.kill()
    proc.communicate()


def _result(instance: dict, solution: dict) -> SparrowResult:
    """Read a Sparrow output JSON; not ok unless every requested item was placed.

    The output is the instance echoed back plus a ``solution`` block:
    ``{"strip_width", "layout": {"placed_items": [...]}, ...}``.
    """
    sol = solution.get("solution", solution)
    layout = sol.get("layout", {}) if isinstance(sol, dict) else {}
    placements = []
    for pi in layout.get("placed_items", []) if isinstance(layout, dict) else []:
        transf = pi.get("transformation", {}) or {}
        tx, ty = transf.get("translation", [0.0, 0.0])
        placements.append((int(pi["item_id"]), float(transf.get("rotation", 0.0)),
                           (float(tx), float(ty))))
    if not placements:
        return SparrowResult(False, "Sparrow ei löytänyt ratkaisua (ei sijoitettuja osia).")
    requested = {int(i["id"]): int(i.get("demand", 0)) for i in instance.get("items", [])}
    placed = Counter(p[0] for p in placements)
    if placed != requested:
        return SparrowResult(False, f"Sijoitettu määrä ({sum(placed.values())}) ei vastaa "
                                    f"pyydettyä ({sum(requested.values())}).")
    return SparrowResult(True, "", placements, sol.get("strip_width"))


def _error_message(stderr: str) -> str:
    """The ``Error: <msg>`` line Sparrow prints before its backtrace, or the first
    line that is not part of a backtrace."""
    lines = [s.strip() for s in (stderr or "").splitlines()]
    for s in lines:
        if s.startswith("Error:"):
            return s[len("Error:"):].strip()[:300]
    for s in lines:
        if s and not s.startswith(("Stack backtrace", "at ")) and not s.split(":", 1)[0].isdigit():
            return s[:300]
    return ""


# ── 3. Fixed-sheet packing ────────────────────────────────────────────────────
#
# Sparrow minimises the length of an open strip; it does not pack into a fixed
# W×H sheet. greedy_fixed_sheets fills one sheet at a time. Each round:
#
#   1. search for the most parts one sheet holds. A probe nests n parts in a
#      strip as high as the sheet and keeps the parts that land fully inside
#      the first sheet_w of length (no part straddles the cut). The first probe
#      nests the whole remaining order: a layout known to work, but often loose
#      — Sparrow spreads its effort over the long strip (400 parts: 18 on the
#      sheet where 26 fit). The strip's length tells how densely Sparrow packed
#      overall, so the next probe asks for that many on a single sheet; if they
#      fit it keeps stepping up (+1, +2, +4 …), after the first miss it bisects;
#   2. repeat that sheet layout for as many sheets as the remaining demand still
#      covers (100 parts at 25 per sheet → one layout ×4);
#   3. subtract those and start the next sheet with the smaller leftover.

# Tolerance (mm) for the "inside the sheet" test — absorbs solver float round-off
# and the tiny overhang a separation gap can introduce.
_TOL = 0.5


@dataclass
class Placed:
    """One part placed on a sheet, with its transformed geometry (mm)."""

    part_index: int                 # index into the parts list passed in
    part_id: str
    rotation_deg: float
    outer: list[Point]
    holes: list[list[Point]] = field(default_factory=list)
    construction: list[list[Point]] = field(default_factory=list)


@dataclass
class PackedSheet:
    """One sheet layout; ``count`` identical sheets use it. ``used_area`` is the
    real part area on one sheet (holes subtracted)."""

    placements: list[Placed]
    sheet_w: float
    sheet_h: float
    used_area: float
    count: int = 1


@dataclass
class PackResult:
    """Outcome of packing one sheet size."""

    ok: bool
    sheets: list[PackedSheet] = field(default_factory=list)
    reason: str = ""

    @property
    def sheets_needed(self) -> int:
        return sum(s.count for s in self.sheets)


def greedy_fixed_sheets(
    parts: list[SparrowPart],
    sheet_w: float,
    sheet_h: float,
    *,
    run_fn,
    separation: float | None = None,
    max_sheets: int = 400,
    on_sheet=None,
) -> PackResult:
    """Nest every part's ``quantity`` onto fixed ``sheet_w`` × ``sheet_h`` sheets.

    ``run_fn(instance, separation=)`` runs the solver on a strip instance and
    returns a ``SparrowResult`` (the caller binds its time limit).

    ``on_sheet(placed, total)``, if given, is called after each sheet layout is
    settled — for a progress display. Not ok (with a reason) when a part is
    too large for the sheet, the solver fails, or the sheets exceed ``max_sheets``.
    """
    if sheet_w <= 0 or sheet_h <= 0:
        return PackResult(ok=False, reason="virheellinen levykoko")

    remaining = [int(p.quantity) for p in parts]
    reason = too_big([(p.part_id, *p.sheet_size(), p.turns) for p in parts if p.quantity > 0],
                     sheet_w, sheet_h, _TOL)
    if reason:
        return PackResult(ok=False, reason=reason)

    n_total = sum(remaining)
    sheets: list[PackedSheet] = []
    while any(q > 0 for q in remaining):
        if sum(s.count for s in sheets) >= max_sheets:
            return PackResult(ok=False, sheets=sheets, reason="liian monta levyä")

        def probe(n: int):
            return _probe(parts, _mix(remaining, n), sheet_w, sheet_h, run_fn=run_fn,
                          separation=separation)

        total = sum(remaining)
        err, best, strip_len = probe(total)
        if err is not None:
            _log.warning("Sparrow failed: %s", err)
            return PackResult(ok=False, sheets=sheets, reason="laskenta epäonnistui")
        if not best:
            # Nothing fit within the sheet although each part fits in isolation —
            # usually the separation gap makes even one part overflow.
            return PackResult(ok=False, sheets=sheets,
                              reason="osat eivät mahdu rakoineen")

        # lo: most parts seen on one sheet; hi: smallest probe that didn't fit
        # entirely (None until one misses). Try the strip-density estimate,
        # step up from there, then bisect.
        lo, hi, step = len(best), None, 1
        guess = int(total * sheet_w / strip_len) if strip_len else 0
        while lo < total and (hi is None or hi - lo > 1):
            stepping = False
            if guess > lo:
                n, guess = min(total, guess), 0
            elif hi is None:
                n, stepping = min(total, lo + step), True
            else:
                n = (lo + hi) // 2
            err, kept, _ = probe(n)
            if err is not None:
                break  # keep the best sheet found so far
            if len(kept) > lo:
                lo, best = len(kept), kept
            if len(kept) < n:
                hi = n
            elif stepping:
                step *= 2

        per_sheet = Counter(pl.part_index for pl in best)
        # Reuse this layout while the remaining demand still covers its part mix.
        count = min(remaining[i] // n for i, n in per_sheet.items())
        for i, n in per_sheet.items():
            remaining[i] -= count * n
        sheets.append(_sheet(best, sheet_w, sheet_h, count))
        if on_sheet is not None:
            on_sheet(n_total - sum(remaining), n_total)

    return PackResult(ok=True, sheets=sheets)


def _sheet(placements: list[Placed], sheet_w: float, sheet_h: float,
           count: int = 1) -> PackedSheet:
    return PackedSheet(placements, sheet_w, sheet_h,
                       sum(net_area(pl.outer, pl.holes) for pl in placements), count)


def _mix(remaining: list[int], n: int) -> dict[int, int]:
    """Pick ``n`` parts from the remaining demand, in proportion to it, as
    ``{part_index: count}`` — a proportional mix keeps a layout repeatable."""
    total = sum(remaining)
    if n >= total:
        return {i: q for i, q in enumerate(remaining) if q > 0}
    raw = {i: q * n / total for i, q in enumerate(remaining) if q > 0}
    mix = {i: int(r) for i, r in raw.items()}
    short = n - sum(mix.values())
    for i in sorted(raw, key=lambda i: raw[i] - mix[i], reverse=True)[:short]:
        mix[i] += 1
    return {i: c for i, c in mix.items() if c > 0}


def _probe(parts, demand: dict[int, int], sheet_w: float, sheet_h: float,
           *, run_fn, separation):
    """Nest ``demand`` in a strip ``sheet_h`` high.

    Returns ``(error, placed_on_sheet, strip_len)``: error is None on success;
    the list holds the parts that land fully inside the first ``sheet_w``.

    Sparrow keeps ``separation`` from the strip's edges as well as between
    parts. The gap is meant only between parts, so the strip is padded by it
    on every side and the result moved back: a part may touch the sheet edge.
    """
    pad = separation or 0.0
    active = list(demand)
    instance = _build_instance(parts, demand, sheet_h + 2 * pad)
    res = run_fn(instance, separation=separation)
    if not res.ok:
        return res.message or "Sparrow-ajo epäonnistui", [], None

    left = dict(demand)
    kept: list[Placed] = []
    for local_id, rot, trans in res.placements:
        if local_id < 0 or local_id >= len(active):
            continue
        orig_i = active[local_id]
        if left[orig_i] <= 0:
            continue
        placed = _placed(parts, orig_i, rot, (trans[0] - pad, trans[1] - pad))
        minx, miny, maxx, maxy = bbox(placed.outer)
        if minx < -_TOL or miny < -_TOL or maxx > sheet_w + _TOL or maxy > sheet_h + _TOL:
            continue  # spills past this sheet
        kept.append(placed)
        left[orig_i] -= 1
    return None, kept, res.strip_width - 2 * pad


def _build_instance(parts, demand: dict[int, int], strip_height: float) -> dict:
    """A jagua-rs strip instance for ``demand``. Items are 0-based in ``demand``
    order, so a solution's ``item_id`` indexes straight back into ``list(demand)``."""
    items = []
    for local_id, (orig_i, n) in enumerate(demand.items()):
        part = parts[orig_i]
        item = {"id": local_id, "demand": int(n), "part_id": part.part_id,
                "allowed_orientations": list(part.orientations)}
        item["shape"] = part.shape_dict()
        items.append(item)
    return {"name": "pack", "strip_height": float(strip_height), "items": items}


# ── 4. Costing ────────────────────────────────────────────────────────────────

def sparrow_options(
    lookup: dict,
    material: str,
    thickness: str,
    thickness_mm: float,
    parts: list[SparrowPart],
    *,
    run_fn,
    margin_pct: float = 0.0,
    edges: EdgeGaps = EdgeGaps(),
    rankavali_mm: int = 0,
    on_progress=None,
    renest_fn=None,
    parallel: int = 1,
    stock: dict[tuple[int, int], float] | None = None,
) -> GroupCost | None:
    """``core.sheet_cost.compute_options`` with Sparrow shape nesting
    (``stock``: sheets in stock by size, see there).

    ``on_progress``, if given, receives ``("size", index=, count=, w=, h=)``
    before each sheet size, ``("sheet", w=, h=, placed=, total=)`` each time
    a sheet layout is settled and ``("size_done", index=, count=, w=, h=)``
    after it. One more option may cut the parts from several
    sizes (see ``core.cutting_stock.MixedSizes``). ``renest_fn``, if given, is
    the solver for nesting a planned sheet again (``_plan_sheets``) instead
    of ``run_fn``: which sheets those are depends on the prices.

    ``parallel`` sheet sizes are nested at once (``run_fn`` must then be safe
    to call from several threads); the result is the same as one at a time.
    """
    n_pieces = sum(p.quantity for p in parts)
    part_area_mm2 = sum(net_area(p.outer, p.holes) * p.quantity for p in parts)
    separation = float(rankavali_mm) if rankavali_mm else None
    mixed = MixedSizes([p.quantity for p in parts], [net_area(p.outer, p.holes) for p in parts])
    # Each size's candidates for ``mixed``, by size: with sizes nested at once
    # they arrive in any order, and ``mixed`` takes them in the sizes' order.
    kept: dict[tuple[int, int], list[_Kept]] = {}
    lock = threading.Lock()

    def pack_fn(sw: int, sh: int) -> list[Packing]:
        size = _Kept()
        packings = _pack_on_short_side(
            parts, sw, sh, edges,
            run_fn=run_fn, separation=separation, on_progress=on_progress, mixed=size,
            renest_fn=renest_fn,
        )
        with lock:
            kept.setdefault((sw, sh), []).append(size)
        return packings

    def mix(prices, limits=None):
        for sw, sh, _ in size_prices(lookup, material, thickness):
            if kept.get((sw, sh)):
                mixed.keep(*kept[(sw, sh)].pop(0).args)
        return mixed.plan(prices, limits)

    return compute_options(
        lookup, material, thickness, thickness_mm,
        n_pieces=n_pieces, part_area_mm2=part_area_mm2, pack=pack_fn,
        margin_pct=margin_pct, on_progress=on_progress, mix=mix, workers=parallel,
        stock=stock,
    )


class _Kept:
    """One size's ``MixedSizes.keep`` call, held until ``mix`` replays it."""

    args: tuple = (None, None, None)

    def keep(self, pool, to_packing, sheet_area=None) -> None:
        self.args = (pool, to_packing, sheet_area)


def _pack_on_short_side(parts, sw, sh, edges, *, run_fn, separation, renest_fn=None,
                        on_progress=None, mixed: MixedSizes | None = None) -> list[Packing]:
    """Pack the sheet one way only: Sparrow's fixed strip height is the sheet's
    short side and the strip runs along the long side (e.g. 1000 high, up to
    2000 long on a 1000 × 2000 sheet), both less the edge gaps.

    Returns the fewest-sheets packing and, when it is worth showing, the
    repeatable-program one (see ``core.programs``). The size's candidate
    sheets go to ``mixed``, also when some parts don't fit it."""
    long_side, short_side = max(sw, sh), min(sw, sh)
    x0, y0, ew, eh = usable_area(sw, sh, edges)
    on_sheet = None
    if on_progress is not None:
        on_sheet = lambda placed, total: on_progress(  # noqa: E731
            "sheet", w=long_side, h=short_side, placed=placed, total=total)
    pack = greedy_fixed_sheets(parts, ew, eh, run_fn=run_fn, separation=separation,
                               on_sheet=on_sheet)

    def packing(sheets: list[PackedSheet], ok: bool = pack.ok) -> Packing:
        return Packing(sheets=sheets, sheets_needed=sum(s.count for s in sheets),
                       eff_w=ew, eff_h=eh, draw_w=long_side, draw_h=short_side,
                       failed=0 if ok else 1, reason="" if ok else pack.reason,
                       x0=x0, y0=y0)

    nest = {"run_fn": renest_fn or run_fn, "separation": separation}  # re-nests a holed sheet
    if not pack.ok:
        if mixed is not None:
            mixed.keep(_candidates(parts, [], ew, eh, separation),
                       lambda plan: _packed(packing(_plan_sheets(parts, plan, ew, eh, **nest),
                                                    ok=True)),
                       sw * sh)
        return [packing(pack.sheets)]
    kit = _kit(parts, pack.sheets, ew, eh, run_fn=run_fn, separation=separation)
    pool = _candidates(parts, [*pack.sheets, *(kit or [])], ew, eh, separation)
    if pool is not None:
        pool.update(_near_miss_sheets(parts, ew, eh, run_fn=run_fn, separation=separation))
    if mixed is not None:
        mixed.keep(pool, lambda plan: _packed(packing(_plan_sheets(parts, plan, ew, eh, **nest))),
                   sw * sh)
    fewest = fewest_sheets([p.quantity for p in parts], pool,
                           [net_area(p.outer, p.holes) for p in parts], sw * sh)
    fewest = fewest and _plan_sheets(parts, fewest, ew, eh, **nest)
    return [packing(sheets) for sheets in choose_plans(pack.sheets, fewest, kit)]


# Near misses (below) Sparrow checks on their real shapes, per sheet size, one
# run each; and how much longer than the sheet a near miss's boxes may need.
_NEAR_BUDGET = 2
_NEAR_MAX_OVER = 0.25


def _near_miss_sheets(parts, sheet_w, sheet_h, *, run_fn, separation) -> dict:
    """Sheets the box check just misses, nested on the real shapes.

    Boxes can't see shapes that hook into each other (notched corners in a
    checkerboard, a part in another's recess), so they miss sheets that hold a
    little more. For each part and each pair of parts, in the order's ratio:
    the most the boxes fit on a sheet, then one more — the near miss — and how
    much longer the sheet would have to be for its boxes. The smallest misses
    (that have the area) are nested by Sparrow; those that fit join the
    candidates. ``{counts: PackedSheet}``."""
    q = [p.quantity for p in parts]
    n = len(parts)
    boxes = [p.sheet_size() for p in parts]
    fixed = frozenset(i for i, p in enumerate(parts) if not p.turns)
    gap = separation or 0.0
    areas = [net_area(p.outer, p.holes) for p in parts]

    def fits(counts, length=sheet_w):
        return box_sheet(boxes, counts, length, sheet_h, gap, fixed=fixed) is not None

    def as_counts(mix):
        return [mix.get(i, 0) for i in range(n)]

    misses = []
    groups = [(i,) for i in range(n)] + [(i, j) for i in range(n) for j in range(i + 1, n)]
    for group in groups:
        demand = [q[i] if i in group else 0 for i in range(n)]
        if not all(demand[i] for i in group):
            continue
        k = 0
        while k < sum(demand) and fits(as_counts(_mix(demand, k + 1))):
            k += 1
        if k == sum(demand):
            continue                    # the whole demand fits one sheet already
        near = as_counts(_mix(demand, k + 1))
        if sum(a * c for a, c in zip(areas, near)) > sheet_w * sheet_h:
            continue                    # not even the area
        lo, hi = sheet_w, sheet_w * (1 + _NEAR_MAX_OVER)
        if not fits(near, hi):
            continue                    # too far off
        while hi - lo > 1:              # the shortest sheet its boxes fit
            mid = (lo + hi) / 2
            lo, hi = (lo, mid) if fits(near, mid) else (mid, hi)
        misses.append((hi - sheet_w, group, near))

    found = {}
    for _, _, near in sorted(misses, key=lambda m: (m[0], m[1]))[:_NEAR_BUDGET]:
        err, kept, _ = _probe(parts, {i: c for i, c in enumerate(near) if c}, sheet_w, sheet_h,
                              run_fn=run_fn, separation=separation)
        if err is None and len(kept) == sum(near):
            found[tuple(near)] = _sheet(kept, sheet_w, sheet_h)
    return found


def _packed(packing: Packing) -> tuple[Packing, float]:
    """A packing and the real part area on its sheets."""
    return packing, sum(s.used_area * s.count for s in packing.sheets)


def _by_part(pl) -> int:
    return pl.part_index


def _candidates(parts, seeds: list[PackedSheet], sheet_w, sheet_h, separation):
    """Candidate sheets for the cutting-stock plan (``core.cutting_stock``):
    Sparrow's own sheets (tighter than boxes: the shapes interlock) and the
    sheets the box packer finds. Needs no Sparrow run."""
    return box_candidates([p.sheet_size() for p in parts], [p.quantity for p in parts], seeds,
                          sheet_w, sheet_h, separation or 0.0,
                          fixed=frozenset(i for i, p in enumerate(parts) if not p.turns),
                          index=_by_part)


def _plan_sheets(parts, plan, sheet_w, sheet_h, *, run_fn=None,
                 separation=None) -> list[PackedSheet]:
    """A plan's ``[(repeats, counts, layout)]`` as sheets; a box sheet places
    each real shape in its box.

    A layout holding more pieces than its sheet needs would keep holes where
    the extra pieces were: with ``run_fn`` its pieces are nested again on
    their own (one Sparrow run), packed tight; the holed layout stays if that
    run doesn't fit them all."""
    sheets = []
    for repeats, counts, layout in plan:
        placed = (layout.placements if isinstance(layout, PackedSheet)
                  else [_in_box(parts, b) for b in layout.placements])
        kept = keep_counts(placed, counts, _by_part)
        if run_fn is not None and len(kept) < len(placed):
            err, tight, _ = _probe(parts, {i: n for i, n in enumerate(counts) if n},
                                   sheet_w, sheet_h, run_fn=run_fn, separation=separation)
            if err is None and len(tight) == len(kept):
                kept = tight
        sheets.append(_sheet(kept, sheet_w, sheet_h, repeats))
    return sheets


def _in_box(parts, box) -> Placed:
    """The real part placed in a box packer's box: turned a quarter more when
    the box is, its bounding box's corner on the box's."""
    part = parts[box.product_idx]
    rot = (part.orientations[0] + (90.0 if box.rotated else 0.0)) % 360.0
    minx, miny, _, _ = bbox(rotate_translate(part.outer, rot, (0.0, 0.0)))
    return _placed(parts, box.product_idx, rot, (box.x - minx, box.y - miny))


def _placed(parts, index: int, rot: float, t: tuple[float, float]) -> Placed:
    """Part ``index`` turned by ``rot`` degrees and moved by ``t``."""
    part = parts[index]
    return Placed(index, part.part_id, rot, rotate_translate(part.outer, rot, t),
                  [rotate_translate(h, rot, t) for h in part.holes],
                  [rotate_translate(c, rot, t) for c in part.construction])


# Sparrow runs spent looking for a one-program kit on one sheet size; each run
# takes the search time.
_KIT_BUDGET = 4


def _kit(parts, greedy_sheets, sheet_w, sheet_h, *, run_fn,
         separation) -> list[PackedSheet] | None:
    """``core.programs.kit_plan`` with Sparrow: a kit fits when one probe puts
    every piece of it on the sheet; the remainder is packed greedily."""
    def fits_kit(kit):
        demand = {i: n for i, n in enumerate(kit) if n > 0}
        err, kept, _ = _probe(parts, demand, sheet_w, sheet_h, run_fn=run_fn,
                              separation=separation)
        if err is not None or len(kept) < sum(kit):
            return None
        return _sheet(kept, sheet_w, sheet_h)

    def pack_rest(rest):
        pack = greedy_fixed_sheets(
            [replace(p, quantity=q) for p, q in zip(parts, rest)], sheet_w, sheet_h,
            run_fn=run_fn, separation=separation)
        return pack.sheets if pack.ok else None

    return kit_plan([p.quantity for p in parts], greedy_sheets, fits_kit, pack_rest,
                    budget=_KIT_BUDGET)
