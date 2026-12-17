"""STEP models on the DXF tab: a dropped STEP file is read into its BOM
(``core.step``) and every sheet-metal part is unfolded. Each unfolded part
is a candidate shape for the card of its part number (``core.items``): the
card of its DXF, or a card of its own. A 3D preview shows the model, and the
cards carry the model's quantities.

A model is kept once, as its file's ``ReadResult`` (``view.files``): its
record is the ``StepModel`` and each body's ``FlatPart``, its shapes the
cards' ``FlatShape``s. A model's part has the source id ``"{file id}|{part
key}"``."""

from __future__ import annotations

import streamlit as st

from core import step
from core.assemblies import has_several
from core.items import Source
from core.linking import base_key

K_FACTOR = "dxf_step_k"
_SEP = "|"


def is_step(name: str) -> bool:
    return name.rsplit(".", 1)[-1].lower() in ("step", "stp")


def add_model(file_id: str, name: str, data: bytes) -> step.StepModel:
    """Read a dropped STEP file with the STEP reader (``core.readers``): its
    parts, each one unfolded with the K factor. A kept file (``view.files``)
    is read in a worker process with a time limit (``core.step_worker``), so
    a model that hangs or crashes Open CASCADE stops only its own reading;
    its 3D bodies stay there, and the file is read again for a 3D view or a
    new K factor. A model given without its file keeps its bodies."""
    from core import step_worker
    from core.readers import read_step_file
    from view import files

    k = st.session_state.get(K_FACTOR)
    if files.get(file_id) is not None:
        res = step_worker.read_step_file(data, file_id, name, k)
    else:
        res = read_step_file(data, file_id, name, k)
    files.keep(file_id, res)
    return res.record[0]


def shapes(file_id: str) -> dict:
    """A model's 3D bodies by part key, read again from its file (in this
    process) if they were let go. The page itself uses ``body_mesh`` and
    ``refold``, which read a kept file in a worker process."""
    from view import attachments

    parts = models()[file_id]["model"].parts
    if all(p.shape is not None for p in parts):
        return {p.key: p.shape for p in parts}
    again = step.read_step(attachments.data(file_id), models()[file_id]["name"])
    return {p.key: p.shape for p in again.parts}


def models() -> dict[str, dict]:
    """The STEP models read, ``{file id: {"name", "model", "flats"}}``: a view
    of their files' ReadResults, nothing kept beside them."""
    from view import files

    return {fid: {"name": res.record[0].name, "model": res.record[0], "flats": res.record[1]}
            for fid, res in files.results().items()
            if isinstance(res.record, tuple) and isinstance(res.record[0], step.StepModel)}


def is_assembly(file_id: str) -> bool:
    """A STEP file with more than one item (``core.assemblies.has_several``):
    shown in the BOM, not as a drawing linked to one card."""
    m = models().get(file_id)
    return has_several(p.qty for p in (m["model"].parts if m is not None else []))


def card_id(file_id: str, key: str) -> str:
    """The source id of a model's part (see ``core.items``)."""
    return f"{file_id}{_SEP}{key}"


def is_source(source_id: str) -> bool:
    return _SEP in source_id


def source(source_id: str) -> tuple[dict, step.StepPart, step.FlatPart] | None:
    """The model, part and flat of a model's part; None for a DXF."""
    if _SEP not in source_id:
        return None
    file_id, key = source_id.split(_SEP, 1)
    m = models().get(file_id)
    if m is None:
        return None
    part = next((p for p in m["model"].parts if p.key == key), None)
    return (m, part, m["flats"].get(key)) if part else None


def sources(hidden: set[str], folder_of=lambda sid: "") -> list[Source]:
    """Every sheet part of every model, as a candidate for the cards (the
    parts removed from the cards left out). ``folder_of(source id)`` is the
    ZIP folder its file came in."""
    out = []
    for file_id, m in models().items():
        for p in m["model"].parts:
            sid = card_id(file_id, p.key)
            flat = m["flats"].get(p.key)
            if sid in hidden or flat is None or not flat.is_sheet:
                continue
            out.append(Source(sid, _file_name(m, p), "step", [], _keys(m, p), folder_of(sid)))
    return out


def _file_name(m: dict, part: step.StepPart) -> str:
    """How a model's part is named on its card: the file's own name for a
    file of one part, else the part's name in the assembly."""
    if len(m["model"].parts) == 1:
        return m["name"]
    return f"{step.safe_name(part.name)}.step"


def _keys(m: dict, part: step.StepPart) -> set[str]:
    """The part numbers a model's part goes by: its name in the model and,
    for a file of one part, the file's name (``ITM-072558_A.stp`` whose body
    is named "Part1")."""
    keys = {base_key(part.name)}
    if len(m["model"].parts) == 1:
        keys.add(base_key(m["name"]))
    return keys


def refold(k: float) -> None:
    """Unfold every model again with a new K factor (its cards' shapes with
    it), a kept file in a worker process (see ``add_model``)."""
    from core import step_worker
    from core.readers import step_result, unfold_all
    from view import files

    for file_id, m in models().items():
        f = files.get(file_id)
        if f is not None and f.load is not None:
            res = step_worker.read_step_file(f.load(), file_id, m["name"], k)
        else:       # a model given without its file keeps its bodies
            res = step_result(m["model"], unfold_all(m["model"], k, shapes(file_id)), file_id)
        files.keep(file_id, res)


def remove_model(file_id: str) -> None:
    from view import attachments

    attachments.remove_doc(file_id)


# ── BOM ───────────────────────────────────────────────────────────────────────

def bom_title() -> str | None:
    """The models' tab label; None when there are none."""
    all_models = models()
    if not all_models:
        return None
    n_parts = sum(len(m["model"].parts) for m in all_models.values())
    return f"STEP-mallit ({len(all_models)}) · {n_parts} osaa"


def render_bom(card_of: dict[str, str], on_change) -> None:
    """The models' BOMs: every part's quantity, what it is (sheet:
    thickness, bends, flat size; or why not) and the card it is on
    (``card_of``: source id -> card label). ``on_change()`` runs after the
    K factor or the models change."""
    all_models = models()
    k = st.number_input(
        "K-kerroin", min_value=0.0, max_value=1.0, step=0.01, format="%.2f",
        value=float(st.session_state.get(K_FACTOR, step.DEFAULT_K_FACTOR)),
        key="dxf_step_k_input",
        help="Neutraaliakselin paikka taivutuksessa: avattu pituus = suorat osat + "
             "kulma × (sisäsäde + K × paksuus). Tyypillisesti 0,33–0,5.")
    if abs(k - st.session_state.get(K_FACTOR, step.DEFAULT_K_FACTOR)) > 1e-9:
        st.session_state[K_FACTOR] = k
        refold(k)
        on_change()
        st.rerun()
    for file_id, m in list(all_models.items()):
        model = m["model"]
        c1, c2 = st.columns([6, 1], vertical_alignment="center")
        c1.markdown(f"🧊 **{m['name']}**")
        if c2.button("Poista", key=f"dxf_step_del_{file_id}"):
            remove_model(file_id)
            on_change()
            st.rerun()
        for problem in model.problems:
            st.warning(problem)
        rows = []
        for row in model.bom:
            rows.append({"Nimike": "\u2003" * row.level + row.name,
                         "Kpl / ylempi": row.qty, "Kpl yhteensä": row.total,
                         **_part_columns(file_id, m, row, card_of)})
        if rows:
            st.dataframe(rows, hide_index=True, width="stretch")
        sheets = [p for p in model.parts if m["flats"][p.key].is_sheet]
        if model.parts:
            _render_preview_picker(file_id, m, sheets or model.parts)


def _part_columns(file_id, m, row, card_of) -> dict:
    if row.part_key is None:
        return {"Tyyppi": "kokoonpano", "Levy": "", "Kortti": ""}
    flat = m["flats"].get(row.part_key)
    if flat is None or not flat.is_sheet:
        return {"Tyyppi": "ei levyosa", "Levy": flat.reason if flat else "", "Kortti": "—"}
    w, h = flat.blank_mm or (0.0, 0.0)
    sheet = (f"t {flat.thickness_mm:g} mm · {len(flat.bends)} taiv. · "
             f"aihio {w:.0f} × {h:.0f} mm")
    return {"Tyyppi": "levyosa", "Levy": sheet,
            "Kortti": card_of.get(card_id(file_id, row.part_key), "poistettu")}


def _render_preview_picker(file_id: str, m: dict, parts: list[step.StepPart]) -> None:
    names = {p.key: p.name for p in parts}
    if st.toggle("Näytä 3D", key=f"dxf_step_3d_{file_id}"):
        key = st.selectbox("Osa", list(names), format_func=names.get,
                           key=f"dxf_step_pick_{file_id}")
        render_3d(lambda: body_mesh(file_id, key), f"{file_id}:{key}")


# ── 3D and the card ───────────────────────────────────────────────────────────

def body_mesh(file_id: str, key: str) -> tuple[list, list, list]:
    """``(vertices, triangles, edge lines)`` of a model's body for the 3D
    view: made in a worker process from the kept file (see ``add_model``),
    or here from the bodies of a model given without its file. Raises
    ``core.step_worker.StepJobError``."""
    from core import step_worker
    from view import files

    f = files.get(file_id)
    if f is not None and f.load is not None:
        return step_worker.mesh(f.load(), models()[file_id]["name"], key)
    body = shapes(file_id)[key]
    return (*step.mesh(body), step.outline(body))


# Meshes kept per session for the 3D views, the oldest dropped past this.
_MESHES_MAX = 20


def render_3d(make_mesh, cache_key: str) -> None:
    """The body as a shaded 3D view you can turn (plotly). ``make_mesh()``
    gives ``(vertices, triangles, edge lines)`` (see ``body_mesh``), made
    only when the mesh isn't kept yet."""
    from core.step_worker import StepJobError

    try:
        import plotly.graph_objects as go
    except ImportError:
        st.caption("3D-esikatseluun tarvitaan plotly-paketti.")
        return
    cache = st.session_state.setdefault("dxf_step_meshes", {})
    if cache_key not in cache:
        try:
            with st.spinner("Tehdään 3D-näkymää…"):
                cache[cache_key] = make_mesh()
        except StepJobError as exc:
            st.caption(str(exc))
            return
        while len(cache) > _MESHES_MAX:
            cache.pop(next(iter(cache)))
    verts, tris, lines = cache[cache_key]
    if not tris:
        st.caption("Mallista ei voitu tehdä 3D-näkymää.")
        return
    x, y, z = zip(*verts)
    i, j, k = zip(*tris)
    # Smooth shading: each face has its own vertices, so curved faces (holes,
    # bends) shade round while the creases between faces stay sharp.
    fig = go.Figure(go.Mesh3d(x=x, y=y, z=z, i=i, j=j, k=k, color="#9db4c8",
                              flatshading=False, hoverinfo="skip",
                              lighting={"ambient": 0.5, "diffuse": 0.75, "specular": 0.15,
                                        "roughness": 0.6, "fresnel": 0.1},
                              lightposition={"x": 1000, "y": 2000, "z": 3000}))
    # The edges as one line trace, a None between each edge's points.
    pts = [p for line in lines for p in (*line, (None, None, None))]
    if pts:
        ex, ey, ez = zip(*pts)
        fig.add_trace(go.Scatter3d(x=ex, y=ey, z=ez, mode="lines", hoverinfo="skip",
                                   line={"color": "#34495e", "width": 2}, showlegend=False))
    # True proportions with the longest side as 1, so the camera below
    # frames the whole part however long and thin it is.
    size = [max(a) - min(a) for a in (x, y, z)]
    ratio = {n: d / (max(size) or 1) for n, d in zip("xyz", size)}
    fig.update_layout(height=320, margin={"l": 0, "r": 0, "t": 0, "b": 0},
                      scene={"aspectmode": "manual", "aspectratio": ratio,
                             "xaxis": {"visible": False}, "yaxis": {"visible": False},
                             "zaxis": {"visible": False},
                             "camera": {"eye": {"x": 0.9, "y": 0.9, "z": 0.7}}})
    st.plotly_chart(fig, key=f"dxf_step_fig_{cache_key}")


def render_card_model(card: str, source_ids: list[str]) -> None:
    """On a card with a model's part: where it came from and the 3D view."""
    for sid in source_ids:
        src = source(sid)
        if src is None:
            continue
        m, part, _ = src
        with st.expander(f"STEP: {m['name']} · {part.qty} kpl mallissa"):
            if st.toggle("Näytä 3D", key=f"dxf_step_card_3d_{card}_{sid}"):
                file_id = sid.split(_SEP, 1)[0]
                render_3d(lambda: body_mesh(file_id, part.key), sid)


def single_part(file_id: str) -> step.StepPart | None:
    """The one part of a part-level STEP file (for its 3D view on a card)."""
    m = models().get(file_id)
    if m is None or len(m["model"].parts) != 1:
        return None
    return m["model"].parts[0]
