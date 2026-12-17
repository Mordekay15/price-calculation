"""The sidebar: one upload slot (a supplier PDF, or Monitor's stock value CSV)
routed to the right price list, a status line
per saved price list and the manual copper price (the work rates are on the
part cards, see ``view.work``). ``render`` returns the merged price data (copper always
included)."""

import streamlit as st

from core import suppliers
from core.suppliers import PDF_SUPPLIERS, SUPPLIERS, Supplier
from core.suppliers.monitor import parse_monitor_report
from core.pricing import (
    COPPER_PRICE_MAX,
    COPPER_PRICE_MIN,
    COPPER_PRICE_STEP,
    build_copper_section,
)

_PLACEHOLDER_SUPPLIER = "— Valitse toimittaja —"

# Shown when pdfplumber can't open the upload at all (corrupt, truncated or
# password-protected file). Without this guard the exception propagates out of
# the sidebar and Streamlit replaces the whole page with a traceback.
_UNREADABLE_PDF_MSG = (
    "Hinnastoa ei voi avata. Tallenna se uudelleen PDF:ksi ja yritä uudestaan."
)
_UNREADABLE_CSV_MSG = (
    "CSV-tiedostoa ei voi lukea. Vie varastoarvo Monitorista uudelleen CSV:ksi."
)

# Session-state keys.
_SEEN   = "upload_handled_file_id"   # file_id of the upload already saved
_RESULT = "upload_last_result"       # {file_id, supplier_key, filename}


def render() -> dict:
    merged: dict = {}

    with st.sidebar:
        st.header("Hinnastot")

        _render_uploader()

        stored_by_supplier = [
            (supplier, suppliers.load(supplier)) for supplier in SUPPLIERS
        ]
        # Only draw the status section (and its divider) when at least one
        # supplier has an uploaded price list — no empty "ei hinnastoa" rows.
        if any(stored for _, stored in stored_by_supplier):
            st.divider()
            for supplier, stored in stored_by_supplier:
                if stored:
                    _render_status(supplier, stored)
                    merged.update(stored["data"])

        st.divider()
        copper_price_kg = _render_copper()

    merged.update(build_copper_section(copper_price_kg))
    return merged


# ── Upload ────────────────────────────────────────────────────────────────────

def _render_uploader() -> None:
    uploaded = st.file_uploader(
        "Hinnasto (PDF) tai Monitorin varastoarvo (CSV)",
        type=["pdf", "csv"],
        key="upload_pricelist",
    )

    if uploaded is None:
        return

    # st.file_uploader keeps the file across reruns; only parse + save once per
    # upload, otherwise updated_at ticks on every interaction with the page.
    if st.session_state.get(_SEEN) == uploaded.file_id:
        _render_correction(uploaded)
        return

    # getvalue() (not read()) so the buffer stays readable across reruns.
    file_bytes = uploaded.getvalue()

    if uploaded.name.lower().endswith(".csv"):
        _parse_and_save(suppliers.by_key("monitor"), file_bytes, uploaded.name, uploaded.file_id)
        return

    with st.spinner("Tunnistetaan toimittajaa..."):
        try:
            key = suppliers.detect_supplier(file_bytes)
        except Exception:
            st.error(_UNREADABLE_PDF_MSG)
            return

    if key is None:
        st.warning(
            "Toimittajaa ei tunnistettu. Valitse toimittaja."
        )
        key = _ask_supplier("manual_route")
        if key is None:
            return

    _parse_and_save(suppliers.by_key(key), file_bytes, uploaded.name, uploaded.file_id)


def _parse_and_save(
    supplier: Supplier,
    file_bytes: bytes,
    filename: str,
    file_id: str,
) -> None:
    """Parse with the chosen supplier's parser and persist, unless it came back empty."""
    notes = None
    with st.spinner(f"Käsitellään {supplier.label} {supplier.kind.upper()}..."):
        try:
            if supplier.kind == "csv":
                report = parse_monitor_report(file_bytes)
                parsed = report["data"]
                notes = {"flagged": report["flagged"], "skipped": report["skipped"]}
            else:
                parsed = supplier.parser(file_bytes)
        except Exception:
            st.error(_UNREADABLE_CSV_MSG if supplier.kind == "csv" else _UNREADABLE_PDF_MSG)
            return

    if suppliers.is_empty(parsed):
        st.error(
            f"Hinnastosta ei löytynyt hintoja ({supplier.label}). Tarkista toimittaja."
        )
        return

    suppliers.save(supplier, parsed, filename, notes)
    st.session_state[_SEEN] = file_id
    st.session_state[_RESULT] = {
        "file_id":      file_id,
        "supplier_key": supplier.key,
        "filename":     filename,
    }
    st.rerun()


def _render_correction(uploaded) -> None:
    """After a successful save, confirm which supplier the PDF was routed to."""
    result = st.session_state.get(_RESULT) or {}
    if result.get("file_id") != uploaded.file_id:
        return

    saved = suppliers.by_key(result["supplier_key"])
    st.success(f"Tunnistettu **{saved.label}** — hinnat tallennettu.")


def _ask_supplier(widget_key: str) -> str | None:
    """Selectbox of supplier labels. Returns a supplier key, or None if unpicked."""
    labels = [_PLACEHOLDER_SUPPLIER] + [s.label for s in PDF_SUPPLIERS]
    picked = st.selectbox("Toimittaja", labels, index=0, key=widget_key)
    if picked == _PLACEHOLDER_SUPPLIER:
        return None
    return next(s.key for s in PDF_SUPPLIERS if s.label == picked)


# ── Status ────────────────────────────────────────────────────────────────────

def _render_status(supplier: Supplier, stored: dict) -> None:
    st.markdown(f"**{supplier.label}** · {stored['source_file']}")
    st.caption(f"Päivitetty {stored['updated_at']}")
    flagged = stored.get("flagged") or []
    if flagged:
        with st.expander(f"{len(flagged)} poikkeavaa hintaa jätetty pois"):
            st.caption("Hinta per kg on kaukana saman materiaalin muista levyistä. "
                       "Korjaa hinta Monitorissa ja lataa CSV uudelleen.")
            for line in flagged:
                st.markdown(f"- {line}")


# ── Copper ────────────────────────────────────────────────────────────────────

def _render_copper() -> float | None:
    """
    Copper carries no list price; the user sets the price per kilo here. The
    input starts empty so no price exists until the user enters one.
    """
    return st.number_input(
        "Kuparin hinta (€/kg)",
        min_value=COPPER_PRICE_MIN,
        max_value=COPPER_PRICE_MAX,
        value=None,
        step=COPPER_PRICE_STEP,
        key="copper_price_kg",
        placeholder=f"{COPPER_PRICE_MIN:g}–{COPPER_PRICE_MAX:g}",
        help=(
            "Aseta kuparin hinta per kilo (15,0–15,9 €/kg). Kupari on aina "
            "valittavissa, mutta sille ei lasketa hintaa ennen kuin syötät sen."
        ),
    )