"""Sheet-usage costing, pure (no Streamlit): for one group of pieces that share
a material and thickness, price every sheet size. The nesting is passed in as
``pack(sheet_w, sheet_h) -> list[Packing]`` (``rect_nesting`` or ``sparrow``):
one Packing per plan worth pricing (see ``core.programs``). A packer may also
pass ``mix``: a plan cut from several sheet sizes (see ``compute_options``)."""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace

from core.model import Product
from core.pricing import get_sizes_for_material, parse_thickness_mm, weight_kg


@dataclass(frozen=True)
class EdgeGaps:
    """Strips along a sheet's edges where no part is placed, in mm.

    The sheet lies long side horizontal: ``top`` and ``bottom`` are its long
    edges, ``left`` and ``right`` its short ones.
    """

    top: int = 0
    bottom: int = 0
    left: int = 0
    right: int = 0


@dataclass
class Packing:
    """How one sheet size was packed, as reported by a packer.

    ``sheets`` holds one entry per distinct layout (a program), each with the
    ``count`` of sheets cut from it. ``draw_w × draw_h`` is the sheet laid long
    side horizontal. Parts may use the ``eff_w × eff_h`` area whose top-left
    corner is at ``(x0, y0)`` (see ``usable_area``); placements are relative to
    that corner. ``failed`` counts pieces that did not fit.
    """

    sheets: list
    sheets_needed: int
    eff_w: int
    eff_h: int
    draw_w: int
    draw_h: int
    failed: int = 0
    reason: str = ""
    x0: int = 0
    y0: int = 0

    @property
    def programs(self) -> int:
        """Distinct sheet layouts: the programs the designer makes."""
        return len(self.sheets)


@dataclass
class SheetOption:
    """One priced sheet size. When ``failed`` > 0 the pieces did not fit and
    only the size, prices, packing and reason are set."""

    sw: int
    sh: int
    base_ppt: float                 # list price, €/tn
    adjusted_ppt: float             # with the margin, €/tn
    packing: Packing
    sheet_weight_kg: float = 0.0    # one sheet
    sheets_needed: int = 0
    total_eur: float = 0.0
    bill_rate_ppt: float = 0.0      # €/tn against piece weight (see compute_options)
    utilization: float = 0.0
    failed: int = 0
    reason: str = ""
    # A plan cut from several sizes: one priced option per size, in order;
    # this option holds their totals (``sw``, ``sh`` and ``packing`` are the
    # first size's).
    mix: list[SheetOption] = field(default_factory=list)
    # The last sheet, charged only in part (see ``last_sheet``): the layout
    # in ``packing.sheets`` it is, the share of it the parts need and the
    # share charged (1.0: the whole sheet).
    partial_index: int | None = None
    min_share: float = 1.0
    last_share: float = 1.0
    # Needs more sheets of a size than are in stock (see ``compute_options``).
    short: bool = False

    @property
    def ok(self) -> bool:
        return self.failed == 0

    @property
    def sheet_kg(self) -> float:
        if self.mix:
            return sum(o.sheet_kg for o in self.mix)
        return self.sheet_weight_kg * self.sheets_charged

    @property
    def base_sheet_eur(self) -> float:
        """One sheet at its list price (a Monitor sheet price, or a price
        list's €/tn × the sheet's weight)."""
        return self.base_ppt * self.sheet_weight_kg / 1000

    @property
    def sheet_price_eur(self) -> float:
        """One sheet with the margin: what each sheet bought is charged at."""
        return self.adjusted_ppt * self.sheet_weight_kg / 1000

    @property
    def sheets_charged(self) -> float:
        """Sheets paid for: the last one only in its ``last_share``."""
        if self.mix:
            return sum(o.sheets_charged for o in self.mix)
        return self.sheets_needed - 1 + self.last_share if self.sheets_needed else 0.0

    @property
    def programs(self) -> int:
        if self.mix:
            return sum(o.programs for o in self.mix)
        return self.packing.programs


@dataclass
class GroupCost:
    options: list[SheetOption]
    n_pieces: int
    pieces_kg: float                # real weight of every piece in the group
    part_area_mm2: float = 0.0      # their real area, for ``reprice``


def parse_size(size_str: str) -> list[tuple[int, int]]:
    """Convert a sheet-size label into concrete (width_mm, height_mm) tuples.

    Examples:
        "1000x2000"               -> [(1000, 2000)]
        "1250x2500/1500x3000"     -> [(1250, 2500), (1500, 3000)]
    """
    out: list[tuple[int, int]] = []
    for part in (size_str or "").split("/"):
        try:
            w_str, h_str = part.lower().split("x")
            out.append((int(w_str.strip()), int(h_str.strip())))
        except (ValueError, IndexError):
            continue
    return out


def usable_area(sw: int, sh: int, gaps: EdgeGaps) -> tuple[int, int, int, int]:
    """The sheet laid long side horizontal, less its edge gaps: ``(x0, y0, w,
    h)`` of the area parts may use, measured from the top-left corner."""
    long_side, short_side = max(sw, sh), min(sw, sh)
    w = max(0, long_side - gaps.left - gaps.right)
    h = max(0, short_side - gaps.top - gaps.bottom)
    return gaps.left, gaps.top, w, h


def utilization(part_area_mm2: float, sheet_w: float, sheet_h: float, n_sheets: int = 1) -> float:
    """Share of the bought sheet area that ends up as parts (Käyttöaste).

    ``part_area_mm2`` is the real part area — without the cut gap, and with the
    holes removed for DXF parts. The edge gaps count as sheet area, because
    they are paid for. Every utilisation figure in the app uses this one formula.
    """
    total = sheet_w * sheet_h * n_sheets
    return part_area_mm2 / total if total else 0.0


def too_big(parts, sheet_w: float, sheet_h: float, tol: float = 0.0) -> str:
    """Why parts don't fit a ``sheet_w`` × ``sheet_h`` usable area, as the
    sheet-size table shows it: ``ITM-072558 (3059 mm) ei mahdu``. ``parts`` are
    ``(name, w, h)`` or ``(name, w, h, turns)``: a part fits as is or, unless
    ``turns`` is False (its nesting angle is fixed), turned a quarter. Names
    the length when that is what's too long, else both sides. "" when every
    part fits."""
    long_cap, short_cap = max(sheet_w, sheet_h) + tol, min(sheet_w, sheet_h) + tol
    out = []
    for name, w, h, *turns in parts:
        if turns and not turns[0]:
            if w > sheet_w + tol or h > sheet_h + tol:
                out.append(f"{name} ({w:.0f} × {h:.0f} mm)")
            continue
        long_side, short_side = max(w, h), min(w, h)
        if long_side > long_cap:
            out.append(f"{name} ({long_side:.0f} mm)")
        elif short_side > short_cap:
            out.append(f"{name} ({long_side:.0f} × {short_side:.0f} mm)")
    return ", ".join(out) + " ei mahdu" if out else ""


SHARE_STEP = 0.25   # the last sheet is charged in quarters


def sheet_extent(sheet, packing: Packing) -> float:
    """How far one sheet's parts reach along its long side, in mm from its
    edge: Sparrow's shapes (``outer``) or the rectangle packer's boxes."""
    ends = [max(x for x, _ in pl.outer) if hasattr(pl, "outer") else pl.x + pl.w
            for pl in sheet.placements]
    return packing.x0 + max(ends) if ends else 0.0


def last_sheet(packing: Packing) -> tuple[int, float] | None:
    """The sheet that can be charged only in part, and the share of it its
    parts need: of the layouts cut once, the one whose parts reach least far
    along the sheet (the packers fill a sheet from one end, so the rest is a
    remnant that goes back to stock). None when every layout is cut more
    than once."""
    once = [(sheet_extent(s, packing) / packing.draw_w, i)
            for i, s in enumerate(packing.sheets) if s.count == 1 and s.placements]
    if not once or packing.draw_w <= 0:
        return None
    share, i = min(once)
    return i, min(share, 1.0)


def step_share(share: float) -> float:
    """``share`` rounded up to the next ``SHARE_STEP``."""
    return min(1.0, math.ceil(share / SHARE_STEP - 1e-9) * SHARE_STEP) or SHARE_STEP


def with_last_share(option: SheetOption, share: float | None) -> SheetOption:
    """``option`` with its last sheet charged at ``share`` (None: the next
    step up from what its parts need), never less than they need. The total,
    the rate against the pieces and the utilisation follow."""
    if not option.ok or option.mix or option.partial_index is None:
        return option
    share = min(1.0, max(option.min_share, step_share(option.min_share)
                         if share is None else share))
    new = replace(option, last_share=share)
    if option.sheet_kg > 0:
        factor = new.sheet_kg / option.sheet_kg
        new.total_eur = option.total_eur * factor
        new.bill_rate_ppt = option.bill_rate_ppt * factor
        new.utilization = option.utilization / factor
    return new


def fmt_m(mm: int) -> str:
    """Format a mm value as metres: 1000 -> '1.0', 1250 -> '1.25', 1500 -> '1.5'."""
    s = f"{mm / 1000:.2f}".rstrip("0")
    return s + "0" if s.endswith(".") else s


def compute_options(
    lookup: dict,
    material: str,
    thickness: str,
    thickness_mm: float,
    *,
    n_pieces: int,
    part_area_mm2: float,
    pack,
    margin_pct: float = 0.0,
    on_progress=None,
    mix=None,
    workers: int = 1,
    stock: dict[tuple[int, int], float] | None = None,
) -> GroupCost | None:
    """Price every sheet size of one material + thickness; None when there are
    no pieces or no priced size.

    ``part_area_mm2`` is the total real part area of the group (see
    ``utilization``); the piece weight the sheet cost is spread over is derived
    from it, as ``piece_costs`` does, so the two totals reconcile.
    ``on_progress``, if given, is called as ``on_progress("size", index=i,
    count=n, w=sw, h=sh)`` before each sheet size is packed. A size packed
    with more than one plan gives one option per plan.

    ``mix(prices)``, if given, is called once every size is packed, with the
    price of one sheet of each size (€, margin included; in the order the sizes
    were packed). It returns a plan cut from several sizes as ``[(size index,
    Packing, real part area on its sheets)]``, or None; that plan is one more
    option, last.

    ``workers`` sizes are packed at once (threads: worth it when ``pack``
    waits on a solver process, as Sparrow's does); the options keep the
    sizes' order either way. ``on_progress("size_done", ...)`` follows each,
    and ``on_progress("mix")`` comes before the plan over several sizes.

    ``stock`` (sheets in stock by size, Monitor's) marks an option that needs
    more sheets of a size than there are as ``short`` (``cheapest_index``
    then passes it over), and caps each size in the mixed plan
    (``mix(prices, limits)``), so the sheets a size lacks come from the others.
    """
    candidates = size_prices(lookup, material, thickness)
    if n_pieces <= 0 or not candidates:
        return None

    pieces_kg = weight_kg(part_area_mm2, thickness_mm, material)

    def priced(sw, sh, price_per_tonne, packing, area=part_area_mm2,
               partial=True) -> SheetOption:
        option = SheetOption(sw, sh, price_per_tonne, 0.0, packing,
                             failed=packing.failed, reason=packing.reason)
        if option.ok:
            option.sheets_needed = packing.sheets_needed
            option.utilization = utilization(area, sw, sh, packing.sheets_needed)
            last = last_sheet(packing) if partial else None
            if last is not None:
                option.partial_index, option.min_share = last
        option = _price(option, price_per_tonne, margin_pct, thickness_mm, material, pieces_kg)
        return with_last_share(option, None)

    def pack_size(index: int) -> list[Packing]:
        sw, sh, _ = candidates[index]
        info = dict(index=index, count=len(candidates), w=sw, h=sh)
        if on_progress is not None:
            on_progress("size", **info)
        packings = pack(sw, sh)
        if on_progress is not None:
            on_progress("size_done", **info)
        return packings

    indices = range(len(candidates))
    if workers > 1 and len(candidates) > 1:
        pool = ThreadPoolExecutor(max_workers=min(workers, len(candidates)))
        try:
            packed = list(pool.map(pack_size, indices))
        finally:                        # on an error, the sizes not started are dropped
            pool.shutdown(cancel_futures=True)
    else:
        packed = [pack_size(i) for i in indices]
    options = [priced(sw, sh, price_per_tonne, packing)
               for (sw, sh, price_per_tonne), packings in zip(candidates, packed)
               for packing in packings]

    if mix is not None:
        if on_progress is not None:
            on_progress("mix")
        prices = [sheet_eur(sw, sh, ppt, thickness_mm, material, margin_pct)
                  for sw, sh, ppt in candidates]
        if stock:
            plan = mix(prices, [int(stock[(sw, sh)] + 1e-9) if (sw, sh) in stock else None
                                for sw, sh, _ in candidates])
        else:
            plan = mix(prices)
        if plan:
            # Whole sheets only: a plan of several sizes would leave a remnant of each.
            parts = [priced(*candidates[i], packing, area, partial=False)
                     for i, packing, area in plan]
            options.append(_mixed(parts, part_area_mm2, pieces_kg))
    if stock:
        for o in options:
            o.short = short_of_stock(o, stock) != []
    return GroupCost(options, n_pieces, pieces_kg, part_area_mm2)


def short_of_stock(option: SheetOption, stock: dict) -> list[SheetOption]:
    """The sizes of ``option`` that need more than Monitor has in stock.
    Monitor counts a partly used sheet as its share (128.56 kpl: 128 sheets
    and a piece), as the app charges the last sheet: so a last sheet charged
    in part (``sheets_charged``, e.g. 128.5) may come from that piece."""
    return [m for m in (option.mix or [option])
            if m.ok and (m.sw, m.sh) in stock
            and m.sheets_charged > stock[(m.sw, m.sh)] + 1e-9]


def size_prices(lookup: dict, material: str, thickness: str) -> list[tuple[int, int, float]]:
    """Each priced sheet size of a material and thickness: ``(w, h, €/tn)``."""
    out: list[tuple[int, int, float]] = []
    for size_label in get_sizes_for_material(lookup, material):
        price = lookup.get((thickness, f"{material} | {size_label}"))
        if price is None:
            continue
        for w_mm, h_mm in parse_size(size_label):
            out.append((w_mm, h_mm, price))
    return out


def price_by_size(lookup: dict, material: str, thickness: str) -> dict[tuple[int, int], float]:
    """``size_prices`` as ``{(w, h): €/tn}``."""
    return {(w, h): p for w, h, p in size_prices(lookup, material, thickness)}


def sheet_eur(sw: int, sh: int, price_per_tonne: float, thickness_mm: float,
              material: str, margin_pct: float) -> float:
    """What one sheet costs, the margin included."""
    return (weight_kg(sw * sh, thickness_mm, material) * price_per_tonne
            * (1 + margin_pct / 100) / 1000)


def _price(option: SheetOption, base_ppt: float, margin_pct: float, thickness_mm: float,
           material: str, pieces_kg: float) -> SheetOption:
    """``option`` (its sheets already counted) priced per sheet: the sheets
    charged × one sheet's price with the margin. Prices are stored per tonne
    (``base_ppt``) so every price list shares one lookup; a sheet's price is
    that × its weight, which for a Monitor sheet is Monitor's own price. Its
    ``bill_rate_ppt`` spreads the total over the pieces by weight, so the
    pieces summary adds up to the sheet total."""
    option.base_ppt = base_ppt
    option.adjusted_ppt = base_ppt * (1 + margin_pct / 100)
    if option.ok:
        option.sheet_weight_kg = weight_kg(option.sw * option.sh, thickness_mm, material)
        option.total_eur = option.sheet_price_eur * option.sheets_charged
        option.bill_rate_ppt = (option.adjusted_ppt * (option.sheet_kg / pieces_kg)
                                if pieces_kg else option.adjusted_ppt)
    return option


def scales_evenly(old: dict, new: dict) -> bool:
    """True when ``new`` is ``old`` times one factor, size for size (each a
    ``{size: price of one sheet}``). Then every plan keeps its rank — the
    cheapest stays the cheapest — and a result only needs ``reprice``."""
    if set(old) != set(new) or not old:
        return False
    ratios = [new[k] / old[k] for k in old if old[k]]
    return (len(ratios) == len(old)
            and max(ratios) - min(ratios) <= 1e-9 * max(abs(r) for r in ratios))


def reprice(result: GroupCost, *, material: str, thickness_mm: float,
            base_ppt: dict[tuple[int, int], float], margin_pct: float) -> GroupCost:
    """``result`` priced again — another margin, thickness, material or €/tn
    (``base_ppt``: €/tn by sheet size) — as ``compute_options`` prices it; the
    plans, sheets and utilisation stay. Only right when the prices scale
    evenly (``scales_evenly``): otherwise a different plan may be cheapest."""
    pieces_kg = weight_kg(result.part_area_mm2, thickness_mm, material)

    def priced(o: SheetOption) -> SheetOption:
        return _price(replace(o), base_ppt.get((o.sw, o.sh), o.base_ppt), margin_pct,
                      thickness_mm, material, pieces_kg)

    options = [replace(_mixed([priced(m) for m in o.mix], result.part_area_mm2, pieces_kg),
                       short=o.short)
               if o.mix else priced(o) for o in result.options]
    return replace(result, options=options, pieces_kg=pieces_kg)


def _mixed(parts: list[SheetOption], part_area_mm2: float, pieces_kg: float) -> SheetOption:
    """One option for a plan cut from several sizes: their totals; its €/tn are
    the averages over the sheet weight bought."""
    kg = sum(o.sheet_kg for o in parts)
    total = sum(o.total_eur for o in parts)
    first = parts[0]
    option = SheetOption(
        first.sw, first.sh,
        sum(o.base_ppt * o.sheet_kg for o in parts) / kg if kg else first.base_ppt,
        total * 1000 / kg if kg else first.adjusted_ppt,
        first.packing, mix=parts,
    )
    option.sheets_needed = sum(o.sheets_needed for o in parts)
    option.total_eur = total
    area = sum(o.sw * o.sh * o.sheets_charged for o in parts)
    option.utilization = part_area_mm2 / area if area else 0.0
    option.bill_rate_ppt = total * 1000 / pieces_kg if pieces_kg else option.adjusted_ppt
    return option


def cheapest_index(options: list[SheetOption]) -> int | None:
    """Index of the cheapest fully-fitting option within the stock (any, when
    none is); on a tie the one with fewer programs, then the better
    utilisation."""
    valid = [i for i, o in enumerate(options) if o.ok]
    if not valid:
        return None
    return min(valid, key=lambda i: (options[i].short, options[i].total_eur, options[i].programs,
                                     -options[i].utilization))


# ── Products: grouping and per-piece cost ─────────────────────────────────────

def product_label(product: Product) -> str:
    """A product as the layout legend and messages name it: its name, or its
    running number (``Tuote #3``) when it has none."""
    return product.name or f"Tuote #{product.index + 1}"


def is_ready(prod: Product) -> bool:
    """A product can be priced once it has a material, thickness and size."""
    return bool(prod.material and prod.thickness
                and prod.width > 0 and prod.height > 0)


def group_products(products: list[Product], nest_mode: str) -> dict[tuple, list[Product]]:
    """Group ready products by ``(material, thickness)``.

    In "separate" mode the product id joins the key, so each product is nested
    on its own sheets. Each grouped product gets ``index`` — its position
    in ``products`` — which picks its colour and ``#N`` label in the layout.
    """
    groups: dict[tuple, list[Product]] = {}
    for i, prod in enumerate(products):
        if not is_ready(prod):
            continue
        key = (prod.material, prod.thickness)
        if nest_mode == "separate":
            key += (prod.id,)
        groups.setdefault(key, []).append(replace(prod, index=i))
    return groups


@dataclass
class PieceCost:
    """Weight and cost of one product's pieces. ``ppt`` is the €/tn the pieces
    are billed at (a group's ``bill_rate_ppt``), None while unpriced."""

    index: int                      # position in the products list
    product: Product
    kg: float                       # one piece
    ppt: float | None

    @property
    def batch_kg(self) -> float:
        return self.kg * self.product.qty

    @property
    def eur(self) -> float | None:
        return self.kg * (self.ppt / 1000) if self.ppt else None

    @property
    def batch_eur(self) -> float | None:
        return self.batch_kg * (self.ppt / 1000) if self.ppt else None


def piece_costs(
    products: list[Product],
    prices: dict[str, float],
    areas_mm2: dict[str, float] | None = None,
) -> list[PieceCost]:
    """Per-product piece weight and cost, skipping products without a size or
    thickness. ``prices`` maps a product id to its €/tn; ``areas_mm2`` its real
    area (holes removed) — rectangles without an entry use width × height."""
    areas_mm2 = areas_mm2 or {}
    out = []
    for i, prod in enumerate(products):
        if prod.width <= 0 or prod.height <= 0:
            continue
        thickness_mm = parse_thickness_mm(prod.thickness)
        if thickness_mm is None:
            continue
        area = areas_mm2.get(prod.id, prod.width * prod.height)
        out.append(PieceCost(i, prod, weight_kg(area, thickness_mm, prod.material),
                             prices.get(prod.id)))
    return out
