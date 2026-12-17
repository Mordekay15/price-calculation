"""What the user fixes by hand on a card whose drawing couldn't be read on
its own (see ``core.fixes``): the part chosen on the drawing sheet, the
lines inside the part marked as not cut, and the outer edge used for an
outline that crosses itself. Each choice is kept on the file's
``PartSource`` (``view.dxf_files.set_fix``), never in what the reader read."""

from __future__ import annotations

from dataclasses import replace

from core import fixes
from core.dxf import is_unclosed_problem
from core.geometry import bbox, point_in_polygon
from core.model import FlatShape, Part
from view.dxf_files import fix_of, read_shape, set_fix
from view.ui import is_headless, st

_PICKED, _OPTION, _SHEET = "#16a34a", "#2563eb", "#94a3b8"
_HEIGHT_PX = 430


def view_source(shape: FlatShape, item: Part | None, shape_of) -> FlatShape | None:
    """The shape whose drawing sheet the card offers to choose the part
    from: the card's own, or while the card has nothing to price, the first
    of its files that has views."""
    if shape.views is not None:
        return shape
    if not shape.problems and shape.outline:
        return None
    members = (shape_of(m) for m in (item.members if item is not None else []))
    return next((s for s in members if s is not None and s.views is not None), None)


def chosen_view(sheet: FlatShape) -> int | None:
    """The view chosen as the part on ``sheet``'s drawing, None while none is."""
    read = read_shape(sheet.origin)
    return fixes.chosen_view(read, fix_of(sheet.origin)) if read is not None else None


def _pick(sid: str, k: int | None) -> None:
    """Another view is another part: its lines and edge are chosen again."""
    set_fix(sid, replace(fix_of(sid), view=k, not_cut=frozenset(), outer_edge=False))
    st.session_state.pop(not_cut_key(sid), None)


def _clicked_on_sheet(sid: str, key: str, traces: dict[int, int]) -> None:
    """The chart's selection: a click on a view makes it the part."""
    points = (st.session_state.get(key) or {}).get("selection", {}).get("points", [])
    hits = [traces[p["curve_number"]] for p in points if p.get("curve_number") in traces]
    if hits:
        _pick(sid, hits[0])


_CLICK_GRID = 14     # points across a view that take a click anywhere on it


def _click_points(ring: list) -> tuple[list[float], list[float]]:
    """Points spread over a view (inside its outline, and along it): a
    click anywhere on the view lands on one of them."""
    x0, y0, x1, y1 = bbox(ring)
    step = max(x1 - x0, y1 - y0) / _CLICK_GRID or 1.0
    # At least a few across the narrow side too: a long thin view still has
    # points inside it.
    nx, ny = (max(3, round(d / step)) for d in (x1 - x0, y1 - y0))
    xs, ys = [x for x, _ in ring], [y for _, y in ring]
    for i in range(nx):
        for j in range(ny):
            pt = (x0 + (i + 0.5) * (x1 - x0) / nx, y0 + (j + 0.5) * (y1 - y0) / ny)
            if point_in_polygon(pt, ring):
                xs.append(pt[0])
                ys.append(pt[1])
    return xs, ys


def _figure(shape: FlatShape, picked: int | None):
    """The sheet with its views coloured and numbered (``picked`` the one
    chosen); returns the figure and which view each clickable trace is
    (trace number: view)."""
    import plotly.graph_objects as go

    choice = shape.views
    fig = go.Figure()
    xs, ys = [], []
    for line in choice.sheet:
        xs += [x for x, _ in line] + [None]
        ys += [y for _, y in line] + [None]
    fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines", line={"color": _SHEET, "width": 1},
                             hoverinfo="skip"))
    traces: dict[int, int] = {}
    for k, ring in enumerate(choice.outlines):
        colour = _PICKED if k == picked else _OPTION
        w, h = choice.options[k].size_mm
        label = f"{k + 1} · {w:.0f} × {h:.0f} mm" + (
            " (valittu)" if k == picked else ": valitse napsauttamalla")
        closed = [*ring, ring[0]]
        fig.add_trace(go.Scatter(
            x=[x for x, _ in closed], y=[y for _, y in closed], mode="lines", fill="toself",
            fillcolor=_rgba(colour, 0.30 if k == picked else 0.12),
            line={"color": colour, "width": 3 if k == picked else 1.5},
            hoverinfo="skip"))
        # Unseen points all over the view: what a click on it lands on.
        px, py = _click_points(ring)
        traces[len(fig.data)] = k
        fig.add_trace(go.Scatter(
            x=px, y=py, mode="markers", marker={"size": 14, "color": colour, "opacity": 0.002},
            hovertext=[label] * len(px), hoverinfo="text"))
        # Its number, at the outline's top left corner.
        x0, y1 = min(x for x, _ in ring), max(y for _, y in ring)
        at = min(ring, key=lambda p: (p[0] - x0) ** 2 + (p[1] - y1) ** 2)
        traces[len(fig.data)] = k
        fig.add_trace(go.Scatter(
            x=[at[0]], y=[at[1]], mode="markers+text", text=[str(k + 1)],
            textfont={"color": "white", "size": 13},
            marker={"size": 24, "color": colour, "line": {"color": "white", "width": 1.5}},
            hovertext=[label], hoverinfo="text"))
    fig.update_layout(
        height=_HEIGHT_PX, margin={"l": 0, "r": 0, "t": 0, "b": 0}, showlegend=False,
        dragmode="pan", hovermode="closest", hoverdistance=30,
        plot_bgcolor="#f8fafc", paper_bgcolor="rgba(0,0,0,0)",
        xaxis={"visible": False}, yaxis={"visible": False, "scaleanchor": "x"})
    return fig, traces


def _rgba(colour: str, alpha: float) -> str:
    r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r},{g},{b},{alpha})"


def render_view_picker(shape: FlatShape) -> None:
    """The drawing sheet with its views coloured: one click on a view makes
    it the part (its button under the picture does the same). Open while
    nothing is chosen, folded after."""
    if is_headless():
        return
    choice, sid, picked = shape.views, shape.origin, chosen_view(shape)
    if picked is None:
        st.warning("**Valitse osa:** napsauta sitä kuvassa.")
        box = st.container()
    else:
        w, h = shape.size_mm
        box = st.expander(f"Valittu osa {picked + 1} ({w:.0f} × {h:.0f} mm). Vaihda",
                          expanded=False)
    with box:
        try:
            fig, traces = _figure(shape, picked)
        except ImportError:
            st.caption("Valitse osa painikkeista.")
        else:
            # Keyed by what is chosen: a new chart, without the old click on it.
            key = f"dxf_view_fig_{sid}_{picked}"
            st.plotly_chart(fig, key=key, selection_mode="points",
                            on_select=lambda: _clicked_on_sheet(sid, key, traces),
                            config={"displaylogo": False, "scrollZoom": True})
        cols = st.columns(4)
        for k, option in enumerate(choice.options):
            ow, oh = option.size_mm
            cols[k % 4].button(f"{k + 1} · {ow:.0f} × {oh:.0f} mm",
                               key=f"dxf_view_pick_{sid}_{k}",
                               type="primary" if k == picked else "secondary",
                               on_click=_pick, args=(sid, k), width="stretch")
        if picked is not None:
            st.button("Poista valinta", key=f"dxf_view_pick_{sid}_none", on_click=_pick,
                      args=(sid, None))


def not_cut_key(sid: str) -> str:
    """The widget key of the lines picked as not cut (the widget only: the
    choice is ``ShapeFix.not_cut``)."""
    return f"dxf_notcut_{sid}"


def _set_not_cut(sid: str, marked) -> None:
    set_fix(sid, replace(fix_of(sid), not_cut=frozenset(marked)))


def _not_cut_changed(sid: str) -> None:
    """The pills changed: their lines are the ones not cut."""
    _set_not_cut(sid, st.session_state.get(not_cut_key(sid)) or ())


def _set_not_cut_by_hand(sid: str, marked) -> None:
    """Set from the picture or a button: the pills follow on the next run."""
    _set_not_cut(sid, marked)
    st.session_state.pop(not_cut_key(sid), None)


def _toggle_on_part(sid: str, fig_key: str, traces: dict[int, int]) -> None:
    """A click on a line's number in the picture: marked, or cut again."""
    points = (st.session_state.get(fig_key) or {}).get("selection", {}).get("points", [])
    marked = set(fix_of(sid).not_cut)
    for i in {traces[p["curve_number"]] for p in points if p.get("curve_number") in traces}:
        marked ^= {i}
    _set_not_cut_by_hand(sid, marked)


def _lines_figure(shape: FlatShape, lines: list[list], marked: frozenset[int]):
    """The part with its unclosed lines numbered: red while cut, grey once
    marked. Returns the figure and each clickable trace's line."""
    import plotly.graph_objects as go

    fig = go.Figure()
    for rings, colour, dash, close in (([shape.outline, *shape.holes], _OPTION, None, True),
                                       (shape.markings, _SHEET, "dot", False),
                                       (shape.open_cuts, _OPTION, None, False)):
        xs, ys = [], []
        for ring in rings:
            if any(ring is line for line in lines):
                continue
            pts = [*ring, ring[0]] if close else ring
            xs += [x for x, _ in pts] + [None]
            ys += [y for _, y in pts] + [None]
        fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines", hoverinfo="skip",
                                 line={"color": colour, "width": 1, "dash": dash}))
    traces: dict[int, int] = {}
    for i, line in enumerate(lines):
        off = i in marked
        colour = "#64748b" if off else "#dc2626"
        label = f"viiva {i + 1}: " + ("ei leikata" if off else "ei sulkeudu ääriviivaksi")
        fig.add_trace(go.Scatter(x=[x for x, _ in line], y=[y for _, y in line], mode="lines",
                                 line={"color": colour, "width": 3,
                                       "dash": "dot" if off else None}, hoverinfo="skip"))
        x, y = line[len(line) // 2] if len(line) > 2 else (
            (line[0][0] + line[-1][0]) / 2, (line[0][1] + line[-1][1]) / 2)
        traces[len(fig.data)] = i
        fig.add_trace(go.Scatter(
            x=[x], y=[y], mode="markers+text", text=[str(i + 1)],
            textfont={"color": "white", "size": 12}, hovertext=[label], hoverinfo="text",
            marker={"size": 22, "color": colour, "line": {"color": "white", "width": 1.5}}))
    fig.update_layout(
        height=320, margin={"l": 0, "r": 0, "t": 0, "b": 0}, showlegend=False,
        dragmode="pan", plot_bgcolor="#f8fafc", paper_bgcolor="rgba(0,0,0,0)",
        xaxis={"visible": False}, yaxis={"visible": False, "scaleanchor": "x"})
    return fig, traces


def _before(shape: FlatShape, **undone) -> FlatShape | None:
    """The source's shape with its fixes but ``undone`` (e.g. without the
    lines marked as not cut): what that fix is chosen on."""
    read = read_shape(shape.origin)
    return fixes.apply(read, replace(fix_of(shape.origin), **undone)) if read else None


def render_not_cut(shape: FlatShape) -> None:
    """The lines inside the part that close into no outline, numbered on a
    picture that zooms and pans: each can be marked as a drawing mark (not
    cut) by a click on its number or by its pill."""
    sid = shape.origin
    base = _before(shape, not_cut=frozenset(), outer_edge=False)
    if base is None or not any(map(is_unclosed_problem, base.problems)):
        return
    lines = fixes.unclosed_lines(base)
    if not lines:
        return
    marked = fix_of(sid).not_cut
    key = not_cut_key(sid)
    if not is_headless():
        try:
            fig, traces = _lines_figure(shape, lines, marked)
        except ImportError:
            pass
        else:
            fig_key = f"dxf_view_lines_{sid}"
            st.plotly_chart(fig, key=fig_key, selection_mode="points",
                            on_select=lambda: _toggle_on_part(sid, fig_key, traces),
                            config={"displaylogo": False, "scrollZoom": True})
    st.pills(
        "Viivat, joita ei leikata", list(range(len(lines))), selection_mode="multi",
        default=None if key in st.session_state else sorted(marked),
        format_func=lambda i: f"viiva {i + 1}", key=key,
        on_change=_not_cut_changed, args=(sid,),
        help="Valitse viivat, jotka ovat vain piirrosmerkkejä (esim. keskiviiva). "
             "Niitä ei leikata eikä hinnoitella.")
    if len(lines) > 1 and len(marked) < len(lines):
        st.button(f"Merkitse kaikki {len(lines)} viivaa: ei leikata",
                  key=f"dxf_view_all_{sid}", on_click=_set_not_cut_by_hand,
                  args=(sid, range(len(lines))))


def _use_outer_edge(sid: str, on: bool) -> None:
    set_fix(sid, replace(fix_of(sid), outer_edge=on))


def _crossing_figure(drawn: FlatShape):
    """The part as drawn with the places where its outline crosses itself
    ringed in red, and the outer edge that would be used in green."""
    import plotly.graph_objects as go

    outline, holes = drawn.outline, drawn.holes
    fig = go.Figure()

    def add(rings, colour, width, dash=None, fill=None):
        xs, ys = [], []
        for ring in rings:
            xs += [x for x, _ in ring] + [ring[0][0], None]
            ys += [y for _, y in ring] + [ring[0][1], None]
        fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines", hoverinfo="skip", fill=fill,
                                 fillcolor=_rgba(colour, 0.10),
                                 line={"color": colour, "width": width, "dash": dash}))

    edges = [fixes.outer_edge(r) for r in (outline, *holes) if fixes.crossings(r)]
    add([e for e in edges if e], _PICKED, 5, fill="toself")
    add([outline, *holes], _OPTION, 1.5)
    marks = [p for r in (outline, *holes) for p in fixes.crossings(r)]
    fig.add_trace(go.Scatter(
        x=[x for x, _ in marks], y=[y for _, y in marks], mode="markers", hoverinfo="text",
        hovertext=["ääriviiva leikkaa itseään tässä"] * len(marks),
        marker={"size": 18, "color": "rgba(0,0,0,0)", "line": {"color": "#dc2626", "width": 3}}))
    fig.update_layout(
        height=360, margin={"l": 0, "r": 0, "t": 0, "b": 0}, showlegend=False,
        dragmode="pan", plot_bgcolor="#f8fafc", paper_bgcolor="rgba(0,0,0,0)",
        xaxis={"visible": False}, yaxis={"visible": False, "scaleanchor": "x"})
    return fig, len(marks)


def render_outer_edge(shape: FlatShape) -> None:
    """A part whose outline crosses itself, on a picture that zooms and
    pans: where it crosses, the outer edge that could be cut instead, and
    the choice to use it (or to go back to the drawing as it is)."""
    if is_headless():
        return
    drawn = _before(shape, outer_edge=False)
    if drawn is None or not fixes.can_use_outer_edge(drawn):
        return
    sid, used = shape.origin, fix_of(shape.origin).outer_edge
    w, h = shape.size_mm
    if used:
        box = st.expander(f"Käytössä osan ulkoreuna ({w:.1f} × {h:.1f} mm). Näytä tai peru",
                          expanded=False)
    else:
        box = st.container()
    with box:
        try:
            fig, _ = _crossing_figure(drawn)
        except ImportError:
            pass
        else:
            st.plotly_chart(fig, key=f"dxf_view_cross_{sid}",
                            config={"displaylogo": False, "scrollZoom": True})
            st.caption("Punainen rengas: ääriviiva leikkaa itseään. Vihreä: osan ulkoreuna.")
        if used:
            st.button("Peru", key=f"dxf_view_edge_off_{sid}",
                      on_click=_use_outer_edge, args=(sid, False))
        else:
            st.button("Käytä osan ulkoreunaa (vihreä)", key=f"dxf_view_edge_on_{sid}",
                      type="primary", on_click=_use_outer_edge, args=(sid, True))
