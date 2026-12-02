"""Monitor ERP stock value export (Varastoarvo CSV): one row per stocked sheet,
priced per sheet. Each sheet becomes a "material | WxL" price in €/tn, the
unit every other price list uses, so the rest of the app needs no changes.

A price far from the other sheets of the same material (per kg) is left out
and reported, so a typo in Monitor never reaches a quote."""

import csv
import io
import re
import statistics
from dataclasses import dataclass

from core.pricing import THICKNESS_KEY, weight_kg

SECTION = "Monitor"

# Monitor part code (Tuotekoodi) -> word put in front of the material name when
# it is missing, so density and the laser table pick the right family.
_FAMILY_PREFIX = {"4000": "RST", "7000": "Alumiini"}
_METAL_CODES = {"1000", "2000", "3000", "4000", "7000"}

# A sheet is flagged when its €/kg is this many times above or below the
# median of its material (at least _MIN_GROUP sheets) ...
_GROUP_RATIO = 1.5
_MIN_GROUP = 3
# ... or, in a smaller group, this many times off the median of its part code.
_FAMILY_RATIO = 3.0

# "DC01 AmO  1,5 x 1250 x 2500", "EN-AW 5754  3/4,5x1250x2500 kyynellevy"
_NAME = re.compile(
    r"^(?P<grade>.*?)\s*"
    r"(?P<t>\d+(?:[.,]\d+)?)(?:/\d+(?:[.,]\d+)?)?\s*[xX]\s*"
    r"(?P<w>\d+)\s*[xX]\s*(?P<l>\d+)"
    r"(?P<rest>.*)$"
)


@dataclass(frozen=True)
class Sheet:
    part_number: str
    name: str          # Monitor's name, as exported
    code: str          # part code (Tuotekoodi), "" when none
    material: str      # the app's material label
    thickness: str     # "1.5"
    size: str          # "1250x2500"
    price_eur: float   # per sheet
    eur_per_tn: float
    stock: float       # sheets in stock (Saldo)


def parse_monitor_csv(file_bytes: bytes) -> dict:
    """Price data only (the shape every parser returns): ``{"Monitor": rows}``."""
    return parse_monitor_report(file_bytes)["data"]


def parse_monitor_report(file_bytes: bytes) -> dict:
    """``data`` (price rows), ``flagged`` (sheets left out for an odd price) and
    ``skipped`` (rows that are not a priced metal sheet), the last two as
    short lines for the sidebar, and ``stock``: sheets in stock by
    ``stock_key``."""
    sheets, skipped = [], []
    for row in _rows(file_bytes):
        name = row.get("tuotenimi", "").strip()
        if not name:
            continue
        sheet, why = _sheet(row, name)
        if sheet is None:
            skipped.append(f"{name}: {why}")
        else:
            sheets.append(sheet)

    flagged = odd_prices(sheets)
    keep = [s for s in sheets if s not in flagged]
    return {
        "data":    {SECTION: _price_rows(keep)},
        "flagged": [_flag_line(s, flagged[s]) for s in flagged],
        "skipped": skipped,
        "stock":   {stock_key(s.material, s.thickness, s.size): s.stock for s in sheets},
    }


def stock_key(material: str, thickness: str, size: str) -> str:
    """'DC01 AmO | 1.5 | 1250x2500': one sheet's key in the saved stock."""
    return f"{material} | {thickness} | {size}"


# ── CSV ───────────────────────────────────────────────────────────────────────

def _rows(file_bytes: bytes) -> list[dict]:
    """The CSV's rows keyed by lowercased header. Excel in Finland may save
    with ';' and in cp1252, so both are accepted."""
    try:
        text = file_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = file_bytes.decode("cp1252")
    first = text.splitlines()[0] if text else ""
    delimiter = ";" if first.count(";") > first.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    return [{(k or "").strip().lower(): (v or "") for k, v in row.items()} for row in reader]


def _number(text: str) -> float | None:
    """'1 041,41' or '1041.41' -> 1041.41."""
    cleaned = text.replace("\xa0", "").replace(" ", "").replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


# ── One sheet ─────────────────────────────────────────────────────────────────

def _sheet(row: dict, name: str) -> tuple[Sheet | None, str]:
    code = row.get("tuotekoodi", "").strip()
    if code not in _METAL_CODES and not name.upper().startswith("KUPARI"):
        return None, "ei metallilevy"
    m = _NAME.match(name)
    if not m:
        return None, "kokoa ei löydy nimestä"
    price = _number(row.get("hinta", ""))
    if not price or price <= 0:
        return None, "ei hintaa"

    thickness = _thickness_label(m["t"])
    w, l = int(m["w"]), int(m["l"])
    material = material_label(m["grade"], m["rest"], code)
    kg = weight_kg(w * l, float(thickness), material)
    return Sheet(
        part_number=row.get("tuotenumero", "").strip(),
        name=name,
        code=code,
        material=material,
        thickness=thickness,
        size=f"{w}x{l}",
        price_eur=price,
        eur_per_tn=price / kg * 1000,
        stock=_number(row.get("saldo", "")) or 0.0,
    ), ""


def _thickness_label(raw: str) -> str:
    """'1,50' -> '1.5', '3,0' -> '3': the dot form ``build_lookup`` uses."""
    return f"{float(raw.replace(',', '.')):g}"


def material_label(grade: str, rest: str, code: str) -> str:
    """The app's material name for a Monitor sheet: spaces tidied, the two
    spellings of an aluminium grade made one, the family word added when the
    name lacks it, and moved to the front when Monitor puts it elsewhere
    (density and the laser table read it)."""
    words = " ".join(re.sub(r",(\s|$)", r" ", f"{grade} {rest}").split())
    words = re.sub(r"\bEN[\s-]?AW[\s-]?(\d{4})", r"EN AW-\1", words, flags=re.I)
    words = re.sub(r"(\d)(MA[CE])\b", r"\1 \2", words)          # Z275MAC -> Z275 MAC
    words = re.sub(r"\s*\+\s*", " + ", words).strip(" +")
    prefix = _FAMILY_PREFIX.get(code)
    if prefix:                                   # first, even when Monitor puts it last
        rest_words = re.sub(rf"\s*\b{prefix}\b\s*", " ", words, flags=re.I).strip()
        words = f"{prefix} {rest_words}"
    return words


# ── Odd prices ────────────────────────────────────────────────────────────────

def odd_prices(sheets: list[Sheet]) -> dict[Sheet, float]:
    """Sheets whose €/kg is far from the other sheets of the same material,
    each with the typical €/tn it was compared to."""
    by_material: dict[str, list[Sheet]] = {}
    by_code: dict[str, list[Sheet]] = {}
    for s in sheets:
        by_material.setdefault(s.material, []).append(s)
        by_code.setdefault(s.code, []).append(s)

    odd = {}
    for s in sheets:
        group = by_material[s.material]
        if len(group) >= _MIN_GROUP:
            typical, ratio = statistics.median(g.eur_per_tn for g in group), _GROUP_RATIO
        else:
            typical, ratio = statistics.median(g.eur_per_tn for g in by_code[s.code]), _FAMILY_RATIO
        if s.eur_per_tn > typical * ratio or s.eur_per_tn < typical / ratio:
            odd[s] = typical
    return odd


def _flag_line(s: Sheet, typical_ppt: float) -> str:
    return (f"{s.part_number} {s.material} {s.thickness} x {s.size}: "
            f"{s.price_eur:.2f} € ({s.eur_per_tn / 1000:.2f} €/kg, "
            f"muut ~{typical_ppt / 1000:.2f} €/kg)")


# ── Price rows ────────────────────────────────────────────────────────────────

def _price_rows(sheets: list[Sheet]) -> list[dict]:
    """One row per thickness, a column per "material | size", in €/tn. Two
    sheets with the same material, thickness and size keep the first."""
    rows: dict[str, dict] = {}
    for s in sheets:
        row = rows.setdefault(s.thickness, {THICKNESS_KEY: s.thickness})
        row.setdefault(f"{s.material} | {s.size}", s.eur_per_tn)
    return [rows[t] for t in sorted(rows, key=float)]
