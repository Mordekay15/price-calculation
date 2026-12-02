"""The customer quote, pure (no Streamlit): its lines (a price per
batch size for every part) and the clean DXFs for production made from it."""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field

from core.batches import BatchPrice


@dataclass(frozen=True)
class QuoteLine:
    """One part on the quote and its price at each batch size; or one
    assembly (``is_assembly``), with its prices ``core.assemblies.AssemblyPrice``."""

    name: str
    material: str = ""
    thickness: str = ""
    prices: tuple[BatchPrice, ...] = ()
    is_assembly: bool = False


def quote_totals(lines: list[QuoteLine], n_sizes: int) -> list[float | None]:
    """The quote's total (€, VAT 0 %) at each of ``n_sizes`` batch sizes; None
    where any line is unpriced."""
    totals = [[line.prices[i].total for line in lines] for i in range(n_sizes)]
    return [None if any(t is None for t in row) else sum(row) for row in totals]


def fmt_eur(value: float | None) -> str:
    """``1 234,56 €`` in the Finnish way; "" when unpriced."""
    if value is None:
        return ""
    return f"{value:,.2f} €".replace(",", " ").replace(".", ",")


# ── Clean DXFs for production ─────────────────────────────────────────────────

DEFAULT_DXF_NAME = "{part}_{material}_{thickness}mm"


@dataclass(frozen=True)
class CleanPart:
    """One part's cut geometry in mm: the outline, its holes, open cuts and
    (optional) markings such as bend lines."""

    part: str
    material: str
    thickness: str
    outline: list
    holes: list = field(default_factory=list)
    open_lines: list = field(default_factory=list)
    markings: list = field(default_factory=list)


def dxf_file_name(template: str, part: CleanPart, index: int) -> str:
    """The file name from the template: ``{part}``, ``{material}``,
    ``{thickness}`` and ``{index}``; unsafe characters become ``_``."""
    raw = (template or DEFAULT_DXF_NAME)
    for k, v in (("part", re.sub(r"\.(dxf|dwg)$", "", part.part, flags=re.I)),
                 ("material", part.material), ("thickness", part.thickness),
                 ("index", str(index))):
        raw = raw.replace("{" + k + "}", v or "")
    name = re.sub(r"[^\w.\-+]+", "_", raw).strip("_.") or f"osa_{index}"
    return name + ".dxf"


def clean_dxf(part: CleanPart, *, markings: bool = False) -> bytes:
    """One part as a clean DXF (R2010, mm): the outline and holes as closed
    polylines on layer ``CUT``, open cuts on ``CUT`` too, and the markings on
    ``MARKING`` when asked for. Nothing else: no frame, texts or dimensions."""
    import ezdxf

    doc = ezdxf.new("R2010", units=4)   # 4 = mm
    doc.layers.add("CUT", color=7)
    doc.layers.add("MARKING", color=3)
    msp = doc.modelspace()
    for loop in (part.outline, *part.holes):
        msp.add_lwpolyline([tuple(p) for p in loop], close=True, dxfattribs={"layer": "CUT"})
    for line in part.open_lines:
        msp.add_lwpolyline([tuple(p) for p in line], dxfattribs={"layer": "CUT"})
    if markings:
        for line in part.markings:
            msp.add_lwpolyline([tuple(p) for p in line], dxfattribs={"layer": "MARKING"})
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode("utf-8")


def clean_dxf_zip(parts: list[CleanPart], template: str = DEFAULT_DXF_NAME, *,
                  markings: bool = False) -> bytes:
    """Every part's clean DXF in one ZIP; repeated names get ``_2``, ``_3``…"""
    buf = io.BytesIO()
    used: dict[str, int] = {}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, part in enumerate(parts, start=1):
            name = dxf_file_name(template, part, i)
            n = used.get(name, 0) + 1
            used[name] = n
            if n > 1:
                name = name[:-4] + f"_{n}.dxf"
            zf.writestr(name, clean_dxf(part, markings=markings))
    return buf.getvalue()
