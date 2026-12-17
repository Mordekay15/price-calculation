"""Reading materials from drawings and proposing catalogue materials, pure
(no Streamlit).

1. ``extract_hints`` finds material grades and thicknesses in a text: a PDF
   title block (its Material field, ``material_field``, wins) or the DXF's
   notes.
2. ``propose`` turns each part's hints into one proposal: a catalogue
   material from the price lists and one of its thicknesses, the grade
   matched to the catalogue names. Hints that disagree (the PDF says 2.5 mm, the
   STEP model 2 mm) are flagged as a conflict to check.

Nothing is written to the parts here: the page fills in the proposals that
have nothing to check.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from core.pricing import parse_thickness_mm

# ── Hints from text ───────────────────────────────────────────────────────────

# family: the catalogue word(s) it maps to; grade: what tells it apart.
_GRADES: list[tuple[re.Pattern, str, str]] = [
    (re.compile(r"\b(?:1\.4404|1\.4401|aisi\s*316l?|316l)\b", re.I), "HST", "316"),
    (re.compile(r"\b(?:1\.4301|1\.4307|aisi\s*304l?|304l)\b", re.I), "RST", "304"),
    (re.compile(r"\b1\.4016\b", re.I), "RST", "1.4016"),
    (re.compile(r"\b1\.4509\b", re.I), "RST", "1.4509"),
    (re.compile(r"\b(?:haponkest\w*|acid[- ]?proof)\b", re.I), "HST", ""),
    (re.compile(r"\b(?:rst|ruostumato\w*|stainless(?:\s+steel)?|inox)\b", re.I), "RST", ""),
    (re.compile(r"\bhst\b", re.I), "HST", ""),
    (re.compile(r"\ben\s*aw[- ]?(5754|5083|6082|6060|1050)\b", re.I), "ALUMIINI", r"\1"),
    (re.compile(r"\b(?:alumiini\w*|alumin(?:i)?um|alu)\b", re.I), "ALUMIINI", ""),
    (re.compile(r"\b(?:kupari|copper|cu-?etp)\b", re.I), "KUPARI", ""),
    (re.compile(r"\b(?:messinki|brass)\b", re.I), "MESSINKI", ""),
    # The grade may run into the standard, "S355MCEN10149-2", when a PDF's
    # text comes out without spaces.
    (re.compile(r"\bs\s?(235|275|355|420|460|500|650|700)\s?(mc|jr|j0|j2|j2\+n|ml|n)?(?!\d)", re.I),
     "S", r"S\1"),
    # Hot-dip galvanised: DX51D+Z275, HDG, kuumasinkitty, KU-SI. The grade is
    # the zinc coating (Z275) when one is given.
    (re.compile(r"\bdx5[1-4]d(?:\s*\+\s*(z\s?\d{2,3}))?", re.I), "SINK", r"\1"),
    (re.compile(r"\b(?:hdg|hot[- ]?dip(?:ped)?(?:\s+galvani[sz]ed)?|galvani[sz]ed|"
                r"kuumasinki\w*|sinkit\w*|sendzimir|ku-?si)\b", re.I), "SINK", ""),
    (re.compile(r"\b(dc0[1-6]|dd1[1-4])\b", re.I), "KY", r"\1"),
]

# A bare grade number (304, 316, 1050, 5754…) is also a common dimension
# ("304 mm", "L=1050"). It names a material only in the drawing's Material
# field, or on a line that already says what kind of metal it is
# ("Stainless steel 304", "Alu 5754"); the grade then refines that family.
_BARE_GRADES: list[tuple[re.Pattern, str, str]] = [
    (re.compile(r"(?<![\d.])316(?!\d|[.,]\d)"), "HST", "316"),
    (re.compile(r"(?<![\d.])304(?!\d|[.,]\d)"), "RST", "304"),
    (re.compile(r"(?<![\d.])(5754|5083|6082|6060|1050)(?!\d|[.,]\d)"), "ALUMIINI", r"\1"),
]
# The families a bare grade may refine on a line, and the words that say so.
_BARE_CONTEXT = {"RST": ("RST", "HST"), "HST": ("RST", "HST"), "ALUMIINI": ("ALUMIINI",)}

_THICKNESS = [
    re.compile(r"\b(?:t|s|thk|thickness|paksuus|vahvuus|pl)\s*[=:]?\s*(\d+(?:[.,]\d+)?)\s*(?:mm)?",
               re.I),
    re.compile(r"(\d+(?:[.,]\d+)?)\s*mm\b", re.I),
]


_COATING = re.compile(r"\b(z\d{2,3})\b", re.I)


@dataclass(frozen=True)
class Hint:
    """A material or thickness found in one source. ``family`` is ``S``
    (structural steel), ``KY`` (cold-rolled), ``SINK`` (hot-dip galvanised),
    ``RST``, ``HST``, ``ALUMIINI``,
    ``KUPARI`` or ``MESSINKI``; ``grade`` its grade (``S355``, ``304``…)."""

    source: str                       # e.g. "100325.pdf, s. 1", "Tarjouspyyntö"
    raw: str                          # the text it was read from
    family: str | None = None
    grade: str = ""
    thickness_mm: float | None = None
    field: bool = False               # read from a drawing's Material field


def extract_hints(text: str, source: str, *, field: bool = False) -> list[Hint]:
    """The material hints in ``text``, line by line: one hint per line that
    names a grade or a thickness (a thickness alone is kept too). ``field``:
    the text is a drawing's Material field, so a bare grade number such as
    "304" names the material (elsewhere it does so only next to a material
    word, see ``_BARE_GRADES``)."""
    hints = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        family, grade = None, ""
        for pattern, fam, grade_tpl in _GRADES:
            m = pattern.search(line)
            if m:
                family = fam
                grade = m.expand(grade_tpl).upper().replace(" ", "") if grade_tpl else ""
                if family == "SINK" and not grade:
                    coat = _COATING.search(line)
                    grade = coat.group(1).upper() if coat else ""
                break
        if not grade and (field or family in _BARE_CONTEXT):
            for pattern, fam, grade_tpl in _BARE_GRADES:
                m = pattern.search(line)
                if m and (field and family is None or family in _BARE_CONTEXT.get(fam, ())):
                    family, grade = fam, m.expand(grade_tpl)
                    break
        thickness = _thickness(line)
        # A bare "2 mm" with no material word is too common (dimensions):
        # keep a thickness only with a grade or a thickness keyword.
        if thickness is not None and family is None and not _THICKNESS[0].search(line):
            thickness = None
        if family or thickness is not None:
            hints.append(Hint(source, line[:120], family, grade, thickness, field))
    return hints


def _thickness(line: str) -> float | None:
    """The first sheet-thickness-sized value after a keyword (or before
    "mm"): ``S355MC PL3x520x400`` is 3, not the 355 of "S355"."""
    for pattern in _THICKNESS:
        for m in pattern.finditer(line):
            value = float(m.group(1).replace(",", "."))
            if 0.3 <= value <= 60:
                return value
    return None


# The title block's material field: "Material:", "Materiaali", "Werkstoff".
_MATERIAL_LABEL = re.compile(r"^(?:material|materiaali|materiaal|werkstoff|matl|mat)\.?(?::(.*))?$",
                             re.I)


def material_field(words: list[dict]) -> str:
    """The text in a drawing's Material field, "" when there is none.
    ``words`` are pdfplumber words (``text``, ``x0``, ``x1``, ``top``,
    ``bottom``). The value is right of the label on its row (or run into it,
    ``Material:HDG``), or else on the first row under it, up to the next
    label (a word ending in ":") of the label's row: in ``Material:
    Dimensions:`` over ``S355MC PL3x520x400`` the material is S355MC."""
    for label in words:
        m = _MATERIAL_LABEL.match(label["text"])
        if not m:
            continue
        glued = m.group(1) or ""          # "Material:HDG", the value run into the label
        height = max(label["bottom"] - label["top"], 4.0)

        def same_row(w, ref=label):
            return abs(w["top"] - ref["top"]) <= height * 0.6

        ends = [w["x0"] for w in words if w is not label and same_row(w)
                and w["x0"] > label["x1"] and w["text"].endswith(":")]
        end = min(ends, default=float("inf"))
        right = [w for w in words if w is not label and same_row(w)
                 and label["x1"] <= w["x0"] < end]
        if right or glued:
            return " ".join([glued, *(w["text"] for w in sorted(right, key=lambda w: w["x0"]))]
                            ).strip()
        below = [w for w in words if label["bottom"] < w["top"] <= label["bottom"] + 4 * height
                 and label["x0"] - 3 <= w["x0"] < end]
        if below:
            first = min(below, key=lambda w: w["top"])
            row = [w for w in below if same_row(w, first)]
            return " ".join(w["text"] for w in sorted(row, key=lambda w: w["x0"]))
    return ""


@dataclass(frozen=True)
class PdfPage:
    """One page of a PDF as the PDF reader reads it: its text, its words
    (pdfplumber's ``extract_words``: ``text``, ``x0``, ``x1``, ``top``,
    ``bottom``) and its size in points. What a reviewer struck out in a PDF
    viewer is left out, and what they wrote on it is read with the text."""

    number: int                     # from 1
    text: str                       # its notes (see ``notes``) at the end
    words: list[dict]
    width: float = 0.0
    height: float = 0.0
    notes: tuple[str, ...] = ()     # text notes a reviewer added in a PDF viewer


def pdf_pages(data: bytes, max_pages: int = 3) -> list[PdfPage]:
    """A PDF's first pages, read once; [] when unreadable. Only the text is
    read: a drawing's lines and curves (often tens of thousands on a page)
    are skipped (``_text_only``), and take most of the time otherwise."""
    import io

    import pdfplumber

    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            out = []
            for i, page in enumerate(pdf.pages[:max_pages]):
                _text_only(page)
                notes, marks = _comments(page)
                gone = _struck_out(page, marks) if marks else set()
                read = page.filter(lambda o: _char_key(o) not in gone) if gone else page
                text = "\n".join([read.extract_text() or "", *notes])
                out.append(PdfPage(i + 1, text, read.extract_words(),
                                   float(page.width), float(page.height), tuple(notes)))
            return out
    except Exception:  # noqa: BLE001 - any unreadable PDF just gives nothing
        return []


def _comments(page) -> tuple[list[str], list]:
    """What a reviewer added in a PDF viewer: its text notes (FreeText), and
    the marks that strike text out: the strokes drawn by hand (Ink, as
    ``[(x, top), …]``) and the StrikeOut boxes (``(x0, top, x1, bottom)``)."""
    notes, marks = [], []
    height = float(page.height)
    for a in page.annots or []:
        kind = str(a.get("data", {}).get("Subtype", "")).strip("/'\"")
        if kind == "FreeText" and (a.get("contents") or "").strip():
            notes.append(a["contents"].strip())
        elif kind == "Ink":
            for s in a["data"].get("InkList") or []:
                marks.append(_dense([(float(x), height - float(y)) for x, y in zip(s[0::2], s[1::2])]))
        elif kind == "StrikeOut":
            q = [float(v) for v in a["data"].get("QuadPoints") or []]
            for k in range(0, len(q) - 7, 8):
                xs, ys = q[k:k + 8:2], [height - y for y in q[k + 1:k + 8:2]]
                marks.append((min(xs), min(ys), max(xs), max(ys)))
    return notes, marks


def _dense(points: list, step: float = 0.5) -> list:
    """A stroke with points at most ``step`` apart: a viewer may save a
    straight line as its two ends only."""
    out = points[:1]
    for (xa, ya), (xb, yb) in zip(points, points[1:]):
        n = max(1, int(((xb - xa) ** 2 + (yb - ya) ** 2) ** 0.5 / step))
        out += [(xa + (xb - xa) * i / n, ya + (yb - ya) * i / n) for i in range(1, n + 1)]
    return out


def _hit(c: dict, marks: list) -> bool:
    """Whether a mark crosses a letter: a hand-drawn stroke through its
    middle (a circle around a word passes outside it), or a StrikeOut box."""
    x0, x1, top, bottom = c["x0"], c["x1"], c["top"], c["bottom"]
    lo, hi = top + 0.2 * (bottom - top), bottom - 0.2 * (bottom - top)
    for m in marks:
        if isinstance(m, tuple):
            if m[0] < x1 and x0 < m[2] and m[1] < hi and lo < m[3]:
                return True
        elif any(x0 <= x <= x1 and lo <= y <= hi for x, y in m):
            return True
    return False


def _char_key(c: dict) -> tuple:
    return (c.get("text"), round(c.get("x0", 0), 2), round(c.get("top", 0), 2))


def _struck_out(page, marks: list) -> set[tuple]:
    """The letters struck out (``_char_key``), whole words: a hand-drawn line
    wobbles over some letters and past others. A run of words most of which
    are crossed is struck out whole, but for its lone figures (a parts-list
    row's item number and quantity stay, so the row reads as gone); so is
    one whose part number is crossed out."""
    words = page.extract_words(return_chars=True)
    gone: set[tuple] = set()
    lines: dict[int, list[dict]] = {}
    for w in words:
        lines.setdefault(round(w["top"] / 2), []).append(w)
    for line in lines.values():
        line.sort(key=lambda w: w["x0"])
        runs, run = [], [line[0]]
        for a, b in zip(line, line[1:]):
            if b["x0"] - a["x1"] > 3 * (a["bottom"] - a["top"]):
                runs.append(run)
                run = []
            run.append(b)
        runs.append(run)
        for run in runs:
            hit = [w for w in run if any(_hit(c, marks) for c in w["chars"])]
            text = [w for w in run if not w["text"].isdigit()]
            # Most of its words crossed, or its part number crossed out.
            if text and (len([w for w in hit if w in text]) * 2 >= len(text)
                         or any(re.search(r"\d{5}", w["text"]) for w in hit)):
                gone |= {_char_key(c) for w in run if not w["text"].isdigit() or w in hit
                         for c in w["chars"]}
    return gone


def _text_only(page) -> None:
    """Lay out ``page`` (pdfplumber) without its lines and curves, as the
    page's own layout, so its text and words are read from the letters only.
    Done on the page itself, not on pdfminer's classes, so a price list read
    at the same time (its tables need the lines) is not affected. With a
    pdfplumber that lays pages out some other way, the page is left as it
    is (read whole, slower but the same)."""
    try:
        from pdfminer.pdfinterp import PDFPageInterpreter
        from pdfplumber.page import PDFPageAggregatorWithMarkedContent
    except ImportError:
        return
    if hasattr(page, "_layout") or not hasattr(page, "page_obj"):
        return

    class TextOnly(PDFPageAggregatorWithMarkedContent):
        def paint_path(self, *args, **kwargs) -> None:
            pass

    device = TextOnly(page.pdf.rsrcmgr, pageno=page.page_number, laparams=page.pdf.laparams)
    PDFPageInterpreter(page.pdf.rsrcmgr, device).process_page(page.page_obj)
    page._layout = device.get_result()


def material_fields(pages: list[PdfPage]) -> list[tuple[int, str]]:
    """``[(page number, Material field text)]`` of the pages that have one
    (see ``material_field``)."""
    found = [(p.number, material_field(p.words)) for p in pages]
    return [(page, text) for page, text in found if text]


# ── Proposals ─────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Proposal:
    """What to set on one part and why."""

    part_id: str
    part: str
    material: str | None
    thickness: str | None
    evidence: tuple[Hint, ...] = ()
    conflict: str = ""                # why the sources disagree, "" when they don't


def match_material(hint: Hint, materials: list[str]) -> list[str]:
    """Catalogue materials that fit a hint, best first."""
    if hint.family is None:
        return []
    names = {m: m.upper() for m in materials}

    def has(word: str, name: str) -> bool:
        return re.search(rf"(?<![A-Z0-9]){re.escape(word.upper())}", name) is not None

    if hint.family == "S":
        grade = hint.grade[:4]                    # S355 of S355MC
        hits = [m for m, n in names.items() if has(grade, n)]
        # Prefer the exact grade with its suffix, then the shortest name.
        return sorted(hits, key=lambda m: (hint.grade not in names[m], len(m)))
    if hint.family == "SINK":
        hits = [m for m, n in names.items()
                if "SINK" in n or "KU-SI" in n or re.search(r"DX5[1-4]D", n)]
        hits = [m for m in hits if "SÄHKÖ" not in names[m] and " ZE" not in names[m]] or hits
        if hint.grade:
            exact = [m for m in hits if hint.grade in names[m].replace(" ", "")]
            hits = exact or hits
        return sorted(hits, key=len)
    if hint.family == "KY":
        return sorted([m for m, n in names.items() if has(hint.grade, n)], key=len)
    if hint.family in ("RST", "HST"):
        hits = [m for m, n in names.items() if has(hint.family, n)]
        if not hits and hint.family == "HST":
            hits = [m for m, n in names.items() if has("RST", n)]
        if hint.grade.startswith("1.4"):
            exact = [m for m in hits if hint.grade in m]
            hits = exact or hits
        # Plain 2B finish first for the usual grades.
        return sorted(hits, key=lambda m: ("2B" not in names[m], len(m)))
    if hint.family == "ALUMIINI":
        hits = [m for m, n in names.items() if "ALUMIINI" in n or has("ALU", n)]
        if hint.grade:
            exact = [m for m in hits if hint.grade in m]
            hits = exact or hits
        return sorted(hits, key=len)
    return sorted([m for m, n in names.items() if hint.family in n], key=len)


def match_thickness(thickness_mm: float | None, available: list[str]) -> str | None:
    """The available thickness label equal to ``thickness_mm`` (± 0.05 mm)."""
    if thickness_mm is None:
        return None
    return next((label for label in available
                 if (mm := parse_thickness_mm(label)) is not None
                 and abs(mm - thickness_mm) <= 0.05), None)


def propose(parts: dict[str, tuple[str, list[Hint]]], materials: list[str],
            thicknesses_for) -> list[Proposal]:
    """One proposal per part. ``parts`` maps a part id to ``(name, hints from
    its own files)``; ``thicknesses_for(material)`` lists a catalogue
    material's thicknesses."""
    return [_propose_one(pid, name, hints, materials, thicknesses_for)
            for pid, (name, hints) in parts.items()]


def _propose_one(pid, name, hints, materials, thicknesses_for) -> Proposal:
    # A drawing's Material field names the part's own material: other lines
    # (a screw's "A2", a bracket's "S235" in a note) don't count then. The
    # hint with a grade first: "DX51D+Z275" says more than "HDG STEEL".
    named = [h for h in hints if h.family]
    named = [h for h in named if h.field] or named
    with_family = sorted(named, key=lambda h: not h.grade)
    with_thickness = [h for h in hints if h.thickness_mm is not None]
    conflicts = []
    families = {(h.family, h.grade) for h in with_family}
    grades = {g for _, g in families if g}
    if len({f for f, _ in families}) > 1 or len(grades) > 1:
        conflicts.append("materiaali: " + " / ".join(
            sorted({f"{h.grade or h.family} ({h.source})" for h in with_family})))
    thick_values = {round(h.thickness_mm, 2) for h in with_thickness}
    if len(thick_values) > 1:
        conflicts.append("paksuus: " + " / ".join(
            sorted({f"{h.thickness_mm:g} mm ({h.source})" for h in with_thickness})))

    material = None
    if with_family:
        candidates = match_material(with_family[0], materials)
        material = candidates[0] if candidates else None
    thickness = None
    if material and with_thickness:
        thickness = match_thickness(with_thickness[0].thickness_mm, thicknesses_for(material))
        if thickness is None:
            conflicts.append(f"paksuutta {with_thickness[0].thickness_mm:g} mm ei ole "
                             f"hinnastossa materiaalille {material}")
    evidence = tuple(with_family[:2] + [h for h in with_thickness[:2] if h not in with_family])
    return Proposal(pid, name, material, thickness, evidence, "; ".join(conflicts))
