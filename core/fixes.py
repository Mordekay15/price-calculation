"""What the user fixes by hand on a drawing the reader couldn't read on its
own, pure (no Streamlit). The choices are a ``ShapeFix`` on the file's
``PartSource``; the reader's ``FlatShape`` is never changed: ``apply`` builds
the fixed shape from it, and the cards, the nesting and the price read that.

- **Choosing the part** on a drawing sheet whose views the reader couldn't
  tell apart (``FlatShape.views``): the chosen view's part is the file's
  shape, exactly as if the reader had picked it (``picked``).
- **Marking lines as not cut** when lines inside the part close into no
  outline (``unclosed_lines``): they move to the part's markings (drawn,
  never cut) and the problem goes once none is left.
- **Using the outer edge** of an outline that crosses itself (edges drawn
  over each other, a flange drawn folded onto the plate): each such ring is
  replaced with the edge round everything it encloses.

Each is taken back by clearing it in the ``ShapeFix``."""

from __future__ import annotations

from dataclasses import replace

from core.dxf import (
    SELF_CROSSING,
    _segments_cross,
    crosses_itself,
    is_slit,
    is_unclosed_problem,
    unclosed_problem,
)
from core.model import FlatShape, ShapeFix


def apply(shape: FlatShape, fix: ShapeFix) -> FlatShape:
    """The file's shape with what was fixed by hand (``shape`` itself when
    nothing was)."""
    if not fix:
        return shape
    out = picked(shape, fix.view)
    if fix.not_cut:
        out = _not_cut(out, fix.not_cut)
    if fix.outer_edge and can_use_outer_edge(out):
        out = _outer_edge(out)
    return out


def picked(shape: FlatShape, view: int | None) -> FlatShape:
    """The part of view ``view`` of the file's drawing sheet (keeping the
    sheet's views to choose again); ``shape`` as read for None, a view that
    isn't there, or a shape without views."""
    choice = shape.views
    if choice is None or view is None or not 0 <= view < len(choice.options):
        return shape
    return replace(choice.options[view], views=choice)


def chosen_view(shape: FlatShape, fix: ShapeFix) -> int | None:
    """The view chosen on the file's drawing sheet, None when none is."""
    return fix.view if picked(shape, fix.view) is not shape else None


def unclosed_lines(shape: FlatShape) -> list[list]:
    """The lines inside the part that close into no outline, in a fixed
    order: what the user can mark as not cut, by index."""
    return [line for line in shape.open_cuts if not is_slit(line)]


def _not_cut(shape: FlatShape, marked: frozenset[int]) -> FlatShape:
    """``marked`` (indices into ``unclosed_lines``) moved from the cuts to
    the markings; the rest stay cuts that block pricing."""
    lines = unclosed_lines(shape)
    off = [line for i, line in enumerate(lines) if i in marked]
    if not off:
        return shape
    left = len(lines) - len(off)
    return replace(
        shape,
        open_cuts=[c for c in shape.open_cuts if not any(c is line for line in off)],
        markings=[*shape.markings, *off],
        problems=([p for p in shape.problems if not is_unclosed_problem(p)]
                  + ([unclosed_problem(left)] if left else [])))


def crossings(ring: list) -> list[tuple[float, float]]:
    """Where a closed ring crosses itself (none for a ring that doesn't)."""
    if not crosses_itself(ring):
        return []
    n = len(ring)
    out = []
    for i in range(n):
        a, b = ring[i], ring[(i + 1) % n]
        for j in range(i + 2, n):
            c, d = ring[j], ring[(j + 1) % n]
            if (i == 0 and j == n - 1) or not _segments_cross(a, b, c, d):
                continue
            den = (b[0] - a[0]) * (d[1] - c[1]) - (b[1] - a[1]) * (d[0] - c[0])
            t = ((c[0] - a[0]) * (d[1] - c[1]) - (c[1] - a[1]) * (d[0] - c[0])) / den
            out.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
    return out


def outer_edge(ring: list) -> list | None:
    """The edge round what a self-crossing ring encloses: its loops joined
    into one outline (the biggest piece, when a stray loop only touches the
    rest at a point). None when it encloses nothing (or shapely is missing)."""
    try:
        from shapely.geometry import LineString
        from shapely.ops import polygonize, unary_union
    except ImportError:
        return None
    lines = unary_union(LineString([*ring, ring[0]]))        # cut at every crossing
    area = unary_union(list(polygonize(lines)))
    if area.is_empty:
        return None
    if area.geom_type != "Polygon":                          # loops that only touch
        area = max(area.geoms, key=lambda g: g.area)
    return [(x, y) for x, y in area.exterior.coords[:-1]]


def can_use_outer_edge(shape: FlatShape) -> bool:
    """Is this fix on offer: the shape (before the fix) is refused for an
    outline that crosses itself?"""
    return SELF_CROSSING in shape.problems


def _outer_edge(shape: FlatShape) -> FlatShape:
    """Each ring that crosses itself replaced with its outer edge."""
    fixed = [(outer_edge(r) or r) if crosses_itself(r) else r
             for r in (shape.outline, *shape.holes)]
    left = any(map(crosses_itself, fixed))
    return replace(shape, outline=fixed[0], holes=fixed[1:],
                   problems=([p for p in shape.problems if p != SELF_CROSSING]
                             + ([SELF_CROSSING] if left else [])))
